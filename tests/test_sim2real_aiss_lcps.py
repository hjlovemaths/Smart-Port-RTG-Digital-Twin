"""Pinhole fixtures project independent roof and lock planes into RGB frames."""

from math import radians, tan
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))
from sim2real_aiss_lcps import mounting, read


def _frame(camera, height, row_gap=.38, bay_gap=.40, missing=None):
    side, end, fov = mounting(camera)
    pixels = np.zeros((900, 1600, 3), dtype=np.uint8)
    f = 800 / tan(radians(fov / 2))
    if camera == 'STS-104':
        x, y, z = 3.865, -.003, 37.203
        row_z, bay_z = 7.898, 10.489
    else:
        x, y, z = (side*1.38, end*2.7, 19.7) if camera in ('C1', 'C2') else (side*1.51, end*3.15, height+2.55)
        row_z = bay_z = 5.037

    def mark(cx, cy, cz, color):
        scale = f / (z-cz)
        u, v = 800 + (cx-x)*scale, 450 - (cy-y)*scale
        d = scale*.1
        pixels[round(v-d):round(v+d), round(u-d):round(u+d)] = color

    for offset in (-.8, .8):
        if missing != 'head':
            mark(offset, end*2.6965, height+.57, (220, 10, 212))
        if missing != 'row':
            mark(side*(1.219+row_gap+.18), end*2+offset, row_z+.02, (0, 211, 227))
        if missing != 'bay':
            mark(offset, end*(3.029+bay_gap+.18), bay_z+.02, (10, 225, 10))
    return pixels


@pytest.mark.parametrize('camera', ['C1', 'C2', 'C4', 'C5', 'C6', 'C7'])
def test_approach_responds_to_both_measured_axes_and_roof_height(camera):
    for distance, value in [({'row_gap': .065}, '邻排过近'), ({'bay_gap': .065}, '邻贝过近')]:
        assert read(_frame(camera, 5.98, **distance), camera)['alarm'] is False
        alarm = read(_frame(camera, 5.20, **distance), camera)
        assert alarm['alarm'] is True and alarm['value'] == value
        assert len(alarm['boxes']) == 3
        for x, y, w, h in alarm['boxes']:
            assert 0 <= x < x+w <= 1 and 0 <= y < y+h <= 1
    assert read(_frame(camera, 4.95), camera)['alarm'] is False


def test_ship_envelope_changes_with_bay_distance_and_allows_overflight():
    camera = 'STS-104'
    low = read(_frame(camera, 6.55), camera)
    assert low['alarm'] is True and '前方' in low['detail']
    assert read(_frame(camera, 9.26), camera)['alarm'] is False
    near = read(_frame(camera, 9.26, bay_gap=.06), camera)
    assert near['alarm'] is True and '邻贝' in near['detail']
    assert float(dict(near['metrics'])['安全高度'].split()[0]) == pytest.approx(10.989, abs=.25)
    assert read(_frame(camera, 12.1, row_gap=-.51, bay_gap=.06), camera)['alarm'] is False


@pytest.mark.parametrize('camera', ['C2', 'C5', 'STS-104'])
@pytest.mark.parametrize('missing', ['head', 'row', 'bay'])
def test_partial_markers_never_clear_motion(camera, missing):
    pixels = _frame(camera, 9.26 if camera == 'STS-104' else 5.2, missing=missing)
    assert read(pixels, camera)['alarm'] is None
    assert read(np.zeros_like(pixels), camera)['alarm'] is None
