"""Check the on-board field of view in local RTG220 coordinates."""

from math import radians, tan
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))

from sim2real_gmss import Exercise, TRACK
from sim2real_gmss_overview import optics


def project(camera, points):
    eye, aim, up, hfov = optics(camera)
    front = np.subtract(aim, eye)
    front /= np.linalg.norm(front)
    right = np.cross(front, up)
    right /= np.linalg.norm(right)
    basis = np.stack((right, np.cross(front, right), front))
    projected = (np.asarray(points) - eye) @ basis.T
    assert np.all(projected[:, 2] > 0.)
    scale = .5 / tan(radians(hfov / 2))
    return .5 + projected[:, :2] / projected[:, 2:] * scale * (1., 16 / 9)


@pytest.mark.parametrize('camera', ('C18', 'C19', 'C20', 'C21'))
def test_observer_looks_forward_over_the_selected_bogie_and_runway(camera):
    side = 1 if camera in ('C20', 'C21') else -1
    sign = Exercise('steer', camera, 'right').direction
    eye, aim, _, _ = optics(camera)
    assert 0 < side * eye[0] < TRACK / 2
    assert (aim[1] - eye[1]) * sign > 0 and aim[2] < eye[2]
    x = side * TRACK / 2
    wheel, near, far, head = project(camera, [(x, sign * 5., .8), (x, sign * 9.62, 0.),
                                              (x, sign * 19.62, 0.), (x, sign * 19.62, 1.85)])
    # The leading wheels remain low in the frame. A pedestrian moves
    # diagonally towards them as the RTG closes from 13 m to just over 3 m.
    assert .65 < wheel[1] < .9
    assert .08 < head[1] < far[1] < .30
    assert .40 < near[1] < wheel[1] - .12
    assert abs(far[0] - wheel[0]) > .2
    for edge in (x - 1.4, x + 1.):
        stripe = project(camera, [(edge, sign * y, 0.) for y in (6.4, 10.4, 11.4, 22.4)])
        assert np.all(abs(stripe - .5) < .5)


@pytest.mark.parametrize('camera', ('C8', 'C9', 'C22', 'C23'))
def test_side_zone_workers_stay_in_frame(camera):
    eye, aim, _, _ = optics(camera)
    assert -TRACK / 2 < eye[0] < 0 and eye[1] < aim[1] and eye[2] > aim[2]
    xs = (-13.39,) if camera == 'C23' else (-10.875, -9.21)
    y = 2.5 if camera in ('C9', 'C23') else -2.5
    workers = project(camera, [(x, y, z) for x in xs for z in (-.07, 1.85)])
    assert np.all(abs(workers - .5) < .42)


@pytest.mark.parametrize('camera', ('C18', 'C19', 'C20', 'C21'))
def test_lens_above_structure_follows_usd_rig_motion(camera):
    pytest.importorskip('pxr')
    from pxr import Gf, Usd, UsdGeom
    from sim2real_airs_scene import AirsLane
    from sim2real_gmss_view import _Overview
    from sim2real_stage_motion import RIG, ROOT

    stage = AirsLane().stage
    rig = stage.GetPrimAtPath(RIG)
    root = stage.GetPrimAtPath(ROOT)
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default'])
    structure = bounds.ComputeRelativeBound(rig.GetChild('Structure'), rig).ComputeAlignedRange()
    eye = Gf.Vec3d(*optics(camera)[0])
    assert eye[2] > structure.GetMax()[2]

    # Build the real lens without starting a GPU renderer.
    feed = _Overview.__new__(_Overview)
    feed._shared_stage, feed._index = stage, 1
    feed._open_scene()
    lens = feed._lens.GetPrim()
    feed._pose.Set(Gf.Matrix4d().SetTranslate(eye))
    pose = Gf.Matrix4d().SetRotate(Gf.Rotation(Gf.Vec3d.ZAxis(), -1.1))
    pose.SetTranslateOnly(Gf.Vec3d(.08, 9. * Exercise('steer', camera, 'right').direction, 0.))
    UsdGeom.Xformable(rig).AddTransformOp(opSuffix='gmss').Set(pose)
    world = UsdGeom.XformCache().ComputeRelativeTransform(lens, root)[0]
    assert Gf.IsClose(world.ExtractTranslation(), pose.Transform(eye), 1e-6)


@pytest.fixture(scope='module')
def cinema_view():
    """Use the same lens and rig transforms as Kit without starting Hydra."""
    pytest.importorskip('pxr')
    from pxr import UsdGeom
    from sim2real_gmss_view import GmssView, _GantrySensor
    from sim2real_stage_motion import RIG, ROOT

    sensor = _GantrySensor.__new__(_GantrySensor)
    sensor._shared_stage, sensor._index = None, 0
    sensor._open_scene()
    sensor.stage.GetPrimAtPath(ROOT + '/Truck').SetActive(False)
    sensor._rig = UsdGeom.Xformable(sensor.stage.GetPrimAtPath(RIG)).AddTransformOp(opSuffix='gmss')
    sensor._captures, sensor.frames = [], 0
    view = GmssView.__new__(GmssView)
    view.stage = sensor.stage
    view.sensor, view._overview, view._exercise = sensor, None, None
    return view


@pytest.fixture(scope='module')
def stacks(cinema_view):
    from sim2real_cinema_checks import stack_bounds
    return stack_bounds(cinema_view.stage)


def _assert_rig_clear(stage, path):
    from pxr import Usd, UsdGeom
    from sim2real_cinema import ORBIT_END, ORBIT_START
    from sim2real_cinema_checks import assert_mesh_clear
    from sim2real_gmss_view import PATH as EXERCISE
    from sim2real_stage_motion import ROOT, RIG

    observers = [path.sample(t)[0].ExtractTranslation() for t in np.linspace(ORBIT_START, ORBIT_END, 33)]
    rays = np.asarray([path.origin, *observers])
    transforms = UsdGeom.XformCache()
    root = stage.GetPrimAtPath(ROOT)
    for branch in (RIG, EXERCISE):
        for prim in Usd.PrimRange(stage.GetPrimAtPath(branch), Usd.TraverseInstanceProxies()):
            if not prim.IsA(UsdGeom.Mesh) or UsdGeom.Imageable(prim).ComputeVisibility() == 'invisible':
                continue
            local = np.asarray(transforms.ComputeRelativeTransform(prim, root)[0].GetInverse())
            assert_mesh_clear(UsdGeom.Mesh(prim), rays @ local[:3, :3] + local[3, :3])


@pytest.mark.parametrize('task,camera,sample', [
    *(('steer', camera, 'right') for camera in ('C18', 'C19', 'C20', 'C21')),
    *(('collision', camera, 'clear') for camera in ('C18', 'C19', 'C20', 'C21', 'C8', 'C9', 'C22', 'C23')),
    ('rail', 'front', 'normal'), ('rail', 'rear', 'normal'),
])
def test_cinema_frames_selected_mount_and_follows_rig(cinema_view, stacks, task, camera, sample):
    from pxr import Gf
    from rtg_product_catalog import DEVICES
    from sim2real_cinema import CameraTour, PATH, product_optics
    from sim2real_cinema_checks import assert_tour_visible

    cinema_view.select(task, camera, sample, 0)
    sensor = cinema_view.sensor
    # The same approach passes different stacks as the RTG advances.
    for travel in (0., 6., 14.):
        sensor.exercise.travel = travel
        sensor._render()
        pose = sensor._pose.Get()
        focal = sensor._lens.GetFocalLengthAttr().Get()
        tour = CameraTour(cinema_view)
        try:
            shot = tour.shot
            assert shot.feed is sensor and sensor._pose.Get() != pose
            assert shot.virtual == (task == 'rail')
            eye = tour.path.origin
            if task == 'rail':
                assert Gf.IsClose(eye, pose.ExtractTranslation(), 1e-6)
                assert not sensor.stage.GetPrimAtPath(PATH).GetChildren()
            else:
                assert shot.mount == next(d['location'] for d in DEVICES if d['id'] == camera)
                device = sensor.stage.GetPrimAtPath(f'{PATH}/Devices/{camera}')
                assert device.GetChild('Mount') and device.GetChild('Arm')
                assert device.GetChild('Body').GetChild('Glass')
                origin, front = product_optics(sensor.stage, camera)
                assert Gf.IsClose(eye, origin, 1e-6)
                assert Gf.IsClose(tour.path.front, front, 1e-6)
                if camera in ('C8', 'C9'):
                    from sim2real_gmss_obstacles import optics
                    target = sensor._rig.Get().Transform(Gf.Vec3d(*optics(camera)[1]))
                    assert Gf.IsClose(Gf.Vec3d(*shot.subject), target, 1e-6)
                else:
                    assert Gf.IsClose((Gf.Vec3d(*shot.subject) - eye).GetNormalized(), front, 1e-6)
                assert 2. < (Gf.Vec3d(*shot.medium) - eye).GetLength() < 3.5
            assert_tour_visible(tour.path, stacks, marker_margin=.08)
            _assert_rig_clear(sensor.stage, tour.path)
        finally:
            tour.restore()
        assert not sensor.stage.GetPrimAtPath(PATH)
        assert sensor._pose.Get() == pose and sensor._lens.GetFocalLengthAttr().Get() == focal
        view = Gf.Matrix4d().SetLookAt(Gf.Vec3d(*shot.wide), Gf.Vec3d(*shot.target), Gf.Vec3d.ZAxis())
        corners = [sensor._rig.Get().Transform(Gf.Vec3d(x, y, z))
                   for x in (-13.6, 13.6) for y in (-6.1, 6.1) for z in (0., 22.3)]
        for point in [eye, *corners]:
            x, y, z = view.Transform(point)
            assert max(abs(x), abs(y) * 16 / 9) < -z * tan(radians(shot.fov / 2))
