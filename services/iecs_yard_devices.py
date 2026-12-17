"""Local protocol-driven QC, RTG and AIV simulators for the surveyed yard."""

from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection, HTTPException
import hmac
import json
import math
import os
import threading
import time

from iecs_edge_identity import translate, wire_name, vehicle_kind
from iecs_edge_device import device_kind
from iecs_edge_order_plan import AIV_FLOWS, AIV_GROUPS, YARD_TEST_SLOTS
from iecs_motion_fleet import HOST, MotionDevice, MotionFleet, MotionHandler, motion_time, validate_speed


# Interface manuals QC 1.163, RTG 2.117 and AIV 1.179. Each device owns a
# command, emits its task receipt, then reports progress/completion to IECS.
PIDS = {'QC': (114, 115, 116, 146), 'RTG': (211, 212, 213, 229), 'AIV': (412, 413, 417, 414)}
WORK = {'unload': 'DSCH', 'load': 'LOAD', 'gate_in': '16', 'gate_out': '02', 'transfer': '61'}
STROKE_SECONDS = {'pick': 24., 'place': 24., 'stage': 18., 'approach': 18., 'transport': 36., 'return': 18.}
TERMINAL = {'completed', 'failed', 'cancelled'}


def identifier(value, field):
    if not isinstance(value, str) or not value.strip() or len(value) > 160:
        raise ValueError(f'{field} 必须为有效的非空字符串')
    return value


def callback_port(value):
    if isinstance(value, bool) or not isinstance(value, (int, str)) or not str(value).isdigit():
        raise ValueError('回调端口无效')
    number = int(value)
    if not 1 <= number <= 65535:
        raise ValueError('回调端口无效')
    return number


class YardDevice(MotionDevice):
    def __init__(self, name, role, index):
        super().__init__(name, role, index)
        self.kind = device_kind(name)
        self.command = None
        self.journal = OrderedDict()
        self.outbox = deque()
        self.delivering = None
        self.fault = ''
        self.last_stamp = 0

    def _decode(self, packet):
        issue, _, _, confirm = PIDS[self.kind]
        if (packet.get('machNo'), packet.get('machType')) != (self.name, self.kind):
            raise ValueError('PID 报文的目标设备不匹配')
        if packet['pid'] == confirm:
            return None
        if packet['pid'] != issue:
            raise ValueError(f'{self.name} 不支持 PID {packet["pid"]}')
        rows = packet.get('taskList')
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
            raise ValueError('每台设备的每次派发须含一个 taskList 工步')
        row = rows[0]
        task = identifier(row.get('taskId'), 'taskId')
        order = identifier(row.get('tosTaskId'), 'tosTaskId')
        if (packet.get('commandId', task), packet.get('orderId', order)) != (task, order):
            raise ValueError('设备 taskId/tosTaskId 与派发的工步、订单不匹配')
        work = str(row.get('operationCode' if self.kind == 'AIV' else 'soaWorkType', ''))
        flow = {**{v: k for k, v in WORK.items()}, '62': 'transfer'}.get(work)
        box = identifier(row.get('containerNo' if self.kind == 'AIV' else 'soaCntrnoHb'), '箱号')
        if not flow or packet.get('flow', flow) != flow or packet.get('container', box) != box:
            raise ValueError('派发信息与设备任务的作业代码或箱号不符')
        std_type = ('1', '1') if self.kind == 'QC' else ('0', '0')
        if (str(row.get('taskType', std_type[0])), str(row.get('soaTaskType', std_type[1]))) != std_type:
            raise ValueError('仅接受新下发的作业任务')
        truck = row.get('vehicleNo') or row.get('soaTruckHb') or packet.get('vehicleNo')
        if self.fleet.aiv_only:
            if flow not in AIV_FLOWS:
                raise ValueError('全 AIV 模式不接收外集卡作业')
            if self.kind != 'AIV' and (
                    truck not in self.fleet.aiv_slots
                    or row.get('soaTruckHb', truck) != truck
                    or row.get('vehicleType', 'AIV') != 'AIV'
                    or row.get('soaTruckType', 'AIV') != 'AIV'):
                raise ValueError('吊机须与本批次登记的 AIV 交接')
        if self.kind == 'QC':
            if flow == 'unload' and not truck:
                raise ValueError('卸船放箱申请需要已派车辆编号')
            default_operation = 'pick' if flow == 'unload' else 'place'
            source, target = ((row.get('oisVlocation'), truck) if flow == 'unload'
                              else (truck, row.get('oisVlocation')))
        elif self.kind == 'RTG':
            default_operation = 'pick' if work in ('LOAD', '02', '61') else 'place'
            source, target = row.get('soaScntrPos'), row.get('soaTcntrPos')
        else:
            default_operation = ('return' if row.get('targetDeviceNo') == 'PARK'
                                 else 'transport' if str(row.get('taskSerial', 1)) == '2' else 'approach')
            source, target = row.get('oisVlocation'), row.get('oisYlocation') or row.get('targetDeviceNo')
            if flow == 'load':
                source, target = target, source
        if packet.get('resultHost') != HOST:
            raise ValueError('数字堆场仅接入本机 IECS 回调')
        port = callback_port(packet.get('resultPort'))
        run_id, context = self.fleet.command_context(packet.get('runId'), port, task)
        if context and (context['device'], context['order'], context['flow'], context['container']) != (
                self.name, order, flow, box):
            raise ValueError('手册任务的设备、TOS 任务号、作业类型或箱号与已登记工单不符')
        operation = context.get('operation', packet.get('operation', default_operation))
        if self.fleet.aiv_only and context and self.kind != 'AIV':
            assigned = context['targetDevice'] if operation == 'pick' else context['sourceDevice']
            if truck != assigned:
                raise ValueError('吊机交接车辆与已登记的 AIV 不符')
        if operation not in STROKE_SECONDS:
            raise ValueError('未知业务流程或工步')
        if self.kind == 'QC' and flow not in ('load', 'unload'):
            raise ValueError('此工单不经过岸桥')
        if self.kind == 'AIV' and flow in ('gate_in', 'gate_out'):
            raise ValueError('外集卡进提箱由外车和场桥交接')
        if (operation in ('pick', 'place')) != (self.kind in ('QC', 'RTG')):
            raise ValueError('设备类型与工步不匹配')
        expected_work = '62' if self.kind == 'RTG' and flow == 'transfer' and operation == 'place' else WORK[flow]
        if str(work) != expected_work:
            raise ValueError(f'{self.kind}/{flow}/{operation} 的作业代码应为 {expected_work}')
        fields = dict(taskId=task, tosTaskId=order, commandId=task, orderId=order, runId=run_id,
                      container=box, flow=flow, operation=operation, work_code=expected_work,
                      source=context.get('source') or packet.get('source') or source or '',
                      target=context.get('target') or packet.get('target') or target or '')
        if self.kind == 'AIV' and context.get('navigation'):
            route = row.get('roadPlanning')
            path = next((name for name, points in context['navigation'].items() if points == route), None)
            if (not route or not path or row.get('taskEnd') != route[-1]['coordinate']
                    or row.get('curWorkPosition') != 1
                    or (context.get('qc_lane') is not None and row.get('qcWorkLaneNo') != context['qc_lane'])):
                raise ValueError('AIV 任务的路径、作业车道或前箱位置与已校验布局不一致')
            if operation == 'return' and path in context.get('return_timings', {}):
                fields['return_lane'] = path
        if self.kind == 'RTG':
            fields['yard_slot'] = (source if operation == 'pick' else target) or fields['source' if operation == 'pick' else 'target']
        elif self.kind == 'QC':
            fields['vLocation'] = str(row.get('oisVlocation') or '')
            fields['iso'] = str(row.get('soaIsoHb') or '22G1')
            lane = str(row.get('soaWorklane', '1'))
            if lane not in ('1', '2', '3', '4', '5', '6'):
                raise ValueError('岸桥作业车道编号应为 1 至 6')
            fields['quay_lane'] = int(lane)
        if truck:
            fields['vehicleNo'] = truck
        for k in ('sourceDevice', 'targetDevice', 'targetDeviceNo', 'soaTruckType'):
            if k in context or k in row or k in packet:
                fields[k] = context.get(k, row.get(k, packet.get(k)))
        if 'travel_seconds' in context:
            fields['travel_seconds'] = context.get('return_timings', {}).get(
                fields.get('return_lane'), context['travel_seconds'])
            fields['scene_controlled'] = True
        if 'staged_seconds' in context:
            fields['staged_seconds'] = context['staged_seconds']
        return fields, port

    def _report(self, cmd, receipt, final=True):
        _, ack, result, _ = PIDS[self.kind]
        self.last_stamp = max(self.last_stamp + 1, time.time_ns() // 1_000_000)
        stamp = str(self.last_stamp)
        fields = cmd['fields']
        body = dict(pid=ack if receipt else result, machNo=self.name, machType=self.kind,
                    curTime=stamp, resultHost=HOST, resultPort=str(self.port), taskId=fields['taskId'])
        if receipt:
            body.update(operationStatus=2, reportTime=cmd['issued_at'],
                        preEndTime=str(self.last_stamp + round(1000 * cmd['duration'] / self.clock.speed)))
            if self.kind == 'AIV':
                body.update(receiptStage='1', receiptMsg='', taskStatus='0')
            else:
                body.update(checkResultMsg='')
            if self.kind == 'RTG':
                body['tosTaskId'] = fields['tosTaskId']
        elif self.kind == 'AIV':
            arrival = '7' if fields['operation'] == 'transport' else '6'
            body.update(taskStatus='8' if final else arrival, operationCode=fields['work_code'],
                        result='1')
        else:
            body.update(taskStatus='3', soiCntrno=fields['container'], soiWorkType=fields['work_code'], grabBoxNum=1)
            if self.kind == 'RTG':
                body.update(taskType=0, realOisYlocation=fields['yard_slot'])
                if fields['flow'] == 'load':
                    body['boxDirection'] = 1
            else:
                slot, iso = fields['vLocation'], fields['iso']
                # The local yard models a single container and automated crane operator.
                body.update(soiId=fields['tosTaskId'], departureStatus=1, empNo='SIM-AUTO', lanNum=fields['quay_lane'],
                            soiWorkflow=1, workCntrNum=1, cntrSize=1 if iso.startswith('2') else 3 if iso.startswith('L') else 2,
                            vLocation=slot, deckLocation='1' if slot[-2:].isdigit() and int(slot[-2:]) >= 80 else '0')
                if fields['flow'] == 'unload':
                    body['boxDirection'] = '1'
        cmd['reports'][stamp] = ('0' if receipt else '1', body.get('taskStatus'))
        self.outbox.append((cmd['port'], body))
        self.fleet.wakeup.set()

    def _confirm(self, packet):
        key = packet.get('taskId', packet.get('commandId'))
        cmd = self.journal.get(key)
        if not cmd:
            raise ValueError('没有该工步的回执')
        receipt = str(packet.get('receiptType'))
        stamp = packet.get('reportTime')
        report = cmd['reports'].get(stamp)
        if (not report or receipt != report[0] or str(packet.get('updateStatus')) != '1'
                or packet.get('tosTaskId', cmd['fields']['tosTaskId']) != cmd['fields']['tosTaskId']
                or (self.kind == 'AIV' and receipt == '1' and str(packet.get('taskStatus', report[1])) != report[1])):
            raise ValueError('回执类型、更新时间戳或结果不匹配')
        duplicate = stamp in cmd['confirmed']
        cmd['confirmed'].add(stamp)
        if self.kind == 'AIV' and report[1] in ('6', '7'):
            cmd['arrival_confirmed'] = True
            self.fleet.wakeup.set()
        return {'success': True, 'accepted': True, 'duplicate': duplicate, 'taskId': key}

    def accept(self, packet, batch):
        if 'pid' not in packet:
            if batch is None:
                raise ValueError('边缘设备通过 PID 报文接收工步')
            return super().accept(packet, batch)
        packet = translate(packet, self.fleet.registry_devices, incoming=True)
        decoded = self._decode(packet)
        with self.lock:
            if not self.online:
                raise RuntimeError('边缘设备离线')
            if decoded is None:
                return self._confirm(packet)
            fields, port = decoded
            key = fields['commandId']
            previous = self.journal.get(key)
            if previous:
                if previous['fields'] != fields or previous['port'] != port:
                    raise ValueError('重复 commandId 的报文内容不同')
                return {'success': True, 'accepted': True, 'duplicate': True, 'commandId': key}
            self._sync()
            if self.fault or (self.command and not self.command['done']):
                raise RuntimeError(self.fault or '设备正在执行其他工步')
            if self.clock.status not in ('running', 'paused'):
                raise RuntimeError('边缘设备尚未就绪')
            duration = fields.get('travel_seconds', STROKE_SECONDS[fields['operation']])
            if self.command and 'staged_seconds' in fields:
                previous_fields = self.command['fields']
                if (self.command['done'] and previous_fields['operation'] == 'stage'
                        and previous_fields['orderId'] == fields['orderId']
                        and previous_fields['runId'] == fields['runId']):
                    duration = fields['staged_seconds']
            # Only Kit can certify motion already made by the empty QC spreader.
            # RTGs instead recalculate their stroke from the actual current axes.
            credit = 0.
            if self.kind == 'QC' and fields.get('scene_controlled'):
                with self.fleet.state_lock:
                    if self.fleet.owner == fields['runId']:
                        credit = self.fleet.prepositioned.get(key, 0.)
            cmd = dict(fields=fields, port=port, start=self.clock.elapsed(motion_time()) - credit,
                       duration=duration,
                       issued_at=str(packet.get('curTime', '')),
                       done=False, reports={}, confirmed=set(), arrived=False, arrival_confirmed=False, landing='pending' if
                       self.kind == 'QC' and fields['flow'] == 'unload' else '')
            self.command = self.journal[key] = cmd
            if len(self.journal) > 512:
                self.journal.popitem(last=False)
            self._report(cmd, True)
        return {'success': True, 'accepted': True, 'duplicate': False, 'commandId': key}

    def _requested_progress(self, at):
        command = self.command
        if command is None:
            return 0.
        limit = .7 if command['landing'] in ('pending', 'waiting_landing') else 1.
        return min(limit, max(0., (self.clock.elapsed(at) - command['start']) / command['duration']))

    def _progress(self, at):
        requested = self._requested_progress(at)
        if self.command and self.command['fields'].get('scene_controlled'):
            task = self.command['fields']['commandId']
            approved = self.fleet.scene_progress.get(task, 0.)
            # RTG layout times cover the longest possible approach. Only the
            # scene knows when this actual lift, placement and retraction end.
            if self.kind == 'RTG' and approved == 1.:
                return 1.
            return min(requested, approved)
        return requested

    def tick_reports(self, at, pool):
        with self.lock:
            self._sync()
            if self.delivering and self.delivering.done():
                self.fault, answer = self.delivering.result()
                self.delivering = None
                _, previous = self.outbox.popleft()
                if previous['pid'] == 173 and not self.fault:
                    if str(answer.get('cntrReleaseFlag')) != '1':
                        self.fault = 'IECS 未准许岸桥放箱'
                    else:
                        granted = self.command
                        granted['start'] = self.clock.elapsed(at) - .7 * granted['duration']
                        granted['landing'] = 'granted'
            cmd = self.command
            if cmd and not cmd['done'] and self.online and not self.fault:
                progress = self._progress(at)
                if cmd['landing'] == 'pending' and progress >= .7:
                    fields = cmd['fields']
                    self.last_stamp = max(self.last_stamp+1, time.time_ns()//1_000_000)
                    body = dict(pid=173, machType=self.kind, machNo=self.name, resultHost=HOST,
                                resultPort=str(self.port), cntrNo=fields['container'], vehicleNo=fields['vehicleNo'],
                                laneNum=fields['quay_lane'], curTime=str(self.last_stamp))
                    cmd['landing'] = 'waiting_landing'
                    self.outbox.append((cmd['port'], body))
                if progress >= 1. and cmd['landing'] in ('', 'granted'):
                    if self.kind == 'AIV' and not cmd['arrived']:
                        cmd['arrived'] = True
                        self._report(cmd, False, final=False)
                    elif self.kind != 'AIV' or cmd['arrival_confirmed']:
                        cmd['done'] = True
                        self._report(cmd, False)
            if self.outbox and self.delivering is None and not self.fault:
                self.delivering = pool.submit(self.fleet.deliver, *self.outbox[0])

    def sample(self, at):
        with self.lock:
            self._sync()
            cmd = self.command
            status = ('fault' if self.fault else 'idle' if not cmd else
                      'done' if cmd['done'] else self.clock.status)
            phase = status
            if cmd and not self.fault and not cmd['done']:
                if cmd['landing'] == 'waiting_landing':
                    phase = 'waiting_landing'
                elif cmd['arrived'] and not cmd['arrival_confirmed']:
                    phase = 'waiting_arrival_ack'
            row = dict(cmd['fields']) if cmd else {}
            row.update(id=self.name, role=self.role, machType=self.kind, port=self.port, online=self.online,
                       seq=self.clock.commands, run_id=row.get('runId', ''), sample_time=at,
                       elapsed_s=self.clock.elapsed(at), speed=self.clock.speed, status=status,
                       phase=phase,
                       progress=self._progress(at), duration_s=cmd['duration'] if cmd else 0., fault=self.fault)
            if profile := self.fleet.registry_devices.get(self.name):
                row.update(machNo=wire_name(profile), machType=vehicle_kind(profile) or self.kind)
            if cmd and cmd['fields'].get('scene_controlled'):
                row['requested_progress'] = self._requested_progress(at)
                row['progress_limit'] = .7 if cmd['landing'] in ('pending', 'waiting_landing') else 1.
            return row


class YardHandler(MotionHandler):
    max_packet_size = 65536

    def token_valid(self):
        token = self.server.fleet.token
        return not token or hmac.compare_digest(self.headers.get('X-IECS-Token', '').encode(), token.encode())

    def authorized_packet(self, packet):
        return 'pid' not in packet or self.token_valid()

    def do_GET(self):
        if self.server.device or self.path not in ('/jobs/layout', '/jobs/activity', '/jobs/clearances'):
            return super().do_GET()
        if not self.token_valid():
            return self.reply(403, {'error': 'IECS 令牌无效'})
        fleet = self.server.fleet
        if self.path == '/jobs/clearances':
            with fleet.state_lock:
                state = dict(run_id=fleet.owner, cleared_trucks=sorted(fleet.cleared_trucks))
            return self.reply(200, state)
        if self.path == '/jobs/activity':
            # Omit the order manifest and accumulated receipt history from
            # the status line polled by the CLI during a running batch.
            state = fleet.snapshot()
            fields = ('id', 'commandId', 'status', 'online', 'progress', 'requested_progress', 'fault')
            self.reply(200, dict(
                devices=[{key: row[key] for key in fields if key in row} for row in state['devices']],
                scene_status=state['scene_status'], traffic_wait=state['traffic_wait'],
                run_id=state['job_layout'].get('run_id'),
                first_motion_s=state['job_layout'].get('first_motion_s'),
                first_aiv_motion_s=state['job_layout'].get('first_aiv_motion_s'),
                cold_first_aiv_s=state['job_layout'].get('cold_first_aiv_s'),
                first_aiv=state['job_layout'].get('first_aiv')))
            return
        with fleet.state_lock:
            state = dict(scene_routes=fleet.layout_required, registry_devices=fleet.registry_devices, job_layout=dict(fleet.layout, navigation=fleet.navigation) if fleet.layout.get("status") == "ready" else fleet.layout,
                         scene_status=fleet._scene_status())
        self.reply(200, state)

    def do_POST(self):
        if self.server.device or self.path not in ('/jobs/register', '/jobs/progress', '/jobs/finish', '/jobs/gate'):
            return super().do_POST()
        if self.headers.get_content_type() != 'application/json' or self.headers.get('Origin') or not self.token_valid():
            return self.reply(403, {'success': False, 'error': '仅接收本机 IECS 的 JSON 请求'})
        try:
            size = int(self.headers.get('Content-Length', 0))
            if not 0 < size <= 2_000_000:
                raise ValueError('任务摘要长度无效')
            packet = json.loads(self.rfile.read(size))
            if not isinstance(packet, dict):
                raise ValueError('需要 JSON 对象')
            reply = self.server.fleet.job_update(self.path, packet)
        except (ValueError, TypeError, KeyError, RecursionError) as exc:
            return self.reply(400, {'success': False, 'error': str(exc)})
        except RuntimeError as exc:
            return self.reply(409, {'success': False, 'error': str(exc)})
        self.reply(200, reply)


class YardDeviceFleet(MotionFleet):
    device_type = YardDevice
    handler_type = YardHandler

    def __init__(self, port=None, first_device_port=None, *, callback_port=None, speed=10., token=None,
                 aiv_only=False):
        if port is None:
            port = int(os.getenv('SMARTPORT_IECS_YARD_PORT', '48672'))
        if first_device_port is None:
            first_device_port = int(os.getenv('SMARTPORT_IECS_YARD_FIRST_DEVICE_PORT', '48901'))
        self.aiv_only = aiv_only
        super().__init__(port, first_device_port, groups=AIV_GROUPS if aiv_only else None)
        self.aiv_slots = {d.name for d in self.devices if d.role == 'AIV'}
        self.token = os.getenv('SMARTPORT_IECS_TOKEN', '') if token is None else token
        self.start_speed = validate_speed(speed)
        self.configured_callback = None
        if callback_port is not None:
            self.set_callback(callback_port)
        self.owner = self.job_port = None
        self.job_batch = {}
        self.navigation = {}
        self.planned = {}
        self.registry_devices = {}
        if aiv_only:
            # Internal two-digit keys remain stable for the road graph. The
            # web workbench, PID messages and 3D labels use the same aliases.
            for device in self.devices:
                vehicle = device.role == 'AIV'
                if vehicle:
                    name = f'AIV{device.index:03}'
                elif device.role == 'RTG':
                    # The surveyed RTG labels use the yard block, e.g. 1D.
                    name = 'RTG_' + YARD_TEST_SLOTS[device.index - 1][:2]
                else:
                    name = f'STS_{device.index:02}'
                self.registry_devices[device.name] = dict(
                    scene_id=name, registry_number=name, display_name=name, vehicle_type='aiv' if vehicle else '')
        self.layout_required = False
        self.staging_stops = ()
        self.layout = {}
        self.registered_at = None
        self.first_batch_registered = threading.Event()
        self.binding_started_at = self.binding_finished_at = None
        self.scene_status = None
        self.scene_status_at = None
        self.gates = {}
        self.gate_durations = {}
        self.scene_progress = {}
        self.prepositioned = {}
        self.cleared_trucks = set()
        self.gate_progress = {}
        self.traffic_wait = {}
        self.traffic_moving = self.peak_traffic_moving = 0
        self.closed_runs = deque(maxlen=256)
        self.wakeup, self.end_reports = threading.Event(), threading.Event()
        self.lifecycle_lock = threading.Lock()
        self.report_thread = None
        for device in self.devices:
            device.fleet = self

    def set_callback(self, port):
        number = callback_port(port)
        with self.state_lock:
            if getattr(self, 'owner', None) and self.job_port != number:
                raise RuntimeError('已有 IECS 批次占用回调端口')
            self.configured_callback = number

    def command_context(self, run, port, task):
        with self.state_lock:
            if self.owner and run in (None, self.owner) and self.job_port == port:
                if self.layout_required and self.layout.get('status') != 'ready':
                    raise ValueError('请等待行车路线标定完成')
                if self.planned and task not in self.planned:
                    raise ValueError('工步号未在当前工单清单中登记')
                return self.owner, self.planned.get(task, {})
            if not self.owner and self.configured_callback == port and run not in self.closed_runs:
                return (identifier(run, 'runId') if run is not None else f'local-{port}'), {}
            raise ValueError('工步不属于当前已登记的 IECS/回调端口')

    def task_index(self, batch):
        planned = {}
        for order in batch.get('orders', []):
            if self.aiv_only and (order.get('flow') not in AIV_FLOWS or 'external_vehicle' in order
                                  or order.get('vehicle') not in self.aiv_slots):
                raise ValueError('全 AIV 模式仅允许登记 AIV 的卸船、装船和场内转栈任务')
            for step in order['steps']:
                key = identifier(step['command_id'], 'command_id')
                if key in planned:
                    raise ValueError('批次中存在重复工步号')
                if self.aiv_only:
                    carrier = order['vehicle']
                    expected = {'pick': 'target_device', 'place': 'source_device'}.get(step['operation'], 'device')
                    if step[expected] != carrier or step['device'] not in self.registry_devices:
                        raise ValueError('工步设备或 AIV 与已登记的工单不符')
                planned[key] = dict(order=order['id'], flow=order['flow'], container=order['container'],
                                    device=step['device'], operation=step['operation'], source=step['source'],
                                    target=step['target'], sourceDevice=step['source_device'], targetDevice=step['target_device'])
        return planned

    def finish_layout(self, run, timings, gate_durations, error='', *,
                      traffic_conflicts=None, quay_lanes=None, staged_timings=None, stage_assignments=None,
                      navigation=None, return_timings=None):
        with self.state_lock:
            if self.owner != run:
                return
            if not error:
                for key, seconds in timings.items():
                    self.planned[key]['travel_seconds'] = seconds
                for key, seconds in (staged_timings or {}).items():
                    self.planned[key]['staged_seconds'] = seconds
                for key, options in (return_timings or {}).items():
                    self.planned[key]['return_timings'] = options
                for key, stand in (stage_assignments or {}).items():
                    self.planned[key].update(target=stand, targetDevice=stand)
                self.gate_durations = gate_durations
            self.navigation = navigation or {}
            for key, options in self.navigation.items():
                self.planned[key]['navigation'] = options
                self.planned[key]['qc_lane'] = (quay_lanes or {}).get(self.planned[key]['order'])
            self.layout = dict(run_id=run, status='failed' if error else 'ready',
                               truck_clearances=True, return_timings=return_timings or {},
                               error=error, timings=timings if not error else {},
                               traffic_conflicts=traffic_conflicts or {}, quay_lanes=quay_lanes or {},
                               staged_timings=staged_timings or {}, stage_assignments=stage_assignments or {})
            if not error and self.registered_at is not None:
                self.layout['ready_after_s'] = round(time.monotonic() - self.registered_at, 2)

    def publish_scene_status(self, phase, completed=None, total=None):
        """Record the actual workbench phase and its heartbeat, independently of the gateway."""
        phase = identifier(phase, '工作台阶段')
        if (completed is None) != (total is None) or (completed is not None and
                (type(completed) is not int or type(total) is not int or not 0 <= completed <= total)):
            raise ValueError('工作台准备进度无效')
        with self.state_lock:
            self.scene_status = dict(phase=phase, completed=completed, total=total)
            self.scene_status_at = time.monotonic()

    def _scene_status(self):
        # Caller owns state_lock; age is computed on read, so a stuck workbench
        # cannot make an old heartbeat look fresh just because the gateway lives.
        if self.scene_status_at is None:
            return None
        return dict(self.scene_status, age_s=round(max(0., time.monotonic() - self.scene_status_at), 1))

    def acknowledge_scene(self, run, tasks, gates, *, waits=None, moving=0, moving_ids=(), cleared_trucks=(),
                          quay_returns=None, prepositioned=None):
        with self.state_lock:
            if not run or run != self.owner:
                return
            self.traffic_wait = dict(waits or {})
            for key, seconds in (prepositioned or {}).items():
                duration = self.layout.get('timings', {}).get(key, 0.)
                if (self.planned.get(key, {}).get('operation') in ('pick', 'place')
                        and 0. < seconds < .7 * duration):
                    self.prepositioned[key] = seconds
            if quay_returns and self.layout.get('quay_returns') != quay_returns:
                self.layout = dict(self.layout, quay_returns={k: v.copy() for k, v in quay_returns.items()})
            self.traffic_moving = moving
            self.peak_traffic_moving = max(self.peak_traffic_moving, moving)
            if moving and self.registered_at is not None and 'first_motion_s' not in self.layout:
                self.layout = dict(self.layout, first_motion_s=round(time.monotonic() - self.registered_at, 2))
            if moving and self.registered_at is not None and 'first_aiv_motion_s' not in self.layout:
                if ids := sorted(key for key in moving_ids if key.startswith('AIV')
                                 and vehicle_kind(self.registry_devices.get(key, {})) != 'ITK'):
                    now = time.monotonic()
                    self.layout = dict(self.layout, first_aiv=ids[0],
                                       first_aiv_motion_s=round(now - self.registered_at, 2))
                    if (self.binding_started_at is not None and self.binding_finished_at is not None
                            and self.registered_at <= self.binding_finished_at):
                        self.layout['cold_first_aiv_s'] = round(now - self.binding_started_at, 2)
            for key, progress in tasks.items():
                if key in self.layout.get('timings', {}) and 0. <= progress <= 1.:
                    self.scene_progress[key] = max(progress, self.scene_progress.get(key, 0.))
            # Latch only a scene-certified lift off a truck, never a clock
            # estimate, a pick onto a truck, or a previous batch's command.
            for key in cleared_trucks:
                if (self.planned.get(key, {}).get('operation') == 'place'
                        and self.scene_progress.get(key, 0.) > 0.):
                    self.cleared_trucks.add(key)
            for (order, leg), progress in gates.items():
                if order in self.gates and self.gates[order]['leg'] == leg and 0. <= progress <= 1.:
                    key = order, leg
                    self.gate_progress[key] = max(progress, self.gate_progress.get(key, 0.))

    def _gate_state(self, motion, at):
        requested = min(1., max(0., (self.clock.elapsed(at) - motion['start']) / motion['duration_s']))
        progress = min(requested, self.gate_progress.get((motion['order'], motion['leg']), 0.))
        return dict(leg=motion['leg'], progress=progress, done=progress >= 1.,
                    requested_progress=requested, duration_s=motion['duration_s'])

    def _begin_gate(self, packet):
        order, leg = packet.get('order_id'), packet.get('leg')
        if leg not in ('entry', 'exit') or order not in self.gate_durations:
            raise ValueError('未找到已标定的外车进出场路线')
        now = motion_time()
        previous = self.gates.get(order)
        if previous and previous['leg'] == leg:
            return self._gate_state(previous, now)
        if leg == 'exit' and (not previous or not self._gate_state(previous, now)['done']):
            raise ValueError('外车尚未到达交接位')
        if leg == 'entry' and previous:
            raise ValueError('本单外车已进场')
        motion = dict(order=order, leg=leg, start=self.clock.elapsed(now), duration_s=self.gate_durations[order][leg])
        self.gates[order] = motion
        return self._gate_state(motion, now)

    def job_update(self, path, packet):
        run = identifier(packet.get('run_id'), 'run_id')
        if path == '/jobs/gate':
            with self.state_lock:
                if run != self.owner or self.layout.get('status') != 'ready':
                    raise RuntimeError('当前脚本未登记或路线尚未准备好')
                return self._begin_gate(packet)
        batch = packet.get('job_batch', {'run_id':run, 'status':'starting'} if path == '/jobs/register' else None)
        if not isinstance(batch, dict) or batch.get('run_id', run) != run:
            raise ValueError('任务摘要的批次不匹配')
        with self.state_lock:
            if path == '/jobs/register':
                if packet.get('callbackHost') != HOST:
                    raise ValueError('仅支持本机 IECS')
                port = callback_port(packet.get('callbackPort'))
                if (port in {self.port, *(device.port for device in self.devices)}
                        or self.configured_callback not in (None, port)):
                    raise ValueError('IECS 回调端口与设备或配置冲突')
                if self.owner and (self.owner, self.job_port) != (run, port) or run in self.closed_runs:
                    raise RuntimeError('已有其他 IECS 脚本占用设备或批次已结束')
                if not self.owner:
                    self.planned = self.task_index(batch)
                    self.owner, self.job_port = run, port
                    self.registered_at = time.monotonic()
                    self.first_batch_registered.set()
                    self.job_batch = batch
                    self.layout = dict(run_id=run, status='preparing' if self.layout_required else 'ready')
                    self.gates = {}
                    self.gate_durations = {}
                    self.scene_progress = {}
                    self.prepositioned.clear()
                    self.cleared_trucks.clear()
                    self.gate_progress = {}
                    self.traffic_wait = {}
                    self.traffic_moving = self.peak_traffic_moving = 0
            else:
                if path == '/jobs/finish' and not self.owner and self.job_batch == batch and run in self.closed_runs:
                    return {'success': True, 'run_id': run}
                if run != self.owner:
                    raise RuntimeError('当前脚本未登记')
                if path == '/jobs/finish':
                    if batch.get('status') not in TERMINAL:
                        raise ValueError('需要完成、失败或取消的最终状态')
                    self.closed_runs.append(run)
                    self.owner = self.job_port = None
                    self.cleared_trucks.clear()
                    self.traffic_wait = {}
                    self.traffic_moving = 0
                elif not self.planned:
                    self.planned = self.task_index(batch)
                # The request owns this parsed JSON object. Publish the whole new snapshot once.
                self.job_batch = batch
        return {'success': True, 'run_id': run}

    def deliver(self, port, packet):
        raw = json.dumps(translate(packet, self.registry_devices), ensure_ascii=False).encode()
        error = ''
        for attempt in range(3):
            if self.end_reports.is_set():
                return '', {}
            conn = HTTPConnection(HOST, port, timeout=2.)
            try:
                headers = {'Content-Type': 'application/json'}
                if self.token:
                    headers['X-IECS-Token'] = self.token
                if packet['machType'] == 'AIV':
                    headers['interSendNum'] = str(attempt + 1)
                conn.request('POST', '/landBoxApply' if packet['pid'] == 173 else '/process', raw, headers)
                reply = conn.getresponse()
                body = reply.read(65537)
                if reply.status >= 300 or len(body) > 65536:
                    raise ValueError(f'HTTP {reply.status}')
                answer = json.loads(body) if body.strip() else {}
                if not isinstance(answer, dict) or answer.get('success') is False:
                    raise ValueError('IECS 拒绝回执')
                return '', answer
            except (OSError, ValueError, AttributeError, HTTPException) as exc:
                error = f'{packet["machNo"]} PID {packet["pid"]} 回报失败：{exc}'
            finally:
                conn.close()
            if attempt < 2:
                self.end_reports.wait(.15 * (attempt + 1))
        return error, {}

    def _run_reports(self):
        with ThreadPoolExecutor(max_workers=12, thread_name_prefix='IECS yard reports') as pool:
            while not self.end_reports.is_set():
                self.wakeup.clear()
                at = motion_time()
                for device in self.devices:
                    device.tick_reports(at, pool)
                self.wakeup.wait(.04)

    def start(self):
        with self.lifecycle_lock:
            if self.resources:
                return
            super().start()
            try:
                super().control('start', speed=self.start_speed)
                self.end_reports.clear()
                self.report_thread = threading.Thread(target=self._run_reports, name='IECS yard task feedback', daemon=True)
                self.report_thread.start()
            except BaseException:
                super().close()
                raise

    def close(self):
        with self.lifecycle_lock:
            self.end_reports.set()
            self.wakeup.set()
            if self.report_thread:
                self.report_thread.join()
                self.report_thread = None
            super().close()

    def control(self, action, speed=None):
        if action == 'start' and self.resources:
            return self.snapshot()
        return super().control(action, speed)

    @staticmethod
    def feedback_offsets(device, row):
        if not math.isfinite(row['progress']) or not 0. <= row['progress'] <= 1.:
            raise ValueError(f'{device.name} 工步反馈进度无效')
        return ()

    @staticmethod
    def project_feedback(device, state, age, offsets):
        elapsed = age * state['speed']
        state['elapsed_s'] += elapsed
        limit = .7 if state['phase'] == 'waiting_landing' else 1.
        if 'requested_progress' in state:
            state['requested_progress'] = min(state['progress_limit'],
                state['requested_progress'] + elapsed / state['duration_s'])
        else:
            state['progress'] = min(limit, state['progress'] + elapsed / state['duration_s'])
        return state

    def snapshot(self):
        state = super().snapshot()
        with self.state_lock:
            now = state['sample_time']
            state.update(mode='yard_protocol_fleet', aiv_only=self.aiv_only,
                         registry_devices=self.registry_devices, job_batch=self.job_batch,
                         job_layout=self.layout, scene_routes=self.layout_required,
                         scene_status=self._scene_status(),
                         staging_stops=self.staging_stops,
                         traffic_wait=self.traffic_wait.copy(), traffic_moving=self.traffic_moving,
                         peak_traffic_moving=self.peak_traffic_moving,
                         gate_motions={key: self._gate_state(motion, now) for key, motion in self.gates.items()})
        return state
