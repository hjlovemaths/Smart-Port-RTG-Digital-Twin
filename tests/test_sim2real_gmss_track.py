"""Independent projection fixtures for the four moving RTG220 runway cameras."""

from math import atan, cos, degrees, radians, sin, tan
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))
from sim2real_gmss_track import LASER_BASE, TrackScene, read


def _frame(camera, offset, yaw, missing=False):
    """Project the long edges of two physical paint strips to a 16:9 sensor."""
    side = -1 if camera in ('C18', 'C19') else 1
    end = 1 if camera in ('C18', 'C21') else -1
    x = side * 12.075
    a, b = radians(yaw), radians(39.)
    right = end * np.array([cos(a), -sin(a), 0.])
    forward = np.array([end * sin(a) * cos(b), end * cos(a) * cos(b), -sin(b)])
    down = np.cross(forward, right)
    eye = (offset + x*cos(a) + 5.8*end*sin(a), 5.8*end*cos(a) - x*sin(a), 4.65)
    rows = np.arange(900) + .5

    def column(u):
        points = np.array([[x + u, end * y, .008] for y in (7., 40.)])
        axes = np.stack([right, down, forward])
        rays = (points - eye) @ axes.T
        uv = rays[:, :2] / rays[:, 2:] * (800 / tan(radians(39.))) + (800, 450)
        dx, dy = uv[1] - uv[0]
        return uv[0, 0] + (rows - uv[0, 1]) * dx / dy

    edges = (-1.36, .65) if side == -1 else (-1., 1.)
    pixels = np.full((900, 1600, 3), (64, 78, 90), dtype=np.uint8)
    for edge in edges[:1] if missing else edges:
        left, right_edge = sorted([column(edge), column(edge + np.sign(edge)*.1)], key=lambda v: v.mean())
        for row, (u, v) in enumerate(zip(left, right_edge)):
            pixels[row, round(u):round(v)] = (215, 192, 55)
    pixels[284:363] = 0
    return pixels


@pytest.mark.parametrize('camera', ('C18', 'C19', 'C20', 'C21'))
@pytest.mark.parametrize('offset,yaw', ((.085, .32), (-.08, -.27), (.125, -.1), (.0, .0)))
def test_reconstruct_centre_and_heading_from_either_end(camera, offset, yaw):
    frame = _frame(camera, offset, yaw)
    result = read(frame, camera)
    assert result['vision'] == pytest.approx(1000 * offset, abs=3.)
    assert result['heading'] == pytest.approx(yaw, abs=.015)
    assert len(result['lines']) == 2
    for line in result['lines']:
        for u, v in line:
            assert frame[v, u-3:u+4, 0].max() == 215


def test_two_consistent_stripes_are_required():
    empty = dict(vision=None, heading=None, lines=[])
    frame = _frame('C19', .09, .2, missing=True)
    assert read(frame, 'C19') == empty
    frame[:] = (240, 200, 4)
    assert read(frame, 'C19') == empty
    frame = _frame('C19', .09, .2)
    frame[:, :800] = np.roll(frame[:, :800], 22, axis=1)
    assert read(frame, 'C19') == empty


@pytest.mark.parametrize('sample,expected', [
    ('normal', (920, 920)), ('near', (700, 700)), ('far', (1140, 1140)),
    ('skew', (720, 920)), ('fault', (None, 920)),
])
def test_both_sensor_spots_match_the_drawn_conductor(sample, expected):
    pytest.importorskip('pxr')
    from pxr import Usd, UsdGeom

    stage = Usd.Stage.CreateInMemory()
    stage.SetEditTarget(stage.GetSessionLayer())
    scene = TrackScene(stage, '/GMSS', 'rail', 'front', sample)
    _, distances = scene.move(0., 0., 0.)
    assert distances == expected
    # Translate along the physical track and validate the beam endpoints
    # against the composed target face, independently of scene internals.
    for travel in (0., -3., 8.):
        _, distances = scene.move(travel, 0., 0.)
        cache = UsdGeom.XformCache()
        for name, mm in zip(('Front', 'Rear'), distances):
            beam = stage.GetPrimAtPath(f'/GMSS/Gantry/{name}Beam')
            assert bool(beam) == (mm is not None)
            if beam:
                transform = cache.GetLocalToWorldTransform(beam)
                hit = transform.Transform((-1., 0., 0.))
                assert (hit - transform.ExtractTranslation()).GetLength() == pytest.approx(mm / 1000)
                targets = [p for p in stage.Traverse() if p.GetName() == 'Target']
                local = [cache.GetLocalToWorldTransform(p).GetInverse().Transform(hit) for p in targets]
                assert any(abs(x - .5) < .0001 and abs(y) <= .5 and abs(z) <= .5 for x, y, z in local)
    stage.RemovePrim('/GMSS')
    assert not list(stage.Traverse())


def test_ranges_and_camera_mount_follow_moving_rig():
    pytest.importorskip('pxr')
    from pxr import Usd

    stage = Usd.Stage.CreateInMemory()
    scene = TrackScene(stage, '/GMSS', 'steer', 'C20', 'left')
    for offset, yaw in ((.084, -.37), (-.083, .4)):
        (eye, _, _, _), (front, rear) = scene.move(3., offset, yaw)
        assert eye[2] == 4.65
        assert degrees(atan((front - rear)/(1000*LASER_BASE))) == pytest.approx(yaw, abs=.001)
        assert (front + rear) / 2 - 920 == pytest.approx(offset * 1000, abs=.5)
    assert scene.move(100., 0., 0.)[1] == (None, None)


@pytest.mark.parametrize('camera,end', [('C18', 1), ('C19', -1)])
def test_lane_vehicle_stays_parked_and_is_removed_with_exercise(camera, end):
    pytest.importorskip('pxr')
    from pxr import Usd, UsdGeom
    from sim2real_stage_motion import BASE, ROOT

    stage = Usd.Stage.Open(BASE.as_posix())
    stage.SetEditTarget(stage.GetSessionLayer())
    source = stage.GetPrimAtPath(ROOT + '/Truck')
    source.SetActive(False)
    path = ROOT + '/GMSS'
    scene = TrackScene(stage, path, 'steer', camera, 'right')
    vehicle = stage.GetPrimAtPath(path + '/ParkedTruck')
    assert vehicle.GetChild('Body') and vehicle.GetChild('DeckLocks')
    before = UsdGeom.Xformable(vehicle).GetLocalTransformation()
    assert before.ExtractTranslation()[1] * end > 0
    scene.move(end * 8., .05, .1)
    assert UsdGeom.Xformable(vehicle).GetLocalTransformation() == before
    stage.RemovePrim(path)
    assert not vehicle and not source.IsActive()
