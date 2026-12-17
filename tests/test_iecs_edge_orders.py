"""Verify scripted mixed-flow dispatch through 76 independent localhost listeners."""

from collections import Counter
from contextlib import closing
from pathlib import Path
import sys
import time
from threading import Event
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services"))
import iecs_yard_devices as yard
import iecs_edge_orders
from iecs_edge_order_plan import default_manifest, plan, registered_names, task_packet
from iecs_edge_orders import OrderDispatcher, request
from iecs_motion_fleet import motion_time


def test_mixed_dispatch_uses_registry_types_and_preserves_explicit_vehicle():
    from iecs_mixed_dispatch import mixed_manifest, dispatch_queue
    from iecs_edge_order_plan import batch_orders
    registry = {f'AIV{i:02}': dict(vehicle_type='aiv' if i % 3 == 0 else 'internal_truck',
                                   registry_number=f'YARD-{i}') for i in range(1, 31)}
    jobs = mixed_manifest(registry)
    carriers = [j['vehicle'] for j in jobs if 'vehicle' in j]
    assert len(carriers) == len(set(carriers)) == 30
    assert set(carriers) == set(registry)
    assert {j['flow'] for j in jobs if 'vehicle' in j and registry[j['vehicle']]['vehicle_type'] == 'aiv'} == {
        'load', 'unload', 'transfer'}
    assert [j for j in jobs if 'external_vehicle' in j] == [j for j in default_manifest() if 'external_vehicle' in j]
    orders = batch_orders(registered_names(), jobs, (), 'run')
    first = next(j for j in orders if j.get('vehicle') == 'AIV03')
    second = next(j for j in orders if j.get('vehicle') == 'AIV02')
    pair = [second, first]
    timings = {s['command_id']: 1 for j in pair for s in j['steps']}
    assert dispatch_queue(pair, registry, timings, set())[0] is first
    assert dispatch_queue(pair, registry, timings, {'AIV03'})[0] is second
    explicit = [dict(default_manifest()[0], vehicle='AIV02')]
    state = dict(devices=[dict(id=k, port=49000+i) for i,k in enumerate(sorted(registered_names()))],
                 scene_routes=True, registry_devices=registry)
    with closing(OrderDispatcher(state, explicit, gateway_port=48672)) as dispatcher:
        assert not dispatcher.auto_assign
        assert dispatcher.orders[0]['vehicle'] == 'AIV02'


def test_layout_message_distinguishes_unknown_fresh_and_stale_workbench():
    assert '尚未收到工作台状态' in iecs_edge_orders.layout_message(None, 3.)
    scene = dict(phase='装载岸桥', completed=4, total=16, age_s=1.)
    assert '装载岸桥（4/16）' in iecs_edge_orders.layout_message(scene, 3.)
    assert '可能已失联' not in iecs_edge_orders.layout_message(scene, 3.)
    scene['age_s'] = 16.
    assert '可能已失联' in iecs_edge_orders.layout_message(scene, 20.)
    assert '装载岸桥（4/16）' in iecs_edge_orders.layout_message(scene, 20.)


def test_active_message_explains_approval_wait_and_stale_scene():
    batch = {'orders': [dict(id='job-1', status='running', phase='集卡前往候车位',
                             steps=[dict(status='accepted', device='AIV01', command_id='c1')])]}
    gateway = dict(devices=[dict(id='AIV01', commandId='c1', online=True, status='running', progress=.1,
                                 requested_progress=.3)], scene_status=dict(age_s=25.))
    text = iecs_edge_orders.active_message(batch, gateway)
    assert '已获许可 10%' in text and '等待场景动作许可' in text and '可能已失联' in text
    gateway['traffic_wait'] = {'AIV01': '等待前车'}
    assert '等待前车' in iecs_edge_orders.active_message(batch, gateway)
    gateway['devices'][0]['commandId'] = 'old'
    assert '等待当前工步的设备读回' in iecs_edge_orders.active_message(batch, gateway)


def test_scene_watchdog_uses_actual_progress_to_allow_traffic_wait(monkeypatch):
    clock = SimpleNamespace(now=0.)
    dispatcher = object.__new__(OrderDispatcher)
    dispatcher.halt = Event()
    dispatcher.timeout = 3.
    dispatcher.gateway_port = 48672
    dispatcher.token = ""

    class Condition:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def wait_for(self, predicate, interval):
            clock.now += interval
            return predicate()

    dispatcher.cv = Condition()
    monkeypatch.setattr(iecs_edge_orders, "time", SimpleNamespace(monotonic=lambda: clock.now))
    reports = [
        (0.2, 0.25),
        (0.9, 0.4),
        (1., 0.4),
    ]
    def state(*args, **kwargs):
        requested, leading = reports.pop(0)
        return dict(status="running", traffic_wait={"AIV01": "等待前车"},
            devices=[
                dict(id="AIV01", commandId="current", online=True, status="running", progress=.1,
                     requested_progress=requested),
                dict(id="AIV02", commandId="ahead", progress=leading),
            ])
    monkeypatch.setattr(iecs_edge_orders, "request", state)
    with pytest.raises(TimeoutError, match="等待设备 PID"):
        dispatcher._wait_notice({}, 417, 1., device="AIV01", task="current")
    assert clock.now == 7. and not reports


def test_unload_truck_stages_early_without_taking_the_busy_crane():
    first, second = [job for job in default_manifest() if job["flow"] == "unload"][:2]
    second = dict(second, qc=first["qc"])
    with closing(yard.YardDeviceFleet(0, 0, speed=20.)) as fleet:
        fleet.layout_required = True
        fleet.staging_stops = ("QSTAGE-01", "QSTAGE-02")
        fleet.start()
        with closing(OrderDispatcher(request(fleet.port, "/state"), [first, second],
                                     gateway_port=fleet.port, timeout=8., workers=2)) as dispatcher:
            dispatcher.start()
            orders = dispatcher.snapshot()["orders"]
            timings = {step["command_id"]: .2 for order in orders for step in order["steps"]}
            approach = next(step for step in orders[1]["steps"] if step["operation"] == "approach")
            run = dispatcher.run_id
            fleet.finish_layout(run, timings, {}, staged_timings={approach["command_id"]: .1},
                                stage_assignments={orders[1]["steps"][0]["command_id"]: "QSTAGE-01"})
            staged = False
            until = time.monotonic() + 12.
            while time.monotonic() < until and not dispatcher.done.is_set():
                batch = dispatcher.snapshot()
                staged = staged or bool(batch["orders"][1].get("staging_wait"))
                for device in fleet.devices:
                    row = device.sample(motion_time())
                    command = row.get("commandId")
                    if command and (staged or device.name != first["qc"]):
                        fleet.acknowledge_scene(run, {command:1.}, {})
                time.sleep(.02)
            assert dispatcher.done.is_set() and dispatcher.snapshot()["completed"] == 2
            assert staged
            a, b = dispatcher.snapshot()["orders"]
            assert a["steps"][0]["status"] == "skipped"
            assert b["steps"][0]["operation"] == "stage" and b["steps"][0]["status"] == "completed"
            assert b["stage_slot"] == b["steps"][0]["target"] == "QSTAGE-01"
            assert b["steps"][0]["pid"] == 412 and b["steps"][0]["callbacks"] == [413, 417, 417]
            assert b["steps"][1]["route_duration_s"] == .1
            pick = next(step for step in a["steps"] if step["operation"] == "pick")
            assert b["steps"][0]["completed_at"] < pick["completed_at"] < b["steps"][1]["started_at"]


def test_return_lanes_balance_in_flight_vehicles_and_reuse_freed_lanes():
    dispatch = OrderDispatcher.__new__(OrderDispatcher)
    steps = [dict(command_id=str(i), operation="return", status="pending") for i in range(7)]
    dispatch.orders = [{"steps": [step]} for step in steps]
    dispatch.return_timings = {
        str(i): dict(direct=100., middle=100.3, outer=100.8) for i in range(5)}
    dispatch.return_timings["5"] = dict(direct=100., outer=100.8)
    for step, expected in zip(steps, ["direct", "middle", "outer", "direct"]):
        assert dispatch._select_return_lane(step) == expected
        step["status"] = "sent"
    steps[0]["status"] = "accepted"
    steps[2]["status"] = "completed"
    assert dispatch._select_return_lane(steps[4]) == "outer"
    # A blocked middle lane or a different approach must not fabricate a route.
    assert dispatch._select_return_lane(steps[5]) == "outer"
    assert dispatch._select_return_lane(steps[6]) == "direct"
    assert "return_lane" not in steps[6]


def test_scene_clearance_overlaps_departure_with_place_but_keeps_both_receipts():
    jobs = [next(job for job in default_manifest() if job["flow"] == flow)
            for flow in ("unload", "load", "transfer", "gate_in", "gate_out")]
    with closing(yard.YardDeviceFleet(0, 0, speed=20., token="test")) as fleet:
        fleet.layout_required = True
        fleet.start()
        with closing(OrderDispatcher(request(fleet.port, "/state"), jobs, token="test",
                                     gateway_port=fleet.port, timeout=5., workers=5)) as dispatcher:
            dispatcher.start()
            orders = dispatcher.snapshot()["orders"]
            run = dispatcher.run_id
            timings = {s["command_id"]: .2 for o in orders for s in o["steps"]}
            gates = {o["id"]: dict(entry=.2, exit=.2) for o in orders if "external_vehicle" in o}
            returns = {o["steps"][-1]["command_id"] for o in orders if "vehicle" in o}
            options = dict(direct=.2, middle=.3, outer=.4)
            routes = {lane: [{"coordinate": f"121.{i},31"}, {"coordinate": "121,31"}]
                      for i, lane in enumerate(options)}
            fleet.finish_layout(run, timings, gates, navigation=dict.fromkeys(returns, routes),
                                return_timings=dict.fromkeys(returns, options))
            held = {s["command_id"] for o in orders for s in o["steps"]
                    if s["operation"] == "place" or o["flow"] == "gate_out"}
            approved = finished = False
            until = time.monotonic() + 9.
            while not dispatcher.done.is_set() and time.monotonic() < until:
                orders = dispatcher.snapshot()["orders"]
                accepted = {s["command_id"] for o in orders for s in o["steps"] if s["status"] == "accepted"}
                if held <= accepted and not approved:
                    assert all("departure_started_at" not in o for o in orders)
                    # A blanket signal cannot release a truck being loaded (gate_out pick).
                    fleet.acknowledge_scene(run, dict.fromkeys(held, .6), {}, cleared_trucks=held)
                    approved = True
                if not finished and returns <= accepted and all("departure_started_at" in o for o in orders[:-1]):
                    assert "departure_started_at" not in orders[-1]
                    assert all(o["location"] == o["target_device"] for o in orders[:-1])
                    for order in orders[:-1]:
                        held_resources = dispatcher._resources(order, remaining=True)
                        assert {order["target_device"], order["target"],
                                order.get("vehicle") or order["external_vehicle"]} <= held_resources
                    finished = True
                gate_progress = {(key, row["leg"]): 1. for key, row in fleet.snapshot()["gate_motions"].items()}
                fleet.acknowledge_scene(run, {k: 1. if finished or k not in held | returns else .6 for k in accepted},
                                        gate_progress)
                time.sleep(.02)
            result = dispatcher.snapshot()
            assert approved and finished and result["completed"] == 5, result["status"]
            assert {o["steps"][-1]["return_lane"] for o in result["orders"] if "vehicle" in o} == set(options)
            for device in fleet.devices:
                for key in returns.intersection(device.journal):
                    cmd = device.journal[key]
                    reported = next(o["steps"][-1] for o in result["orders"] if o["steps"][-1]["command_id"] == key)
                    assert cmd["fields"]["return_lane"] == reported["return_lane"]
                    assert cmd["duration"] == reported["route_duration_s"] == options[reported["return_lane"]]
            for order in result["orders"]:
                assert order["location"] == order["target"]
                if order["flow"] == "gate_out":
                    assert "truck_cleared_at" not in order
                    assert order["departure_started_at"] >= order["steps"][0]["completed_at"]
                else:
                    place = next(s for s in order["steps"] if s["operation"] == "place")
                    assert order["truck_cleared_at"] <= order["departure_started_at"] < place["completed_at"]
                    assert place["callbacks"] in ([115, 116], [212, 213])
                if "vehicle" in order:
                    assert order["steps"][-1]["callbacks"] == [413, 417, 417]
                    assert result["devices"][order["vehicle"]]["commands"] == 3
                else:
                    assert [e["event"] for e in order["external_events"]] == ["gate_entry", "yard_arrival", "gate_exit"]


@pytest.mark.parametrize("case", ["missing", "exit_fault", "cancel"])
def test_early_gate_exit_fallback_and_failure_handling(case, monkeypatch):
    manifest = next(o for o in default_manifest() if o["flow"] == "gate_in")
    ports = {name: 20000 + i for i, name in enumerate(sorted(registered_names()))}
    with closing(OrderDispatcher(ports, [manifest], workers=1, timeout=2.)) as d:
        job = d.orders[0]
        step, = job["steps"]
        key = step["command_id"]
        d.scene_routes = d.truck_clearances = True
        d.travel_times = {key: .1}
        report = dict(machNo=job["rtg"], machType="RTG", taskId=key)
        terminal = dict(report, pid=213, taskStatus="3", soiCntrno=job["container"],
                        realOisYlocation=job["target"], curTime="1001")
        exits, polls = [], []

        def send(device, packet):
            if "taskList" in packet:
                d.receive(dict(report, pid=212, operationStatus=2, curTime="1000"))

        def poll(port, path, **kwargs):
            assert path == "/jobs/clearances"
            polls.append(path)
            if len(polls) == 1:
                return dict(run_id="old", cleared_trucks=[key])
            if case == "missing":
                d.receive(terminal)
                raise iecs_edge_orders.HTTPError(404, "unsupported")
            return dict(run_id=d.run_id, cleared_trucks=[key, key])

        def drive(order, leg):
            if leg != "exit":
                return
            exits.append(step["status"])
            if case == "exit_fault":
                d.receive(terminal)
                raise RuntimeError("exit failed")
            if case == "cancel":
                with d.cv:
                    d.halt.set()
                    d.cv.notify_all()

        monkeypatch.setattr(d, "_send", send)
        monkeypatch.setattr(d, "_drive_external", drive)
        monkeypatch.setattr(iecs_edge_orders, "request", poll)
        d.start()
        assert d.wait(4.)
        assert len(polls) == 2
        if case == "missing":
            assert exits == ["completed"] and job["status"] == "completed"
            assert "truck_cleared_at" not in job
        else:
            assert exits == ["accepted"]
            assert {job["rtg"], job["external_vehicle"]} <= d.quarantine
            if case == "exit_fault":
                assert job["status"] == "failed" and job["error"] == "exit failed"
                assert step["status"] == "completed" and len(step["confirmations"]) == 2
            else:
                assert job["status"] == "cancelled" and step["status"] == "failed"


def test_manifest_covers_all_devices_and_respects_external_carriers():
    jobs = [plan(job, registered_names()) for job in default_manifest()]
    assert Counter(j["flow"] for j in jobs) == dict(unload=8, load=8, transfer=14, gate_in=2, gate_out=2)
    assert {s["device"] for j in jobs for s in j["steps"]} == registered_names()
    assert len({j["vehicle"] for j in jobs if "vehicle" in j}) == 30
    for j in jobs:
        for n, s in enumerate(j["steps"], 1):
            p = task_packet(j, s, n, "batch", "cmd", 50000)
            assert p["resultHost"] == "127.0.0.1" and p["resultPort"] == "50000"
            (r,) = p["taskList"]
            assert r["taskId"] == "cmd" and r["tosTaskId"] == j["id"]
            if p["machType"] == "RTG":
                assert r["soatgId"] == s["device"] and int(r["soaTruckPos"][-2:]) % 2 == 1
                assert len(r["soaTgtbayMap"]) == len(r["soaTgtbayHeight"].split(",")) == 6
                assert r["soaTruckType"] == ("OTK" if "external_vehicle" in j else "AIV")
                if j["flow"] == "transfer":
                    assert r["soaWorkType"] == ("61" if s["operation"] == "pick" else "62")
            if p["machType"] == "QC":
                assert all(
                    r[k]
                    for k in ("vslCnname", "vslVoyages", "vslVtpcode", "oisVlocation", "vehicleType")
                )
            if p["machType"] == "AIV":
                assert r["taskSerial"] == (2 if s["operation"] == "transport" else 1)
                assert r["oisTaskCntrSpace"] == 1 and r["curWorkPosition"] == 1
    outside = next(j for j in default_manifest() if j["flow"] == "gate_in")
    with pytest.raises(ValueError):
        plan(dict(outside, external_vehicle="AIV01"), registered_names())


def test_standard_callbacks_require_unload_landing_and_are_idempotent():
    job = default_manifest()[0]
    ports = {k: 20000 + i for i, k in enumerate(sorted(registered_names()))}
    with closing(OrderDispatcher(ports, [job])) as d:
        order = d.orders[0]
        step = order["steps"][1]
        key = step["command_id"]
        sent = task_packet(order, step, 2, d.run_id, key, d.callback_port)
        step.update(status="sent", callbacks=[], reports=[])
        d.commands[key] = (sent, step, {})
        ack = dict(machNo="STS01", machType="QC", pid=115, taskId=key, operationStatus=2, curTime="1000")
        assert not d.receive(ack)
        assert d.receive(ack)
        with pytest.raises(ValueError):
            d.receive(dict(ack, machNo="STS02"))
        done = dict(
            machNo="STS01",
            machType="QC",
            pid=116,
            taskId=key,
            soiId=job["id"],
            taskStatus="3",
            soiCntrno=job["container"],
            curTime="1002",
        )
        with pytest.raises(ValueError, match="许可"):
            d.receive(done)
        permit = dict(machNo="STS01", machType="QC", pid=173, cntrNo=job["container"], vehicleNo="AIV01")
        with pytest.raises(ValueError):
            d.landing(dict(permit, vehicleNo="AIV02"))
        assert d.landing(permit) == d.landing(permit) == dict(success=True, cntrReleaseFlag="1")
        assert not d.receive(done)
        assert d.receive(done)
        assert step["callbacks"] == [115, 173, 116]


def test_missing_aiv_completion_quarantines_vehicle_but_other_orders_finish(monkeypatch):
    jobs = default_manifest()
    first = jobs[0]
    retry = dict(first, id="LATER", container="TEST0000999", source="990282", target="1D9911")
    independent = next(j for j in jobs if j["flow"] == "gate_in")
    ports = {k: 20000 + i for i, k in enumerate(sorted(registered_names()))}
    with closing(OrderDispatcher(ports, [first, retry, independent], timeout=0.14)) as d:

        def send(dev, p):
            if "taskList" not in p:
                return
            (row,) = p["taskList"]
            body = dict(machNo=dev, machType=p["machType"], taskId=row["taskId"], curTime="1000")
            if p["pid"] == 412:
                with pytest.raises(ValueError):
                    d.receive(dict(body, pid=413, operationStatus=2, receiptStage="0"))
                d.receive(dict(body, pid=413, operationStatus=2, receiptStage="1"))
                d.receive(dict(body, pid=417, taskStatus="6", curTime="1001"))
            else:
                d.receive(dict(body, pid=212, operationStatus=2))
                d.receive(
                    dict(
                        body,
                        pid=213,
                        taskStatus="3",
                        soiCntrno=independent["container"],
                        realOisYlocation=independent["target"],
                        curTime="1001",
                    )
                )

        monkeypatch.setattr(d, "_send", send)
        d.start()
        assert d.wait(5)
        s = d.snapshot()
    assert [j["status"] for j in s["orders"]] == ["failed", "failed", "completed"]
    assert s["devices"]["AIV01"]["commands"] == 1 and not s["devices"]["AIV01"]["completed"]
    assert "8" in s["orders"][0]["error"] and s["orders"][1]["phase"] == "资源已隔离"
    assert s["orders"][2]["external_status"] == "exited"


def test_34_jobs_close_from_device_http_reports(monkeypatch):
    # Only the simulated motion duration is shortened. All listeners, callbacks,
    # acceptance/completion confirmations and the published batch are real HTTP.
    monkeypatch.setattr(yard, "STROKE_SECONDS", dict.fromkeys(yard.STROKE_SECONDS, 1.2))
    fleet = yard.YardDeviceFleet(0, 0, speed=20.0)
    with closing(fleet):
        fleet.start()
        addresses = request(fleet.port, "/state")
        assert len({d["port"] for d in addresses["devices"]}) == 76
        with closing(OrderDispatcher(addresses, gateway_port=fleet.port, timeout=6.0)) as d:
            d.start()
            assert d.wait(35)
            s = d.snapshot()
            retained = request(fleet.port, "/state")["job_batch"]
        assert retained == s and s["status"] == "completed", [
            (j["id"], j["error"]) for j in s["orders"] if j["error"]
        ]
        assert s["completed"] == 34 and s["peak_concurrent"] >= 5
        assert len(s["devices"]) == 76 and all(v["completed"] >= 1 for v in s["devices"].values())
        assert sum(v["commands"] for v in s["devices"].values()) == 154
        for job in s["orders"]:
            assert job["location"] == job["target"]
            for step in job["steps"]:
                assert step["status"] == "completed"
                if step["device"].startswith("AIV"):
                    assert [str(r["taskStatus"]) for r in step["reports"] if r["pid"] == 417] == [
                        "7" if step["operation"] == "transport" else "6",
                        "8",
                    ]
        devices = {dev.name: dev for dev in fleet.devices}
        for name, stats in s["devices"].items():
            assert len(devices[name].journal) == stats["commands"] == stats["completed"]
