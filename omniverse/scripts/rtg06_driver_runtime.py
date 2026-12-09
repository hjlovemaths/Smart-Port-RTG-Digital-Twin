"""ITK06's exclusive simulation lease and private operator view for the CAD RTG."""

import builtins
import math
import sys
import time

from pxr import Gf, Sdf, Usd, UsdGeom

from rtg_transfer_motion import VisualRTG, YARD_OFFSETS, rtg_id, rtg_path
from spectator_stream import DRIVER_SIGNAL_PORTS
from waigaoqiao_rtg06_motion import (
    ROOT as SURVEY_ROOT, TROLLEY as SURVEY_TROLLEY, SurveyRTGMotion, rig_present, rig_status,
)


YARD = 6
CRANE = rtg_id(YARD)
ROOT = rtg_path(YARD)
CAMERA = '/World/RTG06DriverDemo/Camera'
VIEWS = ('under', 'side', 'end', 'oblique', 'overview')
AXES = ('gantry', 'trolley', 'hoist')
AXIS_LABELS = ('大车', '小车', '起升')
JOG_SPEED_M_S = (1., 1.2, .8)
INPUT_TIMEOUT_SECONDS = .35
LEASE_TIMEOUT_SECONDS = 10.
OCCUPIED = 'RTG06 已由另一驾驶页面占用'
UP = Gf.Vec3d(0, 0, 1)


def active_rtg06_driver(stage=None):
    driver = getattr(builtins, '_smartport_rtg06_driver', None)
    return driver if driver and not driver.closed and (stage is None or driver.stage == stage) else None


def survey_rtg06_status(stage):
    """Return the 1C46 rig axes and capabilities without acquiring its lease."""
    driver = active_rtg06_driver(stage)
    if driver and driver.survey:
        return dict(driver.motion.state(), driving=True)
    from waigaoqiao_rtg_control import active_control

    control = active_control(stage)
    if control and control.motion:
        return dict(control.motion.state(), driving=False, automation=True, control_source=control.owner)
    simulation = _survey_simulation(stage)
    if simulation:
        handoff = simulation.batch.actors.get('RTG_06') if simulation.batch else None
        motion = handoff.motion if handoff else simulation.motion
        if motion:
            return dict(motion.state(), driving=False, automation=True)
    state = rig_status(stage, full_yard=True)
    return dict(state, driving=False) if state else None


def _survey_simulation(stage):
    module = sys.modules.get('waigaoqiao_iecs_runtime')
    return module.active_simulation(stage) if module else None


def order_uses_rtg06(order):
    for location in (order.get('source') or {}, order.get('target') or {}):
        if location.get('equipment') == CRANE or location.get('yard') == YARD:
            return True
    return False


def _dispatch_conflict(stage):
    simulation = _survey_simulation(stage)
    if simulation:
        return '1C46 调度演示正在使用 RTG06，请先结束或复位演示' if simulation.motion or simulation.batch else ''
    runtime = getattr(builtins, '_iecs_runtime', None)
    if runtime is None or runtime.closed or runtime.stage != stage:
        return ''
    if runtime.external:
        return '真实 IECS 已接入，暂时不能启动 RTG06 手动仿真'
    if YARD in runtime.port_rtgs or any(
        order['status'] != 'completed' and order_uses_rtg06(order) for order in runtime.engine.orders.values()
    ):
        return 'IECS 调度正在使用 RTG06，请等待该设备的任务结束或复位'
    return ''


class RTG06Driver:
    def __init__(self, stage, owner, session, clock=time.monotonic, view=None, *, stream_role='rtg06_driver'):
        if active_rtg06_driver():
            raise ValueError(OCCUPIED)
        self.survey = rig_present(stage)
        if stage is None or not (self.survey or stage.GetPrimAtPath(ROOT)):
            raise ValueError('RTG06 场景尚未加载，请稍后重新进入')
        if conflict := _dispatch_conflict(stage):
            raise ValueError(conflict)
        if self.survey:
            from waigaoqiao_rtg_control import active_control

            if active_control(stage):
                raise ValueError('RTG06 已由 ZMQ 或 Twin 调试接管，请先断开该链路')

        self.stage = stage
        self.owner = owner
        self.session = session
        self.stream_role = stream_role
        self.clock = clock
        self.closed = False
        self.last_seen = self.last_input = clock()
        self.last_seq = -1
        self.axes = (0., 0., 0.)
        self.braking = False
        self.view = 'under'
        self.fov = 90.
        self.camera_fov = None
        self.notice = ''
        self.notice_until = 0.
        self.update_ms = 0.
        self.motion = None
        self.private_view = view

        self.motion_layer = Sdf.Layer.CreateAnonymous('rtg06_driver_motion.usda')
        stage.GetSessionLayer().subLayerPaths.insert(0, self.motion_layer.identifier)
        try:
            # The small session layer is shared with the operator viewport and
            # the port view while the lease is active, then restored on release.
            if self.survey:
                self.motion = SurveyRTGMotion(stage, self.motion_layer, full_yard=True)
                self.limits = self.motion.limits
            else:
                with Usd.EditContext(stage, self.motion_layer):
                    self.motion = VisualRTG(stage, root=ROOT, x_offset=YARD_OFFSETS[YARD])
                x_origin = YARD_OFFSETS[YARD]
                # The relative per-hoist ceiling can be stricter than the port ceiling.
                ceiling = min(9., self.motion.origin[2] + 2 - 1e-6)
                self.limits = ((-.5, 505.), (x_origin - 6, x_origin + 8), (.1, ceiling))
            self.position = self.motion.origin
            self._prepare_camera_mounts()
            if self.private_view is None:
                from role_viewport import DriverViewport

                self.private_view = DriverViewport(
                    stage, CAMERA, 'smartport_' + stream_role, 'SmartPortRTG06DriverTexture',
                    DRIVER_SIGNAL_PORTS[stream_role], 48012 if stream_role == 'rtg06_driver' else 48008,
                )
            self.camera_stage = self.private_view.stage
            with Usd.EditContext(self.camera_stage, self.camera_stage.GetSessionLayer()):
                self.camera = UsdGeom.Camera.Define(self.camera_stage, CAMERA)
                self.camera.CreateClippingRangeAttr(Gf.Vec2f(.025, 3000.))
                self.camera.CreateHorizontalApertureAttr(36.)
                self.camera.CreateVerticalApertureAttr(20.25)
                self.camera_op = self.camera.AddTransformOp()
            self._apply_camera()
            builtins._smartport_rtg06_driver = self
        except Exception:
            self.close()
            raise

    def _prepare_camera_mounts(self):
        cache = UsdGeom.XformCache()
        bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render'])
        if self.survey:
            self.trolley = self.stage.GetPrimAtPath(SURVEY_TROLLEY)
            trolley_world = cache.GetLocalToWorldTransform(self.trolley)
            bottom = bounds.ComputeWorldBound(self.trolley).ComputeAlignedRange().GetMin()[2]
            under = Gf.Vec3d(*self.motion.origin[:2], bottom - .2)
            self.trolley_camera_mount = trolley_world.GetInverse().Transform(under)
            rig = self.stage.GetPrimAtPath(SURVEY_ROOT).GetChild('CADAssembly')
            self.gantry_center = bounds.ComputeWorldBound(rig).ComputeAlignedRange().GetMidpoint()
            self.view_north = self.motion.directions[1]
            return
        self.trolley = self.stage.GetPrimAtPath(self.motion.trolley_path)
        trolley_cad = self.trolley.GetChild('CadModel')
        gantry_cad = self.stage.GetPrimAtPath(self.motion.gantry_path).GetChild('CadModel')
        if not trolley_cad or not gantry_cad:
            raise ValueError('RTG06 CAD 小车或门架模型尚未加载')

        ropes = UsdGeom.BasisCurves.Get(self.stage, self.motion.rope_path)
        world_rope = cache.GetLocalToWorldTransform(ropes.GetPrim())
        points = ropes.GetPointsAttr().Get()
        anchors = []
        start = 0
        for count in ropes.GetCurveVertexCountsAttr().Get():
            section = [world_rope.Transform(Gf.Vec3d(p)) for p in points[start:start + count]]
            anchors.append(max(section, key=lambda point: point[2]))
            start += count
        underside = sum(anchors, Gf.Vec3d(0.)) / len(anchors)
        underside[2] = bounds.ComputeWorldBound(trolley_cad).ComputeAlignedRange().GetMin()[2] - .2
        self.trolley_camera_mount = cache.GetLocalToWorldTransform(self.trolley).GetInverse().Transform(underside)
        self.gantry_center = bounds.ComputeWorldBound(gantry_cad).ComputeAlignedRange().GetMidpoint()
        self.view_north = self.motion.directions[1].GetNormalized()

    def _apply_camera(self):
        center = self.position
        up = UP
        if self.view == 'overview':
            offset = (self.motion.directions[0] * self.motion.position[0] if self.survey else
                      Gf.Vec3d(0., self.position[1] - self.motion.origin[1], 0.))
            center = self.gantry_center + offset
            eye = center + Gf.Vec3d(19., -31., 13.)
        else:
            trolley_world = UsdGeom.XformCache().GetLocalToWorldTransform(self.trolley)
            under_trolley = trolley_world.Transform(self.trolley_camera_mount)
            if self.view == 'under':
                eye = under_trolley
                center = eye - UP
                up = self.view_north
            else:
                center = center + Gf.Vec3d(0., 0., .6)
                displacement = {
                    'side': Gf.Vec3d(10., 0., 1.4),
                    'end': Gf.Vec3d(0., -10., 1.4),
                    'oblique': Gf.Vec3d(8., -8., 6.5),
                }[self.view]
                if self.survey:
                    along, across, up_axis = self.motion.directions
                    displacement = across * displacement[0] + along * displacement[1] + up_axis * displacement[2]
                eye = center + displacement
                eye[2] = min(eye[2], under_trolley[2] - .1)
        pose = Gf.Matrix4d(1.).SetLookAt(eye, center, up).GetInverse()
        with Usd.EditContext(self.camera_stage, self.camera_stage.GetSessionLayer()):
            if self.camera_fov != self.fov:
                focal = 36. / (2. * math.tan(math.radians(self.fov) / 2.))
                self.camera.GetFocalLengthAttr().Set(focal)
                self.camera_fov = self.fov
            if self.camera_op.Get() != pose:
                self.camera_op.Set(pose)
        self.private_view.camera_path = CAMERA

    def expired(self, now):
        return (self.session.get('driver_released') or self.session.get('expires', 0) <= time.time()
                or now - self.last_seen > LEASE_TIMEOUT_SECONDS)

    def command(self, owner, payload):
        if owner != self.owner:
            raise ValueError(OCCUPIED)
        if self.closed:
            raise ValueError('RTG06 驾驶会话已结束')
        allowed = {*AXES, 'brake', 'view', 'fov', 'seq'}
        if self.survey:
            allowed.add('lock')
        if set(payload) - allowed:
            raise ValueError('RTG06 驾驶指令包含未知参数')
        seq = payload.get('seq', self.last_seq + 1)
        if type(seq) is not int or not 0 <= seq < 2**53:
            raise ValueError('驾驶指令序号无效')
        if seq <= self.last_seq:
            return self.state()

        axes = tuple(payload.get(axis, 0.) for axis in AXES)
        if any(type(value) not in (int, float) or not -1 <= value <= 1 for value in axes):
            raise ValueError('RTG06 轴输入须为 -1 到 1 的有限数字')
        brake = payload.get('brake', False)
        if type(brake) is not bool:
            raise ValueError('制动参数须为布尔值')
        view = payload.get('view', self.view)
        if view not in VIEWS:
            raise ValueError('无效 RTG06 视角')
        fov = payload.get('fov', self.fov)
        if type(fov) not in (int, float) or not 10 <= fov <= 90:
            raise ValueError('视野角度须在 10° 到 90° 之间')

        if 'lock' in payload:
            lock = payload['lock']
            if type(lock) is not bool:
                raise ValueError('闭锁参数须为布尔值')
            self.axes = (0., 0., 0.)
            if brake or any(axes) or not self.private_view.ready():
                raise ValueError('请停止轴运动并等待驾驶画面就绪后操作锁具')
            self.motion.set_lock(lock)
            self.notice = ''

        camera_changed = view != self.view or fov != self.fov
        self.axes = (0., 0., 0.) if brake else axes
        self.braking = brake
        self.view, self.fov = view, float(fov)
        self.last_seq = seq
        self.last_seen = self.last_input = self.clock()
        if camera_changed:
            self._apply_camera()
        return self.state()

    def _jog(self, dt):
        current_axes = self.motion.position if self.survey else (
            self.position[1], self.position[0], self.position[2])
        # Positive trolley input travels from the truck side toward the yard
        # rows in the same direction as the primary operator controls.
        target = []
        at_limit = []
        for current, velocity, bounds, label in zip(
            current_axes, (value * speed for value, speed in zip(self.axes, JOG_SPEED_M_S)),
            self.limits, AXIS_LABELS,
        ):
            desired = current + velocity * dt
            bounded = max(bounds[0], min(bounds[1], desired))
            target.append(bounded)
            if bounded != desired:
                at_limit.append(label)
        notice = '、'.join(at_limit) + '已到达仿真行程限位' if at_limit else ''
        if self.survey:
            if self.axes[2] < 0 and not any(self.axes[:2]):
                notice = self.motion.lower_manually(target, dt) or notice
            else:
                notice = self.motion.move(target) or notice
        else:
            point = Gf.Vec3d(target[1], target[0], target[2])
            self.motion.command(point)
            self.motion.tick(dt)
        if notice:
            self.notice = notice
            self.notice_until = self.clock() + 2.
        new_position = self.motion.contact()
        if new_position != self.position:
            self.position = new_position
            self._apply_camera()

    def tick(self, dt):
        if self.closed:
            return
        started = time.monotonic()
        now = self.clock()
        if self.expired(now) or _dispatch_conflict(self.stage):
            self.close()
            return
        if now - self.last_input > INPUT_TIMEOUT_SECONDS or not self.private_view.ready():
            self.axes = (0., 0., 0.)
        if self.survey and self.motion.lock_target is not None:
            self.motion.advance_lock(min(dt, .1))
        elif any(self.axes) and dt > 0.:
            self._jog(min(dt, .1))
        self.private_view.tick()
        self.update_ms = (time.monotonic() - started) * 1000.

    def state(self):
        x, y, z = self.position
        state = dict(
            status='closed' if self.closed else 'driving', vehicle_id=CRANE, simulation_only=True,
            view=self.view, available_views=VIEWS, fov=self.fov,
            gantry_m=y, trolley_m=x - self.limits[1][0], hoist_m=z,
            input_seq=self.last_seq, braking=self.braking,
            notice=self.notice if self.clock() < self.notice_until else '',
            stream_ready=self.private_view.ready(),
            stream=self.private_view.stats() if hasattr(self.private_view, 'stats') else None,
            update_ms=round(self.update_ms, 2),
        )
        if self.survey:
            state.update(self.motion.state())
        return state

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.axes = (0., 0., 0.)
        if getattr(builtins, '_smartport_rtg06_driver', None) is self:
            builtins._smartport_rtg06_driver = None
        try:
            if self.motion is not None and not self.survey:
                self.motion.close()
        finally:
            paths = self.stage.GetSessionLayer().subLayerPaths
            if self.motion_layer.identifier in paths:
                paths.remove(self.motion_layer.identifier)
            if self.private_view is not None:
                self.private_view.close()


def execute_rtg06_driver(panel, stage, action, owner, session, payload, *, stream_role='rtg06_driver'):
    driver = active_rtg06_driver()
    if driver and (driver.stage != stage or driver.expired(driver.clock())):
        driver.close()
        driver = None
    if driver and (owner != driver.owner or stream_role != driver.stream_role):
        raise ValueError(OCCUPIED)
    if action == 'acquire':
        if session.get('expires', 0) <= time.time():
            raise ValueError('RTG06 登录已过期，请重新登录')
        if driver is None:
            driver = RTG06Driver(stage, owner, session, stream_role=stream_role)
            session['driver_released'] = False
        driver.last_seen = driver.clock()
        return driver.state()
    if driver is None:
        return {'status': 'idle'}
    if action == 'state':
        driver.last_seen = driver.clock()
        return driver.state()
    if action == 'input':
        return driver.command(owner, payload)
    if action == 'release':
        driver.close()
        return {'status': 'released'}
    raise ValueError('未知 RTG06 驾驶操作')
