"""Check the AIRS tour against the USD bay and calibrated optics without Kit."""

from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

np = pytest.importorskip('numpy')
pytest.importorskip('pxr.Usd')
from pxr import Gf, Usd, UsdGeom

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))
from rtg_product_catalog import DEVICES
from rtg_product_model import DROP, MOUNTS
from sim2real_airs_camera import DOOR_ENDS, LANE, PRODUCT_TO_CROP, optics
from sim2real_airs_scene import AirsLane
from sim2real_airs_view import AirsView
from sim2real_cinema import CameraTour, ORBIT_END, ORBIT_START, PATH
from sim2real_cinema_checks import assert_mesh_clear, assert_tour_visible, stack_bounds
from sim2real_stage_motion import RIG, ROOT


@pytest.fixture(scope='module')
def feed():
    lane = AirsLane()
    lens = UsdGeom.Camera.Define(lane.stage, ROOT + '/Cameras/Airs0')
    view = SimpleNamespace(stage=lane.stage, _lane=lane, _lens=lens, _pose=lens.MakeMatrixXform(),
                           _reset_feed=lambda _name: None)
    view.cinema_setup = lambda path: AirsView.cinema_setup(view, path)
    return view


@pytest.fixture(scope='module')
def stacks(feed):
    return stack_bounds(feed.stage)


def _check_sightlines(stage, camera, path):
    root = stage.GetPrimAtPath(ROOT)
    transforms = UsdGeom.XformCache()
    observers = [path.sample(t)[0].ExtractTranslation() for t in np.linspace(ORBIT_START, ORBIT_END, 33)]
    rays = np.asarray([path.origin, *observers])
    # A view over the top of the girder can expose just the bottom of the
    # glass. Also check the casing and its upper edge in the medium shot.
    body = stage.GetPrimAtPath(PATH + '/Devices/' + camera + '/Body')
    housing = transforms.ComputeRelativeTransform(body, root)[0]
    medium = path.sample(4.)[0].ExtractTranslation()
    casing = [np.asarray([housing.Transform(Gf.Vec3d(x, 0, 0)), medium])
              for x in (0., -.075)] if camera in ('C8', 'C9') else []
    for branch in (RIG, ROOT + '/Truck', ROOT + '/AirsCargo'):
        for prim in Usd.PrimRange(stage.GetPrimAtPath(branch), Usd.TraverseInstanceProxies()):
            if not prim.IsA(UsdGeom.Mesh) or UsdGeom.Imageable(prim).ComputeVisibility() == 'invisible':
                continue
            local = np.asarray(transforms.ComputeRelativeTransform(prim, root)[0].GetInverse())
            for samples in (rays, *casing):
                assert_mesh_clear(UsdGeom.Mesh(prim), samples @ local[:3, :3] + local[3, :3])


@pytest.mark.parametrize('task,camera,feet,sample', [
    *(('truck', name, 20, 'dry') for name in ('C8', 'C9', 'C22')),
    ('number', 'C22', 45, 'dry'), ('number', 'C12', 20, 'dry'), ('number', 'C13', 40, 'dry'),
    ('type', 'C11', 45, 'dry'),
    *(('type', name, 20, 'flat_rack') for name in ('C11', 'C12', 'C13')),
    *(('door', name, feet, 'dry') for name in DOOR_ENDS for feet in (20, 40, 45)),
])
def test_tour_keeps_lens_and_subject_visible_and_restores_rig(feed, stacks, task, camera, feet, sample):
    feed._task, feed._camera = task, camera
    lane = feed._lane
    crop = PRODUCT_TO_CROP.get(camera, camera)
    lane.select(task, camera, feet, sample, DOOR_ENDS.get(crop))
    if task == 'door':
        lane.move(-2.8)
    view, focal = optics(crop, lane.half_length)
    original = Gf.Matrix4d(view.tolist()).GetInverse()
    feed._pose.Set(original)
    feed._lens.CreateFocalLengthAttr().Set(focal)
    rig = feed.stage.GetPrimAtPath(RIG)
    spreader = rig.GetChild('Spreader')
    body = spreader.GetChild('Body').GetAttribute('points')
    ropes = rig.GetChild('Ropes').GetAttribute('points')
    parked = body.Get(), ropes.Get()
    tour = CameraTour(feed)
    try:
        assert tour.shot.feed is feed
        assert tour.shot.mount == next(d['location'] for d in DEVICES if d['id'] == camera)
        assert_tour_visible(tour.path, stacks, marker_margin=.04)
        _check_sightlines(feed.stage, camera, tour.path)
        mount = MOUNTS[camera]
        center = np.array(mount.point)
        if task == 'door':
            matrix = UsdGeom.Xformable(spreader).GetLocalTransformation()
            datum = spreader.GetAttribute('smartPort:contactDatum').Get()
            assert matrix.Transform(datum)[0] == pytest.approx(LANE)
            assert max(np.asarray(body.Get())[:, 1]) == pytest.approx(lane.half_length, abs=.07)
            assert ropes.Get() != parked[1]
            center[2] += DROP
            center[1] += np.sign(center[1]) * (lane.half_length - 6.096)
            center = np.asarray(matrix.Transform(Gf.Vec3d(*center)))
            assert np.sign(center[0] - LANE) == (-1 if camera in ('C4', 'C5') else 1)
            assert np.sign(center[1]) == (1 if camera in ('C4', 'C7') else -1)
            eye = original.ExtractTranslation()
            assert (eye[0] - LANE) * (center[0] - LANE) > 0 and eye[1] * center[1] > 0
        yaw, tilt = np.radians((mount.yaw, mount.tilt))
        axis = np.array([np.cos(yaw) * np.cos(tilt), np.sin(yaw) * np.cos(tilt), -np.sin(tilt)])
        assert np.allclose(tour.path.front, axis, atol=1e-5)
        delta = np.asarray(tour.path.origin) - center
        assert .035 < np.dot(delta, axis) < .125
        assert np.linalg.norm(np.cross(delta, axis)) < .005
    finally:
        tour.restore()
    assert feed._pose.Get() == original
    assert feed._lens.GetFocalLengthAttr().Get() == pytest.approx(focal)
    assert not feed.stage.GetPrimAtPath(PATH)
    assert (body.Get(), ropes.Get()) == parked
