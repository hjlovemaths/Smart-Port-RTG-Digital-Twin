"""Offline USD camera, yard markers and selection checks on the Waisi stage."""
import math
from tempfile import TemporaryDirectory
from pathlib import Path
import sys
from types import SimpleNamespace

from pxr import Gf, Usd, UsdGeom, UsdShade

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/name) for name in ('omniverse/scripts','services','blender','omniverse/extensions/smartport.agent_panel')]
from port_mqtt_stacks import YARD_OUTLINES, YardStacks
from port_mqtt_view import MonitorView, OVERVIEW, YARD_CAMERA, BAY_CAMERA
from port_mqtt_layer import YardCatalog
from port_mqtt_readonly import write_yard
from port_hdt import yard_lookup
from port_yard_signs import CYCLE, ICONS, anchors, linear, PALETTE
from smartport.agent_panel.viewport_navigation import ViewportNavigation


def verify():
    stage=Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    viewport=SimpleNamespace(camera_path=OVERVIEW,resolution=(1920,1080),time=Usd.TimeCode.Default())
    view=MonitorView(stage,viewport)
    view.stacks=stacks=YardStacks(stage)
    rect=(.01,.1,.9,.48)
    def camera():
        return UsdGeom.Camera.Get(stage,viewport.camera_path).GetCamera(0)
    def ndc():
        f=camera().frustum
        return f.ComputeViewMatrix()*f.ComputeProjectionMatrix()
    def frame(key,mode,targets=()):
        view.yard_frame=key,rect,mode,frozenset(targets)
        view.update_bay_view()
        assert viewport.camera_path==YARD_CAMERA
    def inside(points):
        matrix=ndc()
        for point in points:
            u,v,w=matrix.Transform(point)
            assert rect[0]<=.5+.5*u<=rect[0]+rect[2] and abs(w)<1, (point,u,v)
            assert rect[1]<=.5-.5*v<=rect[1]+rect[3], (point,u,v)
    # Mirrored rows must not reverse the left/right order of the plan.
    for key in ('1C','1D','29','30'):
        yard=stacks.yards[key]
        frame(key,'oblique')
        c=camera()
        assert c.projection==Gf.Camera.Perspective
        direction=c.frustum.ComputeViewDirection()
        assert -.15<direction[2]<-.10 and c.frustum.position[2]>8.
        for bay in (10, 22, 6):
            view.highlight=(None,key+str(bay).zfill(2),1.e12,rect,'oblique')
            view.update_bay_view()
            assert viewport.camera_path==BAY_CAMERA and yard.focus_bay==bay
            inside(yard.bay_envelope(yard.bay_boxes(bay)))
            assert Gf.IsClose(direction,camera().frustum.ComputeViewDirection(),.0001)
            edges=yard.bay_envelope(yard.bay_boxes(bay))
            center=sum(edges,Gf.Vec3d())/len(edges) if edges else (yard.at(bay,1)+yard.at(bay,6))*.5+Gf.Vec3d(0,0,2)
            x,y,_=ndc().Transform(center)
            assert abs(.5+.5*x-rect[0]-rect[2]/2)<.0001
            assert abs(.5-.5*y-rect[1]-rect[3]/2)<.0001
            assert ndc().Transform(yard.at(bay-1,3))[0]<ndc().Transform(yard.at(bay+1,3))[0]
        view.highlight=None
        view.update_bay_view()
        frame(key,'top')
        assert camera().projection==Gf.Camera.Orthographic
        for p in yard.perimeter():
            assert Gf.IsClose(ndc().Transform(p)[:2],ndc().Transform(p+Gf.Vec3d(0,0,23.))[:2],.00001)
        inside(yard.perimeter())
    masks=(('1C',16),('1D',18),('25',255),('1B',126),('N9',8))
    names=[key for key,_ in masks]
    view.yard_lights=({},frozenset(names),'',1.e12,0,masks)
    number=stage.GetPrimAtPath('/World/Yard_1B_YardCode')
    panel=stage.GetPrimAtPath('/World/Yard_1B_YardCodePanel')
    original=[UsdGeom.Xformable(p).GetLocalTransformation() for p in (number,panel)]
    for mode in ('oblique','top'):
        frame(None,mode,names)
        c=camera()
        down=-c.frustum.ComputeViewDirection()[2]
        assert (.5<down<.85 if mode=='oblique' else down>.99999)
        for k in names:
            yard=stacks.yards[k]
            inside([p+Gf.Vec3d(0,0,z) for p in yard.perimeter() for z in (0.,22.)])
        signs=stacks.signs
        stacks.pulse.next_tick=0
        stacks.animate_yard_marks(YARD_CAMERA,1.)
        assert len(signs.positions.Get())==2*sum(mask.bit_count() for _,mask in masks)
        positions=signs.positions.Get()
        moved=[UsdGeom.Xformable(p).GetLocalTransformation() for p in (number,panel)]
        assert moved[0]==moved[1] and moved!=original
        assert set(p.name for p in signs.inst.GetPrototypesRel().GetTargets())==set(ICONS)
        radii=[]
        for path in signs.inst.GetPrototypesRel().GetTargets():
            assert {p.GetName() for p in stage.GetPrimAtPath(path).GetChildren()}=={'Icon','Glow'}
            glow=UsdShade.Shader.Get(stage,path.AppendPath('Glow/Paint/Surface'))
            assert 0<glow.GetInput('opacity').Get()<.3
            assert min(UsdShade.Shader.Get(stage,path.AppendPath('Icon/Paint/Surface')).GetInput('emissiveColor').Get())>0.
            radii.append(max(p.GetLength() for p in UsdGeom.Mesh.Get(stage,path.AppendChild('Glow')).GetPointsAttr().Get()))
        items=iter(zip(positions,signs.inst.GetScalesAttr().Get(),signs.inst.GetProtoIndicesAttr().Get()))
        for key,mask in masks:
            yard=stacks.yards[key]
            middle=(yard.lanes[3]+yard.lanes[4])*.5
            for end in anchors(yard):
                group=[next(items) for _ in range(mask.bit_count())]
                centroid=sum((Gf.Vec3d(p) for p,_,_ in group),Gf.Vec3d())/len(group)
                assert Gf.IsClose(centroid,end,.001)
                assert abs(yard.inverse.Transform(centroid)[0]-middle)<.001
                last=None
                for p,scale,index in group:
                    x,y,z=yard.inverse.Transform(Gf.Vec3d(p))
                    gap=max(min(yard.bays.values())-y,y-max(yard.bays.values()))-4.
                    radius=radii[index]*scale[0]
                    assert radius<2.05 and gap-radius>.41 and radius<z<5.3
                    assert gap+radius<(2.98 if key=='N9' else 4.65)
                    assert abs(x-middle)+radius<abs(yard.lanes[3]-yard.lanes[4])
                    if last is not None:
                        direction=Gf.Vec3d(p-last)
                        assert direction.GetLength()>2*radius
                        assert abs(Gf.Dot(direction,c.frustum.ComputeViewDirection()))<.001
                    last=p
        for quat in signs.rotations.Get():
            normal=Gf.Quatd(quat).Transform(Gf.Vec3d.ZAxis())
            assert Gf.Dot(normal,c.frustum.ComputeViewDirection())<-.999
        inside([Gf.Vec3d(p) for p in signs.positions.Get()])
    mesh=UsdGeom.BasisCurves.Get(stage,YARD_OUTLINES+'/Areas')
    geometry=mesh.GetPointsAttr().Get()
    glow=UsdShade.Shader.Get(stage,YARD_OUTLINES+'/Areas/Light/Surface').GetInput('emissiveColor')
    stacks.pulse.next_tick=0
    samples=[]
    icon_samples=[]
    for at in (0.,CYCLE/4,CYCLE/2,CYCLE):
        stacks.animate_yard_marks(YARD_CAMERA,at)
        samples.append(glow.Get().GetLength())
        intensities=[]
        for index,name in enumerate(ICONS):
            rgb=linear(PALETTE[index])
            material=UsdShade.Shader.Get(stage,YARD_OUTLINES+'/Signs/'+name+'/Icon/Paint/Surface')
            light=material.GetInput('emissiveColor').Get()
            assert Gf.IsClose(light.GetNormalized(),rgb.GetNormalized(),.0001)
            intensities.append(light.GetLength())
        icon_samples.append(intensities)
        assert mesh.GetPointsAttr().Get()==geometry and stacks.signs is signs
    assert 0<samples[0]<samples[1]<samples[2] and samples[0]==samples[3]
    assert all(0<a<b<c and a==d for a,b,c,d in zip(*icon_samples))
    view.yard_lights=None
    view.update_bay_view()
    assert not stage.GetPrimAtPath(YARD_OUTLINES)
    assert [UsdGeom.Xformable(p).GetLocalTransformation() for p in (number,panel)]==original

    # Run the production handoff with anonymous stock. The query returns
    # the slot that the real camera must put at the centre of the free area.
    with TemporaryDirectory() as folder:
        catalog=YardCatalog(Path(folder),stacks)
        plates={}
        try:
            record=dict(block='1C',bay='046',row=2,level=3,containerSize='40',
                        containerNo='TEST1234567',containerOwnerCode='ABC')
            write_yard(Path(folder),'1C',100,[record],b'test',plates)
            catalog.update({'1C':dict(updated=100,count=1)})
            view.yards,view.layouts=catalog.summary,catalog.layouts
            for params in [dict(owner='abc'),dict(box='TEST1234567')]:
                found=yard_lookup(view,params)
                assert found['rows']==[dict(slot='1C4623',box='TEST1234567')]
                view.highlight=(None,found['rows'][0]['slot'],1e12,rect,True)
                view.update_bay_view()
                assert viewport.camera_path==BAY_CAMERA
                box=stacks.yards['1C'].boxes[4623]
                assert stacks.outlined is box
                x,y,_=ndc().Transform(Gf.Vec3d(box.x,box.y,box.top))
                assert abs(.5+.5*x-rect[0]-rect[2]/2)<1e-5 and abs(.5-.5*y-rect[1]-rect[3]/2)<1e-5
            if sys.platform!='win32':
                plates['1C'].unlink()
            write_yard(Path(folder),'1C',101,[],b'test',plates)
            catalog.update({'1C':dict(updated=101,count=0)})
            view.yards=catalog.summary
            assert not yard_lookup(view,dict(owner='ABC'))['rows']
            view.highlight=None
            view.update_bay_view()
        finally:
            for memory in plates.values():
                if sys.platform!='win32': memory.unlink()
                memory.close()

    nav=ViewportNavigation()
    nav._context=lambda:(stage,viewport)
    # A task opens the perspective bay camera. The first drag must transfer
    # only camera control, including when no row filter is active.
    yard=stacks.yards['34']
    # Six rows from a tall stack, including the bottom two outside rows.
    sample=[dict(bay='05',row=str(r),level=str(t),containerSize='20',id=f'{r}_{t}')
            for r in range(1,7) for t in range(1,7)]
    assert stacks.sync('34',sample)==36
    view.highlight=(None,'3405',1e12,rect,'oblique')
    view.update_bay_view()
    framed=ndc()
    inside(yard.bay_envelope(yard.bay_boxes(5)))
    for slot in ('340516','340561','340523'):
        view.highlight=(None,slot,1e12,None,False)
        view.update_bay_view()
        assert viewport.camera_path==BAY_CAMERA and ndc()==framed
        assert stacks.outlined is yard.boxes[int(slot[2:])]
    view.highlight=(None,slot,1e12,rect,'obliqueBox')
    view.update_bay_view()
    assert ndc()!=framed
    inside(yard.bay_envelope([stacks.outlined]))
    view.highlight=(None,'3405',1e12,rect,'oblique')
    view.update_bay_view()
    assert ndc()==framed
    view.highlight=None
    view.update_bay_view()
    yard=stacks.yards['35']
    box=next(b for b in yard.boxes.values() if b.slot not in yard.hidden)
    for angle in (False,'oblique'):
        view.highlight=(None,'35'+str(box.slot).zfill(4),1e12,rect,angle)
        view.update_bay_view()
        wires=yard.cutaway.copy()
        original=camera().transform
        nav.execute({})
        assert Gf.IsClose(camera().transform,original,.0001)
        for gesture in ({'orbit_x':15,'orbit_y':5},{'pan_x':4},{'zoom':1}):
            nav.execute(gesture)
            adjusted=camera().transform
            view.update_bay_view()
            assert str(viewport.camera_path)=='/World/SmartPortWebCamera'
            assert camera().transform==adjusted and stacks.outlined is box
            assert yard.cutaway==wires and len(wires)==6
        view.highlight=None
        view.update_bay_view()
        assert not stacks.outlined and not yard.cutaway
    frame('1C','top')
    oldSpan=camera().frustum.GetWindow().GetSize()[0]
    prior=ndc()
    nav.execute({})
    assert Gf.IsClose(ndc(),prior,.0001) or all(
        math.dist(ndc().Transform(p)[:2],prior.Transform(p)[:2])<.0001 for p in stacks.yards['1C'].perimeter())
    for zoom in (1.,0.,-.5):
        result=nav.execute({'orbit_x':30,'orbit_y':-120,'zoom':zoom})
        assert result['pitch_deg']==90 and camera().projection==Gf.Camera.Orthographic
        assert camera().frustum.ComputeViewDirection()[2]<-.999999
    assert camera().frustum.GetWindow().GetSize()[0]<oldSpan
    assert nav.execute({'view_mode':'perspective'})['pitch_deg']==36
    assert nav.execute({'orbit_y':10})['pitch_deg']>36 and camera().projection==Gf.Camera.Perspective
    assert nav.execute({'view_mode':'top'})['pitch_deg']==90

    rows=[dict(name='D'+str(i),kind=k,model=m,info={},x=20.,y=10.,yaw=32.,length=15.,good=True)
          for i,(k,m) in enumerate([('vehicle','ITK'),('vehicle','OTK'),('vehicle','AIV'),('qc','QC'),('rtg','RTG'),('rtg','ECH')])]
    view.worker_layer=SimpleNamespace(camera_row=lambda key,now:dict(
        path='/World/Sample',kind='worker',model='WORKER',x=10.,y=20.,yaw=0.))
    view.update(rows,'subscribed')
    for mode in ('oblique','top','oblique'):
        for key in [*view.rows,'worker/1','overview']:
            assert view.select(key,device_view=mode)
            view.tick()
            c=camera()
            down=-c.frustum.ComputeViewDirection()[2]
            assert (down==1 if mode=='top' else .01<down<.99),(key,mode,down)
            if key.startswith('vehicle/'):
                l,t,r,b=view.detail(key)['truckBounds']
                assert 0<l<r<.97 and .05<t<b<.72,(key,mode,l,t,r,b)
                x,y,z=ndc().Transform(Gf.Vec3d(20.,10.,1.5))
                assert l<.5+.5*x<r and t<.5-.5*y<b
    view.close()
    stacks.close()
    assert not stage.GetRootLayer().dirty and not stage.GetPrimAtPath(YARD_OUTLINES)
    print('Verified yard framing, stock lookup to camera, 8 signs, light pulse, plan lock and device selection.')


if __name__=='__main__':
    verify()
