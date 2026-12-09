"""Display and optionally apply local TwinState frames to surveyed RTG06."""
import builtins
from concurrent.futures import ThreadPoolExecutor
import math
import sqlite3
import time

from waigaoqiao_rtg_control import POSE_FRAME, SurveyControl
from waigaoqiao_rtg220_live import AREAS, CROSSING_FIELD, DEVICE, RTG220LiveMotion, uses_rtg220


KEY = '_smartport_waigaoqiao_twin'
HOST, PORT = '127.0.0.1', 48700
STALE_SECONDS = 3.
SHADOW_WRITE_INTERVAL = .2
GANTRY_BLEND_MAX_GAP = .35
# One writer keeps the last in-flight write from an old session ordered before
# writes submitted by a replacement session, without waiting in the Kit update.
_SHADOW_WRITER = ThreadPoolExecutor(max_workers=1, thread_name_prefix='RTGTwinShadow')


class SurveyTwinDriver:
    def __init__(self, stage, mode, guard=None):
        self.rtg220 = uses_rtg220(stage)
        if self.rtg220 and mode == 'simulate':
            raise ValueError('当前 waisi 场景使用 RTG_220 实时数据')
        self.control = RTG220LiveMotion(stage) if self.rtg220 else SurveyControl(stage, 'twin')
        self.stage, self.mode, self.guard = stage, mode, guard
        self.receiver = self.subscription = None
        self.last_at = self.elapsed = 0.
        self.frames = 0
        self.sample = None
        self.timestamp = None
        self.live_panels = None
        self.task_visuals = None
        self.task_visual_error = None
        self.live_panel_error = None
        self.error = None
        self.applied = False
        self.shadow_pose = {}
        self.shadow_pending = {}
        self.shadow_write = None
        self.shadow_next_at = 0.
        self.shadow_error = None
        if mode != 'simulate':
            from port_shadow import PortShadowStore

            self.shadow = PortShadowStore(mode='digital_twin')

    def start(self):
        import omni.kit.app

        try:
            if self.mode == 'simulate':
                if self.guard:
                    self.guard()
                self.control.claim()
            else:
                from rtg_twin_state_receiver import RtgTwinReceiverConfig, RtgTwinStateReceiver

                self.receiver = RtgTwinStateReceiver(RtgTwinReceiverConfig(host=HOST, port=PORT))
                self.receiver.start()
                if self.rtg220:
                    from waigaoqiao_rtg220_panels import RTG220LivePanels

                    self.live_panels = RTG220LivePanels(self.stage)
            stream = omni.kit.app.get_app().get_update_event_stream()
            self.subscription = stream.create_subscription_to_pop(self._on_update, name='Waigaoqiao RTG06 Twin')
        except BaseException:
            self.close()
            raise
        return self

    def _on_update(self, event):
        import omni.usd

        if self.stage != omni.usd.get_context().get_stage():
            self.close()
            return
        self.advance(float(event.payload.get('dt', 0.)))
        if self.live_panels:
            try:
                self.live_panels.sync(rtg220_work_mode(self.stage), self.sample or {})
                self.live_panel_error = None
            except (OSError, RuntimeError) as error:
                if self.live_panel_error != str(error):
                    print(f'[RTG_220] {error}')
                self.live_panel_error = str(error)

    def advance(self, dt):
        if not self.rtg220:
            self.control.tick(min(max(dt, 0.), .1))
        elif self.applied and time.time() - self.last_at <= STALE_SECONDS and self.control.tick(dt):
            if self.task_visuals:
                self.task_visuals.follow_spreader()
        if self.mode == 'simulate':
            self.elapsed += min(max(dt, 0.), .1)
            t = self.elapsed
            self.receive({'rtgName': 'RTG_06', 'pose': {'poseFrame': POSE_FRAME,
                'currentField': '1C', 'currentBay': 46, 'bigcarElecDistance': .55 * math.sin(.7 * t),
                'trolleyMeter': .6 * math.sin(.45 * t), 'hoistMeter': self.control.datum + .18 * (1 - math.cos(.6 * t))}}, time.time())
        elif self.receiver and self.receiver.latest_state_at != self.last_at:
            received_at = self.receiver.latest_state_at
            gap = received_at - self.last_at
            interpolate_for = 0.
            if self.rtg220 and self.applied and 0. < gap <= GANTRY_BLEND_MAX_GAP:
                interpolate_for = min(.24, max(.10, gap * 1.2))
            self.receive(self.receiver.latest_state, received_at, interpolate_for=interpolate_for)
        if self.task_visuals and self.applied and time.time() - self.last_at <= STALE_SECONDS:
            self.task_visuals.tick(min(max(dt, 0.), .25))
        self._flush_shadow()

    def receive(self, state, received_at, *, interpolate_for=0.):
        self.last_at = received_at
        self.frames += 1
        self.applied = False
        if not isinstance(state, dict):
            self.sample = self.timestamp = None
            self.error = 'TwinState 报文必须是 JSON 对象'
            return
        pose = state.get('pose')
        self.sample = {'device': state.get('rtgName'), 'pose': pose,
                       'task': state.get('task'), 'runinfo': state.get('runinfo')}
        self.timestamp = state.get('timestampUtc')
        self.error = None
        if self.mode != 'simulate':
            self._record_shadow(state.get('rtgName'), pose, received_at)
        if self.mode == 'monitor':
            return
        try:
            if not isinstance(pose, dict) or pose.get('plcStale') or time.time() - received_at > STALE_SECONDS:
                raise ValueError('尚未收到有效、未过期的 PLC 姿态')
            if self.rtg220:
                if state.get('rtgName') != DEVICE:
                    raise ValueError('当前 waisi 场景只跟随 RTG_220')
                if self.guard:
                    self.guard()
                if interpolate_for and self.task_visuals:
                    from rtg_twin_state_receiver import _as_int

                    lock = bool(_as_int(pose.get('lockState'), 0))
                    unlock = pose.get('unlockState')
                    # Keep the physical contact point exact for confirmed
                    # pickup/release, including the open signal after (0, 0).
                    if (unlock is None or lock != bool(_as_int(unlock, 0))) and lock != self.task_visuals.locked:
                        interpolate_for = 0.
                pickup_hoist_m = self.task_visuals.pickup_hoist_m(self.sample['task'], pose) if self.task_visuals else None
                self.control.apply(pose, interpolate_for=interpolate_for, pickup_hoist_m=pickup_hoist_m)
                self.applied = True
                try:
                    if self.task_visuals is None:
                        from waigaoqiao_rtg220_tasks import RTG220TaskVisuals

                        self.task_visuals = RTG220TaskVisuals(self.stage, self.control)
                    self.task_visuals.sync(self.sample['task'], pose, self.sample['runinfo'])
                    self.task_visual_error = None
                except (OSError, RuntimeError, ValueError) as error:
                    if self.task_visual_error != str(error):
                        print(f'[RTG_220] 作业可视化：{error}')
                    self.task_visual_error = str(error)
                return
            if state.get('rtgName') == DEVICE:
                raise ValueError('当前场景未配置 RTG_220 实时驱动，请打开 waisi.usda')
            if state.get('rtgName') != 'RTG_06' or pose.get('poseFrame') != POSE_FRAME:
                raise ValueError('已收到 TwinState；驱动 RTG06 需要匹配设备编号和 1C46 坐标标定')
            if str(pose.get('currentField')).upper() != '1C' or str(pose.get('currentBay')) not in {'46', '046'}:
                raise ValueError('姿态不在 RTG06 已标定的 1C46 范围')
            values = tuple(pose.get(key) for key in ('bigcarElecDistance', 'trolleyMeter', 'hoistMeter'))
            if any(type(value) not in (int, float) or not math.isfinite(value) for value in values):
                raise ValueError('TwinState 缺少有效的三轴米制坐标')
            if self.guard:
                self.guard()
            blocked = self.control.set_pose(values)
            self.applied = not blocked or self.control.get_positions() == values
            if not self.applied:
                self.error = blocked
        except (ValueError, RuntimeError) as error:
            self.error = str(error)

    def _record_shadow(self, name, pose, received_at):
        if not isinstance(name, str) or not name or not isinstance(pose, dict):
            return
        if pose.get('plcStale') or time.time() - received_at > STALE_SECONDS:
            return
        axes = {out: pose.get(key) for out, key in zip(('gantry', 'trolley', 'hoist'),
                                                      ('bigcarElecDistance', 'trolleyMeter', 'hoistMeter'))}
        if any(type(value) not in (int, float) or not math.isfinite(value) for value in axes.values()):
            return
        record = {'id': name, 'category': 'rtg', 'axes_m': axes, 'frame': pose.get('poseFrame'),
                  'yard': pose.get('currentField'), 'bay': pose.get('currentBay')}
        if record != self.shadow_pose.get(name):
            self.shadow_pose[name] = record
            self.shadow_pending[name] = record, received_at
        self._flush_shadow()

    def _flush_shadow(self):
        if self.shadow_write:
            name, record, future = self.shadow_write
            if not future.done():
                return
            self.shadow_write = None
            try:
                future.result()
            except (OSError, sqlite3.Error, ValueError) as error:
                if self.shadow_pose.get(name) == record:
                    self.shadow_pose.pop(name)
                message = str(error)
                if message != self.shadow_error:
                    print(f'[Survey Twin] 影子状态写入失败：{message}')
                self.shadow_error = message
            else:
                self.shadow_error = None

        now = time.monotonic()
        if not self.shadow_pending or now < self.shadow_next_at:
            return
        # Each device keeps one pending pose. Slow writes cannot pile up a
        # backlog of telemetry snapshots behind the current transaction.
        name = next(iter(self.shadow_pending))
        record, received_at = self.shadow_pending.pop(name)
        if time.time() - received_at > STALE_SECONDS:
            self.shadow_pose.pop(name)
            return
        payload = {'source': f'rtg-twin-state/{name}', 'event_id': str(received_at), 'devices': [record]}
        self.shadow_write = name, record, _SHADOW_WRITER.submit(self.shadow.apply_event, payload)
        self.shadow_next_at = now + SHADOW_WRITE_INTERVAL

    def status(self):
        pose = (self.sample or {}).get('pose')
        stale = not self.last_at or time.time() - self.last_at > STALE_SECONDS or (
            isinstance(pose, dict) and bool(pose.get('plcStale')))
        status = dict(running=True, mode=self.mode, received=self.frames, stale=bool(stale),
                      applied=self.applied and not stale, sample=self.sample, error=self.error,
                      shadow_error=self.shadow_error)
        if self.rtg220:
            status['work_mode'] = rtg220_work_mode(self.stage)
            status['applied_bay'] = (f'{self.control.yard.Get()}/{self.control.bay.Get():03d}'
                                     if status['applied'] else None)
            status['gantry_plc_m'] = pose.get('bigcarElecDistance') if status['applied'] else None
            status['gantry_station_m'] = self.control.axes.Get()[0] if status['applied'] else None
            labels = self.live_panels.labels if self.live_panels else {}
            status['work_mode_indicator'] = labels.get('WorkMode')
            status['message_panels'] = dict(labels)
            status['task_visuals'] = self.task_visuals.status() if self.task_visuals else {}
            status['task_visual_error'] = self.task_visual_error
        return status

    def close(self):
        self.subscription = None
        self.shadow_pending.clear()
        if self.receiver:
            self.receiver.stop()
            self.receiver = None
        if self.live_panels:
            self.live_panels.close()
            self.live_panels = None
        if self.task_visuals:
            self.task_visuals.close()
            self.task_visuals = None
        self.control.close()
        if getattr(builtins, KEY, None) is self:
            setattr(builtins, KEY, None)


def twin_status(stage):
    driver = getattr(builtins, KEY, None)
    return driver.status() if driver and driver.stage == stage else {'running': False}


def rtg220_work_mode(stage):
    from rtg_twin_state_receiver import WORK_MODE_LABELS, _work_mode_code

    driver = getattr(builtins, KEY, None)
    running = bool(driver and driver.stage == stage and driver.rtg220)
    sample = (driver.sample or {}) if running else {}
    pose = sample.get('pose')
    matching = (sample.get('device') == DEVICE and isinstance(pose, dict)
                and str(pose.get('currentField')).strip().upper() in (*AREAS, CROSSING_FIELD))
    code = None
    age = None
    stale = False
    if matching:
        raw = pose.get('workMode', pose.get('work_mode'))
        try:
            code = 0 if isinstance(raw, bool) else _work_mode_code(raw)
        except OverflowError:
            code = 0
        age = max(0., time.time() - driver.last_at)
        plc_age = pose.get('plcAgeSeconds')
        if type(plc_age) in (int, float) and math.isfinite(plc_age):
            age += max(0., plc_age)
        stale = bool(pose.get('plcStale') or age > STALE_SECONDS)
    known = bool(code)
    current = known and not stale
    state = ('receiver_stopped' if not running else 'stale' if stale else 'current' if current else 'unknown')
    return {'rtgName': DEVICE, 'workMode': code, 'label': WORK_MODE_LABELS.get(code, '未知'),
            'known': known, 'is_current': current, 'state': state, 'source': 'live' if running else 'snapshot',
            'receiver_running': running, 'lastTwinTimestampUtc': driver.timestamp if matching else None,
            'lastAppliedUnix': driver.last_at if matching and driver.applied else None,
            'age_seconds': age, 'freshness_limit_seconds': STALE_SECONDS}


def control_twin(stage, action, guard=None):
    driver = getattr(builtins, KEY, None)
    if action == 'stop' and driver and driver.stage == stage:
        driver.close()
    elif action in ('start', 'monitor', 'simulate'):
        mode = 'follow' if action == 'start' else action
        if driver:
            if driver.stage == stage and driver.mode == mode:
                return driver.status()
            raise ValueError('请先停止当前 Twin 模式，再切换来源')
        driver = SurveyTwinDriver(stage, mode, guard).start()
        setattr(builtins, KEY, driver)
    return twin_status(stage)
