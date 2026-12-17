"""Browser selection, vehicle tracking and dispatch isolation on a small USD stage."""

from pathlib import Path
from types import SimpleNamespace as NS
import sys

import pytest

pytest.importorskip("pxr.Usd")
from pxr import Gf, Usd, UsdGeom

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/extensions/smartport.agent_panel'))
from smartport.agent_panel.aiv_view import aiv_request, hit_aiv
from smartport.agent_panel.viewport_navigation import ViewportNavigation


@pytest.fixture
def view():
    stage = Usd.Stage.CreateInMemory()
    camera = UsdGeom.Camera.Define(stage, '/World/Overview')
    camera.AddTransformOp().Set(Gf.Matrix4d(1).SetTranslate(Gf.Vec3d(0., 0., 90.)))
    path = '/World/Trucks/AIV08'
    pose = UsdGeom.Xform.Define(stage, path).AddTranslateOp()
    pose.Set(Gf.Vec3d(120., 20., 0.))
    scene = NS(paths={'AIV08': path, 'AIV09': '/World/Trucks/AIV09'},
               trucks=NS(deck=lambda k: Gf.Vec3d(120., 20., 2.076)))
    ground = NS(state=lambda: dict(vehicle='AIV08', layers=['granted','plan'], timers=True))
    registry = {'AIV08': dict(vehicle_type='aiv'), 'AIV09': dict(vehicle_type='internal_truck')}
    runtime = NS(protocol_jobs=True, closed=False, setup=None, scene=scene, stage=stage,
                 fleet=NS(registry_devices=registry), inspector_error='', speed=20., paused=False, aiv_only=True,
                 inspector=NS(snapshot=lambda **kwargs: kwargs), ground_display=lambda: ground,
                 local_dispatch=NS(run_id='current'), campaign=NS(status='running'),
                 external=NS(snapshot=lambda: {'job_batch': {'run_id': 'current'}}))
    vp = NS(camera_path=str(camera.GetPath()), time=Usd.TimeCode.Default())
    nav = ViewportNavigation()

    def send(op='', key='AIV08', **kwargs):
        return aiv_request(runtime, vp, nav, None, 'aiv-control' if op else 'aiv-view',
                           dict(vehicle=key, action=op, **kwargs))

    return runtime, nav, pose, send


def test_camera_tracks_the_deck_and_release_freezes_world_anchor(view):
    runtime, nav, pose, send = view
    root = runtime.scene.paths['AIV08']
    assert hit_aiv(runtime, root + '/Body/Paint') == hit_aiv(runtime, root + '/ProtocolLoad/Box') == 'AIV08'
    assert not hit_aiv(runtime, root + '0/Body')
    assert not hit_aiv(runtime, runtime.scene.paths['AIV09'])
    send('follow')
    frame = send(layers='plan,granted')
    assert frame['following'] == 'AIV08' and frame['layers'] == ['granted', 'plan']
    assert frame['run_id'] == 'current' and 'matrix' not in frame
    frustum = UsdGeom.Camera.Get(runtime.stage, nav.viewport.camera_path).GetCamera().frustum
    matrix = frustum.ComputeViewMatrix() * frustum.ComputeProjectionMatrix()
    assert Gf.IsClose(matrix.Transform(Gf.Vec3d(120., 20., 2.076))[0], 0., 1.e-5)
    pose.Set(Gf.Vec3d(130., 22., 0.))
    nav._write()
    assert tuple(nav.last_anchor) == (130., 22., 2.076)
    send('release')
    pose.Set(Gf.Vec3d(155., 25., 0.))
    assert not send()['following']
    assert tuple(nav._anchor(runtime.stage)) == (130., 22., 2.076)


def test_reject_other_vehicles_unknown_layers_and_stale_replans(view):
    _, _, _, send = view
    with pytest.raises(ValueError, match='轮次'):
        send('replan', run_id='old')
    with pytest.raises(ValueError, match='图层'):
        send(layers='arbitrary')
    with pytest.raises(ValueError, match='不在本次调度'):
        send('follow', key='AIV09')
    with pytest.raises(ValueError):
        send('follow', key='')
