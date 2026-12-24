from copy import deepcopy
import json
from pathlib import Path
import sys

import pytest

np = pytest.importorskip('numpy')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))
from sim2real_yard_cloud import MAX_POINTS, sample_cloud


def slot(x, y, height):
    return dict(position=[x, y, height], height=height, feet=20 if height else 0)


def scan(*groups, trolley=(0., 0., 17.624)):
    return dict(rigAxis=[0., 1.], trolley=list(trolley), bays=[dict(rows=rows) for rows in groups])


def test_cloud_covers_three_bays_and_preserves_ground_echoes():
    source = scan(*[[slot((i - 2.5) * 2.68, y, h) for i in range(6)]
                    for y, h in [(-6.5, 7.773), (0., 0.), (6.5, 5.182)]])
    original = deepcopy(source)
    cloud = sample_cloud(source)
    assert source == original
    assert sample_cloud(source) == json.loads(json.dumps(cloud, allow_nan=False))
    assert len(cloud['origins']) == 4
    assert cloud['origins'] == [[2.891, -2.247, 17.68], [3.702, 1.471, 17.63],
                               [-2.772, -2.056, 19.68], [-.503, -.969, 19.67]]
    assert len(cloud['points']) == sum(map(sum, cloud['hits'])) <= MAX_POINTS
    assert len(cloud['rays']) == 4
    assert all(0 < len(indices) <= 24 for indices in cloud['rays'])
    for sensor, indices in enumerate(cloud['rays']):
        delta = np.array(cloud['points'])[indices] - cloud['origins'][sensor]
        narrow = 1 if sensor == 0 else 0
        assert np.all(np.abs(delta[:, narrow]) <= -delta[:, 2] * np.tan(np.radians(12.5)) + .001)
    assert np.array(cloud['hits']).shape == (3, 6)
    assert np.all(np.array(cloud['hits']) > 0)
    assert {point[2] for point in cloud['points']} == {0., 5.182, 7.773}


def test_taller_stack_blocks_side_returns_until_trolley_moves():
    source = scan([slot(4., 0., 13.), slot(7., 0., 2.)])
    hidden = sample_cloud(source)
    assert hidden['hits'] == [[len(hidden['points']), 0]]
    assert {point[2] for point in hidden['points']} == {13.}
    source['trolley'][0] = 8.
    visible = sample_cloud(source)
    assert visible['hits'][0][1] > 0
    assert {point[2] for point in visible['points']} == {13., 2.}


def test_rotated_forty_foot_roof_is_split_at_its_true_center():
    # A nonuniform bay pitch puts the projected 20 ft slot centres at ±4.5 m.
    source = scan(*[[dict(position=[x, -50., 7.], center=[100., -49.5, 7.], feet=40, height=5.)]
                    for x in (95.5, 104.5)], trolley=(100., -50., 20.))
    source['rigAxis'] = [1., 0.]
    result = sample_cloud(source)
    assert all(counts[0] > 0 for counts in result['hits'])
    points = np.array(result['points'])
    assert np.all(np.abs(points[:, 0] - 100.) <= 6.096)
    assert np.all(np.abs(points[:, 1] + 49.5) <= 1.219)
    assert np.all(points[:, 2] == 7.)
    assert (points[:, 0] < 100.).sum() == result['hits'][0][0]
    assert (points[:, 0] > 100.).sum() == result['hits'][1][0]


def test_missed_slots_are_distinct_from_measured_empty_ground():
    result = sample_cloud(scan([], [slot(0., 0., 0.), slot(0., 100., 0.)]))
    assert result['points']
    assert result['hits'] == [[], [len(result['points']), 0]]
    assert sample_cloud(scan([slot(0., 100., 0.)]))['points'] == []
    assert sample_cloud(scan([]))['hits'] == [[]]
    assert sample_cloud(scan([]))['rays'] == [[], [], [], []]


def test_waisi_rtg220_samples_align_with_world_space_stock_and_ground():
    usd = pytest.importorskip('pxr.Usd')
    from sim2real_yard_data import scan as read_yard

    stage = usd.Stage.Open(str(Path(__file__).resolve().parents[1] / 'omniverse/scenes/waisi.usda'))
    source = read_yard(stage, 'RTG_220')
    cloud = sample_cloud(source)
    ax, ay = source['axis']
    points = np.asarray(cloud['points'])
    offset, seen = 0, set()
    for bay, counts in zip(source['bays'], cloud['hits']):
        assert sum(counts) > 0
        for row, count in zip(bay['rows'], counts):
            if count:
                seen.add(row['feet'])
            delta = points[offset:offset + count] - row.get('center', row['position'])
            assert np.all(np.abs(delta[:, 2]) < .001)
            assert np.all(np.abs(delta[:, :2] @ [ay, -ax]) < 1.22)
            assert np.all(np.abs(delta[:, :2] @ [ax, ay]) < (6.097 if row['feet'] == 40 else 3.03))
            offset += count
    assert offset == len(points)
    assert seen == {0, 20, 40}
