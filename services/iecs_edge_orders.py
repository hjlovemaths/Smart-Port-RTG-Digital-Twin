"""Dispatch five IECS job types to independent localhost edge listeners and verify their callbacks."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler
import hmac
import json
import os
from pathlib import Path
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4

from iecs_edge_identity import translate, wire_name, vehicle_kind
from iecs_mixed_dispatch import mixed_manifest, dispatch_queue
from iecs_edge_order_plan import AIV_FLOWS, AIV_GROUPS, GROUPS, WIRE, batch_orders, default_manifest, task_packet
from iecs_external_http import IECSHTTPServer


DEFAULT_WORKERS = 24
PHASE_LABELS = {
    "stage": "空车前往路口候车位",
    "approach": "空车前往取箱位",
    "transport": "载箱转运",
    "pick": "取箱交接",
    "place": "落箱交接",
    "return": "返回停车位",
}

SCENE_STALE_SECONDS = 15.


def layout_message(scene, elapsed):
    """Describe only workbench status that the gateway actually received."""
    prefix = f"等待工作台准备，已等待 {elapsed:.0f} 秒"
    if not isinstance(scene, dict) or not scene.get('phase'):
        return prefix + '；尚未收到工作台状态，无法确认场景是否仍在运行。'
    age = scene.get('age_s')
    progress = ''
    if scene.get('completed') is not None and scene.get('total') is not None:
        progress = f"（{scene['completed']}/{scene['total']}）"
    phase = str(scene['phase']) + progress
    if not isinstance(age, (int, float)):
        return prefix + f'；工作台上报阶段：{phase}，心跳时间未知。'
    if age >= SCENE_STALE_SECONDS:
        return prefix + f'；工作台 {age:.0f} 秒未更新，可能已失联；最后阶段：{phase}。'
    return prefix + f'；工作台阶段：{phase}（{age:.0f} 秒前更新）。'


def active_message(batch, gateway):
    """Expose the first live step and any actual scene approval wait."""
    job = next((order for order in batch.get('orders', ()) if order.get('status') == 'running'), None)
    if not job:
        return ''
    step = next((row for row in job.get('steps', ()) if row.get('status') in ('sent', 'accepted')), None)
    message = f"当前 {job.get('id', '')}：{job.get('phase', '执行中')}"
    if not step:
        return message
    device = step.get('device')
    row = next((item for item in gateway.get('devices', ()) if item.get('id') == device), None)
    if row is None:
        return message + '；设备状态未知'
    if not row.get('online'):
        return message + '；设备离线'
    if row.get('status') == 'fault':
        return message + f"；设备故障：{row.get('fault') or '未提供详情'}"
    if step.get('command_id') and row.get('commandId') != step['command_id']:
        return message + '；等待当前工步的设备读回'
    progress = row.get('progress')
    if isinstance(progress, (int, float)):
        label = '已获许可' if 'requested_progress' in row else '设备进度'
        message += f'；{label} {progress:.0%}'
    if reason := gateway.get('traffic_wait', {}).get(device):
        message += f'；{reason}'
    elif (isinstance(row.get('requested_progress'), (int, float)) and isinstance(progress, (int, float))
          and row['requested_progress'] > progress + .001):
        message += '；等待场景动作许可'
    scene = gateway.get('scene_status')
    if isinstance(scene, dict) and isinstance(scene.get('age_s'), (int, float)) and scene['age_s'] >= SCENE_STALE_SECONDS:
        message += f"；工作台 {scene['age_s']:.0f} 秒未更新，可能已失联"
    return message


def report_fields(body):
    fields = (
        "pid",
        "machNo",
        "machType",
        "taskId",
        "tosTaskId",
        "soiId",
        "curTime",
        "reportTime",
        "taskStatus",
        "operationStatus",
        "receiptStage",
        "soiCntrno",
        "cntrNo",
        "vehicleNo",
        "realOisYlocation",
        "departureStatus",
        "laneNum",
        "lanNum",
    )
    return {key: body[key] for key in fields if key in body}


class HTTPError(RuntimeError):
    def __init__(self, status, message):
        super().__init__(f"HTTP {status}: {message}")
        self.status = status


def loopback_port(url):
    addr = urlsplit(url)
    if (
        addr.scheme != "http"
        or addr.hostname not in ("127.0.0.1", "localhost")
        or addr.username
        or addr.password
        or addr.path not in ("", "/")
        or addr.query
        or addr.fragment
    ):
        raise ValueError("请指定本机 HTTP 源地址")
    return check_port(addr.port or 80)


def check_port(port):
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("端口必须在 1–65535 之间")
    return port


def request(port, path, packet=None, token=""):
    conn = HTTPConnection("127.0.0.1", port, timeout=3.0)
    try:
        headers = {"Content-Type": "application/json"}
        if token:
            headers["X-IECS-Token"] = token
        conn.request(
            "GET" if packet is None else "POST",
            path,
            None if packet is None else json.dumps(packet, ensure_ascii=False).encode(),
            headers,
        )
        reply = conn.getresponse()
        raw = reply.read()
        data = json.loads(raw) if raw else {}
        if not isinstance(data, dict):
            raise HTTPError(reply.status, "IECS 应答必须是 JSON 对象")
        if (
            not 200 <= reply.status < 300
            or data.get("success") is False
            or data.get("accepted") is False
        ):
            raise HTTPError(reply.status, data.get("error") or data.get("message") or reply.reason)
        return data
    finally:
        conn.close()


def port_map(devices):
    if isinstance(devices, dict) and "devices" in devices:
        devices = devices["devices"]
    if isinstance(devices, list):
        rows = [(item["id"], check_port(item["port"])) for item in devices]
    elif isinstance(devices, dict):
        rows = [(name, check_port(port)) for name, port in devices.items()]
    else:
        raise ValueError("设备清单须为 id/port 列表或设备编号到端口的字典")
    if len(dict(rows)) != len(rows) or len({port for _, port in rows}) != len(rows):
        raise ValueError("设备编号和端口须一一对应")
    return dict(rows)


class CallbackServer(IECSHTTPServer):
    request_queue_size = 128
    daemon_threads = True


class CallbackHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, body):
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def authorized(self):
        token = self.server.owner.token
        return not token or hmac.compare_digest(
            self.headers.get("X-IECS-Token", "").encode(), token.encode()
        )

    def do_GET(self):
        if not self.authorized():
            return self.reply(403, {"success": False})
        if self.path != "/state":
            return self.reply(404, {"success": False})
        self.reply(200, self.server.owner.snapshot())

    def do_POST(self):
        if not self.authorized() or self.headers.get("Origin"):
            return self.reply(403, {"success": False})
        if (
            self.path not in ("/process", "/landBoxApply")
            or self.headers.get_content_type() != "application/json"
        ):
            return self.reply(404, {"success": False})
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 65536:
                raise ValueError("报文长度无效")
            body = json.loads(self.rfile.read(size))
            if self.path == "/landBoxApply":
                return self.reply(200, self.server.owner.landing(body))
            duplicate = self.server.owner.receive(body)
        except (ValueError, TypeError, KeyError, RecursionError) as exc:
            return self.reply(400, {"success": False, "message": str(exc)})
        self.reply(200, {"success": True, "duplicate": duplicate})


class OrderDispatcher:
    callback_handler = CallbackHandler

    def __init__(
        self,
        devices,
        manifest=None,
        *,
        callback_port=0,
        gateway_port=None,
        token="",
        workers=DEFAULT_WORKERS,
        timeout=120.0,
        run_id=None,
    ):
        self.ports = port_map(devices)
        self.registry = devices.get("registry_devices", {}) if isinstance(devices, dict) else {}
        aiv_only = isinstance(devices, dict) and devices.get("aiv_only")
        if not 1 <= workers <= sum((AIV_GROUPS if aiv_only else GROUPS).values()) or not 0 < timeout <= 3600:
            raise ValueError("并发数或工步超时无效")
        self.run_id = run_id or uuid4().hex
        staging = devices.get("staging_stops", ()) if gateway_port and isinstance(devices, dict) else ()
        self.coordinated = bool(gateway_port and isinstance(devices, dict) and devices.get('scene_routes'))
        if aiv_only and manifest is None:
            raise ValueError("全 AIV 模式需要提供场内任务清单")
        self.auto_assign = self.coordinated and manifest is None
        if self.auto_assign:
            manifest = mixed_manifest(self.registry)
        orders = batch_orders(self.ports, manifest, staging, self.run_id)
        if aiv_only and any(job["flow"] not in AIV_FLOWS for job in orders):
            raise ValueError("全 AIV 模式仅允许卸船、装船和场内转栈")
        self.orders = orders
        self.stats = {key: dict(commands=0, accepted=0, completed=0, confirmed=0) for key in self.ports}
        self.gateway_port = gateway_port
        self.token, self.workers, self.timeout = token, workers, timeout
        self.cv = threading.Condition()
        self.commands = {}
        self.quarantine = set()
        self.halt = threading.Event()
        self.done = threading.Event()
        self.status = "ready"
        self.error = ""
        self.max_active = 0
        self.registered = False
        self.revision = 0
        self.navigation = {}
        self.travel_times = {}
        self.return_timings = {}
        self.staged_times = {}
        self.traffic_conflicts = {}
        self.scene_routes = False
        self.truck_clearances = False
        self.layout_pending = bool(gateway_port)
        self.layout_scene_status = None
        self.layout_ready_after_s = None
        self.thread = None
        self.server = CallbackServer(("127.0.0.1", callback_port), self.callback_handler)
        self.server.owner = self
        self.callback_port = self.server.server_port
        self.listener = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        self.listener.start()

    def start(self):
        with self.cv:
            if self.status != "ready":
                raise ValueError("同一批次只能启动一次")
            if self.gateway_port:
                request(
                    self.gateway_port,
                    "/jobs/register",
                    dict(
                        run_id=self.run_id,
                        callbackHost="127.0.0.1",
                        callbackPort=self.callback_port,
                        job_batch=self.snapshot(),
                    ),
                    self.token,
                )
                self.registered = True
            self.status = "running"
            self.thread = threading.Thread(target=self._run, name="IECS76-orders", daemon=True)
            self.thread.start()
        return self

    def snapshot(self):
        with self.cv:
            counts = {
                key: sum(o["status"] == key for o in self.orders)
                for key in ("completed", "failed", "running", "queued", "cancelled")
            }
            return dict(
                run_id=self.run_id,
                status=self.status,
                total=len(self.orders),
                **counts,
                peak_concurrent=self.max_active,
                error=self.error,
                layout_pending=self.layout_pending,
                coordinated=self.coordinated,
                auto_assign=self.auto_assign,
                layout_ready_after_s=self.layout_ready_after_s,
                scene_status=deepcopy(self.layout_scene_status),
                callback_url=f"http://127.0.0.1:{self.callback_port}/process",
                devices=deepcopy(self.stats),
                orders=deepcopy(self.orders),
            )

    def _match(self, body):
        if not isinstance(body, dict) or (
            self.gateway_port and body.get("runId", self.run_id) != self.run_id
        ):
            raise ValueError("回执批次不匹配")
        key = body.get("taskId") or body.get("commandId")
        cmd = self.commands.get(key)
        if not cmd:
            raise ValueError("工步编号不存在")
        issued = cmd[0]
        if body.get("machNo") != issued["machNo"] or body.get("machType") != issued["machType"]:
            raise ValueError("设备编号或类型不匹配")
        for k in ("commandId", "orderId", "tosTaskId", "container", "operation", "flow"):
            if k in body and body[k] != issued[k]:
                raise ValueError(f"回执 {k} 与派单不符")
        if "soiId" in body and str(body["soiId"]) != issued["tosTaskId"]:
            raise ValueError("回执 TOS 任务号与派单不符")
        return cmd

    def landing(self, body):
        with self.cv:
            if isinstance(body, dict) and not ("taskId" in body or "commandId" in body):
                possible = [
                    issued["taskId"]
                    for issued, step, _ in self.commands.values()
                    if step["status"] == "accepted"
                    and issued["machNo"] == body.get("machNo")
                    and issued["machType"] == "QC"
                    and issued["flow"] == "unload"
                    and issued["container"] == body.get("cntrNo")
                    and issued["target"] == body.get("vehicleNo")
                ]
                if len(possible) != 1:
                    raise ValueError("无法唯一匹配正在执行的卸船任务")
                body = dict(body, taskId=possible[0])
            issued, step, notices = self._match(body)
            if (
                body.get("pid") != 173
                or issued["machType"] != "QC"
                or issued["flow"] != "unload"
                or issued["operation"] != "pick"
                or 115 not in notices
                or body.get("cntrNo") != issued["container"]
                or body.get("vehicleNo") != issued["target"]
                or ("laneNum" in body and str(body["laneNum"]) != issued["taskList"][0]["soaWorklane"])
                or self.halt.is_set()
                or step["status"] not in ("accepted", "completed")
            ):
                raise ValueError("落箱申请的工步、箱号、承载车或受理状态不匹配")
            if 173 not in notices:
                notices[173] = dict(body)
                step["callbacks"].append(173)
                step["reports"].append(dict(report_fields(body), cntrReleaseFlag="1"))
                self.revision += 1
            return {"success": True, "cntrReleaseFlag": "1"}

    def receive(self, body):
        with self.cv:
            issued, step, notices = self._match(body)
            _, _, ack, terminal, _ = WIRE[step["device"][:3]]
            pid = body.get("pid")
            if pid not in (ack, terminal):
                raise ValueError("回执 PID 与工步不符")
            notice_key = pid
            if pid == terminal:
                if ack not in notices:
                    raise ValueError("该任务尚无接单回执")
                status = str(body.get("taskStatus"))
                if pid == 417:
                    arrival = "7" if issued["operation"] == "transport" else "6"
                    if status not in (arrival, "8") or (status == "8" and (417, arrival) not in notices):
                        raise ValueError("AIV 到位或完工状态与派单顺序不一致")
                    notice_key = (417, status)
                elif status != "3":
                    raise ValueError("吊机尚未完成此工步")
                if (
                    pid in (116, 213)
                    and (body.get("soiCntrno") or body.get("cntrNo")) != issued["container"]
                ):
                    raise ValueError("吊机实际回报箱号与派单不一致")
                if pid == 116 and "lanNum" in body and str(body["lanNum"]) != issued["taskList"][0]["soaWorklane"]:
                    raise ValueError("岸桥实际作业车道与派单不符")
                if (
                    pid == 213
                    and body.get("realOisYlocation")
                    != issued["source" if issued["operation"] == "pick" else "target"]
                ):
                    raise ValueError("场桥实际箱位与派单不符")
                if pid == 116 and issued["flow"] == "unload" and 173 not in notices:
                    raise ValueError("卸船尚未获落箱许可")
            elif str(body.get("operationStatus")) != "2":
                raise ValueError("设备未确认接受该工步")
            if pid == 413 and str(body.get("receiptStage")) != "1":
                raise ValueError("AIV 接单回执阶段不匹配")
            if not isinstance(body.get("curTime"), str) or not body["curTime"].strip():
                raise ValueError("回报缺少时间戳")
            if notice_key in notices:
                return True
            if step["status"] not in ("sent", "accepted"):
                raise ValueError("工步未开放回执")
            notices[notice_key] = dict(body)
            if pid == ack:
                self.stats[step["device"]]["accepted"] += 1
                step["status"] = "accepted"
            step["callbacks"].append(pid)
            step["reports"].append(report_fields(body))
            self.revision += 1
            self.cv.notify_all()
            return False

    def _send(self, device, packet):
        for attempt in range(3):
            try:
                reply = request(self.ports[device], "/process", packet, self.token)
                if reply.get("success") is not True and reply.get("accepted") is not True:
                    raise ValueError("设备返回了无效的 HTTP 应答")
                return
            except (OSError, HTTPException, HTTPError) as exc:
                if (
                    (isinstance(exc, HTTPError) and exc.status < 500)
                    or attempt == 2
                    or self.halt.wait(0.05 * (attempt + 1))
                ):
                    raise

    @staticmethod
    def _motion_signature(state):
        devices = tuple((row["id"], row.get("commandId"), round(row.get("progress", 0.), 4))
                        for row in state["devices"] if row.get("commandId"))
        gates = tuple(sorted((key, row["leg"], round(row["progress"], 4))
                             for key, row in state.get("gate_motions", {}).items()))
        return devices, gates

    def _wait_notice(self, notices, pid, deadline, *, device=None, task=None, on_clearance=None):
        last_progress, last_motion = 0., None
        last_reason = ""
        while True:
            with self.cv:
                remaining = deadline - time.monotonic()
                interval = min(5., max(0., remaining)) if device else max(0., remaining)
                self.cv.wait_for(lambda: pid in notices or self.halt.is_set()
                                 or (on_clearance is not None and "cleared" in notices), interval)
                if self.halt.is_set():
                    raise RuntimeError("批次已停止")
                if pid in notices:
                    return notices[pid]
                if on_clearance is not None and "cleared" in notices and time.monotonic() < deadline:
                    on_clearance()
                    on_clearance = None
                    continue
            now = time.monotonic()
            if device and now >= deadline - 15.:
                try:
                    state = request(self.gateway_port, "/state", token=self.token)
                    row = next((r for r in state["devices"] if r["id"] == device and r.get("commandId") == task), None)
                except (OSError, HTTPException, HTTPError):
                    row = None
                if row and row.get("online") and row["status"] != "fault":
                    progress = row.get("progress", 0.)
                    motion = self._motion_signature(state)
                    last_reason = state.get("traffic_wait", {}).get(device, "")
                    if (state["status"] == "paused" or progress > last_progress
                            or (last_reason and last_motion is not None and motion != last_motion)):
                        deadline = max(deadline, now + self.timeout)
                    last_progress, last_motion = max(last_progress, progress), motion
            if now >= deadline:
                detail = f"（{last_reason}，已走 {last_progress:.0%}）" if last_reason else ""
                raise TimeoutError(f"等待设备 PID {pid} 超时{detail}")

    def _select_return_lane(self, step):
        """Assign a surveyed return path while holding the dispatch condition."""
        options = self.return_timings.get(step["command_id"])
        if not options:
            return "direct"
        # Keep simultaneous releases on different lanes. One queued truck
        # costs roughly a five-second headway at the approach turn.
        load = {name: 0 for name in options}
        for order in self.orders:
            other = order["steps"][-1]
            name = other.get("return_lane")
            if name in load and other["status"] in ("sent", "accepted"):
                load[name] += 1
        lane = min(options, key=lambda name: options[name] + 5. * load[name])
        step["return_lane"] = lane
        return lane

    def _execute_step(self, job, step, index, *, on_clearance=None):
        key = step["command_id"]
        packet = translate(task_packet(job, step, index, self.run_id, key, self.callback_port), self.registry)
        if packet["target"] in self.registry:
            packet["target"] = wire_name(self.registry[packet["target"]])
        paths = self.navigation.get(key, {})
        route = paths.get("staged") if job.get("stage_departure") == "released" else None
        route = route or paths.get("direct")
        device = step["device"]
        _, issue, ack, terminal, confirm = WIRE[device[:3]]
        duration = self.travel_times.get(key, 0.)
        if step["operation"] == "approach" and job.get("stage_departure") == "released":
            duration = self.staged_times.get(key, duration)
        notices = {}
        with self.cv:
            if step["operation"] == "return" and key in self.return_timings:
                lane = self._select_return_lane(step)
                route = paths[lane]
                duration = self.return_timings[key][lane]
            if route:
                packet["taskList"][0].update(roadPlanning=route, taskEnd=route[-1]["coordinate"])
            job["phase"] = f"{packet['machNo']} {PHASE_LABELS[step['operation']]}"
            step.update(
                machNo=packet["machNo"], machType=packet["machType"], status="sent",
                pid=issue,
                callbacks=[],
                reports=[],
                confirmations=[],
                started_at=time.time(),
            )
            if key in self.travel_times:
                step["route_duration_s"] = round(duration, 2)
            self.commands[key] = packet, step, notices
            self.stats[device]["commands"] += 1
            self.revision += 1
        wire_keys = ("pid", "machNo", "machType", "curTime", "resultHost", "resultPort", "taskList")
        self._send(device, {k: packet[k] for k in wire_keys})
        deadline = time.monotonic() + self.timeout + duration
        wait_for = (
            (ack, terminal)
            if terminal != 417
            else (ack, (417, "7" if step["operation"] == "transport" else "6"), (417, "8"))
        )
        for pid in wait_for:
            if pid == ack:
                received = self._wait_notice(notices, pid, time.monotonic() + self.timeout)
            elif self.scene_routes and key in self.travel_times:
                received = self._wait_notice(notices, pid, max(deadline, time.monotonic() + self.timeout),
                                             device=device, task=key, on_clearance=on_clearance)
            else:
                received = self._wait_notice(notices, pid, deadline)
            receipt = {
                k: packet[k]
                for k in ("machNo", "machType", "taskId", "tosTaskId", "resultHost", "resultPort")
            }
            receipt.update(
                pid=confirm,
                receiptType=int(pid != ack),
                updateStatus=1,
                curTime=str(time.time_ns() // 1_000_000),
                reportTime=received["curTime"],
                taskStatus=received.get("taskStatus", "0"),
            )
            self._send(device, receipt)
            with self.cv:
                step["confirmations"].append(confirm)
        with self.cv:
            step.update(status="completed", completed_at=time.time())
            self.stats[device]["completed"] += 1
            self.stats[device]["confirmed"] += 1
            self.revision += 1
            if step["operation"] == "pick":
                job["location"] = job.get("vehicle") or job["external_vehicle"]
            elif step["operation"] == "place":
                job["location"] = step["target"]

    @staticmethod
    def _gate(job, event, state):
        job["external_status"] = state
        job["external_events"].append(
            dict(
                event=event,
                vehicle=job["external_vehicle"],
                time=time.time(),
                source="local_gate_simulation",
            )
        )

    def _drive_external(self, job, leg):
        if not self.scene_routes:
            return
        motion = request(self.gateway_port, "/jobs/gate",
                         dict(run_id=self.run_id, order_id=job["id"], leg=leg), self.token)
        with self.cv:
            job.setdefault("gate_route_seconds", {})[leg] = round(motion["duration_s"], 2)
        deadline = time.monotonic() + motion["duration_s"] + self.timeout
        last_motion = None
        while not motion["done"]:
            if self.halt.wait(.4):
                raise RuntimeError("批次已停止")
            state = request(self.gateway_port, "/state", token=self.token)
            updated = state["gate_motions"][job["id"]]
            now = time.monotonic()
            signature = self._motion_signature(state)
            if (state["status"] == "paused" or updated["progress"] > motion["progress"]
                    or (job["external_vehicle"] in state.get("traffic_wait", {})
                        and last_motion is not None and signature != last_motion)):
                deadline = max(deadline, now + self.timeout)
            if not updated["done"] and now >= deadline:
                wait = state.get("traffic_wait", {}).get(job["external_vehicle"])
                detail = f"（{wait}，已走 {updated['progress']:.0%}）" if wait else ""
                raise TimeoutError("等待外车到达超时" + detail)
            motion, last_motion = updated, signature

    def _depart(self, job):
        with self.cv:
            if self.halt.is_set():
                raise RuntimeError("批次已停止")
            job["departure_started_at"] = time.time()
            if "external_vehicle" in job:
                job.update(phase="外集卡驶向东南出口", external_status="exiting")
            self.revision += 1
        if "external_vehicle" in job:
            self._drive_external(job, "exit")
            with self.cv:
                self._gate(job, "gate_exit", "exited")
        else:
            self._execute_step(job, job["steps"][-1], len(job["steps"]))
        with self.cv:
            if job["location"] == job["target_device"]:
                job["phase"] = f'{job["target_device"]} 落箱交接'
            self.revision += 1

    def _execute(self, job, departures):
        departure = None

        def release_truck():
            # Invoked once under the condition lock after the crane's receipt
            # was confirmed. The crane still owns the box and its target slot.
            nonlocal departure
            job.update(location=job["target_device"], truck_cleared_at=time.time())
            departure = departures.submit(self._depart, job)
            self.revision += 1

        try:
            if "external_vehicle" in job:
                with self.cv:
                    job["phase"] = "外集卡从东南闸口进场"
                    self._gate(job, "gate_entry", "entering")
                    self.revision += 1
                self._drive_external(job, "entry")
                with self.cv:
                    self._gate(job, "yard_arrival", "at_yard")
            try:
                for idx, step in enumerate(job["steps"], 1):
                    if self.halt.is_set():
                        raise RuntimeError("批次已停止")
                    if step["status"] == "skipped":
                        continue
                    if step["operation"] == "return":
                        break  # _depart owns both the serial and overlapped return.
                    if step["operation"] == "approach" and job.get("stage_departure") == "staging":
                        self._release_staged_job(job)
                    self._execute_step(job, step, idx, on_clearance=(
                        release_truck if self.truck_clearances and step["operation"] == "place" else None))
            finally:
                # Even on a crane fault, finish handling the already-issued
                # vehicle command before releasing or quarantining resources.
                if departure is not None:
                    departure.result()
            if departure is None:
                self._depart(job)
            with self.cv:
                job.update(status="completed", phase="已完成", location=job["target"])
        except Exception as exc:
            with self.cv:
                job.update(
                    status="cancelled" if self.halt.is_set() else "failed",
                    phase="已中止",
                    error=str(exc),
                )
                for step in job["steps"]:
                    if step["status"] in ("sent", "accepted"):
                        step["status"] = "failed"
                # The active crane or its occupied truck/slot may physically hold the box.
                self.quarantine.update(self._resources(job))
        finally:
            with self.cv:
                self.revision += 1
                self.cv.notify_all()

    def _release_staged_job(self, job):
        with self.cv:
            job.update(phase="路口候车 · 等待设备和交接位放行", staging_wait=True)
            self.revision += 1
            wanted = self._resources(job, remaining=True, after_staging=True)
            while not self.halt.is_set():
                if wanted & self.quarantine:
                    raise RuntimeError("交接设备或箱位已隔离，候车任务中止")
                busy = set().union(*(self._resources(other, remaining=True) for other in self.orders
                    if other is not job and other["status"] == "running"))
                if not wanted & busy:
                    job.update(stage_departure="released", staging_wait=False)
                    self.revision += 1
                    return
                self.cv.wait(.2)
            raise RuntimeError("批次已停止")

    def _resources(self, job, *, remaining=False, after_staging=False):
        if remaining and self.scene_routes:
            carrier = job.get("vehicle") or job["external_vehicle"]
            stage = job.get("stage_departure")
            resources = {carrier}
            if stage in ("staging", "released") and any(
                    step["operation"] == "approach" and step["status"] != "completed" for step in job["steps"]):
                resources.add(job["stage_slot"])
            if stage == "staging" and not after_staging:
                return resources
            work = [step for step in job["steps"] if step["status"] != "completed"
                    and step["operation"] in ("pick", "place")]
            return resources | {resource for step in work for resource in
                               (step["device"], step["source"] if step["operation"] == "pick" else step["target"])}
        resources = set(job["devices"].values()) | {job["source"], job["target"]}
        if job.get("external_vehicle"):
            resources.add("external_gate_corridor")
        return resources

    def _publish(self, path):
        if self.registered:
            body = dict(run_id=self.run_id, job_batch=self.snapshot())
            for attempt in range(3):
                try:
                    request(self.gateway_port, path, body, self.token)
                    return
                except (OSError, HTTPException, HTTPError):
                    if attempt == 2:
                        raise
                    time.sleep(0.06 * (attempt + 1))

    def _wait_layout(self):
        if not self.registered:
            return
        endpoint = "/jobs/layout"
        deadline = time.monotonic() + 300.
        while not self.halt.is_set():
            try:
                state = request(self.gateway_port, endpoint, token=self.token)
            except HTTPError as exc:
                if endpoint == "/jobs/layout" and exc.status == 404:
                    endpoint = "/state"
                    continue
                raise
            except (OSError, HTTPException) as exc:
                raise RuntimeError(f"读取工作台网关状态失败：{exc}") from exc
            self.scene_routes = state.get("scene_routes", False)
            if not self.scene_routes:
                with self.cv:
                    self.layout_pending = False
                return
            layout = state["job_layout"]
            with self.cv:
                self.layout_pending = layout["status"] == "preparing"
                self.layout_ready_after_s = layout.get('ready_after_s')
                self.layout_scene_status = state.get('scene_status')
            if layout.get("run_id") != self.run_id:
                raise RuntimeError("工作台的路线计划与本批次不匹配")
            if layout["status"] == "ready":
                self.truck_clearances = layout.get("truck_clearances") is True
                self.navigation = layout.get("navigation", {})
                self.registry = state.get("registry_devices", self.registry)
                if self.registry:
                    translate({}, self.registry, incoming=True)
                    for name, stats in self.stats.items():
                        stats['machNo'] = wire_name(self.registry[name])
                self.travel_times = layout.get("timings", {})
                self.return_timings = layout.get("return_timings", {})
                self.staged_times = layout.get("staged_timings", {})
                for job in self.orders:
                    if self.coordinated:
                        job['carrier_type'] = (vehicle_kind(self.registry.get(job.get('vehicle'), {}))
                                               if job.get('vehicle') else 'OTK')
                    if lane := layout.get("quay_lanes", {}).get(job["id"]):
                        job["quay_lane"] = lane
                    if job.get("stage_slot"):
                        stage = job["steps"][0]
                        stage_key = stage["command_id"]
                        if stage_key not in self.travel_times:
                            stage["status"] = "skipped"
                        elif stand := layout.get("stage_assignments", {}).get(stage_key):
                            stage.update(target=stand, target_device=stand)
                            job["stage_slot"] = stand
                self.traffic_conflicts = {key: set(conflicts)
                    for key, conflicts in layout.get("traffic_conflicts", {}).items()}
                return
            if layout["status"] == "failed":
                raise RuntimeError(layout["error"])
            if time.monotonic() >= deadline:
                raise TimeoutError("等待工作台标定行车路线超时；" +
                                   layout_message(state.get('scene_status'), 300.))
            self.halt.wait(.3)

    def _poll_clearances(self):
        # One small read per batch, only while at least one crane is lifting.
        # Older gateways and missing approvals keep the serial handoff.
        with self.cv:
            pending = {key: notices for key, (_, step, notices) in self.commands.items()
                       if step["operation"] == "place" and step["status"] == "accepted"
                       and "cleared" not in notices and WIRE[step["device"][:3]][3] not in notices}
        if not pending or self.halt.is_set():
            return
        try:
            state = request(self.gateway_port, "/jobs/clearances", token=self.token)
        except (OSError, HTTPException, HTTPError, ValueError):
            return
        if state.get("run_id") != self.run_id or not isinstance(state.get("cleared_trucks"), list):
            return
        cleared = pending.keys() & {key for key in state["cleared_trucks"] if isinstance(key, str)}
        if not cleared:
            return
        with self.cv:
            for key in cleared:
                pending[key]["cleared"] = True
            self.cv.notify_all()

    def _run(self):
        try:
            self._wait_layout()
            # A full set of crane workers may all be awaiting return receipts.
            # Separate capacity prevents those workers from blocking the exits.
            with (ThreadPoolExecutor(max_workers=self.workers) as departures,
                  ThreadPoolExecutor(max_workers=self.workers) as pool):
                last, revision, next_poll = 0.0, -1, 0.
                while True:
                    with self.cv:
                        active = [job for job in self.orders if job["status"] == "running"]
                        active_ids = {job["id"] for job in active}
                        failed_ids = {job["id"] for job in self.orders
                                      if job["status"] == "failed" and "started_at" in job}
                        busy = set().union(*(self._resources(j, remaining=True) for j in active))
                        staged_work = set().union(*(self._resources(j, remaining=True, after_staging=True)
                            for j in active if j.get("staging_wait")))
                        queue = (dispatch_queue(self.orders, self.registry, self.travel_times, busy | staged_work)
                                 if self.auto_assign else self.orders)
                        for job in queue:
                            if job["status"] != "queued":
                                continue
                            required = self._resources(job, remaining=True)
                            traffic = self.traffic_conflicts.get(job["id"], set())
                            direct = not (required & (busy | staged_work) or traffic & active_ids)
                            stage_step = job["steps"][0] if job.get("stage_slot") else None
                            stage_resources = {job.get("vehicle"), job.get("stage_slot")}
                            can_stage = (not direct and stage_step and stage_step["status"] != "skipped"
                                and self.scene_routes and not stage_resources & busy and not traffic & active_ids)
                            if self.halt.is_set():
                                job.update(status="cancelled", phase="尚未下发")
                            elif required & self.quarantine or traffic & failed_ids:
                                job.update(
                                    status="failed",
                                    phase="资源已隔离",
                                    error="前序作业失败，设备或箱位仍待确认",
                                )
                            elif len(active) < self.workers and (direct or can_stage):
                                job.update(status="running", started_at=time.time())
                                job.pop("wait_reason", None)
                                if can_stage:
                                    job["stage_departure"] = "staging"
                                    busy.update(stage_resources)
                                else:
                                    if stage_step:
                                        stage_step["status"] = "skipped"
                                    busy.update(required)
                                active.append(job)
                                active_ids.add(job["id"])
                                pool.submit(self._execute, job, departures)
                                self.revision += 1
                            else:
                                overlaps = required & (busy | staged_work)
                                devices = sorted(overlaps & set(job["devices"].values()))
                                if (direct or can_stage) and len(active) >= self.workers:
                                    reason = f"等待派单，{self.workers} 个并发作业席位均已占用"
                                elif devices:
                                    reason = "等待 " + "、".join(devices) + " 设备"
                                elif overlaps:
                                    reason = "等待交接箱位放行"
                                elif traffic & active_ids:
                                    reason = "等待道路区段放行"
                                else:
                                    reason = "等待设备和候车位放行"
                                if job.get("wait_reason") != reason:
                                    job["wait_reason"] = reason
                                    self.revision += 1
                        self.max_active = max(self.max_active, len(active))
                        if not active:
                            break
                        current = self.revision
                    if self.truck_clearances and time.monotonic() >= next_poll:
                        self._poll_clearances()
                        next_poll = time.monotonic() + .1
                    if time.monotonic() - last >= 0.4 and current != revision:
                        try:
                            self._publish("/jobs/progress")
                        except (OSError, HTTPException, HTTPError):
                            self.halt.set()
                            with self.cv:
                                self.cv.notify_all()
                            raise
                        revision, last = current, time.monotonic()
                    with self.cv:
                        self.cv.wait(0.05)
            with self.cv:
                self.status = (
                    "cancelled"
                    if self.halt.is_set()
                    else "failed"
                    if any(j["status"] == "failed" for j in self.orders)
                    else "completed"
                )
        except Exception as exc:
            with self.cv:
                self.status, self.error = "failed", str(exc)
                for job in self.orders:
                    if job["status"] == "queued":
                        job.update(status="failed", phase="尚未派发", error=self.error)
                self.halt.set()
                self.cv.notify_all()
        finally:
            try:
                self._publish("/jobs/finish")
            except (OSError, HTTPException, HTTPError) as exc:
                with self.cv:
                    failure = f"终态未提交至网关：{exc}"
                    self.error = f"{self.error}；{failure}" if self.error else failure
                    self.status = "failed"
            self.done.set()

    def wait(self, timeout=None):
        return self.done.wait(timeout)

    def close(self):
        self.halt.set()
        with self.cv:
            self.cv.notify_all()
        if self.thread:
            self.thread.join()
        self.server.shutdown()
        self.server.server_close()
        self.listener.join()


def write_report(state, path=None):
    path = path or Path(__file__).resolve().parents[1] / "outputs" / "iecs" / "edge_jobs" / (
        state["run_id"] + ".json"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gateway", help="本机业务网关的 HTTP 源地址")
    parser.add_argument("--devices", type=Path, help="显式设备编号/端口清单 JSON")
    parser.add_argument("--manifest", type=Path, help="作业清单 JSON")
    parser.add_argument("--callback", help="本机回调 HTTP 源地址，省略则自动选空闲端口")
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    parser.add_argument("--step-timeout", type=float, default=120.0)
    parser.add_argument("--report", type=Path, help="写入完整逐单、逐设备回执报告 JSON")
    parser.add_argument("--print-manifest", action="store_true")
    args = parser.parse_args()
    if args.print_manifest:
        print(json.dumps(default_manifest(), ensure_ascii=False, indent=2))
        return
    token = os.getenv("SMARTPORT_IECS_TOKEN", "")
    gateway = loopback_port(args.gateway) if args.gateway else None
    if args.devices:
        devices = json.loads(args.devices.read_text(encoding="utf-8-sig"))
    else:
        gateway = gateway or int(os.getenv("SMARTPORT_IECS_YARD_PORT", "48672"))
        devices = request(gateway, "/state", token=token)
    jobs = json.loads(args.manifest.read_text(encoding="utf-8-sig")) if args.manifest else None
    dispatch = OrderDispatcher(
        devices,
        jobs,
        gateway_port=gateway,
        callback_port=loopback_port(args.callback) if args.callback else 0,
        token=token,
        workers=args.workers,
        timeout=args.step_timeout,
    )
    first_motion_s = None
    first_aiv_motion_s = first_aiv = None
    cold_first_aiv_s = None
    next_activity = 0.
    try:
        dispatch.start()
        started = time.monotonic()
        while not dispatch.wait(1.0):
            state = dispatch.snapshot()
            if state['layout_pending']:
                print(layout_message(state.get('scene_status'), time.monotonic()-started), flush=True)
                continue
            print(
                f"{state['completed']}/{state['total']} 已完成，{state['running']} 在执行，{state['queued']} 待派单，{state['failed']} 失败",
                flush=True,
            )
            now = time.monotonic()
            if gateway and state['running'] and now >= next_activity:
                try:
                    activity = request(gateway, '/jobs/activity', token=token)
                    if activity.get('run_id') != dispatch.run_id:
                        continue
                    if first_motion_s is None and activity.get('first_motion_s') is not None:
                        first_motion_s = activity['first_motion_s']
                        print(f'本批次从登记到首辆集卡实际移动用时 {first_motion_s:.2f} 秒。', flush=True)
                    if first_aiv_motion_s is None and activity.get('first_aiv_motion_s') is not None:
                        first_aiv_motion_s, first_aiv = activity['first_aiv_motion_s'], activity['first_aiv']
                        cold_first_aiv_s = activity.get('cold_first_aiv_s')
                        if cold_first_aiv_s is not None:
                            print(f'从工作台开始绑定到首辆场内集卡移动，共 {cold_first_aiv_s:.2f} 秒。', flush=True)
                        print(f'场内集卡 {first_aiv} 在登记后 {first_aiv_motion_s:.2f} 秒开始移动。', flush=True)
                    detail = active_message(state, activity)
                except HTTPError as exc:
                    if exc.status == 404:
                        # Older workbenches do not publish the compact status.
                        next_activity = float('inf')
                        continue
                    detail = f'无法读取工作台状态：{exc}'
                except (OSError, HTTPException) as exc:
                    detail = f'无法读取网关或设备状态：{exc}'
                next_activity = now + (10. if first_aiv_motion_s is not None else 1.)
                if detail:
                    print(detail, flush=True)
    except KeyboardInterrupt:
        print("正在停止派单", flush=True)
    finally:
        dispatch.close()
    state = dispatch.snapshot()
    state['first_motion_s'] = first_motion_s
    state.update(first_aiv_motion_s=first_aiv_motion_s, first_aiv=first_aiv)
    if cold_first_aiv_s is not None:
        state['cold_first_aiv_s'] = cold_first_aiv_s
    path = write_report(state, args.report)
    print(f"联测报告 {path.resolve()}", flush=True)
    print(
        f"{state['status']}: {state['completed']}/{state['total']}；{sum(d['completed'] > 0 for d in state['devices'].values())} 台有完工回执",
        flush=True,
    )
    if state['error']:
        print(f"失败原因：{state['error']}", flush=True)
    if state["status"] != "completed":
        raise SystemExit(1)


if __name__ == "__main__":
    try:
        main()
    except (OSError, HTTPException, ValueError, HTTPError, KeyError) as exc:
        print(f"无法派单：{exc}。请登录 8011，在真实 IECS 调度中开启 76 台五类作业接入。", flush=True)
        raise SystemExit(1)
