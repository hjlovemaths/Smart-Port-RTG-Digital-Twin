"""Run externally assigned unloading groups on the same surveyed motion engine."""

from dataclasses import replace
from math import pi, remainder, tau
import re

from pxr import Usd

from waigaoqiao_iecs_batch import SurveyBatch, TRUCKS
from waigaoqiao_iecs_routes import SurveyRoads
from waigaoqiao_iecs_vehicles import SurveyFleet, SurveyQuay, _hide
from waigaoqiao_iecs_yard import survey_yard_sites


class UnloadGroup:
    """One calibrated bridge, yard and vehicle served by its own protocol state."""

    def __init__(self, batch, crane, yard, vehicle_id, ship_slot):
        self.batch = batch
        self.crane = crane
        self.yard = yard
        self.yard_key = yard.equipment
        self.vehicle_id = vehicle_id
        self.ship_slot = ship_slot
        self.source = batch._slot(crane, 1)
        self.actors = batch.actors
        self.cargo = batch.cargo
        self.handlers = batch.handlers
        self.dispatch = None
        self.order_id = None
        self.targets = {}
        for scene_slot, point in yard.slots.items():
            block, bay, row_text = scene_slot.split('/')
            row = int(row_text[1:])
            if 1 <= row <= 6:
                wire_slot = f'{block}{bay}/R{row}/T1'
                self.targets[wire_slot] = dict(kind='yard', id=wire_slot, scene_slot=scene_slot,
                    station=self.yard_key, point=list(point), stop=list(yard.dock), equipment=self.yard_key,
                    block=block, bay=int(bay), row=row, tier=1)
        if not self.targets:
            raise ValueError(f'{self.yard_key} 缺少可用于卸船的 40 尺空箱位')

    def submit_unload(self, box):
        batch = self.batch
        runtime = batch.runtime
        if self.order_id:
            raise ValueError(f'{self.crane} 当前接入已绑定卸船工单')
        if box in self.cargo:
            raise ValueError(f'箱号 {box} 已用于另一条卸船工单')
        source = dict(self.source)
        target = next(iter(self.targets.values()))
        prim = batch.fleet.spawn_cargo(box, source['point'], batch.stops[self.crane][3])
        with Usd.EditContext(batch.stage, batch.layer):
            self.actors[self.crane].hide_stock()
        self.cargo[box] = dict(id=box, prim=prim, station=self.crane, location=source['id'],
                              slots={self.crane: source, self.yard_key: target})
        runtime.sequence += 1
        oid = f'IECS-{runtime.sequence:05d}'
        order = dict(id=oid, flow='unload', status='queued', vehicle=None, requested_vehicle=self.vehicle_id,
                     container=box, source=source, target=target, step=0, step_name='等待 IECS 派车', wait_reason='',
                     created_at=runtime.time, started_at=None, elapsed_s=0., wait_s=0., size=40, size_ft=40,
                     path=[], port=True)
        runtime.orders[oid] = order
        runtime.created(order)
        self.order_id = oid
        batch.awaiting_dispatch[oid] = self
        return oid


class SurveyFleetBatch(SurveyBatch):
    """Share lane and equipment reservations among independent protocol sessions."""

    def __init__(self, runtime, groups):
        self.assignments = {}
        for qc, (yard, vehicle) in groups.items():
            match = re.fullmatch(r'STS_?(\d{2})', qc.upper())
            if not match or vehicle not in TRUCKS:
                raise ValueError(f'无效的外高桥桥吊或集卡映射 {qc} / {vehicle}')
            self.assignments[qc] = f'STS_{match[1]}', yard, vehicle
        if not self.assignments or any(len(set(values)) != len(self.assignments)
                                       for values in zip(*self.assignments.values())):
            raise ValueError('每组卸船仿真须使用各自的桥吊、场桥和集卡')
        self.groups = {}
        self.groups_by_vehicle = {}
        self.awaiting_dispatch = {}
        self.waiting = {}
        super().__init__(runtime, len(self.assignments))

    def _prepare(self):
        self.fleet = SurveyFleet(self.stage, self.layer)
        self.roads = SurveyRoads(self.stage)
        lot = self.stage.GetPrimAtPath('/World/SoutheastParking')
        xs, ys = zip(*lot.GetAttribute('parking:cornersENU').Get())
        self.parking_bounds = (min(xs), min(ys), max(xs), max(ys))
        self.cranes = [crane for crane, _, _ in self.assignments.values()]
        self.yards = {}
        sites = {site.equipment: site for site in survey_yard_sites(self.stage)}
        stock_paths = set()
        for qc, (crane, yard_key, vehicle) in self.assignments.items():
            if yard_key not in sites:
                raise ValueError(f'{yard_key} 在当前场景没有可见且有空箱位的 40 尺交接场桥')
            stall = TRUCKS.index(vehicle)
            if stall >= len(self.roads.homes):
                raise ValueError(f'外高桥场景缺少 {vehicle} 的停车位')
            path, home = self.roads.homes[stall]
            home = tuple(home)
            quay = self.actors[crane] = SurveyQuay(self.stage, self.layer, self.fleet, crane=crane,
                                                  slot_count=1, use_ship_stock=True, hide_ship_stock=False)
            stock = quay.stock_paths[0]
            ship_slot = self.stage.GetPrimAtPath(stock).GetAttribute('ship:location').Get()
            if not ship_slot or stock in stock_paths:
                raise ValueError(f'{crane} 缺少独立可达的船图箱位')
            stock_paths.add(stock)
            self.stops[crane] = self._road_pose(quay.dock_deck, quay.dock_heading)
            self.station_kind[crane] = 'quay'
            self.slots[crane] = iter(((ship_slot, quay.slots[0]),))
            yard = self._connected_yard(sites[yard_key], self.stops[crane], home)
            self.yards[yard_key] = yard
            self._register_station(yard_key)
            group = UnloadGroup(self, crane, yard, vehicle, ship_slot)
            self.groups[qc] = self.groups_by_vehicle[vehicle] = group
            self.homes[vehicle] = home
            with Usd.EditContext(self.stage, self.layer):
                _hide(self.stage, path)
            self._spawn(vehicle, home, 'parking')

    def _connected_yard(self, site, quay, home):
        self._leg(home, quay)
        for heading in (site.heading, remainder(site.heading + pi, tau)):
            stop = self._road_pose(site.dock, heading)
            if not self.roads.can_connect(stop):
                continue
            try:
                self._leg(quay, stop)
                self._leg(stop, home)
            except ValueError:
                continue
            return replace(site, heading=heading)
        raise ValueError(f'{site.equipment} 缺少可通行的堆场交接路线')

    @property
    def active(self):
        return bool(self.awaiting_dispatch or self.pending or self.trips)

    def _assign_ready_orders(self):
        for oid, group in tuple(self.awaiting_dispatch.items()):
            if group.dispatch is not None and group.dispatch.qc_dispatched:
                self.pending.append(oid)
                del self.awaiting_dispatch[oid]
        super()._assign_ready_orders()

    def _ready(self, key, step, continuation):
        order = self.runtime.orders[self.vehicles[key]['order']]
        order['step'] = step
        reason = self.groups_by_vehicle[key].dispatch.step_gate(order)
        self._record_wait(order, reason)
        if reason:
            self.vehicles[key]['status'] = 'waiting_iecs'
            self.waiting[key] = step, continuation
        else:
            continuation(key)

    def _begin_leg(self, key):
        self._ready(key, self.trips[key][0][0], super()._begin_leg)

    def _arrive(self, key):
        step = self.trips[key][0][0]
        if step in (0, 2):
            self._ready(key, step + 1, super()._arrive)
        else:
            super()._arrive(key)

    def advance(self, dt):
        for key, (step, continuation) in tuple(self.waiting.items()):
            del self.waiting[key]
            self._ready(key, step, continuation)
            if key in self.waiting:
                self.runtime.orders[self.vehicles[key]['order']]['wait_s'] += dt
        super().advance(dt)
