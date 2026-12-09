"""Persist measured yard layout and simulation state from the active surveyed stage."""
import math
import re
import sys

from pxr import Gf, UsdGeom

from port_registered_parking import REGISTERED_PREFIXES
from port_equipment_labels import attribute, equipment, vehicle_type
from port_shadow import PortShadowStore
from waigaoqiao_runtime import yard_records

from .yard_queries import _survey_stacks


SLOT = re.compile(r'([A-Z0-9]{2})/(\d{1,3})/R(\d{1,2})')
SAMPLE_ID = 'WGQ-1C-04631'


def _container_at(key, slot, size=40, tier=1):
    match = SLOT.fullmatch(slot or '')
    if match:
        yard, bay, row = match.groups()
        return dict(id=key, yard=yard, bay=int(bay), row=int(row), tier=tier, size_ft=size, container_no=key)


def _layout(stage):
    for record in yard_records(stage):
        area = record.GetName().removeprefix('Yard_')
        numbers = attribute(record, 'iecs:bayNumbers') or ()
        centers = attribute(record, 'iecs:bayCentersENU') or ()
        corners = attribute(record, 'iecs:bayCornersENU') or ()
        rows = attribute(record, 'iecs:stackRowCenters') or ()
        yield dict(id=area, yard=area, row_count=len(rows), bays=[
            {'number': number, 'center_m': list(center), 'corners_m': [list(point) for point in corners[i*4:i*4+4]]}
            for i, (number, center) in enumerate(zip(numbers, centers))])


def _stock(stage, yards):
    for yard in yards:
        key = yard['id']
        for bay in _survey_stacks(stage, key):
            for item in bay['containers']:
                yield dict(id=item['container_id'], yard=key, bay=int(bay['bay_id'].split('/')[1]),
                           row=item['row'], tier=item['tier'], size_ft=item['size_ft'], container_no=item['container_no'])


def _positions(stage):
    from .device_locations import _survey_device

    cache = UsdGeom.XformCache()
    positions = {}
    for key, category, prim, record in equipment(stage):
        if UsdGeom.Imageable(prim).ComputeVisibility() == UsdGeom.Tokens.invisible:
            continue
        gantry = prim.GetChild('Gantry')
        transform = cache.GetLocalToWorldTransform(gantry or prim)
        xyz = list(transform.ExtractTranslation())
        data = {'id': key, 'category': category, 'position_m': xyz, 'frame': 'waigaoqiao-enu-m'}
        if record:
            info = _survey_device(stage, record, prim, cache, lambda *xy: None)
            if info:
                if info['axes']:
                    data['axes_m'] = info['axes']
                if info.get('yard'):
                    data['yard'] = info['yard']
        if category == 'vehicle':
            data['vehicle_type'] = vehicle_type(key, prim)
            forward = transform.TransformDir(Gf.Vec3d(0, -1, 0))
            data['heading_deg'] = math.degrees(math.atan2(forward[0], forward[1])) % 360
        # The driving actor replaces a parked copy when both share a number.
        if record or key not in positions:
            positions[key] = data
    return positions


def _actual_feed_owns_scene(stage, runtime):
    plc = sys.modules.get('waigaoqiao_rtg_control')
    control = plc.active_control(stage) if plc else None
    if control and control.owner == 'plc':
        return True
    twin = sys.modules.get('waigaoqiao_twin_driver')
    if twin and twin.twin_status(stage).get('mode') == 'follow':
        return True
    return bool(getattr(runtime, 'external', None))


class PortSceneShadow:
    def __init__(self, stage, project_root):
        self.stage = stage
        self.simulation = PortShadowStore(project_root)
        self.digital_twin = PortShadowStore(project_root, 'digital_twin')
        self.shadow_positions = {}
        self.batch_slots = {}
        self.sample_slot = '1C/046/R03'
        self.bootstrapped = False
        self.yards = None
        self.owned_last_check = False

    def tick(self, runtime):
        if self.yards is None:
            yards = list(_layout(self.stage))
            self.digital_twin.update_scene(yards=yards)
            self.yards = yards
        if _actual_feed_owns_scene(self.stage, runtime):
            self.owned_last_check = True
            return
        if not self.bootstrapped:
            self.shadow_positions = _positions(self.stage)
            stale = [item['id'] for item in self.simulation.snapshot()['devices']
                     if item['id'].startswith(REGISTERED_PREFIXES) and item['id'] not in self.shadow_positions]
            self.simulation.update_scene(yards=self.yards, devices=self.shadow_positions.values(),
                                         containers=_stock(self.stage, self.yards), remove_device_ids=stale, seed=True)
            self.bootstrapped = True
        positions = _positions(self.stage)
        if self.owned_last_check:
            # Do not persist the real feed's final pose after control is released.
            self.shadow_positions.update(positions)
            self.owned_last_check = False
        updates = [item for key, item in positions.items() if item != self.shadow_positions.get(key)]
        missing = [key for key in self.shadow_positions.keys() - positions.keys() if key.startswith(REGISTERED_PREFIXES)]
        containers, removed, batch_slots, sample_slot = self._inventory_changes(runtime)
        if updates or containers or removed or missing:
            self.simulation.update_scene(devices=updates, containers=containers, remove_container_ids=removed,
                                         remove_device_ids=missing)
            self.shadow_positions.update(positions)
            for key in missing:
                del self.shadow_positions[key]
        self.batch_slots, self.sample_slot = batch_slots, sample_slot

    def _inventory_changes(self, runtime):
        moved, removed = [], []
        batch_slots, sample_slot = self.batch_slots.copy(), self.sample_slot
        batch = getattr(runtime, 'batch', None)
        if batch:
            for key, cargo in batch.cargo.items():
                slot = cargo.get('location')
                entry = _container_at(key, slot)
                if slot != batch_slots.get(key):
                    if entry:
                        moved.append(entry)
                    else:
                        removed.append(key)
                    batch_slots[key] = slot
        else:
            batch_slots.clear()
        driver_module = sys.modules.get('rtg06_driver_runtime')
        driver = driver_module.active_rtg06_driver(self.stage) if driver_module else None
        motion = driver.motion if driver and driver.survey else None
        if motion and motion.yard_travel:
            if motion.locked:
                slot = None
            else:
                slot = next((key for key, point in motion.yard_travel.slots.items()
                             if (Gf.Vec3d(point) - motion.box_floor).GetLength() < .045), None)
                if slot is None and (motion.box_floor - motion.box_base).GetLength() < .045:
                    slot = '1C/046/R03'
            if slot != sample_slot:
                entry = _container_at(SAMPLE_ID, slot)
                if entry:
                    moved.append(entry)
                else:
                    removed.append(SAMPLE_ID)
                sample_slot = slot
        return moved, removed, batch_slots, sample_slot
