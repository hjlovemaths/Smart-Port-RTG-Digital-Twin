"""Run calibrated Waigaoqiao operations in the IECS simulation console."""
import builtins
import copy
import json
import re
import sqlite3
from pathlib import Path
from datetime import datetime, timezone

from pxr import Gf, Sdf, UsdGeom

from waigaoqiao_rtg06_motion import BOX, SurveyRTGMotion, rig_present

TRUCK = '/World/ParkedYardTrucks/Group1_Bay01'
TRUCK_RECORD = '/World/PortMapData/Equipment/Truck_01'
VEHICLE = 'ITT-001'
CONTAINER = '1C46-03'
DATABASE = Path(__file__).resolve().parents[2] / 'outputs/iecs/waigaoqiao.sqlite3'
AXIS_SPEEDS = (.5, 1.3, .8)
BATCH_COUNTS = {'mixed': 5, 'port_batch': 8, 'port_full': 28}
BATCH_SCENARIO = '场内集卡从停车场出发，外集卡从大门进场，岸桥与场桥并行作业'
SCENARIOS = {
    5: '混合作业 · 装卸船、外车进出场、场内转栈',
    8: '基础联动 · 7 台岸桥卸船、场内转栈',
    28: '全港联动 · 16 台岸桥卸船、12 单场内转栈',
}


def survey_layout(stage):
    layer = stage.GetRootLayer() if stage and hasattr(stage, 'GetRootLayer') else None
    return bool(layer and layer.customLayerData.get('smartPort', {}).get('layout') == 'waigaoqiao_phase4')


def external_scene_crane(config):
    match = re.fullmatch(r'STS_?0*([1-9][0-9]*)', config.qc.upper())
    if not match or not 1 <= int(match[1]) <= 16:
        raise ValueError('外高桥桥吊映射请使用 STS01 至 STS16')
    return f'STS_{int(match[1]):02d}'


def batch_controls(stage):
    if not survey_layout(stage) or not rig_present(stage):
        return {}
    from waigaoqiao_sts_operations import CARGO_ROOT, CRANE_PATH
    from smartport.agent_panel.imported_sts import cad_crane

    if not all(stage.GetPrimAtPath(path) for path in (BOX, TRUCK, TRUCK_RECORD, CARGO_ROOT)):
        return {}
    if not (cad_crane(stage, 'STS_01') or stage.GetPrimAtPath(CRANE_PATH)):
        return {}
    cranes = ['STS_01']
    if cad_crane(stage, 'STS_08'):
        cranes.append('STS_08')
    return dict(survey_batches=BATCH_COUNTS.copy(), survey_batch_scenario=BATCH_SCENARIO,
                survey_batch_cranes=cranes)


def active_simulation(stage):
    runtime = getattr(builtins, '_iecs_runtime', None)
    return runtime if isinstance(runtime, SurveyHandoff) and not runtime.closed and runtime.stage == stage else None


def launch_simulation(stage, *, restart=False, subscribe=True, db_path=None, config=None, guard=None, shadow_store=None):
    old = getattr(builtins, '_iecs_runtime', None)
    if old and not old.closed:
        if restart and getattr(old, 'aiv', None):
            raise ValueError('请先复位 AIV 动态调度')
        if restart:
            old.close()
        elif old.stage == stage and bool(old.external) == bool(config):
            return old
        else:
            raise ValueError('请先关闭另一场景的 IECS 仿真')
    if config:
        from waigaoqiao_iecs_external import SurveyExternalRuntime
        runtime = SurveyExternalRuntime(stage, subscribe=subscribe, db_path=db_path, config=config,
                                        guard=guard, shadow_store=shadow_store)
    else:
        runtime = SurveyHandoff(stage, subscribe=subscribe, db_path=db_path)
    builtins._iecs_runtime = runtime
    return runtime


def truck_deck(stage):
    record = stage.GetPrimAtPath(TRUCK_RECORD)
    truck = stage.GetPrimAtPath(TRUCK)
    if not truck or not record:
        raise ValueError('缺少 1C46 集卡及其交接坐标')
    local = record.GetAttribute('vehicle:deckCenterLocal').Get()
    if local is None:
        raise ValueError('缺少 1C46 集卡承载面的高度')
    return UsdGeom.XformCache().GetLocalToWorldTransform(truck).Transform(local)


class SurveyHandoff:
    """Serve both the single RTG handoff and the quay-to-yard batch dispatch."""

    def __init__(self, stage, *, subscribe, db_path=None):
        if not rig_present(stage):
            raise ValueError('缺少外高桥 1C46 作业示范场景')
        self.stage, self.engine = stage, self
        self.external = self.window = self.subscription = None
        self.closed = self.paused = False
        self.speed, self.time, self.sequence = 1, 0., 0
        self.orders, self.vehicles, self.open_waits = {}, {}, {}
        self.containers = {CONTAINER: dict(id=CONTAINER, location='1C/046/R03')}
        self.steps, self.mixed_pending = [], []
        self.order = None
        self.last_error = ''
        self.deck = truck_deck(stage)
        from waigaoqiao_iecs_yard import native_yard_visible
        self.native_handoff = native_yard_visible(stage)
        self.vehicle = dict(id=VEHICLE, number='01', position=list(self.deck), status='idle', load=None, order=None)
        self.vehicles[VEHICLE] = self.vehicle
        self.scene_report = dict(ok=True, errors=[], scenario=self.handoff_scenario())
        if db_path is None:
            DATABASE.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(DATABASE if db_path is None else db_path))
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.execute('CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, time REAL, kind TEXT, payload TEXT)')
        previous = self.db.execute("SELECT payload FROM events WHERE kind='order_created' ORDER BY id DESC LIMIT 1").fetchone()
        if previous:
            self.sequence = int(json.loads(previous[0])['order'].rsplit('-', 1)[-1])
        self.event('session_started')
        self.layer = None
        self.motion = None
        self.batch = self.aiv = None
        self.batch_controls = batch_controls(stage)
        self.publish_elapsed = 0.
        self.publish()
        if subscribe:
            import omni.kit.app
            stream = omni.kit.app.get_app().get_update_event_stream()
            self.subscription = stream.create_subscription_to_pop(self.on_update, order=-10, name='Waigaoqiao IECS handoff')

    def event(self, kind, **payload):
        self.db.execute('INSERT INTO events(time,kind,payload) VALUES(?,?,?)',
                        (self.time, kind, json.dumps(payload, ensure_ascii=False)))
        self.db.commit()

    def recent_history(self, before=None):
        rows = self.db.execute('SELECT id,time,kind,payload FROM events WHERE (? IS NULL OR id < ?) ORDER BY id DESC LIMIT 50',
                               (before, before))
        return [dict(id=i,time=t,kind=k,payload=json.loads(p)) for i,t,k,p in rows]

    def created(self, order):
        self.event('order_created', order=order['id'], flow=order['flow'], source=order['source']['id'],
                   target=order['target']['id'], box=order['container'], size_ft=order['size_ft'],
                   recorded_at=datetime.now(timezone.utc).isoformat())

    def snapshot(self):
        progress = self.batch.snapshot() if self.batch else dict(vehicles=[self.vehicle], reservations={},
                        equipment={'RTG_06': 'working' if self.steps else 'idle'}, max_active_trucks=1)
        return dict(name='IECS', mode='survey_handoff', simulation_time=self.time, speed=self.speed, paused=self.paused,
                    orders=copy.deepcopy(list(self.orders.values())), **copy.deepcopy(progress),
                    error=self.last_error, events=list(reversed(self.recent_history())),
                    scene_checks=self.scene_report, supported_flows=['transfer'] if self.native_handoff else [],
                    **self.batch_controls, survey_batch_active=self.batch is not None,
                    port_available=False, full_port_available=False, mixed_pending=[])

    def publish(self):
        self.cached = self.snapshot()

    def handoff_scenario(self):
        return 'RTG06 · 1C46 ↔ 01号集卡' if self.native_handoff else '当前场景支持已标定的联动作业'

    def vehicle_path(self, vehicle):
        if self.batch:
            return self.batch.fleet.path(vehicle) if vehicle in self.batch.vehicles else ''
        return TRUCK if vehicle == VEHICLE else ''

    def apply_scene(self):
        # The motion adapter authors the current pose on advance().
        pass

    def inventory_preview(self):
        if self.batch:
            return dict(containers=self.batch.inventory())
        floor = self.motion.box_floor if self.motion else UsdGeom.XformCache().GetLocalToWorldTransform(
            self.stage.GetPrimAtPath(BOX)).ExtractTranslation()
        return dict(containers=[dict(id=CONTAINER, size_ft=40, floor=list(floor), path=BOX)])

    def focus(self):
        from omni.kit.viewport.utility import get_active_viewport
        from omni.kit.viewport.utility import get_viewport_from_window_name

        viewport = get_viewport_from_window_name('Viewport') or get_active_viewport()
        if viewport:
            viewport.camera_path = '/World/Yard_1C46'

    def _create_motion(self):
        from waigaoqiao_rtg_control import active_control
        from waigaoqiao_iecs_yard import native_yard_visible

        if not native_yard_visible(self.stage):
            raise ValueError('当前场景的 RTG_06 不可见，请使用已标定的联动或真实 IECS 任务')
        if active_control(self.stage):
            raise ValueError('RTG06 已由 ZMQ 或 Twin 调试接管，请先断开该链路')
        self.layer = Sdf.Layer.CreateAnonymous('waigaoqiao_iecs_handoff.usda')
        session = self.stage.GetSessionLayer()
        session.subLayerPaths.insert(0, self.layer.identifier)
        try:
            self.motion = SurveyRTGMotion(self.stage, self.layer, truck_floor=self.deck)
        except Exception:
            session.subLayerPaths.remove(self.layer.identifier)
            self.layer = None
            raise

    def _submit(self, command):
        if self.batch:
            raise ValueError('请先复位外高桥联动批次，再提交单箱交接')
        if command.get('flow') != 'transfer' or command.get('port') or any(
                key in command for key in ('source_yard','target_yard','crane','lane','vessel','truck_number')
        ) or command.get('size_ft',40) != 40:
            raise ValueError('请选择场内转栈，外高桥当前支持 1C46 与 01号集卡的 40 尺箱交接')
        if self.steps:
            raise ValueError('请先完成当前交接')
        from truck_driver_runtime import active_driver

        rtg = getattr(builtins, '_smartport_rtg06_driver', None)
        if active_driver(self.stage) or (rtg and rtg.stage == self.stage and not rtg.closed):
            raise ValueError('请先退出 01号集卡和 RTG06 驾驶，再提交交接任务')
        if not self.motion:
            self._create_motion()
        loaded = self.vehicle['load'] is not None
        floor = self.motion.box_floor
        destination = self.motion.box_base if loaded else self.deck
        pick, drop = map(self.motion.handoff_position, (floor, destination))
        safe_z = max(pick[2], drop[2]) + .6
        lifted, traverse = (*pick[:2],safe_z), (*drop[:2],safe_z)
        self.steps = [
            ('吊具起升', (*self.motion.position[:2],safe_z), None),
            ('对位取箱', lifted, None),
            ('落到箱顶', pick, True),
            ('提离承载面', lifted, None),
            ('横移到交接点', traverse, None),
            ('落箱并开锁', drop, False),
            ('吊具退出', traverse, None),
        ]
        self.sequence += 1
        oid = f'IECS-{self.sequence:05d}'
        bay = dict(kind='yard', id='1C/046/R03', block='1C', bay=46, point=list(self.motion.box_base),stop=list(self.deck))
        truck = dict(kind='truck', id='01号集卡',point=list(self.deck),stop=list(self.deck))
        source, target = (truck, bay) if loaded else (bay, truck)
        self.order = dict(id=oid, flow='transfer', status='running', vehicle=VEHICLE, container=CONTAINER,
                          source=source, target=target, step=1, step_name=self.steps[0][0], wait_reason='',
                          created_at=self.time, started_at=self.time, elapsed_s=0., wait_s=0.,
                          size=40, size_ft=40, path=[], port=False)
        self.orders[oid] = self.order
        self.vehicle.update(status='handling', order=oid)
        self.last_error = ''
        self.created(self.order)
        self.event('assigned', order=oid, vehicle=VEHICLE)
        self.event('transfer_started', order=oid, step=1)

    def _start_batch(self, count, crane='STS_01'):
        if not self.batch_controls:
            raise ValueError('当前场景缺少外高桥联动设备')
        if crane not in self.batch_controls['survey_batch_cranes']:
            raise ValueError(f'{crane} 缺少外高桥装卸位标定')
        if self.batch or self.steps or self.vehicle['load']:
            raise ValueError('请先完成当前交接并复位演示，再启动联动批次')
        from rtg06_driver_runtime import active_rtg06_driver
        from sts_driver_runtime import active_sts_driver
        from truck_driver_runtime import active_driver
        from waigaoqiao_iecs_batch import SurveyBatch
        from waigaoqiao_rtg_control import active_control

        if active_driver(self.stage) or active_rtg06_driver(self.stage) or active_sts_driver(self.stage):
            raise ValueError('请先退出集卡、RTG06 和 STS01 驾驶，再启动联动批次')
        if active_control(self.stage):
            raise ValueError('RTG06 已由 ZMQ 或 Twin 调试接管，请先断开该链路')
        if self.orders:
            raise ValueError('请先复位演示，再启动联动批次')
        batch = SurveyBatch(self, count, crane)
        try:
            self.batch = batch
            self.vehicles, self.containers = batch.vehicles, batch.cargo
            self.last_error = ''
            self.scene_report = dict(ok=True, errors=[], scenario=SCENARIOS[count])
            self.event('batch_started', count=count, scenario=SCENARIOS[count])
            batch.queue()
        except Exception:
            self._reset()
            raise

    def _dispatch_command(self, command, owner):
        from iecs_dispatch_runtime import DispatchBatch, validate
        from iecs_launch import survey_fleet_available

        action = validate(command)
        if self.external:
            raise ValueError('请先关闭真实 IECS 接入')
        if action == 'aiv_start':
            if self.aiv:
                return
            if not survey_fleet_available(self.stage):
                raise ValueError('AIV 动态调度需要外四 waisi.usda 场景')
            if self.batch or self.steps or self.orders or self.motion:
                raise ValueError('请先复位当前外高桥仿真')
            from rtg06_driver_runtime import active_rtg06_driver
            from sts_driver_runtime import active_sts_driver
            from truck_driver_runtime import active_driver
            from waigaoqiao_rtg_control import active_control

            if (active_driver(self.stage) or active_rtg06_driver(self.stage)
                    or active_sts_driver(self.stage) or active_control(self.stage)):
                raise ValueError('请先退出驾驶或设备调试，再启动 AIV 动态调度')
            self.aiv = self.batch = DispatchBatch(self, owner)
            self.vehicles, self.containers = self.aiv.vehicles, self.aiv.cargo
            self.last_error, self.paused, self.speed = '', False, 10
            self.scene_report = dict(ok=True, errors=[], scenario='AIV 动态调度')
        elif not self.aiv:
            raise ValueError('请先启动 AIV 动态调度')
        elif action == 'aiv_reset':
            self._reset()
        else:
            self.aiv.process(command)

    def process(self, command, *, owner=None):
        action = command['action']
        if action.startswith('aiv_'):
            self._dispatch_command(command, owner)
        elif self.aiv:
            raise ValueError('请先复位 AIV 动态调度')
        elif action == 'submit':
            self._submit(command)
        elif action in BATCH_COUNTS:
            self._start_batch(BATCH_COUNTS[action], command.get('crane', 'STS_01'))
        elif action == 'reset':
            self._reset()
        elif action in ('pause','resume'):
            self.paused = action == 'pause'
        elif action == 'speed':
            speed = command.get('value')
            if type(speed) not in (int,float) or speed not in (1,5,10,20):
                raise ValueError('仿真速度可选 1×、5×、10× 或 20×')
            self.speed = speed
        elif action not in ('check_scene','inventory_preview'):
            raise ValueError('外高桥 IECS 不支持此仿真指令')
        self.publish()

    def advance(self, dt):
        if self.aiv:
            if not self.aiv.active or (self.paused and self.aiv.center):
                return
            elapsed = min(.1, max(0., dt))
            loading = self.aiv.center is None
            try:
                self.aiv.advance(elapsed * self.speed)
            except Exception as error:
                self.paused = True
                self.last_error = str(error) or type(error).__name__
            if self.aiv.center:
                self.time = self.aiv.center.elapsed
            self.publish_elapsed += elapsed
            if self.publish_elapsed >= .25 or not self.aiv.active or (loading and self.aiv.center):
                self.publish_elapsed = 0.
                self.publish()
            return
        if self.batch:
            if self.paused or not self.batch.active:
                return
            elapsed = min(.1, max(0., dt))
            self.time += elapsed * self.speed
            self.batch.advance(elapsed * self.speed)
            self.publish_elapsed += elapsed
            if self.publish_elapsed >= .25 or not self.batch.active:
                self.publish_elapsed = 0.
                self.publish()
            return
        if self.paused or not self.steps:
            return
        dt = min(.1, max(0., dt)) * self.speed
        self.time += dt
        self.order['elapsed_s'] += dt
        self.motion.advance_lock(dt)
        phase, target, lock = self.steps[0]
        requested = tuple(dest if abs(dest-current) <= speed*dt else current + (speed*dt if dest > current else -speed*dt)
                          for current,dest,speed in zip(self.motion.position,target,AXIS_SPEEDS))
        blocked = self.motion.move(requested)
        if max(abs(a-b) for a,b in zip(self.motion.position,target)) < 1e-7:
            if lock is not None:
                self.motion.set_lock(lock)
                if self.motion.lock_target is not None:
                    return
                if not lock:
                    destination = self.order['target']
                    self.vehicle['load'] = CONTAINER if destination['kind'] == 'truck' else None
                    self.containers[CONTAINER]['location'] = destination['id']
                    self.event('transfer_completed', order=self.order['id'], step=3, location=destination['id'])
            self.event('step_completed', order=self.order['id'], step=self.order['step'], name=phase)
            self.steps.pop(0)
            if self.steps:
                self.order.update(step=1 if len(self.steps) >= 5 else 3,
                                  step_name=self.steps[0][0])
            else:
                self.order.update(step=5,status='completed',step_name='交接完成')
                self.vehicle.update(status='idle',order=None)
                self.event('order_completed', order=self.order['id'], vehicle=VEHICLE,
                           elapsed_s=self.order['elapsed_s'], queued_s=0.,wait_s=0.)
            self.publish()
        elif blocked and self.motion.position != requested:
            raise ValueError(blocked)

    def on_update(self, event):
        import omni.usd
        if omni.usd.get_context().get_stage() != self.stage:
            self.close()
            return
        try:
            if self.steps or (self.batch and self.batch.active):
                self.advance(float(event.payload.get('dt', 0.)))
                # Keep the web elapsed timer current without reading history every frame.
                self.cached['simulation_time'] = self.time
        except (RuntimeError, ValueError) as error:
            self.paused = True
            self.last_error = str(error)
            self.publish()

    def _reset(self):
        if self.batch:
            self.batch.close()
            self.batch = self.aiv = None
        if self.layer and self.layer.identifier in self.stage.GetSessionLayer().subLayerPaths:
            self.stage.GetSessionLayer().subLayerPaths.remove(self.layer.identifier)
        self.motion = self.layer = self.order = None
        self.steps.clear()
        self.orders.clear()
        self.open_waits.clear()
        self.time, self.publish_elapsed = 0., 0.
        self.paused, self.last_error = False, ''
        self.vehicle.update(status='idle',order=None,load=None)
        self.vehicles = {VEHICLE: self.vehicle}
        self.containers = {CONTAINER: dict(id=CONTAINER, location='1C/046/R03')}
        self.scene_report = dict(ok=True, errors=[], scenario=self.handoff_scenario())
        self.event('reset')

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.subscription = None
        self._reset()
        self.db.close()
