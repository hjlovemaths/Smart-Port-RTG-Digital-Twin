"""Run one local IECS pilot device with a terminal message log."""

import argparse
from datetime import datetime
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import sys
import threading
import time
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


DEVICE_PORTS = {'STS01': 48733, 'RTG05': 48734, 'AIV01': 48735}
DEVICE_TYPES = {'STS01': 'QC', 'RTG05': 'RTG', 'AIV01': 'AIV'}
BODY_LIMIT = 65536
FORWARDED_HEADERS = ('Content-Type', 'X-IECS-Token', 'interSendNum')


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def direct_opener():
    return build_opener(ProxyHandler({}), _NoRedirect())


def forward_request(opener, url, raw, headers, *, timeout):
    request = Request(url, data=raw, headers={name: headers[name] for name in FORWARDED_HEADERS
                                              if name in headers})
    try:
        response = opener.open(request, timeout=timeout)
    except HTTPError as error:
        response = error
    with response:
        body = response.read(BODY_LIMIT + 1)
        if len(body) > BODY_LIMIT:
            raise ValueError('上游回执超出大小限制')
        return response.code, response.headers.get('Content-Type', 'application/json'), body


class DeviceService:
    def __init__(self, device, port=None, *, twin_port=48731, iecs_port=48732, log=print):
        if device not in DEVICE_TYPES:
            raise ValueError(f'未知设备 {device}')
        port = DEVICE_PORTS[device] if port is None else port
        if not (0 <= port <= 65535 and 1 <= twin_port <= 65535 and 1 <= iecs_port <= 65535):
            raise ValueError('无效端口')
        if port in (twin_port, iecs_port):
            raise ValueError('设备监听端口须与 Twin 和 IECS 端口不同')
        kind = DEVICE_TYPES[device]
        routes = {
            '/process': (f'收到 IECS → {device}', twin_port, '/process', 9.),
            '/callback/process': (f'发送 {device} → IECS', iecs_port, '/devices/process', 1.5),
        }
        if kind == 'QC':
            routes['/callback/landBoxApply'] = (
                f'发送 {device} → IECS', iecs_port, '/devices/landBoxApply', 1.5)
        opener = direct_opener()
        log_lock = threading.Lock()

        def record(message):
            stamp = datetime.now().isoformat(sep=' ', timespec='milliseconds')
            with log_lock:
                log(f'[{stamp}] {message}')

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def setup(self):
                self.request.settimeout(5)
                super().setup()

            def reply(self, status, content_type, body):
                try:
                    self.send_response(status)
                    self.send_header('Content-Type', content_type)
                    self.send_header('Content-Length', str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def reply_json(self, status, data):
                body = json.dumps(data, ensure_ascii=False).encode('utf-8')
                self.reply(status, 'application/json; charset=utf-8', body)

            def do_GET(self):
                if self.path != '/health':
                    return self.reply_json(404, {'success': False, 'message': '未知设备接口'})
                self.reply_json(200, {'ready': True, 'device': device, 'machine_type': kind,
                                      'twin_port': twin_port, 'iecs_port': iecs_port})

            def do_POST(self):
                route = routes.get(self.path)
                if route is None:
                    return self.reply_json(404, {'success': False, 'message': '此设备未提供该接口'})
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                    if not 0 < length <= BODY_LIMIT:
                        raise ValueError('无效报文长度')
                    raw = self.rfile.read(length)
                    if len(raw) != length:
                        raise ValueError('报文长度与 Content-Length 不符')
                    payload = json.loads(raw)
                    if not isinstance(payload, dict) or type(payload.get('pid')) is not int:
                        raise ValueError('需提供包含整数 PID 的 JSON 对象')
                    if payload.get('machType') != kind or payload.get('machNo') != device:
                        raise ValueError(f'报文设备标识须为 {kind}/{device}')
                    if self.path == '/callback/landBoxApply' and payload['pid'] != 173:
                        raise ValueError('放箱申请的 PID 须为 173')
                except (ValueError, OSError, RecursionError) as error:
                    record(f'拒绝 {device} {self.path}  {error}')
                    return self.reply_json(400, {'success': False, 'message': str(error)})
                direction, upstream_port, upstream_path, timeout = route
                label = f'{direction}  PID {payload["pid"]}'
                record(f'{label}  {upstream_path}  {json.dumps(payload, ensure_ascii=False)}')
                try:
                    status, content_type, body = forward_request(
                        opener, f'http://127.0.0.1:{upstream_port}{upstream_path}',
                        raw, self.headers, timeout=timeout)
                except (OSError, ValueError, HTTPException) as error:
                    record(f'{label}  HTTP 502  回执失败：{error}')
                    return self.reply_json(502, {'success': False, 'message': f'连接上游失败：{error}'})
                record(f'{label}  HTTP {status}  {body.decode("utf-8", errors="replace")}')
                self.reply(status, content_type, body)

        self.server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
        self.port = self.server.server_address[1]
        self._closed = threading.Event()
        self._thread = threading.Thread(target=self.server.serve_forever,
                                        kwargs={'poll_interval': .1}, daemon=True)
        self._thread.start()
        record(f'{device}（{kind}）正在监听 127.0.0.1:{self.port}  '
               f'Twin 127.0.0.1:{twin_port}  IECS 127.0.0.1:{iecs_port}')

    def close(self):
        if not self._closed.is_set():
            self.server.shutdown()
            self.server.server_close()
            self._closed.set()

    def wait(self):
        while not self._closed.wait(1):
            pass


def main():
    from iecs_edge_device import EdgeDevice, load_edge_config

    parser = argparse.ArgumentParser(description='本机 IECS 独立边缘设备服务')
    parser.add_argument('device', help='设备编号，例如 STS01、RTG05、AIV01')
    parser.add_argument('--relay', action='store_true', help='使用旧版 Kit 报文转发模式')
    parser.add_argument('--port', type=int, help='本机设备监听端口')
    parser.add_argument('--twin-port', type=int, default=48731)
    parser.add_argument('--iecs-port', type=int, help='本机 IECS 回执端口')
    args = parser.parse_args()
    sys.stdout.reconfigure(errors='backslashreplace')
    def log(line):
        print(line, flush=True)
    try:
        if args.relay:
            service = DeviceService(args.device, args.port, twin_port=args.twin_port,
                                    iecs_port=args.iecs_port or 48732, log=log)
        else:
            iecs_port, devices = load_edge_config()
            port = args.port if args.port is not None else devices.get(args.device)
            if port is None:
                raise ValueError('请在 iecs_edge_devices.json 登记设备端口，或传入 --port')
            service = EdgeDevice(args.device, port, iecs_port=args.iecs_port or iecs_port,
                                 token=os.getenv('SMARTPORT_IECS_TOKEN', ''), log=log)
    except (KeyError, OSError, TypeError, ValueError) as error:
        parser.exit(1, f'{args.device} 联调服务启动失败：{error}\n')
    try:
        if args.relay:
            service.wait()
        else:
            while True:
                service.tick()
                time.sleep(.01)
    except KeyboardInterrupt:
        print(f'{args.device} 联调服务已关闭', flush=True)
    finally:
        service.close()


if __name__ == '__main__':
    main()
