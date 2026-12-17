"""IECS job chains and their device protocol messages for the surveyed edge fleets."""

import time

from iecs_core import FLOWS

# Empty ground positions in the surveyed 20-foot bays near each rig's handoff lane.
# Scene preparation verifies these again against the loaded stage and stock.
YARD_TEST_SLOTS = (
    "1D4711 1D4931 1D4941", "1B4741 1B4931", "1A4751 1A4931", "1E4731 1E4931",
    "1F4751", "1G4711 1G4931", "184761", "174731", "1J4741 1J4931", "164711 164931",
    "154731 154721", "1L4751 1L4931", "134731 134741", "124741 124931 124941",
    "2D4741 2D4721", "2A4711", "2E4741 2E4711", "2F4751", "2G4751", "2H4741",
    "274741", "264731 264721", "2J4731", "2K4731", "254731 254721", "2L4731",
    "224741", "214751 214931", "204751", "3D4741",
)
# Surveyed ship bay/row/tier in serving-crane order, including receiving tiers.
SHIP_SLOTS = ("170186", "290388", "411086", "170188", "290386", "411088", "450486", "170188",
              "290886", "410088", "450486", "450488", "170186", "290888", "411086", "450488")
# Accessible top-tier ISO20 stock in the surveyed demonstration scene.
PICK_SLOTS = {
    2:"1B4712", 3:"1A4732", 5:"1F4721", 6:"1G4721", 8:"174712", 10:"164733",
    11:"154711", 13:"134711", 14:"124723", 16:"2A4722", 17:"2E4333", 19:"2G4312",
    20:"2H4721", 22:"264712", 24:"2K4722", 25:"254713", 27:"225923", 28:"3D4723",
    29:"204732", 30:"3D4713", 31:"1D4723", 32:"1B4723", 33:"1A4743", 34:"1E5131",
}
GROUPS = {"STS": 16, "RTG": 30, "AIV": 30}
AIV_GROUPS = {**GROUPS, "AIV": 50}
AIV_FLOWS = frozenset(("load", "unload", "transfer"))
WIRE = {
    "STS": ("QC", 114, 115, 116, 146),
    "RTG": ("RTG", 211, 212, 213, 229),
    "AIV": ("AIV", 412, 413, 417, 414),
}
JOB_FIELDS = {
    "id",
    "flow",
    "container",
    "source",
    "target",
    "qc",
    "rtg",
    "source_rtg",
    "target_rtg",
    "vehicle",
    "external_vehicle",
}


def registered_names(*, aiv_only=False):
    groups = AIV_GROUPS if aiv_only else GROUPS
    return {f"{kind}{i:02}" for kind, n in groups.items() for i in range(1, n + 1)}


def default_manifest():
    # The 30 internal transports each have their own AIV. Gate trucks enter under
    # external IDs. Secondary yard cranes work again after their initial reservation.
    flows = ["unload", "load", "transfer"] * 8 + ["transfer"] * 6
    flows[6:6] = ["gate_in", "gate_out"]
    flows[20:20] = ["gate_in", "gate_out"]
    qc = aiv = external = 0
    result = []
    slots = [iter(group.split()) for group in YARD_TEST_SLOTS]
    for i, flow in enumerate(flows, 1):
        index = (i - 1) % 30
        number = f"{i:03}"


        def slot(rig):
            return next(slots[rig])

        job = dict(id="IECS76-" + number, flow=flow, container=f"IECS{i:07}")
        if flow in ("unload", "load"):
            qc += 1
            ship = SHIP_SLOTS[qc - 1]
            job.update(
                qc=f"STS{qc:02}",
                rtg=f"RTG{index + 1:02}",
                source=ship if flow == "unload" else slot(index),
                target=slot(index) if flow == "unload" else ship,
            )
        elif flow == "transfer":
            other = (index + 11) % 30
            job.update(
                source_rtg=f"RTG{index + 1:02}",
                target_rtg=f"RTG{other + 1:02}",
                source=slot(index),
                target=slot(other),
            )
        else:
            external += 1
            carrier = f"EXT-{external:03}"
            gate = f"GATE-{external:03}"
            job.update(
                rtg=f"RTG{index + 1:02}",
                external_vehicle=carrier,
                source=gate if flow == "gate_in" else slot(index),
                target=slot(index) if flow == "gate_in" else gate,
            )
        if i in PICK_SLOTS:
            job["source"] = PICK_SLOTS[i]
            if i == 28:
                job["source_rtg"] = "RTG30"
        if flow not in ("gate_in", "gate_out"):
            aiv += 1
            job["vehicle"] = f"AIV{aiv:02}"
        result.append(job)
    return result


def plan(job, devices):
    if not isinstance(job, dict) or set(job) - JOB_FIELDS:
        raise ValueError("工单字段无效")
    if any(not isinstance(v, str) or not v.strip() or len(v) > 96 for v in job.values()):
        raise ValueError("工单字段应为非空字符串")
    flow = job.get("flow")
    extra = {
        "unload": {"qc", "rtg", "vehicle"},
        "load": {"qc", "rtg", "vehicle"},
        "transfer": {"source_rtg", "target_rtg", "vehicle"},
        "gate_in": {"rtg", "external_vehicle"},
        "gate_out": {"rtg", "external_vehicle"},
    }
    if flow not in FLOWS or set(job) != {"id", "flow", "container", "source", "target"} | extra[flow]:
        raise ValueError(f"作业类型或对应设备字段无效：{flow}")
    assigned = {k: job[k] for k in extra[flow]}
    for key, name in assigned.items():
        if key == "external_vehicle":
            if name in devices or name.startswith(("AIV", "STS", "RTG")):
                raise ValueError("外车编号不得为场内设备")
            continue
        role = "STS" if key == "qc" else "AIV" if key == "vehicle" else "RTG"
        if name not in devices or not name.startswith(role):
            raise ValueError(f"{key} 未登记相应的设备 {name}")
    if job["source"] == job["target"] or (flow == "transfer" and job["source_rtg"] == job["target_rtg"]):
        raise ValueError("源与目的交接点必须不同")
    src, dst = job["source"], job["target"]
    qc, rtg = job.get("qc"), job.get("rtg")
    carrier = job.get("vehicle") or job["external_vehicle"]
    origin = {
        "unload": qc,
        "load": rtg,
        "gate_in": "GATE",
        "gate_out": rtg,
        "transfer": job.get("source_rtg"),
    }[flow]
    dest = {
        "unload": rtg,
        "load": qc,
        "gate_in": rtg,
        "gate_out": "GATE",
        "transfer": job.get("target_rtg"),
    }[flow]
    steps = []

    def step(device, operation, source, target, source_device, target_device):
        steps.append(
            dict(
                device=device,
                operation=operation,
                source=source,
                target=target,
                source_device=source_device,
                target_device=target_device,
                status="queued",
            )
        )

    if "vehicle" in job:
        step(carrier, "approach", "PARK-" + carrier, src, carrier, origin)
        step(origin, "pick", src, carrier, origin, carrier)
        step(carrier, "transport", src, dst, origin, dest)
        step(dest, "place", carrier, dst, carrier, dest)
        step(carrier, "return", dst, "PARK-" + carrier, dest, carrier)
    elif flow == "gate_in":
        step(dest, "place", carrier, dst, carrier, dest)
    else:
        step(origin, "pick", src, carrier, origin, carrier)
    return dict(
        **job,
        name=FLOWS[flow],
        devices=assigned,
        source_device=origin,
        target_device=dest,
        location=carrier if flow == "gate_in" else src,
        status="queued",
        phase="等待可用资源",
        error="",
        steps=steps,
    )


def batch_orders(devices, manifest, staging, run_id):
    """Build a protocol batch without opening listeners or issuing commands."""
    items = default_manifest() if manifest is None else manifest
    orders = [plan(job, devices) for job in items]
    if not orders or len({job["id"] for job in orders}) != len(orders):
        raise ValueError("工单清单须非空且工单号唯一")
    if len({job["container"] for job in orders}) != len(orders):
        raise ValueError("批次内箱号须唯一")
    staging = tuple(dict.fromkeys(stop for stop in staging if isinstance(stop, str) and stop.startswith("QSTAGE-")))
    staging_index = 0
    for job in orders:
        if "external_vehicle" in job:
            job.update(external_status="queued", external_events=[])
        elif staging and job["flow"] == "unload":
            vehicle = job["vehicle"]
            stand = staging[staging_index % len(staging)]
            staging_index += 1
            job["stage_slot"] = stand
            job["steps"].insert(0, dict(device=vehicle, operation="stage", source="PARK-" + vehicle,
                target=stand, source_device=vehicle, target_device=stand, status="queued"))
    for job in orders:
        for idx, step in enumerate(job["steps"], 1):
            step["command_id"] = f"{run_id[:12]}-{job['id']}-{idx:02}"
    return orders


def task_packet(job, step, serial, run_id, command_id, callback_port):
    device = step["device"]
    role = device[:3]
    kind, issue, *_ = WIRE[role]
    flow, op = job["flow"], step["operation"]
    box = job["container"]
    carrier = job.get("vehicle") or job["external_vehicle"]
    stamp = str(time.time_ns() // 1_000_000)
    work_type = {"load": "LOAD", "unload": "DSCH", "gate_in": "16", "gate_out": "02", "transfer": "61"}[
        flow
    ]
    if flow == "transfer" and role == "RTG" and op == "place":
        work_type = "62"
    row = dict(
        taskId=command_id, tosTaskId=job["id"], taskSerial=serial, taskStatus="0", operationStatus=0
    )
    if role == "STS":
        row.update(
            taskType=1,
            soaTaskType=1,
            soaWorkflow=1,
            soaWorkType=work_type,
            soaStsId=device,
            soaCntrnoHb=box,
            soaIsoHb="22G1",
            soaTruckHb=carrier,
            vehicleType="AIV",
            vslCnname="联测一号",
            vslVoyages="IECS-TEST-IN" if flow == "unload" else "IECS-TEST-OUT",
            vslVtpcode="FCS",
            soaCntrPosition=1,
            soaHandlearea="TRUCK",
            soaWorklane=str(job.get("quay_lane", 1)),
            oisVlocation=job["source"] if flow == "unload" else job["target"],
        )
    elif role == "RTG":
        yard = job["source"] if op == "pick" else job["target"]
        bay_rows = [0] * 6
        if op == "pick" and len(yard) >= 2 and yard[-2] in "123456":
            bay_rows[int(yard[-2]) - 1] = 1
        row.update(
            taskType=0,
            soaTaskType=0,
            soatgId=device,
            soaWorkType=work_type,
            soaCntrnoHb=box,
            soaIsoHb="22G1",
            soaCntrSize="20",
            soaCntrPosition=1,
            soaHeight="2.59",
            soaCntrType="GP",
            soaTruckHb=carrier,
            vehicleNo=carrier,
            soaTruckType="AIV" if "vehicle" in job else "OTK",
            soaTruckPos=yard[:-2],
            soaScntrPos=yard if op == "pick" else "1",
            soaTcntrPos="1" if op == "pick" else yard,
            soaTgtbayMap="".join(map(str, bay_rows)),
            soaTgtbayHeight=",".join("2.59" if height else "0" for height in bay_rows),
            curTime=stamp,
            lastStartTime=str(int(stamp) + 120_000),
        )
        if job.get("qc"):
            row["qcNo"] = job["qc"]
    else:
        if job.get("qc"):
            lane = int(job.get("quay_lane") or 1)
            row["parkingDir"] = "L"
            if job.get("quay_lane") is not None:
                row["qcWorkLaneNo"] = lane
        row.update(
            taskType="0",
            soaTaskType=0,
            taskSerial=2 if op == "transport" else 1,
            taskWorkSerial=serial,
            operationCode=work_type,
            containerNo=box,
            containerSize="20",
            containerType="GP",
            containerWorkType="1",
            containerSpace="1",
            oisLock="N",
            iycCtypecd="GP",
            oisTaskCntrSpace=1,
            oisCntrSeq=1,
            curWorkPosition=1,
            targetDeviceNo="PARK" if op in ("stage", "return") else step["target_device"],
            oisVlocation=job["source"] if flow == "unload" else job["target"] if flow == "load" else "",
            oisYlocation=job["source"] if flow == "load" else job["target"],
        )
    return dict(
        pid=issue,
        machNo=device,
        machType=kind,
        curTime=stamp,
        resultHost="127.0.0.1",
        resultPort=str(callback_port),
        taskId=command_id,
        tosTaskId=job["id"],
        runId=run_id,
        orderId=job["id"],
        commandId=command_id,
        flow=flow,
        operation=op,
        container=box,
        source=step["source"],
        target=step["target"],
        sourceDevice=step["source_device"],
        targetDevice=step["target_device"],
        taskList=[row],
    )
