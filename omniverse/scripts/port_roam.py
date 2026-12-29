"""Session camera for the shared Waisi monitor. Only tick() accesses live USD."""
import asyncio
from concurrent.futures import Future
import logging
import math
import queue
import secrets
import time

from pxr import Gf, Sdf, Usd, UsdGeom

from port_mqtt_view import OVERVIEW
from port_roam_route import Flight, Pose, Tour, clamp, map_destination, turn
from port_walk import WalkSurface


CAMERA = '/World/ProductionRoamCamera'
INPUT_TTL = .45
OWNER_TTL = 5.
EYE_HEIGHT = 1.7
_FIELDS = {
    'enter': {'mode', 'speed'},
    'goto': {'x', 'y', 'yard_id', 'speed'},
    'input': {'forward', 'right', 'up', 'yaw', 'pitch', 'boost', 'speed'},
    'state': set(), 'stop': set(), 'home': set(), 'exit': set(),
}


def _validate(data):
    if not isinstance(data, dict) or data.get('action') != 'roam':
        raise ValueError('无效漫游请求')
    op = data.get('op')
    if not isinstance(op, str) or op not in _FIELDS or set(data) - _FIELDS[op] - {'action','op','lease'}:
        raise ValueError('无效漫游操作')
    if op == 'enter' and data.get('mode') not in ('fly','walk','tour'):
        raise ValueError('请选择飞行、步行或巡航')
    if op == 'goto':
        if 'yard_id' in data:
            yard = data['yard_id']
            if not isinstance(yard, str) or not 0 < len(yard) <= 64 or 'x' in data or 'y' in data:
                raise ValueError('无效的堆场编号')
        elif 'x' not in data or 'y' not in data:
            raise ValueError('请在港区地图上选择位置')
    if not isinstance(data.get('lease',''), str) or type(data.get('boost',False)) is not bool:
        raise ValueError('无效漫游控制参数')
    for key in data.keys() & {'forward','right','up','yaw','pitch','x','y','speed'}:
        lo,hi = ((-180.,180.) if key in ('yaw','pitch') else (.25,4.) if key=='speed'
                 else (0.,1.) if key in ('x','y') else (-1.,1.))
        value = data[key]
        if type(value) not in (int,float) or not lo <= value <= hi:
            raise ValueError('漫游参数超出范围')


class PortRoam:
    """One lease per shared viewport. A newer explicit selection wins."""

    def __init__(self, view, layer):
        from build_waigaoqiao_port_basemap import basemap_metadata
        self.view = view
        self.stage, self.viewport = view.stage, view.viewport
        self.surface = WalkSurface(layer)
        self.bounds = basemap_metadata()[0]
        self.commands = queue.Queue(maxsize=16)
        self.closed = False
        self.path = CAMERA if not self.stage.GetPrimAtPath(CAMERA) else CAMERA+'_'+secrets.token_hex(5)
        self.camera = self.pose = self.drawn = None
        self.last = None
        self._release()

    def _stop(self):
        self.velocity = Gf.Vec3d(0.)
        self.axes = (0.,0.,0.)
        self.until = 0.
        self.speed = 0.
        self.boost = self.blocked = False
        self.flight = self.tour = None
        self.label = ''
        if self.pose:
            self.heading, self.tilt = self.pose.yaw, self.pose.pitch

    def _release(self):
        self._stop()
        self.owner = None
        self.mode = self.lease = ''
        self.factor = 1.
        self.deadline = 0.

    def _leave_in_place(self):
        # The orbit controller can adopt an upward-looking ground camera,
        # but still requires at least two metres of elevation.
        if self.pose and str(self.viewport.camera_path) == self.path and self.pose.eye[2] < 2.01:
            p = self.pose
            eye = Gf.Vec3d(p.eye[0],p.eye[1],2.01)
            self.pose = Pose(eye,p.yaw,p.pitch,p.distance,p.focal)
            self._write()
        self._release()

    @property
    def focus(self):
        return self.tour.key if self.tour else ''

    async def submit(self, data, session):
        """Accept small input messages on the HTTP loop, never block Kit."""
        _validate(data)
        if self.closed:
            raise RuntimeError('漫游视口已关闭')
        result = Future()
        try:
            self.commands.put_nowait((result, data, session, time.perf_counter()))
        except queue.Full:
            raise RuntimeError('漫游视口繁忙') from None
        try:
            return await asyncio.wait_for(asyncio.wrap_future(result), 2.)
        except asyncio.TimeoutError:
            raise RuntimeError('等待漫游视口超时') from None

    def _create(self):
        with Usd.EditContext(self.stage,self.stage.GetSessionLayer()):
            camera = UsdGeom.Camera.Define(self.stage, self.path)
            camera.CreateClippingRangeAttr(Gf.Vec2f(.09,9500.))
            camera.CreateHorizontalApertureAttr(36.)
            camera.CreateVerticalApertureAttr(20.25)
            self.lens = camera.CreateFocalLengthAttr()
            self.transform = camera.AddTransformOp()
            attr = camera.GetPrim().CreateAttribute
            attr('omni:kit:cameraLock', Sdf.ValueTypeNames.Bool).Set(True)
            attr('smartport:navigationMapOverview', Sdf.ValueTypeNames.Bool).Set(True)
            attr('smartport:navigationPanRadius', Sdf.ValueTypeNames.Double).Set(3200.)
            self.center = attr('smartport:navigationCenter', Sdf.ValueTypeNames.Vector3d)
            self.look = attr('omni:kit:centerOfInterest', Sdf.ValueTypeNames.Vector3d)
            self.camera = camera

    def _write(self):
        if self.camera is None:
            self._create()
        pose = self.pose
        if pose != self.drawn:
            target = pose.center()
            matrix = Gf.Matrix4d().SetLookAt(pose.eye,target,Gf.Vec3d.ZAxis()).GetInverse()
            with Usd.EditContext(self.stage,self.stage.GetSessionLayer()), Sdf.ChangeBlock():
                self.transform.Set(matrix)
                self.center.Set(target)
                self.look.Set(target)
                if not self.drawn or self.drawn.focal != pose.focal:
                    self.lens.Set(pose.focal)
            self.drawn = pose
        if str(self.viewport.camera_path) != self.path:
            self.viewport.camera_path = self.path

    def _enter(self, data, session, now):
        source = str(self.viewport.camera_path)
        pose = Pose.read(self.stage, source)
        destination = None
        mode = data.get('mode','fly')
        if mode == 'walk':
            # Descend at the portion of the port in view, not beneath the
            # distant overview camera which sits out over the estuary.
            aim = pose.center() if pose.eye[2] > 30. else pose.eye
            landing = self.surface.landing(*aim[:2])
            if landing is None:
                raise ValueError('附近没有可步行路面，请先飞到堆场、引桥或码头')
            x,y,z = landing
            pose = Pose(Gf.Vec3d(x,y,z+EYE_HEIGHT),pose.yaw,-6.,16.,24.)
        elif mode == 'tour':
            tour = Tour(self.view, Pose.read(self.stage, OVERVIEW), self.surface)
            destination = tour.advance()
        elif data['op']=='goto':
            destination, label = map_destination(self.stage, self.bounds, data)
        self.pose = pose
        self._stop()
        self.mode = mode
        self.owner = session
        self.lease = secrets.token_urlsafe(18)
        self.factor = data.get('speed',1.)
        self.deadline = now+OWNER_TTL
        self.last = now
        self.view.focus = ''
        self.view.pending = self.view.previous = None
        if mode == 'tour':
            self.tour = tour
        elif destination:
            self.label = label
        if destination:
            if (pose.eye-destination.eye).GetLength() < .01:
                self.pose = destination
            else:
                self.flight = Flight(pose,destination)
        # Retain the source framing on keyboard takeover. Yard and truck
        # cameras shift their lens to fit the scene above the bottom panel.
        height, offset_x, offset_y = 20.25, 0., 0.
        if mode=='fly' and data['op']=='enter':
            camera = UsdGeom.Camera.Get(self.stage, source)
            scale = 36. / max(.001, camera.GetHorizontalApertureAttr().Get())
            height = camera.GetVerticalApertureAttr().Get() * scale
            offset_x = camera.GetHorizontalApertureOffsetAttr().Get() * scale
            offset_y = camera.GetVerticalApertureOffsetAttr().Get() * scale
        if self.camera is None:
            self._create()
        with Usd.EditContext(self.stage,self.stage.GetSessionLayer()), Sdf.ChangeBlock():
            self.camera.GetVerticalApertureAttr().Set(height)
            self.camera.GetHorizontalApertureOffsetAttr().Set(offset_x)
            self.camera.GetVerticalApertureOffsetAttr().Set(offset_y)
        self._write()

    def _command(self, data, session, received, now):
        op = data['op']
        if op in ('enter','goto'):
            self._enter(data,session,now)
            return
        if (not self.mode or self.owner is not session or data.get('lease') != self.lease):
            return
        self.deadline = now+OWNER_TTL
        if op=='exit':
            self._leave_in_place()
        elif op=='home':
            self._release()
            self.viewport.camera_path = OVERVIEW
        elif op=='stop':
            if self.mode=='tour':
                self.mode = 'fly'
            self._stop()
        elif op=='input':
            if self.flight or self.tour:
                self.mode = 'fly'
                self._stop()
            self.label = ''
            self.axes = tuple(data.get(k,0.) for k in ('forward','right','up'))
            self.boost = data.get('boost',False)
            self.factor = data.get('speed',self.factor)
            self.heading += data.get('yaw',0.)
            self.tilt = clamp(self.tilt+data.get('pitch',0.),-89.,89.)
            self.until = received+INPUT_TTL

    def _fly(self, eye, delta):
        x,y,z = eye
        left,bottom,right,top = self.bounds
        # Sweep low flights so that holding Shift cannot jump across a stack
        # in one tick. Stop at its side and still allow vertical escape.
        steps = max(1,math.ceil(math.hypot(*delta[:2])/.8)) if min(z,z+delta[2]) < 60. else 1
        dx,dy,dz = delta/steps
        for _ in range(steps):
            # An overview may start beyond the normal flight envelope.
            # Allow movement back inside without snapping to the boundary.
            nx = clamp(x+dx,min(x,left-1100.),max(x,right+1100.))
            ny = clamp(y+dy,min(y,bottom-1100.),max(y,top+1100.))
            floor = self.surface.floor(nx,ny) + EYE_HEIGHT
            if z+dz < 60.:
                floor = max(floor,self.surface.flight_floor(nx,ny)+.65)
                if floor > z+max(dz,0.)+.05 and (dx or dy):
                    self.blocked = True
                    dx = dy = 0.
                    nx,ny = x,y
                    floor = max(self.surface.floor(x,y)+EYE_HEIGHT, self.surface.flight_floor(x,y)+.65)
            nz = clamp(z+dz,floor,max(z,1800.))
            # Looking down while travelling forward naturally levels out at
            # ground clearance. Do not report a wall while still advancing.
            self.blocked |= (nx != x+dx or ny != y+dy or
                             (nz != z+dz and (self.axes[2] != 0. or not (dx or dy))))
            x,y,z = nx,ny,nz
        return Gf.Vec3d(x,y,z)

    def _manual(self, now, dt):
        pose = self.pose
        gain = -math.expm1(-dt/.055)
        yaw = pose.yaw + turn(pose.yaw,self.heading)*gain
        pitch = pose.pitch+(self.tilt-pose.pitch)*gain
        if abs(turn(yaw,self.heading)) < .005:
            yaw = self.heading
        if abs(pitch-self.tilt) < .005:
            pitch = self.tilt
        if now >= self.until:
            self.velocity = Gf.Vec3d(0.)
            self.axes = (0.,0.,0.)
        forward, right, up = self.axes
        walk = self.mode=='walk'
        angle = math.radians(yaw)
        c, s = math.cos(angle), math.sin(angle)
        heading = Gf.Vec3d(s,c,0.) if walk else pose.forward()
        direction = heading*forward + Gf.Vec3d(c*right,-s*right,0. if walk else up)
        base = 1.65 if walk else clamp(7.+.52*pose.eye[2],7.,225.)
        rate = min(6. if walk else 500., base*self.factor*(2.8 if self.boost else 1.))
        desired = direction*(rate/max(1.,direction.GetLength()))
        self.velocity += (desired-self.velocity)*(-math.expm1(-dt/.11))
        if self.velocity.GetLength() < .001:
            self.velocity = Gf.Vec3d(0.)
        delta = self.velocity*dt
        x,y,z = pose.eye
        self.blocked = False
        if walk:
            x,y,h,self.blocked = self.surface.move(x,y,delta[0],delta[1])
            if self.blocked and not self.surface.clear(x,y):
                # A live truck may have driven into a stationary camera.
                safe = self.surface.landing(x,y)
                if safe and math.dist((x,y),safe[:2]) <= 12.:
                    x,y,h = safe
                else:
                    self.mode = 'fly'
                    self._stop()
                    self.label = '路面已被占用，已升空'
                    h = 25.
            eye = Gf.Vec3d(x,y,h+EYE_HEIGHT)
        else:
            eye = self._fly(pose.eye,delta) if delta.GetLength() else pose.eye
        if eye == pose.eye and yaw == pose.yaw and pitch == pose.pitch:
            return
        distance = clamp(eye[2]/max(.05,-math.sin(math.radians(pitch))), 12., 3600.)
        if abs(pitch)<4. or pitch>0:
            distance = clamp(eye[2]*1.8, 16., 200.)
        self.pose = Pose(eye,yaw,pitch,distance,pose.focal)

    def _advance(self, now, dt):
        before = self.pose
        tour = self.tour
        if tour:
            target = tour.current()
            if target is None or tour.dwell >= (3. if not tour.key else 6.):
                target = tour.advance()
                self.flight = Flight(self.pose,target)
            if not self.flight:
                tour.dwell += dt*self.factor
                self.pose = self.pose.blend(target,-math.expm1(-dt/.14))
        if self.flight:
            self.pose, done = self.flight.step(dt*self.factor, target if tour else None)
            if done:
                self.flight = None
                self.heading,self.tilt = self.pose.yaw,self.pose.pitch
        elif not tour:
            self._manual(now,dt)
        self.speed = (self.pose.eye-before.eye).GetLength()/dt if dt else 0.
        self._write()

    def _result(self, data, session):
        active = (self.mode and session is self.owner and
                  (data['op'] in ('enter','goto') or data.get('lease')==self.lease))
        if not active:
            return {'ok':True,'active':False}
        from smartport.agent_panel.viewport_navigation import map_camera_state
        label = '巡航 · '+self.tour.label if self.tour else self.label
        return dict(ok=True, active=True, mode=self.mode, lease=self.lease, camera_path=self.path,
                    label=label, height_m=round(self.pose.eye[2],2), speed_mps=round(self.speed,2),
                    blocked=self.blocked, **map_camera_state(self.stage,self.viewport))

    def tick(self, now=None):
        if now is None:
            now = time.perf_counter()
        if self.mode and (str(self.viewport.camera_path)!=self.path or self.view.pending
                          or now >= self.deadline or self.owner.get('expires',math.inf) <= time.time()):
            self._leave_in_place()
        if self.mode:
            self._advance(now, clamp(now-self.last,0.,.1))
        self.last = now
        for _ in range(8):
            try:
                future, data, session, received = self.commands.get_nowait()
            except queue.Empty:
                return
            if not future.set_running_or_notify_cancel():
                continue
            try:
                if now-received > 1.5 or session.get('expires',math.inf) <= time.time():
                    raise ValueError('漫游请求已过期')
                # Discard late movement after a long frame without making
                # the browser exit roaming or replay the stale key press.
                if data['op']!='input' or now-received <= INPUT_TTL:
                    self._command(data,session,received,now)
                future.set_result(self._result(data,session))
            except ValueError as error:
                future.set_exception(error)
            except Exception:
                logging.exception('Port camera command failed')
                self._release()
                future.set_exception(RuntimeError('漫游相机暂不可用'))

    def close(self):
        self.closed = True
        self._release()
        while not self.commands.empty():
            future = self.commands.get_nowait()[0]
            if future.set_running_or_notify_cancel():
                future.set_exception(RuntimeError('漫游视口已关闭'))
        if self.camera and self.stage.GetPrimAtPath(self.path):
            if str(self.viewport.camera_path) == self.path:
                self.viewport.camera_path = OVERVIEW
            with Usd.EditContext(self.stage,self.stage.GetSessionLayer()):
                self.stage.RemovePrim(self.path)
