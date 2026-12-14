"""Run the documented IECS unloading handshake against the surveyed digital twin."""
from dataclasses import replace
from hashlib import sha256
from ipaddress import IPv4Address
from math import dist, pi, remainder, tau
import json
import re
import threading
import time
from urllib.parse import urlsplit

from pxr import Usd, UsdGeom

from iecs_external import ExternalDispatch, _yard_id
from port_shadow import PortShadowStore
from waigaoqiao_iecs_batch import SurveyBatch, TRUCKS
from waigaoqiao_iecs_routes import SurveyRoads
from waigaoqiao_iecs_runtime import DATABASE, SurveyHandoff, external_scene_crane
from waigaoqiao_iecs_vehicles import SurveyFleet, SurveyQuay, _hide, world_floor
from waigaoqiao_iecs_yard import survey_yard_sites


def validate_config(config):
    crane = external_scene_crane(config)
    if config.vehicle_type != 'ITK' or not 1 <= config.truck_number <= len(TRUCKS):
        raise ValueError('外高桥联调的集卡类型为 ITK，场景车位编号为 1–12')
    callback = urlsplit(config.callback)
    if (callback.scheme not in ('http', 'https') or not callback.hostname or callback.username or
            callback.password or callback.path not in ('', '/') or callback.query or callback.fragment or
            callback.port == 0):
        raise ValueError('IECS 回调须配置为 HTTP(S) 源地址')
    bind, peer, destination = map(IPv4Address, (config.bind, config.peer, callback.hostname))
    if bind.is_unspecified or peer.is_unspecified or destination.is_unspecified:
        raise ValueError('请指定实际监听、对端和回调 IP')
    if not all(address.is_loopback for address in (bind, peer, destination)):
        if not config.token or any(address.is_loopback for address in (bind, peer, destination)):
            raise ValueError('外网联调须配置各端实际 IP 及 IECS 接入令牌')
    return crane


class SurveyExternalBatch(SurveyBatch):
    def __init__(self, runtime, crane, truck_number, rtg='RTG'):
        self.vehicle_id = TRUCKS[truck_number - 1]
        self.home_index = truck_number - 1
        self.requested_rtg = 'RTG_06' if rtg.upper() == 'RTG06' else rtg.upper()
        self.waiting = None
        self.dispatch = None
        self.queued = False
        super().__init__(runtime, 1, crane)

    def _prepare(self):
        self.fleet = SurveyFleet(self.stage, self.layer)
        self.roads = SurveyRoads(self.stage)
        lot = self.stage.GetPrimAtPath('/World/SoutheastParking')
        xs, ys = zip(*lot.GetAttribute('parking:cornersENU').Get())
        self.parking_bounds = (min(xs), min(ys), max(xs), max(ys))
        self.cranes = [self.crane]
        if self.home_index >= len(self.roads.homes):
            raise ValueError(f'外高桥场景缺少 {self.vehicle_id} 的停车位')
        path, home = self.roads.homes[self.home_index]
        self.homes[self.vehicle_id] = tuple(home)
        quay = self.actors[self.crane] = SurveyQuay(self.stage, self.layer, self.fleet, crane=self.crane,
                                                  slot_count=1, use_ship_stock=True, hide_ship_stock=False)
        self.stops[self.crane] = self._road_pose(quay.dock_deck, quay.dock_heading)
        self.station_kind[self.crane] = 'quay'
        self.ship_slot = self.stage.GetPrimAtPath(quay.stock_paths[0]).GetAttribute('ship:location').Get()
        if not self.ship_slot:
            raise ValueError('外高桥联动缺少船图箱位号')
        self.slots[self.crane] = iter(((self.ship_slot, quay.slots[0]),))
        self.yard = self.select_yard(tuple(home))
        self.yard_key = self.yard.equipment
        self.yards = {self.yard_key: self.yard}
        self._register_station(self.yard_key)
        self.targets = {}
        for slot, point in self.yard.slots.items():
            block, bay, row = slot.split('/')
            if not 1 <= int(row[1:]) <= 6:
                continue
            wire_slot = f'{block}{bay}/R{int(row[1:])}/T1'
            self.targets[wire_slot] = dict(kind='yard', id=wire_slot, scene_slot=slot, station=self.yard_key,
                                           point=list(point), stop=list(self.yard.dock), equipment=self.yard_key,
                                           block=block, bay=int(bay), row=int(row[1:]), tier=1)
        with Usd.EditContext(self.stage, self.layer):
            _hide(self.stage, path)
        self._spawn(self.vehicle_id, home, 'parking')

    def select_yard(self, home):
        quay = self.stops[self.crane]
        self._leg(home, quay)
        for site in survey_yard_sites(self.stage):
            if self.requested_rtg not in ('RTG', site.equipment.upper()):
                continue
            if not any(1 <= int(slot.rsplit('/R', 1)[1]) <= 6 for slot in site.slots):
                continue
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
        raise ValueError(f'{self.requested_rtg} 在当前场景没有可见、可达且有空箱位的 40 尺交接场桥')

    @property
    def active(self):
        return self.queued and super().active

    def submit_unload(self, box):
        source = self._slot(self.crane, 1)
        target = next(iter(self.targets.values()))
        prim = self.fleet.spawn_cargo(box, source['point'], self.stops[self.crane][3])
        with Usd.EditContext(self.stage, self.layer):
            self.actors[self.crane].hide_stock()
        self.cargo[box] = dict(id=box, prim=prim, station=self.crane, location=source['id'],
                               slots={self.crane: source, self.yard_key: target})
        self.runtime.sequence += 1
        oid = f'IECS-{self.runtime.sequence:05d}'
        order = dict(id=oid, flow='unload', status='queued', vehicle=None, container=box, source=source, target=target,
                     step=0, step_name='等待 IECS 派车', wait_reason='', created_at=self.runtime.time, started_at=None,
                     elapsed_s=0., wait_s=0., size=40, size_ft=40, path=[], port=True)
        self.runtime.orders[oid] = order
        self.runtime.created(order)
        self.pending.append(oid)
        self.queued = True
        return oid

    def _assign_ready_orders(self):
        if self.dispatch.qc_dispatched:
            super()._assign_ready_orders()

    def _ready(self, key, step, continuation):
        order = self.runtime.orders[self.vehicles[key]['order']]
        order['step'] = step
        reason = self.dispatch.step_gate(order)
        self._record_wait(order, reason)
        if reason:
            self.vehicles[key]['status'] = 'waiting_iecs'
            self.waiting = key, continuation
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
        if self.waiting:
            key, continuation = self.waiting
            self.waiting = None
            step = self.runtime.orders[self.vehicles[key]['order']]['step']
            self._ready(key, step, continuation)
            if self.waiting:
                self.runtime.orders[self.vehicles[key]['order']]['wait_s'] += dt
        super().advance(dt)


class SurveyExternalDispatch(ExternalDispatch):
    size_ft = 40
    size_code = 2

    def __init__(self, runtime, config, guard, store, *, batch=None):
        self.batch = batch if batch is not None else runtime.batch
        self.store = store
        super().__init__(runtime, config, guard)
        self.vehicle_id = self.batch.vehicle_id
        self.batch.dispatch = self
        self.batch.actors[self.batch.crane].allow_place = self.allow_landing

    def scene_slots(self):
        quay = self.batch.actors[self.batch.crane]
        source = self.batch.ship_slot
        return {source: str(quay.stock_paths[0])}, {'ship_slot': source, 'yard_slot': next(iter(self.batch.targets))}

    def snapshot(self):
        return {**super().snapshot(), 'role': 'device', 'scene_qc': self.batch.crane, 'scene_rtg': self.batch.yard_key,
                'scene_vehicle': self.vehicle_id, 'environment': 'digital_twin'}

    def receipt(self, pid, payload):
        stable = {key: value for key, value in payload.items() if key not in ('curTime', 'resultHost', 'resultPort')}
        task = self.qc if payload['machType'] == 'QC' else self.rtg or {}
        order = self.order
        scope = [self.config.peer, self.config.qc, self.config.rtg, order['id'], order['container'],
                 self.qc['taskId'], stable]
        digest = sha256(json.dumps(scope, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        self.store.apply_event({'source': 'iecs', 'event_id': digest,
                                'dispatch': {'pid': pid, 'direction': 'received', 'machine': str(payload['machNo']),
                                             'container_no': order['container'], 'task_id': task.get('taskId'),
                                             'ship_slot': self.qc['oisVlocation'],
                                             'yard_slot': self.rtg['soaTcntrPos'] if self.rtg else None}})

    def receive(self, payload):
        duplicate = super().receive(payload)
        pid = payload['pid']
        if not duplicate and pid not in (156, 243):
            try:
                self.receipt(pid, payload)
            except Exception as error:
                raise RuntimeError(f'无法保存 IECS 接收记录：{error}') from error
        return duplicate

    def submit_unload(self, source, box, task_id):
        return self.batch.submit_unload(box)

    def set_yard_target(self, target_id):
        if target_id not in self.batch.targets:
            raise ValueError(f'目标须为 {self.batch.yard_key} 可达的空闲 40 尺地面箱位')
        target = self.batch.targets[target_id]
        self.order['target'] = target
        self.batch.cargo[self.order['container']]['slots'][self.batch.yard_key] = target

    def yard_id(self, value):
        return _yard_id(value, block_pattern=re.escape(self.batch.yard.id))

    def at_yard_bay(self):
        actor = self.batch.actors.get(self.batch.yard_key)
        return bool(actor and actor.phase and not actor.phase.endswith(('吊具起升', '对位取箱')))

    def landing_problem(self, order):
        cargo = self.batch.cargo[order['container']]
        prim = cargo['prim']
        if not prim or UsdGeom.Imageable(prim).ComputeVisibility() == UsdGeom.Tokens.invisible:
            return '实际落箱模型不可见，暂停 RTG 完工回报'
        if cargo['location'] != order['target']['id'] or dist(world_floor(prim), order['target']['point']) > .02:
            return '实际落箱位置与 IECS 任务不符，暂停 RTG 完工回报'
        return ''

    def rtg_telemetry(self):
        handling = self.batch.yard_key in self.batch.handlers
        return {'sosRtgId': self.config.rtg, 'sosWorkMode': '1', 'sosOnlineStatus': '1',
                'sosWorkStatus': '3' if self.fault else '1' if handling else '2',
                'coordinateState': '0', 'sosposition': self.bay_position() if self.bay_arrived else '',
                'rtgCenterCoordinate': '', 'rtgScopeCoordinate': '',
                'sosUpdateTm': str(time.time_ns() // 1_000_000), 'mgRunning': '0',
                'handleControl': 'off', 'efficiencyMode': '1', 'energyMode': '1'}


class SurveyExternalRuntime(SurveyHandoff):
    def __init__(self, stage, *, subscribe, db_path, config, guard, shadow_store):
        crane = validate_config(config)
        self.snapshot_lock = threading.Lock()
        if db_path is None:
            db_path = DATABASE.with_name('external.sqlite3')
            db_path.parent.mkdir(parents=True, exist_ok=True)
        super().__init__(stage, subscribe=False, db_path=db_path)
        try:
            self.open_link(config, crane, guard, shadow_store or PortShadowStore(mode='digital_twin'))
            self.publish()
            if subscribe:
                import omni.kit.app
                stream = omni.kit.app.get_app().get_update_event_stream()
                self.subscription = stream.create_subscription_to_pop(self.on_update, order=-10,
                                                                      name='Waigaoqiao IECS dispatch link')
        except Exception:
            self.close()
            raise

    def open_link(self, config, crane, guard, store):
        self.batch = SurveyExternalBatch(self, crane, config.truck_number, config.rtg)
        self.vehicles = self.batch.vehicles
        self.containers = self.batch.cargo
        if config.rtg.upper() == 'RTG':
            config = replace(config, rtg=self.batch.yard_key)
        self.external = SurveyExternalDispatch(self, config, guard, store)
        self.scene_report = dict(ok=True, errors=[], scenario=f'{crane} → {self.batch.yard_key} · {self.batch.yard.id}')

    def snapshot(self):
        state = super().snapshot()
        if self.external:
            state.update(mode='external', external=self.external.snapshot(), supported_flows=['unload'])
        return state

    def publish(self):
        with self.snapshot_lock:
            super().publish()

    def process(self, command):
        if command['action'] not in ('speed', 'check_scene', 'inventory_preview'):
            raise ValueError('真实 IECS 接入时，作业通过外部协议下发')
        super().process(command)

    def advance(self, dt):
        self.external.poll()
        super().advance(dt)
        self.external.observe()
        external = self.external.snapshot()
        with self.snapshot_lock:
            if not self.batch.active or self.paused:
                self.cached.update(external=external, simulation_time=self.time, paused=self.paused)
            else:
                self.cached.update(external=external, simulation_time=self.time)

    def on_update(self, event):
        import omni.usd
        if omni.usd.get_context().get_stage() != self.stage:
            self.close()
            return
        try:
            self.advance(float(event.payload.get('dt', 0.)))
        except Exception as error:
            self.external.fail(str(error))
            self.last_error = str(error)
            self.publish()

    def close(self):
        if self.closed:
            return
        try:
            if self.external:
                self.external.close()
        finally:
            super().close()
