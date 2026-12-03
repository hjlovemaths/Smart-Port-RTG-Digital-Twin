"""AIV v1.179 handshakes for one digital 20-foot unload.

The vehicle follows the existing Kit routes to calibrated, zero-offset stops.
This pilot does not apply vehicle routes, positional corrections or commands to
a physical AIV.
"""

from dataclasses import dataclass
import math
import re
import time

from iecs_collision import rectangle


AIV_IN = frozenset((410, 412, 414, 419, 427))
STOP_NAMES = {1: '岸桥', 3: 'RTG'}
STOP_DEVICES = {1: 'QC', 3: 'RTG'}


def required_text(value, name):
    if type(value) not in (str, int) or not str(value).strip() or len(str(value)) > 64:
        raise ValueError(f'AIV 报文缺少或无效的 {name}')
    return str(value).strip()


def coordinates(x, y):
    """Use the demo map origin and axes shared with the RTG telemetry."""
    return f'{math.degrees(y / 6378137):.9f}', f'{math.degrees(-x / 6335439.327):.9f}'


@dataclass(frozen=True)
class VehicleTask:
    task_id: str
    tos_id: str
    container: str
    source: str
    target: str


@dataclass
class AlignmentRequest:
    step: int
    index: int
    timestamp: str
    confirmed: bool = False


class AivPilot:
    def __init__(self, dispatch):
        self.dispatch = dispatch
        self.task = None
        self.task_receipt_time = ''
        self.task_confirmed = False
        self.completion_time = ''
        self.completion_confirmed = False
        self.requests = {}
        self.last_timestamp = 0
        self.telemetry_at = {411: 0., 418: 0.}

    def snapshot(self):
        return {
            'aiv_task': self.task.task_id if self.task else '',
            'aiv_task_confirmed': self.task_confirmed,
            'aiv_completion_confirmed': self.completion_confirmed,
        }

    def timestamp(self):
        self.last_timestamp = max(time.time_ns() // 1_000_000, self.last_timestamp + 1)
        return str(self.last_timestamp)

    @property
    def vehicle(self):
        return self.dispatch.engine.vehicles[self.dispatch.vehicle_id]

    def check_qc(self, task, aiv_task=None):
        tos = required_text(task.get('tosTaskId'), 'tosTaskId')
        aiv_task = aiv_task or self.task
        if aiv_task and (tos != aiv_task.tos_id or task['soaCntrnoHb'] != aiv_task.container
                         or aiv_task.source and str(task['oisVlocation']) != aiv_task.source):
            raise ValueError('AIV 与岸桥的 TOS 任务、箱号或船箱位不匹配')

    def check_rtg(self, task, target_id):
        if self.task and (self.task.target and target_id != self.task.target
                          or str(task.get('tosTaskId') or self.dispatch.tos) != self.task.tos_id
                          or task['soaCntrnoHb'] != self.task.container):
            raise ValueError('AIV 与 RTG 的 TOS 任务、箱号或场箱位不匹配')

    def check_vehicle_task(self, payload):
        if not self.task or required_text(payload.get('taskId'), 'taskId') != self.task.task_id:
            raise ValueError('岸桥或 RTG 报文的车辆任务与 AIV 派单不匹配')
        if payload.get('tosTaskId') and str(payload['tosTaskId']) != self.task.tos_id:
            raise ValueError('岸桥或 RTG 报文的 TOS 任务与 AIV 派单不匹配')

    def check_alignment(self, step, status):
        index = 1 if status == '1' else 2
        request = self.requests.get((step, index))
        if not request or (status == '3' and not request.confirmed):
            raise ValueError(f'{STOP_NAMES[step]}对位须先完成相应 AIV 到位交互')

    def wait_reason(self, step):
        if step == 0 and not self.task_confirmed:
            return '等待 AIV 任务和 IECS 回执（412 / 413 / 414）'
        if step in STOP_NAMES:
            precise = self.requests.get((step, 2))
            if not precise or not precise.confirmed:
                return f'等待 AIV {STOP_NAMES[step]}精停交互（425 / 427 / 419 / 428）'
        if step == 5 and not self.completion_confirmed:
            return '等待 IECS 确认 AIV 卸车结果（417 / 414）'
        return ''

    def receive(self, pid, payload):
        if pid == 410:
            required_text(payload.get('msgType'), 'msgType')
            return False
        if pid == 412:
            duplicate = self.accept_task(payload)
        elif pid == 414:
            duplicate = self.confirm_task(payload)
        elif pid == 419:
            duplicate = self.guide(payload)
        elif pid == 427:
            duplicate = self.confirm_position(payload)
        else:
            raise ValueError('AIV 首轮联调不支持此接口')
        if not duplicate:
            self.dispatch.event('收到', pid, 'AIV 报文已处理')
        return duplicate

    def accept_task(self, payload):
        from iecs_external import _yard_id

        rows = payload.get('taskList')
        if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
            raise ValueError('AIV 首轮联调只接受一个任务')
        row = rows[0]
        if (str(row.get('taskType')) != '0' or str(row.get('soaTaskType')) != '0'
                or row.get('operationCode') != 'DSCH' or str(row.get('containerSize')) != '20'):
            raise ValueError('AIV 首轮联调只接受新增的单票 20 尺卸船任务')
        if (row.get('parkingDir') != 'L' or row.get('noisCntrNo2')
                or str(row.get('containerWorkType') or '1') != '1'
                or str(row.get('containerSpace') or '1') != '1'
                or str(row.get('curWorkPosition') or '1') != '1'
                or str(row.get('noisTaskCntrSpace') or '1') != '1'):
            raise ValueError('AIV 首轮联调使用面海向左的单吊前箱位')
        if row.get('roadPlanning') or row.get('ccsLocation') or row.get('oisLock') == 'Y':
            raise ValueError('AIV 首轮联调使用场景路网，暂不接收外部路线或锁钮机任务')
        task = VehicleTask(
            required_text(row.get('taskId'), 'taskId'),
            required_text(row.get('tosTaskId'), 'tosTaskId'),
            required_text(row.get('containerNo'), 'containerNo'),
            str(row.get('oisVlocation') or ''),
            _yard_id(row['oisYlocation']) if row.get('oisYlocation') else '',
        )
        if not re.fullmatch(r'[A-Z0-9]{1,24}', task.container):
            raise ValueError('AIV 任务箱号应为大写字母或数字')
        if task.source and task.source not in self.dispatch.sources:
            raise ValueError('AIV 任务船箱位超出本轮岸桥可达范围')
        dispatch_time = required_text(payload.get('curTime'), 'curTime')
        if self.task and task != self.task:
            raise ValueError('本轮已绑定一条 AIV 任务')
        duplicate = self.task is not None
        if not duplicate:
            qc = self.dispatch.qc
            if qc:
                self.check_qc(qc, task)
            if self.dispatch.rtg and task.target and task.target != self.dispatch.order['target']['id']:
                raise ValueError('AIV 与 RTG 场箱位不匹配')
            self.task = task
            self.task_receipt_time = self.timestamp()
        self.dispatch.send(
            413, 'AIV', 'AIV 任务已解析', taskId=task.task_id, taskStatus='0',
            operationStatus=2, receiptStage='1', reportTime=dispatch_time,
            receiptMsg='', curTime=self.task_receipt_time,
        )
        return duplicate

    def confirm_task(self, payload):
        self.check_vehicle_task(payload)
        kind = str(payload.get('receiptType'))
        if kind == '0':
            stamp, attr = self.task_receipt_time, 'task_confirmed'
        elif kind == '1':
            stamp, attr = self.completion_time, 'completion_confirmed'
        else:
            raise ValueError('AIV 任务回执类型无效')
        if not stamp or required_text(payload.get('reportTime'), 'reportTime') != stamp:
            raise ValueError('AIV 任务回执与发出的报文时间不匹配')
        result = str(payload.get('updateStatus'))
        if result not in ('0', '1'):
            raise ValueError('AIV 任务回执缺少更新结果')
        if getattr(self, attr):
            if result != '1':
                raise ValueError('AIV 重复回执更新结果不一致')
            return True
        if result == '0':
            self.dispatch.fail('IECS 未确认 AIV 任务回执或执行结果（414）')
        else:
            setattr(self, attr, True)
        return False

    def check_station(self, step):
        order = self.dispatch.order
        if not order or order['step'] != step or order['vehicle'] != self.dispatch.vehicle_id:
            return False
        stop = order['source' if step == 1 else 'target']['stop']
        return math.dist(self.vehicle['position'], stop) <= .03

    def position_request(self, index, timestamp):
        return next((request for request in self.requests.values()
                     if request.index == index and request.timestamp == timestamp), None)

    def send_position(self, step, index):
        stamp = self.timestamp()
        longitude, latitude = coordinates(*self.vehicle['position'][:2])
        self.requests[step, index] = AlignmentRequest(step, index, stamp)
        self.dispatch.send(
            425, 'AIV', f'AIV {STOP_NAMES[step]}{"粗停" if index == 1 else "精停"}到位',
            taskId=self.task.task_id, tosTaskId=self.task.tos_id, vehicleNo=self.dispatch.config.vehicle,
            longitude=longitude, latitude=latitude, sotReqTm=stamp,
            cmdIdx=index, cmdStatus=1 if index == 1 else 3, beforeBootType=0 if index == 1 else 1,
            curTime=stamp,
        )

    def confirm_position(self, payload):
        self.check_vehicle_task(payload)
        self.dispatch.check_vehicle(payload)
        timestamp = required_text(payload.get('reportTime'), 'reportTime')
        index = str(payload.get('cmdIdx'))
        if index not in ('1', '2'):
            raise ValueError('AIV 到位回执序号无效')
        request = self.position_request(int(index), timestamp)
        if not request:
            raise ValueError('AIV 到位回执与请求时间或序号不匹配')
        duplicate = request.confirmed
        request.confirmed = True
        return duplicate

    def guide(self, payload):
        self.check_vehicle_task(payload)
        stamp = required_text(payload.get('curTime'), 'curTime')
        request_time = required_text(payload.get('sotReqTm'), 'sotReqTm')
        if (str(payload.get('sotTruckCmdIdx')) != '2' or str(payload.get('sotTruckCmd')) != '1'
                or str(payload.get('sotTruckCmd2') or '1') != '1' or str(payload.get('bootType')) != '1'
                or float(payload.get('sotTruckDist', 0)) != 0):
            raise ValueError('AIV 首轮联调只接受自动精停已到位、零偏移的 419 引导')
        request = self.position_request(1, request_time)
        if not request or not request.confirmed:
            raise ValueError('AIV 引导未关联已确认的粗停请求')
        if (STOP_DEVICES[request.step], 'guide') not in self.dispatch.sent:
            raise ValueError('AIV 精停须先接收对应吊机的引导')
        duplicate = (request.step, 2) in self.requests
        if not duplicate and not self.check_station(request.step):
            raise ValueError('AIV 尚未到达对应的场景交接点')
        self.dispatch.send(
            428, 'AIV', f'AIV 已接收 {STOP_NAMES[request.step]}精停引导',
            taskId=self.task.task_id, tosTaskId=self.task.tos_id, vehicleNo=self.dispatch.config.vehicle,
            sotReqTm=request_time, cmdIdx=2, bootType=1, reportTime=stamp,
        )
        if not duplicate:
            self.send_position(request.step, 2)
        return duplicate

    def telemetry(self, pid, now, interval, **fields):
        dispatch = self.dispatch
        if (now >= self.telemetry_at[pid] + interval and pid not in dispatch.telemetry_pending
                and dispatch.transport.outgoing.empty()):
            dispatch.send(pid, 'AIV', **fields)
            dispatch.telemetry_pending.add(pid)
            self.telemetry_at[pid] = now

    def tick(self):
        dispatch = self.dispatch
        order = dispatch.order
        if order and self.task_confirmed and not dispatch.fault:
            step = order['step']
            if step in STOP_NAMES and (step, 1) not in self.requests and self.check_station(step):
                self.send_position(step, 1)
            if step >= 4 and ('rtg', '3') in dispatch.sent and not self.completion_time:
                self.completion_time = self.timestamp()
                dispatch.send(
                    417, 'AIV', 'AIV 卸车完成', taskId=self.task.task_id,
                    taskStatus='8', operationCode='DSCH', result='1', curTime=self.completion_time,
                )
        now = time.monotonic()
        self.telemetry(411, now, 5., machState='2' if dispatch.fault else '1')
        if self.task and now >= self.telemetry_at[418] + .2:
            vehicle = self.vehicle
            x, y = vehicle['position'][:2]
            longitude, latitude = coordinates(x, y)
            corners = rectangle((x, y), vehicle['heading'], *vehicle.get('body_size', (7.9, 1.6)))
            self.telemetry(
                418, now, .2, softVersion='SmartPort-Twin-AIV-v1.179', taskId=self.task.task_id,
                workingMode='1', longitude=longitude, latitude=latitude,
                heading=f"{(270 - vehicle['heading']) % 360:.2f}", errorCode=3 if dispatch.fault else 0,
                scopeCoordinate=' '.join(','.join(coordinates(*corner)) for corner in corners),
                withContainer='1' if vehicle['load'] else '0', containerLocation=1 if vehicle['load'] else 0,
                refreshStatus=1, refreshNavigation=1,
            )
