"""Standalone equipment state machines for the local IECS pilot."""

import json
import queue
import re
import time
from datetime import datetime
from functools import partial
from pathlib import Path

from iecs_external_http import ExternalConfig, ExternalHTTP, OUTBOUND_TELEMETRY
from iecs_unload_exchange import HEARTBEATS, PING


DEVICE_PREFIXES = {'STS': 'QC', 'RTG': 'RTG', 'AIV': 'AIV'}
EDGE_CONFIG = Path(__file__).resolve().parents[1] / 'omniverse/config/iecs_edge_devices.json'


def device_kind(name):
    match = re.fullmatch(r'(STS|RTG|AIV)\d{2,6}', name)
    if not match:
        raise ValueError('设备编号应为 STS、RTG 或 AIV 加数字，例如 RTG06')
    return DEVICE_PREFIXES[match[1]]


def load_fleet_config(path=EDGE_CONFIG):
    config = json.loads(path.read_text(encoding='utf-8'))
    port, devices = config['iecsPort'], config['devices']
    for name in devices:
        device_kind(name)
    ports = [port, *devices.values()]
    if (any(type(value) is not int or not 1 <= value <= 65535 for value in ports)
            or len(set(ports)) != len(ports)):
        raise ValueError('IECS 和各边缘设备需要使用不同的合法端口')
    scene, scene_devices = config.get('scene', ''), config.get('sceneDevices', {})
    if not isinstance(scene, str) or not isinstance(scene_devices, dict):
        raise ValueError('本机场景或设备绑定格式无效')
    if scene_devices:
        if not scene or scene_devices.keys() != devices.keys():
            raise ValueError('每个边缘端口都需要绑定该场景中的一个设备')
        if any(not isinstance(name, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', name)
               or (name in devices and name != alias) for alias, name in scene_devices.items()):
            raise ValueError('场景设备编号无效或与报文编号冲突')
        if len(set(scene_devices.values())) != len(devices):
            raise ValueError('同一场景设备只能绑定一个边缘端口')
    return port, devices, scene, scene_devices


def load_edge_config(path=EDGE_CONFIG):
    port, devices, _, _ = load_fleet_config(path)
    return port, devices


def print_exchange(record, *, log):
    direction = '收到 IECS 指令' if record['direction'] == 'received' else '发送至 IECS'
    now = datetime.now().isoformat(sep=' ', timespec='milliseconds')
    log(f'[{now}] {direction}  PID {record["pid"]}  {record["path"]}  HTTP {record["status"]}\n'
        f'  报文 {record["request"]}\n  回执 {record["response"] or record["error"] or ""}')


class EdgeDevice:
    """One device owns its task and reports its own state over HTTP."""

    def __init__(self, name, port, *, iecs_port=48736, token='', log=print):
        self.name = name
        self.kind = device_kind(name)
        if not 0 <= port <= 65535 or not 1 <= iecs_port <= 65535 or port == iecs_port:
            raise ValueError('设备和 IECS 必须使用不同的有效端口')
        self.iecs_port = iecs_port
        self.session = self.task = self.tos = self.box = self.target = ''
        self.phase = 'idle'
        self.fault = ''
        self.receipt_time = self.position_time = self.position_request_time = self.result_time = ''
        self.seen = set()
        self.last_contact = float('-inf')
        self.last_heartbeat = 0.
        self.last_timestamp = 0
        self.transport = ExternalHTTP(
            ExternalConfig(port=port, callback=f'http://127.0.0.1:{iecs_port}', token=token),
            self.snapshot, on_exchange=partial(print_exchange, log=log), business_timeout=10.,
        )
        self.port = self.transport.port
        self.log = log
        self.log(f'{name} 边缘设备已启动  http://127.0.0.1:{self.port}/process  IECS 回执端口 {iecs_port}')

    def snapshot(self):
        return {'ready': not self.fault, 'mode': 'edge', 'device': self.name, 'machine_type': self.kind,
                'iecs_port': self.iecs_port, 'phase': self.phase, 'taskId': self.task, 'fault': self.fault}

    def timestamp(self):
        self.last_timestamp = max(time.time_ns() // 1_000_000, self.last_timestamp + 1)
        return str(self.last_timestamp)

    def send(self, pid, *, path='/process', **fields):
        body = {'pid': pid, 'machNo': self.name, 'machType': self.kind,
                'curTime': self.timestamp(), 'resultHost': '127.0.0.1', 'resultPort': str(self.port),
                'pilotSession': self.session, 'taskId': self.task, 'tosTaskId': self.tos, **fields}
        self.transport.send(path, body)
        return body['curTime']

    def require(self, phase):
        if self.phase != phase:
            raise ValueError(f'{self.name} 当前状态 {self.phase}，此指令要求 {phase}')

    def task_row(self, packet):
        tasks = packet.get('taskList')
        if not isinstance(tasks, list) or len(tasks) != 1 or not isinstance(tasks[0], dict):
            raise ValueError('每条指令须含一票任务')
        task = tasks[0]
        if not all(isinstance(task.get(field), str) and task[field] for field in ('taskId', 'tosTaskId')):
            raise ValueError('缺少设备任务号或 TOS 任务号')
        return task

    def accept_task(self, packet):
        task = self.task_row(packet)
        if self.phase not in ('idle', 'done'):
            raise ValueError('设备正在处理另一票任务')
        self.session = packet['pilotSession']
        self.task, self.tos = task['taskId'], task['tosTaskId']
        self.box = task.get('soaCntrnoHb', task.get('containerNo', ''))
        self.seen.clear()
        self.phase = 'accepted'
        return task

    def crane(self, pid, packet):
        qc = self.kind == 'QC'
        if pid == (114 if qc else 211):
            task = self.accept_task(packet)
            self.target = task.get('soaTcntrPos', '')
            self.send(115 if qc else 212, operationStatus=2, reportTime=packet.get('curTime', ''))
        elif pid == (146 if qc else 229):
            self.require('accepted')
        elif pid == (120 if qc else 219):
            self.require('accepted')
            self.phase = 'waiting_vehicle'
        elif pid == (123 if qc else 220) and str(packet.get('cmdStatus')) == '1':
            self.require('waiting_vehicle')
            self.phase = 'guiding'
            self.send(117 if qc else 214, vehicleNo=packet['vehicleNo'],
                      sotTruckCmdIdx=2, sotTruckCmd='1', sotTruckDist=0, bootType=1)
        elif pid == (123 if qc else 220) and str(packet.get('cmdStatus')) == '3':
            self.require('guiding')
            if qc:
                self.phase = 'waiting_landing'
                self.send(173, path='/landBoxApply', cntrNo=self.box, vehicleNo=packet['vehicleNo'])
            else:
                self.phase = 'waiting_bay'
                self.send(234, rtgState=2, rtgTargetPosition=self.target)
        elif not qc and pid == 235:
            self.require('waiting_bay')
            if packet.get('usableRtgTargetBay') != self.target:
                raise ValueError('RTG 换贝位置不匹配')
            self.phase = 'waiting_release'
            self.send(213, taskStatus='3', realOisYlocation=self.target, soiCntrno=self.box)
            self.send(225, cntrNo=self.box, vehicleNo=packet['vehicleNo'])
        elif not qc and pid == 226:
            self.require('waiting_release')
            self.phase = 'done'
        else:
            raise ValueError(f'{self.kind} 联调不支持 PID {pid}')

    def position(self, index):
        self.position_request_time = self.timestamp()
        self.position_time = self.send(425, cmdIdx=index, cmdStatus=1 if index == 1 else 3,
                                       targetDeviceNo=self.target, vehicleNo=self.name,
                                       sotReqTm=self.position_request_time, beforeBootType=0 if index == 1 else 1)

    def aiv(self, pid, packet):
        if pid == 412:
            task = self.task_row(packet)
            target = task['targetDeviceNo']
            if self.phase in ('idle', 'done'):
                if device_kind(target) != 'QC':
                    raise ValueError('AIV 首段须驶向岸桥')
                self.accept_task(packet)
            else:
                self.require('precise_confirmed')
                if task['taskId'] != self.task or task['tosTaskId'] != self.tos:
                    raise ValueError('AIV 运输任务不匹配')
                next_kind = 'RTG' if device_kind(self.target) == 'QC' else 'PARK'
                if (target if target == 'PARK' else device_kind(target)) != next_kind:
                    raise ValueError('AIV 后续目标须依次为场桥、停车位')
            self.target = target
            self.phase = 'waiting_receipt'
            self.receipt_time = self.send(413, operationStatus=2, receiptStage='1',
                                          reportTime=packet.get('curTime', ''), targetDeviceNo=target)
        elif pid == 414 and str(packet.get('receiptType')) == '0':
            self.require('waiting_receipt')
            if packet.get('reportTime') != self.receipt_time or str(packet.get('updateStatus')) != '1':
                raise ValueError('AIV 派单回执不匹配')
            if self.target == 'PARK':
                self.phase = 'waiting_result'
                self.result_time = self.send(417, taskStatus='8', operationCode='DSCH', result='1')
            else:
                self.phase = 'rough'
                self.position(1)
        elif pid == 414 and str(packet.get('receiptType')) == '1':
            self.require('waiting_result')
            if packet.get('reportTime') != self.result_time or str(packet.get('updateStatus')) != '1':
                raise ValueError('AIV 完工回执不匹配')
            self.phase = 'done'
        elif pid == 427:
            index = {'rough': 1, 'precise': 2}.get(self.phase)
            if (not index or packet.get('cmdIdx') != index or packet.get('reportTime') != self.position_time):
                raise ValueError('AIV 到位确认与当前请求不匹配')
            self.phase += '_confirmed'
        elif pid == 419:
            self.require('rough_confirmed')
            if (packet.get('targetDeviceNo') != self.target or str(packet.get('sotTruckCmdIdx')) != '2'
                    or packet.get('sotReqTm') != self.position_request_time
                    or float(packet.get('sotTruckDist', 0)) != 0):
                raise ValueError('AIV 联调仅支持当前目标的零偏移精停引导')
            self.send(428, cmdIdx=2, targetDeviceNo=self.target,
                      reportTime=packet['curTime'], sotReqTm=packet['sotReqTm'])
            self.phase = 'precise'
            self.position(2)
        else:
            raise ValueError(f'AIV 联调不支持 PID {pid}')

    def receive(self, packet):
        pid = packet.get('pid')
        if type(pid) is not int or packet.get('machNo') != self.name or packet.get('machType') != self.kind:
            raise ValueError('报文 PID、设备编号或设备类型不匹配')
        if pid == PING[self.kind]:
            return False
        session = packet.get('pilotSession')
        if not isinstance(session, str) or not session:
            raise ValueError('缺少本机联调会话编号')
        new_task = pid == {'QC': 114, 'RTG': 211, 'AIV': 412}[self.kind]
        if self.fault or (session != self.session and (not new_task or self.phase not in ('idle', 'done'))):
            raise ValueError(self.fault or '设备当前联调会话不匹配')
        key = json.dumps({k: v for k, v in packet.items() if k != 'curTime'}, sort_keys=True)
        if key in self.seen:
            return True
        if not new_task and (packet.get('taskId') != self.task or packet.get('tosTaskId') != self.tos):
            raise ValueError('设备任务号或 TOS 任务号不匹配')
        (self.aiv if self.kind == 'AIV' else self.crane)(pid, packet)
        self.seen.add(key)
        return False

    def tick(self):
        for _ in range(16):
            try:
                packet, response, error = self.transport.results.get_nowait()
            except queue.Empty:
                break
            if error and packet['pid'] not in OUTBOUND_TELEMETRY:
                self.fault = f'PID {packet["pid"]} 回报失败：{error}'
            elif packet['pid'] == 173 and self.phase == 'waiting_landing':
                if not isinstance(response, dict) or str(response.get('cntrReleaseFlag')) != '1':
                    self.fault = 'IECS 未准许岸桥放箱'
                else:
                    self.phase = 'done'
                    self.send(116, taskStatus='2', departureStatus=1, soiCntrno=self.box)
        for _ in range(16):
            try:
                packet, future = self.transport.incoming.get_nowait()
            except queue.Empty:
                break
            if not future.set_running_or_notify_cancel():
                continue
            try:
                duplicate = self.receive(packet)
                self.last_contact = time.monotonic()
                reply = self.snapshot() if packet['pid'] == PING[self.kind] else {}
                future.set_result((200, {'success': True, 'duplicate': duplicate, **reply}))
            except (KeyError, TypeError, ValueError) as error:
                future.set_result((400, {'success': False, 'message': str(error)}))
        now = time.monotonic()
        if now - self.last_contact < 12 and now - self.last_heartbeat >= 5:
            self.last_heartbeat = now
            self.send(HEARTBEATS[self.kind],
                      deviceState='2' if self.fault else '1', machState='2' if self.fault else '1')

    def close(self):
        self.transport.close()
