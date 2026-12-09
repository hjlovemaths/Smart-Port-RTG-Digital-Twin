"""Local IECS test peer for one Twin unload, using the same HTTP device link."""

import argparse
import json
import threading
import time
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from iecs_device_service import DEVICE_PORTS, DEVICE_TYPES, direct_opener, forward_request


TWIN_BUSY = 'Twin is busy. Retry the same message.'
PILOT_IDS = ('AIV', 'STS01', 'RTG05', 'AIV01')
CALLBACK_PATHS = ('/process', '/landBoxApply')
DEVICE_CALLBACK_PATHS = tuple('/devices' + path for path in CALLBACK_PATHS)
LOCAL_HOSTS = ('127.0.0.1', 'localhost')


def local_origin(port):
    return f'http://127.0.0.1:{port}'


class TestPeer:
    __test__ = False

    def __init__(self, port=48732, *, allow_landing=True, device_ports=None):
        self.allow_landing = allow_landing
        self.device_ports = device_ports
        self.device_opener = direct_opener() if device_ports is not None else None
        self.devices_ready = False
        self.messages = []
        self.updated = threading.Condition()
        peer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, content_type, body):
                self.send_response(status)
                self.send_header('Content-Type', content_type)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def reply_json(self, status, payload):
                body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
                self.reply(status, 'application/json; charset=utf-8', body)

            def do_POST(self):
                relay = peer.device_ports is not None
                from_device = relay and self.path in DEVICE_CALLBACK_PATHS
                if self.path not in CALLBACK_PATHS and not from_device:
                    self.send_error(404)
                    return
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                    if not 0 < length <= 65536:
                        raise ValueError('报文长度无效')
                    raw = self.rfile.read(length)
                    data = json.loads(raw)
                    if not isinstance(data, dict):
                        raise ValueError('报文必须是 JSON 对象')
                except (OSError, ValueError, RecursionError) as exc:
                    self.reply_json(400, {'success': False, 'message': str(exc)})
                    return
                path = self.path.removeprefix('/devices') if from_device else self.path
                if relay:
                    name = data.get('machNo')
                    kind = DEVICE_TYPES.get(name) if isinstance(name, str) else None
                    if not kind or data.get('machType') != kind or type(data.get('pid')) is not int:
                        self.reply_json(400, {'success': False, 'message': '设备编号、类型或 PID 无效'})
                        return
                    if path == '/landBoxApply' and kind != 'QC':
                        self.reply_json(400, {'success': False, 'message': '放箱申请必须来自岸桥'})
                        return
                    if not peer.devices_ready:
                        self.reply_json(503, {'success': False, 'message': '设备服务正在核对'})
                        return
                    if not from_device:
                        device_port = peer.device_ports.get(name)
                        if device_port is None:
                            self.reply_json(502, {'success': False, 'message': f'{name} 设备服务未配置'})
                            return
                        # The worker returns through /devices/* on a separate HTTP thread.
                        # Keep this relay within Kit's 0.7s heartbeat / 2s reply budgets.
                        timeout = .55 if data['pid'] in (129, 215, 411, 418) else 1.8
                        try:
                            result = forward_request(
                                peer.device_opener, local_origin(device_port) + '/callback' + path,
                                raw, self.headers, timeout=timeout,
                            )
                        except (OSError, HTTPException, ValueError) as exc:
                            self.reply_json(502, {'success': False, 'message': f'{name} 设备服务不可用：{exc}'})
                        else:
                            self.reply(*result)
                        return
                with peer.updated:
                    peer.messages.append(data)
                    peer.updated.notify_all()
                response = {'success': True}
                if path == '/landBoxApply':
                    response['cntrReleaseFlag'] = '1' if peer.allow_landing else '0'
                self.reply_json(200, response)

        self.server = ThreadingHTTPServer(('127.0.0.1',port),Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever,kwargs={'poll_interval':.1},daemon=True).start()

    def message_count(self):
        with self.updated:
            return len(self.messages)

    def wait_callback(self, pid, timeout, *, after=0, **fields):
        def matching():
            return next((m for m in self.messages[after:] if m['pid']==pid and
                         all(m.get(key)==value for key,value in fields.items())),None)
        with self.updated:
            if not self.updated.wait_for(matching,timeout=timeout):
                raise TimeoutError(f'等待 PID {pid} {fields} 超时')
            return matching()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def timestamp():
    return str(time.time_ns()//1_000_000)


def request_twin(opener, address, path, headers, payload, *, timeout=10):
    data = None if payload is None else json.dumps(payload).encode()
    label = f'GET {path}' if payload is None else f'POST {path}（{payload["machType"]} PID {payload["pid"]}）'
    for attempt in range(3):
        try:
            request = Request(address + path, data=data, headers=headers)
            with opener.open(request, timeout=timeout) as response:
                return json.load(response)
        except HTTPError as exc:
            with exc:
                raw = exc.read(4096).decode('utf-8', errors='replace')
            try:
                error = json.loads(raw)
            except ValueError:
                error = None
            message = error.get('message') if isinstance(error, dict) else None
            if exc.code == 503 and message == TWIN_BUSY and payload is not None and attempt < 2:
                # Keep the exact same body, including the handshake timestamps.
                time.sleep(.35 * (attempt + 1))
                continue
            detail = 'Kit 忙，重试后仍未收到确认' if message == TWIN_BUSY else message or exc.reason
            raise RuntimeError(f'{label}：HTTP {exc.code}，{detail}') from exc
        except (URLError, TimeoutError) as exc:
            raise RuntimeError(f'{label}：无法连接 {address}，{getattr(exc, "reason", exc)}') from exc
        except ValueError as exc:
            raise RuntimeError(f'{label}：Twin 返回了无效的 JSON 响应') from exc


def local_http_port(address):
    try:
        url = urlsplit(address)
        if (url.scheme == 'http' and url.hostname in LOCAL_HOSTS and url.path in ('', '/')
                and url.username is None and url.password is None and not url.query and not url.fragment):
            return url.port if url.port is not None else 80
    except ValueError:
        pass
    return None


def check_device_services(peer, twin_address, twin_callback):
    twin_port = local_http_port(twin_address)
    if not twin_port or local_http_port(twin_callback) != peer.port:
        raise RuntimeError(f'独立设备模式需要本机 Twin 和 IECS 回调端口 {peer.port}')
    ports = peer.device_ports
    if (set(ports) != set(DEVICE_TYPES)
            or any(type(port) is not int or not 1 <= port <= 65535 for port in ports.values())
            or len(set(ports.values()) | {peer.port, twin_port}) != len(ports) + 2):
        raise RuntimeError('STS01、RTG05 和 AIV01 必须各有一个独立的本机端口')
    for device, kind in DEVICE_TYPES.items():
        try:
            health = request_twin(peer.device_opener, local_origin(ports[device]), '/health', {}, None, timeout=2)
        except RuntimeError as exc:
            raise RuntimeError(f'{device} 设备服务未就绪，{exc}') from exc
        expected = {
            'ready': True, 'device': device, 'machine_type': kind, 'twin_port': twin_port, 'iecs_port': peer.port,
        }
        if not isinstance(health, dict) or any(health.get(key) != value for key, value in expected.items()):
            raise RuntimeError(f'{device} 服务编号、类型或端口配置与本轮联调不符')
    peer.devices_ready = True


def pilot_qc_pending(state, box):
    """Only resume the script's own queued order before the vehicle reports in."""
    return (state.get('status') == 'queued' and state.get('step') == 0
            and state.get('phase') == '等待 IECS 向桥吊报到（120）'
            and state.get('qc_task') == 'QC-001' and state.get('tos_task') == 'TOS-001'
            and state.get('aiv_task') == 'AIV-001' and state.get('aiv_task_confirmed') is True
            and state.get('box') == box and state.get('ship_slot') == state['sample']['ship_slot']
            and not state.get('fault'))


def unload(peer, address, token='', timeout=180, *, box='TWIN000001', log=print, pilot=False,
           verify_duplicate=False):
    address = address.rstrip('/')
    headers = {'Content-Type':'application/json','X-IECS-Token':token}
    device_ports = getattr(peer, 'device_ports', None)
    loopback = urlsplit(address).hostname in ('127.0.0.1', 'localhost', '::1')
    if device_ports is not None:
        opener = peer.device_opener
        pilot = True
    else:
        opener = build_opener(ProxyHandler({})) if loopback else build_opener()
    heartbeat_at = None

    def request(path, payload=None):
        return request_twin(opener, address, path, headers, payload)

    def wait_state(condition):
        deadline = time.monotonic()+timeout
        state = {}
        while time.monotonic()<deadline:
            state = request('/health')
            if state.get('fault'):
                raise RuntimeError(f'{state["fault"]}。请在工作台结束本轮并恢复场景，再开启接入')
            if condition(state):
                return state
            if heartbeat_at is not None:
                heartbeat()
            time.sleep(.12)
        raise TimeoutError(f'Twin 未到预期阶段：{state}')

    state = wait_state(lambda data:data.get('ready'))
    vehicle_type = state.get('vehicle_type', 'ITK')
    if vehicle_type not in ('ITK', 'AIV'):
        raise RuntimeError(f'Twin 车辆类型未受支持：{vehicle_type}')
    aiv = vehicle_type == 'AIV'
    if pilot and (vehicle_type, state['qc'], state['rtg'], state['vehicle']) != PILOT_IDS:
        raise RuntimeError('请先开启 STS01、RTG05、AIV01 联调模式')
    resume = bool(pilot and pilot_qc_pending(state, box))
    if state.get('qc_task') and not resume:
        raise RuntimeError('本轮已有桥吊任务，请在工作台核对该任务后再开始新一轮')
    source, target = state['sample']['ship_slot'],state['sample']['yard_slot']
    if not target:
        raise RuntimeError('Twin 场景没有建议的空目标箱位')
    vehicle = state['vehicle']
    if device_ports is not None:
        check_device_services(peer, address, state.get('peer', ''))

    def send(kind, pid, **fields):
        endpoint = {'resultHost': '127.0.0.1', 'resultPort': str(peer.port)} if kind == 'AIV' else {}
        device = vehicle if kind == 'AIV' else state[kind.lower()]
        payload = {
            'pid':pid,'machType':kind,'machNo':device,
            'curTime':timestamp(),**endpoint,**fields,
        }
        destination = local_origin(device_ports[device]) if device_ports is not None else address
        return request_twin(opener, destination, '/process', headers, payload)

    def heartbeat():
        nonlocal heartbeat_at
        now = time.monotonic()
        if now >= heartbeat_at:
            send('AIV', 410, msgType='1')
            heartbeat_at = now + 5

    def wait_callback(pid, *, after=0, **fields):
        if not aiv:
            return peer.wait_callback(pid, timeout, **fields)
        deadline = time.monotonic() + timeout
        while True:
            heartbeat()
            remaining = max(0., min(deadline, heartbeat_at) - time.monotonic())
            try:
                return peer.wait_callback(pid, remaining, after=after, **fields)
            except TimeoutError:
                if time.monotonic() >= deadline:
                    raise

    qc_task, rtg_task, tos_task = 'QC-001','RTG-001','TOS-001'
    vehicle_task = 'AIV-001' if aiv else 'TRUCK-001'
    aiv_id = {'machType': 'AIV', 'machNo': vehicle}
    aiv_task = {'taskId': vehicle_task, 'tosTaskId': tos_task}

    def ack_alignment(report):
        send('AIV', 427, **aiv_task, vehicleNo=vehicle,
             cmdIdx=report['cmdIdx'], reportTime=report['curTime'])

    def align_crane(kind, report_pid, guide_pid, *, after=0, **fields):
        if aiv:
            rough = wait_callback(425, after=after, **aiv_id, **aiv_task, cmdIdx=1, cmdStatus=1)
            ack_alignment(rough)
        send(kind, report_pid, vehicleNo=vehicle, taskId=vehicle_task,
             cmdIdx=1, cmdStatus=1, **fields)
        guide = wait_callback(guide_pid, after=after)
        cmd_idx = guide['sotTruckCmdIdx']
        if aiv:
            guide_time = timestamp()
            send('AIV', 419, **aiv_task, sotTruckCmdIdx=cmd_idx, sotTruckCmd=int(guide['sotTruckCmd']),
                 sotTruckDist=str(guide['sotTruckDist']), bootType=guide['bootType'],
                 sotReqTm=rough['sotReqTm'], curTime=guide_time)
            wait_callback(428, after=after, **aiv_id, **aiv_task, cmdIdx=cmd_idx,
                          reportTime=guide_time)
            precise = wait_callback(425, after=after, **aiv_id, **aiv_task, cmdIdx=cmd_idx, cmdStatus=3)
            ack_alignment(precise)
        send(kind, report_pid, vehicleNo=vehicle, taskId=vehicle_task,
             cmdIdx=cmd_idx, cmdStatus=3, **fields)

    if aiv:
        heartbeat_at = 0.
        wait_callback(411, **aiv_id)
    if aiv and not resume:
        dispatch_time = timestamp()
        send('AIV', 412, curTime=dispatch_time, taskList=[{
            **aiv_task, 'taskType': '0', 'soaTaskType': 0, 'operationCode': 'DSCH',
            'containerNo': box, 'containerSize': '20', 'containerType': 'GP',
            'parkingDir': 'L', 'containerWorkType': '1', 'containerSpace': '1',
            'oisLock': 'N', 'iycCtypecd': 'GP', 'noisTaskCntrSpace': 1,
            'curWorkPosition': 1, 'oisVlocation': source, 'oisYlocation': target,
        }])
        receipt = wait_callback(413, **aiv_id, taskId=vehicle_task, reportTime=dispatch_time,
                                operationStatus=2, receiptStage='1')
        send('AIV', 414, taskId=vehicle_task, receiptType=0, updateStatus=1, reportTime=receipt['curTime'])

    qc = {'taskId':qc_task,'tosTaskId':tos_task,'taskType':1,'soaTaskType':1,'soaWorkType':'DSCH',
          'soaWorkflow':1,'oisVlocation':source,'soaCntrnoHb':box,'vehicleType':vehicle_type}
    if resume:
        log('已确认 STS01 接单，从 AIV01 向桥吊报到继续')
    else:
        send('QC',114,taskList=[qc])
        wait_callback(115,taskId=qc_task)
        if verify_duplicate:
            assert send('QC',114,taskList=[qc])['duplicate']
    send('QC',146,taskId=qc_task,receiptType=0,updateStatus=1)
    qc_start = peer.message_count() if aiv else 0
    send('QC',120,vehicleNo=vehicle,taskId=vehicle_task,reportStatus=0,reportType=1)
    label = vehicle if aiv else '集卡'
    log(f'桥吊接单，{label}驶往船箱位 {source}')
    wait_state(lambda data:data['qc_ready'])
    align_crane('QC', 123, 117, after=qc_start)
    wait_callback(173,cntrNo=box)
    if not peer.allow_landing:
        return
    send('RTG',211,taskList=[{'taskId':rtg_task,'tosTaskId':tos_task,'taskType':0,'soaTaskType':0,
                             'soaWorkType':'DSCH','soaCntrnoHb':box,'soaCntrSize':str(state.get('size_ft', 20)),
                             'vehicleNo':vehicle,'soaTruckType':vehicle_type,'soaTcntrPos':target,
                             'soaTgtbayMap':'000000'}])
    wait_callback(212,taskId=rtg_task)
    send('RTG',229,taskId=rtg_task,receiptType=0,updateStatus=1)
    wait_callback(116,taskStatus='2',departureStatus=1)
    rtg_start = peer.message_count() if aiv else 0
    send('RTG',219,vehicleNo=vehicle,taskId=vehicle_task,reportStatus=0)
    log(f'桥吊放行，{label}载箱驶往 {target}')
    wait_state(lambda data:data['rtg_ready'])
    align_crane('RTG', 220, 214, after=rtg_start, rtgTaskId=rtg_task)
    move = wait_callback(234,rtgState=2)
    send('RTG',235,rtgState=2,moveType=0,usableRtgTargetBay=move['rtgTargetPosition'])
    wait_callback(213,taskStatus='3',realOisYlocation=target)
    wait_callback(225,taskId=rtg_task)
    send('RTG',226,taskId=rtg_task,vehicleNo=vehicle,cntrNo=box)
    if aiv:
        result = wait_callback(417, **aiv_id, taskId=vehicle_task, taskStatus='8')
        send('AIV', 414, taskId=vehicle_task, receiptType=1, updateStatus=1,
             taskStatus=result['taskStatus'], reportTime=result['curTime'])
    finished = wait_state(lambda data:data['status']=='completed'
                          and (not aiv or data.get('aiv_completion_confirmed')))
    log(f'卸船入场完成，{box} 已落在 {finished["location"]}，{label}已归位')
    return finished


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--twin', default='http://127.0.0.1:48731')
    parser.add_argument('--port', type=int, default=48732)
    parser.add_argument('--token', default='')
    parser.add_argument('--timeout', type=float, default=180)
    parser.add_argument('--pilot', action='store_true', help='要求 Twin 为 STS01、RTG05、AIV01 联调模式')
    parser.add_argument('--device-services', action='store_true', help='通过三个独立的本机设备服务进行联调')
    args = parser.parse_args()
    try:
        peer = TestPeer(args.port, device_ports=DEVICE_PORTS if args.device_services else None)
    except OSError as exc:
        parser.exit(1, f'IECS 联调失败：无法监听本机回调端口 {args.port}，{exc}\n')
    try:
        unload(peer,args.twin,args.token,args.timeout,pilot=args.pilot)
    except (RuntimeError, TimeoutError) as exc:
        parser.exit(1, f'IECS 联调失败：{exc}\n')
    finally:
        peer.close()
