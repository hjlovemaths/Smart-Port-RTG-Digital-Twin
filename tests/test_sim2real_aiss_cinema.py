"""Exercise camera placement and lens handoff with the real private USD, without Kit."""

from pathlib import Path
import sys

import pytest

pytest.importorskip('pxr.Usd')
pytest.importorskip('PIL.Image')
np = pytest.importorskip('numpy')
from pxr import Gf, Usd, UsdGeom

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))
from sim2real_airs_view import _CameraFeed
from sim2real_aiss_view import AissView
from sim2real_cinema import CameraTour, ORBIT_END, ORBIT_START, PATH
from sim2real_cinema_checks import assert_mesh_clear, assert_tour_visible, stack_bounds
from sim2real_stage_motion import ROOT, RIG, rope_ends
from rtg_product_catalog import DEVICES
from rtg_product_model import camera_model


def _without_renderer(self, owner=None, index=0):
    self._captures = []
    self.frames = 0
    self._index = index
    self._shared_stage = owner.stage if owner else None
    self._open_scene()


@pytest.fixture
def view(monkeypatch):
    monkeypatch.setattr(_CameraFeed, '__init__', _without_renderer)
    monkeypatch.setattr(_CameraFeed, 'set_active', lambda *args: None)
    feed = AissView()
    yield feed
    feed._worker.shutdown()


def _check_product(stage, tour, camera):
    device = next(d for d in DEVICES if d['id'] == camera)
    assert tour.shot.mount == device['location']
    assert not stage.GetPrimAtPath(PATH + '/Post')
    root = stage.GetPrimAtPath(ROOT)
    housing = stage.GetPrimAtPath(PATH + '/Devices/' + camera)
    assert housing.GetChild('Arm') and housing.GetChild('Mount')
    model = camera_model(camera)
    transforms = UsdGeom.XformCache()
    transform = transforms.ComputeRelativeTransform(housing.GetChild('Body'), root)[0]
    face = {'Dome': .0445, 'Wide': .097, 'Zoom': .111}[model]
    assert Gf.IsClose(transform.Transform(Gf.Vec3d(face, 0., 0.)), tour.path.origin, 1e-6)
    assert Gf.IsClose(transform.TransformDir(Gf.Vec3d.XAxis()), tour.path.front, 1e-6)
    wide, focal, _ = tour.path.sample(0.)
    for part in ('Structure', 'Tires'):
        prim = stage.GetPrimAtPath(RIG + '/' + part)
        matrix = np.asarray(transforms.ComputeRelativeTransform(prim, root)[0] * wide.GetInverse())
        points = np.asarray(prim.GetAttribute('points').Get()) @ matrix[:3, :3] + matrix[3, :3]
        assert (np.abs(points[:, :2]) * focal < -points[:, 2:] * [18., 10.125]).all(), camera
    observers = [tour.path.sample(t)[0].ExtractTranslation() for t in np.linspace(ORBIT_START, ORBIT_END, 33)]
    rays = np.asarray([tour.path.origin, *observers])
    for branch in (RIG, PATH + '/HoistRig', ROOT + '/Truck', ROOT + '/SafetyExercise'):
        target = stage.GetPrimAtPath(branch)
        if not target:
            continue
        for p in Usd.PrimRange(target, Usd.TraverseInstanceProxies()):
            if not p.IsA(UsdGeom.Mesh) or UsdGeom.Imageable(p).ComputeVisibility() == 'invisible':
                continue
            local = np.asarray(transforms.ComputeRelativeTransform(p, root)[0].GetInverse())
            assert_mesh_clear(UsdGeom.Mesh(p), rays @ local[:3, :3] + local[3, :3])


@pytest.mark.parametrize('task,cameras,feet,sample', [
    ('people', 'C18 C19 C20 C21 C23 C8 C9 C22 C4 C5 C6 C7', 20, 'walk'),
    ('clearance', 'C14 C17', 45, 'close'),
    ('clearance', 'C4 C5 C6 C7', 40, 'aligned'),
    ('locks', 'C15 C16', 20, 'two'),
    ('lift', 'C14 C17', 40, 'caught'),
    ('adjacent', 'C4 C5 C6 C7', 20, 'overlap'),
    ('twin', 'C8 C9 C22 C1 C2', 40, 'double'),
    ('pickup', 'C3 C4 C5 C6 C7', 20, 'pick'),
    ('pickup', 'C3 C4 C5 C6 C7', 45, 'jam'),
    ('yard-lcps', 'C1 C2 C4 C5 C6 C7', 20, 'row'),
    ('yard-lcps', 'C1 C2 C4 C5 C6 C7', 20, 'bay'),
    ('ship-lcps', 'STS-104', 20, 'clear'),
])
def test_tour_tracks_the_selected_mount_and_restores_the_exercise(view, task, cameras, feet, sample):
    stage = view.stage
    stacks = stack_bounds(stage)
    for camera in cameras.split():
        view.select(task, camera, feet, sample)
        pose = view._pose.Get()
        focal = view._lens.GetFocalLengthAttr().Get()
        trolley = UsdGeom.Xformable(stage.GetPrimAtPath(ROOT + '/RTG220/Trolley'))
        parked = trolley.GetLocalTransformation()
        tour = CameraTour(view)
        assert tour.shot.feed is view and tour.shot.mount
        assert_tour_visible(tour.path, stacks, marker_margin=.015)
        if camera != 'STS-104':
            _check_product(stage, tour, camera)
            # The detection crop and Product mount must refer to the same end.
            if camera in ('C1', 'C2', 'C4', 'C5', 'C6', 'C7', 'C14', 'C15', 'C16', 'C17'):
                assert pose.ExtractTranslation()[1] * tour.path.origin[1] > 0
        head = getattr(view._scene, 'rig', None)
        if head and camera != 'STS-104':
            root = PATH + '/HoistRig' if task == 'yard-lcps' else RIG
            spreader = UsdGeom.Xform.Get(stage, root + '/Spreader')
            datum = spreader.GetPrim().GetAttribute('smartPort:contactDatum').Get()
            assert Gf.IsClose(spreader.GetLocalTransformation().Transform(datum), head.Get(), .001)
            assert spreader.ComputeVisibility() == 'inherited'
            assert UsdGeom.Imageable(head.GetAttr().GetPrim()).ComputeVisibility() == 'invisible'
            cables = rope_ends(UsdGeom.Mesh.Get(stage, root + '/Ropes'))
            assert all(abs(lower[2] - head.Get()[2] - 1.82) < .15 for _, lower in cables)
        if camera == 'STS-104':
            crane = stage.GetPrimAtPath(PATH + '/STS_08')
            parts = crane.GetRelationship('sts:trolleyParts').GetTargets()
            mount = next(stage.GetPrimAtPath(p) for p in parts if '104' in stage.GetPrimAtPath(p).GetDisplayName())
            sensor = next(p for p in mount.GetChildren() if p.GetDisplayName().startswith('DS-2CD'))
            cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render'], False, True)
            center = cache.ComputeRelativeBound(sensor, stage.GetPrimAtPath(ROOT)).ComputeAlignedRange().GetMidpoint()
            assert Gf.IsClose(center, pose.ExtractTranslation(), .001)
        tour.restore()
        if camera == 'C3':
            rig = head.GetAttr().GetPrim()
            body = rig.GetChild('RTG220').GetChild('Spreader').GetChild('Body')
            points = np.asarray(body.GetAttribute('points').Get())
            assert len(points) > 50000 and not rig.GetChild('Arm0')
            assert abs(points[:, 1]).max() == pytest.approx({20: 3.029, 45: 6.858}[feet], abs=.07)
            assert UsdGeom.Imageable(body).ComputeVisibility() == 'inherited'
        if head:
            assert UsdGeom.Imageable(head.GetAttr().GetPrim()).ComputeVisibility() == 'inherited'
        assert not stage.GetPrimAtPath(PATH)
        assert trolley.GetLocalTransformation() == parked
        assert view._pose.Get() == pose and view._lens.GetFocalLengthAttr().Get() == focal
