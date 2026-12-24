"""Pixel-only tests for the simulated door station and its four-view decision."""

from io import BytesIO
from math import cos, radians, sin
from pathlib import Path
import sys

from PIL import Image, ImageDraw
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))

from sim2real_airs_camera import DECK, LANE, PRODUCT_TO_CROP, projection
from sim2real_airs_door import DoorReader, door_motion


def sample(camera, angle=None):
    # Independent pinhole raster of both trim strips, including gaps for
    # the locks. The reader receives JPEG bytes, never the angle or end.
    image = Image.new('L', (1600, 900), 28)
    if angle is not None:
        pen = ImageDraw.Draw(image)
        end = 1 if camera in ('C4', 'C7') else -1
        view = projection(camera)
        for side, turn in ((1, radians(angle)), (-1, 0)):
            for lo, hi in ((.03, .127), (.227, .562), (.662, 1.094)):
                corners = []
                for x, y in ((lo, -.0045), (hi, -.0045), (hi, .0285), (lo, .0285)):
                    dx, dy = side * x - 1.128, y - .032
                    u, v, w = view @ [LANE + end * (1.128 + dx * cos(turn) - dy * sin(turn)),
                                     end * (.032 + dx * sin(turn) + dy * cos(turn)), DECK + 2.48, 1]
                    corners.append((image.width * u / w, image.height * v / w))
                pen.polygon(corners, fill=126)
    out = BytesIO()
    image.save(out, format='JPEG', quality=80)
    return out.getvalue()


@pytest.mark.parametrize('cam', ['C4', 'C5', 'C6', 'C7'])
@pytest.mark.parametrize('angle', [0, 1, 3, 4, 24, 60])
def test_angle_from_video_and_strict_threshold(cam, angle):
    result = DoorReader(cam).read(sample(cam, angle), 42)
    assert result['direction'] == ('left' if cam in ('C4', 'C7') else 'right')
    assert result['angle'] == angle
    assert result['alarm'] is (angle > 3)
    assert result['code'] == ('E201' if angle > 3 else '')
    assert result['value'] == ('异常打开' if angle > 3 else '已打开' if angle else '已关闭')
    assert result['source'] == cam and result['frame'] == 42 and result['crop']
    x, y, w, h = result['box']
    x1, y1, x2, y2 = result['line']
    assert 0 < x < min(x1, x2) <= max(x1, x2) < x + w < 1
    assert 0 < y < min(y1, y2) <= max(y1, y2) < y + h < 1


def test_product_number_and_direction_survive_crop_selection_and_fusion():
    reader = DoorReader('C4', calibration=PRODUCT_TO_CROP)
    current = reader.read(sample('C6', 4), 10)
    assert (current['source'], current['direction'], current['angle']) == ('C4', 'left', 4)
    assert current['box'] and current['line']
    peer = reader.read(sample('C6'), 11, {'C5': sample('C7', 24)})
    assert (peer['source'], peer['direction'], peer['angle']) == ('C5', 'right', 24)
    assert peer['box'] is None and peer['line'] is None


def test_missing_door_is_not_closed_and_other_lens_cannot_place_an_overlay():
    reader = DoorReader('C4')
    blank = sample('C4')
    unknown = reader.read(blank, 12)
    assert unknown['angle'] is None and not unknown['value'] and unknown['direction'] == 'none'
    for frame in (15, 16):
        result = reader.read(blank, frame, {'C5': sample('C5', 4), 'C6': sample('C6', 3)})
        assert result['alarm'] and result['crop'] and result['direction'] == 'right'
        assert result['source'] == 'C5' and result['frame'] == frame
        assert result['angle'] == 4 and result['line'] is None and result['box'] is None
    assert reader.read(blank, 17)['angle'] is None
    assert reader.read(blank, 18, {'C6': sample('C6', 0)})['angle'] == 0


def test_truck_stop_does_not_freeze_the_hinge_or_reuse_the_peak():
    assert door_motion(0, 24, True, False, False)[0] < 0
    cycle = [door_motion(t, 24, True, True, True) for t in (3, 5, 7, 10, 12, 17)]
    assert all(delta == 0 and phase == 'inspect' for delta, _, phase in cycle)
    assert [angle for _, angle, _ in cycle] == [3, 13.5, 24, 13.5, 3, 24]
    for tick in range(3601):
        t = tick / 60
        assert 3 <= door_motion(t, 24, True, True, True)[1] <= 24
        for fixed in (0, 1, 2, 3):
            assert door_motion(t, fixed, True, False, True)[1] == fixed
    assert door_motion(13, 3, True, False, True)[2] == 'depart'
    assert door_motion(13, 3, True, False, False)[2] == 'inspect'
    assert door_motion(13, 24, False, True, True) == (0., 24, 'inspect')
