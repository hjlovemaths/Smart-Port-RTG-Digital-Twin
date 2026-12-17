"""Mirror RTG220 task snapshots and animate its simulated lane-side truck."""

from dataclasses import dataclass
import math
import re
import time

from pxr import Gf, Sdf, Usd, UsdGeom

from port_equipment_labels import MARKER, label_task_truck
from port_container_markings import number_box
from rtg_twin_state_receiver import (
    OmniverseRtgTwinDriver, _as_int, _requested_spreader_size_ft, _task_bay_slot_heights_m,
    _runinfo_field_value, _runinfo_message_text, _runinfo_truck_type_from_message,
    _task_container_height_m, _task_is_cancelled, _task_is_complete, _task_work_type,
)
from waigaoqiao_iecs_vehicles import SurveyFleet, _set_world
from waigaoqiao_kit_population import HEIGHT, MODELS
from waigaoqiao_live_bay import SurveyLiveBays
from waigaoqiao_rtg220_live import AREAS, TRUCK_STOP_M, TRUCK_STOP_READINGS_M
from waigaoqiao_runtime import MAP_ROOT, surveyed_bay


ROOT = '/World/RTG220TaskVisuals'
TRUCK_ID = 'RTG220_TaskTruck'
TRUCK_SPEED_MPS = 5.
TRUCK_SPAWN_RETRY_SECONDS = 3.
TRUCK_DOCK_TRIM_LIMIT_M = .35
TRUCK_PICKUP_HEIGHT_TOLERANCE_M = .45
TRUCK_DOCK_TRIM_DEADBAND_M = .015
TRUCK_SLOT_MESSAGE = re.compile(r'箱位置\s*[:：]\s*(前小箱|后小箱)\s*[,，]\s*ID\s*[:：]?\s*(\d+)', re.IGNORECASE)
TRUCK_MESSAGE_TASK_ID = re.compile(r'(?<![a-z])ID\s*[:：]?\s*(\d+)', re.IGNORECASE)
SWITCH_CARGO = ROOT + '/SwitchCargo'


@dataclass(frozen=True)
class TaskBay:
    area: str
    number: int
    row: int | None
    tier: int | None
    feet: int

    @classmethod
    def parse(cls, position, size):
        location = OmniverseRtgTwinDriver._parse_task_position_details(position)
        if not location or location[0] not in AREAS:
            return None
        area, number, row, tier = location
        feet = OmniverseRtgTwinDriver._container_size_ft(size, number)
        if feet == 40 and number % 2:
            number += 1
        elif feet == 20 and not number % 2:
            number = max(1, number - 1)
        return cls(area, number, row, tier, feet)

    @property
    def slot(self):
        return self.area, self.number, self.row, self.tier


def task_bays(task, kind):
    size = task.get('containerSize')
    source = TaskBay.parse(task.get('startPos') or task.get('sourcePos'), size)
    if kind == 'SWITCH' and source:
        size = source.feet
    target = TaskBay.parse(task.get('endPos') or task.get('targetPos'), size)
    primary = (source or target) if kind in ('UNLOAD', 'SWITCH') else (target or source)
    return primary, target


def _define_task_box(stage, path, task, feet, height, identity=0):
    templates = stage.GetPrimAtPath(MODELS)
    choices = [prim for prim in templates.GetAllChildren() if prim.GetName().startswith(f'C{feet}_')]
    if not choices:
        raise ValueError(f'当前场景缺少 {feet} 尺集装箱模型')
    cargo = UsdGeom.Xform.Define(stage, path).GetPrim()
    cargo.SetDisplayName(str(task.get('containerNo') or '作业箱'))
    shell = UsdGeom.Xform.Define(stage, cargo.GetPath().AppendChild('Box'))
    shell.AddScaleOp().Set(Gf.Vec3f(1., 1., height / HEIGHT))
    mesh = stage.DefinePrim(shell.GetPath().AppendChild('Model'), 'Mesh')
    model = choices[identity % len(choices)]
    mesh.GetReferences().AddInternalReference(model.GetPath())
    number_box(stage, shell.GetPath(), task.get('containerNo') or '', feet, model.GetName(), height)
    return cargo


@dataclass
class SwitchCargo:
    key: tuple[str, TaskBay, TaskBay]
    height: float
    phase: str = 'waiting'
    source_slot: tuple | None = None
    prim: Usd.Prim | None = None
    floor: Gf.Vec3d | None = None


class SurveyTaskTruck:
    def __init__(self, stage, layer, task, bay, guide, kind, slot):
        self.stage, self.layer, self.bay, self.guide, self.kind = stage, layer, bay, guide, kind
        self.key = str(task['taskId']), kind, bay.area, bay.number, bay.feet
        _, _, center, _ = surveyed_bay(stage, f'{bay.area}/{bay.number}')
        self.bay_station = Gf.Dot(Gf.Vec3d(*center, 0.) - guide.origin, guide.along)
        yard = stage.GetPrimAtPath(f'{MAP_ROOT}/Yard_{bay.area}')
        self.lane_limits = yard.GetAttribute('iecs:workStationRangeM').Get()
        # The surveyed 2C–4C arrows point toward decreasing stations.
        # Older copies of waisi omit the direction, but use these same lanes.
        self.direction = yard.GetAttribute('iecs:truckLaneTravelDirection').Get() or -1
        if self.direction not in (-1, 1):
            raise ValueError(f'{bay.area} 集卡作业车道方向标定无效')
        self.heading = math.atan2(self.direction * guide.along[1], self.direction * guide.along[0])
        self.fleet = SurveyFleet(stage, layer, root=ROOT, hide_original=False)
        self._set_dock(slot)
        low, high = self.lane_limits
        self.station = max(low, min(high, self.dock - self.direction * 26.))
        self.truck = self.fleet.spawn(TRUCK_ID, self.deck(), self.heading)
        self.size_ft = bay.feet
        self.phase = 'approaching'
        self.depart_requested = False
        self.carry = 'truck' if kind == 'LOAD' else ''
        self.cargo_floor = None
        self.saw_lock = False
        self.landed_slot = None
        self.vehicle_label = ('', '')
        self.height = _task_container_height_m(task)
        with Usd.EditContext(stage, layer):
            self._select_locks()
            self.truck.SetDisplayName('RTG_220 测试集卡')
            self.truck.CreateAttribute('smartPort:simulated', Sdf.ValueTypeNames.Bool, custom=True).Set(True)
            self.truck.CreateAttribute('smartPort:taskId', Sdf.ValueTypeNames.String, custom=True).Set(self.key[0])
            stage.OverridePrim(self.truck.GetPath().AppendChild(MARKER)).SetActive(False)
            self.cargo = _define_task_box(stage, ROOT + '/TruckCargo', task, self.size_ft, self.height)
        self.update_cargo()

    def sync_number(self, task, runinfo):
        box_number = str(task.get('containerNo') or '').strip()
        if box_number and box_number != self.cargo.GetDisplayName():
            with Usd.EditContext(self.stage, self.layer):
                self.cargo.SetDisplayName(box_number)
                number_box(self.stage, self.cargo.GetChild('Box').GetPath(), box_number,
                           self.size_ft, 'weathered_blue', self.height)
        number = str(task.get('carNo') or '').strip()
        vehicle_type = str(task.get('carType') or '').strip().upper()
        if not number or not vehicle_type:
            message = _runinfo_message_text(runinfo)
            report_id = TRUCK_MESSAGE_TASK_ID.search(message)
            reported_number = _runinfo_field_value(message, '任务车号')
            same_task = report_id.group(1) == self.key[0] if report_id else number and reported_number == number
            if same_task:
                number = number or reported_number or _runinfo_field_value(message, '车号')
                vehicle_type = (vehicle_type or _runinfo_field_value(message, '任务车类型')
                                or _runinfo_field_value(message, '车类型')
                                or _runinfo_truck_type_from_message(message)).upper()
        previous_number, previous_type = self.vehicle_label
        number = number or previous_number
        if vehicle_type in ('', '--', '集卡', '进箱集卡'):
            vehicle_type = previous_type
        if not number or (number, vehicle_type) == self.vehicle_label:
            return
        with Usd.EditContext(self.stage, self.layer):
            label_task_truck(self.truck, number, plate=vehicle_type in ('OTK', '外集卡'))
            self.truck.SetDisplayName(number)
        self.vehicle_label = number, vehicle_type

    def _set_dock(self, slot):
        offset = self.fleet.short_slot_forward(slot) if slot else 0.
        dock = self.bay_station - self.direction * offset
        low, high = self.lane_limits
        if not low <= dock <= high:
            raise ValueError(f'{self.bay.area}/{self.bay.number:03d} 超出集卡作业车道')
        self.slot, self.slot_forward, self.dock = slot, offset, dock
        self.exit = max(low, min(high, dock + self.direction * 26.))

    def _select_locks(self):
        locks = self.truck.GetVariantSet('deckLocks')
        layout = 'ISO40' if self.size_ft == 40 else 'ISO20' + (self.slot or '').title()
        if layout in locks.GetVariantNames():
            locks.SetVariantSelection(layout)

    def set_slot(self, slot):
        if not slot or slot == self.slot or self.depart_requested:
            return
        self._set_dock(slot)
        with Usd.EditContext(self.stage, self.layer):
            self._select_locks()
        if self.phase == 'stopped' or (self.station - self.dock) * self.direction >= 0.:
            self.station = self.dock
            self.fleet.move(TRUCK_ID, self.deck(), self.heading)
            if self.carry == 'truck':
                self.update_cargo()

    def deck(self):
        point = self.guide.origin + self.guide.along * self.station + self.guide.across * self.guide.truck_x
        point[2] = self.guide.truck_road_z + self.fleet.deck_height
        return point

    def _trim_load_dock(self, contact, locked):
        if abs(contact[2] - (self.deck()[2] + self.height)) > TRUCK_PICKUP_HEIGHT_TOLERANCE_M:
            return
        # The selected front/rear slot is offset from the trailer centre.
        # Adjust along the lane only and always bound against the nominal dock.
        station = Gf.Dot(contact - self.guide.origin, self.guide.along) - self.direction * self.slot_forward
        low, high = self.lane_limits
        deadband = 1e-6 if locked else TRUCK_DOCK_TRIM_DEADBAND_M
        if (low <= station <= high and abs(station - self.dock) <= TRUCK_DOCK_TRIM_LIMIT_M
                and abs(station - self.station) > deadband):
            self.station = station
            self.fleet.move(TRUCK_ID, self.deck(), self.heading)

    def matches_pose(self, pose):
        return (str(pose.get('currentField')).strip().upper() == self.bay.area
                and abs(_as_int(pose.get('currentBay'), -9) - self.bay.number) <= 1)

    def sync_lock(self, pose, locked, contact):
        if self.depart_requested or self.phase == 'done' or not self.matches_pose(pose):
            return
        point = None
        lo, hi = TRUCK_STOP_READINGS_M
        if (self.kind == 'LOAD' and self.phase == 'stopped' and self.carry == 'truck'
                and lo <= float(pose['trolleyMeter']) <= hi):
            point = contact()
            self._trim_load_dock(point, locked)
        if locked:
            self.saw_lock = True
            self.carry = 'spreader'
        elif self.carry == 'spreader':
            at_truck = abs(float(pose['trolleyMeter']) - TRUCK_STOP_M) <= 1.5
            if self.kind == 'UNLOAD' and at_truck:
                self.finish(carry_on_truck=True)
            elif self.kind == 'LOAD':
                # A release over the yard is settled by the slot-aware task
                # visualizer before detaching the carried model here.
                self.carry = 'truck' if at_truck else ''
        if self.carry == 'spreader' and point is None:
            point = contact()
        self.update_cargo(point)

    def finish(self, *, carry_on_truck):
        if self.phase != 'done':
            self.depart_requested = True
            if self.phase == 'stopped':
                self.phase = 'leaving'
            self.carry = 'truck' if carry_on_truck else ''
            self.update_cargo()

    def tick(self, dt):
        if self.phase in ('stopped', 'done'):
            return
        destination = self.dock if self.phase == 'approaching' else self.exit
        delta = destination - self.station
        # If the PLC finishes before the simulated truck reaches the bay, finish
        # the approach and then depart along the same measured lane.
        self.station += math.copysign(min(abs(delta), TRUCK_SPEED_MPS * dt), delta)
        self.fleet.move(TRUCK_ID, self.deck(), self.heading)
        if self.carry != 'spreader':
            self.update_cargo()
        if self.station == destination:
            if self.phase == 'approaching':
                self.phase = 'leaving' if self.depart_requested else 'stopped'
            else:
                self.phase = 'done'

    def update_cargo(self, contact=None):
        if self.carry == 'spreader' and contact is None:
            return
        if self.carry:
            if self.carry == 'truck':
                floor = self.deck() + self.guide.along * (self.direction * self.slot_forward)
            else:
                floor = contact - Gf.Vec3d(0., 0., self.height)
            if floor != self.cargo_floor:
                matrix = self.guide.pose(self.station)
                matrix.SetTranslateOnly(floor)
                _set_world(self.stage, self.layer, self.cargo, matrix)
                self.cargo_floor = floor
        image = UsdGeom.Imageable(self.cargo)
        visible = 'inherited' if self.carry else 'invisible'
        if image.GetVisibilityAttr().Get() != visible:
            with Usd.EditContext(self.stage, self.layer):
                image.CreateVisibilityAttr().Set(visible)


class RTG220TaskVisuals:
    def __init__(self, stage, control):
        self.stage, self.control = stage, control
        self.layer = Sdf.Layer.CreateAnonymous('waisi_rtg220_bays.usda')
        stage.GetSessionLayer().subLayerPaths.insert(0, self.layer.identifier)
        self.stock = SurveyLiveBays(stage, self.layer)
        self.switch = None
        self.truck = None
        self.truck_layer = None
        self.truck_failure = None
        self.finished_key = None
        self.truck_slot_hint = None
        self.locked = False
        self.size_set = False

    def pickup_hoist_m(self, task, pose):
        truck = self.truck
        if (truck is None or truck.kind != 'LOAD' or truck.phase != 'stopped' or truck.depart_requested
                or truck.carry not in ('truck', 'spreader') or not isinstance(task, dict)
                or str(task.get('taskId')) != truck.key[0] or not truck.matches_pose(pose)):
            return None
        trolley = pose.get('trolleyMeter')
        lo, hi = TRUCK_STOP_READINGS_M
        if type(trolley) in (int, float) and lo <= trolley <= hi:
            return truck.deck()[2] + truck.height - truck.guide.origin[2]
        return None

    def sync(self, raw_task, pose, runinfo=None):
        if match := TRUCK_SLOT_MESSAGE.search(_runinfo_message_text(runinfo)):
            label, task_id = match.groups()
            self.truck_slot_hint = (task_id, 'front' if label == '前小箱' else 'rear')
        task = raw_task if isinstance(raw_task, dict) and raw_task.get('taskId') else {}
        kind = _task_work_type(task)
        bay, target = task_bays(task, kind)
        lock_end = bool(_as_int(pose.get('lockState'), 0))
        if pose.get('unlockState') is None or lock_end != bool(_as_int(pose['unlockState'], 0)):
            self.locked = lock_end
        completed = _task_is_complete(task)
        cancelled = _task_is_cancelled(task)
        terminal = completed or cancelled
        size = bay.feet if bay and not terminal else _requested_spreader_size_ft(pose, {})
        # An active task supplies its requested endpoint. Hold the current
        # spreader length while a box is suspended.
        if size and (not self.locked or not self.size_set):
            self.control.set_spreader_size(size)
            self.size_set = True
        bay_map = task.get('bayMap')
        if kind == 'LOAD':
            bay_map = task.get('targetBayMap') or bay_map
        self._bay_snapshot(bay, task, bay_map)
        if bay and not terminal and bay.row in range(1, 7) and bay.tier in range(1, 7):
            slot = bay.slot
            if kind == 'SWITCH' and (levels := self.stock.stack_heights(slot)):
                slot = (*slot[:3], len(levels))
            same_switch = self.switch and self.switch.key[0] == str(task['taskId'])
            if kind in ('SWITCH', 'UNLOAD') and not (same_switch and self.switch.phase != 'waiting'):
                self.stock.identify(slot, str(task.get('containerNo') or '').strip())
            if not str(task.get('containerNo') or '').strip():
                current = self.truck and self.truck.key[0] == str(task['taskId'])
                task = dict(task, containerNo=self.truck.cargo.GetDisplayName() if current else self.stock.number(slot))
        if kind == 'SWITCH' and target and bay and (target.area, target.number) != (bay.area, bay.number):
            self._bay_snapshot(target, task, task.get('targetBayMap'))
        self._sync_switch(task, bay if kind == 'SWITCH' else None, target, pose, terminal)
        key = (str(task['taskId']), kind, bay.area, bay.number, bay.feet) if bay and kind in ('LOAD', 'UNLOAD') else None
        truck = self.truck
        if (truck and truck.kind == 'LOAD' and truck.carry == 'spreader'
                and (key == truck.key or not task) and not cancelled):
            if not self.locked:
                self._land_load(truck, pose)
            elif terminal or not task:
                # A completion message can reach TwinState before the PLC's
                # confirmed unlock. The carried box still belongs to the crane.
                truck.update_cargo(self.control.contact())
                return
        if terminal or key is None:
            if self.truck and not self.truck.depart_requested:
                same_task = key == self.truck.key
                carry = (self.truck.kind == 'UNLOAD' and self.truck.saw_lock
                         if completed and same_task else self.truck.carry == 'truck')
                self.truck.finish(carry_on_truck=carry)
            return
        slot = None
        if bay.feet == 20 and self.truck_slot_hint and self.truck_slot_hint[0] == key[0]:
            slot = self.truck_slot_hint[1]
        if key != self.finished_key and (not self.truck or self.truck.key != key):
            if self.truck and self.truck.depart_requested:
                return
            request = key, slot
            if self.truck_failure:
                rejected, retry_after, error = self.truck_failure
                if rejected == request and time.monotonic() < retry_after:
                    raise ValueError(error)
                self.truck_failure = None
            self._remove_truck()
            if self.truck_layer is None:
                self.truck_layer = Sdf.Layer.CreateAnonymous('waisi_rtg220_truck.usda')
                self.stage.GetSessionLayer().subLayerPaths.insert(0, self.truck_layer.identifier)
            try:
                self.truck = SurveyTaskTruck(self.stage, self.truck_layer, task, bay, self.control.guides[bay.area], kind, slot)
            except Exception as error:
                self._remove_truck()
                self.truck_failure = request, time.monotonic() + TRUCK_SPAWN_RETRY_SECONDS, str(error)
                raise
        if self.truck and self.truck.key == key:
            self.truck.sync_number(task, runinfo)
            self.truck.set_slot(slot)
            self.truck.sync_lock(pose, self.locked, self.control.contact)
            self.stock.omit(bay.slot if kind == 'UNLOAD' and self.truck.saw_lock else None)

    def _land_load(self, truck, pose):
        bay = truck.bay
        if bay.row not in range(1, 7) or bay.tier not in range(1, 7):
            return
        contact = self.control.contact()
        floor = self._aligned_slot_floor(bay.slot, pose, contact, contact[2] - truck.height)
        if floor is None:
            return
        self.stock.land_box(bay.slot, truck.size_ft, truck.height, floor, truck.cargo.GetDisplayName())
        truck.landed_slot = bay.slot
        truck.finish(carry_on_truck=False)

    def _sync_switch(self, task, source, target, pose, terminal):
        if (source and target and source.slot != target.slot and
                all(value in range(1, 7) for value in (source.row, source.tier, target.row, target.tier))):
            key = str(task['taskId']), source, target
            if self.switch is None or self.switch.key != key:
                self._clear_switch()
                self.switch = SwitchCargo(key, _task_container_height_m(task))
        elif task or (self.switch and self.switch.phase != 'carrying'):
            self._clear_switch()
            return

        move = self.switch
        if move is None or move.phase == 'placed':
            return
        if _task_is_cancelled(task):
            self._clear_switch()
            return
        _, source, target = move.key
        if move.phase == 'waiting' and (not self.locked or terminal):
            return
        contact = self.control.contact()
        box_floor = contact - Gf.Vec3d(0., 0., move.height)
        if move.phase == 'waiting':
            if not self._at_switch_slot(source.slot, pose, contact):
                return
            heights = self.stock.stack_heights(source.slot)
            # The source position can carry an old tier. Pick the actual top
            # shown by the task map, matching the highlighted source in the HUD.
            tier = len(heights) if heights else source.tier
            move.source_slot = source.area, source.number, source.row, tier
            identity = source.number * 100 + source.row * 10 + tier
            with Usd.EditContext(self.stage, self.layer):
                move.prim = _define_task_box(self.stage, SWITCH_CARGO, task, source.feet, move.height, identity)
            self._move_switch_box(move, source.area, box_floor)
            self.stock.lift_switch(move.source_slot)
            move.phase = 'carrying'
        elif self.locked:
            self._move_switch_box(move, source.area, box_floor)
        elif (floor := self._aligned_slot_floor(target.slot, pose, contact, box_floor[2])) is not None:
            self.stock.land_switch(move.source_slot, target.slot, source.feet, move.height, floor)
            self._remove_switch_box()
            move.phase = 'placed'
        elif self._at_switch_slot(move.source_slot, pose, contact) or not task or terminal:
            self._remove_switch_box()
            self.stock.lift_switch(None)
            move.phase = 'waiting'

    def _at_switch_slot(self, slot, pose, contact):
        return self._aligned_slot_floor(slot, pose, contact, contact[2]) is not None

    def _aligned_slot_floor(self, slot, pose, contact, fallback_z):
        area = slot[0]
        if str(pose.get('currentField')).strip().upper() != area:
            return None
        guide = self.control.guides[area]
        floor = self.stock.slot_position(slot, fallback_z)
        delta = contact - floor
        if abs(Gf.Dot(delta, guide.across)) <= 1.2 and abs(Gf.Dot(delta, guide.along)) <= 1.35:
            return floor
        return None

    def _move_switch_box(self, move, area, floor):
        if floor != move.floor:
            matrix = self.control.guides[area].pose(0.)
            matrix.SetTranslateOnly(floor)
            _set_world(self.stage, self.layer, move.prim, matrix)
            move.floor = floor

    def _remove_switch_box(self):
        if self.switch.prim:
            with Usd.EditContext(self.stage, self.layer):
                self.stage.RemovePrim(SWITCH_CARGO)
            self.switch.prim = self.switch.floor = None

    def _clear_switch(self):
        if self.switch is not None:
            self._remove_switch_box()
            self.stock.lift_switch(None)
            self.switch = None

    def _bay_snapshot(self, bay, task, value):
        pattern = str(value or '').strip()
        if bay and re.fullmatch(r'[0-6]{6}', pattern):
            heights = _task_bay_slot_heights_m(task, pattern, bay.row, bay.tier)
            self.stock.update(bay.area, bay.number, bay.feet, heights, task.get('taskId'))

    def tick(self, dt):
        if self.truck:
            self.truck.tick(dt)
            if self.truck.phase == 'done':
                self.finished_key = self.truck.key
                self._remove_truck()

    def follow_spreader(self):
        if not self.locked:
            return
        truck, move = self.truck, self.switch
        if truck and truck.carry == 'spreader':
            truck.update_cargo(self.control.contact())
        if move and move.phase == 'carrying':
            floor = self.control.contact() - Gf.Vec3d(0., 0., move.height)
            self._move_switch_box(move, move.key[1].area, floor)

    def _remove_truck(self):
        if self.truck_layer is not None:
            with Sdf.ChangeBlock():
                for path in (ROOT, f'{MAP_ROOT}/Equipment/{TRUCK_ID}'):
                    if spec := self.truck_layer.GetPrimAtPath(path):
                        parent = spec.nameParent
                        del parent.nameChildren[spec.name]
                        self.truck_layer.ScheduleRemoveIfInert(parent)
        self.truck = None
        self.stock.omit(None)

    def status(self):
        return {'spreader_size_ft': self.control.size_ft, 'authoritative_bays': len(self.stock.snapshots),
                'truck_phase': self.truck.phase if self.truck else 'idle',
                'truck_slot': self.truck.slot if self.truck else None,
                'load_landed_slot': self.truck.landed_slot if self.truck else None,
                'switch_phase': self.switch.phase if self.switch else 'idle'}

    def close(self):
        self._remove_truck()
        layers = self.stage.GetSessionLayer().subLayerPaths
        if self.truck_layer is not None:
            layers.remove(self.truck_layer.identifier)
            self.truck_layer = None
        layers.remove(self.layer.identifier)
