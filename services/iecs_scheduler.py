"""Local IECS dispatcher for the standalone bridge crane, RTG and truck edges."""

import argparse
from contextlib import ExitStack
from dataclasses import dataclass, field
import os
import queue
import sys
import threading
import time

from iecs_edge_device import EdgeDevice, device_kind, load_fleet_config
from iecs_external_http import ExternalConfig, ExternalHTTP
from iecs_unload_exchange import HEARTBEATS, PING, UnloadExchange, origin


DEVICE_FIELDS = {'QC': 'qc', 'RTG': 'rtg', 'AIV': 'vehicle'}
ORDER_FIELDS = {'container', 'source', 'target', *DEVICE_FIELDS.values()}
PING_INTERVAL = 2.
DEVICE_TIMEOUT = 15.
ORDER_TIMEOUT = 45.


@dataclass
class Order:
    id: str
    container: str
    source: str
    target: str
    requested: dict
    status: str = 'queued'
    phase: str = '等待可用设备'
    location: str = field(init=False)
    error: str = ''
    deadline: float = 0.
    exchange: UnloadExchange | None = None

    def __post_init__(self):
        self.location = self.source

    def snapshot(self, scene_devices):
        devices = dict(self.exchange.names) if self.exchange else {}
        return {'id': self.id, 'container': self.container, 'source': self.source,
                'target': self.target, 'location': self.location, 'status': self.status,
                'phase': self.phase, 'error': self.error, 'requested': dict(self.requested),
                'devices': devices,
                'scene_devices': {kind: scene_devices[name] for kind, name in devices.items() if name in scene_devices}}

    def advance(self):
        exchange = self.exchange
        inbound = exchange.inbound
        qc, rtg, aiv = (exchange.names[kind] for kind in DEVICE_FIELDS)
        if ('leg', qc) not in exchange.sent:
            exchange.begin()
        if 116 not in inbound:
            if {115, 212, (413, qc)} <= inbound.keys():
                self.phase = '集卡进岸桥并接箱'
                exchange.align('QC')
            return
        if not {213, 225} <= inbound.keys():
            self.phase = '集卡驶向 RTG 并卸箱'
            self.location = aiv
            exchange.send_aiv_leg(rtg)
            exchange.align('RTG')
            if 234 in inbound:
                exchange.confirm_yard_bay()
            return
        self.phase = '堆场已落箱，等待集卡回场'
        self.location = self.target
        exchange.release_vehicle()


class Scheduler:
    def __init__(self, port, ports, *, token='', log=print, scene='', scene_devices=None):
        self.ports = ports
        self.kinds = {name: device_kind(name) for name in ports}
        self.scene = scene
        self.scene_devices = dict(scene_devices or {})
        self.protocol_names = {scene_name: name for name, scene_name in self.scene_devices.items()}
        self.orders = {}
        self.sessions = {}
        self.health = {}
        self.last_ping = dict.fromkeys(ports, float('-inf'))
        self.blocked = set()
        self.sequence = 0
        self.lock = threading.RLock()
        self.log = log
        self.transport = ExternalHTTP(
            ExternalConfig(port=port, token=token), self.snapshot, receive_landing=True,
            destination=lambda packet: origin(self.ports[packet['machNo']]),
            queries={'/orders': self.order_list, '/devices': self.device_list,
                     '/messages': self.messages}, submit_order=self.submit,
        )

    def order_list(self):
        with self.lock:
            return {'orders': [order.snapshot(self.scene_devices) for order in self.orders.values()]}

    def device_list(self):
        with self.lock:
            return {'devices': self.device_status(time.monotonic())}

    def messages(self):
        return {'messages': self.transport.traffic.read(telemetry=True)}

    def snapshot(self):
        with self.lock:
            devices = self.device_status(time.monotonic())
            return {'ready': True, 'role': 'iecs', 'mode': 'local_fleet',
                    'scene': self.scene,
                    'online_devices': sum(device['online'] for device in devices),
                    'devices': devices, **self.order_list()}

    def device_status(self, now):
        assigned = {name: order.id for order in self.orders.values() if order.status == 'running'
                    for name in order.exchange.names.values()}
        devices = []
        for name, port in self.ports.items():
            state = self.online_health(name, now)
            devices.append({'name': name, 'machine_type': self.kinds[name], 'port': port,
                            'scene_device': self.scene_devices.get(name),
                            'address': origin(port) + '/process', 'online': bool(state),
                            'phase': state.get('phase', 'offline'), 'order_id': assigned.get(name),
                            'fault': state.get('fault', ''), 'blocked': name in self.blocked})
        return devices

    def online_health(self, name, now):
        seen, state = self.health.get(name, (float('-inf'), {}))
        return state if now - seen < DEVICE_TIMEOUT else {}

    def submit(self, payload):
        if not isinstance(payload, dict) or set(payload) - ORDER_FIELDS:
            raise ValueError('工单字段支持 container、source、target、qc、rtg、vehicle')
        if any(not isinstance(value, str) or not value.strip() or len(value) > 64
               for value in payload.values()):
            raise ValueError('工单字段须为 1–64 个字符的非空字符串')
        fields = {name: value.strip() for name, value in payload.items()}
        requested = {kind: fields[key] for kind, key in DEVICE_FIELDS.items() if key in fields}
        for kind, name in requested.items():
            protocol_name = self.protocol_names.get(name, name)
            if self.kinds.get(protocol_name) != kind:
                raise ValueError(f'{name} 未登记为 {kind} 设备')
            requested[kind] = protocol_name
        with self.lock:
            labels = {'container': 'TWIN', 'source': 'SHIP', 'target': 'YARD'}
            existing = {key: {getattr(order, key) for order in self.orders.values()} for key in labels}
            for key in labels:
                if fields.get(key) in existing[key]:
                    raise ValueError(f'{key} {fields[key]} 已有工单')
            self.sequence += 1
            for key, prefix in labels.items():
                number = self.sequence
                if key not in fields:
                    value = f'{prefix}-{number:04d}'
                    while value in existing[key]:
                        number += 1
                        value = f'{prefix}-{number:04d}'
                    fields[key] = value
            order_id = f'IECS-{self.sequence:05d}'
            self.orders[order_id] = Order(order_id, fields['container'], fields['source'], fields['target'], requested)
            self.log(f'{order_id} 已接收卸船任务 {fields["container"]}')
            return order_id

    def tick(self):
        with self.lock:
            now = time.monotonic()
            self.poll(now)
            for order in self.orders.values():
                if order.status != 'running':
                    continue
                if order.exchange.completion_ack and order.exchange.yard_release_ack:
                    order.status, order.phase = 'completed', '已完成卸船入堆'
                    self.log(f'{order.id} 完成，{order.container} 已放至 {order.target}')
                elif now >= order.deadline:
                    self.fail(order, order.phase + '超时')
                else:
                    try:
                        order.advance()
                    except queue.Full:
                        break
            self.dispatch(now)
            self.ping_devices(now)

    def dispatch(self, now):
        busy = {name for order in self.orders.values() if order.status == 'running'
                for name in order.exchange.names.values()}
        available = {}
        for name, kind in self.kinds.items():
            state = self.online_health(name, now)
            if (name not in busy and name not in self.blocked and state.get('ready')
                    and state.get('phase') in ('idle', 'done')):
                available[name] = kind
        for order in self.orders.values():
            if order.status != 'queued':
                continue
            names = {kind: next((name for name, actual_kind in available.items()
                                 if actual_kind == kind and order.requested.get(kind, name) == name), None)
                     for kind in DEVICE_FIELDS}
            if None in names.values():
                continue
            for name in names.values():
                del available[name]
            order.exchange = UnloadExchange(names, order.source, order.target, order.container,
                                            transport=self.transport, log_message=self.record_message(order.id))
            self.sessions[order.exchange.session] = order
            order.status, order.phase, order.deadline = 'running', '等待三台设备接单', now + ORDER_TIMEOUT
            self.log(f'{order.id} 分配 {", ".join(names.values())}')

    def record_message(self, order_id):
        def record(direction, pid, message):
            self.log(f'{order_id} {direction} PID {pid} {message}')

        return record

    def fail(self, order, message):
        order.status, order.phase, order.error = 'failed', '设备任务失败', message
        self.blocked.update(order.exchange.names.values())
        self.log(f'{order.id} 失败：{message}')

    def poll(self, now):
        for _ in range(64):
            try:
                packet, response, error = self.transport.results.get_nowait()
            except queue.Empty:
                break
            name, kind = packet['machNo'], packet['machType']
            if packet['pid'] == PING[kind]:
                identity = ('edge', name, kind, self.transport.port)
                if (not error and isinstance(response, dict)
                        and tuple(response.get(key) for key in ('mode', 'device', 'machine_type', 'iecs_port')) == identity):
                    self.health[name] = (now, response)
                else:
                    self.health.pop(name, None)
                continue
            order = self.sessions[packet['pilotSession']]
            if order.status == 'running':
                if error:
                    self.fail(order, f'{name} PID {packet["pid"]}：{error}')
                else:
                    order.exchange.on_result(packet)
        for _ in range(32):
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
            except queue.Full:
                future.set_result((503, {'success': False, 'message': 'IECS 报文队列繁忙，请重试'}))

    def accept(self, packet):
        name, kind, pid = packet.get('machNo'), packet.get('machType'), packet.get('pid')
        if not isinstance(name, str) or self.kinds.get(name) != kind or type(pid) is not int or kind not in HEARTBEATS:
            raise ValueError('设备编号、类型或 PID 不匹配')
        if pid == HEARTBEATS[kind]:
            return {'success': True}
        order = self.sessions.get(packet.get('pilotSession'))
        if not order or order.status not in ('running', 'completed'):
            raise ValueError('设备回执不属于已派发工单')
        return order.exchange.accept(packet)

    def ping_devices(self, now):
        if not self.transport.outgoing.empty():
            return
        for name, kind in self.kinds.items():
            if self.ports[name] and now - self.last_ping[name] >= PING_INTERVAL:
                self.transport.send('/process', {'pid': PING[kind], 'machNo': name, 'machType': kind,
                                                 'curTime': str(time.time_ns() // 1_000_000), 'msgType': '1'})
                self.last_ping[name] = now

    def close(self):
        self.transport.close()


def main():
    parser = argparse.ArgumentParser(description='本机 IECS 卸船调度模拟')
    parser.add_argument('--with-devices', action='store_true', help='同时启动配置中的边缘设备')
    parser.add_argument('--demo', type=int, default=0, metavar='N', help='预先提交 N 票演示工单')
    args = parser.parse_args()
    if args.demo < 0:
        parser.error('--demo 票数须大于或等于 0')
    sys.stdout.reconfigure(errors='backslashreplace')
    token = os.getenv('SMARTPORT_IECS_TOKEN', '')
    with ExitStack() as cleanup:
        try:
            port, ports, scene, scene_devices = load_fleet_config()
            scheduler = Scheduler(port, ports, token=token, scene=scene, scene_devices=scene_devices)
            cleanup.callback(scheduler.close)
            edges = []
            if args.with_devices:
                for name, device_port in ports.items():
                    edge = EdgeDevice(name, device_port, iecs_port=port, token=token,
                                      log=lambda message: None if message.startswith('[') else print(message))
                    edges.append(edge)
                    cleanup.callback(edge.close)
        except (KeyError, TypeError, ValueError, OSError) as error:
            parser.exit(1, f'IECS 启动失败：{error}\n')
        print(f'IECS 总调度已启动 {origin(port)}  POST /orders  GET /health')
        for _ in range(args.demo):
            scheduler.submit({})
        try:
            while True:
                for edge in edges:
                    edge.tick()
                scheduler.tick()
                time.sleep(.01)
        except KeyboardInterrupt:
            print('IECS 模拟已关闭')


if __name__ == '__main__':
    main()
