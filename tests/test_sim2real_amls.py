"""AMLS pixel projections, limits and simulated interlocks, independent of Kit."""

from io import BytesIO
from math import atan, cos, degrees, radians, sin, tan
from pathlib import Path
import sys

from PIL import Image, ImageDraw
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))

from sim2real_amls import Exercise, STOPS, corner_errors
from sim2real_amls_vision import Calibration, Measurement, read, read_target


TARGET = (.024, -.027, .46)
SPREADER = (-.202, .168, -1.18)


def project(feet, place, yard, gap, missing=False):
    """Draw from independent metric points. Simulate a cable across tag 1."""
    image = Image.new('RGB', (1440, 810), (62, 79, 106))
    pen = ImageDraw.Draw(image)
    reach = 5.996 if feet == 40 else 2.929
    tool_arm = 1.18 if feet == 40 else .70
    arm = 2.30 if yard else 1.76
    mount = 1.12 + 2.591 * place
    surface = (2.50 if yard else 3.92) if place else .03
    eye = (9.722 if place else 7.131) if yard else (16.121 if place else 13.53)
    span = max((reach+1.04) / (eye-mount-1.55), 4.97 / (eye-surface))
    cal = Calibration(feet, 2*degrees(atan(span)), eye, surface, mount, arm, 1.8, tool_arm)
    focal = 720 / tan(radians(cal.fov/2))

    def tags(pose, height, x, y, color):
        s, c = sin(radians(pose[2])), cos(radians(pose[2]))
        ppm = focal / (eye-height)
        for sx, sy in ((-1, -1), (-1, 1), (1, -1), (1, 1)):
            if missing and sx == sy == 1:
                continue
            u = 720 - ppm*(pose[1] + sx*x*s + sy*y*c)
            v = 405 - ppm*(pose[0] + sx*x*c - sy*y*s)
            pen.rectangle((u-.12*ppm, v-.1*ppm, u+.12*ppm, v+.1*ppm), fill=color)
            if sx == sy == -1:
                pen.rectangle((u-.2*ppm, v-.025*ppm, u+.2*ppm, v+.025*ppm), fill=(19, 21, 24))

    tags(TARGET, surface, arm, 1.8, (10, 235, 244))
    tags(SPREADER, mount+gap, tool_arm, reach, (235, 6, 215))
    out = BytesIO()
    image.save(out, format='JPEG', quality=87)
    return read(out.getvalue(), 47, cal)


@pytest.mark.parametrize('feet', (20, 40))
@pytest.mark.parametrize('place', (True, False))
@pytest.mark.parametrize('yard', (True, False))
@pytest.mark.parametrize('gap', (1.32, .25, 0.))
def test_independent_corner_detection(feet, place, yard, gap):
    obs = project(feet, place, yard, gap)
    assert obs and obs.frame == 47 and len(obs.markers) == 8
    assert obs.target[:2] == pytest.approx(TARGET[:2], abs=.012)
    assert obs.spreader[:2] == pytest.approx(SPREADER[:2], abs=.012)
    assert abs(obs.spreader[2] - SPREADER[2]) < .15
    assert abs(obs.height-gap) < .075


def test_missing_reflector_never_authorizes_motion():
    assert project(20, True, False, .5, missing=True) is None
    demo = Exercise('auto', 'internal', 'pick', 20, 1, 'normal', 1, TARGET)
    before = demo.motion
    for _ in range(50):
        demo.step(.1, None)
    assert demo.motion == before and demo.phase == 'locate'
    assert demo.report(5, 2, None, True)['status'] == 'waiting'


@pytest.mark.parametrize(('feet', 'reach'), ((20, 3.12), (40, 6.370761)))
def test_ground_line_centres_ignore_adjacent_slot(feet, reach):
    image = Image.new('RGB', (1440, 810), (91, 91, 91))
    draw = ImageDraw.Draw(image)
    ppm = 67
    calibration = Calibration(feet, 2 * degrees(atan(720 / (ppm * 17.487))),
                              17.495, .008, 3.711, 1.268, reach, .70, True)
    for sx in (-1, 1):
        for sy in (-1, 1):
            u, v = 720 + sy * reach * ppm, 405 + sx * 1.268 * ppm
            for offset, direction in ((0, sx), (sx * .29 * ppm, -sx)):
                draw.line((u, v + offset, u - sy * .43 * ppm, v + offset),
                          fill=(230, 164, 24), width=4)
                draw.line((u, v + offset, u, v + offset - direction * .46 * ppm),
                          fill=(230, 164, 24), width=4)
    out = BytesIO()
    image.save(out, format='JPEG', quality=93)
    result = read_target(out.getvalue(), calibration)
    assert result and result[0][:2] == pytest.approx((0., 0.), abs=.012)
    assert abs(result[0][2]) < .15


@pytest.mark.parametrize('defect', (None, 'missing', 'one stroke', 'solid patch'))
def test_40ft_landing_needs_four_complete_corners_in_shadow(defect):
    image = Image.new('RGB', (1152, 648), (22, 38, 54))
    draw = ImageDraw.Draw(image)
    ppm = 57.273
    reach = 3.12 + 6.501522 / 2
    calibration = Calibration(40, 2 * degrees(atan(576 / (ppm * 17.487))),
                              17.495, .008, 3.711, 1.268, reach, 1.18, True)
    for sx in (-1, 1):
        for sy in (-1, 1):
            u, v = 576 + sy * reach * ppm, 324 + sx * 1.268 * ppm
            shadow = (sx, sy) != (1, 1)
            paint = (75, 87, 38) if shadow else (231, 207, 39)
            # Both 20 ft bays retain their inner corners. A strong seam
            # must never substitute for a missing outer corner.
            seam = 576 + sy * (reach - 2 * 3.12) * ppm
            draw.line((seam+sy*26, v, seam, v, seam, v-sx*25), fill=(231, 207, 39), width=4)
            if (sx, sy) == (-1, -1) and defect:
                if defect == 'one stroke':
                    draw.line((u, v, u+26, v), fill=paint, width=5)
                elif defect == 'solid patch':
                    draw.rectangle((u, v, u+25, v+25), fill=paint)
                continue
            draw.line((u-sy*26, v, u, v, u, v-sx*25), fill=paint, width=4)
    out = BytesIO()
    image.save(out, format='JPEG', quality=90)
    result = read_target(out.getvalue(), calibration)
    if defect:
        assert result is None
    else:
        assert result and result[0][:2] == pytest.approx((0., 0.), abs=.012)
        assert abs(result[0][2]) < .15


def run(demo):
    events = []
    for i in range(450):
        measured = Measurement(i, TARGET, demo.pose, demo.gap, [], [])
        demo.step(.075, measured)
        report = demo.report(i, i, measured, False)
        if not events or events[-1]['phase'] != report['phase']:
            events.append(report)
        if report['status'] in ('success', 'fault'):
            return events
    raise AssertionError(demo.phase)


@pytest.mark.parametrize('task', ('plan', 'auto', 'landing'))
@pytest.mark.parametrize('operation', ('pick', 'place'))
def test_normal_sequence(task, operation):
    demo = Exercise(task, 'yard', operation, 40, 3, 'normal', 3, TARGET)
    events = run(demo)
    result = events[-1]
    assert result['status'] == 'success'
    if task == 'plan':
        assert demo.gap == 1.32 and not any(demo.contact)
    else:
        assert result['locked'] == (operation == 'pick')
        assert result['gap'] == (0 if task == 'landing' else 1080)
        assert result['stage'] == 4


@pytest.mark.parametrize('sample', STOPS)
@pytest.mark.parametrize('attempts', (1, 2, 3))
def test_contact_faults_and_retry_limit(sample, attempts):
    demo = Exercise('landing', 'external', 'place', 20, 1, sample, attempts, TARGET)
    events = run(demo)
    fail = next(e for e in events if e['reason'])
    assert fail['reason'] == STOPS[sample][1] and fail['locked']
    assert not all(fail['contact'])
    if attempts == 1:
        assert events[-1]['status'] == 'fault' and demo.attempt == 1
    else:
        assert fail['status'] == 'retry'
        assert events[-1]['status'] == 'success' and demo.attempt == 2


def test_rotation_can_miss_a_socket_with_a_perfect_center():
    pose = (*TARGET[:2], TARGET[2]+.25)
    assert max(corner_errors(pose, TARGET, 40)) > .020
    assert max(corner_errors(pose, TARGET, 20)) < .020


def test_contact_switches_veto_bad_visual_fit():
    demo = Exercise('landing', 'yard', 'pick', 40, 2, 'normal', 1, (.06, -.02, 1.1))
    assert run(demo)[-1]['status'] == 'fault'
    assert not demo.attached


def test_delayed_video_neither_grants_nor_consumes_an_attempt():
    demo = Exercise('landing', 'yard', 'place', 40, 4, 'normal', 1, TARGET)
    for i in range(200):
        demo.step(.1, Measurement(i, TARGET, demo.pose, demo.gap, [], []))
        if demo.phase == 'seat':
            break
    assert demo.phase == 'seat'
    for i in range(35):
        demo.step(.1, Measurement(300+i, TARGET, demo.pose, .45, [], []))
    assert demo.phase == 'seat' and demo.attached and not any(demo.contact)
    current = Measurement(400, TARGET, demo.pose, 0., [], [])
    for _ in range(25):
        demo.step(.1, current)
    assert demo.phase == 'seat' and demo.attached
    assert run(demo)[-1]['status'] == 'success'
    assert not demo.attached
