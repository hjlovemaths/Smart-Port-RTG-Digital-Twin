"""IECS workbench owns the dispatch; standalone edge services own the replies."""

import json
import math
import os
import queue
import time
from urllib.request import Request
from uuid import uuid4

from iecs_device_service import direct_opener
from iecs_edge_device import device_kind
from iecs_external_http import ExternalConfig, ExternalHTTP, TELEMETRY


PILOT = {'QC': 'STS01', 'RTG': 'RTG05', 'AIV': 'AIV01'}
HEARTBEATS = {'QC': 129, 'RTG': 215, 'AIV': 411}
CALLBACKS = {'QC': {115, 117, 116, 173}, 'RTG': {212, 214, 213, 225, 234},
             'AIV': {413, 417, 425, 428}}
STOPS = {1: 'QC', 3: 'RTG'}
CALLBACK_COMMAND = {
    115: 114, 212: 211, 117: ('align', 'QC', 1), 214: ('align', 'RTG', 1),
    173: ('align', 'QC', 2), 116: ('align', 'QC', 2), 234: ('align', 'RTG', 2),
    213: 235, 225: 235,
}


def origin(port):
    return f'http://127.0.0.1:{port}'


class EdgeDispatch:
    def __init__(self, runtime, settings, guard=None):
        self.runtime = runtime
        self.guard = guard
        port, self.devices = settings
        self.token = os.getenv('SMARTPORT_IECS_TOKEN', '')
        if not set(PILOT.values()) <= self.devices.keys():
            raise ValueError('单票卸船联调需要配置 STS01、RTG05 和 AIV01')
        self.device_types = {name: device_kind(name) for name in self.devices}
        self.sources = {path.rsplit('/L', 1)[1]: path for path in runtime.ship_slots
                        if '/StructureSlots/' in path and int(path.rsplit('/L', 1)[1][:-4]) % 2}
        if runtime.size_ft != 20 or not self.sources:
            raise ValueError('边缘联调需要 STS_01 可达的 20 尺顶层船箱')
        from iecs_ship_pickup import bounds
        self.source = next(iter(self.sources))
        height = bounds(runtime.stage, self.sources[self.source]).GetSize()[2]
        self.sample = {'ship_slot': self.source,
                       'yard_slot': next((slot['id'] for slot in runtime.free_yard_slots(height)), '')}
        self.session = uuid4().hex
        self.tasks = {kind: f'{kind}-{self.session[:8]}' for kind in PILOT}
        self.tos = f'TOS-{self.session[:8]}'
        self.order_id = ''
        self.box = 'TWIN' + self.session[:8].upper()
        self.fault = ''
        self.inbound = {}
        self.sent = set()
        self.seen_at = {}
        self.last_callback = None
        self.last_ping = dict.fromkeys(self.devices, float('-inf'))
        self.wait_started = None
        self.completion_ack = False
        self.transport = ExternalHTTP(
            ExternalConfig(port=port, token=self.token), self.health,
            destination=lambda body: origin(self.devices[body['machNo']]), receive_landing=True,
        )

    @property
    def order(self):
        return self.runtime.engine.orders.get(self.order_id)

    def health(self):
        with self.runtime.snapshot_lock:
            return self.runtime.cached.get('external', {'ready': False})

    def snapshot(self):
        order = self.order
        box = self.runtime.engine.containers.get(self.box) if order else None
        status = order['status'] if order else 'waiting'
        phase = '等待 IECS 派发卸船任务'
        if order:
            phase = order['wait_reason'] or order['step_name']
            if status == 'completed' and not self.completion_ack:
                status, phase = 'finalizing', '等待 AIV 完工回执'
        now = time.time()
        return {
            'role': 'iecs', 'ready': not self.fault, 'status': status, 'phase': phase,
            'fault': self.fault, 'listen': origin(self.transport.port),
            'peer': '本机边缘设备', 'qc': PILOT['QC'], 'rtg': PILOT['RTG'], 'vehicle': PILOT['AIV'],
            'vehicle_type': 'AIV', 'truck_number': 1, 'sample': self.sample,
            'last_seen': max(self.seen_at.values(), default=None), 'last_callback': self.last_callback,
            'box': self.box if order else '', 'location': box['location'] if box else '',
            'ship_slot': self.source if order else '', 'yard_slot': order['target']['id'] if order else '',
            'qc_task': self.tasks['QC'] if order else '', 'rtg_task': self.tasks['RTG'] if order else '',
            'aiv_task': self.tasks['AIV'] if order else '',
            'edge_devices': [{'name': name, 'port': port, 'online': now - self.seen_at.get(name, 0) < 12}
                             for name, port in self.devices.items()],
        }

    def fail(self, message):
        if not self.fault:
            self.fault = message
            self.runtime.engine.paused = True
            self.runtime.engine.event('iecs_fault', order=self.order_id or None, error=message)

    def check_pilot(self):
        opener = direct_opener()
        for kind, name in PILOT.items():
            port = self.devices[name]
            try:
                req = Request(origin(port) + '/health', headers={'X-IECS-Token': self.token})
                with opener.open(req, timeout=.7) as response:
                    health = json.load(response)
            except (OSError, ValueError) as error:
                raise ValueError(f'{name} 边缘服务未就绪（端口 {port}）') from error
            if not isinstance(health, dict) or (health.get('mode'), health.get('device'), health.get('machine_type'), health.get('iecs_port')) != (
                    'edge', name, kind, self.transport.port):
                raise ValueError(f'{name} 的设备身份或 IECS 回执端口不匹配')
            if not health.get('ready') or health.get('phase') not in ('idle', 'done'):
                raise ValueError(f'{name} 仍有活动任务或故障，请检查设备窗口')
            self.seen_at[name] = time.time()

    def send(self, kind, pid, key, **fields):
        if key in self.sent:
            return
        body = {'pid': pid, 'machNo': PILOT[kind], 'machType': kind,
                'curTime': str(time.time_ns() // 1_000_000), 'pilotSession': self.session,
                'taskId': self.tasks[kind], 'tosTaskId': self.tos,
                'resultHost': '127.0.0.1', 'resultPort': str(self.transport.port), **fields}
        self.transport.send('/process', body)
        self.sent.add(key)
        self.runtime.engine.event('iecs_message', order=self.order_id, direction='发出', pid=pid,
                                  message=f'IECS → {PILOT[kind]}')

    def send_aiv_leg(self, target):
        self.send('AIV', 412, ('leg', target), taskList=[{
            'taskId': self.tasks['AIV'], 'tosTaskId': self.tos, 'taskType': '0',
            'soaTaskType': 0 if target == PILOT['QC'] else 2, 'operationCode': 'DSCH',
            'containerNo': self.box, 'containerSize': '20', 'targetDeviceNo': target,
            'oisVlocation': self.source, 'oisYlocation': self.order['target']['id'],
        }])

    def dispatch(self):
        if self.order_id or self.fault:
            raise ValueError('本轮已派单，请先结束当前联调')
        if self.guard:
            self.guard()
        self.check_pilot()
        self.order_id = self.runtime.submit_order('unload', 'EDGE:' + self.session,
                                                source_path=self.sources[self.source],
                                                container_id=self.box, vehicle_id='ITT-001')
        try:
            pickup = self.runtime.pickups[self.order_id]
            self.runtime.select_free_yard_slot(self.order, pickup.height)
            self.order['target']['stop'][1] += self.runtime.engine.containers[self.box]['load_forward_m']
            self.order.update(external_ship_slot=self.source)
            pickup.allow_place = lambda: 173 in self.inbound
        except Exception as error:
            self.runtime.discard_order(self.order_id, error)
            self.order_id = ''
            raise
        self.runtime.engine.event('target_confirmed', order=self.order_id, target=self.order['target']['id'])
        self.runtime.engine.checkpoint()
        task = {'tosTaskId': self.tos, 'soaCntrnoHb': self.box, 'soaWorkType': 'DSCH'}
        self.send('QC', 114, 114, taskList=[dict(task, taskId=self.tasks['QC'], taskType=1,
                  soaTaskType=1, soaWorkflow=1, vehicleType='AIV', oisVlocation=self.source)])
        self.send('RTG', 211, 211, taskList=[dict(task, taskId=self.tasks['RTG'], taskType=0,
                  soaTaskType=0, soaTruckType='AIV', soaCntrSize='20', soaTcntrPos=self.order['target']['id'])])
        self.send_aiv_leg(PILOT['QC'])

    def accept(self, packet):
        kind, name, pid = packet.get('machType'), packet.get('machNo'), packet.get('pid')
        if not isinstance(name, str) or self.device_types.get(name) != kind or type(pid) is not int:
            raise ValueError('设备编号、类型或 PID 不匹配')
        if kind not in CALLBACKS:
            raise ValueError('未登记的设备类型')
        self.seen_at[name] = time.time()
        if pid == HEARTBEATS[kind]:
            return {'success': True}
        if (not self.order or self.fault or name != PILOT[kind] or pid not in CALLBACKS[kind]
                or packet.get('pilotSession') != self.session or packet.get('taskId') != self.tasks[kind]
                or packet.get('tosTaskId') != self.tos):
            raise ValueError('设备回执不属于本轮任务')
        response = {'success': True}
        key = pid
        if pid in CALLBACK_COMMAND and CALLBACK_COMMAND[pid] not in self.sent:
            raise ValueError('没有匹配的设备指令')
        if pid == 413:
            target = packet.get('targetDeviceNo')
            if ('leg', target) not in self.sent or str(packet.get('receiptStage')) != '1':
                raise ValueError('AIV 派单回执不匹配')
            key = (413, target)
            self.send('AIV', 414, ('receipt', target), receiptType=0, updateStatus=1, reportTime=packet['curTime'])
        elif pid == 425:
            target, index = packet.get('targetDeviceNo'), packet.get('cmdIdx')
            if (target not in (PILOT['QC'], PILOT['RTG']) or ('receipt', target) not in self.sent
                    or (index, packet.get('cmdStatus')) not in ((1, 1), (2, 3))
                    or (index == 2 and ('guide', target) not in self.sent)):
                raise ValueError('AIV 到位回报与交接阶段不符')
            key = (425, target, index)
            self.send('AIV', 427, key, vehicleNo=name, cmdIdx=index, reportTime=packet['curTime'])
        elif pid == 428:
            target = packet.get('targetDeviceNo')
            if target not in (PILOT['QC'], PILOT['RTG']) or ('guide', target) not in self.sent:
                raise ValueError('尚未发送 AIV 精停引导')
            key = (428, target)
        elif pid in (173, 116, 213, 225):
            box = packet.get('cntrNo', packet.get('soiCntrno'))
            if box != self.box or (pid == 213 and packet.get('realOisYlocation') != self.order['target']['id']):
                raise ValueError('设备回报箱号或场位不符')
            if pid == 173:
                response['cntrReleaseFlag'] = '1'
        elif pid == 417:
            if ('leg', 'PARK') not in self.sent or str(packet.get('taskStatus')) != '8':
                raise ValueError('AIV 完工阶段不匹配')
            self.send('AIV', 414, 'finish_ack', receiptType=1, updateStatus=1,
                      taskStatus='8', reportTime=packet['curTime'])
        if key not in self.inbound:
            self.inbound[key] = packet
            self.runtime.engine.event('iecs_message', order=self.order_id, direction='收到', pid=pid,
                                      message=f'{name} → IECS')
        return response

    def poll(self):
        for _ in range(16):
            try:
                packet, _, error = self.transport.results.get_nowait()
            except queue.Empty:
                break
            if not error:
                self.last_callback = time.time()
                if packet['pid'] == 414 and packet.get('receiptType') == 1:
                    self.completion_ack = True
            elif packet['pid'] not in TELEMETRY:
                self.fail(f'{packet["machNo"]} PID {packet["pid"]}：{error}')
        for _ in range(16):
            try:
                packet, future = self.transport.incoming.get_nowait()
            except queue.Empty:
                break
            if not future.set_running_or_notify_cancel():
                continue
            try:
                future.set_result((200, self.accept(packet)))
            except (ValueError, TypeError, KeyError) as error:
                future.set_result((400, {'success': False, 'message': str(error)}))

    def step_gate(self, order):
        if self.fault:
            return self.fault
        step = order['step']
        required = {0: (115, 212, (413, PILOT['QC'])), 1: (173,), 2: (116, (413, PILOT['RTG'])),
                    3: (213, 225), 4: (417,)}
        if any(key not in self.inbound for key in required.get(step, ())):
            return {0: '等待三台边缘设备接单', 1: '等待 AIV 和岸桥精停及放箱许可',
                    2: '等待岸桥放行和 AIV 场桥任务确认', 3: '等待 AIV 和 RTG 精停及换贝回执',
                    4: '等待 AIV 卸车结果'}[step]
        return ''

    def align(self, kind):
        target = PILOT[kind]
        rough = self.inbound.get((425, target, 1))
        if not rough:
            return
        vehicle = {'vehicleNo': PILOT['AIV']}
        self.send(kind, 120 if kind == 'QC' else 219, ('arrival', kind), reportStatus=0, **vehicle)
        self.send(kind, 123 if kind == 'QC' else 220, ('align', kind, 1), cmdIdx=1, cmdStatus=1, **vehicle)
        if (117 if kind == 'QC' else 214) in self.inbound:
            self.send('AIV', 419, ('guide', target), targetDeviceNo=target, sotTruckCmdIdx=2, sotTruckCmd=1,
                      sotTruckDist=0, bootType=1, sotReqTm=rough['sotReqTm'])
        if (425, target, 2) in self.inbound and (428, target) in self.inbound:
            self.send(kind, 123 if kind == 'QC' else 220, ('align', kind, 2), cmdIdx=2, cmdStatus=3, **vehicle)

    def heartbeat(self):
        if not self.transport.outgoing.empty():
            return
        name = min(self.last_ping, key=self.last_ping.get)
        now = time.monotonic()
        if now - self.last_ping[name] < 5:
            return
        self.last_ping[name] = now
        kind = self.device_types[name]
        self.transport.send('/process', {'pid': {'QC': 156, 'RTG': 243, 'AIV': 410}[kind],
                                         'machNo': name, 'machType': kind,
                                         'curTime': str(time.time_ns() // 1_000_000), 'msgType': '1'})

    def observe(self):
        self.heartbeat()
        order = self.order
        if not order or self.fault:
            return
        step = order['step']
        if step in STOPS:
            self.align(STOPS[step])
        if step == 2 and 116 in self.inbound:
            self.send_aiv_leg(PILOT['RTG'])
        if step == 3 and 234 in self.inbound:
            self.send('RTG', 235, 235, rtgState=2, usableRtgTargetBay=order['target']['id'],
                      vehicleNo=PILOT['AIV'])
        if step >= 4 and 225 in self.inbound:
            cargo = self.runtime.engine.containers[self.box]
            if cargo['location'] != order['target']['id'] or math.dist(cargo['position'], order['target']['point']) > .02:
                self.fail('数字场景落箱与 RTG 回报不符')
                return
            self.send('RTG', 226, 226, vehicleNo=PILOT['AIV'], cntrNo=self.box)
            self.send_aiv_leg('PARK')
        waiting = self.step_gate(order)
        if step == 5 and not self.completion_ack:
            waiting = '等待 AIV 完工回执'
        if waiting:
            if not self.wait_started or self.wait_started[0] != waiting:
                self.wait_started = (waiting, time.monotonic())
            elif time.monotonic() - self.wait_started[1] > 120:
                self.fail(waiting + '超时')
        else:
            self.wait_started = None

    def close(self):
        self.transport.close()
