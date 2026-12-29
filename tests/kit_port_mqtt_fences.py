"""Run in Kit Python. No broker, live credentials or renderer required."""
from pathlib import Path
import json
import sys
from types import SimpleNamespace

from pxr import Gf, Usd, UsdGeom, UsdShade

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'omniverse/scripts'))
from port_mqtt_fences import BOTTOM, TOP, RAIL_HEIGHT, FenceLayer, PERIOD, TEXTURE, geometry


def verify_port_projection():
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
    from services.port_mqtt_readonly import xy
    from services.port_fences import normalize
    from port_mqtt_view import MonitorView

    now=1767196800
    wkt='POLYGON ((121.6457 31.3348,121.6460 31.3348,121.6460 31.3349,121.6457 31.3349,121.6457 31.3348))'
    sample=normalize([dict(wkt=wkt,EfenceNo='PRIVATE',startTime=now,endTime=now+60)],xy,now)
    snapshot=json.loads(json.dumps(dict(updated=now,fences=sample)))
    stage=Usd.Stage.Open(str(Path(__file__).resolve().parents[1]/'omniverse/scenes/waisi.usda'))
    monitor=MonitorView(stage,SimpleNamespace(camera_path='/World/Port_Overview'))
    layer=FenceLayer(stage,'/World/ProductionMonitor')
    layer.tick(snapshot,now,monitor.show_fences)
    monitor.fences=layer.summary
    info=monitor.status()['fences']
    assert info==dict(state='ok',updated=now,total=1,rejected=0,active=1,enabled=True)
    points=stage.GetPrimAtPath(layer.root+'/Curtain').GetAttribute('points').Get()
    assert tuple(points[0])[:2]==(0.,0.) and 28<points[1][0]<29 and 11<points[5][1]<12
    assert not stage.GetRootLayer().dirty
    layer.suspend()
    monitor.close()
    print('Waisi stage read-only: WGS84 feed -> ENU metres -> shared viewport -> counts only')


def verify():
    stage=Usd.Stage.CreateInMemory()
    before=stage.GetRootLayer().ExportToString()
    layer=FenceLayer(stage,'/World/ProductionMonitor')
    site=[[0,0],[30,0],[30,10],[0,10]]
    assert geometry([site])==geometry([[site[0],*site[:0:-1]]])
    data=dict(updated=100.,total=3,state='ok',rejected=1,items=[
        dict(start=101,end=108,rings=[site]),
        dict(start=105,end=1000,rings=[[[80,-10],[100,0],[81,50]]])])
    def update(now,enabled=True):
        layer.tick(dict(updated=now,fences=data),now,enabled)
        return layer.summary['active']
    def curtain():
        return stage.GetPrimAtPath(layer.root+'/Curtain')
    def uv():
        return curtain().GetAttribute('primvars:st').Get()

    assert update(100)==0 and not curtain()
    assert update(101)==1 and curtain()
    prim=curtain()
    points=prim.GetAttribute('points').Get()
    assert len(points)==16 and points[1][0]==30
    assert prim.GetAttribute('doubleSided').Get()
    def rails(edges):
        for name,base in [('Foot',BOTTOM),('Top',TOP-RAIL_HEIGHT)]:
            rail=UsdGeom.Mesh.Get(stage,layer.root+'/'+name)
            pts=rail.GetPointsAttr().Get()
            assert len(pts)==edges*24
            assert abs(min(p[2] for p in pts)-base)<.0001
            assert abs(max(p[2] for p in pts)-base-RAIL_HEIGHT)<.0001
            assert UsdGeom.Mesh.ValidateTopology(rail.GetFaceVertexIndicesAttr().Get(),
                                                  rail.GetFaceVertexCountsAttr().Get(),len(pts))[0]
            material,_=UsdShade.MaterialBindingAPI(rail).ComputeBoundMaterial()
            r,g,b=material.ComputeSurfaceSource()[0].GetInput('emissiveColor').Get()
            assert r>3 and max(g,b)<.05
            assert rail.GetPrim().GetAttribute('primvars:doNotCastShadows').Get()
    rails(4)
    material,_=UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()
    shader=material.ComputeSurfaceSource()[0]
    image=shader.GetInput('emissiveColor').GetConnectedSource()[0]
    assert shader.GetInput('diffuseColor').GetConnectedSource()[0].GetPath()==image.GetPath()
    assert image.GetInput('wrapS').Get()=='repeat'
    assert shader.GetInput('opacity').GetConnectedSource()[1]=='a'
    assert Path(image.GetInput('file').Get().resolvedPath)==TEXTURE and TEXTURE.is_file()
    initial=uv()
    assert abs(initial[-2][0]-initial[0][0]-10)<.001
    update(101+PERIOD/4)
    assert abs(uv()[0][0]-initial[0][0]-.25)<.001
    assert prim==curtain() and points==prim.GetAttribute('points').Get()
    with Usd.EditContext(stage,stage.GetSessionLayer()):
        camera=UsdGeom.Camera.Define(stage,'/World/Observer')
        eye=camera.AddTranslateOp()
        for i,y in enumerate((-5,5,-5)):
            eye.Set(Gf.Vec3d(15,y,2))
            now=103.1+i*.2
            layer.tick(dict(updated=now,fences=data),now,camera_path=camera.GetPath())
            assert (uv()[1][0]>uv()[0][0])==(y<0)
            assert uv()[9][0]<uv()[8][0]
            rails(4)
        stage.RemovePrim(camera.GetPath())
    data['updated']=104
    update(104)
    assert prim==curtain() and not prim.GetAttribute('primvars:st').GetTimeSamples()
    assert update(105)==2 and len(uv())==28
    rails(7)
    assert update(108)==2 and update(108.1)==1 and len(uv())==12
    assert update(109,False)==1 and not stage.GetPrimAtPath(layer.root)
    assert update(110)==1 and curtain()
    layer.suspend()
    assert not curtain() and layer.summary is None
    assert update(111)==1 and curtain()
    data['state']='error'
    assert update(120)==1 and layer.summary['state']=='error'
    assert update(194)==0 and not curtain() and layer.summary['state']=='stale'
    data.update(state='ok',updated=200.)
    assert update(200)==1 and curtain()
    layer.tick(dict(updated=200.,fences=data),209.)
    assert not curtain()
    assert update(210)==1 and curtain()
    data.update(updated=211.,items=[],total=0,rejected=0)
    assert update(211)==0 and not curtain()
    layer.tick({},212.)
    assert layer.summary is None and stage.GetRootLayer().ExportToString()==before
    print('Kit fence visibility, wrap, UV animation, IECS timing, replay isolation and session cleanup passed')


if __name__=='__main__':
    verify()
    verify_port_projection()
