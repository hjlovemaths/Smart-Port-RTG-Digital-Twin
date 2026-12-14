"""SIM axis and point-cloud controls."""

from . import imported_sts, sim_pointcloud
from sts_lidar_mounts import CRANE_ID

AXES = {"gantry_m": "大车", "trolley_m": "小车", "hoist_m": "吊具"}
JOG_STEP_M = 0.5
STS_DEVICES = {"sts01": CRANE_ID, "sts08": imported_sts.CRANE_ID}
DEVICES = {"rtg": "主 RTG", **STS_DEVICES}


def _motion_slot(equipment):
    return {"sts01": "sim_sts_motion_id", "sts08": "sim_sts08_motion_id", "rtg": "sim_motion_id"}[equipment]


def _status(runtime, equipment):
    if equipment in STS_DEVICES:
        crane = STS_DEVICES[equipment]
        status = runtime.equipment_status({"equipment": "sts", "crane_id": crane})["sts"]
        if not status:
            raise ValueError(f"{crane} 轴状态不可用。")
        sts = status[0]
        positions = {axis: sts["positions"][axis[:-2]] for axis in AXES if axis[:-2] in sts["positions"]}
        limits = {axis: sts["limits"][axis[:-2]] for axis in positions}
        spreader = sts.get("guide_flaps", {})
        moving = not sts["stopped"] and (sts["positions"] != sts["targets"] or spreader.get("moving") or spreader.get("size_moving"))
        return positions, limits, moving, sts["stopped"]
    rtg = runtime.equipment_status({"equipment": "rtg"}, simulation=True)["rtg"]
    if "positions_m" not in rtg:
        raise ValueError("主 RTG 轴状态不可用：" + rtg["error"])
    # Drive targets are float32. Strip readback noise before the panel and
    # jog command compare the next 0.5 m step with the soft limits.
    positions = rtg["positions_m"]
    for axis in ("gantry_m", "hoist_m"):
        positions[axis] = round(positions[axis], 4)
    return positions, rtg["limits"], runtime.motion is not None, False


def state(runtime, equipment="rtg"):
    if equipment not in DEVICES:
        raise ValueError("请选择主 RTG、STS_01 或 STS_08。")
    positions, limits, moving, stopped = _status(runtime, equipment)
    operation = runtime.operations.get(getattr(runtime, _motion_slot(equipment)))
    active_capture = runtime.operations.get(runtime.sim_capture_id)
    capture = active_capture if active_capture and active_capture.get("equipment") == equipment else None
    result = {
        "equipment": equipment,
        "positions_m": positions,
        "limits": limits,
        "busy": moving,
        "stopped": stopped,
        "operation": operation,
        "guide_flaps": runtime.sts_guide_state(STS_DEVICES[equipment])
        if equipment in STS_DEVICES and imported_sts.cad_crane(runtime.stage, STS_DEVICES[equipment]) else None,
        "pointcloud": {
            "mounts": sim_pointcloud.mount_settings(equipment, runtime.stage),
            "unavailable": sim_pointcloud.capture_unavailable(runtime.stage, equipment),
            "busy": bool(active_capture and active_capture["status"] == "running"),
            "status": capture["status"] if capture else "idle",
            "error": capture.get("error") if capture else None,
            "result": capture["result"] if capture and capture["status"] == "completed"
            else sim_pointcloud.latest_result(runtime.project_root, sim_pointcloud.capture_key(runtime.stage, equipment)),
        },
    }
    if equipment == 'rtg':
        from waigaoqiao_iecs_runtime import survey_layout

        if survey_layout(runtime.stage):
            from rtg_plc_scene_driver import get_rtg_plc_status
            from waigaoqiao_twin_driver import twin_status

            from waigaoqiao_rtg_control import active_control
            from waigaoqiao_rtg220_live import DEVICE, uses_rtg220

            control = active_control(runtime.stage)
            is_rtg220 = uses_rtg220(runtime.stage)
            twin = twin_status(runtime.stage)
            result.update(device_name=DEVICE if is_rtg220 else 'RTG06',
                          plc=None if is_rtg220 else get_rtg_plc_status(), twin=twin,
                          manual_lease=bool(getattr(runtime, 'survey_manual', None)),
                          busy=result['busy'] or bool(control and control.owner != 'sim')
                          or bool(is_rtg220 and twin.get('running') and twin.get('mode') == 'follow'))
            job = runtime.operations.get(getattr(runtime, 'survey_link_job', None))
            if job:
                result['link_job'] = {key: job[key] for key in ('status', 'error') if key in job}
    return result


def _sts_motion(runtime, equipment):
    operation = runtime.operations.get(getattr(runtime, _motion_slot(equipment)))
    if not operation or operation["status"] != "running":
        return None, None
    controller = runtime.owned_sts.get(STS_DEVICES[equipment])
    if not controller or controller.closed or controller.stopped or controller.targets != operation["controller_targets"]:
        operation["status"] = "cancelled"
        return None, None
    return operation, controller


def stop_sts_motion(runtime, equipment="sts01"):
    operation, controller = _sts_motion(runtime, equipment)
    if operation is not None:
        controller.hold()
        operation["status"] = "cancelled"


def update_sts_motion(runtime, equipment="sts01"):
    operation, controller = _sts_motion(runtime, equipment)
    if operation is None:
        return
    try:
        runtime._guard_manual("sts", STS_DEVICES[equipment])
    except ValueError as error:
        controller.hold()
        operation.update(status="failed", error=str(error))
        return
    axis = operation["axis"]
    start, target = operation["start"][axis], operation["target"][axis]
    position = controller.state[axis[:-2]]
    if abs(position - target) <= 1e-6:
        operation.update(
            status="completed", progress=1.0,
            positions_m={key: controller.state[key[:-2]] for key in operation["target"]},
        )
    elif target != start:
        operation["progress"] = max(0.0, min(1.0, (position - start) / (target - start)))


def _scan_view(runtime, equipment):
    view = ({"target": "sts", "crane_id": CRANE_ID, "view": "under_sts_spreader"}
            if equipment == "sts01" else
            {"target": "sts", "crane_id": STS_DEVICES[equipment], "view": "angled"}
            if equipment in STS_DEVICES else {"target": "trolley", "view": "under_trolley"})
    if equipment == "rtg" and (rig := sim_pointcloud.survey_rtg_path(runtime.stage)):
        view["device_path"] = rig
    runtime.set_view(dict(view, follow=True))


def _start_capture(runtime, equipment, range_m):
    if type(range_m) is not int or range_m not in sim_pointcloud.RANGES_M:
        raise ValueError("采集范围请选择 20、40 或 60 米。")
    if state(runtime, equipment)["busy"]:
        raise ValueError(f"请等待 {DEVICES[equipment]} 停稳后再采集点云。")
    sts = equipment in STS_DEVICES
    if message := sim_pointcloud.capture_unavailable(runtime.stage, equipment):
        raise ValueError(message)
    runtime._guard_manual("sts" if sts else "rtg", STS_DEVICES.get(equipment),
                          survey_owner=None if sts else "sim")
    job = runtime.job("sim_pointcloud", sim_pointcloud.capture(runtime.stage, runtime.project_root, range_m, equipment))
    identifier = job["operation_id"]
    runtime.sim_capture_id = identifier
    runtime.operations[identifier]["equipment"] = equipment


def start_ship_scan(runtime, crane=CRANE_ID):
    if crane == CRANE_ID:
        from .ship_scan_demo import run
        coroutine = run(runtime, runtime.stage)
    else:
        from .cad_ship_scan import run
        coroutine = run(runtime, runtime.stage, crane)

    job = runtime.job("ship_scan", coroutine)
    runtime.ship_scan_id = job["operation_id"]
    runtime.operations[runtime.ship_scan_id]["crane_id"] = crane


def start_sts_motion(runtime, positions, axis, target, equipment="sts01"):
    report = runtime.move_sts({"crane_id": STS_DEVICES[equipment], axis: target})
    speed = imported_sts.SPEEDS_M_PER_S[axis[:-2]] * imported_sts.SIM_AXIS_SPEED_FACTOR
    # Smoothstep peaks at 1.5 times the average speed. Give short jogs
    # multiple presented frames without reducing the speed of longer moves.
    duration = max(.45, 1.5 * abs(target - positions[axis]) / speed)
    identifier = runtime.operation(
        "sim_sts_motion", axis=axis, start=positions, target={**positions, axis: target},
        progress=0.0, controller_targets=report["targets"], duration_s=duration, elapsed_s=0.0,
    )
    setattr(runtime, _motion_slot(equipment), identifier)
    return runtime.operations[identifier]


def command(runtime, payload):
    equipment = payload.get("equipment", "rtg")
    if not isinstance(equipment, str) or equipment not in DEVICES:
        raise ValueError("请选择主 RTG、STS_01 或 STS_08。")
    sts = equipment in STS_DEVICES
    label = DEVICES[equipment]
    action = payload.get("action")
    if equipment == 'rtg' and isinstance(action, str) and action.startswith(('plc_', 'twin_')):
        from waigaoqiao_iecs_runtime import survey_layout
        from waigaoqiao_rtg220_live import uses_rtg220
        from .project_interfaces import load, survey_twin

        if not survey_layout(runtime.stage):
            raise ValueError('此调试入口用于外高桥 RTG06')
        prefix, command_name = action.split('_', 1)
        if uses_rtg220(runtime.stage) and prefix == 'plc':
            raise ValueError('当前 SIM 控制对象是 RTG_220。ZMQ 调试服务只连接 RTG06。')
        if prefix == 'plc' and command_name in {'start', 'connect', 'reconnect', 'stop', 'disconnect', 'physics_on', 'physics_off'}:
            from .plc_interface import control_plc_zmq

            result = control_plc_zmq(runtime, {'action': command_name}, load)
            runtime.survey_link_job = result.get('operation_id')
        elif prefix == 'twin' and command_name in {'start', 'simulate', 'monitor', 'stop'}:
            if command_name in {'start', 'simulate'} and getattr(runtime, 'survey_manual', None):
                raise ValueError('请先停止并释放当前 SIM 手动控制，再启动 Twin 驱动。')
            survey_twin(runtime, command_name)
        else:
            raise ValueError('无效的外高桥调试指令')
        return state(runtime, equipment)
    if action == "focus":
        view = {"target": "sts", "crane_id": label} if sts else {"target": "rtg"}
        if not sts and (rig := sim_pointcloud.survey_rtg_path(runtime.stage)):
            view["device_path"] = rig
        runtime.set_view(dict(view, view="angled", follow=True))
        return state(runtime, equipment)
    if action == "stop":
        if sts:
            stop_sts_motion(runtime, equipment)
            runtime.stop_equipment({"equipment": "sts", "crane_id": STS_DEVICES[equipment]})
        elif runtime.motion and runtime.motion["id"] == runtime.sim_motion_id:
            runtime._cancel_motion()
        if not sts and getattr(runtime, 'survey_manual', None):
            runtime.close_survey_manual()
        return state(runtime, equipment)
    if sts and action == "resume_sts":
        runtime.resume_sts(STS_DEVICES[equipment])
        return state(runtime, equipment)
    if action == "scan_view":
        _scan_view(runtime, equipment)
        return state(runtime, equipment)
    cad = imported_sts.cad_crane(runtime.stage, STS_DEVICES[equipment]) if sts else None
    if cad and action == "view_spreader_guides":
        runtime.set_view({"target": "spreader", "device_path": cad.GetPath().AppendPath("HongKongSpreader/spreader").pathString,
                          "view": "angled", "azimuth_deg": 175, "elevation_deg": 30,
                          "field_of_view_deg": 55, "follow": True})
        return state(runtime, equipment)
    if cad and action in {"lock_spreader", "unlock_spreader"}:
        runtime.set_sts_spreader_lock(action == "lock_spreader", STS_DEVICES[equipment])
        return state(runtime, equipment)
    if cad and action == "set_spreader_size":
        runtime.set_sts_spreader_size(payload.get("size_ft"), STS_DEVICES[equipment])
        return state(runtime, equipment)
    if action == "capture_pointcloud":
        _start_capture(runtime, equipment, payload.get("range_m"))
        return state(runtime, equipment)

    axis = payload.get("axis")
    if action not in ("move", "jog") or not isinstance(axis, str) or axis not in AXES:
        raise ValueError(f"请选择有效的 {label} 轴和调试动作。")
    positions, limits, moving, _ = _status(runtime, equipment)
    if axis not in limits:
        raise ValueError(f"{label} 不支持{AXES[axis]}调试。")
    if moving:
        raise ValueError(f"{label} 已在运动，请等待结束或停止当前调试动作。")
    if action == "jog":
        direction = payload.get("direction")
        if type(direction) is not int or direction not in (-1, 1):
            raise ValueError("请选择正向或负向点动。")
        target = positions[axis] + direction * JOG_STEP_M
    else:
        target = payload.get("target_m")
    lower, upper = limits[axis]
    if type(target) not in (int, float) or not lower <= target <= upper:
        raise ValueError(f"{AXES[axis]}目标须在 {lower:.3f} 到 {upper:.3f} m 的限位内。")
    if sts:
        start_sts_motion(runtime, positions, axis, target, equipment)
    else:
        result = runtime.rtg_move({axis: target}, simulation=True)
        runtime.sim_motion_id = result["operation_id"]
        runtime.operations[runtime.sim_motion_id]["axis"] = axis
    return state(runtime, equipment)
