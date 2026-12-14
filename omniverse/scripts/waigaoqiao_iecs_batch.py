"""Dispatch surveyed Waigaoqiao trips from parking and the gate."""
from bisect import bisect_right
from collections import defaultdict
from dataclasses import replace
from functools import cached_property
from math import atan2, cos, dist, floor, hypot, pi, remainder, sin, sqrt, tau

from pxr import Gf, Sdf, Usd

from waigaoqiao_iecs_routes import SurveyRoads
from waigaoqiao_iecs_traffic import BODY_REACH, DECK_TO_BODY, advance_with_clearance, can_place, truck_envelope
from waigaoqiao_iecs_vehicles import SurveyFleet, SurveyQuay, _hide, place_floor, world_floor
from waigaoqiao_iecs_yard import survey_yard_sites


TRUCKS = tuple(f'WQ-ITT-{number:02d}' for number in range(1, 13))
TRUCK_SPEED = 8.0
DOCK_SPEED = 2.0
TURN_ACCEL_M_S2 = 1.2
BRAKING_M_S2 = 1.5
# Two overlapping trucks' deck origins can be no farther apart than this.
STOP_CELL = 2 * (BODY_REACH + DECK_TO_BODY)
LANE_CELL = 5.


class RouteLeg:
    def __init__(self, samples):
        self.samples = samples
        self.stop_conflicts = {}
        self.distances = [0.]
        for first, second in zip(samples, samples[1:]):
            length = hypot(second[0] - first[0], second[1] - first[1])
            self.distances.append(self.distances[-1] + length)
        self.length = self.distances[-1]
        if self.length <= 0:
            raise ValueError('外高桥联动路线缺少有效行驶轨迹')

    @cached_property
    def stop_cells(self):
        cells = defaultdict(list)
        for sample in self.samples:
            cells[floor(sample[0] / STOP_CELL), floor(sample[1] / STOP_CELL)].append(sample)
        return cells

    @cached_property
    def speeds(self):
        # Traffic reservations also create alternative egress segments. Only
        # the routes actually timed or driven need their braking profiles.
        speeds = [TRUCK_SPEED]
        for i, (first, second) in enumerate(zip(self.samples, self.samples[1:])):
            length = self.distances[i + 1] - self.distances[i]
            yaw_change = abs(atan2(sin(second[3] - first[3]), cos(second[3] - first[3])))
            forward = ((second[0] - first[0]) * cos(first[3]) +
                       (second[1] - first[1]) * sin(first[3]))
            limit = min(DOCK_SPEED if forward < 0 else TRUCK_SPEED,
                        sqrt(TURN_ACCEL_M_S2 * length / max(yaw_change, 1e-8)))
            speeds[-1] = min(speeds[-1], limit)
            speeds.append(limit)
        speeds[-1] = min(DOCK_SPEED, speeds[-1])
        for i in range(len(speeds) - 2, -1, -1):
            length = self.distances[i + 1] - self.distances[i]
            speeds[i] = min(speeds[i], sqrt(speeds[i + 1] ** 2 + 2 * BRAKING_M_S2 * length))
        return speeds

    def speed(self, distance):
        return self.speeds[bisect_right(self.distances, distance) - 1]

    @cached_property
    def _travel_profile(self):
        """Time the surveyed route from standstill to standstill in simulated seconds."""
        speeds = self.speeds.copy()
        speeds[0] = speeds[-1] = 0.
        for index in range(1, len(speeds)):
            distance = self.distances[index] - self.distances[index - 1]
            speeds[index] = min(speeds[index], sqrt(speeds[index - 1] ** 2 + 2 * TURN_ACCEL_M_S2 * distance))
        for index in range(len(speeds) - 2, -1, -1):
            distance = self.distances[index + 1] - self.distances[index]
            speeds[index] = min(speeds[index], sqrt(speeds[index + 1] ** 2 + 2 * BRAKING_M_S2 * distance))
        times = [0.]
        for start, end, first, second in zip(self.distances, self.distances[1:], speeds, speeds[1:]):
            distance = end - start
            seconds = (2 * distance / (first + second) if first + second
                       else sqrt(2 * distance / TURN_ACCEL_M_S2) + sqrt(2 * distance / BRAKING_M_S2))
            times.append(times[-1] + seconds)
        return times, speeds

    @property
    def travel_time(self):
        return self._travel_profile[0][-1]

    def pose_at_progress(self, progress):
        return self.pose(self.distance_at_progress(progress))

    def distance_at_progress(self, progress):
        if progress >= 1.:
            return self.length
        if progress <= 0.:
            return 0.
        times, speeds = self._travel_profile
        elapsed = progress * times[-1]
        index = bisect_right(times, elapsed) - 1
        seconds = elapsed - times[index]
        span = times[index + 1] - times[index]
        first, second = speeds[index:index + 2]
        if not first and not second:
            # A single sample interval with both stops uses a triangular velocity profile.
            ramp = span * sqrt(BRAKING_M_S2) / (sqrt(TURN_ACCEL_M_S2) + sqrt(BRAKING_M_S2))
            if seconds <= ramp:
                fraction = (seconds / ramp) ** 2 * ramp / span
            else:
                fraction = 1. - ((span - seconds) / (span - ramp)) ** 2 * (span - ramp) / span
            distance = self.distances[index] + fraction * (self.distances[index + 1] - self.distances[index])
        else:
            distance = self.distances[index] + seconds * (first + .5 * (second - first) * seconds / span)
        return distance

    def progress_at_distance(self, distance):
        if distance >= self.length:
            return 1.
        if distance <= 0.:
            return 0.
        index = bisect_right(self.distances, distance) - 1
        length = self.distances[index + 1] - self.distances[index]
        offset = distance - self.distances[index]
        times, speeds = self._travel_profile
        span = times[index + 1] - times[index]
        first, second = speeds[index:index + 2]
        if first or second:
            velocity = sqrt(max(0., first**2 + (second**2 - first**2) * offset / length))
            seconds = 2 * offset / (first + velocity) if offset else 0.
        else:
            ramp = span * sqrt(BRAKING_M_S2) / (sqrt(TURN_ACCEL_M_S2) + sqrt(BRAKING_M_S2))
            fraction = offset / length
            seconds = (sqrt(fraction / (ramp / span)) * ramp if fraction <= ramp / span
                       else span - sqrt((1. - fraction) / (1. - ramp / span)) * (span - ramp))
        return (times[index] + seconds) / times[-1]

    def blocks(self, stop):
        if stop not in self.stop_conflicts:
            truck = truck_envelope(stop)
            ix, iy = floor(stop[0] / STOP_CELL), floor(stop[1] / STOP_CELL)
            self.stop_conflicts[stop] = any(not can_place(sample, (truck,))
                                            for i in range(ix - 1, ix + 2) for j in range(iy - 1, iy + 2)
                                            for sample in self.stop_cells.get((i, j), ()))
        return self.stop_conflicts[stop]

    def pose(self, distance):
        if distance >= self.length:
            return self.samples[-1]
        index = bisect_right(self.distances, distance) - 1
        fraction = (distance - self.distances[index]) / (self.distances[index + 1] - self.distances[index])
        a, b = self.samples[index], self.samples[index + 1]
        xyz = tuple(p + (q - p) * fraction for p, q in zip(a[:3], b[:3]))
        delta = atan2(sin(b[3] - a[3]), cos(b[3] - a[3]))
        return (*xyz, a[3] + delta * fraction)


class SurveyBatch:
    def __init__(self, runtime, count, crane='STS_01'):
        self.runtime = runtime
        self.stage = runtime.stage
        self.total = count
        self.crane = crane
        self.layer = Sdf.Layer.CreateAnonymous('waigaoqiao_iecs_batch.usda')
        self.fleet = None
        self.vehicles, self.homes, self.poses, self.cargo = {}, {}, {}, {}
        self.actors, self.stops, self.slots, self.station_kind = {}, {}, {}, {}
        self.handlers, self.leases, self.trips, self.road = {}, {}, {}, {}
        self.clearing_stations = {}
        self.legs = {}
        self.lane_conflicts = {}
        self.lane_cells = {}
        self.pending = []
        self.dispatch_count = defaultdict(int)
        self.completed = 0
        self.parking_owner = None
        self.max_active_trucks = min(count, 8)
        self.stage.GetSessionLayer().subLayerPaths.insert(0, self.layer.identifier)
        try:
            self._prepare()
        except Exception:
            self.close()
            raise

    def _prepare(self):
        self.fleet = SurveyFleet(self.stage, self.layer)
        self.roads = SurveyRoads(self.stage)
        lot = self.stage.GetPrimAtPath('/World/SoutheastParking')
        xs, ys = zip(*lot.GetAttribute('parking:cornersENU').Get())
        self.parking_bounds = (min(xs), min(ys), max(xs), max(ys))
        self.stops.update(gate_in=tuple(self.roads.gate_in), gate_out=tuple(self.roads.gate_out))
        self.station_kind.update(gate_in='gate', gate_out='gate')
        available = iter(survey_yard_sites(self.stage))
        needed = {5: (1,) * 6, 8: (2,) + (1,) * 7,
                  28: (2,) * 12 + (1,) * 4 + (2,) * 4 + (1,) * 4}[self.total]
        self.yards = {}
        connected = []
        for size in needed:
            site = next((site for site in connected if len(site.slots) >= size), None)
            if site is None:
                for candidate in available:
                    stop = self._road_pose(candidate.dock, candidate.heading)
                    if not self.roads.can_connect(stop):
                        heading = remainder(candidate.heading + pi, tau)
                        if not self.roads.can_connect((*stop[:3], heading)):
                            continue
                        candidate = replace(candidate, heading=heading)
                    if len(candidate.slots) >= size:
                        site = candidate
                        break
                    connected.append(candidate)
            else:
                connected.remove(site)
            if site is None:
                raise ValueError('外高桥场景缺少所选作业批次可通行的实测堆场交接位')
            self.yards[site.equipment] = site

        crane_count = {5: 1, 8: 7, 28: 16}[self.total]
        self.cranes = ([self.crane] if self.total == 5 else
                       [f'STS_{number:02d}' for number in range(1, crane_count + 1)])
        self.manifest = self._manifest()
        for station in dict.fromkeys(site for _, source, destination in self.manifest for site in (source, destination)):
            self._register_station(station)

        truck_count = {5: 3, 8: 8, 28: len(TRUCKS)}[self.total]
        if len(self.roads.homes) < truck_count:
            raise ValueError('外高桥停车场缺少对应的集卡出车位')
        for key, (path, pose) in zip(TRUCKS[:truck_count], self.roads.homes):
            with Usd.EditContext(self.stage, self.layer):
                _hide(self.stage, path)
            self.homes[key] = tuple(pose)
            self._spawn(key, pose, 'parking')
        with Usd.EditContext(self.stage, self.layer):
            _hide(self.stage, '/World/SoutheastParking/TruckNumberPaint')

    def _manifest(self):
        yard = tuple(self.yards)
        if self.total == 5:
            crane = self.cranes[0]
            return [
                ('unload', crane, yard[0]), ('load', yard[1], crane),
                ('gate_in', 'gate_in', yard[2]), ('gate_out', yard[3], 'gate_out'),
                ('transfer', yard[4], yard[5]),
            ]
        jobs = [('unload', crane, yard[index]) for index, crane in enumerate(self.cranes)]
        if self.total == 8:
            return jobs + [('transfer', yard[7], yard[0])]
        sources = (*range(17, 25), *range(17, 21))
        return jobs + [('transfer', yard[source - 1], yard[target])
                       for target, source in enumerate(sources)]

    def _register_station(self, key):
        if key in self.stops:
            return
        if key in self.yards:
            site = self.yards[key]
            self.stops[key] = self._road_pose(site.dock, site.heading)
            self.slots[key] = iter(site.slots.items())
            self.station_kind[key] = 'yard'
        else:
            actor = self.actors[key] = SurveyQuay(self.stage, self.layer, self.fleet, crane=key,
                                                 slot_count=2 if self.total == 5 else 1)
            self.stops[key] = self._road_pose(actor.dock_deck, actor.dock_heading)
            self.slots[key] = iter((f'{key.replace("_", "")}/船上箱位{index:02d}', at)
                                   for index, at in enumerate(actor.slots, 1))
            self.station_kind[key] = 'quay'

    def _road_pose(self, deck, heading):
        return (*deck[:2], deck[2] - self.fleet.deck_height, heading)

    def _deck_pose(self, pose):
        x, y, ground, heading = pose
        return Gf.Vec3d(x, y, ground + self.fleet.deck_height), heading

    def _near_parking(self, pose, margin=60.):
        x, y = pose[:2]
        left, bottom, right, top = self.parking_bounds
        return left - margin <= x <= right + margin and bottom - margin <= y <= top + margin

    def _spawn(self, key, pose, origin):
        deck, heading = self._deck_pose(pose)
        self.fleet.spawn(key, deck, heading)
        self.poses[key] = tuple(pose)
        self.vehicles[key] = dict(id=key, number=key.rsplit('-', 1)[-1], position=list(deck), origin=origin,
                                  status='idle' if origin == 'parking' else 'waiting_gate', load=None, order=None)

    def _slot(self, station, ordinal):
        stop = self._deck_pose(self.stops[station])[0]
        if station.startswith('gate_'):
            slot_id, position = ('大门入口' if station == 'gate_in' else '大门出口'), stop
        else:
            try:
                slot_id, position = next(self.slots[station])
            except StopIteration:
                raise ValueError(f'{station} 缺少第 {ordinal} 单的独立可用箱位') from None
        record = dict(kind=self.station_kind[station], id=slot_id, station=station, point=list(position),
                      stop=list(stop), equipment=None if station.startswith('gate_') else station)
        if station in self.yards:
            record['block'] = self.yards[station].id
        return record

    def queue(self):
        for index, (flow, origin, destination) in enumerate(self.manifest, 1):
            source, target = self._slot(origin, index), self._slot(destination, index)
            cargo_id = f'WQ-40-{index:02d}'
            prim = None
            if flow != 'gate_in':
                prim = self.fleet.spawn_cargo(cargo_id, source['point'], self.stops[origin][3])
            self.cargo[cargo_id] = dict(id=cargo_id, prim=prim, station=origin, location=source['id'],
                                        slots={origin: source, destination: target})
            self.runtime.sequence += 1
            oid = f'IECS-{self.runtime.sequence:05d}'
            order = dict(id=oid, flow=flow, status='queued', vehicle=None, container=cargo_id, source=source, target=target,
                         step=0, step_name='等待派车', wait_reason='', created_at=self.runtime.time, started_at=None,
                         elapsed_s=0., wait_s=0., size=40, size_ft=40, path=[], port=self.total != 5)
            self.runtime.orders[oid] = order
            self.pending.append(oid)
            self.runtime.created(order)
        if self.total == 5:
            # Admit the gate jobs before the parking releases use the same lanes.
            self.pending.sort(key=lambda oid: self.runtime.orders[oid]['flow'] not in ('gate_in', 'gate_out'))
        self._assign_ready_orders()

    @property
    def active(self):
        return self.completed < self.total

    def _leg(self, start, end):
        key = (start, end)
        if key not in self.legs:
            self.legs[key] = RouteLeg(self.roads.route(start, end))
        return self.legs[key]

    def _trip(self, order, home):
        origin, destination = (order[key]['station'] for key in ('source', 'target'))
        external = order['flow'] in ('gate_in', 'gate_out')
        start = self.stops['gate_in'] if external else home
        source, target = self.stops[origin], self.stops[destination]
        legs = []
        if origin != 'gate_in':
            legs.append((0, origin, self._leg(start, source)))
        legs.append((2, destination, self._leg(source, target)))
        if destination != 'gate_out':
            finish = self.stops['gate_out'] if external else home
            legs.append((4, 'gate_out' if external else 'parking', self._leg(target, finish)))
        return legs

    def _stop_blocked(self, trip, other, handling=None):
        # A crane handoff occupies its work lane while the truck is stopped.
        # Hold back jobs whose remaining drives and occupied work lanes block one another.
        stops = [self.stops[station] for step, station, _ in other if step in (0, 2) and station in self.slots]
        if handling is not None:
            stops.append(self.stops[handling])
        return any(leg.blocks(stop) for _, _, leg in trip for stop in stops)

    def _lane_cells(self, leg):
        if leg not in self.lane_cells:
            cells = defaultdict(list)
            for x, y, _, h in leg.samples[::2]:
                if not self._near_parking((x, y), margin=2.):
                    cells[floor(x / LANE_CELL), floor(y / LANE_CELL)].append((x, y, cos(h), sin(h)))
            self.lane_cells[leg] = cells
        return self.lane_cells[leg]

    def _opposing_road(self, first, second):
        key = frozenset((first, second))
        if key not in self.lane_conflicts:
            # Closely opposed trajectories on shared survey centerlines need
            # separate releases, even if neither truck ever stops on that road.
            first_cells, second_cells = self._lane_cells(first), self._lane_cells(second)
            if len(first_cells) > len(second_cells):
                first_cells, second_cells = second_cells, first_cells
            self.lane_conflicts[key] = any(
                ax * bx + ay * by < -.65 and hypot(x - u, y - v) < 4.5 and
                abs(ax * (y - v) - ay * (x - u)) < 2.65 and abs(bx * (y - v) - by * (x - u)) < 2.65
                for (ix, iy), samples in first_cells.items()
                for i in range(ix - 1, ix + 2) for j in range(iy - 1, iy + 2)
                for u, v, bx, by in second_cells.get((i, j), ()) for x, y, ax, ay in samples
            )
        return self.lane_conflicts[key]

    def _assign_ready_orders(self):
        idle = {key for key in self.homes if not self.vehicles[key]['order']}
        for oid in self.pending[:]:
            if len(self.trips) >= self.max_active_trucks:
                break
            order = self.runtime.orders[oid]
            source, target = (order[key]['station'] for key in ('source', 'target'))
            stations = [key for key in (source, target) if key in self.slots]
            if any(key in self.leases for key in stations):
                order['step_name'] = '等待交接设备释放'
                continue
            external = order['flow'] in ('gate_in', 'gate_out')
            if external:
                if not can_place(self.stops['gate_in'], (truck_envelope(p) for p in self.poses.values())):
                    order['step_name'] = '等待外集卡入口放行'
                    continue
                key, home = f'EXT-{oid.rsplit("-", 1)[-1]}', None
            else:
                if self.parking_owner:
                    order['step_name'] = '等待停车场通道释放'
                    continue
                requested = order.get('requested_vehicle')
                candidates = idle if requested is None else idle.intersection((requested,))
                if not candidates:
                    order['step_name'] = '等待停车场集卡'
                    continue
                key = min(candidates, key=lambda item: (self.dispatch_count[item],
                                                        dist(self.homes[item][:2], self.stops[source][:2]), item))
                home = self.homes[key]
            trip = self._trip(order, home)
            handling = {vehicle: station for station, (vehicle, _, _) in self.handlers.items()}
            if any(self._stop_blocked(trip, current, handling.get(vehicle)) or self._stop_blocked(current, trip)
                   or any(self._opposing_road(leg, other)
                          for _, _, leg in trip for _, _, other in current)
                   for vehicle, current in self.trips.items()):
                order['step_name'] = '等待冲突路段放行'
                continue
            if external:
                self._spawn(key, self.stops['gate_in'], 'gate')
            else:
                idle.remove(key)
                self.parking_owner = key
                self.dispatch_count[key] += 1
            self.pending.remove(oid)
            self.trips[key] = trip
            for station in stations:
                self.leases[station] = key
            vehicle = self.vehicles[key]
            vehicle.update(order=oid, status='assigned')
            order.update(status='running', vehicle=key, started_at=self.runtime.time)
            self.runtime.order = order
            self.runtime.event('assigned', order=oid, vehicle=key, origin=vehicle['origin'],
                               position=vehicle['position'])
            if order['flow'] == 'gate_in':
                cargo = self.cargo[order['container']]
                cargo['prim'] = self.fleet.spawn_cargo(cargo['id'], self.fleet.deck(key), self.poses[key][3])
                self._load_truck(key, cargo)
            self._begin_leg(key)

    def _begin_leg(self, key):
        step, station, leg = self.trips[key][0]
        vehicle = self.vehicles[key]
        order = self.runtime.orders[vehicle['order']]
        order.update(step=step, step_name={0: '驶向提箱点', 2: '运输至目标交接点', 4: '驶向停车场或出口'}[step],
                     path=[list(p[:3]) for p in leg.samples[::8]] + [list(leg.samples[-1][:3])])
        vehicle['status'] = 'moving'
        self.road[key] = 0.
        self.runtime.event('trip_started', order=order['id'], vehicle=key, destination=station, step=step)

    def _load_truck(self, key, cargo):
        if not self.fleet.cargo(key):
            self.fleet.attach(key, cargo['prim'])
        if self.fleet.cargo(key) != cargo['prim']:
            raise ValueError(f'{key} 承载的箱号与订单不符')
        self.vehicles[key]['load'] = cargo['id']
        cargo.update(station=key, location=key)

    def _arrive(self, key):
        step, station, _ = self.trips[key].pop(0)
        order = self.runtime.orders[self.vehicles[key]['order']]
        if station in ('parking', 'gate_out'):
            self._complete(key, order, station)
            return
        pickup = step == 0
        cargo = self.cargo[order['container']]
        prim = cargo['prim']
        expected = order['source']['point'] if pickup else self.fleet.deck(key)
        if (world_floor(prim) - Gf.Vec3d(*expected)).GetLength() > .05:
            raise ValueError(f"{order['id']} 箱底未到达 {station} 的交接承载面")
        actor = self.actors.get(station)
        if actor is None:
            actor = self.actors[station] = self.yards[station].create_actor(self.stage, self.layer)
        if self.station_kind[station] == 'quay':
            actor.begin(prim, key, loading=not pickup, berth_floor=cargo['slots'][station]['point'])
        else:
            destination = self.fleet.deck(key) if pickup else cargo['slots'][station]['point']
            actor.begin(str(prim.GetPath()), Gf.Vec3d(*destination),
                        lambda point: place_floor(self.stage, self.layer, prim, point))
            if not pickup:
                self.fleet.detach(key)
        self.handlers[station] = (key, order, pickup)
        order.update(step=1 if pickup else 3, step_name=f'{station} 交接')
        self.vehicles[key]['status'] = 'handling'
        self.runtime.event('transfer_started', order=order['id'], step=order['step'], equipment=station)

    def _advance_handoffs(self, dt):
        for station, (key, order, pickup) in list(self.handlers.items()):
            actor = self.actors[station]
            if not actor.advance(dt):
                order['step_name'] = f'{station} · {actor.phase}'
                continue
            del self.handlers[station]
            cargo = self.cargo[order['container']]
            expected = self.fleet.deck(key) if pickup else cargo['slots'][station]['point']
            if (world_floor(cargo['prim']) - Gf.Vec3d(*expected)).GetLength() > .05:
                raise ValueError(f"{order['id']} 的箱底未落到 {station} 的交接承载面")
            if pickup:
                self._load_truck(key, cargo)
            else:
                self.vehicles[key]['load'] = None
                cargo.update(station=station, location=cargo['slots'][station]['id'])
            self.runtime.event('transfer_completed', order=order['id'], step=order['step'],
                               equipment=station, location=cargo['location'])
            self.clearing_stations[key] = station
            self._begin_leg(key)

    def _record_wait(self, order, reason):
        if order['wait_reason'] == reason:
            return
        if waiting := self.runtime.open_waits.pop(order['id'], None):
            self.runtime.event('wait_ended', order=order['id'], **waiting, until_s=self.runtime.time,
                               duration_s=self.runtime.time - waiting['from_s'])
        order['wait_reason'] = reason
        if reason:
            waiting = dict(from_s=self.runtime.time, phase=order['step_name'], reason=reason)
            self.runtime.open_waits[order['id']] = waiting
            self.runtime.event('wait_started', order=order['id'], **waiting)

    def _advance_road(self, dt):
        envelopes = {key: truck_envelope(pose) for key, pose in self.poses.items()}
        # Clear departing equipment and returning trucks before admitting more traffic.
        priority = sorted(self.road, key=lambda key: -self.trips[key][0][0])
        for key in priority:
            order = self.runtime.orders[self.vehicles[key]['order']]
            phase, station, leg = self.trips[key][0]
            distance = self.road[key]
            desired = min(leg.length - distance, leg.speed(distance) * dt)
            entering_lot = station == 'parking' and self._near_parking(leg.pose(distance + desired))
            if entering_lot and self.parking_owner not in (None, key):
                step, reason = 0., '停车场通道有车通过'
            else:
                if entering_lot:
                    self.parking_owner = key
                step = advance_with_clearance(leg, distance, desired,
                                              (body for other, body in envelopes.items() if other != key))
                reason = '前方集卡占用车道' if step < 1e-7 and desired > 1e-7 else ''
            self._record_wait(order, reason)
            self.vehicles[key]['status'] = 'waiting_route' if reason else 'moving'
            if reason:
                order['wait_s'] += dt
                continue
            distance += step
            pose = leg.pose(distance)
            deck, heading = self._deck_pose(pose)
            self.fleet.move(key, deck, heading)
            self.poses[key] = pose
            clearing = self.clearing_stations.get(key)
            if clearing and dist(pose[:2], self.stops[clearing][:2]) > 22.:
                self.clearing_stations.pop(key)
                del self.leases[clearing]
            if self.parking_owner == key and phase == 0 and not self._near_parking(pose):
                self.parking_owner = None
            envelopes[key] = truck_envelope(pose)
            self.vehicles[key]['position'] = list(deck)
            self.road[key] = distance
            if leg.length - distance < 1e-7:
                del self.road[key]
                self._arrive(key)
                if key not in self.poses:
                    envelopes.pop(key, None)

    def _complete(self, key, order, station):
        del self.trips[key]
        self.clearing_stations.pop(key, None)
        if self.parking_owner == key:
            self.parking_owner = None
        for slot in (order['source'], order['target']):
            equipment = slot['equipment']
            if equipment and self.leases.get(equipment) == key:
                del self.leases[equipment]
        if station == 'gate_out':
            cargo = self.cargo[order['container']]
            with Usd.EditContext(self.stage, self.layer):
                _hide(self.stage, self.fleet.path(key))
                if order['flow'] == 'gate_out':
                    _hide(self.stage, cargo['prim'].GetPath())
                    cargo.update(station='gate_out', location=order['target']['id'])
            del self.poses[key]
        self.vehicles[key].update(order=None, status='departed' if station == 'gate_out' else 'idle')
        self._record_wait(order, '')
        order.update(step=5, status='completed', step_name='交接完成', completed_at=self.runtime.time)
        self.completed += 1
        self.runtime.event('order_completed', order=order['id'], vehicle=key, elapsed_s=order['elapsed_s'],
                           queued_s=order['started_at'] - order['created_at'], wait_s=order['wait_s'],
                           destination=station)

    def advance(self, dt):
        for key in self.trips:
            order = self.runtime.orders[self.vehicles[key]['order']]
            order['elapsed_s'] = self.runtime.time - order['started_at']
        self._advance_handoffs(dt)
        self._advance_road(dt)
        self._assign_ready_orders()

    def snapshot(self):
        return dict(equipment={station: 'working' if station in self.handlers else 'idle' for station in self.slots},
                    reservations=dict(road=list(self.road), equipment=list(self.leases),
                                      parking=[self.parking_owner] if self.parking_owner else []),
                    dispatch=dict(dependent=0, ready=len(self.pending), handling=len(self.handlers),
                                  transport=sum(self.vehicles[key]['status'] == 'moving' for key in self.road)),
                    vehicles=list(self.vehicles.values()), max_active_trucks=self.max_active_trucks)

    def inventory(self):
        return [dict(id=cargo['id'], size_ft=40, floor=list(world_floor(cargo['prim'])), path=str(cargo['prim'].GetPath()))
                for cargo in self.cargo.values() if cargo['prim'] and cargo['station'] != 'gate_out']

    def close(self):
        try:
            for key in self.cranes if hasattr(self, 'cranes') else ():
                if actor := self.actors.get(key):
                    actor.close()
        finally:
            if self.fleet:
                self.fleet.close()
            if self.layer.identifier in self.stage.GetSessionLayer().subLayerPaths:
                self.stage.GetSessionLayer().subLayerPaths.remove(self.layer.identifier)
