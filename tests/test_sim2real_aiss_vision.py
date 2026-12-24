"""Independent JPEG fixtures for the RTG220 side and top cameras."""

from io import BytesIO
from math import radians, tan
from pathlib import Path
import sys

import numpy as np
from PIL import Image, ImageDraw
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))

from sim2real_aiss_vision import optics, read


def _encode(image):
    data = BytesIO()
    image.save(data, format='JPEG', quality=85)
    return np.asarray(Image.open(data))


def _side(camera, *, rise=.50, bed=0., cab=None, locks=0, width=1600, hide_corner=False):
    image = Image.new('RGB', (width, width*9//16), '#354253')
    draw = ImageDraw.Draw(image)
    sign = 1 if camera in ('C14', 'C15') else -1
    focal = width / (2*tan(radians(51)))

    def rect(x, y, z, length, height, color):
        k = focal / (2.5 + x)
        u = width/2 + sign*(.83+y)*k
        v = image.height/2 + (1.6-z)*k
        draw.rectangle([u-length*k/2, v-height*k/2, u+length*k/2, v+height*k/2], color)

    # Rust-red cargo in the background can be seen only through a gap.
    for offset in (-1.13, 1.13):
        rect(offset, -.105, 1.11+rise, .12, .13, '#a34535')
    if cab is not None:
        rect(-1.005, cab+.072, 1.59, .144, .70, '#c52718')
    rect(-1.24, -.105, 1.115+bed, .236, .18, '#0ca9ba')
    if not hide_corner:
        rect(-1.238, -.105, 1.320+rise, .194, .146, '#efce0a')
    for i, offset in enumerate((-1.13, 1.13)):
        if i < locks:
            rect(offset, -.105, 1.132+rise, .085, .09, '#aa1509')
            rect(offset, -.105, 1.066+rise, .12, .065, '#bf2606')
    return _encode(image)


@pytest.mark.parametrize('camera,feet', [('C15', 20), ('C16', 20), ('C14', 40), ('C17', 45)])
def test_side_camera_metrics_and_loss_of_feature(camera, feet):
    for gap in (.23, .38, .42, .67):
        result = read(_side(camera, cab=gap), 'clearance', camera, feet)
        assert result['alarm'] is (gap < .40)
        assert float(result['metrics'][0][1].split()[0]) == pytest.approx(100*gap, abs=1)
    assert read(_side(camera, rise=0), 'lift', camera, feet)['alarm'] is None
    assert read(_side(camera, rise=.20), 'lift', camera, feet)['alarm'] is False
    assert read(_side(camera, rise=.08, bed=.08), 'lift', camera, feet)['alarm'] is True
    obscured = _side(camera, cab=.23, hide_corner=True)
    for task in ('clearance', 'lift', 'locks'):
        assert read(obscured, task, camera, feet)['alarm'] is None


@pytest.mark.parametrize('count', range(5))
def test_lock_count_requires_both_synchronized_views(count):
    here = _side('C15', locks=(count+1)//2)
    other = _side('C16', locks=count//2, width=960)
    result = read(here, 'locks', 'C15', 20, other)
    assert [key for key, _ in result['metrics']] == ['C16 本端', 'C15 对端']
    assert result['alarm'] is bool(count)
    assert len(result['boxes']) == (count+1)//2
    assert sum(int(v.split()[0]) for _, v in result['metrics']) == count
    for missing in (None, _side('C16', rise=.13), np.zeros_like(other)):
        assert read(here, 'locks', 'C15', 20, missing)['alarm'] is None


@pytest.mark.parametrize('camera', ['C1', 'C2', 'C8', 'C9', 'C22'])
def test_roof_seam_needs_two_end_beams(camera):
    eye, aim, up, fov = optics(camera, 40)
    direction = np.subtract(aim, eye)
    direction /= np.linalg.norm(direction)
    right = np.cross(direction, up)
    right /= np.linalg.norm(right)
    basis = np.stack([right, np.cross(direction, right), direction])
    image = Image.new('RGB', (1600, 900), '#103879')
    draw = ImageDraw.Draw(image)

    def beam(y, color):
        points = []
        for x, dy in ((-1., -.062), (-1., .062), (1., .062), (1., -.062)):
            u, v, depth = basis @ (np.subtract(aim, eye) + [x, y+dy, 0])
            k = 800 / (depth*tan(radians(fov/2)))
            points.append((800+u*k, 450+v*k))
        draw.polygon(points, fill=color)

    assert read(_encode(image), 'twin', camera, 40)['alarm'] is None
    for y in np.arange(-1., 1., .22):
        beam(y, '#153d88')
    beam(-.37, '#d7dbdf')
    assert read(_encode(image), 'twin', camera, 40)['alarm'] is False
    beam(-.21, '#101317')
    beam(-.05, '#d7dbdf')
    assert read(_encode(image), 'twin', camera, 45)['alarm'] is True
