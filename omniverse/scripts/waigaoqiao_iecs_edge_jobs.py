"""Display orders executed by the 76 local protocol endpoints on the surveyed stage."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import copy
from itertools import combinations
import logging
import math
from threading import Event
import time

from pxr import Gf, Sdf, Tf, Usd, UsdGeom

from build_waigaoqiao_ground import quay_coordinates
from ship_yard_container_models import PAINTS
from port_container_markings import number_box
from waigaoqiao_kit_population import MODELS
from iecs_edge_order_plan import batch_orders, registered_names
from iecs_yard_devices import YardDeviceFleet
from waigaoqiao_iecs_batch import RouteLeg
from iecs_edge_identity import display_wait
from waigaoqiao_iecs_device_binding import EdgeEquipmentBinding
from waigaoqiao_iecs_edge_handoff import YardJobHandoffs, bay_truck_stop
from waigaoqiao_iecs_edge_rtgs import JOB_GANTRY_REACH_M
from waigaoqiao_iecs_edge_fleet import EdgeMotionScene, GROUPS, SurveyEdgeFleetRuntime
from waigaoqiao_iecs_edge_quay_jobs import EdgeQuayJobs
from waigaoqiao_iecs_edge_traffic import EdgeRoadTraffic, RoadCommand
from waigaoqiao_iecs_quay_detour import blocked_quay_detour, mark_quay_exit, plan_quay_bypass, quay_blocked
from waigaoqiao_iecs_quay_work_lanes import EdgeQuayLanes
from waigaoqiao_iecs_routes import PARKING_RETURN_LANES, QUAY_STAGING_LANES, SurveyRoads
from waigaoqiao_iecs_truck_beacons import TruckBeacons
from build_waigaoqiao_parking import HEADING as PARKING_HEADING, ORIGIN as PARKING_ORIGIN, PARKING_BOUNDS, PARKING_PATH
from usd_motion_properties import attribute_spec
from webrtc_device_store import DeviceStore


STOPPED_ORDERS = frozenset(('failed', 'cancelled'))
PARKING_COS = math.cos(PARKING_HEADING)
PARKING_SIN = math.sin(PARKING_HEADING)
PARKING_X, PARKING_Y = PARKING_ORIGIN


def _first_departures(orders, stage_assignments, limit=24):
    """Predict the dispatcher's initial wave for caching only, without reserving resources."""
    busy = set()
    for order in orders:
        vehicle = order.get('vehicle') or order['external_vehicle']
        required = {vehicle}
        for step in order['steps']:
            if step['operation'] in ('pick', 'place'):
                required.add(step['device'])
                required.add(step['source'] if step['operation'] == 'pick' else step['target'])
        stand = None
        if required & busy:
            stand = stage_assignments.get(order['steps'][0].get('command_id'))
            if not stand or vehicle in busy or stand in busy:
                continue
            required = {vehicle, stand}
        busy.update(required)
        yield order, stand
        limit -= 1
        if not limit:
            break


def _in_truck_parking(pose):
    # The painted aisle is controlled by local clearance checks. The adjacent
    # public road needs to queue outside this angled parcel.
    east, north = pose[0] - PARKING_X, pose[1] - PARKING_Y
    x = east * PARKING_COS + north * PARKING_SIN
    y = -east * PARKING_SIN + north * PARKING_COS
    left, _, right, top = PARKING_BOUNDS
    return left <= x <= right and -12. <= y <= top


def wire_path(leg):
    """Simplify the surveyed deck-centre polyline to within 25 cm."""
    from build_waigaoqiao_ground import ORIGIN
    from waigaoqiao_iecs import LocalENU

    samples = leg.samples
    keep = {0, len(samples) - 1}
    pending = [(0, len(samples) - 1)]
    while pending:
        start, end = pending.pop()
        x, y = samples[start][:2]
        dx, dy = samples[end][0] - x, samples[end][1] - y
        length2 = dx * dx + dy * dy
        largest, split = .25 ** 2, None
        for index in range(start + 1, end):
            px, py = samples[index][0] - x, samples[index][1] - y
            t = max(0., min(1., (px * dx + py * dy) / length2)) if length2 else 0.
            error = (px - t * dx) ** 2 + (py - t * dy) ** 2
            if error > largest:
                largest, split = error, index
        if split is not None:
            keep.add(split)
            pending.extend(((start, split), (split, end)))
    enu = LocalENU(*ORIGIN)
    result = []
    for index in sorted(keep):
        east, north = samples[index][:2]
        lon, lat = ORIGIN
        for _ in range(3):
            e, n = enu((lon, lat))
            lon += (east - e) / (111320. * math.cos(math.radians(lat)))
            lat += (north - n) / 110900.
        result.append(dict(coordinate=f'{lon:.8f},{lat:.8f}',
                           oisPointType=1 if index == 0 else 2 if index == len(samples)-1 else 4))
    return result


class EdgeRoadLayout:
    """Compute a batch on surveyed geometry without retaining the live USD scene."""
    def __init__(self, scene):
        self.stops = dict(scene.stops)
        self.yard_lanes = scene.yard_lanes
        self.work_roads = scene.work_roads
        self.bay_stops = scene.bay_stops
        self.yard_stations = getattr(scene, 'yard_stations', {}).copy()
        self.truck_commands = dict(scene.truck_commands)
        # The graph, pavement triangles and obstacle footprints are immutable
        # after setup. Give the worker its own lazy search and indexing caches.
        self.roads = copy(scene.roads)
        for attr in ('_lane_cells', '_routes', '_links', '_lane_allowed', '_fixture_cost'):
            setattr(self.roads, attr, getattr(self.roads, attr).copy())
        self.legs = {}
        self.traffic = EdgeRoadTraffic(getattr(scene, 'parking_test', _in_truck_parking), reserve_legs=True)
        self.quay_lanes = EdgeQuayLanes(self)
        self.quay_lanes.stops_by_crane = scene.quay_lanes.stops_by_crane.copy()

    def order_station(self, order_id, device):
        return getattr(self, 'yard_stations', {}).get((order_id, device), self.quay_lanes.station(order_id, device))

    def warm_default(self, cancelled, registered=None):
        if cancelled.is_set() or (registered and registered.is_set()):
            return self
        stands = sorted(key for key in self.stops if key.startswith('QSTAGE-'))
        orders = batch_orders(registered_names(), None, stands, 'route-preview')
        for order in orders:
            for step in order['steps']:
                key = step['device']
                location = step['source'] if step['operation'] == 'pick' else step['target']
                if dock := self.bay_stops.get((key, location[:-2])):
                    station = f'{key}@{location}'
                    self.stops[station] = dock
                    self.yard_stations[order['id'], key] = station
        # Keep completed route calculations even if a real batch registers
        # during warm-up. Batch-specific commands and timings are never reused.
        for _ in self.prepare_roads({'orders': orders}, {}, {}):
            if cancelled.is_set() or (registered and registered.is_set()):
                break
        if flush := getattr(self.roads, 'flush_cached_routes', None):
            flush()
        return self

    def prepare_leg(self, source, target):
        if source == target:
            return None
        pair = source, target
        if pair not in self.legs:
            try:
                self.legs[pair] = RouteLeg(self.roads.route(self.stops[source], self.stops[target]))
            except ValueError as err:
                self.legs[pair] = str(err)
        leg = self.legs[pair]
        if isinstance(leg, str):
            raise ValueError(leg)
        return leg

    def prepare_roads(self, batch, timings, gates):
        reservations = self.traffic.reservations
        previous_exits = reservations.outbound_legs.copy()
        return_routes = set()
        work_lane_exits = set()
        possible_stops = {}
        vehicle_jobs = {}
        self.next_routes = {}
        self.return_options = {}
        self.return_timings = {}
        self.staged_timings = {}
        self.stage_assignments = {}
        staging = sorted(stop for stop in self.stops if stop.startswith('QSTAGE-'))
        staging_use = Counter()
        yield from self.quay_lanes.assign(batch, {})
        for order in batch['orders']:
            if key := order.get('vehicle'):
                last = next(step for step in reversed(order['steps']) if step['device'] == key)
                possible_stops.setdefault(key, set()).add(self.order_station(order['id'], last['target_device']))
                vehicle_jobs[key] = vehicle_jobs.get(key, 0) + 1
        for order in batch['orders']:
            key = order.get('vehicle')
            if not key:
                continue
            previous = self.truck_commands.get(key)
            road_steps = [step for step in order['steps'] if step['device'] == key and step['operation'] != 'stage']
            for step, next_step in zip(road_steps, road_steps[1:] + [None]):
                starts = {self.order_station(order['id'], step['source_device'])}
                target = self.order_station(order['id'], step['target_device'])
                if step['operation'] == 'approach':
                    starts = {previous[2] if previous else key}
                    if vehicle_jobs[key] > 1:
                        starts |= possible_stops[key]
                duration = .1
                for source in starts:
                    leg = self.prepare_leg(source, target)
                    if leg:
                        duration = max(duration, leg.travel_time)
                        reservations._cells(leg)
                        if key in (source, target):
                            reservations._cells(leg, parking=True)
                        if target == key:
                            return_routes.add(leg)
                            if (step['operation'] == 'return' and
                                    self.roads.uses_return_lane(leg.samples, PARKING_RETURN_LANES['direct'])):
                                options = {'direct': leg}
                                for name, lane in PARKING_RETURN_LANES.items():
                                    if name == 'direct':
                                        continue
                                    yield
                                    try:
                                        samples = self.roads.route(self.stops[source], self.stops[target],
                                                                   return_lane=lane)
                                        alternate = RouteLeg(samples)
                                    except ValueError:
                                        continue
                                    # A different corridor or a long loop is not a passing lane.
                                    if (alternate.travel_time > leg.travel_time + 5.
                                            or not self.roads.uses_return_lane(samples, lane)):
                                        continue
                                    alternate.return_lane = lane
                                    options[name] = alternate
                                    reservations._cells(alternate)
                                    reservations._cells(alternate, parking=True)
                                    return_routes.add(alternate)
                                command = step['command_id']
                                self.return_options[command] = options
                                self.return_timings[command] = {name: road.travel_time for name, road in options.items()}
                        elif step['operation'] == 'transport':
                            # A laden truck waiting for a distant RTG crossing
                            # can otherwise trap every empty truck behind it.
                            if leg.samples[0] in self.roads._quay_docks:
                                mark_quay_exit(leg)
                            work_lane_exits.add(leg)
                    yield
                timings[step['command_id']] = duration
                if next_step:
                    self.next_routes[step['command_id']] = self.prepare_leg(
                        self.order_station(order['id'], next_step['source_device']),
                        self.order_station(order['id'], next_step['target_device']))
            if order.get('stage_slot') and staging:
                stage = order['steps'][0]
                approach = road_steps[0]
                start = previous[2] if previous else key
                target = self.order_station(order['id'], approach['target_device'])
                direct = timings[approach['command_id']]
                candidates = []
                for stand in staging:
                    try:
                        inbound = self.prepare_leg(start, stand)
                        onward = self.prepare_leg(stand, target)
                    except ValueError:
                        continue
                    if inbound and onward:
                        total = inbound.travel_time + onward.travel_time
                        if total <= direct + max(30., .15 * direct):
                            candidates.append((total + 15. * staging_use[stand], stand, inbound, onward))
                    yield
                if not candidates:
                    continue
                _, stand, inbound, onward = min(candidates)
                staging_use[stand] += 1
                reservations._cells(inbound)
                if start == key:
                    reservations._cells(inbound, parking=True)
                reservations._cells(onward)
                timings[stage['command_id']] = inbound.travel_time
                self.staged_timings[approach['command_id']] = onward.travel_time
                self.next_routes[stage['command_id']] = onward
                self.stage_assignments[stage['command_id']] = stand
                yield
        for order, routes in self.prepare_external_routes(batch):
            gates[order] = routes
            work_lane_exits.add(self.external_routes[order]['exit'])
            for leg in self.external_routes[order].values():
                reservations._cells(leg)
            yield
        # A return can wait upstream only if the stop clears every outbound
        # path in the batch. Prepare that geometry before rendering traffic.
        if reservations.outbound_legs != previous_exits:
            reservations.return_legs.clear()
        for route in return_routes:
            if route.samples[0] in self.roads._quay_docks:
                mark_quay_exit(route)
            if parts := reservations.return_approach(route):
                # Admission checks the approach and the reversing entry
                # separately. Their sample indices differ from the full leg.
                for part in parts:
                    reservations._cells(part)
                    reservations._cells(part, parking=True)
                route = parts[0]
            work_lane_exits.add(route)
            yield
        # Build these once on the route worker, outside the first live claim
        # against a long haul, a gate movement or a returning truck.
        for leg, parking in reservations.lane_cells:
            if not parking:
                reservations.index_stops(leg)
                yield
        for route in work_lane_exits:
            reservations.work_lane_egresses(route)
            yield
        # Jobs waiting on a crane can be skipped in favour of later jobs.
        # Warm the initial wave, including trips to an available staging bay.
        departures = []
        for order, stand in _first_departures(batch['orders'], self.stage_assignments):
            key = order.get('vehicle')
            if key:
                start = self.truck_commands[key][2] if key in self.truck_commands else key
                approach = next(step for step in order['steps'] if step['operation'] == 'approach')
                target = stand or self.order_station(order['id'], approach['target_device'])
                road = self.legs.get((start, target))
                leaves_parking = start == key
            else:
                road = self.external_routes[order['id']]['entry']
                leaves_parking = False
            if road:
                departures.append((road, leaves_parking))
        for (first, leave_a), (second, leave_b) in combinations(departures, 2):
            both_leaving = leave_a and leave_b
            # The other initial movements are gate entries. Like claim(),
            # use local arbitration between a gate entry and a departure.
            reservations._clashes(first, second, local_crossings=leave_a or leave_b)
            if both_leaving:
                reservations._clashes(first, second, parking=True, local_crossings=True)
                reservations.exit_turn_limit(first, second, 0.)
                reservations.exit_turn_limit(second, first, 0.)
                reservations.turn_zones(first, second)
            yield
        if flush := getattr(self.roads, 'flush_cached_routes', None):
            flush()

    def prepare_external_routes(self, batch):
        self.external_routes = {}
        legs_by_rtg = {}
        for order in batch.get('orders', ()):
            if not order.get('external_vehicle'):
                continue
            rtg = self.order_station(order['id'], order['rtg'])
            if rtg not in legs_by_rtg:
                legs = {}
                for name, pair in (('entry', ('gate_in', rtg)), ('exit', (rtg, 'gate_out'))):
                    if pair not in self.legs:
                        samples = self.roads.external_yard_route(
                            *(self.stops[key] for key in pair), self.yard_lanes[order['rtg']],
                            self.work_roads, name == 'entry')
                        self.legs[pair] = RouteLeg(samples)
                    legs[name] = self.legs[pair]
                legs_by_rtg[rtg] = legs
            legs = legs_by_rtg[rtg]
            self.external_routes[order['id']] = legs
            yield order['id'], {name: leg.travel_time for name, leg in legs.items()}


class EdgeJobScene(EdgeMotionScene, EdgeRoadLayout):
    detailed_quay_hoist = True
    yard_iso20 = True
    def __init__(self, stage, registry_store=None, road_executor=None, scale_profiles=None):
        super().__init__(stage)
        self.road_executor = road_executor
        self.scale_profiles = scale_profiles
        self.registry = EdgeEquipmentBinding(stage, self.layer, registry_store) if registry_store is not None else None
        self.stops, self.legs, self.scene_faults = {}, {}, {}
        self.truck_commands = {}
        self.truck_detours, self.detour_retry = {}, {}
        self.pending_detours = {}
        self.quay_returns = {}
        self.return_options, self.return_timings = {}, {}
        self.batch = None
        self.steps = {}
        self.loads = {}
        self.offloaded_orders = set()
        self.cleared_trucks = set()
        self.paired_drives = {}
        self.prepared_seconds = {}
        self.preparation_start = {}
        self.preparing_cranes = {}
        self.boxes = {}
        self.truck_box_sources = {}
        self.truck_numbers = {}
        self.cargo_sources = {}
        self.external_routes = {}
        self.external_trucks = {}
        self.next_routes = {}
        self.yard_handoffs = YardJobHandoffs(self)
        self.handoff_approvals = {}
        self.quay_handoffs = EdgeQuayJobs(self)
        self.quay_lanes = EdgeQuayLanes(self)
        self.quay_approvals = {}
        self.travel_approvals, self.gate_approvals, self.traffic_wait = {}, {}, {}
        self.traffic_conflicts = {}
        self.traffic_time = None
        self.truck_beacons = None
        self.road_index = None
        self.warm_work = None
        self.first_batch_registered = None
        self.prepare_phase = '正在读取停车场、路面和固定障碍物'

    def prepare(self):
        if self.road_executor is not None:
            # None of these survey inputs depend on a mounted crane or truck.
            # Capture USD on the Kit thread, then index while the cranes mount.
            sources = yield from SurveyRoads.capture_inputs(self.stage)
            self.road_index = self.road_executor.submit(
                SurveyRoads, None, sample_m=2., avoid_fixtures=True, sources=sources)
        self.prepare_phase = '正在绑定岸桥和场桥模型'
        yield from super().prepare()

    def prepare_trucks(self):
        self.truck_beacons = TruckBeacons(self.stage, self.layer, self.trucks.root)
        self.prepare_phase = '正在建立停车场、园区路面和障碍物索引'
        if self.road_index is None:
            self.roads = SurveyRoads(self.stage, sample_m=2., avoid_fixtures=True)
        else:
            while not self.road_index.done():
                yield 'waiting'
            self.roads = self.road_index.result()
            self.road_index = None
        self.prepare_phase = '正在标定岸桥车道和堆场停车位'
        records = self.stage.GetPrimAtPath('/World/PortMapData')
        lane_ids = {prim.GetName(): set(str(i) for i in (prim.GetAttribute('iecs:laneIds').Get() or ()))
                    for prim in records.GetChildren() if prim.GetName().startswith('Yard_')}
        self.work_roads = {self.roads.lanes[key].road for ids in lane_ids.values()
                           for key in ids if key in self.roads.lanes}
        self.yard_lanes = {key: lane_ids['Yard_' + site.id] for key, site in self.yard_sites.items()}
        gate_in, gate_out = self.roads.protocol_gate_stops()
        self.stops.update(gate_in=gate_in, gate_out=gate_out)
        self.stops.update(self.roads.protocol_quay_staging_stops())
        yield from self.quay_lanes.prepare()
        self.bay_stops = {}
        transforms = UsdGeom.XformCache()
        for key, site in self.yard_sites.items():
            x, y, z = site.dock
            pose = (x, y, z - self.trucks.deck_height, site.heading)
            if not self.roads.can_connect(pose):
                pose = (*pose[:3], math.remainder(pose[3] + math.pi, math.tau))
            self.stops[key] = pose
            record = records.GetChild('Yard_' + site.id)
            bays = dict(zip(record.GetAttribute('iecs:bayNumbers').Get(),
                            record.GetAttribute('iecs:bayCentersENU').Get()))
            z_stack = record.GetAttribute('iecs:stackRowCenters').Get()[0][2]
            matrix = transforms.GetLocalToWorldTransform(self.stage.GetPrimAtPath(site.rig))
            local = matrix.GetInverse()
            for number, center in bays.items():
                if number % 2:
                    along = local.Transform(Gf.Vec3d(*center, z_stack))[1]
                    if abs(along - site.station) <= JOB_GANTRY_REACH_M:
                        if dock := bay_truck_stop(self, pose, matrix, local, along):
                            self.bay_stops[key, f'{site.id}{number:02}'] = dock
            yield

        if self.scale_profiles:
            from waisi_aiv_parking import parking_homes, in_parking, mark_bays
            self.prepare_phase = '正在标定双侧 AIV 车位和出入口'
            self.parking_test = in_parking
            mark_bays(self.stage, self.layer)
            homes = parking_homes(self.roads)
        else:
            self.parking_test = _in_truck_parking
            homes = self.roads.workbench_parking_homes(GROUPS['AIV'])
        self.stops.update((f'AIV{i:02}', pose) for i, (_, pose) in enumerate(homes, 1))
        if self.road_executor is not None and not self.scale_profiles:
            # The compiler only needs surveyed stops. Registry I/O and the
            # visible truck models can finish while it calculates road legs.
            registered = self.first_batch_registered
            if registered is None or not registered.is_set():
                cancelled = Event()
                preview = EdgeRoadLayout(self)
                self.warm_work = cancelled, self.road_executor.submit(preview.warm_default, cancelled, registered)
        if self.registry:
            self.prepare_phase = '正在绑定设备台账及集卡编号'
            aliases = {f'AIV{i+1:02}': 'aiv' for i in range(GROUPS['AIV'])}
            aliases.update({f'EXT-{i:03}': 'external_truck' for i in range(1, 5)})
            yield from self.registry.prepare(self, aliases)
            yield
        self.prepare_phase = '正在布置 50 辆 AIV 和双侧车位' if self.scale_profiles else '正在绑定停车场集卡模型'
        self.traffic = EdgeRoadTraffic(self.parking_test, reserve_legs=True, planner=self.road_executor)
        self.truck_beacons.retarget(*self.trucks.begin_batch())
        if self.registry:
            self.registry.hide_originals(self.registry.profiles, self.trucks.layer)
        hidden = [path for path, _ in homes if path]
        if self.scale_profiles:
            hidden += [PARKING_PATH + '/' + name for name in ('AGVFleet', 'AIVFleet', 'AGVNumberPaint', 'AIVNumberPaint')]
        else:
            hidden.append(f'{PARKING_PATH}/TruckNumberPaint')
        for path in hidden:
            if self.stage.GetPrimAtPath(path):
                visibility = attribute_spec(self.trucks.layer, Sdf.Path(path).AppendProperty('visibility'),
                                            Sdf.ValueTypeNames.Token)
                visibility.default = UsdGeom.Tokens.invisible
        for i, (path, pose) in enumerate(homes):
            key = f'AIV{i+1:02}'
            x, y, ground, yaw = pose
            profile = self.registry.profiles.get(key) if self.registry else (self.scale_profiles or {}).get(key)
            height = (self.trucks.aiv_deck_height if profile and profile['vehicle_type'] == 'aiv'
                      else self.trucks.deck_height)
            truck = self.trucks.spawn(key, (x, y, ground + height), yaw, instance_body=True,
                                      registry_profile=profile)
            if self.scale_profiles:
                from waisi_aiv_parking import mark_aiv
                with Usd.EditContext(self.trucks.stage, self.trucks.layer):
                    truck.SetDisplayName(profile['display_name'])
                    truck.CreateAttribute('smartPort:simulated', Sdf.ValueTypeNames.Bool).Set(True)
                    truck.CreateAttribute('smartPort:registryNumber', Sdf.ValueTypeNames.String).Set(profile['registry_number'])
                    mark_aiv(self.trucks, key, profile['display_name'])
            self.truck_beacons.mount(key, truck)
            self.paths[key] = self.trucks.path(key)
            yield
        self.truck_beacons.retarget(*self.trucks.publish_batch())
        if self.scale_profiles:
            self.parking_camera = self._parking_camera(homes)

    def _parking_camera(self, homes):
        """Look down the two rows with the service island in the centre."""
        centers = [Gf.Vec3d(*pose[:3]) for _, pose in homes]
        target = sum(centers, Gf.Vec3d(0.)) / len(centers)
        across = Gf.Vec3d(-PARKING_SIN, PARKING_COS, 0.)
        eye = target - 68. * across + Gf.Vec3d(0., 0., 109.)
        with Usd.EditContext(self.stage, self.layer):
            cam = UsdGeom.Camera.Define(self.stage, self.trucks.root + '/AIV_Parking')
            cam.CreateHorizontalApertureAttr(36.)
            cam.CreateVerticalApertureAttr(20.25)
            cam.CreateFocalLengthAttr(32.)
            cam.CreateClippingRangeAttr((.2, 5000.))
            cam.GetPrim().CreateAttribute('smartport:navigationCenter', Sdf.ValueTypeNames.Vector3d).Set(target)
            cam.GetPrim().CreateAttribute('smartport:navigationRadius', Sdf.ValueTypeNames.Double).Set(72.)
            cam.GetPrim().CreateAttribute('smartport:navigationPanRadius', Sdf.ValueTypeNames.Double).Set(85.)
            cam.AddTransformOp().Set(Gf.Matrix4d().SetLookAt(eye, target, Gf.Vec3d.ZAxis()).GetInverse())
        return str(cam.GetPath())

    def index_orders(self, batch):
        # The gateway replaces this published immutable snapshot on progress.
        if batch is self.batch:
            return
        self.batch = batch
        self.steps = {(order['id'], step['device'], step['operation']): step
                      for order in (batch or {}).get('orders', ()) for step in order.get('steps', ())}
        loads = {order['vehicle']: order['container'] for order in (batch or {}).get('orders', ())
                 if order.get('vehicle') and order.get('location') == order['vehicle']
                 and order['id'] not in self.offloaded_orders}
        for key in self.loads.keys() | loads.keys():
            if self.loads.get(key) != loads.get(key):
                self.show_load(key, loads.get(key))
        self.loads = loads

    def bind_cargo_model(self, cargo, container, *, truck=False):
        # Gate imports arrive on an external truck carrying a standard ISO20.
        mesh_path = self.cargo_sources.get(container, MODELS + '/C20_' + PAINTS[0])
        if not self.stage.GetPrimAtPath(mesh_path):
            raise ValueError(f'场景缺少库存箱模型 {mesh_path}')
        template = self.trucks.root + '/JobBoxModels/M' + mesh_path.encode('utf-8').hex()
        with Usd.EditContext(self.stage, self.layer):
            if not self.stage.GetPrimAtPath(template):
                proto = self.stage.CreateClassPrim(template)
                parent = proto.GetPath()
                if mesh_path.endswith('/Geometry'):
                    # Ship stock is centered vertically. Vehicle and hoist
                    # transforms use the bottom plane as their cargo datum.
                    seat = UsdGeom.Xform.Define(self.stage, parent.AppendChild('FromShipCenter'))
                    seat.AddTranslateOp().Set(Gf.Vec3d(0., 0., 2.591 / 2.))
                    parent = seat.GetPath()
                geom = self.stage.OverridePrim(parent.AppendChild('Geometry'))
                geom.GetReferences().SetReferences([Sdf.Reference('', mesh_path)])
        paint = (self.stage.GetPrimAtPath(mesh_path).GetParent().GetAttribute('ship:geometryPath').Get()
                 if mesh_path.endswith('/Geometry') else mesh_path)
        # Crane transfers own a moving frame. On the truck the shared box
        # instance and its stencil are siblings mounted on the same seat.
        parent = cargo.GetPath().GetParentPath() if truck else cargo.GetPath()
        model = cargo.GetPrim() if truck else UsdGeom.Xform.Define(self.stage, parent.AppendChild('Body')).GetPrim()
        model.GetReferences().SetReferences([Sdf.Reference('', template)])
        model.SetInstanceable(True)
        return number_box(self.stage, parent, container, 20, paint or '')

    def _prepare_truck_box(self, key, container):
        # An empty seat can carry a hidden prototype without claiming custody.
        # A custom manifest can reuse the same vehicle with a different model.
        with Usd.EditContext(self.stage, self.layer):
            if key not in self.boxes:
                truck = self.trucks.vehicles[key]
                # Protocol moves always use the front 20 ft slot. Change
                # only this instance, leaving the 40 ft fleet untouched.
                locks = truck['prim'].GetChild('Body').GetVariantSet('deckLocks')
                if 'ISO20Front' in locks.GetVariantNames():
                    locks.SetVariantSelection('ISO20Front')
                cargo = UsdGeom.Xform.Define(self.stage, truck['prim'].GetPath().AppendChild('ProtocolLoad'))
                cargo.CreateVisibilityAttr().Set(UsdGeom.Tokens.invisible)
                cargo.GetPrim().CreateAttribute('iecs:container', Sdf.ValueTypeNames.String).Set('')
                yaw = truck['heading']
                seat = self.trucks.short_slot_forward('front')
                floor = truck['floor'] + Gf.Vec3d(math.cos(yaw)*seat, math.sin(yaw)*seat, 0.)
                matrix = (Gf.Matrix4d(1).SetRotate(Gf.Rotation(Gf.Vec3d.ZAxis(), math.degrees(yaw)+90.))
                          * Gf.Matrix4d(1).SetTranslate(floor) * truck['pose'].GetInverse())
                cargo.AddTransformOp().Set(matrix)
                self.boxes[key] = cargo
            cargo = self.boxes[key]
            source = (self.cargo_sources.get(container), container)
            if self.truck_box_sources.get(key) != source:
                label = self.bind_cargo_model(cargo, container, truck=True)
                if key not in self.truck_numbers:
                    label.AddTransformOp().Set(cargo.GetLocalTransformation())
                    self.truck_numbers[key] = label.CreateVisibilityAttr(UsdGeom.Tokens.invisible)
                self.truck_box_sources[key] = source

    def show_load(self, key, container):
        if container:
            self._prepare_truck_box(key, container)
        elif key not in self.boxes:
            return
        cargo = self.boxes[key]
        visibility = UsdGeom.Tokens.inherited if container else UsdGeom.Tokens.invisible
        identity = cargo.GetPrim().GetAttribute('iecs:container')
        visible = cargo.GetVisibilityAttr()
        if identity.Get() == (container or '') and visible.Get() == visibility:
            return
        with Usd.EditContext(self.stage, self.layer), Sdf.ChangeBlock():
            cargo.GetPrim().SetDisplayName(container or '空载')
            identity.Set(container or '')
            visible.Set(visibility)
            self.truck_numbers[key].Set(visibility)

    def truck_route(self, row):
        key = row['id']
        step = self.steps.get((row.get('orderId'), key, row['operation']), {})
        def station(which):
            device = row.get(which + 'Device') or step.get(which + '_device')
            device = self.order_station(row.get('orderId'), device)
            if device in self.stops:
                return device
            location = row.get(which, '')
            if location in self.stops:
                return location
            if (row['operation'], which) in (('stage', 'source'), ('approach', 'source'), ('return', 'target')):
                return key
            return None
        source, target = station('source'), station('target')
        if not (source and target):
            raise ValueError('等待已派工步的两端设备映射')
        command = row['runId'], row['commandId']
        prior = self.truck_commands.get(key)
        if prior and prior[0] == command:
            source = prior[1]
        elif prior and row['operation'] in ('stage', 'approach') and source == key:
            source = prior[2]
        leg = self.prepare_leg(source, target)
        if row.get('return_lane'):
            leg = self.return_options[row['commandId']][row['return_lane']]
        leg = self.truck_detours.get(command, leg)
        self.truck_commands[key] = command, source, target
        return source, target, leg

    def truck_pose(self, row, progress):
        _, target, leg = self.truck_route(row)
        x, y, ground, yaw = leg.pose_at_progress(progress) if leg else self.stops[target]
        return Gf.Vec3d(x, y, ground + self.trucks.deck_height_for(row['id'])), yaw

    def prepare_layout(self, batch, timings, gates, *, executor=None, warmed=None):
        self.prepare_phase = '正在校准场桥交接位置'
        if self.scale_profiles:
            self.yard_stations = {}
        self.bind_external_trucks(batch)
        yield from self.yard_handoffs.prepare(batch, timings)
        self.prepare_phase = ('正在校验 AIV 停车区、岸桥和堆场之间的路线' if self.scale_profiles
                              else '正在计算停车场、岸桥及东南闸口路线，完成校验后派车')
        plan = EdgeRoadLayout(self)
        def prepare_batch():
            yield from plan.prepare_roads(batch, timings, gates)
            plan.navigation = {}
            for job in batch['orders']:
                vehicle = job.get('vehicle')
                if not vehicle:
                    continue
                prior = plan.truck_commands.get(vehicle)
                origin = prior[2] if prior else vehicle
                for step in job['steps']:
                    if step['device'] != vehicle:
                        continue
                    command = step['command_id']
                    if step['operation'] == 'stage' and command not in plan.stage_assignments:
                        continue
                    target = plan.stage_assignments.get(command) or plan.order_station(job['id'], step['target_device'])
                    direct = vehicle if step['operation'] == 'approach' else origin
                    if prior and step['operation'] == 'approach':
                        direct = prior[2]
                    routes = {}
                    for name, source in (('direct', direct), ('staged', origin)):
                        if source != target and (name == 'direct' or source != direct):
                            routes[name] = wire_path(plan.prepare_leg(source, target))
                    for name, leg in plan.return_options.get(command, {}).items():
                        if name != 'direct':
                            routes[name] = wire_path(leg)
                    plan.navigation[command] = routes
                    origin = target
                    yield
        work = prepare_batch()
        if executor is None:
            yield from work
        else:
            cancelled = Event()
            def calculate():
                if warmed is not None:
                    try:
                        cached = warmed.result()
                    except (KeyError, ValueError):
                        # A custom manifest can still run on a scene that
                        # cannot accommodate the default demonstration batch.
                        pass
                    else:
                        plan.roads = cached.roads
                        plan.legs = {pair: leg for pair, leg in cached.legs.items()
                                     if all(plan.stops.get(k) == cached.stops[k] for k in pair)}
                        plan.traffic.reservations.reuse_routes(
                            cached.traffic.reservations, (leg for leg in plan.legs.values() if isinstance(leg, RouteLeg)))
                for _ in work:
                    if cancelled.is_set():
                        break
            future = executor.submit(calculate)
            try:
                while not future.done():
                    yield 'waiting'
                future.result()
            finally:
                cancelled.set()
                future.cancel()

        self.offloaded_orders.clear()
        self.cleared_trucks.clear()
        self.quay_approvals.clear()
        self.detour_retry.clear()
        for work in self.pending_detours.values():
            work.cancel()
        self.pending_detours.clear()
        self.quay_returns.clear()
        self.truck_detours.clear()
        self.navigation = plan.navigation
        self.return_options, self.return_timings = plan.return_options, plan.return_timings
        self.roads = plan.roads
        self.stops.update(plan.stops)
        self.legs.update(plan.legs)
        self.quay_lanes.assigned = plan.quay_lanes.assigned
        self.traffic.reservations = plan.traffic.reservations
        self.next_routes, self.external_routes = plan.next_routes, plan.external_routes
        self.staged_timings, self.stage_assignments = plan.staged_timings, plan.stage_assignments
        self.prepare_phase = '正在校准岸桥船上箱位和吊具行程'
        yield from self.quay_handoffs.prepare(batch, timings)
        self.paired_drives.clear()
        self.prepared_seconds.clear()
        self.preparation_start.clear()
        self.preparing_cranes.clear()
        if batch.get('coordinated'):
            for order in batch['orders']:
                for drive, lift in zip(order['steps'], order['steps'][1:]):
                    if (drive['operation'], lift['operation']) in (('approach', 'pick'), ('transport', 'place')):
                        self.paired_drives[drive['command_id']] = (order['id'], drive['device'], lift)
        # Ship and yard stock identities are now known. Share the layout
        # generator's frame budget so pickups need no scene graph rebuilds.
        self.prepare_phase = '正在准备交接箱模型'
        prepared = set()
        for order in batch['orders']:
            self.yard_handoffs.prepare_box(order)
            key = order.get('vehicle')
            if not key and (key := order.get('external_vehicle')) and key not in self.external_trucks:
                entry = self.external_routes[order['id']]['entry']
                x, y, ground, yaw = entry.samples[0]
                self._spawn_external(key, (x, y, ground + self.trucks.deck_height), yaw, hidden=True)
                yield
            if key and key not in prepared:
                if key not in self.boxes or self.boxes[key].GetVisibilityAttr().Get() == UsdGeom.Tokens.invisible:
                    self._prepare_truck_box(key, order['container'])
                prepared.add(key)
            yield

    def bind_external_trucks(self, batch):
        if self.registry:
            self.registry.bind({key: 'external_truck' for order in batch.get('orders', ())
                                if (key := order.get('external_vehicle'))})

    def prepare_external_routes(self, batch):
        self.bind_external_trucks(batch)
        yield from super().prepare_external_routes(batch)

    def _waiting_departures(self, orders, gates):
        departures = {}
        for order in orders:
            key = order.get('vehicle') or order.get('external_vehicle')
            progress = self.traffic.progress.get(key)
            if not progress or progress.fraction < 1. or order['status'] != 'running':
                continue
            if 'vehicle' in order:
                active = None
                for step in order['steps']:
                    if step['device'] != key:
                        continue
                    if active:
                        pair = tuple(self.order_station(order['id'], step[field])
                                     for field in ('source_device', 'target_device'))
                        if active['operation'] == 'stage':
                            pair = self.stage_assignments.get(active['command_id'], active['target_device']), pair[1]
                        if route := self.legs.get(pair):
                            departures[key] = route
                        break
                    if progress.token == ('AIV', step.get('command_id')):
                        active = step
            elif gates.get(order['id'], {}).get('leg') == 'entry':
                if route := self.external_routes.get(order['id'], {}).get('exit'):
                    departures[key] = route
        return departures

    def _quay_bypass(self, key, command, progress, destination, carriageway, poses, now):
        token, route = command.token, command.route
        distance = progress.distance
        if work := self.pending_detours.get(token):
            if not work.done():
                return None
            del self.pending_detours[token]
            candidate = work.result()
            # The truck can continue advancing while the worker searches.
            # Discard a passed junction, a moved queue or a newly blocked lane.
            if (candidate and candidate.original is route and distance <= candidate.join
                    and quay_blocked(route, distance, carriageway, poses, key, 97.)
                    and not quay_blocked(candidate, distance, carriageway, poses, key, 85. + candidate.join - distance)):
                return candidate
        retry_at, previous = self.detour_retry.get(token, (0., None))
        if not carriageway or now < retry_at:
            return None
        x, y = route.pose(distance)[:2]
        nearby = tuple((other, p) for other, p in poses.items()
                       if other != key and math.hypot(p[0]-x, p[1]-y) < 125.)
        situation = route, distance, nearby
        self.detour_retry[token] = now + 2., situation
        if situation == previous:
            return None
        if self.road_executor is None:
            return blocked_quay_detour(self.roads, route, distance, destination, carriageway, poses, key)
        if not quay_blocked(route, distance, carriageway, poses, key, 97.):
            return None
        # Leave the render loop free. Plan a little ahead for a moving truck,
        # but start exactly at the current pose for a stationary one.
        join = min(route.length, distance + 12.) if key in self.traffic.moving else distance
        self.pending_detours[token] = self.road_executor.submit(
            plan_quay_bypass, self.roads, route, join, destination, carriageway, poses.copy(), key)
        return None

    def advance_traffic(self, state):
        self.travel_approvals, self.gate_approvals, self.traffic_wait = {}, {}, {}
        commands = {}
        starts_at_handoff = {}
        batch = state.get('job_batch') or {}
        orders = batch.get('orders', ())
        stopped = {order['id'] for order in orders if order['status'] in STOPPED_ORDERS or order['status'] == 'completed'}
        for row in state['devices']:
            if (row['role'] != 'AIV' or not row.get('online') or row['status'] == 'fault'
                    or (batch.get('run_id') and row.get('runId') != batch['run_id'])
                    or row.get('orderId') in stopped
                    or 'requested_progress' not in row or not row.get('commandId')):
                continue
            key = row['id']
            try:
                source, target, leg = self.truck_route(row)
            except ValueError as error:
                self.scene_faults[key] = str(error)
                continue
            self.scene_faults.pop(key, None)
            parking = 'leave' if source == key else 'arrive' if target == key else ''
            commands[key] = RoadCommand(('AIV', row['commandId']), leg,
                                        row['requested_progress'], row['duration_s'], parking,
                                        handoff=target != key, next_route=self.next_routes.get(row['commandId']),
                                        egress=source != key and row['operation'] in ('transport', 'return'))
            if source != key and leg:
                prior = self.traffic.progress.get(key)
                if not prior or prior.token != commands[key].token or prior.fraction < 1.:
                    starts_at_handoff[key] = leg
        gates = state.get('gate_motions') or {}
        for order in orders:
            motion = gates.get(order['id'])
            if (order['id'] in stopped or not motion or 'requested_progress' not in motion
                    or motion['leg'] == 'exit' and motion['done']):
                continue
            route = self.external_routes[order['id']][motion['leg']]
            key = order['external_vehicle']
            commands[key] = RoadCommand(('gate', order['id'], motion['leg']), route, motion['requested_progress'],
                                        motion['duration_s'], handoff=motion['leg'] == 'entry',
                                        next_route=self.external_routes[order['id']]['exit'] if motion['leg'] == 'entry' else None,
                                        egress=motion['leg'] == 'exit')
            if motion['leg'] == 'exit':
                starts_at_handoff[key] = route
        if not commands and not hasattr(self, 'traffic'):
            return
        now = state.get('elapsed_s', 0.)
        seconds = max(0., min(now - self.traffic_time, .25 * state.get('speed', 1.))) if self.traffic_time is not None else 0.
        self.traffic_time = now
        poses = {key: (*actor['floor'][:2], actor['floor'][2] - self.trucks.deck_height_for(key), actor['heading'])
                 for key, actor in self.trucks.vehicles.items()
                 if key in self.paths or self.external_trucks.get(key) is not None}
        rows = {row['id']: row for row in state['devices'] if row['role'] == 'AIV'}
        for key, command in tuple(commands.items()):
            row = rows.get(key)
            progress = self.traffic.progress.get(key)
            if not row or row['operation'] not in ('return', 'transport') or not command.route:
                continue
            if not progress or progress.token != command.token or progress.fraction >= 1.:
                continue
            source, target = self.truck_commands[key][1:]
            carriageway = self.roads._quay_docks.get(self.stops[source])
            detour = self._quay_bypass(key, command, progress, self.stops[target], carriageway, poses, now)
            if detour:
                self.truck_detours[(row['runId'], row['commandId'])] = detour
                commands[key] = RoadCommand(command.token, detour, command.requested, command.duration,
                                            command.parking, command.handoff, command.next_route, command.egress)
                # Reclaim the changed path before moving along it.
                progress.admitted, progress.egress = False, ()
                starts_at_handoff[key] = detour
        departures = self._waiting_departures(orders, gates)
        departures.update(starts_at_handoff)
        if getattr(self, '_aiv_replans', None):
            from waisi_aiv_replan import apply_replans
            apply_replans(self, rows, commands, poses, departures, now)
        for key, actual in self.traffic.step(commands, poses, seconds, departures).items():
            route = commands[key].route
            if commands[key].parking == 'arrive' and hasattr(route, 'bridge_x'):
                task = actual.token[1]
                record = self.quay_returns.setdefault(task, dict(
                    vehicle=key, start_s=now, planned_x=round(route.bridge_x, 1), wait_s=0.))
                if 'crossing_x' not in record:
                    x, y = quay_coordinates(route.pose(actual.distance)[:2])
                    if y < 700.:
                        record.update(crossing_x=round(x, 1), elapsed_s=round(now-record['start_s'], 2))
                    elif key not in self.traffic.moving and actual.waiting:
                        record['wait_s'] += seconds
                        record['last_wait'] = actual.waiting
            if actual.waiting:
                self.traffic_wait[key] = actual.waiting
            if not actual.admitted:
                continue
            if actual.token[0] == 'gate':
                self.gate_approvals[actual.token[1:]] = actual.fraction
            else:
                self.travel_approvals[actual.token[1]] = actual.fraction

    def _spawn_external(self, key, deck, yaw, *, hidden=False):
        profile = self.registry.profiles.get(key) if self.registry else None
        prim = self.trucks.spawn(key, deck, yaw, instance_body=True, registry_profile=profile)
        self.truck_beacons.mount(key, prim)
        with Usd.EditContext(self.stage, self.layer):
            if not profile:
                prim.CreateAttribute('vehicle:type', Sdf.ValueTypeNames.String, custom=True).Set('external_truck')
                record = self.stage.GetPrimAtPath('/World/PortMapData/Equipment/' + prim.GetName())
                record.SetDisplayName(key)
            if hidden:
                # A prepared truck is neither visible nor a traffic obstacle
                # until the gate controller admits its entry.
                UsdGeom.Imageable(prim).MakeInvisible()
                self.external_trucks[key] = None

    def apply_external_traffic(self, state):
        motions = state.get('gate_motions') or {}
        if not motions and not self.external_trucks:
            return 0
        orders = (state.get('job_batch') or {}).get('orders', ())
        active = {}
        stopped = set()
        for order in orders:
            truck = order.get('external_vehicle')
            if truck and order['status'] in STOPPED_ORDERS:
                stopped.add(truck)
                continue
            motion = motions.get(order['id'])
            legs = self.external_routes.get(order['id'])
            if motion and 'requested_progress' in motion:
                approved = self.gate_approvals.get((order['id'], motion['leg']))
                if approved is None and not motion['done']:
                    continue
                if approved is not None:
                    motion = dict(motion, progress=approved)
            if truck and motion and legs and not (motion['leg'] == 'exit' and motion['done']):
                active[truck] = (order, motion, legs[motion['leg']])
        updated = 0
        for key in self.external_trucks.keys() - active.keys() - stopped:
            if self.external_trucks[key] is not None:
                self.show_load(key, None)
                with Usd.EditContext(self.stage, self.layer):
                    UsdGeom.Imageable(self.trucks.vehicles[key]['prim']).MakeInvisible()
                self.external_trucks[key] = None
                updated += 1
        moves = []
        for key, (order, motion, leg) in active.items():
            progress = motion['progress']
            # A gate motion can be visible before the next order snapshot.
            # Never put a box already lifted by an RTG back on the chassis.
            container = (order['container'] if order['location'] == key
                         and order['id'] not in self.offloaded_orders else None)
            previous = self.external_trucks.get(key)
            sample = (order['id'], motion['leg'], progress, container)
            if previous == sample:
                continue
            x, y, ground, yaw = leg.pose_at_progress(progress)
            deck = (x, y, ground + self.trucks.deck_height)
            if key not in self.external_trucks:
                self._spawn_external(key, deck, yaw)
            else:
                if previous is None:
                    with Usd.EditContext(self.stage, self.layer):
                        UsdGeom.Imageable(self.trucks.vehicles[key]['prim']).MakeVisible()
                moves.append((key, deck, yaw))
            if (previous[-1] if previous else None) != container:
                self.show_load(key, container)
            self.external_trucks[key] = sample
            updated += 1
        if moves:
            with Sdf.ChangeBlock():
                for key, deck, yaw in moves:
                    self.trucks.move(key, deck, yaw)
        return updated

    def _commit_poses(self, trucks, yard_changed=False, quay_changed=False):
        # Only existing Sdf specs are written here. Route lookup, contact
        # checks, loading cargo and creating prims must stay outside the block.
        with Sdf.ChangeBlock():
            for key, pose, yaw, sample in trucks:
                self.trucks.move(key, pose, yaw)
                self.last[key] = sample
            if yard_changed:
                self.yard_instances.flush()
            if quay_changed:
                self.quay.flush()

    def _preposition(self, state):
        """Overlap an admitted journey with empty hook travel on its reserved crane."""
        self.preparing_cranes.clear()
        batch = state.get('job_batch') or {}
        if not self.paired_drives or batch.get('status') != 'running' or state.get('status') == 'paused':
            return 0, 0
        active = {j['id'] for j in batch['orders'] if j['status'] == 'running'}
        devices = {r['id']: r for r in state['devices']}
        yard = quay = 0
        for row in devices.values():
            cmd = row.get('commandId')
            if (cmd not in self.paired_drives or row.get('runId') != batch['run_id']
                    or not row.get('online') or row['status'] != 'running'
                    or self.travel_approvals.get(cmd, 0.) <= 0.):
                continue
            order, truck, step = self.paired_drives[cmd]
            key, lift = step['device'], step['command_id']
            crane = devices.get(key)
            if (row['id'] != truck or row.get('orderId') != order or order not in active
                    or not crane or not crane.get('online') or crane['status'] not in ('idle', 'done')
                    or crane.get('commandId') == lift or key in self.preparing_cranes):
                continue
            prior = self.prepared_seconds.get(lift, 0.)
            now = state['elapsed_s']
            seconds = max(prior, now - self.preparation_start.setdefault(lift, now))
            if lift in self.yard_handoffs.commands:
                applied, end = self.yard_handoffs.preposition(lift, seconds)
                yard += int(applied > prior)
            elif lift in self.quay_handoffs.plans:
                applied, end = self.quay_handoffs.preposition(lift, seconds)
                quay += int(applied > prior)
            else:
                continue
            self.prepared_seconds[lift] = applied
            self.preparing_cranes[key] = dict(order=order, vehicle=truck, ready=applied >= end)
        return yard, quay

    def apply_jobs(self, state):
        self.index_orders(state.get('job_batch'))
        run = (state.get('job_batch') or {}).get('run_id')
        self.advance_traffic(state)
        changed = self.apply_external_traffic(state)
        yard_changed, quay_changed = self._preposition(state)
        trucks = []
        for row in state['devices']:
            # A new layout can precede the next HTTP readback from an idle
            # truck. Its old lane belongs to the previous batch.
            if (not row.get('online') or not row.get('commandId') or row['status'] == 'fault'
                    or (run and run != row.get('runId'))):
                continue
            key, operation, progress = row['id'], row['operation'], row['progress']
            if trucks and row['role'] != 'AIV':
                # Preserve readback order if a crane checks contact after a
                # truck has reached its dock in this same frame.
                self._commit_poses(trucks)
                trucks.clear()
            if row['role'] == 'RTG' and row['commandId'] in self.yard_handoffs.commands:
                try:
                    yard_changed += self.yard_handoffs.advance(row)
                except ValueError as error:
                    self.scene_faults[key] = str(error)
                else:
                    self.scene_faults.pop(key, None)
                    if operation == 'place':
                        command = row['commandId']
                        handoffs = self.yard_handoffs
                        timeline = handoffs.active[command][1]
                        elapsed = handoffs.applied_time[command]
                        if elapsed >= timeline[4]:
                            self.offloaded_orders.add(handoffs.commands[command][0]['id'])
                        if elapsed >= timeline[5]:
                            self.cleared_trucks.add(command)
            elif row['role'] == 'STS' and row['commandId'] in self.quay_handoffs.plans:
                try:
                    fraction, updated = self.quay_handoffs.apply(row)
                except ValueError as error:
                    self.scene_faults[key] = str(error)
                else:
                    self.quay_approvals[row['commandId']] = fraction
                    if operation == 'place':
                        plan = self.quay_handoffs.plans[row['commandId']]
                        if fraction >= plan['stops'][4]:
                            self.offloaded_orders.add(plan['order']['id'])
                        if fraction >= plan['stops'][5]:
                            self.cleared_trucks.add(row['commandId'])
                    quay_changed += updated
                    self.scene_faults.pop(key, None)
            elif operation in ('stage', 'approach', 'transport', 'return') and row['role'] == 'AIV':
                if 'requested_progress' in row:
                    progress = self.travel_approvals.get(row['commandId'])
                    if progress is None:
                        continue
                sample = row['runId'], row['commandId'], progress
                if self.last.get(key) == sample:
                    continue
                try:
                    pose, yaw = self.truck_pose(row, progress)
                except ValueError as error:
                    self.scene_faults[key] = str(error)
                    continue
                self.scene_faults.pop(key, None)
                trucks.append((key, pose, yaw, sample))
                changed += 1
        if trucks or yard_changed or quay_changed:
            self._commit_poses(trucks, yard_changed, quay_changed)
        if self.truck_beacons:
            self.truck_beacons.update(state, self.traffic_wait, self.travel_approvals, self.gate_approvals)
        return changed + yard_changed + quay_changed


class SurveyEdgeJobRuntime(SurveyEdgeFleetRuntime):
    scene_type = EdgeJobScene
    protocol_jobs = True
    initial_speed = 1.

    def __init__(self, stage, *, subscribe=True, guard=None, fleet=None, registry_store=None, aiv_only=False):
        from waisi_aiv_inspector import AivInspector
        self.inspector = AivInspector()
        self.inspector_error = ''
        self.guidance = None
        self.auto_follow = False
        fleet = YardDeviceFleet(aiv_only=aiv_only) if fleet is None else fleet
        self.aiv_only = getattr(fleet, 'aiv_only', False)
        self.campaign = None
        self.show_parking = self.aiv_only and subscribe
        if self.aiv_only:
            from iecs_edge_order_plan import AIV_GROUPS
            from iecs_aiv_campaign import AivCampaign
            self.groups = AIV_GROUPS
            self.campaign = AivCampaign()
            self.initial_speed = 20.
        fleet.layout_required = True
        self.layout_work = None
        self.local_dispatch = None
        self.report_error = ''
        self.port_start = None
        self.phase = None
        self.phase_since = time.monotonic()
        self.last_scene_tick = self.phase_since
        self.max_tick_gap = 0.
        self.road_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='IECS route planning')
        if registry_store is None and subscribe and not self.aiv_only:
            registry_store = DeviceStore()
        super().__init__(stage, subscribe=subscribe, guard=guard, fleet=fleet,
                         scene_options=dict(registry_store=None if self.aiv_only else registry_store,
                                            scale_profiles=fleet.registry_devices if self.aiv_only else None,
                                            road_executor=self.road_executor if subscribe else None))

    def dispatch_jobs(self):
        """Use the same loopback registration, commands and receipts as the external CLI."""
        from http.client import HTTPException
        from iecs_edge_orders import OrderDispatcher, HTTPError
        state = self.fleet.snapshot()
        if (self.closed or self.last_error or self.setup is not None or not state['ready']
                or state['online'] != sum(self.groups.values())):
            raise ValueError(f'请等待 {sum(self.groups.values())} 台设备全部在线')
        if self.fleet.owner or self.local_dispatch:
            raise ValueError('已有 IECS 批次正在执行，请勿重复派单')
        if state['status'] != 'running':
            raise ValueError('请先恢复设备运行')
        if self.campaign and self.campaign.status in ('completed', 'stopped'):
            from iecs_aiv_campaign import AivCampaign
            self.campaign = AivCampaign()
        manifest = self.campaign.next_manifest() if self.campaign else None
        dispatch = OrderDispatcher(state, manifest, gateway_port=self.fleet.port, token=self.fleet.token)
        try:
            dispatch.start()
        except (OSError, HTTPError, HTTPException, ValueError) as exc:
            dispatch.close()
            raise ValueError(f'作业登记失败，{exc}') from exc
        self.report_error = ''
        self.local_dispatch = dispatch
        if self.campaign:
            self.campaign.started(dispatch.run_id)
        self.publish()

    def _finish_local_dispatch(self):
        from iecs_edge_orders import write_report
        dispatch, self.local_dispatch = self.local_dispatch, None
        dispatch.close()
        state = dispatch.snapshot()
        state['prepositioned_s'] = dict(self.scene.prepared_seconds)
        if self.campaign:
            returned = (not self.scene.loads and not self.scene.scene_faults and
                        all(self.scene.truck_commands.get(job['vehicle'], (None,))[-1] == job['vehicle']
                            and math.dist(self.scene.trucks.deck(job['vehicle'])[:2],
                                          self.scene.stops[job['vehicle']][:2]) < .06
                            for job in state['orders']))
            self.campaign.finish_wave(state, returned=returned)
        try:
            if self.campaign:
                write_report(state, self.campaign.directory / (dispatch.run_id + '.json'))
                self.campaign.save()
            else:
                write_report(state)
        except OSError as exc:
            self.report_error = f'批次报告保存失败，{exc}'
            if self.campaign:
                self.campaign.status, self.campaign.error = 'failed', self.report_error

    def _release(self):
        if self.aiv_only and self.subscription and getattr(self.scene, 'parking_camera', None):
            from omni.kit.viewport.utility import get_active_viewport
            viewport = get_active_viewport()
            if viewport and str(viewport.camera_path) == self.scene.parking_camera:
                viewport.camera_path = '/World/Port_Overview'
        if self.local_dispatch:
            self._finish_local_dispatch()
        if self.layout_work:
            self.layout_work[1].close()
            self.layout_work = None
        try:
            super()._release()
        finally:
            if self.scene.warm_work:
                self.scene.warm_work[0].set()
                self.scene.warm_work = None
            self.road_executor.shutdown(wait=False, cancel_futures=True)

    def _begin_setup(self):
        self.fleet.binding_started_at = self.phase_since
        self.scene.first_batch_registered = self.fleet.first_batch_registered
        # Registration can overlap Kit mounting. The gateway admits motion
        # only after finish_layout validates this batch's actual stops.
        self.fleet.staging_stops = tuple(sorted(QUAY_STAGING_LANES))
        self._report_phase(self.scene.prepare_phase, mapped=True)
        self.port_start = self.executor.submit(self.fleet.start)
        if self.scene.registry:
            self.scene.registry.executor = self.executor

    def _report_phase(self, phase, *, mapped=False):
        now = time.monotonic()
        self.max_tick_gap = max(self.max_tick_gap, now - self.last_scene_tick)
        self.last_scene_tick = now
        if self.phase != phase:
            if self.phase:
                print(f'[IECS] {self.phase}，耗时 {now - self.phase_since:.1f} 秒，'
                      f'最长工作台更新间隔 {self.max_tick_gap:.2f} 秒', flush=True)
            self.phase, self.phase_since = phase, now
            self.max_tick_gap = 0.
        self.fleet.publish_scene_status(phase, len(self.scene.paths) if mapped else None,
                                        sum(self.groups.values()) if mapped else None)

    def advance(self, dt):
        if self.local_dispatch and self.local_dispatch.done.is_set():
            self._finish_local_dispatch()
        if self.port_start is not None and self.port_start.done():
            self.port_start.result()
        super().advance(dt)
        if self.show_parking and self.setup is None and getattr(self.scene, 'parking_camera', None):
            from omni.kit.viewport.utility import get_active_viewport
            if viewport := get_active_viewport():
                viewport.camera_path = self.scene.parking_camera
                self.show_parking = False
        if (self.campaign and self.campaign.status == 'running' and not self.local_dispatch
                and not self.closed and not self.last_error and not self.paused and not self.command):
            try:
                self.dispatch_jobs()
            except (ValueError, OSError) as exc:
                self.campaign.status, self.campaign.error = 'failed', str(exc)
                self.publish()
        if self.setup is not None and not self.closed:
            self._report_phase(self.scene.prepare_phase, mapped=True)

    def _start(self):
        self.fleet.binding_finished_at = time.monotonic()
        self.fleet.staging_stops = tuple(sorted(key for key in self.scene.stops if key.startswith('QSTAGE-')))
        if self.port_start is None:
            self.fleet.start()
        else:
            self.port_start.result()
        if self.fleet.snapshot()['speed'] != self.speed:
            self.fleet.control('speed', speed=self.speed)

    def ground_display(self):
        if self.guidance is None:
            from waisi_aiv_guidance import AivGuidance
            self.guidance = AivGuidance(self.scene)
        return self.guidance

    def _apply_readback(self, state):
        layout = state.get('job_layout') or {}
        batch = state.get('job_batch') or {}
        if layout.get('status') == 'preparing' and batch.get('status') not in ('failed', 'cancelled', 'completed'):
            run = layout['run_id']
            if not self.layout_work or self.layout_work[0] != run:
                if self.layout_work:
                    self.layout_work[1].close()
                timings, gates = {}, {}
                warmed = None
                if self.scene.warm_work:
                    cancelled, warmed = self.scene.warm_work
                    cancelled.set()
                    self.scene.warm_work = None
                work = self.scene.prepare_layout(batch, timings, gates, executor=self.road_executor, warmed=warmed)
                self.layout_work = run, work, timings, gates
            _, work, timings, gates = self.layout_work
            try:
                deadline = time.perf_counter() + .004
                while next(work) != 'waiting' and time.perf_counter() < deadline:
                    pass
            except StopIteration:
                if self.scene.registry:
                    self.fleet.registry_devices = self.scene.registry.state(self.scene.paths)
                self.fleet.finish_layout(run, timings, gates,
                                         traffic_conflicts=getattr(self.scene, 'traffic_conflicts', {}),
                                         quay_lanes=self.scene.quay_lanes.numbers(),
                                         staged_timings=self.scene.staged_timings,
                                         stage_assignments=self.scene.stage_assignments, navigation=self.scene.navigation,
                                         return_timings=self.scene.return_timings)
                self.layout_work = None
            except (KeyError, ValueError) as error:
                self.fleet.finish_layout(run, {}, {}, f'联测路线校验失败：{error}')
                self.layout_work = None
            self._report_phase(self.scene.prepare_phase)
            # The gateway rejects movement until this batch has a complete
            # layout. Preserve the previous scene pose while it is preparing.
            return 0
        if self.layout_work:
            self.layout_work[1].close()
            self.layout_work = None
        waiting = '50 辆 AIV 已停靠，等待开始 1,000 单测试' if self.aiv_only else '等待 IECS 作业脚本'
        self._report_phase(waiting if not batch else '正在同步作业设备和车辆位置')
        changed = self.scene.apply_jobs(state)
        # Sample at scene time even when a browser isn't open. A display
        # failure must never prevent the equipment acknowledgement below.
        try:
            self.inspector.update(self.scene, state)
            self.inspector_error = ''
        except Exception as exc:
            if not self.inspector_error:
                logging.getLogger(__name__).exception('AIV telemetry unavailable')
            self.inspector_error = str(exc)
        run = (state.get('job_batch') or {}).get('run_id')
        approvals = (getattr(self.scene, 'travel_approvals', {}) |
                     getattr(self.scene, 'handoff_approvals', {}) |
                     getattr(self.scene, 'quay_approvals', {}))
        traffic = getattr(self.scene, 'traffic', None)
        self.fleet.acknowledge_scene(run, approvals, getattr(self.scene, 'gate_approvals', {}),
                                     cleared_trucks=getattr(self.scene, 'cleared_trucks', ()),
                                     prepositioned=self.scene.prepared_seconds,
                                     quay_returns=getattr(self.scene, 'quay_returns', None),
                                     waits={k: display_wait(v, self.fleet.registry_devices) for k, v in self.scene.traffic_wait.items()},
                                     moving=len(traffic.moving) if traffic else 0,
                                     moving_ids=traffic.moving if traffic else ())
        return changed

    def _external_state(self, state):
        external = super()._external_state(state)
        fleet = external['fleet_76']
        batch = fleet.pop('job_batch', {}) or {}
        if self.scene.traffic_wait and batch:
            orders = []
            for order in batch.get('orders', ()):
                truck = order.get('vehicle') or order.get('external_vehicle')
                reason = self.scene.traffic_wait.get(truck) if order['status'] == 'running' else None
                orders.append(dict(order, wait_reason=display_wait(reason, self.fleet.registry_devices)) if reason else order)
            batch = dict(batch, orders=orders)
        ready = state['ready'] and self.setup is None
        layout = state.get('job_layout') or {}
        status = ('fault' if self.last_error else 'starting' if not ready
                  else 'paused' if state['status'] == 'paused'
                  else batch['status'] if batch.get('status') in ('cancelled', 'failed', 'completed')
                  else 'preparing_routes' if layout.get('status') == 'preparing'
                  else batch.get('status', 'waiting'))
        phases = {'starting':self.scene.prepare_phase, 'waiting':'等待 IECS 作业脚本',
                  'preparing_routes':getattr(self.scene, 'prepare_phase', '校验停车场、东南闸口及作业路线'),
                  'ready':'路线已就绪，等待设备接单',
                  'running':'按设备回执执行工单', 'paused':'设备已暂停', 'completed':'批次已完成',
                  'failed':'批次有失败工单', 'cancelled':'批次已取消', 'fault':'设备服务中断'}
        phase = phases.get(status, status)
        if self.scene.registry:
            vehicle_paths = {key: self.scene.trucks.path(key) for key in self.scene.external_trucks}
            registry = self.scene.registry.state(self.scene.paths | vehicle_paths)
            if registry and not self.fleet.owner:
                self.fleet.registry_devices = registry
        else:
            registry = self.scene.scale_profiles or {}
        for row in fleet['devices']:
            if identity := registry.get(row['id']):
                row.update(identity)
            if row['role'] == 'AIV':
                row['container_on_vehicle'] = self.scene.loads.get(row['id'])
            if reason := self.scene.traffic_wait.get(row['id']):
                row['traffic_wait'] = display_wait(reason, registry)
        if batch.get('coordinated') and layout.get('status') == 'ready':
            preparing = {v['order']: dict(v, crane=key) for key, v in self.scene.preparing_cranes.items()}
            batch = dict(batch, orders=[dict(order, crane_prep=preparing.get(order['id']))
                                        for order in batch.get('orders', ())],
                         prepositioned_count=sum(v > 0. for v in self.scene.prepared_seconds.values()),
                         prepositioned_s=round(sum(self.scene.prepared_seconds.values()), 1))
        if self.report_error:
            batch = dict(batch, report_error=self.report_error)
        if self.campaign:
            external['aiv_scale'] = self.campaign.snapshot(batch)
            if status == 'waiting':
                phase = '50 辆 AIV 已停靠，等待开始 1,000 单测试'
        fleet.update(status=status, phase=phase, completed_count=batch.get('completed', 0),
                     visual_issues=self.scene.scene_faults.copy())
        external.update(mode='edge_protocol_fleet', status=status, phase=phase, job_batch=batch,
                        registry_devices=registry,
                        gateway_port=self.fleet.port,
                        scene_feedback='设备到位后执行抓放箱，交接完成后车辆驶离作业车道。')
        return external

    def order_focus_target(self, order):
        """Resolve a live subject or a surveyed landmark for one exact order."""
        scene = self.scene
        carrier = order.get('vehicle') or order.get('external_vehicle')
        external = bool(order.get('external_vehicle'))
        step = next((step for step in order['steps'] if step['status'] in ('sent', 'accepted', 'running')), None)
        status = order['status']
        prim = None
        if status == 'completed':
            if order['flow'] == 'gate_out':
                subject, label = 'gate_out', '外集卡已出场 · 出口车道'
            else:
                subject, label = order['target_device'], f"目的地 {order['target']}"
                if order['flow'] == 'load':
                    handling = next((step for step in order['steps'] if step['operation'] == 'place'), None)
                    active = scene.quay_handoffs.active.get(handling.get('command_id')) if handling else None
                    prim = active[1].GetPrim() if active else None
                elif box := scene.yard_handoffs.boxes.get(order['container']):
                    prim = box[0].GetPrim()
        elif external and ((phase := order.get('external_status')) in ('entering', 'exiting', 'exited') or not step):
            gate = 'gate_out' if phase in ('exiting', 'exited') else 'gate_in'
            subject = carrier if carrier in scene.trucks.vehicles and scene.external_trucks.get(carrier) else gate
            if phase == 'at_yard':
                label = '场桥交接位等候'
                if subject == gate:
                    subject = order['rtg']
            else:
                label = '外集卡出口车道' if gate == 'gate_out' else '外集卡入口车道'
        else:
            if status in ('failed', 'cancelled'):
                step = next((step for step in order['steps'] if step['status'] == 'failed'), step)
            subject = step['device'] if step else carrier
            label = '作业位置' if step else '待派车'

        if not prim or UsdGeom.Imageable(prim).ComputeVisibility() == UsdGeom.Tokens.invisible:
            prim = None
            if truck := scene.trucks.vehicles.get(subject):
                prim = truck['prim']
            elif path := scene.paths.get(subject):
                prim = self.stage.GetPrimAtPath(path)
        if prim and UsdGeom.Imageable(prim).ComputeVisibility() == UsdGeom.Tokens.invisible:
            prim = None
        if prim and status != 'completed':
            registry = self.external.snapshot().get('registry_devices', {}).get(subject, {})
            name = registry.get('display_name') or registry.get('registry_number') or prim.GetDisplayName() or subject
            label = f'{name} · {label}'
        stop = scene.stops.get(subject) or scene.stops.get(order.get('source_device'))
        center = Gf.Vec3d(stop[0], stop[1], stop[2] + 1.5) if stop else None
        return prim, center, label, bool(prim and subject == carrier)

    @property
    def scene_report(self):
        report = super().scene_report
        label = '50 台 AIV 大规模调度' if self.aiv_only else '30 台集卡协议作业'
        return dict(report, scenario='16 台桥吊、30 台场桥、' + label,
                    visual_issues=self.scene.scene_faults.copy())
