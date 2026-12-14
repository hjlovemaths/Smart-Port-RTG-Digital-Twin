from email.message import Message
from io import BytesIO
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'services'))
import iecs_test_peer


TWIN = 'http://127.0.0.1:48731'
BUSY = {'success': False, 'message': 'Twin is busy. Retry the same message.'}
TASK = {'pid': 114, 'machType': 'QC', 'machNo': 'STS01', 'curTime': '1234'}
VISUAL_TWIN = {
    'ready': True, 'role': 'device', 'environment': 'digital_twin', 'vehicle_type': 'ITK',
    'status': 'waiting', 'listen': TWIN, 'peer': 'http://127.0.0.1:48732',
    'qc': 'STS01', 'rtg': 'RTG_1D', 'vehicle': 'ITK01',
    'scene_qc': 'STS_01', 'scene_rtg': 'RTG_1D', 'scene_vehicle': 'WQ-ITT-01',
    'sample': {'ship_slot': '180886', 'yard_slot': '1D048/R1/T1'},
}


def http_error(status, body):
    headers = Message()
    headers['Content-Type'] = 'application/json' if isinstance(body, dict) else 'text/html'
    data = json.dumps(body).encode() if isinstance(body, dict) else body
    return HTTPError(TWIN + '/process', status, 'Request failed', headers, BytesIO(data))


class Opener:
    def __init__(self, results):
        self.results = iter(results)
        self.requests = []

    def open(self, request, timeout):
        self.requests.append(request)
        result = next(self.results)
        if isinstance(result, Exception):
            raise result
        return BytesIO(json.dumps(result).encode())


def test_busy_request_reuses_the_original_packet(monkeypatch):
    monkeypatch.setattr(iecs_test_peer.time, 'sleep', lambda _: None)
    opener = Opener([http_error(503, BUSY), {'success': True, 'duplicate': True}])
    reply = iecs_test_peer.request_twin(opener, TWIN, '/process', {}, TASK, timeout=10)

    assert reply == {'success': True, 'duplicate': True}
    first, retry = opener.requests
    assert first.full_url == retry.full_url == TWIN + '/process'
    assert first.data == retry.data
    assert json.loads(retry.data) == TASK


def test_busy_request_exhausts_its_bounded_retries(monkeypatch):
    monkeypatch.setattr(iecs_test_peer.time, 'sleep', lambda _: None)
    opener = Opener([http_error(503, BUSY) for _ in range(3)])
    with pytest.raises(RuntimeError, match='503'):
        iecs_test_peer.request_twin(opener, TWIN, '/process', {}, TASK, timeout=10)

    assert len(opener.requests) == 3


@pytest.mark.parametrize(('status', 'body'), [
    (400, {'success': False, 'message': 'Invalid task'}),
    (503, {'success': False, 'message': 'IECS mode stopped'}),
    (503, b'<h1>Proxy unavailable</h1>'),
])
def test_nonbusy_errors_identify_the_packet_without_retry(status, body):
    opener = Opener([http_error(status, body)])
    with pytest.raises(RuntimeError) as rejected:
        iecs_test_peer.request_twin(opener, TWIN, '/process', {}, TASK, timeout=10)

    error = str(rejected.value)
    assert '114' in error and '/process' in error and str(status) in error
    assert len(opener.requests) == 1


class ResumePeer:
    port = 48732

    def message_count(self):
        return 0

    def wait_callback(self, pid, timeout, **fields):
        assert pid == 411, f'Unexpected callback wait: {pid}'
        return {'pid': 411, **fields}


class VehicleReported(Exception):
    pass


def queued_pilot(**overrides):
    return {
        'ready': True, 'vehicle_type': 'AIV', 'qc': 'STS01', 'rtg': 'RTG05',
        'vehicle': 'AIV01', 'fault': '', 'status': 'queued', 'step': 0,
        'phase': '等待 IECS 向桥吊报到（120）',
        'box': 'TWIN000001', 'ship_slot': '010182', 'qc_task': 'QC-001',
        'rtg_task': '', 'tos_task': 'TOS-001', 'aiv_task': 'AIV-001', 'aiv_task_confirmed': True,
        'sample': {'ship_slot': '010182', 'yard_slot': '3C001/R1/T1'},
        **overrides,
    }


def test_resume_starts_at_vehicle_report_without_replaying_dispatch(monkeypatch):
    sent = []

    def request(opener, address, path, headers, payload):
        if path == '/health':
            return queued_pilot()
        sent.append(payload)
        if payload['pid'] == 120:
            raise VehicleReported
        return {'success': True}

    monkeypatch.setattr(iecs_test_peer, 'request_twin', request)
    with pytest.raises(VehicleReported):
        iecs_test_peer.unload(ResumePeer(), TWIN, pilot=True, log=lambda _: None)

    business = [packet for packet in sent if packet['pid'] != 410]
    assert [packet['pid'] for packet in business] == [146, 120]
    assert business[0]['taskId'] == 'QC-001'
    assert business[1]['taskId'] == 'AIV-001'
    assert business[1]['vehicleNo'] == 'AIV01'


def test_fresh_pilot_sends_bridge_dispatch_once(monkeypatch):
    class InitialPeer(ResumePeer):
        def wait_callback(self, pid, timeout, **fields):
            assert pid in (411, 413, 115), f'Unexpected callback wait: {pid}'
            return {'pid': pid, 'curTime': '2345', **fields}

    sent = []
    fresh = queued_pilot(
        status='waiting', step=None, phase='等待 IECS 下发桥吊任务',
        box='', ship_slot='', qc_task='', tos_task='', aiv_task='', aiv_task_confirmed=False,
    )

    def request(opener, address, path, headers, payload):
        if path == '/health':
            return fresh
        sent.append(payload['pid'])
        if payload['pid'] == 120:
            raise VehicleReported
        return {'success': True}

    monkeypatch.setattr(iecs_test_peer, 'request_twin', request)
    with pytest.raises(VehicleReported):
        iecs_test_peer.unload(InitialPeer(), TWIN, pilot=True, log=lambda _: None)

    assert [pid for pid in sent if pid != 410] == [412, 414, 114, 146, 120]


@pytest.mark.parametrize('unexpected', [
    {'status': 'running', 'step': 1},
    {'box': 'DIFFERENT'},
    {'qc_task': 'DIFFERENT'},
    {'ship_slot': '020182'},
    {'aiv_task_confirmed': False},
])
def test_resume_rejects_any_other_task_before_sending_packets(monkeypatch, unexpected):
    def request(opener, address, path, headers, payload):
        assert path == '/health', f'Unexpected outbound packet: {payload}'
        return queued_pilot(**unexpected)

    monkeypatch.setattr(iecs_test_peer, 'request_twin', request)
    with pytest.raises(RuntimeError):
        iecs_test_peer.unload(ResumePeer(), TWIN, pilot=True, log=lambda _: None)


@pytest.mark.parametrize(('override', 'message'), [
    ({'ready': False}, '开启接入'),
    ({'role': 'iecs'}, '三维卸船接入'),
    ({'status': 'completed'}, '上一票已完成'),
    ({'status': 'running'}, '已有工单'),
    ({'peer': 'http://127.0.0.1:48736'}, '回调地址'),
    ({'listen': 'http://127.0.0.1:48736'}, '设备入口'),
    ({'sample': {'ship_slot': '180886', 'yard_slot': ''}}, '空闲场箱位'),
])
def test_local_visual_checks_empty_twin_without_dispatching(monkeypatch, override, message):
    def request(opener, address, path, headers, payload, *, timeout):
        assert (address, path, payload) == (TWIN, '/health', None)
        return VISUAL_TWIN | override

    monkeypatch.setattr(iecs_test_peer, 'request_twin', request)
    with pytest.raises(RuntimeError, match=message):
        iecs_test_peer.unload(ResumePeer(), 'http://localhost:48731/', local_visual=True)


def test_local_visual_does_not_contact_remote_endpoint(monkeypatch):
    def request(*args, **kwargs):
        pytest.fail('Visual mode attempted a network request')

    monkeypatch.setattr(iecs_test_peer, 'request_twin', request)
    with pytest.raises(RuntimeError, match='本机 HTTP'):
        iecs_test_peer.unload(ResumePeer(), 'http://example.invalid:48731', local_visual=True)


def visual_fleet():
    return [
        dict(VISUAL_TWIN, listen=f'http://127.0.0.1:{port}', qc=f'STS{index:02d}',
             rtg=f'RTG_{index}A', vehicle=f'ITK{index:02d}', scene_qc=f'STS_{index:02d}',
             scene_rtg=f'RTG_{index}A', scene_vehicle=f'WQ-ITT-{index:02d}',
             sample={'ship_slot': f'{index:02d}0886', 'yard_slot': f'{index}A048/R1/T1'})
        for index, port in enumerate((48731, 54001, 54002, 54003, 54004), 1)
    ]


def test_visual_fleet_checks_every_endpoint_and_uses_distinct_task_ids(monkeypatch):
    fleet = visual_fleet()
    endpoints = {state['listen']: state for state in fleet}
    checked = []
    dispatched = []
    readers = {}
    now = [1.]
    monkeypatch.setattr(iecs_test_peer, 'time', SimpleNamespace(monotonic=lambda: now[0]))

    def request(opener, address, path, headers, payload, *, timeout):
        assert (path, payload) == ('/health', None)
        checked.append(address)
        return dict(endpoints[address], fleet=fleet) if address == TWIN else endpoints[address]

    def dispatch(peer, address, token, timeout, *, local_visual, task_suffix, box, read_state, **kwargs):
        assert set(checked) == set(endpoints)
        assert local_visual
        dispatched.append((address, task_suffix, box))
        readers[address] = read_state
        return {'address': address}

    monkeypatch.setattr(iecs_test_peer, 'request_twin', request)
    monkeypatch.setattr(iecs_test_peer, 'unload', dispatch)
    results = iecs_test_peer.unload_visual_fleet(ResumePeer(), TWIN, log=lambda _: None)
    assert results == [{'address': state['listen']} for state in fleet]
    assert all(len({record[column] for record in dispatched}) == 5 for column in range(3))
    preflight_count = len(checked)
    for _ in range(2):
        assert [readers[row['listen']]() for row in fleet] == fleet
        now[0] += iecs_test_peer.STATE_POLL_INTERVAL + .01
    assert checked[preflight_count:] == [TWIN, TWIN]


def test_visual_fleet_rejects_any_bad_endpoint_before_dispatching(monkeypatch):
    fleet = visual_fleet()
    endpoints = {state['listen']: state for state in fleet}
    late = fleet[-1]['listen']
    checked = []

    def request(opener, address, path, headers, payload, *, timeout):
        assert (path, payload) == ('/health', None)
        checked.append(address)
        if address == TWIN:
            return dict(endpoints[address], fleet=fleet)
        return dict(endpoints[address], status='running') if address == late else endpoints[address]

    def dispatch(*args, **kwargs):
        pytest.fail('Fleet dispatch began before all endpoint preflights passed')

    monkeypatch.setattr(iecs_test_peer, 'request_twin', request)
    monkeypatch.setattr(iecs_test_peer, 'unload', dispatch)
    with pytest.raises(RuntimeError, match='已有工单'):
        iecs_test_peer.unload_visual_fleet(ResumePeer(), TWIN)
    assert checked[-1] == late


def test_visual_callbacks_use_wire_machine_and_message_cursor(monkeypatch):
    class SharedPeer(ResumePeer):
        def message_count(self):
            return 24

        def wait_callback(self, pid, timeout, **fields):
            assert pid == 115
            assert fields == {'after': 24, 'abort': None, 'machType': 'QC',
                              'machNo': 'STS01', 'taskId': 'QC-GROUP2'}
            raise VehicleReported

    def request(opener, address, path, headers, payload, **kwargs):
        if path == '/health':
            return VISUAL_TWIN
        assert payload['taskList'][0]['taskId'] == 'QC-GROUP2'
        return {'success': True}

    monkeypatch.setattr(iecs_test_peer, 'request_twin', request)
    with pytest.raises(VehicleReported):
        iecs_test_peer.unload(SharedPeer(), TWIN, local_visual=True, task_suffix='GROUP2',
                              log=lambda _: None)


def test_callback_wait_checks_new_arrivals_once():
    class CountedMessage(dict):
        def get(self, key, default=None):
            if key == 'pid':
                self['checks'] = self.get('checks', 0) + 1
            return super().get(key, default)

    previous = CountedMessage(pid=115)
    telemetry = CountedMessage(pid=215)
    other = CountedMessage(pid=115, machNo='STS01')
    match = CountedMessage(pid=115, machNo='STS02')
    packets = [previous, telemetry]

    class DeliverCallbacks:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def wait_for(self, predicate, timeout):
            for incoming in (other, match):
                assert predicate() is None
                packets.append(incoming)
            return predicate()

    peer = SimpleNamespace(messages=packets, updated=DeliverCallbacks())
    assert iecs_test_peer.TestPeer.wait_callback(peer, 115, 1, after=1, machNo='STS02') is match
    assert [packet.get('checks', 0) for packet in packets] == [0, 1, 1, 1]
