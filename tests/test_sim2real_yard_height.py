"""YPSS height alarms from simulated LiDAR, including blind and trial stacks."""

from copy import deepcopy
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))

from sim2real_yard_cloud import sample_cloud
from sim2real_yard_height import height_challenge, height_report


def slot(row, x, height, floor=-.035):
    return dict(row=row, position=[x, 0., floor + height], height=height,
                tier=1 if height else 0, feet=20 if height else 0)


def yard(*rows):
    return dict(rigAxis=[0., 1.], trolley=[0., 0., 17.624], bay=15,
                bays=[dict(bay=15, rows=rows)])


@pytest.mark.parametrize('height, alarm', [(17.599, False), (17.6, True), (17.601, True)])
def test_inclusive_threshold_measured_from_local_ground_not_global_z_or_tier(height, alarm):
    scan = yard(slot(3, -.5, height))
    cloud = sample_cloud(scan)
    report = height_report(scan, cloud)
    assert report['threshold'] == 17.6
    assert report['measured'] == 1 and report['blind'] == 0
    assert report['peak'] == dict(bay=15, row=3, height=height, hits=len(cloud['points']), alarm=alarm)
    assert report['stop'] is alarm
    assert report['alarms'] == ([report['peak']] if alarm else [])
    assert not report['suspects']


def test_detector_uses_ordered_roof_echoes_even_when_the_scene_height_disagrees():
    scan = yard(slot(1, 1., 0., 0.), slot(2, 4., 7., 2.))
    scan['bays'].append(dict(bay=17, rows=[slot(1, 1., 4., -1.), slot(2, 4., 1.)]))
    cloud = dict(hits=[[1, 2], [1, 0]], points=[[0., 0., z] for z in (0., 19.59, 19.6, 17.3)])
    saved = deepcopy((scan, cloud))
    report = height_report(scan, cloud)
    assert (scan, cloud) == saved
    assert report['measured'] == 3 and report['blind'] == 1
    assert [item['height'] for item in report['slots']] == [0., 17.6, 18.3, None]
    assert report['alarms'] == report['slots'][1:3]
    assert report['peak'] == dict(bay=17, row=1, height=18.3, hits=1, alarm=True)
    assert report['stop'] and not report['suspects']


def test_higher_than_sensors_is_unconfirmed_and_holds_without_a_false_lidar_detection():
    scan = yard(slot(1, 0., 21.), slot(2, 70., 3.))
    cloud = sample_cloud(scan)
    assert not cloud['points']
    report = height_report(scan, cloud)
    assert report['peak'] is None and not report['alarms']
    assert report['blind'] == 2 and report['measured'] == 0
    assert report['stop']
    assert report['suspects'] == [dict(bay=15, row=1, height=None, reference=21., hits=0, alarm=False)]


def test_invalid_echoes_are_not_clearance_and_misaligned_hit_counts_are_rejected():
    scan = yard(slot(1, 0., 0.))
    cloud = dict(hits=[[1]], points=[[0., 0., float('nan')]])
    report = height_report(scan, cloud)
    assert report['blind'] == 1 and report['peak'] is None
    json.dumps(report, allow_nan=False)
    for count in (-1, 0, 2):
        with pytest.raises(ValueError):
            height_report(scan, dict(cloud, hits=[[count]]))


def test_challenge_keeps_both_halves_of_rotated_wide_roof_and_never_mutates_live_scan():
    scan = yard()
    scan['rigAxis'] = [1., 0.]
    scan['bays'] = [dict(bay=n, rows=[dict(slot(1, x, 5.), feet=40, center=[0., 0., 4.965])])
                    for n, x in ((15, -3.25), (17, 3.25))]
    original = deepcopy(scan)
    demo = height_challenge(scan)
    assert original == scan
    assert demo['target'] == dict(bay=15, row=1)
    assert demo['cloud'] == sample_cloud(demo['scan'])
    assert demo['height'] == height_report(demo['scan'], demo['cloud'])
    assert demo['height']['stop'] and demo['height']['alarms'][0]['bay'] == 15
    for bay in demo['scan']['bays']:
        row = bay['rows'][0]
        assert (row['tier'], row['feet'], row['height']) == (7, 40, 18.137)
        assert row['center'][2] == row['position'][2] == pytest.approx(18.102)


def test_live_waisi_trials_detect_the_correct_target_for_each_selectable_rtg():
    usd = pytest.importorskip('pxr.Usd')
    from sim2real_yard_data import catalog, scan

    stage = usd.Stage.Open(str(Path(__file__).resolve().parents[1] / 'omniverse/scenes/waisi.usda'))
    session = stage.GetSessionLayer().ExportToString()
    for device in catalog(stage):
        source = scan(stage, device['id'])
        original = deepcopy(source)
        report = height_report(source, sample_cloud(source))
        assert report['measured'] + report['blind'] == sum(len(b['rows']) for b in source['bays'])
        trial = height_challenge(source)
        json.dumps([report, trial], allow_nan=False)
        assert source == original
        assert trial['height']['stop']
        assert any(item['height'] == 18.137 and item['hits'] > 0 and item['bay'] == source['bay']
                   and item['row'] == trial['target']['row'] for item in trial['height']['alarms'])
    assert session == stage.GetSessionLayer().ExportToString()
