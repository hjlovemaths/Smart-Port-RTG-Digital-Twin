"""Validate route markings, camera and cleanup on an in-memory stage."""
import sys
from pathlib import Path
from types import SimpleNamespace
import time
from pxr import Gf,Usd,UsdGeom,UsdShade

sys.path.insert(0,str(Path('omniverse/scripts').resolve()))
from port_mqtt_view import MonitorView,OVERVIEW
from port_hdt_eta_scene import ROOT
from waisi_aiv_ribbons import BAND_WIDTH, EDGE_WIDTH, MATERIALS


def verify():
    stage=Usd.Stage.CreateInMemory()
    UsdGeom.Camera.Define(stage,OVERVIEW)
    original=stage.GetRootLayer().ExportToString()
    view=MonitorView(stage,SimpleNamespace(camera_path=OVERVIEW))
    key='vehicle/H323'
    row=dict(kind='vehicle',name='H323',model='ITK',x=10.,y=0.,yaw=0.,good=True,info={})
    view.update([row],'subscribed')
    assert view.select(key)
    view.tick()
    pose=view.transform.Get()
    owner={}
    overlay=view.arrival
    points=[(0.,0.,0.,None),(100.,0.,100.,'A'),(100.,30.,130.,'B')]
    cache={key:(time.monotonic()+15,dict(id='123'),points,0)}
    try:
        overlay.select('show',key,'bad',owner,cache)
        raise AssertionError('wrong task')
    except ValueError:
        pass
    overlay.select('show',key,'123',owner,cache)
    overlay.tick()
    view.tick()
    assert view.transform.Get()!=pose and overlay.active==key
    camera=UsdGeom.Camera.Get(stage,view.viewport.camera_path).GetCamera(0)
    matrix=camera.frustum.ComputeViewMatrix()*camera.frustum.ComputeProjectionMatrix()
    for x in (-7.6,7.6):
        for y in (-1.3,1.3):
            u,v,z=matrix.Transform(Gf.Vec3d(row['x']+x,y,0.))
            assert .1<.5+.5*u<.72 and .12<.5-.5*v<.62 and abs(z)<1
    assert stage.GetPrimAtPath(ROOT+'/Target/Pin') and stage.GetPrimAtPath(ROOT+'/Here/Ring')
    assert not stage.GetPrimAtPath(ROOT+'/Arrows')
    def check_band(start):
        for style,half in [('plan',BAND_WIDTH/2),('plan_edge',BAND_WIDTH/2+EDGE_WIDTH)]:
            mesh=UsdGeom.Mesh.Get(stage,ROOT+'/Route/'+style)
            assert mesh.ComputeVisibility()==UsdGeom.Tokens.inherited
            pts=mesh.GetPointsAttr().Get()
            assert min(p[0] for p in pts)==start
            assert abs(max(abs(y) for x,y,z in pts if x==start)-half)<.0001
            assert all(.082<z<.115 for x,y,z in pts)
            assert max(p[1] for p in pts)==30
            assert sum(mesh.GetFaceVertexCountsAttr().Get())==len(mesh.GetFaceVertexIndicesAttr().Get())
            mat=UsdShade.MaterialBindingAPI(mesh.GetPrim()).ComputeBoundMaterial()[0]
            shader=UsdShade.Shader.Get(stage,mat.GetPath().AppendChild('Surface'))
            color,alpha=MATERIALS[style]
            assert shader.GetInput('diffuseColor').Get()==Gf.Vec3f(*color)
            assert shader.GetInput('emissiveColor').Get()==Gf.Vec3f(0)
            assert abs(shader.GetInput('opacity').Get()-alpha)<.0001
    check_band(10)
    overlay.select('stop',key,'123',{},cache)
    row['x']=50.
    overlay.next_update=0.
    overlay.tick()
    check_band(50)
    row.update(x=100.,y=30.,yaw=90.)
    overlay.next_update=0.
    overlay.tick()
    for style in ('plan','plan_edge'):
        assert UsdGeom.Mesh.Get(stage,ROOT+'/Route/'+style).ComputeVisibility()==UsdGeom.Tokens.invisible
    overlay.select('stop',key,'123',owner,cache)
    overlay.tick()
    assert not stage.GetPrimAtPath(ROOT)
    overlay.select('show',key,'123',owner,cache)
    overlay.tick()
    row['info']['taskId']='next'
    overlay.tick()
    assert not stage.GetPrimAtPath(ROOT)
    view.close()
    assert stage.GetRootLayer().ExportToString()==original
    print('ETA plan validation, live route progress, camera and session cleanup passed')


if __name__=='__main__':
    verify()
