"""Kit-thread-only USD overlay for vehicle and yard crane task replay."""
import asyncio
from bisect import bisect_right
from concurrent.futures import Future
import logging
import math
import queue
import secrets
import time

from pxr import Gf, Sdf, Usd, UsdGeom

from port_mqtt_layer import LIBRARY, GROUND, ROOT as LIVE, badge, vehicle_marker, beam_numbers
from port_mqtt_steering import TruckRig
from port_mqtt_truck_slots import SEATS
from port_mqtt_spreader import BOX_LENGTH


ROOT='/World/SmartPortTaskReplay'
CAMERA=ROOT+'/Camera'
TRUCK=ROOT+'/Vehicle'
RTG=ROOT+'/YardCrane'
RATES=(0.,.5,1.,2.,4.,8.,16.)


def crane_pose(points,times,at):
    i=max(0,bisect_right(times,at)-1)
    a,b=points[i],points[min(i+1,len(points)-1)]
    row=dict(a)
    if a is not b and not b['gap']:
        t=max(0.,min(1.,(at-a['at'])/(b['at']-a['at'])))
        for field in ('x','y','hoist','trolley'):
            if a[field] is not None and b[field] is not None:
                row[field]+=t*(b[field]-a[field])
    return row


def _crane_outline(stage):
    # Drawn on the temporary replay root so it follows both camera and crane.
    edges=UsdGeom.BasisCurves.Define(stage,RTG+'/Selection')
    ring=[(-8.,-15.),(8.,-15.),(8.,15.),(-8.,15.)]
    points=[]
    for i,(x,y) in enumerate(ring):
        points.extend([(x,y,.2),(x,y,24.),(x,y,24.),(*ring[(i+1)%4],24.)])
    edges.CreateTypeAttr('linear')
    edges.CreateCurveVertexCountsAttr([2]*8)
    edges.CreatePointsAttr(points)
    edges.CreateWidthsAttr([.14])
    edges.SetWidthsInterpolation(UsdGeom.Tokens.constant)
    edges.CreateDisplayColorAttr([(.06,1.,.78)])


class _Partner:
    """A recorded counterpart, visible only during its continuous assignment."""
    def __init__(self,stage,index,identity,points):
        self.name,self.model=identity
        self.points=points
        self.times=[p['at'] for p in points]
        self.path=ROOT+'/Partner_'+str(index)
        body=UsdGeom.Xform.Define(stage,self.path)
        self.pos=body.AddTranslateOp()
        self.rotate=body.AddRotateZOp()
        self.visibility=body.CreateVisibilityAttr('invisible')
        self.pose=None
        self.rig=None
        lib=LIBRARY.as_posix()
        if self.model in ('ITK','OTK'):
            self.rig=TruckRig(stage,self.path,lib,self.model)
        else:
            cad=UsdGeom.Xform.Define(stage,self.path+'/CAD').GetPrim()
            if self.model=='RTG':
                from port_mqtt_rtg_motion import RtgMotion
                narrow=points[0]['template']=='RTG1C'
                self.rig=RtgMotion(cad,lib,'/RTG1C' if narrow else '/RTG')
                beam_numbers(stage,self.path,self.name,narrow)
            else:
                cad.GetReferences().AddReference(lib,'/'+self.model)
                if self.model=='QC':
                    from port_mqtt_qc_motion import mount_wires,QCMotion
                    mount_wires(cad)
                    self.rig=QCMotion(cad)

    def update(self,at):
        i=bisect_right(self.times,at)-1
        if (i<0 or at>self.times[-1] or
                (i+1<len(self.times) and self.points[i+1]['gap'] and at>self.times[i])):
            if self.pose is not None:
                self.visibility.Set('invisible')
                self.pose=None
            return
        if self.pose is None:
            self.visibility.Set('inherited')
        a,b=self.points[i],self.points[min(i+1,len(self.points)-1)]
        if self.model in ('RTG','QC'):
            row=crane_pose(self.points,self.times,at)
            valid=self.rig.update(dict(site=row['site'],trolley_m=row['trolley'],hoist_m=row['hoist'],
                                       size_ft=row['size'],locked=row['locked']))
            if self.model=='RTG' and not valid:
                self.rig.visible.Set('invisible')
            ground=GROUND[self.model.lower()]
        else:
            dt=b['at']-a['at']
            t=(at-a['at'])/dt if dt else 0.
            row=dict(x=a['x']+(b['x']-a['x'])*t,y=a['y']+(b['y']-a['y'])*t,
                     yaw=a['yaw']+((b['yaw']-a['yaw']+180)%360-180)*t,info={})
            if self.rig:
                self.rig.write(self.rig.motion.advance(row,at/1000))
            ground=GROUND['vehicle']
        self.pos.Set(Gf.Vec3d(row['x'],row['y'],ground))
        self.rotate.Set(row['yaw'])
        self.pose=row


def interpolate(points, times, at):
    i=max(0,bisect_right(times,at)-1)
    a=points[i]
    b=points[min(i+1,len(points)-1)]
    dt=b['at']-a['at']
    valid=0<dt<=20000 and b.get('speed') is not None
    t=max(0.,min(1.,(at-a['at'])/dt)) if valid else 0.
    angle=(b['heading']-a['heading']+180)%360-180
    return dict(x=a['x']+(b['x']-a['x'])*t,y=a['y']+(b['y']-a['y'])*t,
                yaw=90-a['heading']-t*angle,info={'vehicleSpeed':b['speed']/3.6 if valid else 0.})


def _ribbon(stage,points):
    """Use the IECS blue global route material for every vehicle playback."""
    from waisi_aiv_guidance import GuidanceSurface, ROAD_Z, pavement_meshes
    # A missing speed marks the start of a new run, including after a jump.
    # The band and the playback clock must agree on which legs are continuous.
    lines=[]
    for i,p in enumerate(points):
        vertex=(p['x'],p['y'],ROAD_Z)
        if not i or p['speed'] is None or not 0 < p['at']-points[i-1]['at'] <= 20000:
            lines.append([vertex])
        elif math.dist(vertex,lines[-1][-1])>=.05:
            lines[-1].append(vertex)
    for style,geometry in pavement_meshes('plan',lines).items():
        GuidanceSurface(stage,ROOT+'/Route',style).write(geometry)


def _cargo(stage,model,job):
    if job.get('leg')!='2' or str(job.get('size')) not in ('20','40','45'):
        return
    length=BOX_LENGTH[int(job['size'])]
    cx,z=SEATS[model]
    if length>13:
        cx-=(length-BOX_LENGTH[40])/2
    _load_mesh(stage,TRUCK+'/Load',length,cx,z)


def _load_mesh(stage,path,length,cx,z):
    # Generic corrugated load. No unverified branding or cargo identity.
    def box(key,x,y,h,l,w,d,color):
        cube=UsdGeom.Cube.Define(stage,path+'/'+key)
        cube.CreateSizeAttr(1.)
        cube.AddTranslateOp().Set(Gf.Vec3d(cx+x,y,z+h))
        cube.AddScaleOp().Set(Gf.Vec3f(l,w,d))
        cube.CreateDisplayColorAttr([color])
    box('Body',0,0,1.295,length,2.38,2.59,(.06,.29,.41))
    for i,side in enumerate((-1,1)):
        for j,h in enumerate((.06,2.53)):
            box(f'Frame{i}_{j}',0,side*1.19,h,length,.065,.12,(.05,.2,.28))
        for j in range(int(length/.32)):
            box(f'Rib{i}_{j}',.18+j*.32-length/2,side*1.2,1.295,.12,.035,2.35,(.09,.36,.47))


class TaskReplay:
    def __init__(self, view):
        self.view=view
        self.commands=queue.Queue(16)
        self.offers={}
        self.active=None
        self.closed=False
        self.pose=None
        self.hidden_live=[]
        self.machine=self.model=None
        self.partners=[]
        self.loads={}
        self.last_at=None
        self.follow=True
        self.truck_frame=None
        self._reset_camera()

    def _reset_camera(self):
        self.zoom_scale=1.
        self.orbit_yaw=self.orbit_pitch=0.
        self.pan=Gf.Vec3d(0.)

    def _isolate(self,stage):
        # All replay actors are siblings of the live fleet. One inherited
        # visibility opinion removes every live actor, including inferred
        # vehicles, workers and their labels. Suspended loads live separately.
        session=stage.GetSessionLayer()
        for path in (LIVE,'/World/ProductionLoads','/World/KitDaylight/MonitorLights',
                     '/World/SmartPortLiveArrival','/World/ProductionYardSelection'):
            root=stage.GetPrimAtPath(path)
            if not root:
                continue
            # Some load groups are untyped USD ancestors.
            for prim in ([root] if UsdGeom.Imageable(root) else root.GetChildren()):
                if not UsdGeom.Imageable(prim):
                    continue
                attr=UsdGeom.Imageable(prim).GetVisibilityAttr()
                if attr.Get()=='invisible':
                    continue
                spec=session.GetAttributeAtPath(attr.GetPath())
                self.hidden_live.append((attr, bool(spec), spec.default if spec else None))
                attr.Set('invisible')

    def summary(self):
        if not self.active or not self.machine:
            return None
        kind='rtg' if self.model=='RTG' else 'vehicle'
        return dict(machine=self.machine,model=self.model,key=kind+'/'+self.machine,
                    partners=[dict(model=p.model,name=p.name) for p in self.partners if p.pose])

    def offer(self,machine,model,job,result):
        # Only server-validated routes may be mounted. HTTP never writes USD.
        token=secrets.token_urlsafe(18)
        now=time.monotonic()
        self.offers={k:v for k,v in self.offers.items() if v[0]>now}
        while len(self.offers)>=24:
            self.offers.pop(next(iter(self.offers)))
        points=result['points']
        partners=self.view.history.rtgs.partners(machine,model,job,points[0]['at'],points[-1]['at'])
        self.offers[token]=(now+1800.,machine,model,job,points,result['source'],partners)
        return token

    async def submit(self, form, owner):
        if self.closed or self.commands.full():
            raise RuntimeError('回放视口繁忙')
        future=Future()
        self.commands.put_nowait((future,form,owner,time.monotonic()))
        try:
            return await asyncio.wait_for(asyncio.wrap_future(future),4.)
        except asyncio.TimeoutError:
            raise RuntimeError('回放视口超时') from None

    def _mount(self,offer):
        _,machine,model,job,self.points,source,partners=offer
        self.model=model
        self.times=[p['at'] for p in self.points]
        self.previous_camera=str(self.view.viewport.camera_path)
        stage=self.view.stage
        with Usd.EditContext(stage,stage.GetSessionLayer()):
            UsdGeom.Xform.Define(stage,ROOT)
            self._isolate(stage)
            body=UsdGeom.Xform.Define(stage,RTG if model=='RTG' else TRUCK)
            self.pos=body.AddTranslateOp()
            self.rotate=body.AddRotateZOp()
            self.rig=None
            if model=='RTG':
                from port_mqtt_rtg_motion import RtgMotion
                template='RTG1C' if self.points[0]['template']=='RTG1C' else 'RTG'
                cad=UsdGeom.Xform.Define(stage,RTG+'/CAD').GetPrim()
                self.rig=RtgMotion(cad,LIBRARY.as_posix(),'/'+template)
                beam_numbers(stage,RTG,machine,template=='RTG1C')
                _crane_outline(stage)
                for feet in {p['size'] for p in self.points if p.get('carrying') and p.get('size') in BOX_LENGTH}:
                    path=RTG+'/Load'+str(feet)
                    load=UsdGeom.Xform.Define(stage,path)
                    self.loads[feet]=(load.AddTranslateOp(),load.CreateVisibilityAttr('invisible'))
                    _load_mesh(stage,path,BOX_LENGTH[feet],0.,-2.59)
            else:
                badge(stage,TRUCK,dict(model=model,name=machine)).Set([(.015,.5,.72)])
                vehicle_marker(stage,TRUCK+'/Highlight',model)
                if model in ('ITK','OTK'):
                    self.rig=TruckRig(stage,TRUCK,LIBRARY.as_posix(),model)
                else:
                    UsdGeom.Xform.Define(stage,TRUCK+'/CAD').GetPrim().GetReferences().AddReference(LIBRARY.as_posix(),'/AIV')
                _cargo(stage,model,job)
                _ribbon(stage,self.points)
            for index,(identity,points) in enumerate(partners.items()):
                self.partners.append(_Partner(stage,index,identity,points))
            camera=UsdGeom.Camera.Define(stage,CAMERA)
            camera.CreateClippingRangeAttr(Gf.Vec2f(.2,9000.))
            camera.CreateHorizontalApertureAttr(36.)
            camera.CreateVerticalApertureAttr(20.25)
            camera.CreateFocalLengthAttr(34.)
            self.transform=camera.AddTransformOp()
        self.label=machine+(' 演示' if source=='plan' else ' 回放')
        self.machine=machine
        self.view.viewport.camera_path=CAMERA

    def release(self):
        if not self.active:
            return
        if str(self.view.viewport.camera_path)==CAMERA:
            self.view.viewport.camera_path=self.previous_camera
        stage=self.view.stage
        with Usd.EditContext(stage,stage.GetSessionLayer()):
            for attr,existed,original in self.hidden_live:
                if attr and attr.Get()=='invisible':
                    if not existed:
                        attr.GetPrim().RemoveProperty('visibility')
                    elif original is None:
                        attr.Clear()
                    else:
                        attr.Set(original)
            self.hidden_live.clear()
            stage.RemovePrim(ROOT)
        self.active=self.pose=self.rig=self.owner=None
        self.machine=self.model=None
        self.partners=[]
        self.loads.clear()
        self.last_at=None
        self.truck_frame=None
        self._reset_camera()
        self.points=self.times=()
        self.view.previous=None

    def _write_truck_camera(self,dx=0.,dy=0.,px=0.,py=0.):
        # Keep the replay camera active. Rotate both eye and aim around the
        # truck so its off-centre framing survives orbit, zoom and handoffs.
        eye,aim,anchor=self.truck_frame
        back=eye-aim
        base_pitch=math.degrees(math.atan2(back[2],math.hypot(back[0],back[1])))
        self.orbit_yaw=(self.orbit_yaw-dx*.22)%360.
        pitch=max(6.,min(89.,base_pitch+self.orbit_pitch+dy*.18))
        self.orbit_pitch=pitch-base_pitch
        yaw=math.atan2(back[0],-back[1])+math.radians(self.orbit_yaw)
        right=Gf.Vec3d(math.cos(yaw),math.sin(yaw),0.)
        up=Gf.Vec3d.ZAxis()
        turn=Gf.Rotation(up,self.orbit_yaw)*Gf.Rotation(right,-self.orbit_pitch)
        if px or py:
            scale=back.GetLength()*self.zoom_scale*.0015
            self.pan+=(Gf.Cross(up,right)*py-right*px)*scale
            if self.pan.GetLength()>1500.:
                self.pan=self.pan.GetNormalized()*1500.
        eye=anchor+self.pan+turn.TransformDir(eye-anchor)*self.zoom_scale
        aim=eye-turn.TransformDir(back)
        self.transform.Set(Gf.Matrix4d().SetLookAt(eye,aim,up).GetInverse())

    def _command(self,form,owner,now):
        action=form.get('replay')
        token=form.get('ticket','')
        if action not in ('start','sync','stop','zoom','camera'):
            raise ValueError('无效回放操作')
        if action!='start' and (self.active!=token or owner is not self.owner):
            raise ValueError('回放已结束')
        if action=='stop':
            self.release()
            return
        if action in ('zoom','camera'):
            motion=[float(form.get(k,0)) for k in ('orbit_x','orbit_y','pan_x','pan_y')]
            if self.model=='RTG' or not all(-1000. <= v <= 1000. for v in motion):
                raise ValueError('回放镜头参数无效')
            if action=='zoom' or 'zoom' in form:
                steps=float(form.get('zoom',''))
                if not -18. <= steps <= 9.:
                    raise ValueError('回放缩放参数无效')
                self.zoom_scale=math.exp(-steps*.1)
            if form.get('reset')=='1':
                self._reset_camera()
            if self.truck_frame:
                with Usd.EditContext(self.view.stage,self.view.stage.GetSessionLayer()):
                    self._write_truck_camera(*motion)
            self.deadline=now+12.
            return
        at=int(form.get('at',''))
        rate=float(form.get('rate',''))
        if rate not in RATES:
            raise ValueError('回放速度无效')
        if action=='start':
            offer=self.offers.get(token)
            if not offer or now>=offer[0]:
                raise ValueError('请重新打开任务')
            if self.active and owner is not self.owner:
                raise RuntimeError('其他用户正在回放')
            if getattr(getattr(self.view,'roam',None),'mode',None) or self.view.highlight:
                raise RuntimeError('请先退出漫游或箱位查看')
            self.release()
            if self.view.stage.GetPrimAtPath(ROOT):
                raise RuntimeError('回放节点已被占用')
            self.active=token
            self.owner=owner
            try:
                self._mount(offer)
            except Exception:
                self.release()
                raise
        self.at=max(self.times[0],min(at,self.times[-1]))
        follow=action=='start' or form.get('follow','1')!='0' or self.model=='RTG'
        if self.follow!=follow:
            self.last_at=None
        self.follow=follow
        self.rate=rate
        self.base=now
        self.deadline=now+12.

    def tick(self,now=None):
        now=time.monotonic() if now is None else now
        if self.active and (now>=self.deadline or self.owner.get('expires',math.inf)<=time.time()
                            or str(self.view.viewport.camera_path)!=CAMERA or self.view.pending):
            self.release()
        for _ in range(5):
            try:
                future,form,owner,received=self.commands.get_nowait()
            except queue.Empty:
                break
            if not future.set_running_or_notify_cancel():
                continue
            try:
                if now-received>3 or owner.get('expires',math.inf)<=time.time():
                    raise ValueError('回放请求已过期')
                self._command(form,owner,now)
                future.set_result({'ok':True})
            except (ValueError,RuntimeError) as exc:
                future.set_exception(exc)
            except Exception:
                logging.exception('Task replay failed')
                self.release()
                future.set_exception(RuntimeError('三维回放不可用'))
        if self.active:
            at=min(self.times[-1],self.at+(now-self.base)*1000*self.rate)
            if self.last_at==at:
                return
            self.last_at=at
            if self.partners:
                stage=self.view.stage
                with Usd.EditContext(stage,stage.GetSessionLayer()):
                    for partner in self.partners:
                        partner.update(at)
            if self.model=='RTG':
                row=self.pose=crane_pose(self.points,self.times,at)
                rotation=Gf.Rotation(Gf.Vec3d.ZAxis(),row['yaw'])
                center=Gf.Vec3d(row['x'],row['y'],12.)
                direction=rotation.TransformDir(Gf.Vec3d(1.,-.58,.72)).GetNormalized()
                right=Gf.Cross(Gf.Vec3d.ZAxis(),direction).GetNormalized()
                up=Gf.Cross(direction,right)
                # Leave the lower third and the right-hand inspector unobstructed.
                aim=center+right*7.-up*11.
                eye=aim+direction*145.
                with Usd.EditContext(self.view.stage,self.view.stage.GetSessionLayer()):
                    self.pos.Set(Gf.Vec3d(row['x'],row['y'],GROUND['rtg']))
                    self.rotate.Set(row['yaw'])
                    motion=dict(site=row['site'],trolley_m=row['trolley'],hoist_m=row['hoist'],
                                size_ft=row['size'],locked=row['locked'])
                    valid=self.rig.update(motion)
                    if not valid:
                        self.rig.visible.Set('invisible')
                    for feet,(move,visibility) in self.loads.items():
                        carrying=valid and row.get('carrying') and row['size']==feet
                        visibility.Set('inherited' if carrying else 'invisible')
                        if carrying:
                            x,y,_,_=self.rig.contact(motion)
                            move.Set(Gf.Vec3d(x,y,row['hoist']))
                    self.transform.Set(Gf.Matrix4d().SetLookAt(eye,aim,Gf.Vec3d.ZAxis()).GetInverse())
                return
            row=interpolate(self.points,self.times,at)
            self.pose=row
            anchor=center=Gf.Vec3d(row['x'],row['y'],1.4)
            partner=next((p for p in self.partners if p.pose),None)
            if partner:
                # Pull back for a recorded handoff so the crane is not clipped
                # by the close truck camera.
                other=Gf.Vec3d(partner.pose['x'],partner.pose['y'],12. if partner.model=='RTG' else 31.)
                center=(center+other)*.5
                distance=max(132. if partner.model=='RTG' else 320.,(center-other).GetLength()*4.)
                aim=center+Gf.Vec3d(5.,0.,-.065*distance)
                eye=aim+Gf.Vec3d(-.62,-.49,.69)*distance
            else:
                eye=center+Gf.Vec3d(-6.,-14.,33.)
                aim=center+Gf.Vec3d(1.,-3.5,0.)
            stage=self.view.stage
            with Usd.EditContext(stage,stage.GetSessionLayer()), Sdf.ChangeBlock():
                self.pos.Set(Gf.Vec3d(row['x'],row['y'],GROUND['vehicle']))
                self.rotate.Set(row['yaw'])
                if self.rig:
                    self.rig.write(self.rig.motion.advance(row,at/1000))
                if self.follow or self.truck_frame is None:
                    self.truck_frame=eye,aim,anchor
                    self._write_truck_camera()

    def close(self):
        self.closed=True
        self.release()
        self.offers.clear()
        while not self.commands.empty():
            future=self.commands.get_nowait()[0]
            if not future.done():
                future.set_exception(RuntimeError('回放已关闭'))
