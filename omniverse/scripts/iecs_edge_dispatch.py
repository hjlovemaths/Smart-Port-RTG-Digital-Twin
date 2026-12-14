"""IECS workbench owns the dispatch; standalone edge services own the replies."""

import json
import math
import os
import queue
import time
from urllib.request import Request

from iecs_device_service import direct_opener
from iecs_edge_device import device_kind
from iecs_external_http import ExternalConfig, ExternalHTTP, TELEMETRY
from iecs_unload_exchange import HEARTBEATS, PING, UnloadExchange, origin


PILOT = {'QC': 'STS01', 'RTG': 'RTG05', 'AIV': 'AIV01'}
STOPS = {1: 'QC', 3: 'RTG'}


class EdgeDispatch(UnloadExchange):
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
        self.order_id = ''
        self.fault = ''
        self.seen_at = {}
        self.last_callback = None
        self.last_ping = dict.fromkeys(self.devices, float('-inf'))
        self.wait_started = None
        transport = ExternalHTTP(
            ExternalConfig(port=port, token=self.token), self.health,
            destination=lambda body: origin(self.devices[body['machNo']]), receive_landing=True,
        )
        super().__init__(PILOT, self.source, None, None, transport=transport, log_message=self.record_message)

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

    def record_message(self, direction, pid, message):
        self.runtime.engine.event('iecs_message', order=self.order_id, direction=direction,
                                  pid=pid, message=message)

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
        self.target = self.order['target']['id']
        self.begin()

    def accept(self, packet):
        kind, name, pid = packet.get('machType'), packet.get('machNo'), packet.get('pid')
        if not isinstance(name, str) or self.device_types.get(name) != kind or type(pid) is not int:
            raise ValueError('设备编号、类型或 PID 不匹配')
        if kind not in HEARTBEATS:
            raise ValueError('未登记的设备类型')
        self.seen_at[name] = time.time()
        if pid == HEARTBEATS[kind]:
            return {'success': True}
        if not self.order or self.fault:
            raise ValueError('设备回执不属于本轮任务')
        return super().accept(packet)

    def poll(self):
        for _ in range(16):
            try:
                packet, _, error = self.transport.results.get_nowait()
            except queue.Empty:
                break
            if not error:
                self.last_callback = time.time()
                self.on_result(packet)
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

    def heartbeat(self):
        if not self.transport.outgoing.empty():
            return
        name = min(self.last_ping, key=self.last_ping.get)
        now = time.monotonic()
        if now - self.last_ping[name] < 5:
            return
        self.last_ping[name] = now
        kind = self.device_types[name]
        self.transport.send('/process', {'pid': PING[kind],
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
            self.confirm_yard_bay()
        if step >= 4 and 225 in self.inbound:
            cargo = self.runtime.engine.containers[self.box]
            if cargo['location'] != order['target']['id'] or math.dist(cargo['position'], order['target']['point']) > .02:
                self.fail('数字场景落箱与 RTG 回报不符')
                return
            self.release_vehicle()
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
