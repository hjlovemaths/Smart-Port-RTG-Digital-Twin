"""Independent STS_01 operator, private camera and main-thread axis control."""
import builtins,math,time
from pxr import Gf,Usd,UsdGeom
from smartport.agent_panel import imported_sts
from sts_control import shared_sts_controller
from sts_driver_cargo import STSCargo
from spectator_stream import DRIVER_SIGNAL_PORTS

CRANE='STS_01'
ROOT='/World/STSControls/'+CRANE
TROLLEY=ROOT+'/Gantry/Trolley'
HOIST=TROLLEY+'/Hoist'
CAMERA='/World/STSDriverDemo/Camera'
VIEWS=('trolley','under','side','end','oblique')
STOPPED_NOTICE='岸桥已停止，请管理员在 SIM 调试工作台选择 STS_01 并恢复驾驶'
# The lowest frame at the CAD centreline is 0.325 m above the lock plane.
UNDER_MOUNT_ABOVE_LOCK_PLANE_M = .24
TROLLEY_MOUNT_CLEARANCE_M = .15
CAMERA_TRANSITION_S = .4

def active_sts_driver(stage=None):
    item=getattr(builtins,'_smartport_sts_driver',None)
    return item if item and not item.closed and (stage is None or item.stage==stage) else None

class STSDriver:
    def __init__(self,stage,owner,session,clock=time.monotonic,view=None,*,runtime=None):
        if active_sts_driver():raise ValueError('STS_01已由另一驾驶会话占用')
        from waigaoqiao_iecs_runtime import active_simulation
        simulation = active_simulation(stage)
        if simulation and simulation.batch:
            raise ValueError('STS_01 正在用于外高桥 IECS 联动，请先复位演示')
        self.stage=stage;self.owner=owner;self.session=session;self.clock=clock;self.closed=False
        self.last_seen=self.last_input=clock();self.last_seq=-1
        self.axes=dict(gantry=0.,trolley=0.,hoist=0.);self.view='trolley';self.fov=90.;self.notice='';self.notice_until=0.
        self.cad = imported_sts.cad_crane(stage, CRANE)
        if self.cad:
            self.controller = runtime.owned_sts.get(CRANE) if runtime else None
            if self.controller is None or self.controller.closed:
                self.controller = imported_sts.Controller(stage, CRANE, port=True)
                if runtime:
                    runtime.owned_sts[CRANE] = self.controller
            self.trolley_path = self.cad.GetRelationship('sts:trolleyParts').GetTargets()[0]
            self.hoist_path = self.cad.GetPath().AppendPath('HongKongSpreader/spreader')
        else:
            self.controller = shared_sts_controller(stage, CRANE)
            self.trolley_path, self.hoist_path = TROLLEY, HOIST
        if self.controller.stopped:raise ValueError(STOPPED_NOTICE)
        if any(abs(self.controller.targets[k]-v)>.001 for k,v in self.controller.state.items()):raise ValueError('岸桥正在移动，请等待到位')
        self.cargo=STSCargo(stage,self.controller,self.contact_points,hoist_path=self.hoist_path)
        self.private_view=view
        try:
            self.trolley_mount = self._trolley_camera_mount()
            if self.cad and self.cargo.site:
                self.cargo.refresh()
            if view is None:
                from role_viewport import DriverViewport
                self.private_view=DriverViewport(stage,CAMERA,'smartport_sts_driver','SmartPortSTSDriverTexture',DRIVER_SIGNAL_PORTS['sts_driver'],48010)
            self.camera_stage=self.private_view.stage
            with Usd.EditContext(self.camera_stage,self.camera_stage.GetSessionLayer()):
                self.camera=UsdGeom.Camera.Define(self.camera_stage,CAMERA)
                self.camera.CreateClippingRangeAttr(Gf.Vec2f(.025,3000))
                self.camera.CreateHorizontalApertureAttr(36);self.camera.CreateVerticalApertureAttr(20.25)
                self.camera_op=self.camera.AddTransformOp();self.apply_camera()
            builtins._smartport_sts_driver=self
        except Exception:self.close();raise

    def command(self,owner,payload):
        if owner!=self.owner:raise ValueError('岸桥已由另一驾驶会话占用')
        if set(payload)-{'gantry','trolley','hoist','brake','view','fov','seq','size_ft','lock'}:raise ValueError('STS驾驶指令包含未知参数')
        seq=payload.get('seq',self.last_seq+1)
        if type(seq) is not int or not 0<=seq<2**53:raise ValueError('驾驶指令序号无效')
        if seq<=self.last_seq:return self.state()
        if self.controller.stopped:
            self.hold()
            raise ValueError(STOPPED_NOTICE)
        axes={k:payload.get(k,0.) for k in self.axes}
        if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) or not -1<=v<=1 for v in axes.values()):raise ValueError('岸桥轴输入须为-1到1的有限数字')
        brake=payload.get('brake',False)
        if type(brake) is not bool:raise ValueError('制动参数须为布尔值')
        view=payload.get('view',self.view);fov=payload.get('fov',self.fov)
        if view not in VIEWS:raise ValueError('无效STS视角')
        if isinstance(fov,bool) or not isinstance(fov,(float,int)) or not math.isfinite(fov) or not 10<=fov<=90:raise ValueError('视野角度须在10°到90°之间')
        if 'size_ft' in payload and 'lock' in payload:raise ValueError('请逐项操作尺型和开闭锁')
        if 'size_ft' in payload:
            size=payload['size_ft']
            if type(size) is not int or size not in (20,40):raise ValueError('吊具尺型只能为20或40尺')
            if self.cargo.locked:raise ValueError('请先落箱开锁，再切换20/40尺型')
            if any(axes.values()):raise ValueError('请先停止岸桥再切换尺型')
            try:self.cargo.change_size(size)
            except ValueError as error:
                self.hold();self.notice=str(error);self.notice_until=self.clock()+8;raise
        if 'lock' in payload:
            if type(payload['lock']) is not bool:raise ValueError('开闭锁参数须为布尔值')
            if brake or any(axes.values()):raise ValueError('请先停止岸桥，再操作开闭锁')
            try:self.cargo.lock(payload['lock'])
            except ValueError as error:
                self.hold();self.notice=str(error);self.notice_until=self.clock()+8;raise
            self.notice='已闭锁，箱子随吊具移动' if self.cargo.locked else '已开锁，箱子保持落稳位置';self.notice_until=self.clock()+8
        camera_changed = view != self.view or fov != self.fov
        self.axes={k:0. if brake else float(v) for k,v in axes.items()}
        self.view=view;self.fov=float(fov);self.last_seq=seq
        self.last_input=self.last_seen=self.clock()
        if camera_changed:
            self.apply_camera()
        return self.state()

    def contact_points(self):
        if self.cad:
            return self.controller.cargo_lock_points()
        cache=UsdGeom.XformCache();points=[]
        for end in ('Front','Rear'):
            for side in ('Front','Rear'):
                prim=self.stage.GetPrimAtPath(HOIST+f'/STS_SpreaderEnd{end}/CornerLock{side}')
                if not prim:raise ValueError('岸桥吊具锁点不存在')
                points.append(cache.GetLocalToWorldTransform(prim).Transform(Gf.Vec3d(0,0,-.5)))
        return points

    def contact(self):return sum(self.contact_points(),Gf.Vec3d(0))/4

    def _trolley_camera_mount(self):
        trolley = self.stage.GetPrimAtPath(self.trolley_path)
        transforms = UsdGeom.XformCache()
        bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render'])
        contact = self.contact()
        if self.cad:
            parts = (trolley,)
        else:
            parts = [child for child in trolley.GetChildren() if child.GetPath() != self.hoist_path]
        ranges = [bounds.ComputeWorldBound(part).ComputeAlignedRange() for part in parts
                  if UsdGeom.Imageable(part).ComputeVisibility() != UsdGeom.Tokens.invisible]
        bottom = min(extent.GetMin()[2] for extent in ranges if not extent.IsEmpty())
        mount = Gf.Vec3d(contact[0], contact[1], bottom - TROLLEY_MOUNT_CLEARANCE_M)
        return transforms.GetLocalToWorldTransform(trolley).GetInverse().Transform(mount)

    def apply_camera(self):
        cache = UsdGeom.XformCache()
        trolley = cache.GetLocalToWorldTransform(self.stage.GetPrimAtPath(self.trolley_path))
        contact = self.contact()
        trolley_eye = trolley.Transform(self.trolley_mount)
        trolley_radius = (trolley_eye - contact).GetLength()
        vertical = Gf.Vec3d(0, 0, 1)
        if self.cad:
            along, across = imported_sts.travel_directions(cache.GetLocalToWorldTransform(self.cad))
        else:
            across = trolley.TransformDir(Gf.Vec3d(1, 0, 0))
        across = Gf.Vec3d(across[0], across[1], 0).GetNormalized()
        up = vertical
        if self.view in ('trolley', 'under'):
            direction = vertical
            # The previous screen-up direction now points right on screen.
            up = across
        else:
            local = {'side': (1, 0, 0), 'end': (0, 1, 0), 'oblique': (1, 1, 0)}[self.view]
            horizontal = across * local[0] + along * local[1] if self.cad else trolley.TransformDir(Gf.Vec3d(*local))
            horizontal = Gf.Vec3d(horizontal[0], horizontal[1], 0).GetNormalized()
            elevation = math.pi / 4 if self.view == 'oblique' else math.atan2(2.3, 10)
            direction = horizontal * math.cos(elevation) + vertical * math.sin(elevation)
        desired = Gf.Matrix4d(1).SetLookAt(direction, Gf.Vec3d(0), up).GetInverse()
        desired_rotation = Gf.Transform(desired).GetRotation().GetQuat()
        now = self.clock()
        if not hasattr(self, '_camera_rotation'):
            offset = .8 if self.cad else 8 * abs(trolley[2][2])
            self._camera_radius = max(.1, trolley.ExtractTranslation()[2] + offset - contact[2])
            self._camera_rotation = desired_rotation
            self._camera_view = self.view
            self._camera_started = -math.inf
            self._camera_from = desired_rotation
            self._camera_to = desired_rotation
            radius = {'trolley': trolley_radius, 'under': UNDER_MOUNT_ABOVE_LOCK_PLANE_M}.get(self.view, self._camera_radius)
            self._camera_from_radius = self._camera_to_radius = radius
        # Evaluate the previous arc first so another V press starts at the
        # currently displayed orientation, even during an unfinished orbit.
        progress = min(1., max(0., (now - self._camera_started) / CAMERA_TRANSITION_S))
        eased = progress * progress * (3 - 2 * progress)
        self._camera_rotation = Gf.Slerp(eased, self._camera_from, self._camera_to)
        previous_target = trolley_radius if self._camera_view == 'trolley' else self._camera_to_radius
        radius = self._camera_from_radius + eased * (previous_target - self._camera_from_radius)
        if self._camera_view != self.view:
            self._camera_from = self._camera_rotation
            self._camera_to = desired_rotation
            self._camera_from_radius = radius
            self._camera_to_radius = {'trolley': trolley_radius, 'under': UNDER_MOUNT_ABOVE_LOCK_PLANE_M}.get(self.view, self._camera_radius)
            self._camera_started = now
            self._camera_view = self.view
        rotation = Gf.Matrix4d(1).SetRotate(self._camera_rotation)
        eye = trolley_eye if self.view == 'trolley' and now - self._camera_started >= CAMERA_TRANSITION_S else (
            contact + rotation.TransformDir(vertical) * radius)
        pose = rotation.SetTranslateOnly(eye)
        with Usd.EditContext(self.camera_stage, self.camera_stage.GetSessionLayer()):
            # Use vertical FOV for the trolley view so 90° includes both ends of
            # a 40 ft spreader even near the top of the hoist travel.
            aperture = 20.25 if self.view == 'trolley' else 36.
            focal = aperture / (2 * math.tan(math.radians(self.fov) / 2))
            focal_attr = self.camera.GetFocalLengthAttr()
            if not math.isclose(focal_attr.Get(), focal, rel_tol=1e-7):
                focal_attr.Set(focal)
            if self.camera_op.Get() != pose:
                self.camera_op.Set(pose)
        self.private_view.camera_path = CAMERA

    def tick(self,dt):
        if self.closed:return
        now=self.clock()
        if self.session.get('driver_released') or self.session.get('expires',0)<=time.time() or now-self.last_seen>10:self.close();return
        if now-self.last_input>.35:self.axes=dict.fromkeys(self.axes,0.)
        dt=max(0.,min(.1,float(dt)));c=self.controller
        if c.stopped:
            self.hold()
            self.private_view.tick()
            return
        if self.cad and c.guides_moving:
            c.tick(dt)
            self.apply_camera();self.private_view.tick()
            return
        values={}
        for axis in self.axes:
            low,high=c.limits[axis];values[axis]=max(low,min(high,c.state[axis]+self.axes[axis]*{'gantry':1.,'trolley':.8,'hoist':.6}[axis]*dt))
        try:
            cache = UsdGeom.XformCache()
            if self.cad:
                vectors = (*imported_sts.travel_directions(cache.GetLocalToWorldTransform(self.cad)), Gf.Vec3d.ZAxis())
            else:
                root=cache.GetLocalToWorldTransform(self.stage.GetPrimAtPath(ROOT))
                gantry=cache.GetLocalToWorldTransform(self.stage.GetPrimAtPath(ROOT+'/Gantry'))
                vectors=(root.TransformDir(Gf.Vec3d(-1,0,0)),gantry.TransformDir(Gf.Vec3d(0,-1,0)),gantry.TransformDir(Gf.Vec3d(0,0,1)))
            delta=sum((vectors[i]*(values[axis]-c.state[axis]) for i,axis in enumerate(('gantry','trolley','hoist'))),Gf.Vec3d(0))
            fraction,notice=self.cargo.limit_move(delta,None)
            if notice:self.notice=notice;self.notice_until=now+8
            if fraction<1:
                values={axis:c.state[axis]+(value-c.state[axis])*fraction for axis,value in values.items()}
            c.command(**values);c.tick(dt);self.cargo.update()
        except ValueError as error:self.hold();self.notice=str(error);self.notice_until=now+8
        self.apply_camera();self.private_view.tick()

    def state(self):
        c=self.controller
        notice=self.notice if self.clock()<self.notice_until else ''
        return dict(status='closed' if self.closed else 'driving',vehicle_id=CRANE,view=self.view,fov=self.fov,
                    gantry_m=c.state['gantry'],trolley_m=c.state['trolley'],hoist_m=c.state['hoist'],
                    spreader_size_ft=c.spreader_size_ft,locked=self.cargo.locked,carried_container=self.cargo.held,
                    input_seq=self.last_seq,notice=STOPPED_NOTICE if c.stopped else notice,
                    stream_ready=self.private_view.ready(),
                    stream=self.private_view.stats(),simulation_only=True)

    def hold(self):
        self.axes=dict.fromkeys(self.axes,0.)
        if self.cad:
            self.controller.hold(latch=False)
        else:
            self.controller.hold()

    def close(self):
        if self.closed:return
        self.closed=True
        self.hold()
        self.cargo.close()
        if self.private_view:self.private_view.close()
        if getattr(builtins,'_smartport_sts_driver',None) is self:builtins._smartport_sts_driver=None

def execute_sts_driver(panel,stage,action,owner,session,payload):
    driver=active_sts_driver()
    if driver and driver.stage!=stage:driver.close();driver=None
    if action=='acquire':
        if stage is None or not (imported_sts.cad_crane(stage, CRANE) or stage.GetPrimAtPath(HOIST)):
            raise ValueError('STS_01场景尚未加载')
        if driver and driver.owner!=owner:raise ValueError('STS_01已由另一驾驶会话占用')
        if not driver:
            from pathlib import Path
            from smartport.agent_panel.scene_runtime import SceneRuntime
            runtime=getattr(panel,'_runtime',None)
            if runtime is None:runtime=SceneRuntime(Path(__file__).resolve().parents[2]);panel._runtime=runtime
            runtime.bind(stage);runtime._guard_manual('sts',CRANE,allow_truck_driver=True,allow_sts_driver=True)
            session['driver_released']=False;driver=STSDriver(stage,owner,session,runtime=runtime)
        driver.last_seen=driver.clock();return driver.state()
    if not driver:return {'status':'idle'}
    if driver.owner!=owner:raise ValueError('STS_01已由另一驾驶会话占用')
    if action=='release':driver.close();return {'status':'released'}
    if action=='state':driver.last_seen=driver.clock();return driver.state()
    if action=='input':return driver.command(owner,payload)
    raise ValueError('未知STS驾驶操作')
