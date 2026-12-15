"""Drive real loopback device ports with manual-format QC/RTG/AIV work orders."""
from collections import Counter
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import threading
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'services'))
from iecs_motion_fleet import HOST, local_request
from iecs_yard_devices import PIDS, YardDeviceFleet


class Receiver:
    def __init__(self):
        self.reports = []
        self.grant = '1'
        receiver = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                receiver.reports.append((self.path, body))
                reply = {'success': True}
                if self.path == '/landBoxApply':
                    reply['cntrReleaseFlag'] = receiver.grant
                raw = json.dumps(reply).encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
        self.server = ThreadingHTTPServer((HOST, 0), Handler)
        self.port = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .02})
        self.thread.start()

    def wait(self, n):
        deadline = time.monotonic() + 7
        while len(self.reports) < n and time.monotonic() < deadline:
            time.sleep(.02)
        assert len(self.reports) >= n, self.reports

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()


def task(receiver, edge, taskid, work):
    row = dict(taskId=taskid, tosTaskId='TOS-'+taskid)
    if edge.kind == 'AIV':
        row.update(taskType='0', soaTaskType=0, operationCode=work, containerNo='BOX-'+taskid,
                   taskSerial=2, oisVlocation='VESSEL/12', oisYlocation='1C/040/R01')
    else:
        row.update(taskType=int(edge.kind == 'QC'), soaTaskType=int(edge.kind == 'QC'),
                   soaWorkType=work, soaCntrnoHb='BOX-'+taskid, soaTruckHb='EXT-9' if work in ('02','16') else 'AIV01',
                   soaScntrPos='1C/040/R01', soaTcntrPos='2C/052/R01', oisVlocation='VESSEL/12')
    return dict(pid=PIDS[edge.kind][0], machNo=edge.name, machType=edge.kind, resultHost=HOST,
                resultPort=str(receiver.port), curTime='1234567890', taskList=[row])


def test_layout_status_reports_workbench_heartbeat_not_gateway_activity():
    with closing(YardDeviceFleet(0, 0)) as fleet:
        fleet.layout_required = True
        assert fleet.snapshot()['scene_status'] is None
        fleet.publish_scene_status('装载岸桥', 4, 16)
        status = fleet.snapshot()['scene_status']
        assert (status['phase'], status['completed'], status['total']) == ('装载岸桥', 4, 16)
        assert status['age_s'] < 1
        with fleet.state_lock:
            fleet.scene_status_at -= 20
        assert fleet.snapshot()['scene_status']['age_s'] >= 20
        with pytest.raises(ValueError):
            fleet.publish_scene_status('装载岸桥', 17, 16)


def test_fleet_and_gate_progress_share_sub_tick_frame_time(monkeypatch):
    # Reproduce the Kit Python 3.12 clock granularity on any platform.
    now = [100.]
    monkeypatch.setattr(time, 'monotonic', lambda: 17.)
    monkeypatch.setattr(time, 'perf_counter', lambda: now[0])
    with closing(YardDeviceFleet(0, 0)) as fleet:
        fleet.clock.apply('start', now[0], 1., 'batch')
        fleet.gate_durations['truck'] = {'entry': 2.}
        fleet._begin_gate({'order_id': 'truck', 'leg': 'entry'})
        fleet.scene_timing = (now[0], {})
        for dt in (.004, .008, .012):
            now[0] = 100. + dt
            state = fleet.snapshot()
            assert state['elapsed_s'] == pytest.approx(dt)
            assert state['scene_timing']['age_s'] == dt
            assert state['gate_motions']['truck']['requested_progress'] == pytest.approx(dt / 2.)
            assert state['gate_motions']['truck']['progress'] == 0.  # still awaiting admission


def test_first_departure_is_timed_from_registration_and_identifies_parked_fleet(monkeypatch):
    with closing(YardDeviceFleet(0, 0)) as fleet:
        fleet.layout_required = True
        start = time.monotonic()
        now = [start]
        monkeypatch.setattr(time, 'monotonic', lambda: now[0])
        packet = dict(run_id='cold-batch', callbackHost=HOST, callbackPort=58473)
        fleet.binding_started_at = start - 3.
        fleet.job_update('/jobs/register', packet)
        now[0] += 5.
        fleet.binding_finished_at = now[0]
        fleet.job_update('/jobs/register', packet)
        fleet.finish_layout('cold-batch', {}, {})
        fleet.acknowledge_scene('cold-batch', {}, {}, moving=0)
        fleet.acknowledge_scene('stale-batch', {}, {}, moving=1, moving_ids=['AIV02'])
        assert fleet.layout['ready_after_s'] == 5. and 'first_motion_s' not in fleet.layout
        now[0] += 2.
        fleet.acknowledge_scene('cold-batch', {}, {}, moving=1, moving_ids=['EXT-001'])
        assert fleet.layout['first_motion_s'] == 7. and 'first_aiv' not in fleet.layout
        now[0] += 1.
        fleet.acknowledge_scene('cold-batch', {}, {}, moving=1, moving_ids=['AIV05'])
        now[0] += 3.
        fleet.acknowledge_scene('cold-batch', {}, {}, moving=1, moving_ids=['AIV01'])
        assert (fleet.layout['first_motion_s'], fleet.layout['first_aiv_motion_s'], fleet.layout['first_aiv']) == (
            7., 8., 'AIV05')
        assert fleet.layout['cold_first_aiv_s'] == 11.


def test_quay_waits_are_snapshots_of_the_current_run():
    with closing(YardDeviceFleet(0, 0)) as fleet:
        fleet.layout_required = True
        fleet.job_update('/jobs/register', dict(run_id='quay', callbackHost=HOST, callbackPort=58473))
        fleet.finish_layout('quay', {}, {})
        records = {'task': dict(vehicle='AIV14', planned_x=-186., wait_s=2.)}
        fleet.acknowledge_scene('stale', {}, {}, quay_returns=records)
        assert 'quay_returns' not in fleet.layout
        fleet.acknowledge_scene('quay', {}, {}, quay_returns=records)
        first = fleet.snapshot()['job_layout']
        records['task'].update(wait_s=3., crossing_x=-186.)
        fleet.acknowledge_scene('quay', {}, {}, quay_returns=records)
        assert first['quay_returns']['task']['wait_s'] == 2.
        assert fleet.snapshot()['job_layout']['quay_returns'] == records


def test_scene_holds_rtg_result_and_gate_arrival_until_actual_completion():
    with closing(Receiver()) as receiver, closing(YardDeviceFleet(0, 0, speed=20.)) as fleet:
        fleet.layout_required = True
        fleet.start()
        rtg = next(edge for edge in fleet.devices if edge.name == 'RTG01')
        plan = dict(id='TOS-job', flow='gate_in', container='BOX-job', steps=[
            dict(command_id='job', device=rtg.name, operation='place', source='EXT-9',
                 target='1D4941', source_device='EXT-9', target_device=rtg.name)])
        run = 'scene-1'
        local_request(fleet.port, '/jobs/register', dict(run_id=run, callbackHost=HOST,
                     callbackPort=receiver.port, job_batch=dict(run_id=run, orders=[plan])))
        fleet.finish_layout(run, {'job': .1}, {plan['id']: {'entry': .1, 'exit': .1}})
        entry = dict(run_id=run, order_id=plan['id'], leg='entry')
        local_request(fleet.port, '/jobs/gate', entry)
        local_request(rtg.port, '/process', task(receiver, rtg, 'job', '16'))
        receiver.wait(1)
        time.sleep(.15)
        assert [report['pid'] for _, report in receiver.reports] == [212]
        assert local_request(rtg.port, '/state')['requested_progress'] == 1.
        assert local_request(rtg.port, '/state')['progress'] == 0.
        assert not local_request(fleet.port, '/jobs/gate', entry)['done']
        fleet.acknowledge_scene(run, {'job': 1.}, {(plan['id'], 'entry'): 1.})
        receiver.wait(2)
        assert receiver.reports[-1][1]['pid'] == 213
        assert local_request(fleet.port, '/jobs/gate', entry)['done']


def test_clearance_requires_current_scene_and_rtg_uses_actual_completed_stroke():
    from iecs_edge_orders import HTTPError, request
    with closing(Receiver()) as receiver, closing(YardDeviceFleet(0, 0, token='test')) as fleet:
        fleet.layout_required = True
        fleet.start()
        rtg = next(edge for edge in fleet.devices if edge.name == 'RTG01')
        plan = dict(id='TOS-job', flow='gate_in', container='BOX-job', steps=[
            dict(command_id='job', device=rtg.name, operation='place', source='EXT-9',
                 target='1D4941', source_device='EXT-9', target_device=rtg.name)])
        run = 'scene-1'
        request(fleet.port, '/jobs/register', dict(run_id=run, callbackHost=HOST,
                callbackPort=receiver.port, job_batch=dict(run_id=run, orders=[plan])), 'test')
        fleet.finish_layout(run, {'job': 1200.}, {})
        request(rtg.port, '/process', task(receiver, rtg, 'job', '16'), 'test')
        receiver.wait(1)
        with pytest.raises(HTTPError, match='403'):
            request(fleet.port, '/jobs/clearances')
        fleet.acknowledge_scene('stale', {'job': 1.}, {}, cleared_trucks={'job'})
        fleet.acknowledge_scene(run, {'job': .5}, {}, cleared_trucks={'unknown'})
        assert request(fleet.port, '/jobs/clearances', token='test')['cleared_trucks'] == []
        fleet.acknowledge_scene(run, {'job': .6}, {}, cleared_trucks={'job'})
        assert request(fleet.port, '/jobs/clearances', token='test') == dict(run_id=run, cleared_trucks=['job'])
        assert not rtg.command['done']
        fleet.acknowledge_scene(run, {'job': 1.}, {})
        receiver.wait(2)
        assert [report['pid'] for _, report in receiver.reports] == [212, 213]
        assert local_request(rtg.port, '/state')['requested_progress'] < 1.
        fleet.job_update('/jobs/finish', dict(run_id=run, job_batch=dict(run_id=run, status='completed')))
        assert request(fleet.port, '/jobs/clearances', token='test') == dict(run_id=None, cleared_trucks=[])


def test_only_real_device_tasks_move_and_report_all_five_flows():
    with closing(Receiver()) as receiver, closing(YardDeviceFleet(0, 0, speed=20.)) as fleet:
        fleet.start()
        state = local_request(fleet.port, '/state')
        assert state['online'] == 76 and state['moving'] == 0
        assert len({r['port'] for r in state['devices']}) == 76
        registration = {'run_id':'test', 'callbackHost':HOST, 'callbackPort':receiver.port}
        assert local_request(fleet.port, '/jobs/register', registration)['success']
        assert local_request(fleet.port, '/jobs/register', registration)['success']
        with pytest.raises(RuntimeError):
            local_request(fleet.port, '/jobs/register', dict(registration, run_id='other'))
        edges = {d.name:d for d in fleet.devices}
        jobs = [('STS01','DSCH'), ('STS02','LOAD'), ('RTG01','16'), ('RTG02','02'), ('RTG03','61'),
                ('RTG04','62'), ('AIV01','DSCH')]
        for name, code in jobs:
            device = edges[name]
            packet = task(receiver, device, name, code)
            assert local_request(device.port, '/process', packet)['accepted']
            assert local_request(device.port, '/process', dict(packet, curTime='later'))['duplicate']
        receiver.wait(2 * len(jobs) + 1)
        aiv = edges['AIV01']
        arrival = next(r for _,r in receiver.reports if r['pid'] == 417)
        assert arrival['taskStatus'] == '7'
        assert local_request(aiv.port, '/state')['phase'] == 'waiting_arrival_ack'
        confirmation = dict(pid=414, machNo=aiv.name, machType=aiv.kind, taskId=aiv.name,
                            receiptType=1, reportTime=arrival['curTime'], updateStatus=1, taskStatus='7')
        with pytest.raises(RuntimeError):
            local_request(aiv.port, '/process', dict(confirmation, taskStatus='8'))
        with pytest.raises(RuntimeError):
            local_request(aiv.port, '/process', dict(confirmation, reportTime='wrong'))
        assert local_request(aiv.port, '/process', confirmation)['accepted']
        assert local_request(aiv.port, '/process', confirmation)['duplicate']
        receiver.wait(2 * len(jobs) + 2)
        by_name = {name:[(p, r) for p,r in receiver.reports if r['machNo'] == name] for name,_ in jobs}
        for name, code in jobs:
            device = edges[name]
            _, receipt, completed, ack = PIDS[device.kind]
            records = by_name[name]
            expected = [receipt, 173, completed] if name == 'STS01' else [receipt, completed]
            if device.kind == 'AIV':
                expected.append(completed)
                assert records[-2][1]['curTime'] != records[-1][1]['curTime']
            assert [r['pid'] for _,r in records] == expected
            assert all(r['taskId'] == name for _,r in records if r['pid'] != 173)
            assert all(not {'runId','commandId','orderId','operation','flow','source','target'} & r.keys() for _,r in records)
            if device.kind == 'RTG':
                assert records[0][1]['tosTaskId'] == 'TOS-'+name
            if name == 'STS01':
                assert 'taskId' not in records[1][1]
            assert all(path == ('/landBoxApply' if r['pid'] == 173 else '/process') for path,r in records)
            final = records[-1][1]
            assert final['taskStatus'] == ('8' if device.kind == 'AIV' else '3')
            assert local_request(device.port, '/state')['status'] == 'done'
            assert local_request(device.port, '/process', dict(pid=ack, machNo=name, machType=device.kind,
                                 taskId=name, receiptType=1, reportTime=final['curTime'], updateStatus=1))['success']
            if device.kind == 'RTG':
                assert final['realOisYlocation'] == ('1C/040/R01' if code in ('02','61') else '2C/052/R01')
            if device.kind == 'QC':
                assert final['soiId'] == 'TOS-'+name
        assert by_name['STS01'][1][1]['vehicleNo'] == 'AIV01'
        assert local_request(edges['AIV02'].port, '/state')['status'] == 'idle'
        snapshot = {'run_id':'test','status':'completed','completed':len(jobs)}
        assert local_request(fleet.port, '/jobs/finish', {'run_id':'test','job_batch':snapshot})['success']
        assert local_request(fleet.port, '/state')['job_batch'] == snapshot


def test_denied_container_release_never_finishes_and_other_devices_keep_working():
    with closing(Receiver()) as receiver, closing(YardDeviceFleet(0, 0, callback_port=receiver.port, speed=20.)) as fleet:
        receiver.grant = '0'
        fleet.start()
        crane, other = fleet.devices[:2]
        packet = task(receiver, crane, 'hold', 'DSCH')
        local_request(crane.port, '/process', packet)
        bad = dict(packet, taskList=[dict(packet['taskList'][0], soaCntrnoHb='DIFFERENT')])
        with pytest.raises(RuntimeError):
            local_request(crane.port, '/process', bad)
        local_request(other.port, '/process', task(receiver, other, 'load', 'LOAD'))
        receiver.wait(4)
        deadline = time.monotonic()+2
        while local_request(crane.port, '/state')['status'] != 'fault' and time.monotonic()<deadline:
            time.sleep(.01)
        assert local_request(crane.port, '/state')['status'] == 'fault'
        assert Counter(row['pid'] for _,row in receiver.reports if row['machNo']==crane.name) == {115:1,173:1}
        assert local_request(other.port, '/state')['status'] == 'done'
        fleet.close()
        assert not fleet.sampler.is_alive() and fleet.report_thread is None
