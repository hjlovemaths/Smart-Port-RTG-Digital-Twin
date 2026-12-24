"""Independent projection fixtures, sign contracts and simulated release tests."""

from io import BytesIO
from math import cos, radians, sin
from pathlib import Path
import sys

from PIL import Image, ImageDraw
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))

from sim2real_cpgs import Guidance, panel
from sim2real_cpgs_vision import read
from waigaoqiao_pavement_font import lettering


def fixture(along, across, yaw, truck, slot, omit=None):
    frame = Image.new('RGB', (1600, 900), (48, 60, 73))
    pen = ImageDraw.Draw(frame)
    c, s = cos(radians(yaw)), sin(radians(yaw))

    def pixel(y, x, z):
        ppm = 1600 / 27 * (26-1.32) / (26-z)
        return 800 + (along + c*y + s*x) * ppm, 450 + (across - s*y + c*x) * ppm

    def rect(y, x, length, width, z, color):
        pen.polygon([pixel(y + dy*length/2, x + dx*width/2, z)
                     for dy, dx in ((1,1), (1,-1), (-1,-1), (-1,1))], fill=color)

    for end in (-1, 1):
        for side in (-1, 1):
            if (end, side) != omit:
                rect(end * (5.7925 if slot == '40' else 2.7265), .84 * side, .34, .24, 3.901,
                     (11, 251, 241) if end == 1 else (245, 18, 227))
    cab = 8.55 - {'front': 3.066, 'rear': -3.066, '40': 0.}[slot]
    rect(cab, 0., .56, 1.84, 2.09, (214, 220, 222))
    for quad in lettering(truck, .43):
        pen.polygon([pixel(cab + v, u, 2.09) for u, v in quad], fill=(6, 9, 18))
    out = BytesIO()
    frame.save(out, format='JPEG', quality=86)
    return out.getvalue()


@pytest.mark.parametrize('slot', ('40', 'front', 'rear'))
@pytest.mark.parametrize('truck', ('Y100', 'XK100', 'AB678'))
@pytest.mark.parametrize('along,across,yaw', [(-3.45, .125, 1.4), (.32, -.15, -.84), (0., 0., 0.)])
def test_calibration_and_independent_id(slot, truck, along, across, yaw):
    result = read(fixture(along, across, yaw, truck, slot), 16, slot)
    assert result['frame'] == 16 and result['vehicle'] == truck
    assert result['longitudinal'] == pytest.approx(-100 * along, abs=2)
    assert result['lateral'] == pytest.approx(100 * across, abs=2)
    assert result['yaw'] == pytest.approx(yaw, abs=.2)
    assert len(result['polygon']) == len(result['target']) == 8
    assert all(0 < n < 1 for n in result['polygon'])


def test_partial_and_wrong_geometry_cannot_produce_a_lock():
    missing = fixture(.2, .1, 0., 'Y100', '40', omit=(1, -1))
    wrong = fixture(.2, .1, 0., 'Y100', 'front')
    for jpeg in (missing, wrong):
        result = read(jpeg, 9, '40')
        assert result['longitudinal'] is result['polygon'] is result['center'] is None
        assert not result['vehicle']


def test_blue_lane_paint_in_crane_shadow_does_not_hide_reflectors():
    with Image.open(BytesIO(fixture(-3.8, .09, 1.27, 'Y100', '40'))) as frame:
        # The edge of a blue-tinted stripe crosses the same columns as
        # the front reflector in the lower half of the camera's search area.
        ImageDraw.Draw(frame).rectangle((865, 543, 1020, 550), fill=(55, 114, 149))
        jpeg = BytesIO()
        frame.save(jpeg, format='JPEG', quality=90)
    result = read(jpeg.getvalue(), 21, '40')
    assert result['vehicle'] == 'Y100'
    assert result['longitudinal'] == pytest.approx(380, abs=2)


def test_led_output_contract():
    cases = {
        'standby': ('远控系统待机请注意安全', 'white', 'off'),
        'idle': ('远控作业无关人员禁入', 'white', 'off'),
        'guiding': ('5车道XK100后20尺箱引导中', 'red', 'green'),
        'aligned': ('5车道引导到位XK100请勿移动', 'orange', 'red'),
        'complete': ('5车道作业完成XK100请驶离', 'green', 'green'),
        'fault': ('故障暂停作业', 'red', 'red'),
    }
    for state, message in cases.items():
        assert panel(5, 'XK100', 'rear', state) == message
    assert panel(1, 'Y100', 'front', 'guiding')[0] == '1车道Y100前20尺箱引导中'
    assert panel(2, 'Y100', '40', 'guiding')[0] == '2车道Y10040尺箱引导中'


CENTER = dict(longitudinal=-5., lateral=1., yaw=.5, vehicle='Y100')


def test_verify_number_and_stability_before_arrival_then_departure():
    guide = Guidance(6, 'Y100', '40', 'auto')
    assert guide.update(CENTER, 0)['state'] == 'standby'
    assert guide.update(dict(CENTER, vehicle='XK100'), 9)['state'] == 'fault'
    for key, value in [('longitudinal', 5.1), ('lateral', -5.1), ('yaw', -.51)]:
        assert guide.update(dict(CENTER, **{key: value}), 10)['state'] == 'guiding'
    assert guide.update(CENTER, 11)['state'] == 'guiding'
    assert guide.update(CENTER, 11.25)['state'] == 'guiding'
    assert guide.update(CENTER, 11.5)['state'] == 'aligned'
    assert guide.update(dict(CENTER, longitudinal=None), 11.6)['state'] == 'fault'
    assert guide.completed_at is None
    for i in range(20):
        message = guide.update(CENTER, 12 + i * .25)
    assert message['state'] == 'complete'
    assert guide.position(22)[0] > 0
    assert guide.finished(28)


def test_no_visual_confirmation_never_grants_release():
    guide = Guidance(1, 'Y100', 'rear', 'complete')
    for i in range(30):
        assert guide.update(dict(CENTER, vehicle=''), i)['state'] == 'idle'
    assert guide.completed_at is None
