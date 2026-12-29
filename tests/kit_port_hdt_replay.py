"""Offline Kit USD smoke test. Never attach to the running viewport."""
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
import sys

from pxr import Gf,Usd,UsdGeom,UsdShade

sys.path[:0]=[str(Path('omniverse/scripts').resolve()),str(Path('services').resolve()),str(Path('blender').resolve())]
from port_mqtt_view import MonitorView, OVERVIEW
from port_hdt_replay import ROOT,TRUCK,CAMERA
from port_mqtt_layer import device_path
from waisi_aiv_ribbons import BAND_WIDTH,EDGE_WIDTH,MATERIALS


def verify():
    stage=Usd.Stage.CreateInMemory()
    UsdGeom.Camera.Define(stage,OVERVIEW)
    live=UsdGeom.Xform.Define(stage,'/World/ProductionMonitor')
    neighbour=UsdGeom.Xform.Define(stage,'/World/ProductionMonitor/Neighbour')
    hidden=UsdGeom.Xform.Define(stage,'/World/ProductionMonitor/Offline')
    hidden.CreateVisibilityAttr('invisible')
    held=UsdGeom.Xform.Define(stage,'/World/ProductionLoads/Load_01')
    original=stage.GetRootLayer().ExportToString()
    viewport=SimpleNamespace(camera_path=OVERVIEW)
    view=MonitorView(stage,viewport)
    replay=view.replay
    owner={}
    points=[dict(at=i*10000,x=50*i,y=0,heading=90,speed=18 if i else None) for i in range(4)]
    def send(action,at,rate,now,user=owner,follow='1'):
        f=Future()
        replay.commands.put_nowait((f,dict(replay=action,ticket=ticket,at=at,rate=rate,follow=follow),user,now))
        replay.tick(now)
        return f.result()
    def zoom(steps,now,user=owner):
        f=Future()
        replay.commands.put_nowait((f,dict(replay='zoom',ticket=ticket,zoom=str(steps)),user,now))
        replay.tick(now)
        return f.result()
    def move(now,user=owner,**values):
        f=Future()
        replay.commands.put_nowait((f,dict(replay='camera',ticket=ticket,**values),user,now))
        replay.tick(now)
        return f.result()
    for model,source in [('ITK','track'), ('OTK','timed'), ('AIV','plan'), ('AIV','session')]:
        machine='H810' if model=='AIV' else 'H421'
        ticket=replay.offer(machine,model,dict(leg='2',size='40'),dict(points=points,source=source))
        send('start',0,1,10)
        assert neighbour.ComputeVisibility()==held.ComputeVisibility()=='invisible'
        assert view.status()['replay']['machine']==machine
        assert str(viewport.camera_path)==CAMERA and stage.GetPrimAtPath(TRUCK+'/Load/Body')
        assert replay.label.startswith(machine)
        if model=='AIV':
            assert stage.GetPrimAtPath(TRUCK+'/CAD/Body')
        for style,half in [('plan',BAND_WIDTH/2),('plan_edge',BAND_WIDTH/2+EDGE_WIDTH)]:
            mesh=UsdGeom.Mesh.Get(stage,ROOT+'/Route/'+style)
            assert mesh.ComputeVisibility()=='inherited'
            pts=mesh.GetPointsAttr().Get()
            assert abs(max(p[1] for p in pts)-half)<.0001
            assert all(.082<p[2]<.115 for p in pts)
            material=UsdShade.MaterialBindingAPI(mesh.GetPrim()).ComputeBoundMaterial()[0]
            shader=UsdShade.Shader.Get(stage,material.GetPath().AppendChild('Surface'))
            color,alpha=MATERIALS[style]
            assert shader.GetInput('diffuseColor').Get()==Gf.Vec3f(*color)
            assert abs(shader.GetInput('opacity').Get()-alpha)<.0001
        camera=UsdGeom.Camera.Get(stage,CAMERA)
        initial=camera.GetCamera(0).frustum.position
        replay.tick(12)
        assert abs(replay.pose['x']-10)<.01
        frustum=camera.GetCamera(0).frustum
        assert abs(frustum.position[0]-initial[0]-10)<.01
        # Leave room for the right-hand route card and the lower task panel.
        clip=frustum.ComputeViewMatrix()*frustum.ComputeProjectionMatrix()
        for offset in (-7,0,7):
            point=clip.Transform( (replay.pose['x']+offset,0.,2.) )
            assert -.95<point[0]<.54 and -.34<point[1]<.65, point
        playing=replay.base,replay.at,replay.rate
        move(12,orbit_x='100',orbit_y='-120')
        angled=camera.GetCamera(0).frustum
        assert angled.position[2]<frustum.position[2]-2
        assert abs(angled.position[0]-frustum.position[0])>1.
        anchor=Gf.Vec3d(replay.pose['x'],0.,1.4)
        def project(f):
            return (f.ComputeViewMatrix()*f.ComputeProjectionMatrix()).Transform(anchor)
        assert Gf.IsClose(project(frustum),project(angled),1.e-6)
        assert replay.follow and replay.active==ticket and str(viewport.camera_path)==CAMERA
        assert (replay.base,replay.at,replay.rate)==playing
        for change,user in [({'orbit_x':'nan'},owner),({'pan_x':'1001'},owner),({'orbit_y':'50'}, {})]:
            try:
                move(12,user,**change)
            except ValueError:
                pass
            else:
                raise AssertionError('invalid or non-owner camera move accepted')
        assert camera.GetCamera(0).frustum.position==angled.position
        replay.tick(12.1)
        assert Gf.IsClose(camera.GetCamera(0).frustum.position,angled.position+Gf.Vec3d(.5,0.,0.),1.e-6)
        move(12.1,reset='1')
        assert Gf.IsClose(camera.GetCamera(0).frustum.position,frustum.position+Gf.Vec3d(.5,0.,0.),1.e-6)
        zoom(3,12.1)
        close=camera.GetCamera(0).frustum
        assert close.position[2]<frustum.position[2]
        assert replay.active==ticket and str(viewport.camera_path)==CAMERA
        assert UsdGeom.Imageable(stage.GetPrimAtPath(TRUCK)).ComputeVisibility()=='inherited'
        assert (replay.base,replay.at,replay.rate)==playing
        replay.tick(12.5)
        assert replay.pose['x']==12.5 and camera.GetCamera(0).frustum.position[2]==close.position[2]
        for steps,user in [('nan',owner),(10,owner),(2,{})]:
            try:
                zoom(steps,12.5,user)
            except ValueError:
                pass
            else:
                raise AssertionError('invalid or non-owner zoom accepted')
        try:
            send('stop',0,0,12,{})
        except ValueError:
            pass
        else:
            raise AssertionError('non-owner stopped playback')
        send('sync',24000,0,13)
        replay.tick(17)
        assert replay.pose['x']==120
        zoom(-3,17)
        parked=camera.GetCamera(0).frustum.position
        assert parked[2]>initial[2] and replay.rate==0 and replay.pose['x']==120
        send('sync',12000,0,17.5,follow='0')
        assert camera.GetCamera(0).frustum.position==parked and replay.pose['x']==60
        zoom(0,17.6)
        fixed=camera.GetCamera(0).frustum.position
        assert not replay.follow and abs(fixed[0]-initial[0]-120)<.01 and replay.pose['x']==60
        move(17.6,pan_x='35',pan_y='-15',zoom='2')
        moved=camera.GetCamera(0).frustum.position
        assert moved[2]<fixed[2] and replay.pan.GetLength()>1.
        assert not replay.follow and not replay.rate and replay.pose['x']==60
        send('sync',10000,0,17.65,follow='0')
        assert camera.GetCamera(0).frustum.position==moved and replay.pose['x']==50
        move(17.65,reset='1')
        assert Gf.IsClose(camera.GetCamera(0).frustum.position,fixed,1.e-6)
        zoom(9,17.7)
        assert neighbour.ComputeVisibility()=='invisible'
        send('sync',1000,4,18)
        replay.tick(19)
        assert replay.pose['x']==25
        assert camera.GetCamera(0).frustum.position[2]<close.position[2]
        send('stop',0,0,20)
        assert replay.truck_frame is None and replay.zoom_scale==1.
        assert neighbour.ComputeVisibility()==held.ComputeVisibility()=='inherited'
        assert hidden.ComputeVisibility()=='invisible' and not view.replay.active
        assert str(viewport.camera_path)==OVERVIEW and not stage.GetPrimAtPath(ROOT)
    # No route face may bridge an interrupted telemetry interval.
    interrupted=[dict(p) for p in points]
    interrupted[2]['speed']=None
    ticket=replay.offer('H810','AIV',{},dict(points=interrupted,source='timed'))
    send('start',0,1,30)
    for name in ('plan','plan_edge'):
        mesh=UsdGeom.Mesh.Get(stage,ROOT+'/Route/'+name)
        vertices=mesh.GetPointsAttr().Get()
        indices=mesh.GetFaceVertexIndicesAttr().Get()
        i=0
        for n in mesh.GetFaceVertexCountsAttr().Get():
            xs=[vertices[k][0] for k in indices[i:i+n]]
            assert max(xs)<=50 or min(xs)>=100
            i+=n
    replay.tick(43)
    assert live.ComputeVisibility()=='inherited'
    assert str(viewport.camera_path)==OVERVIEW and not stage.GetPrimAtPath(ROOT)
    view.close()
    assert stage.GetRootLayer().ExportToString()==original and not stage.GetSessionLayer().GetPrimAtPath(ROOT)
    print('Kit replay, pause, scrub, owner, speed, expiry and cleanup passed')


def verify_rtg():
    from port_hdt_replay import RTG
    stage=Usd.Stage.Open(str(Path('omniverse/scenes/waisi.usda').resolve()))
    viewport=SimpleNamespace(camera_path=OVERVIEW)
    view=MonitorView(stage,viewport)
    with Usd.EditContext(stage,stage.GetSessionLayer()):
        path=device_path(dict(kind='rtg',name='H210'))
        original=UsdGeom.Xform.Define(stage,path)
    points=[dict(at=i*1000,x=2*i,y=3,yaw=0,site='Yard_2G',template='RTG',trolley=4.+i,hoist=8.+i,
                 size=40,locked=i==1,carrying=i==1,gap=i==2) for i in range(3)]
    for i in range(2):
        rows={'rtg/H210':dict(model='RTG',x=2*i,y=3,yaw=0,site='Yard_2G',info=dict(taskId='A'),
                              plc=dict(received=i*1000),motion=dict(state='live',trolley_m=4+i,hoist_m=8+i)),
              'vehicle/T2':dict(model='ITK',x=2*i,y=11,yaw=0,info=dict(taskId='B')),
              'vehicle/T3':dict(model='ITK',x=2*i,y=10,yaw=0,info=dict(taskId='C'))}
        tasks={'rtg/H210':dict(model='RTG',state='active',updated=i*1000,items=[dict(id='A',truck='T2')])}
        view.history.rtgs.sample(rows,i,tasks)
    token=view.replay.offer('H210','RTG',dict(id='A'),dict(points=points,source='task'))
    owner={}
    def command(action,at,now):
        f=Future()
        body=dict(replay=action,ticket=token)
        body.update(dict(zoom=at) if action=='zoom' else dict(at=at,rate=0))
        view.replay.commands.put_nowait((f,body,owner,now))
        view.replay.tick(now)
        return f.result()
    command('start',500,10)
    assert view.replay.summary()['partners']==[dict(model='ITK',name='T2')]
    assert view.replay.partners[0].pose['x']==1
    assert view.replay.pose['x']==1 and view.replay.pose['hoist']==8.5
    assert original.GetVisibilityAttr().Get()=='invisible' and stage.GetPrimAtPath(RTG+'/RTGTool')
    assert stage.GetPrimAtPath(RTG+'/Selection')
    load=UsdGeom.Xform.Get(stage,RTG+'/Load40')
    assert load.ComputeVisibility()=='invisible'
    frustum=UsdGeom.Camera.Get(stage,CAMERA).GetCamera(0).frustum
    clip=frustum.ComputeViewMatrix()*frustum.ComputeProjectionMatrix()
    for x in (-8,8):
        for y in (-15,15):
            for z in (0,24):
                u,v,_=clip.Transform((1+x,3+y,z))
                assert -.9<u<.55 and -.36<v<.9,(u,v)
    initial=view.replay.rig.last
    command('sync',1750,11)
    assert load.ComputeVisibility()=='inherited' and load.GetLocalTransformation().ExtractTranslation()[2]==9.
    assert not view.replay.summary()['partners']
    assert view.replay.pose['x']==2 and view.replay.rig.last!=initial and view.replay.rig.last[2]
    command('stop',0,12)
    assert str(viewport.camera_path)==OVERVIEW and not stage.GetPrimAtPath(ROOT)
    assert original.GetVisibilityAttr().Get()=='inherited'
    truck=[dict(at=i*1000,x=2*i,y=11,heading=90,speed=7.2) for i in range(2)]
    token=view.replay.offer('T2','ITK',dict(id='B'),dict(points=truck,source='session'))
    command('start',500,14)
    assert view.replay.summary()['partners']==[dict(model='RTG',name='H210')]
    assert view.replay.partners[0].pose['hoist']==8.5
    def truck_screen_position():
        camera=UsdGeom.Camera.Get(stage,CAMERA).GetCamera(0).frustum
        clip=camera.ComputeViewMatrix()*camera.ComputeProjectionMatrix()
        return clip.Transform((1.,11.,1.4))
    original_position=truck_screen_position()
    command('zoom',9,14.5)
    zoomed=truck_screen_position()
    assert all(abs(zoomed[i]-original_position[i])<1e-6 for i in (0,1))
    assert abs(zoomed[2])<1 and view.replay.summary()['partners'][0]['name']=='H210'
    command('stop',0,15)
    assert not stage.GetPrimAtPath(ROOT) and not view.replay.partners
    view.close()
    assert not stage.GetRootLayer().dirty
    print('RTG CAD task replay, axes, missing samples and live restoration passed')


if __name__=='__main__':
    verify()
    verify_rtg()
