"""Camera calibration and ownership checks without a GPU or a running Kit."""

from pathlib import Path
import sys
import json
from types import SimpleNamespace

import pytest

pytest.importorskip('pxr')
from pxr import Gf, Usd, UsdGeom

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'omniverse/scripts'))

from sim2real_yard_cloud import CAD_MM
from sim2real_yard_view import ASPECT, YardView, camera_pose, overview
from sim2real_yard_data import catalog, scan


@pytest.fixture(scope='module')
def stage():
    return Usd.Stage.Open(str(ROOT / 'omniverse/scenes/waisi.usda'))


def test_yard_mounts_match_the_original_solidworks_body_origins():
    source = Usd.Stage.Open(str(ROOT / 'omniverse/assets/rtg/Waigaoqiao_RTG_CAD_mm.usdc'))
    root = source.GetDefaultPrim()
    config = root.GetChild(root.GetName()).GetChild('tn__aaa0ab9')
    parts = {p.GetDisplayName().split('-')[0]: p for p in config.GetChildren()}
    xforms = UsdGeom.XformCache()
    for name, xyz in CAD_MM.items():
        camera = name.startswith('C')
        assembly = parts[name + ('相机' if camera else '雷达')]
        prefix = 'DS-2CD7A87EWDV3-XZS(' if camera else 'Livox HAP(TX)'
        body = next(p for p in Usd.PrimRange(assembly, Usd.TraverseInstanceProxies())
                    if p.GetDisplayName().startswith(prefix))
        transform = xforms.GetLocalToWorldTransform(body)
        assert tuple(transform.ExtractTranslation()) == pytest.approx(xyz, abs=.001)
        assert tuple(transform.TransformDir(Gf.Vec3d.ZAxis())) == pytest.approx((0., -1., 0.), abs=.001)


def test_projected_pins_and_downward_camera_poses(stage):
    devices = catalog(stage)
    view, focal = overview(devices)
    for item in devices:
        x, y, z = view.Transform(Gf.Vec3d(*item['position']) + Gf.Vec3d(0, 0, 20))
        assert 0 < item['u'] < 1 and 0 < item['v'] < 1
        assert item['u'] == pytest.approx(.5 - x / z * focal / 36)
        assert item['v'] == pytest.approx(.5 + y / z * focal * ASPECT / 36)
    data = scan(stage, 'RTG_220')
    model = stage.GetPrimAtPath('/World/SurveyYardRTGs/RTG_4C/Operating/Trolley')
    world = UsdGeom.XformCache().GetLocalToWorldTransform(model)
    # Lens face lies 80 mm below the body datum.
    for camera, expected in [('rear', (4.76634, 1.67997, 17.5645)),
                             ('front', (-1.68066, -2.26503, 19.6145))]:
        pose = camera_pose(data, camera)[0].GetInverse()
        local = world.GetInverse().Transform(pose.ExtractTranslation())
        assert tuple(local) == pytest.approx(expected, abs=.0003)
        assert pose.TransformDir(Gf.Vec3d.ZAxis()) == Gf.Vec3d.ZAxis()


def test_yard_view_borrows_port_context_and_only_removes_its_camera(stage, monkeypatch):
    context = SimpleNamespace(get_stage=lambda: stage, get_attached_hydra_engine_names=lambda: ['rtx'])
    usd = SimpleNamespace(get_context=lambda: context)
    timeline = SimpleNamespace()
    monkeypatch.setitem(sys.modules, 'omni', SimpleNamespace(usd=usd, timeline=timeline))
    monkeypatch.setitem(sys.modules, 'omni.usd', usd)
    monkeypatch.setitem(sys.modules, 'omni.timeline', timeline)
    target = stage.GetEditTarget().GetLayer()
    session = stage.GetSessionLayer()
    layers = list(session.subLayerPaths)
    camera = YardView(stage)
    path = camera._lens.GetPath()
    try:
        assert camera.stage == stage and camera._context == context
        assert camera.sample('', 'overview')['devices']
        sample = camera.sample('RTG_220', 'front')
        assert sample['scan']['id'] == 'RTG_220'
        assert sample['cameras']['C2'] == pytest.approx(list(camera._pose.Get().ExtractTranslation()))
        assert sample['cameras']['C1'][2] == pytest.approx(sample['cameras']['C2'][2] - 2.05)
        assert camera.sample('RTG_23', 'rear')['cloud']['points']
        snapshot = camera.sample('RTG_220', 'follow', 'height')
        assert snapshot['height']['measured'] > 0
        demo = camera.sample('RTG_220', 'follow', 'challenge')
        assert demo['height']['alarms'] and demo['height']['stop']
        assert camera.sample('RTG_220', 'follow')['scan'] == snapshot['scan']
        corners = camera.sample('RTG_220', 'follow', 'corners')
        assert corners['cornerFocus'].startswith(str(corners['scan']['bay']) + '/')
        focus = next(r for r in corners['corners'] if f"{r['bay']}/{r['row']}" == corners['cornerFocus'])
        assert focus['status'] == 'ok'
        view = camera._pose.Get().GetInverse()
        axis = Gf.Vec3d(*corners['scan']['axis'], 0)
        assert tuple(view.TransformDir(axis)) == pytest.approx((1., 0., 0.))
        assert tuple(view.Transform(Gf.Vec3d(*focus['center']))) == pytest.approx((0, 0, -4), abs=.005)
        assert camera.sample('RTG_220', 'follow', 'corners', '15/5')['cornerFocus'] == '15/5'
        assert camera.sample('RTG_220', 'follow', 'corners', '111/9')['cornerFocus'] == corners['cornerFocus']
        json.dumps([snapshot, demo, corners], allow_nan=False)
        with Usd.EditContext(stage, session):
            stage.OverridePrim(path).SetDisplayName('Render override')
    finally:
        camera.close()
    assert not stage.GetPrimAtPath(path)
    assert list(session.subLayerPaths) == layers
    assert stage.GetEditTarget().GetLayer() == target
    assert stage.GetPrimAtPath('/World/Port_Overview')
