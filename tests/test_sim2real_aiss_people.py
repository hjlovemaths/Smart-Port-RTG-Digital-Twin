"""Exercise PPE appearance and camera geometry with independent JPEG pixels."""

from io import BytesIO
from math import radians, tan
from pathlib import Path
import sys

import numpy as np
from PIL import Image, ImageDraw
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))

from sim2real_aiss_people import optics, read


CAMERAS = ('C4', 'C5', 'C6', 'C7', 'C8', 'C9', 'C18', 'C19', 'C20', 'C21', 'C22', 'C23')


def sample(camera, offsets=(0.,), jacket=True, helmet=True, across=0.):
    image = Image.new('RGB', (1600, 900), (117, 119, 122))
    draw = ImageDraw.Draw(image)
    draw.line((0, 92, image.width, 92), (255, 202, 38), width=22)
    # A shadowed yellow runway stripe crossing behind the helmet in C20.
    draw.line((800, 0, 800, 450), (81, 105, 40), width=17)
    eye, aim, up, fov = optics(camera)
    forward = np.subtract(aim, eye)
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, up)
    right /= np.linalg.norm(right)
    down = np.cross(forward, right)
    for dx in offsets:
        for paint, z, radius, color in ((jacket, 1.30, .227, '#F1621A'), (helmet, 1.73, .134, '#A4EA16')):
            if paint:
                ray = np.subtract((aim[0] + across, aim[1], z), eye) + right * dx
                scale = image.width / (2 * tan(radians(fov / 2)) * (forward @ ray))
                x, y = .5 * image.width + scale * (right @ ray), .5 * image.height + scale * (down @ ray)
                r = radius * scale
                draw.ellipse((x - r, y - r, x + r, y + r), color)
    output = BytesIO()
    image.save(output, 'JPEG', quality=80)
    return np.asarray(Image.open(output))


@pytest.mark.parametrize('camera', CAMERAS)
def test_worker_from_pixels_at_all_camera_angles(camera):
    left = read(sample(camera, (-.61,)), camera)
    right = read(sample(camera, (.53,)), camera)
    assert left['alarm'] is right['alarm'] is True
    assert left['boxes'][0][0] < right['boxes'][0][0]
    assert left['metrics'] != right['metrics']
    for x, y, w, h in (*left['boxes'], *right['boxes']):
        assert 0 <= x < x + w <= 1 and 0 <= y < y + h <= 1
    assert read(sample(camera, ()), camera)['alarm'] is False


def test_two_workers_and_unrelated_colour_patches():
    assert len(read(sample('C22', (-1., 1.)), 'C22')['boxes']) == 2
    for partial in (sample('C22', helmet=False), sample('C22', jacket=False)):
        assert not read(partial, 'C22')['boxes']
    assert read(np.zeros((540, 960, 3), dtype=np.uint8), 'C22')['alarm'] is None


def test_spreader_excludes_people_outside_trolley_rectangle():
    assert read(sample('C4', across=-1.45), 'C4')['alarm'] is True
    assert read(sample('C4', across=-2.2), 'C4')['alarm'] is False


def test_helmet_separates_from_shadowed_wheel_path():
    assert read(sample('C20'), 'C20')['alarm'] is True
