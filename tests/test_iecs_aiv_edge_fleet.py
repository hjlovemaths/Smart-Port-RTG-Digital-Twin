"""Exercise the 96 edge endpoints, including the 31st through 50th AIV slots."""

from collections import Counter
from contextlib import closing
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'services'))
from iecs_aiv_scale_orders import scale_manifest
from iecs_edge_identity import translate
from iecs_edge_order_plan import AIV_GROUPS, batch_orders, default_manifest, registered_names, task_packet
from iecs_edge_orders import HTTPError, OrderDispatcher, request
import iecs_yard_devices as yard


def test_aiv_profile_is_opt_in_and_checks_the_full_port_range():
    legacy = yard.YardDeviceFleet(0, 0)
    assert not legacy.aiv_only and not legacy.registry_devices
    assert {d.name for d in legacy.devices} == registered_names()
    assert len(legacy.devices) == 76
    fleet = yard.YardDeviceFleet(0, 0, aiv_only=True)
    assert Counter(d.role for d in fleet.devices) == AIV_GROUPS
    assert {d.name for d in fleet.devices} == registered_names(aiv_only=True)
    assert fleet.devices[46].name == 'AIV01' and fleet.devices[-1].name == 'AIV50'
    assert len(fleet.registry_devices) == 96
    assert fleet.registry_devices['RTG01']['display_name'] == 'RTG_1D'
    assert fleet.registry_devices['RTG30']['display_name'] == 'RTG_3D'
    assert fleet.registry_devices['STS16']['display_name'] == 'STS_16'
    assert {v['display_name'] for v in fleet.registry_devices.values() if v['vehicle_type'] == 'aiv'} == {
        f'AIV{n:03}' for n in range(1, 51)}
    with pytest.raises(ValueError, match='端口'):
        yard.YardDeviceFleet(48996, 48901, aiv_only=True)
    with pytest.raises(ValueError, match='端口'):
        yard.YardDeviceFleet(0, 65536 - 95, aiv_only=True)


def test_aiv_only_rejects_gate_jobs_on_both_sides_of_registration():
    gate = next(job for job in default_manifest() if job['flow'] == 'gate_in')
    with closing(yard.YardDeviceFleet(0, 0, aiv_only=True)) as fleet:
        fleet.start()
        state = request(fleet.port, '/state')
        assert state['aiv_only']
        with pytest.raises(ValueError, match='清单'):
            OrderDispatcher(state, gateway_port=fleet.port)
        with pytest.raises(ValueError, match='全 AIV'):
            OrderDispatcher(state, [gate], gateway_port=fleet.port)
        orders = batch_orders(registered_names(aiv_only=True), [gate], (), 'bad')
        with pytest.raises(HTTPError, match='全 AIV'):
            request(fleet.port, '/jobs/register', dict(run_id='bad', callbackHost='127.0.0.1',
                    callbackPort=11001, job_batch=dict(run_id='bad', orders=orders)))
        assert fleet.owner is None and not fleet.planned


def test_crane_rejects_an_external_truck_or_substituted_aiv_before_lifting():
    fleet = yard.YardDeviceFleet(0, 0, aiv_only=True)
    job = dict(scale_manifest(0)[0], vehicle='AIV50')
    orders = batch_orders(registered_names(aiv_only=True), [job], (), 'test')
    fleet.job_update('/jobs/register', dict(run_id='test', callbackHost='127.0.0.1', callbackPort=11001,
                                            job_batch=dict(run_id='test', orders=orders)))
    pick = orders[0]['steps'][1]
    crane = next(d for d in fleet.devices if d.name == pick['device'])
    packet = task_packet(orders[0], pick, 2, 'test', pick['command_id'], 11001)
    wire = translate(packet, fleet.registry_devices)
    assert wire['taskList'][0]['soaTruckHb'] == 'AIV050'
    for vehicle in ('EXT-001', 'AIV049'):
        wire['taskList'][0]['soaTruckHb'] = vehicle
        with pytest.raises(ValueError, match='AIV'):
            crane.accept(wire, None)
    assert not crane.command and not crane.journal


def test_all_96_devices_confirm_real_loopback_tasks_using_display_numbers(monkeypatch):
    # Shorten only motion strokes. The 250 commands and their PID callbacks
    # still traverse independent listeners, including the landing handshake.
    monkeypatch.setattr(yard, 'STROKE_SECONDS', dict.fromkeys(yard.STROKE_SECONDS, 1.2))
    jobs = scale_manifest(0)
    with closing(yard.YardDeviceFleet(0, 0, speed=20., aiv_only=True, token='test')) as fleet:
        fleet.registry_devices['STS01']['display_name'] = 'H101'
        fleet.registry_devices['RTG01']['display_name'] = 'G101'
        fleet.start()
        state = request(fleet.port, '/state', token='test')
        assert state['online'] == 96 == len({d['port'] for d in state['devices']})
        assert state['sampling']['last_round_successes'] == 96
        assert Counter(d['machType'] for d in state['devices']) == {'QC':16, 'RTG':30, 'AIV':50}
        assert {r['id']:r['machNo'] for r in state['devices']} == {
            k:v['display_name'] for k,v in fleet.registry_devices.items()}
        with closing(OrderDispatcher(state, jobs, gateway_port=fleet.port, token='test')) as dispatch:
            dispatch.start()
            assert dispatch.wait(60)
            result = dispatch.snapshot()
        assert result['status'] == 'completed', [j['error'] for j in result['orders'] if j['error']]
        assert result['completed'] == 50 and result['failed'] == 0
        assert all(r['commands'] == r['confirmed'] > 0 for r in result['devices'].values())
        assert sum(r['confirmed'] for r in result['devices'].values()) == 250
        for order in result['orders']:
            for step in order['steps']:
                assert step['machNo'] == fleet.registry_devices[step['device']]['display_name']
                if step['device'] == order['vehicle']:
                    assert step['machType'] == 'AIV'
                    assert step['callbacks'] == [413, 417, 417]
                    assert step['reports'][-1]['taskStatus'] == '8'
