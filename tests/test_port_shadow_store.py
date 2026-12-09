"""Exercise durable, independent simulation and digital-twin shadow data."""

from pathlib import Path
import sqlite3
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse' / 'scripts'))
from port_shadow import PortShadowStore


YARDS = [
    {'id': key, 'yard': key, 'row_count': 3, 'bays': [{'number': bay} for bay in range(43, 52)]}
    for key in ('1C', '2D')
]


def box(key, bay, *, yard='1C', size=20, row=1, tier=1):
    return dict(id=key, yard=yard, bay=bay, size_ft=size, row=row, tier=tier, container_no=key)


def event(event_id, sequence=None, **changes):
    payload = dict(source='yard-feed', event_id=event_id, **changes)
    if sequence is not None:
        payload['sequence'] = sequence
    return payload


def twin_at(root):
    store = PortShadowStore(root, mode='digital_twin')
    store.update_scene(yards=YARDS)
    return store


def test_shadow_databases_remain_independent_after_reopen(tmp_path):
    simulation = PortShadowStore(tmp_path)
    twin = twin_at(tmp_path)
    first = {'id': 'RTG_06', 'position_m': [1.0, 2.0, 3.0], 'frame': 'port'}
    second = {'id': 'RTG_06', 'position_m': [9.0, 8.0, 7.0], 'frame': 'port'}
    simulation.update_scene(yards=YARDS, devices=[first], containers=[box('BOX', 45)], seed=True)
    twin.apply_event(event('first', 1, devices=[second], containers=[box('BOX', 47)]))
    with pytest.raises(ValueError, match='由外部数据更新'):
        twin.update_scene(devices=[first])
    with pytest.raises(ValueError, match='仅可写入数字孪生'):
        simulation.apply_event(event('second', 2, devices=[second]))

    reopened_sim = PortShadowStore(tmp_path)
    reopened_twin = PortShadowStore(tmp_path, mode='digital_twin')
    assert reopened_sim.path != reopened_twin.path and reopened_sim.path.is_file() and reopened_twin.path.is_file()
    original = reopened_sim.snapshot('1C')
    reopened_sim.update_scene(yards=YARDS, devices=[second], containers=[box('BOX', 49)], seed=True)
    assert reopened_sim.snapshot('1C') == original
    assert original['mode'] == 'simulation' and original['devices'][0]['position_m'] == first['position_m']
    real = reopened_twin.snapshot('1C')
    assert real['mode'] == 'digital_twin' and real['devices'][0]['position_m'] == second['position_m']
    assert original['containers'] == [box('BOX', 45)]
    assert real['containers'] == [box('BOX', 47)]
    assert reopened_twin.snapshot()['containers'] == []
    assert reopened_twin.snapshot('2D')['containers'] == []


def test_replay_idempotency_and_sequence_order_survive_reopen(tmp_path):
    twin = twin_at(tmp_path)
    first = event('original', 10, containers=[box('BOX', 45)])
    receipt = twin.apply_event(first)
    assert not receipt['duplicate']
    twin.apply_event(event('next', 11, containers=[box('BOX', 47)]))
    reopened = PortShadowStore(tmp_path, mode='digital_twin')
    latest = reopened.snapshot('1C')
    reordered = dict(reversed(list(first.items())))
    assert reopened.apply_event(reordered) == {'revision': receipt['revision'], 'duplicate': True}
    with pytest.raises(ValueError, match='事件编号'):
        reopened.apply_event(first | {'containers': [box('BOX', 49)]})
    for sequence in (9, 11):
        with pytest.raises(ValueError, match='事件序号'):
            reopened.apply_event(event(f'stale-{sequence}', sequence, containers=[box('BOX', 49)]))
    assert reopened.snapshot('1C') == latest
    accepted = reopened.apply_event(event('separate-source', 1, containers=[box('OTHER', 43)]) |
                                    {'source': 'physical-feed'})
    assert accepted['revision'] == latest['revision'] + 1


def test_mixed_receipt_and_state_transaction_rolls_back_on_slot_conflict(tmp_path):
    twin = twin_at(tmp_path)
    twin.apply_event(event('initial', 1, containers=[box('LONG', 46, size=40), box('REMOVE', 49)],
                           devices=[{'id': 'AIV001', 'position_m': [1, 2, 3]}]))
    original = twin.snapshot('1C')
    attempted = event('mixed', 2, remove_container_ids=['REMOVE'], containers=[box('NEW', 47)],
                      devices=[{'id': 'AIV001', 'position_m': [4, 5, 6]}],
                      dispatch={'pid': 156, 'direction': 'received'})
    with pytest.raises(ValueError, match='重叠库存'):
        twin.apply_event(attempted)
    assert twin.snapshot('1C') == original

    receipt = twin.apply_event(attempted | {'containers': [box('NEW', 49)]})
    updated = twin.snapshot('1C')
    assert receipt == {'revision': original['revision'] + 1, 'duplicate': False}
    assert updated['containers'] == [box('LONG', 46, size=40), box('NEW', 49)]
    assert updated['devices'][0]['position_m'] == [4, 5, 6]
    with sqlite3.connect(twin.path) as db:
        count, = db.execute("SELECT COUNT(*) FROM entities WHERE kind='dispatch'").fetchone()
        assert count == 1


def test_40ft_bay_occupies_both_adjacent_20ft_slots(tmp_path):
    twin = twin_at(tmp_path)
    twin.apply_event(event('long', 1, containers=[box('LONG', 46, size=40)]))
    for candidate in (box('SHORT-LEFT', 45), box('SHORT-RIGHT', 47), box('LONG-OVERLAP', 48, size=40)):
        with pytest.raises(ValueError, match='重叠库存'):
            twin.apply_event(event(candidate['id'], 2, containers=[candidate]))
    separated = [box('HIGHER', 45, tier=2), box('NEXT-ROW', 47, row=2), box('ANOTHER-YARD', 47, yard='2D')]
    twin.apply_event(event('valid', 2, containers=separated))
    assert twin.snapshot('1C')['containers'] == [separated[0], box('LONG', 46, size=40), separated[1]]
    assert twin.snapshot('2D')['containers'] == [separated[2]]
    twin.apply_event(event('split', 3, remove_container_ids=['LONG'],
                           containers=[box('LEFT', 45), box('RIGHT', 47)]))
    assert {item['id'] for item in twin.snapshot('1C')['containers']} == {'HIGHER', 'LEFT', 'NEXT-ROW', 'RIGHT'}


@pytest.mark.parametrize('invalid', [
    box('ODD-LONG', 45, size=40), box('EVEN-SHORT', 46), box('UNMAPPED-BAY', 99),
    box('UNMAPPED-ROW', 45, row=9), box('UNKNOWN-YARD', 45, yard='9Z'),
])
def test_reject_invalid_coordinates_in_surveyed_yard(tmp_path, invalid):
    twin = twin_at(tmp_path)
    original = twin.snapshot()
    with pytest.raises(ValueError):
        twin.apply_event(event('bad', 1, containers=[invalid]))
    assert twin.snapshot() == original


def test_twin_pose_feeds_keep_independent_axes_and_position(tmp_path):
    twin = twin_at(tmp_path)
    position = {'id': 'RTG_06', 'name': '06 号场桥', 'position_m': [1, 2, 3], 'frame': 'waigaoqiao-enu-m'}
    axes = {'id': 'RTG_06', 'axes_m': {'gantry': 12.5, 'trolley': 2, 'hoist': 9}, 'frame': 'rtg06-calibrated-axes'}
    twin.apply_event(event('pos', devices=[position]) | {'source': 'position-feed'})
    twin.apply_event(event('axes', devices=[axes]) | {'source': 'tcp-twin'})
    twin.apply_event(event('pos2', devices=[position | {'position_m': [4, 5, 6]}]) | {'source': 'position-feed'})
    stored, = twin.snapshot()['devices']
    assert stored['name'] == position['name'] and stored['position_m'] == [4, 5, 6]
    assert stored['axes_m'] == axes['axes_m']
    assert stored['position_frame'] == position['frame'] and stored['axes_frame'] == axes['frame']


def test_source_and_event_slashes_do_not_collide_in_dispatch_receipts(tmp_path):
    twin = twin_at(tmp_path)
    one = {'source': 'iecs/a', 'event_id': 'b', 'dispatch': {'pid': 1}}
    two = {'source': 'iecs', 'event_id': 'a/b', 'dispatch': {'pid': 2}}
    assert not twin.apply_event(one)['duplicate']
    assert not twin.apply_event(two)['duplicate']
    with sqlite3.connect(twin.path) as db:
        count, = db.execute("SELECT COUNT(*) FROM entities WHERE kind='dispatch'").fetchone()
        assert count == 2
