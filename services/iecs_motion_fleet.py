"""Synchronized motion exercise for independent, loopback-only IECS edge simulators."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler
import json
import math
import os
from pathlib import Path
import selectors
import threading
import time
from uuid import uuid4

from iecs_external_http import IECSHTTPServer


MODE = 'edge_motion_fleet'
CONFIG = Path(__file__).resolve().parents[1] / 'omniverse/config/iecs_motion_fleet.json'
HOST = '127.0.0.1'
ACTIONS = {'start', 'stop', 'pause', 'resume', 'speed'}
READBACK_WORKERS = 12
READBACK_INTERVAL = 1.
READBACK_TIMEOUT = 1.


def motion_time():
    # Kit's Windows Python 3.12 monotonic clock advances in ~15.6 ms steps.
    # Use the same fine-grained time base for encoder samples and interpolation.
    return time.perf_counter()


def motion_values(role, period, elapsed):
    def position(cycle):
        return .5 - .5 * math.cos(math.tau * (elapsed % cycle) / cycle)
    if role == 'AIV':
        return [position(period)]
    return [position(period * 1.6), position(period), position(period * .7)]


def validate_speed(speed):
    if type(speed) not in (int, float) or not math.isfinite(speed) or not .1 <= speed <= 20:
        raise ValueError('速度须在 0.1 至 20 倍之间')
    return float(speed)


@dataclass
class MotionClock:
    status: str = 'idle'
    run_id: str = ''
    speed: float = 1.
    anchor: float = 0.
    offset: float = 0.
    commands: int = 0

    def elapsed(self, at):
        return self.offset + (max(0., at - self.anchor) * self.speed if self.status == 'running' else 0.)

    def apply(self, action, at, speed, run_id):
        self.offset = self.elapsed(at)
        self.anchor = at
        if action == 'start':
            self.run_id, self.offset, self.status = run_id, 0., 'running'
        elif action == 'resume':
            self.status = 'running'
        elif action == 'pause':
            self.status = 'paused'
        elif action == 'stop':
            self.status = 'stopped'
        if speed is not None:
            self.speed = speed
        self.commands += 1


@dataclass
class Broadcast:
    """Armed endpoints switch clocks only after every HTTP acceptance arrives."""
    id: str
    action: str
    speed: float | None
    run_id: str
    committed_at: float | None = None
    cancelled: bool = False


class MotionDevice:
    def __init__(self, name, role, index):
        self.name, self.role, self.index = name, role, index
        self.port = 0
        self.online = False
        self.clock = MotionClock()
        self.pending = None
        self.lock = threading.Lock()

    def _sync(self):
        pending = self.pending
        if pending and pending.cancelled:
            self.pending = None
        elif pending and pending.committed_at is not None:
            self.clock.apply(pending.action, pending.committed_at, pending.speed, pending.run_id)
            self.pending = None

    def accept(self, packet, batch):
        if packet.get('id') != self.name or packet.get('action') not in ACTIONS:
            raise ValueError('设备编号或动作不匹配')
        with self.lock:
            self._sync()
            if 'batch' in packet:
                if (not batch or batch.id != packet['batch'] or batch.action != packet['action']
                        or packet.get('run_id') != batch.run_id or packet.get('speed') != batch.speed
                        or batch.cancelled or batch.committed_at is not None):
                    raise ValueError('本机同步批次无效')
                self.pending = batch
                return {'accepted': True, 'id': self.name, 'batch': batch.id}
            if self.pending:
                raise ValueError('设备正在接受同步指令')
            action = packet['action']
            if action in ('resume', 'pause', 'speed') and self.clock.status not in ('running', 'paused'):
                raise ValueError('请先启动该设备')
            speed = validate_speed(packet['speed']) if 'speed' in packet else None
            if action == 'speed' and speed is None:
                raise ValueError('缺少速度')
            self.clock.apply(action, motion_time(), speed, uuid4().hex if action == 'start' else self.clock.run_id)
            return {'accepted': True, 'id': self.name, 'commands': self.clock.commands}

    def sample(self, at):
        with self.lock:
            self._sync()
            clock = self.clock
            elapsed = clock.elapsed(at)
            state = dict(id=self.name, role=self.role, port=self.port, online=self.online, status=clock.status,
                         sample_time=at, run_id=clock.run_id, seq=clock.commands, elapsed_s=elapsed, speed=clock.speed)
        # Start and reverse at zero velocity. Different periods keep individual
        # motions observable while the common command epoch synchronizes launch.
        state['period_s'] = 30. + self.index % 7 * 2
        values = motion_values(self.role, state['period_s'], elapsed)
        if self.role == 'AIV':
            state['travel'] = values[0]
        else:
            state['axes'] = values
        return state


def request_json(conn, path, packet=None):
    if packet is None:
        conn.request('GET', path)
    else:
        conn.request('POST', path, json.dumps(packet).encode(), {'Content-Type': 'application/json'})
    response = conn.getresponse()
    data = json.loads(response.read())
    if response.status != 200:
        raise RuntimeError(data.get('error', f'HTTP {response.status}'))
    return data


def local_request(port, path, packet=None):
    conn = HTTPConnection(HOST, port, timeout=4)
    try:
        return request_json(conn, path, packet)
    finally:
        conn.close()


class MotionHandler(BaseHTTPRequestHandler):
    timeout = 5
    max_packet_size = 4096
    protocol_version = 'HTTP/1.1'
    disable_nagle_algorithm = True

    def log_message(self, *args):
        pass

    def reply(self, status, data):
        data = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path not in ('/health', '/state'):
            return self.reply(404, {'error': '未知接口'})
        device = self.server.device
        if device and not device.online:
            return self.reply(503, {'error': f'{device.name} 反馈未就绪'})
        data = device.sample(motion_time()) if device else self.server.fleet.snapshot()
        self.reply(200, data)

    def authorized_packet(self, packet):
        return True

    def do_POST(self):
        device, fleet = self.server.device, self.server.fleet
        if self.path != ('/process' if device else '/control'):
            return self.reply(404, {'error': '未知接口'})
        if self.headers.get_content_type() != 'application/json' or self.headers.get('Origin'):
            return self.reply(403, {'error': '仅接收本机服务的 JSON 动作指令'})
        try:
            size = int(self.headers.get('Content-Length', 0))
            if not 0 < size <= self.max_packet_size:
                raise ValueError('指令长度无效')
            packet = json.loads(self.rfile.read(size))
            if not isinstance(packet, dict):
                raise ValueError('指令必须为对象')
            if not self.authorized_packet(packet):
                return self.reply(403, {'error': 'IECS 认证失败'})
            result = (device.accept(packet, fleet.broadcast) if device else
                      fleet.control(packet['action'], speed=packet.get('speed')))
        except (KeyError, TypeError, ValueError, RecursionError) as exc:
            return self.reply(400, {'error': str(exc)})
        except (RuntimeError, OSError) as exc:
            return self.reply(503, {'error': str(exc)})
        self.reply(200, result)


class MotionFleet:
    device_type = MotionDevice
    handler_type = MotionHandler

    def __init__(self, port=None, first_device_port=None, *, groups=None):
        config = json.loads(CONFIG.read_text(encoding='utf-8'))
        if port is None:
            port = int(os.getenv('SMARTPORT_IECS_MOTION_PORT', config['coordinatorPort']))
        if first_device_port is None:
            first_device_port = int(os.getenv('SMARTPORT_IECS_MOTION_FIRST_DEVICE_PORT', config['firstDevicePort']))
        groups = config['groups'] if groups is None else groups
        self.devices = [self.device_type(f'{role}{index:02}', role, index)
                        for role, count in groups.items() for index in range(1, count + 1)]
        if (not 0 <= port <= 65535 or not 0 <= first_device_port <= 65536 - len(self.devices)
                or first_device_port and first_device_port <= port < first_device_port + len(self.devices)):
            raise ValueError('网关与边缘设备需要不同的合法本机端口')
        self.port, self.first_device_port = port, first_device_port
        self.clock, self.broadcast = MotionClock(), None
        self.command_lock, self.state_lock = threading.Lock(), threading.RLock()
        self.stop_event = threading.Event()
        self.resources, self.thread = None, None
        self.sample_lock = threading.Lock()
        self.stop_sampling = threading.Event()
        self.feedback = {}
        self.scene_timing = None
        self.sampling = dict(rounds=0, requests=0, responses=0, errors=0, last_round_successes=0,
                             last_round_errors=0, last_duration_ms=0., p95_latency_ms=0.,
                             peak_in_flight=0, sampled_at=0., interval_s=READBACK_INTERVAL)

    def start(self):
        with self.command_lock:
            if self.resources:
                return
            self.scene_timing = None
            with ExitStack() as stack:
                selector = stack.enter_context(selectors.DefaultSelector())
                for index, device in enumerate([None, *self.devices]):
                    port = self.port if device is None else (
                        self.first_device_port + index - 1 if self.first_device_port else 0)
                    try:
                        server = IECSHTTPServer((HOST, port), self.handler_type)
                    except OSError as exc:
                        label = device.name if device else '同步网关'
                        raise OSError(f'{label} 无法监听 {HOST}:{port}：{exc}') from exc
                    server.timeout = 0
                    stack.callback(server.server_close)
                    server.device, server.fleet = device, self
                    selector.register(server, selectors.EVENT_READ)
                    if device is not None:
                        device.port = server.server_port
                    else:
                        self.port = server.server_port
                self.pool = stack.enter_context(ThreadPoolExecutor(max_workers=12, thread_name_prefix='IECS motion'))
                self.read_pool = stack.enter_context(ThreadPoolExecutor(max_workers=READBACK_WORKERS,
                                                                       thread_name_prefix='IECS readback'))
                self.connections = {d.name: HTTPConnection(HOST, d.port, timeout=READBACK_TIMEOUT) for d in self.devices}
                for connection in self.connections.values():
                    stack.callback(connection.close)
                self.stop_event.clear()
                def serve():
                    while not self.stop_event.is_set():
                        for key, _ in selector.select(.1):
                            key.fileobj.handle_request()
                self.thread = threading.Thread(target=serve, daemon=True, name='IECS motion endpoints')
                self.thread.start()
                stack.callback(self.thread.join)
                stack.callback(self.stop_event.set)
                for device in self.devices:
                    device.online = True
                self._sample_round()
                self.stop_sampling.clear()
                self.sampler = threading.Thread(target=self._monitor, daemon=True, name='IECS motion feedback')
                self.sampler.start()
                stack.callback(self.sampler.join)
                stack.callback(self.stop_sampling.set)
                with self.state_lock:
                    self.resources = stack.pop_all()

    def _monitor(self):
        deadline = time.monotonic() + READBACK_INTERVAL
        while not self.stop_sampling.wait(max(0., deadline - time.monotonic())):
            self._sample_round()
            deadline += READBACK_INTERVAL
            if deadline < time.monotonic():
                deadline = time.monotonic() + READBACK_INTERVAL

    def _sample_round(self):
        # Keep a connection per endpoint rather than reconnecting every round.
        # Only the reader pool touches these keep-alive connections, one round at a time.
        with self.sample_lock:
            start = time.monotonic()
            counter_lock = threading.Lock()
            inflight = peak = 0
            def read(device):
                nonlocal inflight, peak
                with counter_lock:
                    inflight += 1
                    peak = max(peak, inflight)
                conn = self.connections[device.name]
                before = time.monotonic()
                try:
                    row = request_json(conn, '/state')
                    if (row['id'], row['role'], row['port']) != (device.name, device.role, device.port):
                        raise ValueError('端口设备回报身份不符')
                    offsets = self.feedback_offsets(device, row)
                    return device, row, offsets, '', (time.monotonic()-before)*1000
                except (OSError, ValueError, RuntimeError, ArithmeticError, KeyError, TypeError, HTTPException) as exc:
                    conn.close()
                    return device, None, (), str(exc), (time.monotonic()-before)*1000
                finally:
                    with counter_lock:
                        inflight -= 1
            results = list(self.read_pool.map(read, self.devices))
            end = time.monotonic()
            # Publish whole rounds. Render and API readers can walk the previous
            # one concurrently, without holding the sampler's publication lock.
            feedback = {}
            latencies = []
            for device, row, offsets, error, latency in results:
                if row is not None:
                    latencies.append(latency)
                else:
                    row, offsets = self.feedback.get(device.name, (None, ()))
                    if row is not None:
                        row = row.copy()
                if row is None:
                    row = dict(id=device.name, role=device.role, port=device.port, status='offline',
                               sample_time=0., elapsed_s=0., seq=0, speed=1., run_id='')
                    if device.role == 'AIV':
                        row['travel'] = 0.
                    else:
                        row['axes'] = [0., 0., 0.]
                row.update(latency_ms=latency, error=error, feedback_elapsed_s=row['elapsed_s'])
                feedback[device.name] = row, offsets
            latencies.sort()
            with self.state_lock:
                self.feedback = feedback
                stats = self.sampling
                stats['rounds'] += 1
                stats['requests'] += len(results)
                stats['responses'] += len(latencies)
                stats['errors'] += len(results) - len(latencies)
                stats.update(last_round_successes=len(latencies), last_round_errors=len(results)-len(latencies),
                             last_duration_ms=round((end-start)*1000, 2), peak_in_flight=peak, sampled_at=end,
                             p95_latency_ms=round(latencies[math.ceil(.95*len(latencies))-1], 2) if latencies else 0.)

    @staticmethod
    def feedback_offsets(device, row):
        actual = [row['travel']] if device.role == 'AIV' else row['axes']
        baseline = motion_values(device.role, row['period_s'], row['elapsed_s'])
        offsets = tuple(value-base for value, base in zip(actual, baseline, strict=True))
        return offsets if any(offsets) else ()

    def _observed_device(self, device, sample, at, ready):
        if sample is None:
            state = dict(id=device.name, role=device.role, port=device.port, status='offline', online=False,
                         elapsed_s=0., run_id='', seq=0, speed=1., sample_time=0., error='等待首次读回')
            if device.role == 'AIV':
                state['travel'] = 0.
            else:
                state['axes'] = [0., 0., 0.]
            return state
        observed, offsets = sample
        state = observed.copy()
        age = max(0., at - observed['sample_time'])
        error = observed['error']
        if not error and age > 2 * READBACK_INTERVAL + READBACK_TIMEOUT:
            error = '设备状态已过期'
        online = ready and not error
        state['online'], state['age_s'] = online, age
        if not online:
            state.update(status='offline', feedback_status=observed['status'], error=error or '边缘服务已关闭')
        if state['status'] != 'running':
            if 'axes' in state:
                state['axes'] = state['axes'].copy()
            return state
        return self.project_feedback(device, state, age, offsets)

    @staticmethod
    def project_feedback(device, state, age, offsets):
        # Predict only between fresh HTTP measurements. Preserve any offset in
        # the actual returned axes, so device feedback is the display reference.
        elapsed = state['elapsed_s'] + age * state['speed']
        values = motion_values(device.role, state['period_s'], elapsed)
        if offsets:
            values = [max(0., min(1., val + delta)) for val, delta in zip(values, offsets)]
        state['elapsed_s'] = elapsed
        if device.role == 'AIV':
            state['travel'] = values[0]
        else:
            state['axes'] = values
        return state

    def snapshot(self):
        with self.state_lock:
            at = motion_time()
            running = self.resources is not None
            feedback = self.feedback
            state = dict(mode=MODE, status=self.clock.status, run_id=self.clock.run_id, speed=self.clock.speed,
                         sample_time=at, elapsed_s=self.clock.elapsed(at), total=len(self.devices), ready=running,
                         sampling=self.sampling.copy())
        devices = [self._observed_device(device, feedback.get(device.name), at, running) for device in self.devices]
        state.update(online=sum(s['online'] for s in devices),
                     moving=sum(s['status'] == 'running' for s in devices), devices=devices)
        timing = self.scene_timing
        if timing is not None:
            sampled, measurements = timing
            state['scene_timing'] = dict(measurements, age_s=round(max(0., at - sampled), 3))
        return state

    def control(self, action, speed=None):
        if action not in ACTIONS:
            raise ValueError('未知动作')
        speed = validate_speed(speed) if speed is not None else None
        if action == 'speed' and speed is None:
            raise ValueError('缺少速度')
        with self.command_lock:
            if not self.resources:
                raise RuntimeError('边缘设备尚未启动')
            if action in ('pause', 'resume', 'speed') and self.clock.status not in ('running', 'paused'):
                raise ValueError('请先开启设备动作')
            batch = Broadcast(uuid4().hex, action, speed, uuid4().hex if action == 'start' else self.clock.run_id)
            self.broadcast = batch
            def arm(device):
                try:
                    packet = dict(id=device.name, action=action, batch=batch.id, run_id=batch.run_id, speed=batch.speed)
                    response = local_request(device.port, '/process', packet)
                    if response != {'accepted': True, 'id': device.name, 'batch': batch.id}:
                        raise RuntimeError('回执不匹配')
                except (OSError, ValueError, RuntimeError) as exc:
                    raise RuntimeError(f'{device.name} 未确认同步指令：{exc}') from exc
            try:
                # Drain every in-flight acceptance before allowing a retry.
                jobs = [self.pool.submit(arm, device) for device in self.devices]
                errors = [job.exception() for job in jobs]
                for error in errors:
                    if error is not None:
                        raise error
                with self.state_lock:
                    at = motion_time()
                    self.clock.apply(action, at, speed, batch.run_id)
                    batch.committed_at = at
            except BaseException:
                batch.cancelled = True
                raise
            finally:
                self.broadcast = None
            self._sample_round()
            return self.snapshot()

    def close(self):
        with self.command_lock:
            if self.resources:
                # Finish the queued real GETs before taking endpoints offline;
                # a normal shutdown must not inflate readback failure metrics.
                self.stop_sampling.set()
                self.sampler.join()
                with self.state_lock:
                    at = motion_time()
                    self.clock.apply('stop', at, None, self.clock.run_id)
                    for device in self.devices:
                        with device.lock:
                            device._sync()
                            device.clock.apply('stop', at, None, device.clock.run_id)
                            device.online = False
                    resources, self.resources = self.resources, None
                resources.close()


def main():
    parser = argparse.ArgumentParser(description='76 台独立本机边缘设备同步运动测试')
    parser.add_argument('--port', type=int, help='网关端口（0 为随机端口）')
    parser.add_argument('--first-device-port', type=int, help='连续设备端口起点（0 为逐台随机端口）')
    parser.add_argument('--speed', type=float, default=1.)
    parser.add_argument('--seconds', type=float, help='运行指定秒数后校验并停止。默认持续至 Ctrl+C')
    args = parser.parse_args()
    if args.seconds is not None and (not math.isfinite(args.seconds) or args.seconds <= 0):
        parser.error('--seconds 必须为正数')
    fleet = MotionFleet(args.port, args.first_device_port)
    try:
        fleet.start()
        state = fleet.control('start', speed=args.speed)
        print(f'{state["moving"]}/{state["total"]} 台设备已同时启动  http://{HOST}:{fleet.port}/state', flush=True)
        if args.seconds is None:
            while True:
                time.sleep(1)
        time.sleep(args.seconds)
        with ThreadPoolExecutor(max_workers=12) as pool:
            rows = list(pool.map(lambda d: local_request(d.port, '/state'), fleet.devices))
        for device, row in zip(fleet.devices, rows):
            values = row.get('axes', [row.get('travel')])
            if (row['id'] != device.name or row['run_id'] != state['run_id'] or row['status'] != 'running'
                    or row['elapsed_s'] <= 0 or row['seq'] < 1 or not all(0 <= n <= 1 for n in values)):
                raise RuntimeError(f'{device.name} 动作读回不符')
        stats = fleet.snapshot()['sampling']
        print(f'{len(rows)} 个独立端口已逐台验证同一批次的运动读回。'
              f'后台累计 {stats["rounds"]} 轮，成功 {stats["responses"]}/{stats["requests"]}，'
              f'最近一轮 {stats["last_duration_ms"]:.1f} ms，峰值 {stats["peak_in_flight"]} 路并发。', flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        fleet.close()


if __name__ == '__main__':
    main()
