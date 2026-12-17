"""The HIT design has discontinuous point numbers and differs from the reference photo."""

from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))
from rtg_product_catalog import DEVICES, REGIONS


def test_product_catalog_matches_hit_sensor_schedule():
    points = {item['id']: item for item in DEVICES}
    assert len(points) == len(DEVICES) == 48
    assert set(points) == {
        *(f'C{n}' for n in range(1, 24)), 'C25', 'C26',
        *(f'L{n}' for n in range(1, 12)), *(f'L{n}' for n in range(14, 22)),
        'RTK1', 'RTK2', 'IMU1', 'S1',
    }
    assert Counter(item['kind'] for item in DEVICES) == {
        'camera': 25, 'lidar3d': 13, 'lidar2d': 6, 'rtk': 2, 'imu': 1, 'microphone': 1,
    }
    assert {item['id'] for item in DEVICES if item['kind'] == 'lidar2d'} == {
        'L6', 'L7', 'L8', 'L9', 'L10', 'L11',
    }
    assert points['C25']['region'] == 'electrical'
    assert points['C26']['region'] == 'power'
    assert '电气房' in points['RTK1']['location']
    assert '动力房' in points['RTK2']['location']
    assert '20 尺' in points['C12']['description']
    assert '45 尺' in points['C13']['description']


def test_product_catalog_is_ready_for_each_region_and_device_card():
    counts = Counter(item['region'] for item in DEVICES)
    assert counts == {
        'trolley': 8, 'spreader': 11, 'beam': 4, 'electrical': 16, 'power': 1, 'wheels': 8,
    }
    assert len(REGIONS) == len(counts)
    assert {region['id'] for region in REGIONS} == set(counts)
    for region in REGIONS:
        assert region['name'] and region['description']
    for item in DEVICES:
        for field in ('id', 'region', 'kind', 'name', 'model', 'location', 'description'):
            assert item[field].strip()
    data = {'regions': REGIONS, 'devices': DEVICES}
    assert json.loads(json.dumps(data)) == data
