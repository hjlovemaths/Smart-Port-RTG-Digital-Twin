import json
import sqlite3
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services"))
sys.path.insert(0, str(ROOT / "omniverse/scripts"))
from iecs_core import IECS
import iecs_core
from iecs_order_review import review_order
from iecs_order_evidence import OrderEvidenceRecorder, archive_path, evidence_data, telemetry_event_ids


def test_waits_and_handoffs_from_running_and_completed_order(tmp_path):
    engine = IECS()
    runtime = SimpleNamespace(engine=engine, external=None)
    order_id = engine.submit("unload", container_id="BOX-A")
    engine.step_gate = lambda order: "等待岸桥回执" if engine.time <= 1 else ""
    engine.tick(0.25)
    engine.tick(0.25)
    engine.control("pause")
    engine.tick(60)
    waiting = review_order(tmp_path, runtime, order_id.lower())
    assert waiting["paused"] and waiting["status"] == "queued"
    assert waiting["current_wait_s"] == 0.5 and waiting["wait_reason"] == "等待岸桥回执"
    assert [event["kind"] for event in waiting["events"]] == ["order_created", "wait_started"]
    engine.control("resume")
    engine.quay_clearance = lambda *_: "障碍物" if engine.time <= 2 else None
    for _ in range(10000):
        engine.tick(0.25)
        if engine.orders[order_id]["status"] == "completed":
            break
    report = review_order(tmp_path, runtime, order_id)
    assert report["status"] == "completed" and report["container"] == "BOX-A"
    assert report["vehicle"] and report["from"] and report["to"]
    assert report["queued_s"] == 1 and report["wait_s"] == 1
    assert report["longest_recorded_wait"]["duration_s"] == 1
    waits = [row for row in report["events"] if row["kind"] == "wait_ended"]
    assert [row["reason"] for row in waits] == ["等待岸桥回执", "岸桥通道受阻，等待可用引桥（障碍物）"]
    assert [row["duration_s"] for row in waits] == [1, 1]
    assert sum(row["kind"] == "transfer_completed" for row in report["events"]) == 2
    engine.close()


def test_same_order_number_across_reset_and_restart_remains_separate(tmp_path):
    folder = tmp_path / "outputs/iecs"
    folder.mkdir(parents=True)
    db_path = folder / "iecs.sqlite3"
    engine = IECS(db_path)
    order_id = engine.submit("unload", container_id="OLD")
    first = review_order(tmp_path, SimpleNamespace(engine=engine, external=None), order_id)
    engine.control("reset")
    assert engine.submit("load", container_id="RESET") == order_id
    engine.tick(0.25)
    engine.close()
    latest = IECS(db_path)
    assert latest.submit("gate_in", container_id="NEW") == order_id
    latest.close()
    last_report = review_order(tmp_path, None, order_id, "simulation")
    assert last_report["container"] == "NEW" and not last_report["current"]
    assert [run["container"] for run in last_report["runs"]] == ["NEW", "RESET", "OLD"]
    previous = review_order(tmp_path, None, order_id, "simulation", first["run_id"])
    assert previous["container"] == "OLD"
    assert [row["kind"] for row in previous["events"]] == ["order_created"]
    with pytest.raises(ValueError, match="暂无"):
        review_order(tmp_path, None, order_id, "external")


def test_legacy_logs_have_totals_without_invented_wait_details(tmp_path):
    folder = tmp_path / "outputs/iecs"
    folder.mkdir(parents=True)
    order_id = "IECS-00002"
    with sqlite3.connect(folder / "external.sqlite3") as db:
        db.execute("CREATE TABLE events (id INTEGER PRIMARY KEY, time REAL, kind TEXT, payload TEXT)")
        rows = [
            (5, "order_created", {"order": order_id, "box": "OLD", "flow": "unload"}),
            (6, "assigned", {"order": order_id, "vehicle": "ITT-001"}),
            (9, "order_completed", {"order": order_id, "queued_s": 1, "elapsed_s": 3, "wait_s": 2}),
            (0, "order_created", {"order": "IECS-00001", "box": "NEW", "flow": "unload"}),
            (1, "order_created", {"order": order_id, "box": "NEW-2", "flow": "unload"}),
        ]
        db.executemany("INSERT INTO events(time,kind,payload) VALUES(?,?,?)",
                       [(t, k, json.dumps(p)) for t, k, p in rows])
    report = review_order(tmp_path, None, order_id, "external", 1)
    assert report["status"] == "completed" and report["wait_s"] == 2
    assert report["from"] is None and not report["wait_details_recorded"]
    assert report["longest_recorded_wait"] is None
    assert [row["id"] for row in report["events"]] == [1, 2, 3]


def test_external_review_only_displays_a_confirmed_target(tmp_path):
    engine = IECS()
    runtime = SimpleNamespace(engine=engine, external=object())
    order_id = engine.submit("unload")
    assert review_order(tmp_path, runtime, order_id)["to"] is None
    engine.event("target_confirmed", order=order_id, target="3C020/R1/T1")
    engine.event("iecs_message", order=order_id, direction="收到", pid=211, message="RTG 接单")
    report = review_order(tmp_path, runtime, order_id)
    assert report["to"] == "3C020/R1/T1"
    assert report["events"][-1]["detail"] == "收到 · 211 · RTG 接单"
    engine.close()


def test_review_resolves_telemetry_times_and_checks_order_membership(tmp_path, monkeypatch):
    clock = iter((10., 10.1, 10.2, 10.7))
    monkeypatch.setattr(iecs_core, "time", SimpleNamespace(time=time.time, monotonic=lambda: next(clock)))
    engine = IECS()
    runtime = SimpleNamespace(engine=engine, external=None)
    order_id = engine.submit("unload")
    other = engine.submit("load")
    engine.event("wait_started", order=order_id, reason="等待回执", from_s=0.)
    engine.event("wait_ended", order=order_id, reason="等待回执", duration_s=1., until_s=1.)
    report = review_order(tmp_path, runtime, order_id)
    milestone = report["events"][0]
    wait = report["events"][-1]
    snap = review_order(tmp_path, runtime, order_id, event_id=milestone["id"])
    assert snap["start"] == snap["end"] == 10.
    result = review_order(tmp_path, runtime, order_id, event_id=wait["id"])
    assert (result["start"], result["end"]) == (10.2, 10.7) and result["key"] == snap["key"]
    windows = review_order(tmp_path, runtime, order_id, include_telemetry_windows=True)["_telemetry_windows"]
    assert windows[milestone["id"]] == snap and windows[wait["id"]] == result
    with pytest.raises(ValueError, match="不属于"):
        review_order(tmp_path, runtime, other, event_id=wait["id"])
    engine.close()


def test_evidence_reads_only_telemetry_for_the_selected_order(tmp_path):
    path = archive_path(tmp_path)
    path.parent.mkdir(parents=True)
    db = sqlite3.connect(path)
    try:
        db.executescript("""
            CREATE TABLE frames (id INTEGER PRIMARY KEY, clock REAL, jpeg BLOB);
            CREATE TABLE order_frames (order_key TEXT, frame_id INTEGER);
            CREATE TABLE telemetry (order_key TEXT, clock REAL, payload TEXT);
        """)
        db.executemany("INSERT INTO frames VALUES(?,?,?)", [
            (1, 10., b"order-a-first"), (2, 10.2, b"order-b"), (3, 10.5, b"order-a-last"),
        ])
        db.executemany("INSERT INTO order_frames VALUES(?,?)", [("a", 1), ("b", 2), ("a", 3)])
        db.executemany("INSERT INTO telemetry VALUES(?,?,?)",
                       [(key, stamp, json.dumps({"sim_s": stamp})) for key, stamp in
                        [("a", 10.), ("b", 10.2), ("a", 10.5)]])
        db.commit()
    finally:
        db.close()
    instant = {"key": "a", "start": 10.2, "end": 10.2}
    assert evidence_data(tmp_path, instant)["samples"] == [{"sim_s": 10.}]
    interval = {**instant, "start": 10., "end": 10.5}
    assert evidence_data(tmp_path, interval)["samples"] == [{"sim_s": 10.}, {"sim_s": 10.5}]
    assert telemetry_event_ids(tmp_path, {
        1: instant,
        2: interval,
        3: {**instant, "key": "missing"},
        4: {**interval, "start": 8., "end": 9.9},
        5: {**instant, "start": 12., "end": 12.},
    }) == {1, 2}


def test_recorder_writes_telemetry_without_creating_frame_tables(tmp_path):
    engine = IECS()
    order_id = engine.submit("unload")
    engine.tick(.25)
    runtime = SimpleNamespace(engine=engine, shared_sts=None, visual_rtg=None, yard_drops={})
    recorder = OrderEvidenceRecorder(tmp_path)
    try:
        recorder.update(runtime)
    finally:
        recorder.close()
        recorder.worker.join(timeout=3)
        engine.close()
    assert not recorder.worker.is_alive() and not recorder.error
    with sqlite3.connect(archive_path(tmp_path)) as db:
        names = {name for name, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        key, payload = db.execute("SELECT order_key,payload FROM telemetry").fetchone()
    assert names == {"telemetry"}
    assert key == engine.orders[order_id]["evidence_key"]
    assert json.loads(payload)["vehicle"]["xyz_m"]
