"""Read the recorded history of one IECS order without touching the scene."""

import json
import re
import sqlite3
from contextlib import closing


DATABASES = {"simulation": "iecs.sqlite3", "external": "external.sqlite3"}
ORDER_ID = re.compile(r"IECS-[0-9]{5,12}", re.I)
EVENT_LIMIT = 240
FLOWS = {"unload": "卸船入场", "load": "堆场装船", "gate_in": "外车进场落箱",
         "gate_out": "外车提箱出场", "transfer": "场内转栈"}
PHASES = ("驶往源交接点", "取箱交接", "载箱运输", "目标交接", "离场或归位")
EVENT_LABELS = {
    "order_created": "建立订单", "order_prepared": "确认作业箱位", "target_confirmed": "确认目标箱位",
    "order_rejected": "订单未能准备", "assigned": "分配集卡", "gate_admitted": "集卡入场",
    "transfer_started": "开始交接", "transfer_completed": "交接完成", "step_completed": "完成阶段",
    "ship_demo_box_bound": "绑定演示船箱", "real_yard_box_bound": "绑定场箱",
    "order_completed": "订单完成", "wait_started": "开始等待", "wait_ended": "结束等待",
    "iecs_message": "IECS 报文", "iecs_fault": "联调暂停",
}


def normalize_order_id(order_id):
    if not isinstance(order_id, str) or not ORDER_ID.fullmatch(order_id.strip()):
        raise ValueError("请输入 IECS 订单号，例如 IECS-00001")
    return order_id.strip().upper()


def review_order(project_root, runtime, order_id, source="current", run_id=None, *, event_id=None,
                 include_telemetry_windows=False):
    order_id = normalize_order_id(order_id)
    live_source = "external" if runtime and runtime.external else "simulation"
    selected_source = live_source if source == "current" else source
    if selected_source not in DATABASES:
        raise ValueError("复盘来源应为模拟调度或真实 IECS 调度")
    if run_id is not None and (type(run_id) is not int or not 1 <= run_id < 2**63):
        raise ValueError("无效复盘批次")
    if runtime and live_source == selected_source:
        return _review(runtime.engine.db, order_id, selected_source, run_id, runtime.engine, event_id,
                       include_telemetry_windows)
    database = project_root / "outputs" / "iecs" / DATABASES[selected_source]
    if not database.is_file():
        raise ValueError("所选调度来源暂无已保存的 IECS 订单")
    try:
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.5)) as db:
            return _review(db, order_id, selected_source, run_id, None, event_id, include_telemetry_windows)
    except sqlite3.Error as exc:
        raise ValueError("无法读取 IECS 历史事件") from exc


def _review(db, order_id, source, run_id, engine, event_id, include_telemetry_windows):
    runs = db.execute("""
        SELECT id,time,payload FROM events
        WHERE kind='order_created' AND json_extract(payload,'$.order')=?
        ORDER BY id DESC LIMIT 21
    """, (order_id,)).fetchall()
    if not runs:
        raise ValueError(f"所选调度来源没有订单 {order_id} 的记录")
    if run_id is None:
        run_id = runs[0][0]
    chosen = next((row for row in runs if row[0] == run_id), None)
    if chosen is None:
        chosen = db.execute("""
            SELECT id,time,payload FROM events
            WHERE id=? AND kind='order_created' AND json_extract(payload,'$.order')=?
        """, (run_id, order_id)).fetchone()
        if chosen is None:
            raise ValueError(f"未找到订单 {order_id} 的这条历史记录")
    # Older databases lack a start marker. On the old engine the first
    # order after a restart was always IECS-00001, regardless of the flow.
    boundary, = db.execute("""
        SELECT MIN(id) FROM events WHERE id>? AND (
            kind IN ('reset','session_started') OR
            (kind='order_created' AND json_extract(payload,'$.order') IN (?, 'IECS-00001'))
        )
    """, (run_id, order_id)).fetchone()
    where = "id>=? AND (? IS NULL OR id<?) AND json_extract(payload,'$.order')=?"
    params = (run_id, boundary, boundary, order_id)
    created = json.loads(chosen[2])
    if event_id is not None:
        return _evidence_window(db, where, params, event_id, created)
    raw = db.execute(f"""
        SELECT id,time,kind,payload FROM events WHERE {where}
        ORDER BY id DESC LIMIT ?
    """, (*params, EVENT_LIMIT + 1)).fetchall()
    truncated = len(raw) > EVENT_LIMIT
    recorded = [(event_id, timestamp, kind, json.loads(payload))
                for event_id, timestamp, kind, payload in reversed(raw[:EVENT_LIMIT])]
    prepared = dict(created)
    if source == "external":
        prepared["target"] = None
    if truncated:
        relevant = db.execute(f"""
            SELECT kind,payload FROM events WHERE {where}
            AND kind IN ('order_prepared','target_confirmed','assigned','transfer_completed',
                         'order_rejected','order_completed')
            ORDER BY id
        """, params)
        summary_records = [(kind, json.loads(payload)) for kind, payload in relevant]
    else:
        summary_records = [(kind, payload) for _, _, kind, payload in recorded]
    vehicle = None
    completion = None
    last_location = None
    rejected = False
    for kind, data in summary_records:
        if kind == "order_prepared":
            prepared["source"] = data.get("source")
            if source == "simulation":
                prepared["target"] = data.get("target")
        elif kind == "target_confirmed":
            prepared["target"] = data.get("target")
        elif kind == "assigned":
            vehicle = data.get("vehicle")
        elif kind == "transfer_completed":
            last_location = data.get("location")
        elif kind == "order_completed":
            completion = data
        elif kind == "order_rejected":
            rejected = True
    live = engine.orders.get(order_id) if engine and boundary is None and run_id == runs[0][0] else None
    box = engine.containers.get(live["container"]) if live else None
    wait = engine.open_waits.get(order_id) if live else None
    queued_s = completion.get("queued_s") if completion else None
    if live and live["started_at"] is not None:
        queued_s = round(live["started_at"] - live["created_at"], 2)
    if live and live["started_at"] is None and live["status"] == "queued":
        queued_s = round(engine.time - live["created_at"], 2)
    events = [_event(event_id, t, kind, payload, chosen[1]) for event_id, t, kind, payload in recorded]
    events.sort(key=lambda event: (event["offset_s"], event["id"]))
    longest = max((event for event in events if event["kind"] == "wait_ended"),
                  key=lambda event: event["duration_s"] or 0, default=None)
    report = {
        "order_id": order_id, "source": source, "run_id": run_id, "current": live is not None,
        "evidence_recordable": bool(created.get("evidence_key")),
        "runs": [{"id": i, "recorded_at": json.loads(payload).get("recorded_at"),
                  "container": json.loads(payload).get("box")} for i, _, payload in runs[:20]],
        "flow": FLOWS.get(created.get("flow"), created.get("flow")),
        "container": live["container"] if live else created.get("box"),
        "from": live["source"]["id"] if live else prepared.get("source"),
        "to": live["target"]["id"] if live and source == "simulation" else prepared.get("target"),
        "location": box.get("location") if box else last_location,
        "vehicle": live["vehicle"] if live else vehicle or (completion or {}).get("vehicle"),
        "status": "completed" if completion else live["status"] if live else "rejected" if rejected else "unrecorded",
        "phase": live["step_name"] if live else None,
        "paused": bool(live and engine.paused),
        "elapsed_s": completion.get("elapsed_s") if completion else None,
        "queued_s": queued_s,
        "wait_s": round(live["wait_s"], 2) if live else completion.get("wait_s") if completion else None,
        "wait_reason": _text(live["wait_reason"]) if live else None,
        "current_wait_s": round(max(0., engine.time - wait["from_s"]), 2) if wait else None,
        "wait_details_recorded": any(kind in ("wait_started", "wait_ended") for _, _, kind, _ in recorded),
        "longest_recorded_wait": longest,
        "events": events,
        "truncated": truncated,
    }
    if include_telemetry_windows:
        key = created.get("evidence_key")
        report["_telemetry_windows"] = {
            event_id: _telemetry_window(db, where, params, event_id, kind, payload, key)
            for event_id, _, kind, payload in recorded if key and payload.get("evidence_clock") is not None
        }
    return report


def _evidence_window(db, where, params, event_id, created):
    row = db.execute(f"SELECT kind,payload FROM events WHERE {where} AND id=?",
                     (*params, event_id)).fetchone()
    if row is None:
        raise ValueError("这个事件不属于所选订单批次")
    kind, raw = row
    return _telemetry_window(db, where, params, event_id, kind, json.loads(raw), created.get("evidence_key"))


def _telemetry_window(db, where, params, event_id, kind, data, key):
    end = data.get("evidence_clock")
    if not key or end is None:
        return None
    start = end
    match = {
        "wait_ended": ("wait_started", "wait_started"),
        "step_completed": ("step_completed", "assigned"),
        "transfer_completed": ("transfer_started", "transfer_started"),
    }.get(kind)
    if match:
        anchor = db.execute(f"""
            SELECT payload FROM events WHERE {where} AND id<? AND kind IN (?,?)
            ORDER BY id DESC LIMIT 1
        """, (*params, event_id, *match)).fetchone()
        if anchor:
            start_data = json.loads(anchor[0])
            if start_data.get("evidence_clock") is not None:
                start = start_data["evidence_clock"]
    return {"key": key, "start": start, "end": end}


def _text(value):
    return str(value or "")[:240].replace("Collision wait:", "等待前方车辆")


def _event(event_id, timestamp, kind, data, created_at):
    value = {
        "order_created": ("flow", "box"), "assigned": ("vehicle",), "gate_admitted": ("vehicle",),
        "order_prepared": ("source", "target"), "target_confirmed": ("target",),
        "transfer_started": ("equipment",), "transfer_completed": ("equipment", "location"),
        "ship_demo_box_bound": ("source",), "real_yard_box_bound": ("source",),
        "wait_started": ("phase", "reason"), "wait_ended": ("phase", "reason"),
        "order_rejected": ("error",), "iecs_fault": ("error",),
        "iecs_message": ("direction", "pid", "message"),
    }.get(kind, ())
    detail = " · ".join(_text(data[key]) for key in value if data.get(key) not in (None, ""))
    step = data.get("step")
    if kind == "step_completed" and type(step) is int and 0 <= step < len(PHASES):
        detail = _text(data.get("phase")) or PHASES[step]
    if kind == "order_created" and data.get("flow") in FLOWS:
        detail = " · ".join(filter(None, [FLOWS[data["flow"]], _text(data.get("box"))]))
    if kind in ("wait_started", "wait_ended"):
        timestamp = data.get("from_s" if kind == "wait_started" else "until_s", timestamp)
    return {"id": event_id, "kind": kind, "label": EVENT_LABELS.get(kind, kind),
            "offset_s": round(max(0., timestamp - created_at), 2), "detail": detail,
            "duration_s": data.get("duration_s"), "reason": _text(data.get("reason")) or None}
