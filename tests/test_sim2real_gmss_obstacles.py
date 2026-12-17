"""GMSS sensor inputs are JPEG pixels and ray returns, never the selected label."""

from io import BytesIO
import json
from math import radians, tan
from pathlib import Path
import sys

import numpy as np
from PIL import Image, ImageDraw
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))

from sim2real_gmss_obstacles import BUMPER, ENDS, INNER, OUTER, ObstacleScene, optics, read


def frame(camera, person=None, red=False):
    image = Image.new('RGB', (1600, 900), (100, 100, 105))
    draw = ImageDraw.Draw(image)
    draw.line((30, 900, 420, 0), (250, 193, 34), width=18)
    if person:
        eye, aim, up, fov = optics(camera)
        forward = np.subtract(aim, eye)
        forward /= np.linalg.norm(forward)
        right = np.cross(forward, up)
        right /= np.linalg.norm(right)
        down = np.cross(forward, right)
        for height, radius, paint in ((1.32, .235, '#F46119'), (1.72, .132, '#97E613')):
            ray = np.subtract(person, eye) + (0, 0, height)
            scale = 800 / (tan(radians(fov / 2)) * (ray @ forward))
            x, y = 800 + scale * (ray @ right), 450 + scale * (ray @ down)
            r = radius * scale
            draw.ellipse((x - r, y - r, x + r, y + r), fill=paint)
    if red:
        draw.rectangle((762, 547, 837, 586), fill='#DD1407')
    stream = BytesIO()
    image.save(stream, 'JPEG', quality=78)
    return np.asarray(Image.open(stream))


@pytest.mark.parametrize('camera', ('C8', 'C9', 'C22', 'C23'))
def test_side_cameras_classify_the_measured_ground_position(camera):
    outer = camera == 'C23'
    for distance, area in ((.6, 'outer' if outer else 'strip'), (2.2, None if outer else 'lane'), (4.4, None)):
        x = OUTER - distance if outer else INNER + distance
        observed = read(frame(camera, (x, 2.4, -.067)), camera, None)
        assert observed['valid'] and observed['points'] is None
        if area:
            assert observed['area'] == area and observed['kind'] == 'person'
            assert observed['distance'] == pytest.approx(distance, abs=.07)
            assert len(observed['boxes']) == 1
        else:
            assert observed['distance'] is None
        json.dumps(observed, allow_nan=False)
    assert not read(frame(camera, (x, 0., -.067)) * 0, camera, None)['valid']


def test_end_missing_echo_or_invalid_camera_does_not_clear_the_lane():
    image = frame('C18', (-12.08, BUMPER + 4., 0.))
    for scan in (None, np.empty((0, 3)), np.ones((3, 1)), np.full((8, 3), np.nan)):
        assert not read(image, 'C18', scan)['valid']
    out_of_zone = np.array([[1.01, 2., 1.], [-1.1, 3., 1.], [0., 3., .02], [0., -1., 1.]])
    clear = read(frame('C18'), 'C18', out_of_zone)
    assert clear['valid'] and clear['kind'] is None and clear['points'] == 0
    assert not read(image * 0, 'C18', out_of_zone)['valid']


@pytest.mark.parametrize('camera', ENDS)
def test_end_scan_moves_with_the_gantry_in_either_direction(camera):
    from_px = pytest.importorskip('pxr.Usd')
    stage = from_px.Stage.CreateInMemory()
    stage.SetEditTarget(stage.GetSessionLayer())
    x, sign = ENDS[camera]
    for sample, initial in (('walk', 13.), ('sudden', 3.)):
        scene = ObstacleScene(stage, '/Simulation', camera, sample)
        for step in ((0., 5., 8.6) if sample == 'walk' else (0.,)):
            spec, scan = scene.move(sign * step)
            assert spec[0][1] == pytest.approx(sign * (5.8 + step))
            assert spec[0][2] == 4.65
            image = frame(camera, (x, sign * (BUMPER + initial + .22 - step), 0.))
            observed = read(image, camera, scan)
            assert observed['valid'] and observed['kind'] == 'person'
            assert observed['distance'] == pytest.approx(initial - step, abs=.05)
            assert observed['points'] > 10
            assert read(frame(camera), camera, scan)['kind'] == 'unknown'
            json.dumps(observed, allow_nan=False)
        stage.RemovePrim('/Simulation')
    scene = ObstacleScene(stage, '/Simulation', camera, 'box')
    _, scan = scene.move(0.)
    assert read(frame(camera), camera, scan)['kind'] == 'unknown'
    observed = read(frame(camera, red=True), camera, scan)
    assert observed['kind'] == 'box' and observed['distance'] == pytest.approx(4.70, abs=.02)
    stage.RemovePrim('/Simulation')
    scene = ObstacleScene(stage, '/Simulation', camera, 'clear')
    _, scan = scene.move(sign * 8.)
    observed = read(frame(camera), camera, scan)
    assert observed['valid'] and observed['distance'] is None and observed['points'] == 0
    assert not stage.GetRootLayer().dirty
