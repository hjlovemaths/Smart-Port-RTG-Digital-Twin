"""Exercise the full fleet through actual, isolated localhost listeners."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import socket
import sys
import threading
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'services'))
from iecs_external_http import IECSHTTPServer
from iecs_motion_fleet import HOST, MotionFleet, local_request


@pytest.fixture
def fleet():
    with closing(MotionFleet(port=0, first_device_port=0)) as instance:
        instance.start()
        yield instance


def direct_states(devices):
    with ThreadPoolExecutor(max_workers=12) as pool:
        return list(pool.map(lambda device: local_request(device.port, '/state'), devices))


def test_all_76_edges_run_on_one_sync_epoch_and_receive_individual_commands(fleet):
    state = local_request(fleet.port, '/control', {'action': 'start', 'speed': 10})
    expected = {f'{role}{i:02}' for role,count in [('STS',16),('RTG',30),('AIV',30)] for i in range(1,count+1)}
    devices = fleet.devices
    assert len({fleet.port, *(device.port for device in devices)}) == 77
    assert state['moving'] == state['online'] == state['total'] == 76
    times = [row['elapsed_s'] for row in state['devices']]
    assert max(times)-min(times) < 1e-7
    assert {row['id'] for row in state['devices']} == expected
    assert Counter(row['role'] for row in state['devices']) == {'STS':16,'RTG':30,'AIV':30}
    time.sleep(.08)
    for row in direct_states(devices):
        assert row['seq'] == 1 and row['status'] == 'running' and row['run_id'] == state['run_id']
        assert row['elapsed_s'] > .5 and all(0. < n <= 1. for n in row.get('axes', [row.get('travel')]))

    last = devices[-1]
    with pytest.raises(RuntimeError, match='设备编号'):
        local_request(last.port, '/process', {'action': 'stop', 'id': devices[0].name})
    local_request(last.port, '/process', {'action': 'stop', 'id': last.name})
    deadline = time.monotonic()+3
    while local_request(fleet.port, '/state')['moving'] != 75 and time.monotonic() < deadline:
        time.sleep(.03)
    assert local_request(fleet.port, '/state')['moving'] == 75
    assert local_request(last.port, '/state')['status'] == 'stopped'
    assert local_request(devices[0].port, '/state')['status'] == 'running'
    paused = fleet.control('pause')
    assert paused['moving'] == 0
    before = local_request(devices[0].port, '/state')
    time.sleep(.02)
    after = local_request(devices[0].port, '/state')
    assert after['axes'] == before['axes'] and after['elapsed_s'] == before['elapsed_s']
    fleet.control('speed', speed=2)
    resumed = fleet.control('resume')
    assert resumed['moving'] == 76 and resumed['speed'] == 2
    assert fleet.control('stop')['moving'] == 0


def test_failed_broadcast_keeps_previous_epoch_and_can_retry(fleet, monkeypatch):
    import iecs_motion_fleet
    original = iecs_motion_fleet.local_request
    def fail_one(port, path, packet):
        if port == fleet.devices[-1].port:
            raise ConnectionError('test edge unavailable')
        return original(port, path, packet)
    with monkeypatch.context() as patch:
        patch.setattr(iecs_motion_fleet, 'local_request', fail_one)
        with pytest.raises(RuntimeError, match='AIV30'):
            fleet.control('start')
    state = fleet.snapshot()
    # The command was rejected. All independently polled feedback ports still answer.
    assert state['status'] == 'idle' and state['online'] == 76
    assert all(row['seq'] == 0 and row['status'] == 'idle' for row in direct_states(fleet.devices))
    retry = fleet.control('start')
    assert retry['moving'] == retry['online'] == 76
    assert all(row['seq'] == 1 for row in retry['devices'])


def test_continuous_concurrent_http_feedback_tracks_outage_and_recovery(fleet):
    fleet.control('start', speed=10)
    def wait_for_round():
        previous = fleet.snapshot()['sampling']['rounds']
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = fleet.snapshot()
            if state['sampling']['rounds'] > previous:
                return state
            time.sleep(.03)
        pytest.fail('Background HTTP readback did not complete a round')

    first = wait_for_round()
    second = wait_for_round()
    stats = second['sampling']
    assert stats['requests'] >= 4*76 and stats['responses'] == stats['requests'] and stats['errors'] == 0
    assert stats['last_round_successes'] == second['moving'] == 76
    assert stats['peak_in_flight'] > 1 and 0 < stats['p95_latency_ms'] <= stats['last_duration_ms']
    assert all(b['sample_time'] > a['sample_time'] for a, b in zip(first['devices'], second['devices']))
    # One real listener returns HTTP 503. Its last observed pose freezes,
    # while the other 75 keep reporting from their own ports.
    device = fleet.devices[-1]
    device.online = False
    failed = wait_for_round()
    assert failed['online'] == failed['moving'] == 75 and failed['sampling']['last_round_errors'] == 1
    row = failed['devices'][-1]
    assert not row['online'] and row['error']
    time.sleep(.04)
    assert fleet.snapshot()['devices'][-1]['travel'] == row['travel']
    device.online = True
    recovered = wait_for_round()
    assert recovered['online'] == recovered['moving'] == 76 and recovered['sampling']['last_round_errors'] == 0
    sampler = fleet.sampler
    fleet.close()
    assert not sampler.is_alive()


def test_prediction_preserves_real_encoder_offset_between_readbacks(fleet, monkeypatch):
    from iecs_motion_fleet import motion_values

    crane, truck = fleet.devices[0], fleet.devices[-1]
    for device in (crane, truck):
        def encoder(at, sample=device.sample):
            row = sample(at)
            if row['role'] == 'AIV':
                row['travel'] += .2
            else:
                row['axes'][1] += .1
            return row
        monkeypatch.setattr(device, 'sample', encoder)
    fleet.control('start', speed=10)
    time.sleep(.025)
    rows = fleet.snapshot()['devices']
    expected = motion_values('STS', rows[0]['period_s'], rows[0]['elapsed_s'])
    expected[1] += .1
    assert rows[0]['axes'] == pytest.approx(expected)
    travel, = motion_values('AIV', rows[-1]['period_s'], rows[-1]['elapsed_s'])
    assert rows[-1]['travel'] == pytest.approx(travel + .2)


def test_partial_bind_rolls_back_listeners_and_close_releases_all_ports(monkeypatch):
    import iecs_motion_fleet
    ports = []
    def fail_late(address, handler):
        if len(ports) == 74:
            raise OSError('test port already in use')
        server = IECSHTTPServer(address, handler)
        ports.append(server.server_port)
        return server
    fleet = MotionFleet(port=0, first_device_port=0)
    with monkeypatch.context() as patch:
        patch.setattr(iecs_motion_fleet, 'IECSHTTPServer', fail_late)
        with pytest.raises(OSError):
            fleet.start()
    assert fleet.snapshot()['online'] == 0
    for port in ports:
        with socket.socket() as probe:
            probe.bind((HOST, port))
    fleet.start()
    allocated = [fleet.port, *(edge.port for edge in fleet.devices)]
    fleet.close()
    assert fleet.snapshot()['online'] == 0
    for port in allocated:
        with socket.socket() as probe:
            probe.bind((HOST, port))


def test_failed_initial_sampling_closes_every_bound_port_and_can_restart(monkeypatch):
    fleet = MotionFleet(port=0, first_device_port=0)
    sample = fleet._sample_round
    def fail_after_reading():
        sample()
        raise RuntimeError('first sample failed')
    with monkeypatch.context() as patch:
        patch.setattr(fleet, '_sample_round', fail_after_reading)
        with pytest.raises(RuntimeError, match='first sample failed'):
            fleet.start()
    assert not fleet.thread.is_alive() and fleet.snapshot()['online'] == 0
    for port in [fleet.port, *(device.port for device in fleet.devices)]:
        with socket.socket() as probe:
            probe.bind((HOST, port))
    fleet.close()
    with closing(fleet):
        fleet.start()
        assert fleet.snapshot()['online'] == 76


def test_close_drains_inflight_round_without_counting_a_false_outage(fleet, monkeypatch):
    import iecs_motion_fleet
    original = iecs_motion_fleet.request_json
    entered, finish = threading.Event(), threading.Event()
    def delayed(connection, path, packet=None):
        if path == '/state' and connection.port == fleet.devices[0].port:
            entered.set()
            finish.wait(3)
        return original(connection, path, packet)
    monkeypatch.setattr(iecs_motion_fleet, 'request_json', delayed)
    assert entered.wait(4)
    with ThreadPoolExecutor(max_workers=1) as executor:
        close = executor.submit(fleet.close)
        try:
            assert fleet.stop_sampling.wait(2)
            assert not close.done()
        finally:
            finish.set()
        close.result(timeout=5)
    snapshot = fleet.snapshot()
    assert snapshot['sampling']['errors'] == 0
    assert snapshot['online'] == snapshot['moving'] == 0
    assert all(not row['online'] and row['status'] == 'offline' for row in snapshot['devices'])
    assert not fleet.sampler.is_alive() and not fleet.thread.is_alive()
    fleet.close()
