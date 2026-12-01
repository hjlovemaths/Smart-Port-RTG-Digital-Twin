"""Archive and read time-aligned digital equipment telemetry by IECS order."""

import json
import math
import queue
import sqlite3
import threading
import time
from contextlib import closing


SAMPLE_PERIOD = .25
PART_SECONDS = 60
NEARBY_SECONDS = .75


def archive_path(project_root):
    return project_root / "outputs" / "iecs" / "order_evidence.sqlite3"


def telemetry_event_ids(project_root, windows):
    """Match one event window at a time against the indexed sampling clock."""
    path = archive_path(project_root)
    if not windows or not path.is_file():
        return set()
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=.5)) as db:
            available = set()
            for event_id, window in windows.items():
                start, end = window["start"], window["end"]
                if end - start <= SAMPLE_PERIOD:
                    start, end = end - NEARBY_SECONDS, end + NEARBY_SECONDS
                if db.execute("""
                    SELECT 1 FROM telemetry WHERE order_key=? AND clock BETWEEN ? AND ? LIMIT 1
                """, (window["key"], start, end)).fetchone():
                    available.add(event_id)
            return available
    except sqlite3.Error:
        # An unavailable archive must not prevent reading the order timeline.
        return set()


class OrderEvidenceRecorder:
    def __init__(self, project_root):
        self.path = archive_path(project_root)
        self.jobs = queue.Queue(maxsize=24)
        self.closed = threading.Event()
        self.sample_times = {}
        self.error = ""
        self.worker = threading.Thread(target=self._store, name="IECS telemetry archive", daemon=True)
        self.worker.start()

    def update(self, runtime):
        if self.error or self.closed.is_set():
            return
        now = time.monotonic()
        engine = runtime.engine
        samples = []
        active = set()
        for order in engine.orders.values():
            key = order["evidence_key"]
            previous = self.sample_times.get(key)
            if order["status"] != "completed":
                active.add(key)
            elif previous is None:
                continue
            signature = (order["status"], order["step"], order["step_name"], order["wait_reason"])
            if previous and signature == previous[1] and now - previous[0] < SAMPLE_PERIOD:
                continue
            sample = self._sample(runtime, order, previous)
            self.sample_times[key] = (now, signature, sample)
            samples.append((key, now, json.dumps(sample, ensure_ascii=False)))
        for key in self.sample_times.keys() - active:
            self.sample_times.pop(key)
        if samples:
            try:
                self.jobs.put_nowait(samples)
            except queue.Full:
                pass

    @staticmethod
    def _sample(runtime, order, previous):
        engine = runtime.engine
        vehicle = engine.vehicles.get(order["vehicle"])
        cargo = engine.containers.get(order["container"])
        result = {"sim_s": round(engine.time, 3), "phase": order["step_name"],
                  "wait_reason": order["wait_reason"] or None,
                  "cargo_location": cargo["location"] if cargo else None,
                  "cargo_owner": cargo["owner"] if cargo else None}
        if vehicle:
            position = [round(float(value), 3) for value in vehicle["position"]]
            details = {"id": vehicle["id"], "xyz_m": position, "heading_deg": round(vehicle["heading"], 1),
                       "status": vehicle["status"], "load": vehicle["load"], "speed_m_s": None}
            if previous and previous[2].get("vehicle"):
                old = previous[2]
                duration = result["sim_s"] - old["sim_s"]
                if duration > 0 and old["vehicle"]["id"] == details["id"]:
                    details["speed_m_s"] = round(math.dist(position, old["vehicle"]["xyz_m"]) / duration, 2)
            result["vehicle"] = details
        location = order["source"] if order["step"] == 1 else order["target"]
        device = location.get("equipment")
        sts = (runtime.port_sts.get(device) if order.get("port") else runtime.shared_sts)
        if engine.equipment.get(device or "STS_01") == order["id"] and sts:
            result["equipment"] = device or "STS_01"
            result["sts_axes"] = {axis: round(sts.state[axis], 3)
                                  for axis in ("gantry", "trolley", "hoist")}
        if engine.equipment.get(device or "RTG") == order["id"] and location["kind"] == "yard":
            rig = runtime.yard_drops.get((order["id"], order["step"] == 1)) or runtime.yard_drops.get(order["id"])
            motion = getattr(rig, "motion", None) or runtime.visual_rtg or rig
            if motion:
                result["equipment"] = device or "RTG"
                result["rtg_offsets"] = dict(zip(("gantry", "trolley", "hoist"),
                                                (round(x, 3) for x in motion.offset)))
        return result

    def _store(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self.path, timeout=5)) as db:
                db.execute("PRAGMA journal_mode=WAL")
                db.executescript("""
                    CREATE TABLE IF NOT EXISTS telemetry (order_key TEXT, clock REAL, payload TEXT);
                    CREATE INDEX IF NOT EXISTS telemetry_order_clock ON telemetry(order_key, clock);
                """)
                while not self.closed.is_set() or not self.jobs.empty():
                    try:
                        samples = self.jobs.get(timeout=.2)
                    except queue.Empty:
                        continue
                    with db:
                        db.executemany("INSERT INTO telemetry VALUES(?,?,?)", samples)
        except Exception as exc:
            self.error = str(exc)
            print("[IECS telemetry] Archive unavailable: " + self.error, flush=True)

    def close(self):
        self.closed.set()


def evidence_data(project_root, window, part=1):
    path = archive_path(project_root)
    if window is None or not path.is_file():
        return {"samples": [], "parts": 1}
    if type(part) is not int or part < 1:
        raise ValueError("无效的遥测分段")
    event_start, event_end = window["start"], window["end"]
    parts = max(1, math.ceil((event_end - event_start) / PART_SECONDS))
    if part > parts:
        raise ValueError("无效的遥测分段")
    start = event_start + (part - 1) * PART_SECONDS
    end = min(event_end, start + PART_SECONDS)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=.5)) as db:
        rows = db.execute("""
            SELECT payload FROM telemetry WHERE order_key=? AND clock BETWEEN ? AND ?
            ORDER BY clock LIMIT 301
        """, (window["key"], start, end)).fetchall()
        if not rows and event_end - event_start <= SAMPLE_PERIOD:
            rows = db.execute("""
                SELECT payload FROM telemetry WHERE order_key=? AND clock BETWEEN ? AND ?
                ORDER BY abs(clock-?) LIMIT 1
            """, (window["key"], event_end - NEARBY_SECONDS, event_end + NEARBY_SECONDS, event_end)).fetchall()
    return {"parts": parts, "samples": [json.loads(payload) for payload, in rows[:300]],
            "truncated": len(rows) > 300}
