import asyncio
from itertools import groupby
import json
from pathlib import Path
import sys

import pytest

np = pytest.importorskip('numpy')
pytest.importorskip('pxr.Usd')
pytest.importorskip('starlette')
from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))
import sim2real_ship_scan as scan


@pytest.fixture(scope='module')
def scenes():
    return {name: scan.load_scene(name) for name in ('STS_08', 'STS_09', 'STS_10', 'STS_11')}


def _check_sweep(result):
    scene, frames = result['scene'], result['frames']
    phases = [key for key, _ in groupby(f['phase'] for f in frames)]
    assert phases[:3] == ['align', 'scan', 'return']
    align = [f for f in frames if f['phase'] == 'align']
    outward = [f for f in frames if f['phase'] == 'scan']
    back = [f for f in frames if f['phase'] == 'return']
    assert all(f['feet'] == 20 for f in align + outward + back)
    assert align[0]['gantry'] == scene['home']['gantry']
    assert align[-1]['velocity'] == [0, 0, 0]
    assert all(f['trolley'] == frames[0]['trolley'] for f in align)
    assert len({f['gantry'] for f in frames[len(align)-1:]}) == 1
    assert all(f['spreader'][1] == result['targetY'] for f in outward + back)
    assert all(f['velocity'][1] == 0 for f in outward + back)
    assert all(f['scanning'] and f['points'] for f in outward + back)
    assert all(not f['scanning'] and not f['points'] and not f['detections']
               for f in frames if f['phase'] not in ('scan', 'return'))
    assert frames[-1]['matched'] == back[-1]['matched'] > frames[0]['matched'] == 0
    assert frames[-1]['profile'] == back[-1]['profile']
    assert frames[-1]['neighbor'] == back[-1]['neighbor']
    assert outward[0]['spreader'][0] == back[-1]['spreader'][0] == result['scanStartX'] == -scene['beam']/2
    assert back[0]['spreader'][0] == result['scanEndX'] == scene['beam']/2
    assert all(a['trolley'] < b['trolley'] for a, b in zip(outward, outward[1:]+back[:1]))
    assert all(a['trolley'] > b['trolley'] for a, b in zip(back, back[1:]))
    assert [f['trolley'] for f in outward] == [f['trolley'] for f in reversed(back[1:])]
    speeds = [f['velocity'][0] for f in outward + back]
    assert max(np.abs(np.diff(speeds))) <= scan.BRAKE * result['period'] + .001
    assert outward[0]['velocity'] == back[0]['velocity'] == back[-1]['velocity'] == [0, 0, 0]
    assert outward[-1]['velocity'][0] > 0 > back[1]['velocity'][0]
    assert frames[-1]['velocity'] == [0, 0, 0]
    return phases[3:]


@pytest.mark.parametrize('crane,station,large,available', [
    ('STS_08', 17, 18, [13, 14, 15, 17, 18, 19]), ('STS_09', 29, 30, [29, 30]),
    ('STS_10', 39, 38, [39, 41]), ('STS_11', 45, 46, [45, 46, 47, 49, 50]),
])
def test_waisi_cranes_align_then_scan_both_directions_at_the_selected_bay(scenes, crane, station, large, available):
    scene = scenes[crane]
    assert scene['crane'] == crane and scene['defaultBay'] == station
    assert scene['cameraPath'].rsplit('/', 1)[0] == scene['sensorPath'].rsplit('/', 1)[0]
    assert 'EMX' in scene['sensorPath'] and 'DS2CD' in scene['cameraPath']
    assert len(scene['rows']) == 13 and len(scene['hangers']) == 4
    assert scene['origin'][2] + scene['spreaderOffset'][2] == pytest.approx(
        scene['home']['hoist'] - scene['deckWorldZ'], abs=1e-5)
    assert {'deck', 'cover', 'rail', 'walkway', 'coaming'} <= {o['kind'] for o in scene['obstacles']}
    assert all(a < b for o in scene['boxes'] + scene['obstacles'] for a, b in zip(o['min'], o['max']))

    result = scan.simulate({'crane': crane}, scene=scene)
    assert result['settings']['mode'] == 'scan' and result['settings']['row'] is None
    assert result['fov'] == {'gantry': [-10, 10], 'trolley': [-60, 60]}
    assert [b['number'] for b in result['scanBays']] == available
    assert _check_sweep(result) == ['complete']
    frames = result['frames']
    detected = {f['currentBay'] for f in frames if f['phase'] == 'scan' and f['recognized']}
    assert detected == {station, large}
    assert result['targetBay'] == station
    assert result['targetY'] == next(b['y'] for b in scene['bays'] if b['number'] == station)
    assert all(f['feet'] == 20 and f['landing'] is None for f in frames)
    assert all(f['spreader'][2] == result['settings']['travelHeight'] for f in frames)
    assert frames[-1]['trolley'] == frames[0]['trolley']
    for axis in ('gantry', 'trolley'):
        low, high = scene['limits'][axis]
        assert all(low - .001 <= f[axis] <= high + .001 for f in frames)
    assert all(abs(f['velocity'][1]) <= 1.2 for f in frames)
    assert any(f['points'] and f['detections'] for f in frames)


@pytest.mark.parametrize('bay,center,feet', [(17, 67.9, 20), (18, 71.05, 40), (19, 74.2, 20)])
def test_explicit_scan_bay_is_independent_of_the_previous_job_row(scenes, bay, center, feet):
    result = scan.simulate({'mode': 'scan', 'bay': bay, 'row': 0}, scene=scenes['STS_08'])
    assert result['targetBay'] == bay and result['targetY'] == center
    assert result['settings']['row'] is None
    assert _check_sweep(result) == ['complete']
    assert result['targetFeet'] == feet
    assert all(f['feet'] == 20 for f in result['frames'])
    if bay == 18:
        assert any(f['currentRow'] == 1 and f['recognizedBays'] == [17, 19] for f in result['frames'])


def test_large_bay_sweep_uses_retracted_cad_mask_then_extends_unloaded(scenes, monkeypatch):
    widths = []
    original = scan.Sensor.sample

    def sample(sensor, origin, low, high):
        widths.append(high[1] - low[1])
        return original(sensor, origin, low, high)

    monkeypatch.setattr(scan.Sensor, 'sample', sample)
    result = scan.simulate({'mode': 'landing', 'bay': 17, 'row': 0}, scene=scenes['STS_08'])
    assert _check_sweep(result) == ['position', 'lower', 'landed']
    assert result['targetBay'] == 18 and result['targetFeet'] == 40
    assert result['targetY'] == pytest.approx(71.05)
    assert len(widths) == sum(f['scanning'] for f in result['frames'])
    assert np.allclose(widths, 6.397093, atol=.001)
    assert all(f['feet'] == 40 for f in result['frames'] if f['phase'] in ('position', 'lower', 'landed'))


def test_locked_scans_can_cover_a_large_bay_without_telescoping_under_load(scenes):
    scene = scenes['STS_08']
    result = scan.simulate({'bay': 18, 'locked': True}, scene=scene)
    assert result['targetFeet'] == 40 and _check_sweep(result) == ['complete']
    assert all(f['feet'] == 20 for f in result['frames'])
    with pytest.raises(scan.InvalidSettings, match='闭锁'):
        scan.simulate({'mode': 'landing', 'bay': 17, 'row': 0, 'locked': True}, scene=scene)


def test_laser_angular_coverage_is_wide_across_beam_and_narrow_along_gantry():
    sensor = scan.Sensor({'boxes': [], 'cameraOffset': [0, 0, 0],
                          'obstacles': [{'min': [-100, -100, -1], 'max': [100, 100, 0]}]})
    origin = np.array([0., 0., 10.])
    points, _, _ = sensor.sample(origin, [50, 50, 3], [51, 51, 4])
    delta = points - origin
    angles = np.degrees(np.arctan2(delta[:, :2], -delta[:, 2, None]))
    assert len(points) == 121 * 21
    assert angles.min(axis=0) == pytest.approx([-60, -10])
    assert angles.max(axis=0) == pytest.approx([60, 10])


@pytest.mark.parametrize('station', [39, 41])
def test_sts10_can_scan_but_cannot_align_locks_with_the_large_bay(scenes, station):
    scene = scenes['STS_10']
    assert any(b['number'] == station and b['reachable'] for b in scene['bays'])
    with pytest.raises(scan.InvalidSettings, match='行程'):
        scan.simulate({'mode': 'landing', 'crane': 'STS_10', 'bay': station, 'row': 12}, scene=scene)
    with pytest.raises(scan.InvalidSettings):
        scan.simulate({'crane': 'STS_10', 'bay': 40}, scene=scene)


def test_roof_first_return_hides_lower_box_and_spreader_masks_both_sensors():
    sensor = scan.Sensor({
        'boxes': [{'min': [-1, -1, 2], 'max': [1, 1, 3]}, {'min': [-1, -1, 4], 'max': [1, 1, 5]}],
        'obstacles': [], 'cameraOffset': [0, 0, 0],
    })
    origin = np.array([0., 0., 10.])
    points, tops, detections = sensor.sample(origin, [10, 10, 6], [11, 11, 7])
    assert len(points) > 0 and np.allclose(points[:, 2], 5)
    assert tops == {1} and [d['index'] for d in detections] == [1]
    points, tops, detections = sensor.sample(origin, [-1, -1, 6], [1, 1, 7])
    assert not len(points) and not tops and not detections


@pytest.mark.parametrize('mode,bay,side,reason', [('scan', 17, 1, '相邻贝'), ('landing', 13, 0, '当前贝')])
def test_lock_state_changes_low_travel_protection_in_both_modes(scenes, mode, bay, side, reason):
    scene = scenes['STS_08']
    params = {'mode': mode, 'bay': bay, 'row': 12, 'travelHeight': 10}
    empty = scan.simulate(params, scene=scene)['frames']
    loaded = scan.simulate({**params, 'locked': True}, scene=scene)['frames']
    assert empty[-1]['phase'] == ('complete' if mode == 'scan' else 'landed')
    assert all(f['feet'] == 20 for f in loaded)
    assert loaded[0]['protection'] == pytest.approx(10 - 2.591)
    assert loaded[-1]['phase'] == 'blocked' and reason in loaded[-1]['reason']
    assert loaded[-1]['distances'][side] == pytest.approx(1, abs=.001)
    assert loaded[-1]['trolleyLimit'] == 0 and loaded[-1]['velocity'] == [0, 0, 0]
    assert not loaded[-1]['points'] and not loaded[-1]['scanning']
    assert all(f['spreader'][2] == 10 for f in loaded)


def test_soft_landing_only_after_full_return_and_row_positioning(scenes):
    # Approach the top of the three-high 20 ft stack, carrying one container.
    result = scan.simulate({'mode': 'landing', 'bay': 17, 'locked': True}, scene=scenes['STS_08'])
    assert _check_sweep(result) == ['position', 'lower', 'landed']
    assert result['targetBay'] == 17 and result['settings']['row'] == 1
    landed = result['frames'][-1]
    assert landed['phase'] == 'landed' and landed['feet'] == 20
    assert landed['spreader'][2] == pytest.approx(.125 + 4 * 2.591, abs=.001)
    lower = [f for f in result['frames'] if f['phase'] == 'lower']
    assert lower[0]['hoistLimit'] == result['settings']['hoistSpeed']
    assert 0 < lower[-1]['hoistLimit'] < lower[0]['hoistLimit']
    assert all(a['landing'] >= b['landing'] >= 0 and a['hoistLimit'] >= b['hoistLimit']
               for a, b in zip(lower, lower[1:]))


def test_slowest_job_can_run_past_512_samples(scenes):
    result = scan.simulate({'mode': 'landing', 'bay': 17, 'row': 6, 'trolleySpeed': 1,
                            'hoistSpeed': .5, 'travelHeight': 21}, scene=scenes['STS_08'])
    assert _check_sweep(result) == ['position', 'lower', 'landed']
    assert len(result['frames']) > 512
    assert result['frames'][-1]['spreader'] == pytest.approx([-7.65, 67.9, .125], abs=.001)


def test_neighbor_above_empty_slot_stops_descent_before_contact(scenes):
    scene = scenes['STS_08']
    result = scan.simulate({'mode': 'landing', 'bay': 17, 'row': 7, 'clearance': 1.5}, scene=scene)
    last = result['frames'][-1]
    index = next(i for i, r in enumerate(scene['rows']) if r['number'] == 7)
    assert last['profile'][index] == pytest.approx(.125)
    assert last['neighbor'][index] == pytest.approx(7.898)
    assert last['phase'] == 'blocked' and '相邻贝' in last['reason']
    assert last['velocity'] == [0, 0, 0] and last['landing'] > 0
    assert last['protection'] == pytest.approx(last['neighbor'][index] + 1.5, abs=.001)


@pytest.mark.parametrize('field,low,high', [
    ('trolleySpeed', 1, 4), ('hoistSpeed', .5, 2), ('travelHeight', 6, 21), ('clearance', .2, 3),
])
def test_settings_require_finite_numbers_inclusive_of_both_endpoints(field, low, high):
    for value in (low, high):
        assert scan._settings({field: value})[field] == value
    for value in (low - .01, high + .01, True, str(low), float('nan'), float('inf')):
        with pytest.raises(scan.InvalidSettings):
            scan._settings({field: value})


@pytest.mark.parametrize('payload', [
    [], {'crane': 'STS_12'}, {'locked': 1}, {'unknown': 5}, {'row': False}, {'bay': 17.0},
    {'bay': 99}, {'mode': 'landing', 'row': -1}, {'bay': 21}, {'mode': 'cross'}, {'mode': None},
])
def test_reject_unknown_parameters_unsafe_types_and_unreachable_jobs(scenes, payload):
    with pytest.raises(scan.InvalidSettings):
        scan.simulate(payload, scene=scenes['STS_08'])


@pytest.mark.parametrize('chunks,status', [
    ([b'{'], 400), ([b'{"crane":"STS_07"}'], 400), ([b' ' * 4094, b'{} '], 413),
])
def test_bad_request_has_private_json_error(chunks, status):
    parts = iter(chunks)

    async def receive():
        part = next(parts, b'')
        return {'type': 'http.request', 'body': part, 'more_body': bool(part)}

    request = Request({'type': 'http', 'method': 'POST'}, receive)
    response = asyncio.run(scan.handle(request))
    assert response.status_code == status and json.loads(response.body)['detail']
    assert 'no-store' in response.headers['cache-control']
