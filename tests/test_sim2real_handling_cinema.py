"""Inspect the actual CAD poses and camera paths without starting Kit."""

from pathlib import Path
import sys

import pytest

np = pytest.importorskip('numpy')
pytest.importorskip('pxr.Usd')
from pxr import Gf, Usd, UsdGeom

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))

from sim2real_airs_view import _CameraFeed
import sim2real_amls_view as amls
from sim2real_amls_scene import PATH as EXERCISE
from sim2real_cinema import CameraTour, DURATION, ORBIT_END, ORBIT_START, PATH
from sim2real_cinema_checks import assert_mesh_clear, assert_tour_visible, stack_bounds
from sim2real_cpgs_camera import DECK_Z, EYE_Z, HALF_PITCH, LANE_X, SLOT_Y
from sim2real_cpgs_view import CpgsView
from sim2real_stage_motion import RIG, ROOT


def _open(self, owner=None, index=0, **kwargs):
    self._shared_stage = owner.stage if owner else None
    self._index, self._captures, self.frames = index, [], 0
    self._open_scene()


@pytest.fixture(scope='module')
def views():
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(_CameraFeed, '__init__', _open)
        patch.setattr(_CameraFeed, 'set_active', lambda *args: None)
        patch.setattr(amls, 'shorten_idle_rendering', lambda: None)
        quay, handling = CpgsView(), amls.AmlsView()
        yield quay, handling
        quay._quay.crane.close()
        quay._worker.shutdown()
        handling._workers.shutdown()


@pytest.mark.parametrize('lane', LANE_X)
def test_quay_follows_loaded_slot_and_preserves_vehicle_pose(views, lane):
    view, _ = views
    stage = view.stage
    for slot, offset in SLOT_Y.items():
        for camera in ('overhead', 'driver'):
            view.select(lane, 'XK100', slot, 'aligned', 0, camera)
            quay = view._quay
            quay.move(-1.8, .11, 1.25)
            # The suspended head and ropes travel with the trolley, not the truck.
            crane = quay.crane
            rig = crane.root.GetChild('HongKongSpreader')
            for part in ('spreader', 'SuspensionCables'):
                assert UsdGeom.Imageable(rig.GetChild(part)).ComputeVisibility() == 'inherited'
            locks = np.array(crane.cargo_lock_points())
            np.testing.assert_allclose(locks.mean(0), (LANE_X[lane], 0., crane.hoist_home), atol=1e-6)
            np.testing.assert_allclose(abs(locks[:, 1]), HALF_PITCH[slot], atol=1e-6)
            assert locks[:, 2].min() > EYE_Z
            if view._driver:
                view._driver.follow()
            deck = stage.GetPrimAtPath('/World/Slot/Deck')
            for size in (20, 40):
                load = stage.GetPrimAtPath(f'/World/Slot/Load{size}/Container')
                expected = size == (40 if slot == '40' else 20)
                assert (UsdGeom.Imageable(load).ComputeVisibility() == 'inherited') == expected
                if expected:
                    assert load.GetChildren()
                    cache = UsdGeom.XformCache()
                    matrix = cache.GetLocalToWorldTransform(load) * cache.GetLocalToWorldTransform(deck).GetInverse()
                    np.testing.assert_allclose(matrix.ExtractTranslation(), (0., offset, DECK_Z), atol=1e-6)
                    np.testing.assert_allclose(matrix.GetRow3(1), (0., 1., 0.), atol=1e-6)
            original = quay.position.Get()
            tour = CameraTour(view)
            assert tour.shot.virtual == (camera == 'driver')
            if camera == 'overhead':
                assert abs(tour.path.origin[0] - LANE_X[lane]) < .75
                assert tour.path.front[1] < 0 and tour.path.front[2] < 0
                wide, focal, _ = tour.path.sample(0.)
                for lock in crane.cargo_lock_points():
                    x, y, z = wide.GetInverse().Transform(lock)
                    assert z < 0 and abs(x * focal) < -18 * z and abs(y * focal) < -10.125 * z
                medium, focal, _ = tour.path.sample(4.)
                # Retain the top of the housing and both ends of the target box.
                points = [tour.path.origin + .5 * Gf.Vec3d.ZAxis()]
                points.extend(Gf.Vec3d(LANE_X[lane], end * HALF_PITCH[slot], DECK_Z + 2.591)
                              for end in (-1, 1))
                for point in points:
                    x, y, z = medium.GetInverse().Transform(point)
                    assert z < 0 and abs(x * focal) < -18 * z and abs(y * focal) < -10.125 * z
            assert Gf.IsClose(tour.path.sample(DURATION)[0].ExtractTranslation(),
                              Gf.Vec3d(*tour.shot.medium), 1e-6)
            for t in np.linspace(0., DURATION, 81):
                assert all(.02 < a < .98 for a in tour.path.sample(t)[2])
            tour.restore()
            assert quay.position.Get() == original and not stage.GetPrimAtPath(PATH)


def _clear(stage, path):
    transforms = UsdGeom.XformCache()
    root = stage.GetPrimAtPath(ROOT)
    rays = np.asarray([path.origin] + [path.sample(t)[0].ExtractTranslation()
                                       for t in np.linspace(ORBIT_START, ORBIT_END, 33)])
    for branch in (RIG, ROOT + '/Truck', EXERCISE):
        for p in Usd.PrimRange(stage.GetPrimAtPath(branch), Usd.TraverseInstanceProxies()):
            if not p.IsA(UsdGeom.Mesh) or 'Optics' in str(p.GetPath()):
                continue
            if UsdGeom.Imageable(p).ComputeVisibility() == 'invisible':
                continue
            local = np.asarray(transforms.ComputeRelativeTransform(p, root)[0].GetInverse())
            assert_mesh_clear(UsdGeom.Mesh(p), rays @ local[:3, :3] + local[3, :3])


@pytest.mark.parametrize('area,operation,feet,tier', [
    ('internal', 'pick', 20, 1), ('external', 'place', 40, 1),
    ('yard', 'pick', 20, 1), ('yard', 'place', 20, 4),
    ('yard', 'pick', 40, 2), ('yard', 'place', 40, 1), ('yard', 'place', 40, 4),
])
def test_amls_lens_is_on_same_corner_during_survey_and_operation(views, area, operation, feet, tier):
    _, view = views
    stage = view.stage
    for camera in (*amls.CORNERS, 'C3'):
        view.select('auto', area, operation, feet, tier, 'normal', 2, 0, camera)
        if camera == amls.CORNERS[0]:
            stacks = stack_bounds(stage, visible_only=True)
        feed = view._peers[0] if view._peers else view._sensor
        pose = feed._pose.Get()
        size = view._exercise.motion
        tour = CameraTour(view)
        try:
            assert tour.feed is feed and tour.shot.installed
            assert not stage.GetPrimAtPath(PATH + '/Devices')
            base = '/Trolley/Optics' if camera == 'C3' else '/Spreader/Optics' + camera
            body = stage.GetPrimAtPath(RIG + base + '/Devices/' + camera + '/Body')
            assert UsdGeom.Imageable(body).ComputeVisibility() == 'inherited'
            matrix = UsdGeom.XformCache().GetLocalToWorldTransform(body)
            assert Gf.IsClose(matrix.TransformDir(Gf.Vec3d.XAxis()), tour.path.front, 1e-6)
            assert (matrix.ExtractTranslation() - tour.path.origin).GetLength() < .12
            if camera != 'C3':
                assert (pose.ExtractTranslation() - tour.path.origin).GetLength() < .65
            assert_tour_visible(tour.path, stacks, marker_margin=.025)
            _clear(stage, tour.path)
        finally:
            tour.restore()
        assert view._exercise.motion == size and feed._pose.Get() == pose
        assert UsdGeom.Imageable.Get(stage, RIG + '/Spreader').ComputeVisibility() == 'invisible'
        assert not stage.GetPrimAtPath(PATH)


@pytest.mark.parametrize('area,feet,camera', [
    ('yard', 20, 'C6'), ('yard', 20, 'C7'), ('yard', 40, 'C7'), ('external', 40, 'C6'),
])
def test_replay_at_contact_clears_neighbouring_stacks(views, area, feet, camera):
    _, view = views
    view.select('landing', area, 'pick', feet, 1, 'normal', 1, 1, camera)
    scene = view._scene
    scene.move(*scene.target, 0., False, 1)
    scene.survey(False)
    view._peers[0].point(scene.optics(camera))
    tour = CameraTour(view)
    try:
        assert_tour_visible(tour.path, stack_bounds(view.stage, visible_only=True), marker_margin=.025)
        _clear(view.stage, tour.path)
    finally:
        tour.restore()
