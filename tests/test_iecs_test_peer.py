from email.message import Message
from io import BytesIO
import json
from pathlib import Path
import sys
from urllib.error import HTTPError

import pytest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'services'))
import iecs_test_peer


TWIN = 'http://127.0.0.1:48731'
BUSY = {'success': False, 'message': 'Twin is busy. Retry the same message.'}
TASK = {'pid': 114, 'machType': 'QC', 'machNo': 'STS01', 'curTime': '1234'}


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
