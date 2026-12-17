"""Calibrated, temporary ISO20 yard work for protocol-driven RTGs."""

from bisect import bisect_right
from dataclasses import dataclass
import math

from pxr import Gf, Sdf, Usd, UsdGeom
from port_container_markings import stock_path, update_stock

from waigaoqiao_iecs_edge_rtgs import JOB_GANTRY_REACH_M, JOB_LIFT_RANGE, JOB_TROLLEY_RANGE
from waigaoqiao_iecs_yard import AXIS_SPEEDS, LOAD_CLEARANCE_M, PORT_RECORDS, STOCK, _yard_stock
from waigaoqiao_kit_population import HEIGHT, WIDTH, inside_bay
from waigaoqiao_rtg06_motion import INSERTION_DEPTH, LOCK_SECONDS, PIN_EXTENSION, origin_height


SHORT_HALF_LENGTH = 3.029


def bay_truck_stop(scene, pose, matrix, local, along):
    x, y, ground, yaw = pose
    seat = scene.trucks.short_slot_forward('front')
    truck = local.Transform(Gf.Vec3d(x + math.cos(yaw) * seat, y + math.sin(yaw) * seat,
                                      ground + scene.trucks.deck_height))
    shift = matrix.TransformDir(Gf.Vec3d(0., along - truck[1], 0.))
    x, y = x + shift[0], y + shift[1]
    ground = scene.roads.pavement.height(x, y)
    if ground is not None and not (scene.roads.clearance and scene.roads.clearance.first_obstacle(x, y, yaw)):
        return x, y, ground, yaw
    return None


def yard_supports(stage, site, transforms):
    """Find measured empty ground slots on the reachable odd (20-foot) bays."""
    rig = stage.GetPrimAtPath(site.rig)
    area = rig.GetAttribute('smartPort:siteArea').Get()
    record = stage.GetPrimAtPath(f'{PORT_RECORDS}/Yard_{area}')
    def measured(name):
        return record.GetAttribute('iecs:' + name).Get()
    rows, tracks = measured('stackRowCenters'), measured('wheelTrackCenters')
    axis = Gf.Vec3d(*measured('yardAxisEastNorth'), 0.)
    station_origin = sum(tracks, Gf.Vec3d()) / 2
    low, high = measured('reachableGantryCenterStationRangeM')
    matrix = transforms.GetLocalToWorldTransform(rig)
    local = matrix.GetInverse()
    stock = _yard_stock(stage, area, local, transforms)
    stack_axle = max(local.Transform(point)[0] for point in tracks)
    clearance = measured('fixedGearStacksideInwardM') + .15
    corners = measured('bayCornersENU')
    slots = {}
    for index, (number, centre) in enumerate(zip(measured('bayNumbers'), measured('bayCentersENU'))):
        if not number % 2:
            continue
        world = Gf.Vec3d(*centre, rows[0][2])
        along = local.Transform(world)[1]
        if abs(along - site.station) > JOB_GANTRY_REACH_M or not low <= Gf.Dot(world - station_origin, axis) <= high:
            continue
        ring = [tuple(local.Transform(Gf.Vec3d(*point, 0.)))[:2]
                for point in corners[index * 4:index * 4 + 4]]
        nearby = [(p, half) for p, half in stock if abs(p[1] - along) < SHORT_HALF_LENGTH + half + .12]
        for row, centre in enumerate(rows, 1):
            x, _, z = local.Transform(centre)
            if (x + WIDTH / 2 <= stack_axle - clearance
                    and inside_bay(x, along, 2 * SHORT_HALF_LENGTH, ring)
                    and all(abs(p[0] - x) >= WIDTH + .12 for p, _ in nearby)):
                slots[f'{area}{number:02}{row}1'] = (x, along, z)
    return matrix, local, stock, slots


@dataclass(frozen=True)
class YardTransfer:
    device: str
    carrier: str
    operation: str
    world: Gf.Matrix4d
    source: tuple
    target: tuple
    clearance: float
    orientation: float
    roof_offset: float
    datum: Gf.Vec3d
    station: float

    def sequence(self, current):
        if abs(self.source[0] - self.target[0]) > 1e-6:
            raise ValueError(f'{self.device} 箱位与集卡停车位未对齐，禁止吊箱移动大车')
        high = self.clearance
        pick_high = (*self.source[:2], high)
        drop_high = (*self.target[:2], high)
        states = (
            (*current, 0.), (current[0], current[1], max(current[2], high), 0.),
            (*pick_high, 0.), (*self.source, 0.), (*self.source, 90.),
            (*pick_high, 90.), (*drop_high, 90.), (*self.target, 90.),
            (*self.target, 0.), (*drop_high, 0.),
        )
        timeline = [0.]
        for before, after in zip(states, states[1:]):
            travel = max(abs(a-b)/speed for a,b,speed in zip(before, after, AXIS_SPEEDS))
            duration = LOCK_SECONDS if before[3] != after[3] else travel
            timeline.append(timeline[-1] + duration)
        return states, timeline

    def sample(self, motion, seconds):
        states, timeline = motion
        elapsed = max(0., min(seconds, timeline[-1]))
        index = min(bisect_right(timeline, elapsed) - 1, len(states) - 2)
        duration = timeline[index + 1] - timeline[index]
        fraction = (elapsed - timeline[index]) / duration if duration else 1.
        gantry, trolley, lift, angle = (a + (b-a) * fraction for a,b in zip(states[index], states[index+1]))
        floor = self.world.Transform(Gf.Vec3d(trolley + self.datum[0], gantry + self.station + self.datum[1],
                                             lift + self.datum[2] - self.roof_offset))
        phase = 'source' if elapsed < timeline[4] else 'spreader' if elapsed < timeline[8] else 'target'
        return (gantry, trolley, lift, angle), floor, phase, elapsed / timeline[-1]


class YardJobHandoffs:
    """One temporary box per order and one physically calibrated handoff per RTG leg."""

    def __init__(self, scene):
        self.scene = scene
        self.commands = {}
        self.current = {}
        self.boxes = {}
        self.active = {}
        self.applied_time = {}
        self.batch_id = None
        self.stock_layer = None
        self.picks = {}
        self.approaches = {}

    def prepare(self, batch, timings):
        scene = self.scene
        transforms = UsdGeom.XformCache()
        if self.stock_layer:
            scene.layer.subLayerPaths.remove(self.stock_layer.identifier)
        self.stock_layer = Sdf.Layer.CreateAnonymous('iecs_yard_picks.usda')
        scene.layer.subLayerPaths.insert(0, self.stock_layer.identifier)
        scene.cargo_sources.clear()
        self.picks.clear()
        survey = {}
        plans = {}
        slot_uses = set()
        stops = {}
        scene.yard_stations = {}
        roof = origin_height(scene.stage) + PIN_EXTENSION - INSERTION_DEPTH
        datum = scene.yard_instances.datum
        for job in batch['orders']:
            for step in job['steps']:
                key, operation = step['device'], step['operation']
                if key not in scene.yard_sites:
                    continue
                site = scene.yard_sites[key]
                if key not in survey:
                    survey[key] = yard_supports(scene.stage, site, transforms)
                matrix, local, stock, slots = survey[key]
                location = step['source' if operation == 'pick' else 'target']
                if operation == 'pick':
                    inst = UsdGeom.PointInstancer.Get(scene.stage, STOCK + '/Yards/Yard_' + site.id)
                    ids = list(inst.GetIdsAttr().Get())
                    identity = int(location[len(site.id):]) if location.startswith(site.id) else -1
                    hidden = set(inst.GetInvisibleIdsAttr().Get() or ())
                    if identity not in ids or identity in hidden or any(
                            n // 10 == identity // 10 and n > identity and n not in hidden for n in ids):
                        raise ValueError(f'{key} 箱位 {location} 没有可提取的顶层库存箱')
                    index = ids.index(identity)
                    prototype = inst.GetPrototypesRel().GetTargets()[inst.GetProtoIndicesAttr().Get()[index]]
                    if not prototype.name.startswith('C20_'):
                        raise ValueError(f'{key} 箱位 {location} 需要 20 尺库存箱')
                    transform = transforms.GetLocalToWorldTransform(inst.GetPrim()) * local
                    yard = transform.Transform(Gf.Vec3d(inst.GetPositionsAttr().Get()[index]))
                    scene.cargo_sources[job['container']] = str(prototype)
                    # Prepare the session override without hiding any stock.
                    # The first lift must only change the existing ID array.
                    with Usd.EditContext(scene.stage, self.stock_layer):
                        inst.CreateInvisibleIdsAttr()
                        update_stock(scene.stage, stock_path(site.id), {identity: job['container']})
                    self.picks[step['command_id']] = inst, identity
                elif location not in slots:
                    raise ValueError(f'{site.equipment} 箱位 {location} 不是导轨内可达的空闲 20 尺地面箱位')
                if location in slot_uses:
                    raise ValueError(f'批次重复占用箱位 {location}，请为任务分别指定空位')
                slot_uses.add(location)
                carrier = job.get('vehicle') or job['external_vehicle']
                x, y, ground, yaw = scene.stops[key]
                if abs(math.sin(yaw - site.heading)) > .015:
                    raise ValueError(f'{site.equipment} 集卡车道方向与吊具锁头方向不一致')
                seat = scene.trucks.short_slot_forward('front')
                if operation != 'pick':
                    yard = slots[location]
                # Align the front seat with the selected bay along the gantry axis.
                dock = bay_truck_stop(scene, scene.stops[key], matrix, local, yard[1])
                if dock is None:
                    raise ValueError(f'{site.equipment} 箱位 {location} 没有安全的集卡对位停车点')
                nominal = scene.bay_stops.get((key, location[:-2]))
                if nominal and math.dist(nominal[:3], dock[:3]) < 1e-4:
                    dock = nominal
                x, y, ground, yaw = dock
                station = f'{key}@{location}'
                scene.stops[station] = (x, y, ground, yaw)
                scene.yard_stations[job['id'], key] = station
                truck = local.Transform(Gf.Vec3d(x + math.cos(yaw)*seat, y + math.sin(yaw)*seat,
                                                 ground + scene.trucks.deck_height_for(carrier)))
                y_min, y_max = sorted((truck[1], yard[1]))
                surrounding = [p[2] + HEIGHT for p, half in stock
                               if y_min - half - SHORT_HALF_LENGTH < p[1] < y_max + half + SHORT_HALF_LENGTH]
                clear = max(truck[2], yard[2], *surrounding) + LOAD_CLEARANCE_M
                def axes(point):
                    return (point[1] - site.station - datum[1], point[0] - datum[0], point[2] + roof - datum[2])
                truck_axes, yard_axes = axes(truck), axes(yard)
                if abs(truck_axes[0] - yard_axes[0]) > 1e-4:
                    raise ValueError(f'{site.equipment} 集卡停车位与箱位未对齐')
                truck_axes = (yard_axes[0], *truck_axes[1:])
                for gantry, trolley, lift in (truck_axes, yard_axes):
                    if (abs(gantry) > JOB_GANTRY_REACH_M
                            or not JOB_TROLLEY_RANGE[0] <= trolley <= JOB_TROLLEY_RANGE[1]
                            or not JOB_LIFT_RANGE[0] <= lift <= JOB_LIFT_RANGE[1]):
                        raise ValueError(f'{site.equipment} 箱位或停靠点超出吊机行程')
                high = clear + roof - datum[2]
                if high > JOB_LIFT_RANGE[1]:
                    raise ValueError(f'{site.equipment} 箱位 {location} 邻箱高度超出安全起升空间')
                pick, place = (yard_axes, truck_axes) if operation == 'pick' else (truck_axes, yard_axes)
                plan = YardTransfer(key, carrier, operation, matrix, pick, place, high, yaw, roof, datum, site.station)
                command = step['command_id']
                plans[command] = job, plan
                stops.setdefault(key, []).append((place[0], place[1], high))
                yield
        for command, (job, plan) in plans.items():
            available = (self.current.get(plan.device, (0., 0., 0.)), *stops[plan.device])
            timings[command] = max(plan.sequence(start)[1][-1] for start in available)
        self.commands = plans
        self.approaches.clear()
        # A new simulated batch owns its own temporary cargo. Snapshot custody
        # updates during the same batch do not clear boxes already placed.
        if self.batch_id != batch.get('run_id'):
            with Usd.EditContext(scene.stage, scene.layer):
                for box, _ in self.boxes.values():
                    scene.stage.RemovePrim(box.GetPath())
            self.boxes.clear()
            self.active.clear()
            self.applied_time.clear()
            scene.handoff_approvals.clear()
            self.batch_id = batch.get('run_id')

    def prepare_box(self, job):
        container = job['container']
        if container not in self.boxes:
            scene = self.scene
            path = Sdf.Path(scene.trucks.root + '/YardJobBoxes').AppendChild(f'Box{len(self.boxes)+1:02}')
            with Usd.EditContext(scene.stage, scene.layer):
                box = UsdGeom.Xform.Define(scene.stage, path)
                box.CreateVisibilityAttr().Set(UsdGeom.Tokens.invisible)
                scene.bind_cargo_model(box, container)
                box.GetPrim().SetDisplayName(container)
                self.boxes[container] = box, box.AddTransformOp()
        return self.boxes[container]

    def show_box(self, job, floor, yaw, *, visible=True):
        scene = self.scene
        if not visible and job['container'] not in self.boxes:
            return
        box, op = self.prepare_box(job)
        visibility = box.GetVisibilityAttr()
        token = UsdGeom.Tokens.inherited if visible else UsdGeom.Tokens.invisible
        changed = visibility.Get() != token
        with Usd.EditContext(scene.stage, scene.layer), Sdf.ChangeBlock():
            if visible:
                op.Set(Gf.Matrix4d(1).SetRotate(Gf.Rotation(Gf.Vec3d.ZAxis(), math.degrees(yaw)+90.))
                       * Gf.Matrix4d(1).SetTranslate(floor))
            if changed:
                visibility.Set(token)

    def preposition(self, command, seconds):
        """Move only the empty spreader. The real stroke starts from these measured axes."""
        _, plan = self.commands[command]
        if command not in self.approaches:
            self.approaches[command] = plan.sequence(self.current.get(plan.device, (0., 0., 0.)))
        motion = self.approaches[command]
        end = motion[1][2]
        elapsed = min(seconds, end)
        axes, _, _, _ = plan.sample(motion, elapsed)
        if self.current.get(plan.device) != axes[:3]:
            self.scene.yard_instances.move_metres(plan.device, *axes)
            self.current[plan.device] = axes[:3]
        return elapsed, end

    def advance(self, row):
        command = row['commandId']
        job, plan = self.commands[command]
        if command not in self.active:
            truck = self.scene.trucks.vehicles.get(plan.carrier)
            station = self.scene.order_station(job['id'], plan.device)
            x, y, ground, yaw = self.scene.stops[station]
            deck = Gf.Vec3d(x, y, ground + self.scene.trucks.deck_height_for(plan.carrier))
            if not truck or (truck['floor'] - deck).GetLength() > .06 or abs(math.sin(truck['heading']-yaw)) > .015:
                raise ValueError(f'{plan.device} 等待 {plan.carrier} 到达对位停车点')
            self.active[command] = plan.sequence(self.current.get(plan.device, (0., 0., 0.)))
        sequence = self.active[command]
        seconds = row.get('requested_progress', row['progress']) * row['duration_s']
        previous = self.applied_time.get(command, 0.)
        timeline = sequence[1]
        next_endpoint = bisect_right(timeline, previous + 1e-8)
        # On a slow frame still draw each contact and locking milestone. This
        # prevents the scene from skipping custody transitions at high speed.
        limit = timeline[min(next_endpoint, len(timeline) - 1)]
        wanted = max(previous, min(seconds, limit))
        if wanted == previous and command in self.applied_time:
            return False
        axes, floor, phase, complete = plan.sample(sequence, wanted)
        if command in self.picks and wanted >= timeline[4]:
            inst, identity = self.picks.pop(command)
            with Usd.EditContext(self.scene.stage, self.stock_layer):
                inst.InvisId(identity, Usd.TimeCode.Default())
                update_stock(self.scene.stage, stock_path(inst.GetPrim().GetName().removeprefix('Yard_')), {identity: ''})
        if phase == 'spreader':
            self.show_box(job, floor, plan.orientation)
            if previous < timeline[4]:
                self.scene.show_load(plan.carrier, None)
        elif phase == 'target' and previous < timeline[8]:
            # Once released the box stays on the truck or ground while the
            # empty spreader rises. Never write its transform again on ascent.
            if plan.operation == 'pick':
                self.show_box(job, floor, plan.orientation, visible=False)
                self.scene.show_load(plan.carrier, job['container'])
            else:
                _, dropped, _, _ = plan.sample(sequence, timeline[7])
                self.show_box(job, dropped, plan.orientation)
        self.scene.yard_instances.move_metres(plan.device, *axes)
        self.current[plan.device] = axes[:3]
        self.applied_time[command] = wanted
        self.scene.handoff_approvals[command] = complete
        return True
