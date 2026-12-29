"""Run with Kit USD Python. No renderer, live Kit process or broker required."""
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from pxr import Gf, Sdf, Usd, UsdGeom

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'omniverse/scripts'), str(ROOT/'omniverse/extensions/smartport.agent_panel')]
from port_mqtt_layer import Layer, ROOT as MONITOR
from port_mqtt_view import CAMERA, MonitorView, OVERVIEW, view_frame
from smartport.agent_panel.viewport_navigation import ViewportNavigation


def verify():
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.Camera.Define(stage, OVERVIEW)
    yard = UsdGeom.Camera.Define(stage, '/World/Yard_1C46')
    pivot = Gf.Vec3d(500, 100, 5)
    yard.GetPrim().CreateAttribute('smartport:navigationCenter', Sdf.ValueTypeNames.Vector3d).Set(pivot)
    yard.AddTransformOp().Set(Gf.Matrix4d(1).SetLookAt(Gf.Vec3d(500, 20, 40), pivot,
                                                     Gf.Vec3d.ZAxis()).GetInverse())
    original = stage.GetRootLayer().ExportToString()
    viewport = SimpleNamespace(camera_path=str(yard.GetPath()))
    nav = ViewportNavigation()
    nav._context = lambda: (stage, viewport)
    layer = Layer(stage, cad=False)
    view = MonitorView(stage, viewport)
    for broker, label in [('tcp://localhost:31001', 'TCP 31001'),
                          ('ws://localhost:31002/mqtt', 'WS 31002'), ('', '')]:
        view.update([], 'subscribed', broker=broker)
        assert view.status()['transport'] == label
    row = dict(kind='rtg', model='RTG', name='H218', x=-170., y=53., yaw=328., length=12., good=True)
    key = 'rtg/H218'

    def frame(rows):
        layer.apply(rows)
        view.update(rows, 'subscribed')
        nav.tick()

    def eye():
        camera = stage.GetPrimAtPath(viewport.camera_path)
        return UsdGeom.XformCache().GetLocalToWorldTransform(camera).ExtractTranslation()

    # Only the application context is stubbed. The real USD layer creates
    # the device path, and both original camera controllers write their poses.
    omni = ModuleType('omni')
    omni.usd = ModuleType('omni.usd')
    omni.usd.get_context = lambda: SimpleNamespace(get_stage=lambda: stage)
    with patch.dict(sys.modules, {'omni': omni, 'omni.usd': omni.usd}):
        old = nav.execute({'orbit_x': 8})
        assert Gf.IsClose(Gf.Vec3d(*old['target_m']), pivot, 1e-6)
        frame([row])
        device, = stage.GetPrimAtPath(MONITOR).GetChildren()
        assert view.select(key)
        frame([row])
        before = eye()
        dragged = nav.execute({'orbit_x': 1})
        assert dragged['focus_path'] == str(device.GetPath()), dragged
        assert (eye()-before).GetLength() < 1., (before, eye())
        assert abs(dragged['target_m'][0]-row['x']) < .001
        assert abs(dragged['target_m'][1]-row['y']) < .001
        frame([row])
        assert view.focus == key
        zoomed = nav.execute({'zoom': 1})
        assert zoomed['focus_path'] == str(device.GetPath())
        assert zoomed['distance_m'] < dragged['distance_m']
        assert Gf.IsClose(Gf.Vec3d(*zoomed['target_m']), Gf.Vec3d(*dragged['target_m']), 1e-6)
        start = eye()
        moved = dict(row, x=row['x']+4, y=row['y']-2)
        frame([moved])
        assert view.focus == key
        assert Gf.IsClose(eye()-start, Gf.Vec3d(4, -2, 0), 1e-5), (start, eye())

        # A gap after a move must hold the *latest* pivot, even while the
        # live prim no longer exists and the user continues to orbit and pan.
        last = eye()
        for _ in range(3):
            frame([])
            assert view.status()['focus'] == key and not view.status()['devices']
            assert str(viewport.camera_path) == zoomed['camera_path']
            assert Gf.IsClose(eye(), last, 1e-5)
        assert not view.select(key)
        # A recreated navigation controller adopts the web camera even if
        # its target prim is still absent.
        nav = ViewportNavigation()
        nav._context = lambda: (stage, viewport)
        nav.execute({'zoom': -.5, 'pan_x': 12, 'orbit_x': 25})
        adjusted = eye()
        assert not Gf.IsClose(adjusted, last, 1e-5)
        frame([row])
        assert view.focus == key and Gf.IsClose(eye()-adjusted, Gf.Vec3d(-4, 2, 0), 1e-5)

        frame([])
        assert view.select('overview')
        frame([])
        frame([moved])
        assert not view.focus and str(viewport.camera_path) == OVERVIEW

        # The accepted selection can expire in the interval before the Kit
        # tick. The first drag still needs the crane's local center on return.
        assert view.select(key)
        frame([])
        assert view.focus == key and str(viewport.camera_path) == CAMERA
        assert Gf.IsClose(eye()-before, Gf.Vec3d(4, -2, 0), 1e-5)
        nav.execute({'zoom': -.5})
        adjusted = eye()
        frame([])
        frame([row])
        assert view.focus == key and Gf.IsClose(eye()-adjusted, Gf.Vec3d(-4, 2, 0), 1e-5)

        # Neither a new selection nor a manual camera change may be undone
        # when an earlier device reappears.
        other = dict(row, name='H240', x=row['x']+100)
        frame([other])
        assert view.select('rtg/H240')
        frame([other])
        frame([row, other])
        assert view.focus == 'rtg/H240' and str(viewport.camera_path) == CAMERA
        assert Gf.IsClose(eye()-before, Gf.Vec3d(100, 0, 0), 1e-5)
        frame([])
        frame([dict(other, x=other['x']+6)])
        assert view.focus == 'rtg/H240' and Gf.IsClose(eye()-before, Gf.Vec3d(106, 0, 0), 1e-5)
        frame([])
        viewport.camera_path = str(yard.GetPath())
        frame([row])
        frame([other])
        assert not view.focus and viewport.camera_path == str(yard.GetPath())
        qc = dict(kind='qc',model='QC',name='H102',x=10.,y=12.,yaw=-28.3983,length=12.,good=True,
                  railStation=107.8,info=dict(qcCommstatus=0))
        frame([qc])
        assert view.select('qc/H102',qc_top=True)
        frame([qc])
        detail = view.detail('qc/H102')
        assert detail['quay']['station']==107.8 and detail['quay']['online']
        left,top,right,bottom = detail['qcBounds']
        assert 0<left<right<.65 and .06<top<bottom<.65
        rotation = Gf.Rotation(Gf.Vec3d.ZAxis(),qc['yaw'])
        for mode in (None,'top','oblique'):
            if mode:
                assert view.select('qc/H102',device_view=mode)
                frame([qc])
            left,top,right,bottom = view.detail('qc/H102')['qcBounds']
            cam = UsdGeom.Camera.Get(stage,CAMERA).GetCamera(0)
            matrix = cam.frustum.ComputeViewMatrix()*cam.frustum.ComputeProjectionMatrix()
            # Actual points at the ends of the backreach, boom, mast and wheels.
            projected=[]
            for width,y,z in [(8.99,-36.53,44.63),(8.99,74.11,44.63),(3.38,13.37,65.36),
                              (10.75,14.4,1.03),(10.47,14.4,.06),(10.75,-14.4,1.03)]:
                for x in (-width,width):
                    corner = Gf.Vec3d(10.,12.,.105) + rotation.TransformDir(Gf.Vec3d(x,y,z))
                    u,v,w = matrix.Transform(corner)
                    projected.append((.5+.5*u,.5-.5*v))
            xs,ys=zip(*projected)
            margins=(min(xs)-left, right-max(xs), min(ys)-top, bottom-max(ys))
            assert min(margins)>0 and max(margins)<.015,(mode,margins)
        assert not view.select('qc/H102',ship_top=True)
        viewport.camera_path = str(yard.GetPath())
        frame([qc])
        assert 'qcBounds' not in view.detail('qc/H102')
        rtg=dict(row,slot='3406',info=dict(onlineState=1),railStation=32.)
        frame([rtg])
        assert view.select(key,rtg_top=True)
        frame([rtg])
        detail=view.detail(key)
        assert detail['rtg']['station']==32 and detail['rtg']['bay']==6
        x,y,right,bottom=detail['rtgBounds']
        assert 0<x<right<.65 and .07<y<bottom<.62
        assert not view.select(key,qc_top=True)
        nav.execute({'zoom':1})
        frame([rtg])
        assert 'rtgBounds' not in view.detail(key)
        view.close()
        layer.close()
    assert stage.GetRootLayer().ExportToString() == original
    # Held QC contact coordinates are sufficient to keep the same camera side.
    held = dict(state='held', display_z=20., contact_x=-20., contact_y=4.)
    qc = dict(model='QC', x=10., y=4., yaw=90., motion=held)
    live = dict(qc, motion=dict(held, state='live', trolley_m=30.))
    assert view_frame(qc, True) == view_frame(live, True)
    print('Verified monitor follow, gestures across expiry, camera handoff and held QC pose')


if __name__ == '__main__':
    verify()
