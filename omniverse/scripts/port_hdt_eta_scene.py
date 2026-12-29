"""Short-lived ETA markings on the existing live vehicle camera. Kit thread only."""
import math
import time

from pxr import Gf, Sdf, Usd, UsdGeom
from port_hdt_eta import fresh, project
from waisi_aiv_guidance import GuidanceSurface, ROAD_Z, pavement_meshes

ROOT='/World/SmartPortLiveArrival'


def _ring(radius,z):
    return [(radius*math.cos(i*math.pi/24),radius*math.sin(i*math.pi/24),z)
            for k in range(48) for i in (k,k+1)]


class ArrivalOverlay:
    def __init__(self,view):
        self.view=view
        self.request=None
        self.active=None
        self.last=None
        self.position=None
        self.surfaces={}
        self.next_update=0.

    def select(self,action,key,task,owner,cache):
        if action=='stop':
            if self.request and self.request[:2]==(key,task) and self.request[2] is owner:
                self.request=None
            return
        entry=cache.get(key)
        now=time.monotonic()
        if (action!='show' or not entry or now>entry[0]+3 or not entry[1] or
                entry[1]['id']!=task or not entry[2] or key not in self.view.rows):
            raise ValueError('在途任务已失效')
        if self.request and self.request[2] is not owner and self.request[4]>now and self.active==key:
            raise ValueError('另一会话正在查看该车')
        self.request=(key,task,owner,entry[2],now+12.)

    def _remove(self):
        if self.active is not None:
            stage=self.view.stage
            with Usd.EditContext(stage,stage.GetSessionLayer()):
                stage.RemovePrim(ROOT)
            self.active=self.last=self.position=None
            self.surfaces.clear()
            self.view.previous=None

    def close(self):
        self.request=None
        self._remove()

    def tick(self):
        now=time.monotonic()
        req=self.request
        if not req:
            self._remove()
            return
        key,task,owner,points,deadline=req
        view=self.view
        row=view.rows.get(key)
        if (now>=deadline or owner.get('expires',math.inf)<=time.time() or view.replay.active or
                view.focus!=key or view.link!='subscribed' or not fresh(row) or
                str((row.get('info') or {}).get('taskId') or task)!=task):
            self._remove()
            return
        if self.active==key and now<self.next_update:
            return
        self.next_update=now+.2
        x,y=row['x'],row['y']
        _,gap,progress,index,start=project(points,x,y,row.get('yaw'))
        if gap>16 or (points[-1][2]-progress<=4 and gap>5):
            self._remove()
            return
        stage=view.stage
        with Usd.EditContext(stage,stage.GetSessionLayer()):
            if self.active!=key or self.last is not points:
                from port_mqtt_stacks import _outline
                self._remove()
                self.active=key
                self.last=points
                self.progress=-100.
                self.surfaces={style:GuidanceSurface(stage,ROOT+'/Route',style)
                               for style in ('plan','plan_edge')}
                self.position=UsdGeom.Xform.Define(stage,ROOT+'/Here').AddTranslateOp()
                _outline(stage,ROOT+'/Here/Ring',_ring(2.5,.19),(.08,1.15,.58),.12)
                target=UsdGeom.Xform.Define(stage,ROOT+'/Target')
                target.AddTranslateOp().Set(Gf.Vec3d(*points[-1][:2],0.))
                _outline(stage,ROOT+'/Target/Rings',_ring(2.,.2)+_ring(2.6,.2),(3.,.06,.08),.17)
                # Keep the tip above loaded trucks. A second bright core is
                # visible through the open edges from either side of the road.
                rim=[(1.65*math.cos(i*math.pi/3),1.65*math.sin(i*math.pi/3),8.2) for i in range(6)]
                edges=[p for i,v in enumerate(rim) for p in (rim[i-1],v,v,(0.,0.,4.8))]
                _outline(stage,ROOT+'/Target/Pin',edges,(3.,.045,.05),.18)
                _outline(stage,ROOT+'/Target/Core',[(0.,0.,5.7),(0.,0.,7.9)],(4.,.45,.3),.74)
                view.previous=None
            self.position.Set(Gf.Vec3d(x,y,0.))
            if abs(self.progress-progress)>2. or (progress==points[-1][2] and progress!=self.progress):
                line=[(*start,ROAD_Z), *((p[0],p[1],ROAD_Z) for p in points[index:])]
                meshes=pavement_meshes('plan',[line])
                with Sdf.ChangeBlock():
                    for style,surface in self.surfaces.items():
                        surface.write(meshes.get(style))
                self.progress=progress
