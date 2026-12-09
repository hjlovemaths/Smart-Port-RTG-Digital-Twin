"""Plan whole-port simulation orders against the composed yard and vessel geometry."""

import re

from pxr import Gf, Usd, UsdGeom

from iecs_core import quay_crossings, yard
from iecs_geometry import QUAY_PICKUP_LANE_X, TRUCK_LANE_X, front_20ft_load_forward
from iecs_ship_pickup import quay_clear_height
from large_vessel_layout import SHIP
from rtg_transfer_motion import YARD_OFFSETS, rtg_id, rtg_path
from ship_transfer_plan import crane_state, solve
from yard_inventory_loader import PORT_DEMO_YARDS_ROOT, container_center_y_for_bay
from yard_coordinate_mapping import VISUAL_YARD_LAYOUT_CENTER_X_M
from yard_extension_layout import EXTENSION_YARDS

LEGACY_CRANES = tuple(f'STS_{number:02d}' for number in range(1, 8))
CRANES = tuple(f'STS_{number:02d}' for number in range(1, 12))
FULL_CRANES = tuple(f'STS_{number:02d}' for number in range(1, 17))
PORT_YARD_OFFSETS = {**YARD_OFFSETS, **{n: x - VISUAL_YARD_LAYOUT_CENTER_X_M for n, x in EXTENSION_YARDS.items()}}
VESSELS = {f'berth_{number:02d}': SHIP if number == 1 else f'{SHIP}_BERTH_{number:02d}'
           for number in range(1, 5)}
QUAY_HANDOFF_LANES = (1, 2, 3, 4, 5)
SIM_SHIP_HOIST_MIN = -.16  # The native compact vessel's lowest deck box is below the original demo lift datum.
# The landside trolley rail on the composed STS model continues beyond lane 5.
SIM_SHIP_TROLLEY_MIN = -18.5
CAD_CRANE_ROOT = '/World/ImportedCranes'
YARD_BOX = re.compile(r'/Bay_([1234]C)_(\d+)/R01_T\d+_Container$')


def crane_prim(stage, crane):
    cad = stage.GetPrimAtPath(f'{CAD_CRANE_ROOT}/{crane}')
    if (cad and cad.IsActive() and cad.GetChild('HongKongSpreader')
            and UsdGeom.Imageable(cad).ComputeVisibility() != UsdGeom.Tokens.invisible):
        return cad
    return stage.GetPrimAtPath(f'/World/STSControls/{crane}')


def is_cad_crane(prim):
    return bool(prim and prim.GetParent().GetPath() == CAD_CRANE_ROOT)


def set_port_motion_limits(crane):
    crane.limits['hoist'] = (SIM_SHIP_HOIST_MIN, crane.limits['hoist'][1])
    crane.limits['trolley'] = (SIM_SHIP_TROLLEY_MIN, crane.limits['trolley'][1])


def install_fleet(stage, layer):
    """Switch visibility without editing references in the running render stage."""
    with Usd.EditContext(stage, layer):
        UsdGeom.Imageable(stage.GetPrimAtPath(SHIP + '/StructureSlots')).MakeInvisible()
        UsdGeom.Imageable(stage.GetPrimAtPath(SHIP + '/DispatchCargo')).MakeVisible()
        port = stage.GetPrimAtPath('/World/PortAndRTG')
        for prim in port.GetChildren():
            if prim.GetName().startswith('SMART_PORT_STATIC_RTG_'):
                UsdGeom.Imageable(prim).MakeInvisible()
        for number in YARD_OFFSETS:
            if number != 5:
                UsdGeom.Imageable(stage.GetPrimAtPath(rtg_path(number))).CreateVisibilityAttr().Set(
                    UsdGeom.Tokens.inherited)


class PortPlanner:
    def __init__(self, stage, engine, vehicle=None):
        self.stage = stage
        self.engine = engine
        self.vehicle = vehicle if vehicle and 'deck_size' in vehicle else None
        self.cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render'])

    def load_forward(self, size, length):
        if size != 20:
            return 0.
        if self.vehicle:
            return (self.vehicle['deck_size'][0] - length) / 2 - .08
        return front_20ft_load_forward(length)

    def _range(self, prim):
        return self.cache.ComputeWorldBound(prim).ComputeAlignedRange()

    def _used(self, point, x_tolerance=.4, y_tolerance=.4):
        return any(
            not cargo['owner'] and not cargo['location'].startswith('EXIT/')
            and abs(cargo['position'][0] - point[0]) < x_tolerance
            and abs(cargo['position'][1] - point[1]) < y_tolerance
            for cargo in self.engine.containers.values()
        )

    def _yard_reserved(self, point, length):
        for order in self.engine.orders.values():
            target = order['target']
            if target['kind'] != 'yard' or order['status'] == 'completed':
                continue
            cargo = self.engine.containers[order['container']]
            other_length = cargo.get('visual_size', (0., 2.6 if cargo['size_ft'] == 20 else 5.3, 0.))[1]
            x, y, _ = target['point']
            if abs(x - point[0]) < .5 and abs(y - point[1]) < (length + other_length) / 2 - .01:
                return True
        return False

    def _stock(self, root):
        prim = self.stage.GetPrimAtPath(root)
        if not prim:
            return
        for item in Usd.PrimRange(prim):
            if UsdGeom.Imageable(item) and UsdGeom.Imageable(item).ComputeVisibility() != 'invisible':
                yield item

    def _yard_stock(self, number):
        roots = [f'{PORT_DEMO_YARDS_ROOT}/Yard_{number:02d}']
        if number == 5:
            roots.append('/World/LiveContainers/YardInventory')
        for root in roots:
            for prim in self._stock(root):
                path = str(prim.GetPath())
                match = YARD_BOX.search(path)
                if match:
                    bounds = self._range(prim)
                    if not bounds.IsEmpty():
                        size = 20 if bounds.GetSize()[1] < 3 else 40
                        yield path, match[1], int(match[2]), bounds, size

    def _yard_location(self, number, block, bay, size, height, forward):
        if size == 40:
            slot = yard(block, bay)
        else:
            y = container_center_y_for_bay(block, bay, 20)
            slot = dict(id=f'{block}{bay:03d}/R1/T1', kind='yard', block=block, bay=bay,
                        point=[6.433333, y, .57], stop=[TRUCK_LANE_X, y, .085])
        offset = PORT_YARD_OFFSETS[number]
        slot['id'] = f'Y{number:02d}/' + slot['id']
        slot['point'][0] += offset
        slot['point'][2] = .12 + height / 2
        slot['stop'][0] += offset
        slot['stop'][1] += forward
        slot.update(yard=number, equipment=rtg_id(number))
        return slot

    def yard_pick(self, number, size):
        stock = list(self._yard_stock(number))
        tops = {}
        for item in stock:
            _, block, bay, bounds, _ = item
            key = block, bay
            if key not in tops or tops[key][3].GetMax()[2] < bounds.GetMax()[2]:
                tops[key] = item
        for path, block, bay, bounds, actual_size in sorted(tops.values(), key=lambda item: (item[3].GetMax()[2], item[0])):
            if actual_size != size or path in self.engine.reserved or self._used(bounds.GetMidpoint()):
                continue
            height, length = bounds.GetSize()[2], bounds.GetSize()[1]
            forward = self.load_forward(size, length)
            location = self._yard_location(number, block, bay, size, height, forward)
            location.update(id=path, point=list(bounds.GetMidpoint()))
            location['stop'][1] = bounds.GetMidpoint()[1] + forward
            return location, path, height, length
        raise ValueError(f'{number} 号场暂无可抓取的 {size} 尺演示箱')

    def yard_drop(self, number, size, height, length):
        stock = [item[3] for item in self._yard_stock(number)]
        forward = self.load_forward(size, length)
        for block in ('3C', '2C', '1C', '4C'):
            for bay in range(1 if size == 20 else 2, 42 if block == '4C' else 92, 2):
                slot = self._yard_location(number, block, bay, size, height, forward)
                x, y, _ = slot['point']
                occupied = any(abs(b.GetMidpoint()[0] - x) < .5
                               and b.GetMin()[1] < y + length / 2 - .01
                               and b.GetMax()[1] > y - length / 2 + .01 for b in stock)
                if not (occupied or self._yard_reserved(slot['point'], length)
                        or slot['id'] in self.engine.reserved or self._used(slot['point'], .5, length)):
                    return slot
        raise ValueError(f'{number} 号场暂无空闲的 {size} 尺地面箱位')

    def quay_slot(self, crane, size, lane=None, *, loading=False, height=None, length=None):
        prim = crane_prim(self.stage, crane)
        vessel = prim.GetAttribute('sts:servingVessel').Get() if prim else None
        if not vessel:
            raise ValueError(f'{crane} 未配置作业船舶')
        cad = is_cad_crane(prim)
        if cad:
            from smartport.agent_panel import imported_sts
            reach = lambda point: imported_sts.pose(self.stage, prim, point)
        else:
            state = crane_state(self.stage, prim)
            set_port_motion_limits(state)
            reach = lambda point: solve(self.stage, state, point)
        home = prim.GetAttribute('sts:homeY').Get()
        tops = {}
        for folder in ('DemoCargo', 'DispatchCargo', 'StructureSlots'):
            for box in self._stock(f'{vessel}/{folder}'):
                attr = box.GetAttribute('ship:zone')
                if not attr or attr.Get() != 'D' or box.GetAttribute('ship:sizeFt').Get() != size:
                    continue
                bounds = self._range(box)
                if bounds.IsEmpty() or abs(bounds.GetMidpoint()[1] - home) > 35:
                    continue
                key = box.GetAttribute('ship:bay').Get(), box.GetAttribute('ship:row').Get()
                if key not in tops or bounds.GetMax()[2] > tops[key][1].GetMax()[2]:
                    tops[key] = (str(box.GetPath()), bounds)
        lanes = (lane,) if lane else QUAY_HANDOFF_LANES
        for path, bounds in sorted(tops.values(), key=lambda item: (abs(item[1].GetMidpoint()[1] - home), -item[1].GetMidpoint()[0])):
            center = bounds.GetMidpoint()
            slot_id = path + '/Load' if loading else path
            if path in self.engine.reserved or path + '/Load' in self.engine.reserved or self._used(center):
                continue
            box_height = height if loading else bounds.GetSize()[2]
            box_length = length if loading else bounds.GetSize()[1]
            z = bounds.GetMax()[2] + box_height / 2 if loading else center[2]
            forward = self.load_forward(size, box_length)
            for number in lanes:
                x = QUAY_PICKUP_LANE_X + (number - 1) * 3.2
                stop = [x, center[1] + forward, .085]
                terminal_turn = vessel == VESSELS['berth_04']
                if not quay_crossings(stop, stop, None, {'kind': 'quay', 'terminal_turn': terminal_turn}):
                    continue
                truck_top = (self.vehicle['deck_z'] if self.vehicle else (.685 if loading else .625)) + box_height
                box_top = z + box_height / 2
                high = quay_clear_height(box_top, truck_top, box_height, cad=cad)
                try:
                    for point in ((center[0], center[1], box_top), (x, center[1], truck_top),
                                  (center[0], center[1], high), (x, center[1], high)):
                        reach(Gf.Vec3d(*point))
                except ValueError:
                    continue
                return dict(id=slot_id, kind='quay', lane=number, equipment=crane, vessel=vessel,
                            point=[center[0], center[1], z], stop=stop, terminal_turn=terminal_turn), path, box_height, box_length
        raise ValueError(f'{crane} 当前没有可用的 {size} 尺船箱位或车道')

    def order(self, flow, source_yard, target_yard, crane, lane, size):
        n = self.engine.sequence + 1
        if flow == 'unload':
            source, path, height, length = self.quay_slot(crane, size, lane)
        elif flow == 'gate_in':
            source, path, height, length = self.engine.gate_location(n), None, .904353, 2.475 if size == 20 else 5.15
        else:
            source, path, height, length = self.yard_pick(source_yard, size)
        if self.vehicle and path:
            width = self._range(self.stage.GetPrimAtPath(path)).GetSize()[0]
            deck_length, deck_width = self.vehicle['deck_size']
            if length + .16 > deck_length or width > deck_width:
                raise ValueError(f'箱体 {length:.2f} × {width:.2f} 米超出集卡可用承载面')
        if flow == 'load':
            target, _, _, _ = self.quay_slot(crane, size, lane, loading=True, height=height, length=length)
        elif flow == 'gate_out':
            target = self.engine.gate_location(n, outbound=True)
        else:
            target = self.yard_drop(target_yard, size, height, length)
        return source, target, path, length
