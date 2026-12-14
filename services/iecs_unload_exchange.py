"""Shared message sequence for an edge-controlled 20-foot unload order."""

import time
from uuid import uuid4


HEARTBEATS = {'QC': 129, 'RTG': 215, 'AIV': 411}
PING = {'QC': 156, 'RTG': 243, 'AIV': 410}
CALLBACKS = {'QC': {115, 117, 116, 173}, 'RTG': {212, 214, 213, 225, 234},
             'AIV': {413, 417, 425, 428}}
CALLBACK_COMMAND = {
    115: 114, 212: 211, 117: ('align', 'QC', 1), 214: ('align', 'RTG', 1),
    173: ('align', 'QC', 2), 116: ('align', 'QC', 2), 234: ('align', 'RTG', 2),
    213: 235, 225: 235,
}


def origin(port):
    return f'http://127.0.0.1:{port}'


class UnloadExchange:
    def __init__(self, names, source, target, box, *, transport, log_message):
        self.transport = transport
        self.names = names
        self.source = source
        self.target = target
        self.session = uuid4().hex
        self.tasks = {kind: f'{kind}-{self.session[:12]}' for kind in names}
        self.tos = f'TOS-{self.session[:12]}'
        self.box = box or 'TWIN' + self.session[:8].upper()
        self.inbound = {}
        self.sent = set()
        self.completion_ack = False
        self.yard_release_ack = False
        self.log_message = log_message

    def on_result(self, packet):
        if packet['pid'] == 414 and packet.get('receiptType') == 1:
            self.completion_ack = True
        elif packet['pid'] == 226:
            self.yard_release_ack = True

    def send(self, kind, pid, key, **fields):
        if key in self.sent:
            return
        body = {'pid': pid, 'machNo': self.names[kind], 'machType': kind,
                'curTime': str(time.time_ns() // 1_000_000), 'pilotSession': self.session,
                'taskId': self.tasks[kind], 'tosTaskId': self.tos,
                'resultHost': '127.0.0.1', 'resultPort': str(self.transport.port), **fields}
        self.transport.send('/process', body)
        self.sent.add(key)
        self.log_message('发出', pid, f'IECS → {self.names[kind]}')

    def send_aiv_leg(self, target):
        self.send('AIV', 412, ('leg', target), taskList=[{
            'taskId': self.tasks['AIV'], 'tosTaskId': self.tos, 'taskType': '0',
            'soaTaskType': 0 if target == self.names['QC'] else 2, 'operationCode': 'DSCH',
            'containerNo': self.box, 'containerSize': '20', 'targetDeviceNo': target,
            'oisVlocation': self.source, 'oisYlocation': self.target,
        }])

    def begin(self):
        task = {'tosTaskId': self.tos, 'soaCntrnoHb': self.box, 'soaWorkType': 'DSCH'}
        self.send('QC', 114, 114, taskList=[dict(task, taskId=self.tasks['QC'], taskType=1,
                  soaTaskType=1, soaWorkflow=1, vehicleType='AIV', oisVlocation=self.source)])
        self.send('RTG', 211, 211, taskList=[dict(task, taskId=self.tasks['RTG'], taskType=0,
                  soaTaskType=0, soaTruckType='AIV', soaCntrSize='20', soaTcntrPos=self.target)])
        self.send_aiv_leg(self.names['QC'])

    def accept(self, packet):
        kind, name, pid = packet.get('machType'), packet.get('machNo'), packet.get('pid')
        if (self.names.get(kind) != name or kind not in CALLBACKS or pid not in CALLBACKS[kind]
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
            if (target not in (self.names['QC'], self.names['RTG']) or ('receipt', target) not in self.sent
                    or (index, packet.get('cmdStatus')) not in ((1, 1), (2, 3))
                    or (index == 2 and ('guide', target) not in self.sent)):
                raise ValueError('AIV 到位回报与交接阶段不符')
            key = (425, target, index)
            self.send('AIV', 427, key, vehicleNo=name, cmdIdx=index, reportTime=packet['curTime'])
        elif pid == 428:
            target = packet.get('targetDeviceNo')
            if target not in (self.names['QC'], self.names['RTG']) or ('guide', target) not in self.sent:
                raise ValueError('尚未发送 AIV 精停引导')
            key = (428, target)
        elif pid in (173, 116, 213, 225):
            box = packet.get('cntrNo', packet.get('soiCntrno'))
            if box != self.box or (pid == 213 and packet.get('realOisYlocation') != self.target):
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
            self.log_message('收到', pid, f'{name} → IECS')
        return response

    def align(self, kind):
        target = self.names[kind]
        rough = self.inbound.get((425, target, 1))
        if not rough:
            return
        vehicle = {'vehicleNo': self.names['AIV']}
        self.send(kind, 120 if kind == 'QC' else 219, ('arrival', kind), reportStatus=0, **vehicle)
        self.send(kind, 123 if kind == 'QC' else 220, ('align', kind, 1), cmdIdx=1, cmdStatus=1, **vehicle)
        if (117 if kind == 'QC' else 214) in self.inbound:
            self.send('AIV', 419, ('guide', target), targetDeviceNo=target, sotTruckCmdIdx=2, sotTruckCmd=1,
                      sotTruckDist=0, bootType=1, sotReqTm=rough['sotReqTm'])
        if (425, target, 2) in self.inbound and (428, target) in self.inbound:
            self.send(kind, 123 if kind == 'QC' else 220, ('align', kind, 2), cmdIdx=2, cmdStatus=3, **vehicle)

    def confirm_yard_bay(self):
        self.send('RTG', 235, 235, rtgState=2, usableRtgTargetBay=self.target,
                  vehicleNo=self.names['AIV'])

    def release_vehicle(self):
        self.send('RTG', 226, 226, vehicleNo=self.names['AIV'], cntrNo=self.box)
        self.send_aiv_leg('PARK')
