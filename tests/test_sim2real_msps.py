"""Reproducible measurements, independent checks and satellite handover."""

import json
from math import atan2, degrees, hypot
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))

from sim2real_msps import sample


POSE = dict(gantry=80.8, trolley=-5.026, hoist=9.7, offset=-.02, heading=1.7, bay='015')


def test_tick_replay_and_rtk_lever_arm_correction():
    row = sample(19, **POSE)
    assert row['tick'] == 19 and row['simulated'] and row['bay'] == '015'
    assert row == json.loads(json.dumps(row, allow_nan=False))
    assert sample(20, **POSE)['antennas'] != row['antennas']
    assert sample(19, **POSE) == row
    assert row['baseline'] == pytest.approx(hypot(23.7, 7.3))
    a, b = row['antennas']['RTK1'], row['antennas']['RTK2']
    yaw = degrees(atan2(b['along'] - a['along'], b['across'] - a['across']) - atan2(7.3, 23.7))
    assert row['heading']['sources']['RTK'] == pytest.approx(yaw)
    assert yaw == pytest.approx(POSE['heading'], abs=.25)
    for coord, axis in [('along', 'gantry'), ('across', 'offset')]:
        raw_center = (a[coord] + b[coord]) / 2
        sources = row[axis]['sources']
        assert (sources['RTK1'] + sources['RTK2']) / 2 == pytest.approx(raw_center)
        assert raw_center == pytest.approx(POSE[axis], abs=.05)
    station = (a['along'] + b['along']) / 2
    lo, hi = sorted((station, row['assist']['fused']))
    assert lo < row['gantry']['fused'] < hi


def test_no_satellite_data_survives_outage_and_relock_restores_fusion():
    normal = sample(39, **POSE)
    fallback = sample(39, **POSE, outage=True)
    assert fallback['outage'] and fallback['coarse']
    assert fallback['antennas'] == {'RTK1': None, 'RTK2': None}
    for key in ('assist', 'trolley', 'hoist'):
        assert fallback[key] == normal[key]
    for key in ('gantry', 'offset'):
        assert fallback[key]['sources']['RTK1'] is fallback[key]['sources']['RTK2'] is None
    assert fallback['heading']['sources']['RTK'] is None
    assert fallback['gantry']['fused'] == fallback['assist']['fused']
    for key in ('offset', 'heading'):
        assert fallback[key]['fused'] == normal[key]['sources']['corner']
        assert fallback[key]['limit'] is fallback[key]['ok'] is None
    restored = sample(40, **POSE)
    assert not restored['coarse'] and not restored['outage']
    assert restored['gantry']['sources']['RTK1'] is not None
    assert restored['gantry']['fused'] != restored['assist']['fused']


def test_external_vision_replaces_only_the_bay_reading_and_errors_are_not_clipped():
    primary = sample(6, **POSE)
    bad_mark = sample(6, **POSE, vision=0.)
    assert bad_mark['antennas'] == primary['antennas']
    assert bad_mark['trolley'] == primary['trolley']
    for key in ('gantry', 'assist'):
        assert bad_mark[key]['sources']['bay'] == 0.
        assert bad_mark[key]['sources']['corner'] == primary[key]['sources']['corner']
        assert bad_mark[key]['error'] == pytest.approx(bad_mark[key]['fused'] - POSE['gantry'])
        assert bad_mark[key]['limit'] == .050 and not bad_mark[key]['ok']


@pytest.mark.parametrize('key,check,limit', [('trolley', 'radar', .020), ('hoist', 'L5', .060)])
def test_auxiliary_range_checks_never_replace_absolute_encoders(key, check, limit):
    checks = set()
    for tick in range(120):
        result = sample(tick, **POSE)[key]
        assert result['fused'] == result['sources']['encoder']
        assert result['checkError'] == result['sources'][check] - result['fused']
        assert result['checkOk'] == (abs(result['checkError']) <= limit)
        assert result['ok'] == (abs(result['fused'] - POSE[key]) <= limit)
        checks.add(result['checkOk'])
    assert checks == {True, False}


def test_heading_residual_and_fusion_wrap_at_180_degrees():
    for tick in range(24):
        angle = sample(tick, **dict(POSE, heading=179.99))['heading']
        assert abs(angle['error']) < .5
        assert -180. <= angle['fused'] <= 180.


@pytest.mark.parametrize('override', [dict(vision=float('nan')), dict(gantry=float('inf')), dict(tick=-1)])
def test_invalid_samples_are_rejected(override):
    with pytest.raises(ValueError):
        sample(**{**POSE, 'tick': 2, **override})
