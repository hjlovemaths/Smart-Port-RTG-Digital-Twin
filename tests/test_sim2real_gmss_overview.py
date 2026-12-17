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
