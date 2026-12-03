"""ITK06's exclusive simulation lease and private operator view for the CAD RTG."""

import builtins
import math
import time

from pxr import Gf, Sdf, Usd, UsdGeom

from rtg_transfer_motion import VisualRTG, YARD_OFFSETS, rtg_id, rtg_path
from spectator_stream import DRIVER_SIGNAL_PORTS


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


def order_uses_rtg06(order):
    for location in (order.get('source') or {}, order.get('target') or {}):
        if location.get('equipment') == CRANE or location.get('yard') == YARD:
            return True
    return False


def _dispatch_conflict(stage):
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
    def __init__(self, stage, owner, session, clock=time.monotonic, view=None):
        if active_rtg06_driver():
            raise ValueError(OCCUPIED)
        if stage is None or not stage.GetPrimAtPath(ROOT):
            raise ValueError('RTG06 场景尚未加载，请稍后重新进入')
        if conflict := _dispatch_conflict(stage):
            raise ValueError(conflict)

        self.stage = stage
        self.owner = owner
        self.session = session
        self.clock = clock
        self.closed = False
        self.last_seen = self.last_input = clock()
        self.last_seq = -1
        self.axes = (0., 0., 0.)
        self.braking = False
        self.view = 'under'
        self.fov = 140.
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
            with Usd.EditContext(stage, self.motion_layer):
                self.motion = VisualRTG(stage, root=ROOT, x_offset=YARD_OFFSETS[YARD])
            contact = self.motion.origin
            x_origin = YARD_OFFSETS[YARD]
            # Reuse the workspace limits of the CAD crane's IECS motion. The
            # relative per-hoist ceiling can be stricter than the port ceiling.
            self.limits = ((-.5, 505.), (x_origin - 6, x_origin + 8), (.1, min(9., contact[2] + 2 - 1e-6)))
            self.position = contact
            self._prepare_camera_mounts()
            if self.private_view is None:
                from role_viewport import DriverViewport

                self.private_view = DriverViewport(
                    stage, CAMERA, 'smartport_rtg06_driver', 'SmartPortRTG06DriverTexture',
                    DRIVER_SIGNAL_PORTS['rtg06_driver'], 48012,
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
            center = self.gantry_center + Gf.Vec3d(0., self.position[1] - self.motion.origin[1], 0.)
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
        if set(payload) - {*AXES, 'brake', 'view', 'fov', 'seq'}:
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
        if type(fov) not in (int, float) or not 40 <= fov <= 140:
            raise ValueError('视野角度须在 40° 到 140° 之间')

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
        x, y, z = self.position
        # Positive trolley input travels from the truck side toward the yard
        # rows in the same direction as the primary operator controls.
        target = []
        at_limit = []
        for current, velocity, bounds, label in zip(
            (y, x, z), (value * speed for value, speed in zip(self.axes, JOG_SPEED_M_S)),
            self.limits, AXIS_LABELS,
        ):
            desired = current + velocity * dt
            bounded = max(bounds[0], min(bounds[1], desired))
            target.append(bounded)
            if bounded != desired:
                at_limit.append(label)
        if at_limit:
            self.notice = '、'.join(at_limit) + '已到达仿真行程限位'
            self.notice_until = self.clock() + 2.
        point = Gf.Vec3d(target[1], target[0], target[2])
        self.motion.command(point)
        self.motion.tick(dt)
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
        if any(self.axes) and dt > 0.:
            self._jog(min(dt, .1))
        self.private_view.tick()
        self.update_ms = (time.monotonic() - started) * 1000.

    def state(self):
        x, y, z = self.position
        return dict(
            status='closed' if self.closed else 'driving', vehicle_id=CRANE, simulation_only=True,
            view=self.view, available_views=VIEWS, fov=self.fov,
            gantry_m=y, trolley_m=x - self.limits[1][0], hoist_m=z,
            input_seq=self.last_seq, braking=self.braking,
            notice=self.notice if self.clock() < self.notice_until else '',
            stream_ready=self.private_view.ready(),
            stream=self.private_view.stats() if hasattr(self.private_view, 'stats') else None,
            update_ms=round(self.update_ms, 2),
        )

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.axes = (0., 0., 0.)
        if getattr(builtins, '_smartport_rtg06_driver', None) is self:
            builtins._smartport_rtg06_driver = None
        try:
            if self.motion is not None:
                self.motion.close()
        finally:
            paths = self.stage.GetSessionLayer().subLayerPaths
            if self.motion_layer.identifier in paths:
                paths.remove(self.motion_layer.identifier)
            if self.private_view is not None:
                self.private_view.close()


def execute_rtg06_driver(panel, stage, action, owner, session, payload):
    driver = active_rtg06_driver()
    if driver and (driver.stage != stage or driver.expired(driver.clock())):
        driver.close()
        driver = None
    if driver and owner != driver.owner:
        raise ValueError(OCCUPIED)
    if action == 'acquire':
        if session.get('expires', 0) <= time.time():
            raise ValueError('RTG06 登录已过期，请重新登录')
        if driver is None:
            driver = RTG06Driver(stage, owner, session)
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
