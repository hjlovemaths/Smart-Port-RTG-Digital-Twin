"""Main-thread adapters for scene views, equipment motion and task queries."""

from __future__ import annotations

import asyncio
import builtins
import copy
import importlib
import math
import sys
import time
import weakref
from pathlib import Path
from typing import Any

from . import agent_api, imported_sts, runtime_catalog


RTG_ROOT = "/World/PortAndRTG/RTG_PRIMARY_DYNAMIC"
GANTRY = RTG_ROOT + "/ANIM_CTRL_RTG_GANTRY_TRAVEL"
TROLLEY = GANTRY + "/ANIM_CTRL_RTG_TROLLEY_TRAVEL"
HOIST = TROLLEY + "/ANIM_CTRL_RTG_HOIST_VERTICAL"
CAMERA_PATH = "/World/SmartPortAgent/ViewportCamera"
# In trolley space, below the upper rope anchors/platform (Z=8.81).
UNDER_TROLLEY_EYE = (2.55, -5.0, 8.0)
UNDER_TROLLEY_FOV_DEG = 110.0
CORE_TOOLS = {"get_agent_capabilities", "query_equipment_directory", "get_equipment_status", "get_current_tasks", "get_iecs_order_review", "list_viewpoints",
              "set_viewport_view", "switch_viewport_camera", "set_sts_axis_positions", "stop_equipment",
              "get_operation_status", "cancel_operation", "control_transfer_camera"}


def read_attr(prim, name, default=None):
    if prim:
        attr = prim.GetAttribute(name)
        if attr:
            value = attr.Get()
            if value is not None:
                return value
    return default


def existing_module(name):
    module = sys.modules.get(name)
    if module is not None:
        return module
    # Script Editor and the launcher can assign stable alternate module names.
    # This also runs in each motion frame. Kit has thousands of modules;
    # constructing a pathlib object for every filename stalls its main thread.
    basename = name + ".py"
    for value in tuple(sys.modules.values()):
        filename = getattr(value, "__file__", None)
        if filename and str(filename).replace("\\", "/").rsplit("/", 1)[-1] == basename:
            return value
    return None


def current_sts_panel(stage):
    panel = getattr(builtins, "_smart_port_sts_panel", None)
    return panel if panel is not None and panel.stage == stage and panel.controllers is not None else None


def iecs_runtime(stage):
    runtime = getattr(builtins, "_iecs_runtime", None)
    return runtime if runtime is not None and not runtime.closed and runtime.stage == stage else None


def simulation_status(module):
    if module is None:
        return {"running": False, "state": "IDLE"}
    result = module.get_simulation_status()
    simulation = getattr(module, "_simulation", None)
    result["running"] = bool(simulation and simulation._subscription is not None)
    return result


def sts_controllers(stage):
    pool = getattr(builtins, "_smart_port_sts_controller_pool", None)
    controllers = dict(pool["controllers"]) if pool and pool["stage"] == stage else {}
    panel = current_sts_panel(stage)
    if panel:
        controllers.update(panel.controllers)
    return {key: value for key, value in controllers.items() if not value.closed}


def auxiliary_rtg_motion(stage):
    key = id(stage)
    result = {}
    for name, prefix in (("rtg_pick_place_controller", "_PICK_SEQUENCE"), ("rtg_isaac_physics", "_RTG_ANIMATION")):
        module = existing_module(name)
        subscriptions = getattr(module, prefix + "_SUBSCRIPTIONS", {}) if module else {}
        states = getattr(module, prefix + "_STATES", {}) if module else {}
        result["slot_pick" if prefix == "_PICK_SEQUENCE" else "visual_animation"] = {
            "running": key in subscriptions, "state": copy.deepcopy(states.get(key))}
    return result


WORK_MODE_LABELS = {0: "未知", 1: "自动模式", 2: "辅助模式", 3: "远程手动", 4: "本地模式", 5: "维修模式"}


def rtg_work_mode(stage):
    """Report the received device mode, never infer it from local controls."""
    from datetime import datetime
    layer = stage.GetRootLayer() if hasattr(stage, "GetRootLayer") else None
    if layer and layer.customLayerData.get("smartPort", {}).get("liveRtg") == "RTG_220":
        from waigaoqiao_twin_driver import rtg220_work_mode

        return rtg220_work_mode(stage)
    status = stage.GetPrimAtPath("/World/LiveTwinState") if stage else None
    raw = read_attr(status, "rtg:workMode")
    try:
        code = int(raw) if not isinstance(raw, bool) and raw is not None else None
    except (TypeError, ValueError, OverflowError):
        code = None
    known = code in WORK_MODE_LABELS and code != 0
    module = existing_module("rtg_twin_state_receiver")
    receiver = getattr(module, "_receiver", None)
    thread = getattr(receiver, "_thread", None)
    stopping = getattr(receiver, "_stop_event", None)
    running = bool(thread and thread.is_alive() and not (stopping and stopping.is_set()))
    simulated = simulation_status(existing_module("rtg_simulation_driver"))["running"]
    timestamp = read_attr(status, "rtg:lastTwinTimestampUtc")
    applied = read_attr(status, "rtg:lastAppliedUnix")
    now = time.time()
    def age(value):
        try:
            value = float(value)
            return now-value if math.isfinite(value) and value > 0 else None
        except (TypeError, ValueError):
            return None
    ages = [age(applied)]
    if running:
        ages.append(age(getattr(receiver, "latest_state_at", None)))
    source_age = None
    if timestamp:
        try:
            parsed = datetime.fromisoformat(str(timestamp).replace("Z", "+00:00"))
            if parsed.tzinfo is not None:
                source_age = now-parsed.timestamp()
                ages.append(source_age)
        except (TypeError, ValueError, OverflowError):
            pass
    fresh = bool(ages and all(value is not None and -5 <= value <= 5 for value in ages))
    source = "simulation" if simulated else "live" if running else "snapshot"
    state = ("unknown" if not known else "simulation" if simulated and fresh else
             "receiver_stopped" if not running else "current" if fresh else "stale")
    return {"rtgName": read_attr(status, "rtg:rtgName"),
            "workMode": code, "label": WORK_MODE_LABELS.get(code, "未知"),
            "known": known, "is_current": state == "current", "state": state,
            "source": source, "receiver_running": running,
            "lastTwinTimestampUtc": timestamp, "lastAppliedUnix": applied,
            "age_seconds": max(0, max(v for v in ages if v is not None)) if any(v is not None for v in ages) else None,
            "freshness_limit_seconds": 5}


def current_tasks(stage):
    status = stage.GetPrimAtPath("/World/LiveTwinState")
    fields = ("taskId", "taskState", "taskType", "workType", "operationState", "visualPhase",
              "startPos", "endPos", "sourcePos", "targetPos", "containerNo", "containerType",
              "bayMap", "currentBayId", "inventoryMode", "inventorySyncState", "inventorySyncReason",
              "lastTwinTimestampUtc", "rtgName", "runinfo")
    rtg = {field: read_attr(status, "rtg:" + field) for field in fields}
    rtg["work_mode"] = rtg_work_mode(stage)
    rtg["available"] = bool(status and rtg["taskId"])
    simulator = existing_module("rtg_simulation_driver")
    sim_status = simulation_status(simulator)
    panel = current_sts_panel(stage)
    task = panel.unload_task if panel else None
    sts = {"available": bool(task)}
    if task:
        sts.update({"task_type": type(task).__name__, "phase": task.phase,
                    "paused": bool(task.paused or task.c.stopped), "finished": bool(task.finished),
                    "elapsed_seconds": float(task.elapsed), "crane_id": task.c.path.rsplit("/", 1)[-1],
                    "delivering_to_yard": bool(task.delivering)})
        if getattr(task, "delivery", None):
            sts["delivery_phase"] = task.delivery.phase
    iecs = iecs_runtime(stage)
    iecs_status = {"running": False}
    if iecs:
        snapshot = iecs.engine.snapshot()
        iecs_status = {key: value for key, value in snapshot.items() if key in {
            "name", "simulation_time", "paused", "speed", "orders", "vehicles", "alarms", "reservations", "equipment", "mode", "dispatch"}}
        iecs_status.update(running=True, error=iecs.last_error, mixed_pending=list(iecs.mixed_pending))
        cached = getattr(iecs,"cached",{})
        for key in ("port_available", "full_port_available", "port_equipment", "port_vessels",
                    "survey_batches", "survey_batch_scenario", "survey_batch_active"):
            if key in cached:iecs_status[key]=cached[key]
        if iecs.external:
            iecs_status.update(mode="external",external=iecs.external.snapshot())
    transfer_module=existing_module("ship_to_yard_transfer")
    transfer=transfer_module.active_task(stage) if transfer_module else None
    reverse=transfer and transfer.plan.get('direction')=='yard_to_ship'
    return {"ship_to_yard":transfer.summary() if transfer and not reverse else {"status":"idle"},"yard_to_ship":transfer.summary() if reverse else {"status":"idle"},"rtg": rtg, "rtg_simulation": sim_status, "rtg_auxiliary_motion": auxiliary_rtg_motion(stage), "sts": sts, "iecs": iecs_status,
            "note": "RTG attributes are the last received snapshot; its timestamp may be old. All commands here affect the digital scene only."}


class SceneRuntime:
    supports_plc_ownership = True

    def __init__(self, project_root, notify=None):
        registry = getattr(builtins, "_smart_port_agent_scene_runtimes", None)
        if registry is None:
            registry = weakref.WeakSet()
            builtins._smart_port_agent_scene_runtimes = registry
        registry.add(self)
        self.project_root = Path(project_root)
        self.notify = notify or (lambda event: None)
        self.stage = None
        self._rtg220_sim_control = None
        self.motion = None
        self.sim_motion_id = None
        self.sim_sts_motion_id = None
        self.sim_sts08_motion_id = None
        self.sim_capture_id = None
        self.ship_scan_id = None
        self.yard_scan_id = None
        self.operations = {}
        self.jobs = {}
        self.sequence = 0
        self.follow = None
        self.follow_viewport = None
        self._equipment_follow_bounds = None
        self._follow_iecs_order = None
        self._iecs_truck_bound = None
        self.camera_viewport = None
        self.camera_layer = None
        self.previous_camera = None
        self.active_view = None
        self.camera_preview = None
        self.dataset = None
        self.replay_dataset = None
        self.sts_statistics = None
        self.sts_analysis_report = None
        self.dataset_reports = []
        self.camera_lens_signature = None
        self.owned_sts = {}
        self.transfer_task = None
        self.transfer_camera = None
        self.transfer_camera_error = None
        self.last_tick = time.monotonic()

    def _sim_rtg220(self):
        from waigaoqiao_rtg220_live import RTG220SimControl

        controller = self._rtg220_sim_control
        if controller is None or controller.stage != self.stage:
            controller = self._rtg220_sim_control = RTG220SimControl(self.stage)
        return controller

    def bind(self, stage):
        if self.stage != stage:
            self.release()
            self.stage = stage

    def operation(self, kind, **values):
        self.sequence += 1
        identifier = f"agent-{self.sequence}"
        self.operations[identifier] = {"operation_id": identifier, "kind": kind, "status": "running", **values}
        while len(self.operations) > 40:
            oldest = next((key for key, item in self.operations.items() if item["status"] != "running"), None)
            if oldest is None:
                break
            self.operations.pop(oldest)
        return identifier

    def job(self, kind, coroutine):
        if any(not task.done() for task in self.jobs.values()):
            coroutine.close()
            raise ValueError("A background operation is still running; wait or cancel it first")
        identifier = self.operation(kind)

        async def run():
            try:
                result = await coroutine
                self.operations[identifier].update(status="completed", result=result)
            except asyncio.CancelledError:
                self.operations[identifier]["status"] = "cancelled"
            except Exception as exc:
                self.operations[identifier].update(status="failed", error=str(exc))
            self.notify({"kind": "tool_result", "name": kind, "result": dict(self.operations[identifier])})

        self.jobs[identifier] = asyncio.ensure_future(run())
        return dict(self.operations[identifier])

    def _guard_manual(self, equipment, crane_id=None, *, allow_truck_driver=False, allow_rtg_driver=False, allow_sts_driver=False, allow_iecs=False, allow_ship_scan=False, allow_sts_panel=False, survey_owner=None):
        scanner = sys.modules.get(__package__ + ".cad_ship_scan")
        if equipment == "sts" and not allow_ship_scan and scanner and scanner.active_controller(self.stage, crane_id):
            raise ValueError("激光 110 正在扫贝，请等待完成或先停止扫描。")
        driver=getattr(builtins,'_smartport_truck_driver',None)
        if driver and not driver.closed and not allow_truck_driver:raise ValueError('驾驶员正在使用01号集卡，设备作业暂不可操作')
        rtg_driver=getattr(builtins,'_smartport_rtg_driver',None)
        if rtg_driver and not rtg_driver.closed and equipment=='rtg' and not allow_rtg_driver:
            raise ValueError('RTG司机正在操作设备，请先退出RTG驾驶模式')
        sts_driver=getattr(builtins,'_smartport_sts_driver',None)
        if sts_driver and not sts_driver.closed and equipment=='sts' and (not crane_id or crane_id=='STS_01') and not allow_sts_driver:
            raise ValueError('STS司机正在操作STS_01，请先退出驾驶模式')
        sts_hoist = None
        if equipment == "sts" and crane_id in (None, "STS_01") and hasattr(self.stage, "GetPrimAtPath"):
            cad = imported_sts.cad_crane(self.stage, "STS_01")
            path = cad.GetPath().AppendPath("HongKongSpreader/spreader") if cad else "/World/STSControls/STS_01/Gantry/Trolley/Hoist"
            sts_hoist = self.stage.GetPrimAtPath(path)
        if equipment=='sts' and (not crane_id or crane_id=='STS_01') and not allow_sts_driver and read_attr(sts_hoist,'smartport:stsDriverHeldCargo',''):
            raise ValueError('STS_01仍有闭锁箱子，请由STS司机落稳开锁后再启动其他作业')
        held=read_attr(self.stage.GetPrimAtPath(HOIST),'smartport:rtgDriverHeldCargo','') if hasattr(self.stage,'GetPrimAtPath') else ''
        if equipment=='rtg' and held and not (allow_truck_driver or allow_rtg_driver):
            raise ValueError('RTG仍有闭锁箱子，请由RTG司机落稳开锁后再启动其他控制')
        transfer_module=existing_module('ship_to_yard_transfer')
        transfer=transfer_module.active_task(self.stage) if transfer_module else None
        if transfer and (equipment=='rtg' or not crane_id or transfer.c.path.endswith('/'+crane_id)):
            raise ValueError('船舶与堆场搬运演示持有设备，请先查询任务并复位后再手动操作')
        if equipment == "rtg" and any(item["status"] == "running" and item["kind"] == "lidar_positions" for item in self.operations.values()):
            raise ValueError("A multi-position LiDAR capture owns the RTG; wait or cancel it first")
        capture = self.operations.get(self.sim_capture_id)
        if capture and capture["status"] == "running":
            captured_equipment = capture.get("equipment", "rtg")
            if equipment == "rtg" and captured_equipment == "rtg":
                raise ValueError("正在采集主 RTG 点云，请等待采集完成。")
            if equipment == "sts" and captured_equipment in ("sts01", "sts08"):
                captured_crane = "STS_" + captured_equipment[-2:]
                if crane_id in (None, captured_crane):
                    raise ValueError(f"正在采集 {captured_crane} 点云，请等待采集完成。")
        iecs = iecs_runtime(self.stage)
        if not allow_iecs and iecs:
            if getattr(iecs, "external", None):
                raise ValueError("真实 IECS 已接管设备，请在 IECS 工作台关闭接入后再调试。")
            batch = getattr(iecs, "batch", None)
            batch_crane = getattr(batch, "crane", "STS_01")
            batch_cranes = getattr(batch, "cranes", (batch_crane,))
            if batch and (equipment != "sts" or crane_id is None or crane_id in batch_cranes):
                raise ValueError("外高桥 IECS 联动已占用当前设备，请先复位演示。")
            if not batch and any(order["status"] != "completed" for order in iecs.engine.orders.values()):
                raise ValueError("IECS 调度还有未完成任务，请等待任务完成或复位后再操作设备。")
        panel = current_sts_panel(self.stage)
        task = panel.unload_task if panel else None
        if task and not task.finished and (equipment == "rtg" or task.c.path.endswith("/" + str(crane_id))):
            raise ValueError("An STS task owns this equipment. Finish or explicitly reset it before manual movement.")
        if panel and equipment == "sts" and not allow_sts_panel:
            cad_controllers = (controller for name, controller in panel.controllers.items()
                               if crane_id in (None, name) and isinstance(controller, imported_sts.Controller))
            if any(not allow_iecs or c.state != c.targets or c.guides_moving or c.spreader_moving
                   for c in cad_controllers):
                raise ValueError("岸桥由 Kit 岸桥控制面板操作，请先停稳并关闭该面板。")
        if equipment == "rtg":
            from waigaoqiao_rtg_control import active_control

            survey = active_control(self.stage)
            if survey and survey.owner != (survey_owner or getattr(self, 'survey_control_owner', None)):
                raise ValueError('RTG06 已由 ZMQ 或 Twin 调试接管，请先断开该链路')
            if getattr(builtins, "_SMART_PORT_RTG_PLC_CONTROL_ACTIVE", False) and not getattr(self, "plc_driver_owner", False):
                raise ValueError("ZMQ PLC control owns the RTG. Disable sim_physics if enabled, then send ctr_sw_set=0 before another controller takes over.")
            if any(item["running"] for item in auxiliary_rtg_motion(self.stage).values()):
                raise ValueError("An RTG slot-pick or visual animation owns the axes. Wait or stop_equipment before issuing another movement.")
            if simulation_status(existing_module("rtg_simulation_driver"))["running"]:
                raise ValueError("The RTG simulator is active. Stop it before manual movement.")
            driver = getattr(builtins, "_smart_port_rtg_panel_facing_driver", None)
            if driver and driver._current_stage() == self.stage and driver._subscription is not None:
                raise ValueError("The TwinState/simulation driver is updating the RTG. Stop that driver before manual movement.")
            if getattr(builtins, "_SMART_PORT_RTG_REMOTE_MANUAL_ACTIVE", False):
                raise ValueError("Gamepad manual mode owns the RTG. Stop gamepad mode before Agent movement.")

    def rtg_move(self, arguments, bay=False, *, simulation=False):
        from waigaoqiao_runtime import is_waigaoqiao_kit

        surveyed = is_waigaoqiao_kit(self.stage)
        if surveyed and (not simulation or bay):
            raise ValueError("外高桥场景的 RTG06 使用独立驾驶页，请在 RTG06 驾驶页操作。")
        self._guard_manual("rtg", survey_owner='sim' if surveyed else None)
        if surveyed:
            from waigaoqiao_rtg220_live import uses_rtg220
        if surveyed and uses_rtg220(self.stage):
            controller = self._sim_rtg220()
            limits = controller.limits
        elif surveyed:
            from waigaoqiao_rtg_control import SurveyControl

            controller = getattr(self, 'survey_manual', None) or SurveyControl(self.stage, 'sim')
            limits = controller.limits
        else:
            import rtg_live_control as live

            controller = live.RTGController(self.stage, simulation=True) if simulation else live.RTGController(self.stage)
            limits = live.GANTRY_SOFT_LIMITS, live.TROLLEY_SOFT_LIMITS, live.HOIST_SOFT_LIMITS
        axes_names = ('gantry_m', 'trolley_m', 'hoist_m')
        start = dict(zip(axes_names, controller.get_positions()))
        end = dict(start)
        for key in end:
            if key in arguments:
                end[key] = arguments[key]
        if bay:
            from yard_coordinate_mapping import bay_id_position_m

            bay_id_position_m(arguments["bay_id"], arguments.get("anchor", "center"))
            end["gantry_m"] = live.gantry_usd_to_actual(live.gantry_bay_id_to_usd(arguments["bay_id"], arguments.get("anchor", "center")))
        for key, (low, high) in zip(axes_names, limits):
            if (key in arguments or bay and key == "gantry_m") and not low <= end[key] <= high:
                raise ValueError(f"{key} must be between {low:.3f} and {high:.3f}")
        if surveyed:
            controller.claim()
            self.survey_manual = controller
        self._cancel_motion()
        identifier = self.operation("rtg_motion", start=start, target=end, duration_s=arguments.get("duration_s", 3.0), progress=0.0)
        axes = {"gantry_m"} if bay else set(arguments) & end.keys()
        self.motion = {"id": identifier, "controller": controller, "start": start, "end": end,
                       "axes": axes, "simulation": simulation, "surveyed": surveyed,
                       "elapsed": 0.0, "duration": arguments.get("duration_s", 3.0)}
        return {**self.operations[identifier], "requested_bay": arguments.get("bay_id"),
                "message": "Motion started. Poll get_operation_status to confirm arrival. USD visualization only."}

    def _cancel_motion(self):
        if self.motion:
            self.operations[self.motion["id"]]["status"] = "cancelled"
            self.motion = None

    def close_survey_manual(self):
        if getattr(self, 'survey_manual', None):
            self._cancel_motion()
            self.survey_manual.close()
            self.survey_manual = None

    def tick(self, stage, dt=None):
        now = time.monotonic()
        dt = min(.1, max(0., now - self.last_tick if dt is None else float(dt)))
        self.last_tick = now
        self.bind(stage)
        if stage is None:
            return
        if self.transfer_task and not self.transfer_task.closed:
            try:
                was_finished=self.transfer_task.finished
                self.transfer_task.tick(dt)
                if not was_finished and self.transfer_task.finished:
                    result=self.transfer_task.summary()
                    text=(f"仿真装船完成：{result['source_location']} 已由RTG、集卡和{result['crane_id']}运至船上 {result['target_location']}。" if result.get('direction')=='yard_to_ship' else
                          f"仿真搬运完成：船箱 {result['source_location']} 已由岸桥、集卡和RTG移至 {result['target_bay']} 第{result['target_row']}排第{result['target_tier']}层。")
                    if result.get('delivery_mode')=='quay':
                        text=f"两箱运输仿真完成：同一辆集卡已将两只箱运到{result['crane_id']}，车上保留两箱等待岸桥交接。"
                    if result.get('double20'):
                        targets='；'.join(f"{p['target_bay']} 第{p['target_row']}排第{p['target_tier']}层" for p in result['containers'])
                        text='双20仿真完成：两只箱已由RTG逐箱放到 '+targets+'，集卡已返场。'
                    self.notify({'kind':'simulation_task_complete','text':text})
            except Exception as error:
                self.transfer_task.fail(error)
                self.notify({'kind':'status','text':'演示暂停：'+str(error)})
        if self.transfer_camera and not self.transfer_camera.closed:
            try:self.transfer_camera.tick(dt)
            except Exception as error:
                self.transfer_camera_error=str(error);self.transfer_camera.close('error')
                self.notify({'kind':'status','text':'自动镜头已停止，搬运继续：'+str(error)})
        if self.motion:
            motion = self.motion
            try:
                surveyed = motion.get('surveyed', False)
                self._guard_manual("rtg", survey_owner='sim' if surveyed else None)
                motion["elapsed"] += dt
                fraction = min(1.0, motion["elapsed"] / motion["duration"])
                alpha = fraction * fraction * (3.0 - 2.0 * fraction)
                for axis in motion["axes"]:
                    start, target = motion["start"][axis], motion["end"][axis]
                    value = start + (target - start) * alpha
                    setter = {"gantry_m": "set_gantry", "trolley_m": "set_trolley", "hoist_m": "set_hoist"}[axis]
                    # SIM targets already passed the soft-limit check. Recover
                    # smoothly when a previous controller left an axis outside it.
                    if surveyed or not motion["simulation"]:
                        setter += "_safe"
                    getattr(motion["controller"], setter)(value)
                operation = self.operations[motion["id"]]
                operation["progress"] = fraction
                if fraction >= 1:
                    if surveyed and any(abs(actual - target) > 1e-5 for actual, target in
                                        zip(motion['controller'].get_positions(), motion['end'].values())):
                        raise ValueError('RTG 的行程或交接面联锁阻止到达所选位置')
                    operation.update(status="completed", positions_m=dict(zip(("gantry_m", "trolley_m", "hoist_m"), motion["controller"].get_positions())))
                    self.motion = None
                    self.notify({"kind": "tool_result", "name": "rtg_motion_complete", "result": dict(operation)})
            except Exception as exc:
                self.operations[motion["id"]].update(status="failed", error=str(exc))
                self.motion = None
                self.notify({"kind": "tool_result", "name": "rtg_motion_failed", "result": dict(self.operations[motion["id"]])})
        if self.sim_sts_motion_id or self.sim_sts08_motion_id:
            from .sim_workbench import update_sts_motion

            update_sts_motion(self)
            update_sts_motion(self, "sts08")
        panel = current_sts_panel(stage)
        scanner = sys.modules.get(__package__ + ".cad_ship_scan")
        driver = getattr(builtins, "_smartport_sts_driver", None)
        for key, controller in tuple(self.owned_sts.items()):
            if controller.closed:
                self.owned_sts.pop(key)
            elif self.transfer_task and not self.transfer_task.closed and controller is self.transfer_task.c:
                continue
            elif scanner and scanner.active_controller(stage, key) is controller:
                continue
            elif driver and not driver.closed and driver.controller is controller:
                continue
            elif isinstance(controller, imported_sts.Controller) and (controller.state != controller.targets or controller.guides_moving or controller.spreader_moving):
                try:
                    self._guard_manual("sts", key)
                except ValueError:
                    controller.hold()
                operation_id = self.sim_sts_motion_id if key == 'STS_01' else self.sim_sts08_motion_id
                operation = self.operations.get(operation_id, {})
                sim_axes = operation.get('status') == 'running' and operation.get('controller_targets') == controller.targets
                if sim_axes:
                    axis = operation["axis"]
                    start, target = operation["start"][axis], operation["target"][axis]
                    operation["elapsed_s"] += dt
                    fraction = min(1., operation["elapsed_s"] / operation["duration_s"])
                    blend = fraction * fraction * (3. - 2. * fraction)
                    position = target if fraction >= 1. else start + (target - start) * blend
                    controller.tick(dt, axis_sample=(axis[:-2], position))
                else:
                    controller.tick(dt)
            elif panel is None or controller not in panel.controllers.values():
                controller.tick(dt)
        if self.follow and str(getattr(self.follow_viewport, 'camera_path', '')) == '/World/ProductionMonitorCamera':
            self.follow = self.follow_viewport = self._follow_iecs_order = None
        if self.follow:
            try:
                order = None
                selected = self._follow_iecs_order
                if selected is not None:
                    runtime, order = self._iecs_order(self.follow)
                    identity = self._iecs_follow_identity(runtime, order)
                    same_order = selected == identity if isinstance(selected, tuple) else selected is identity
                    if not same_order:
                        raise ValueError("所选 IECS 订单已重置")
                self._apply_view(self.follow, self.follow_viewport)
                if order is not None and order["status"] in {"completed", "failed", "cancelled"}:
                    self.follow = self.follow_viewport = self._follow_iecs_order = None
            except Exception as exc:
                self.follow = self.follow_viewport = self._follow_iecs_order = None
                self.notify({"kind": "status", "text": f"Camera following stopped: {exc}"})

    def equipment_status(self, args, *, simulation=False):
        import rtg_live_control as live
        from waigaoqiao_runtime import is_waigaoqiao_kit

        kit_site = is_waigaoqiao_kit(self.stage)
        result = {}
        want_rtg = args.get("equipment", "all") in {"all", "rtg"}
        if want_rtg and kit_site:
            from waigaoqiao_rtg220_live import DEVICE, RIG, uses_rtg220

            if simulation and uses_rtg220(self.stage):
                controller = self._sim_rtg220()
                axes = read_attr(self.stage.GetPrimAtPath(RIG), "smartPort:liveAxesM")
                keys = ("gantry_m", "trolley_m", "hoist_m")
                result["rtg"] = {"device_id": DEVICE, "positions_m": dict(zip(keys, axes if axes is not None else controller.get_positions())),
                                 "limits": dict(zip(keys, controller.limits))}
            elif uses_rtg220(self.stage):
                axes = read_attr(self.stage.GetPrimAtPath(RIG), "smartPort:liveAxesM")
                positions = dict(zip(("gantry_m", "trolley_m", "hoist_m"), axes)) if axes is not None else {}
                result["rtg"] = {"device_id": DEVICE, "available": bool(positions),
                                 "positions_m": positions, "work_mode": rtg_work_mode(self.stage)}
            else:
                from rtg06_driver_runtime import survey_rtg06_status

                site_status = survey_rtg06_status(self.stage)
                result["rtg"] = dict(site_status, device_id="RTG_06",
                                     positions_m={axis+"_m": site_status[axis+"_m"] for axis in ("gantry", "trolley", "hoist")},
                                     limits={axis+"_m": limits for axis, limits in site_status["limits_m"].items()})
        elif want_rtg:
            try:
                from pxr import UsdPhysics
                positions = {}
                trolley_from_usd = live.trolley_usd_to_sim if simulation else live.trolley_usd_to_actual
                hoist_from_usd = live.hoist_usd_to_sim if simulation else live.hoist_usd_to_actual
                for key, joint_path, converter in (("gantry_m", live.GANTRY_JOINT_PATH, live.gantry_usd_to_actual),
                                                    ("trolley_m", live.TROLLEY_JOINT_PATH, trolley_from_usd),
                                                    ("hoist_m", live.HOIST_JOINT_PATH, hoist_from_usd)):
                    joint = UsdPhysics.PrismaticJoint.Get(self.stage, joint_path)
                    if not joint: raise ValueError(f"Missing RTG joint: {joint_path}")
                    value = UsdPhysics.DriveAPI.Get(joint.GetPrim(), UsdPhysics.Tokens.linear).GetTargetPositionAttr().Get()
                    positions[key] = float(converter(float(value or 0)))
                front = self.stage.GetPrimAtPath(live.SPREADER_FRONT_TELESCOPE_PATH)
                rear = self.stage.GetPrimAtPath(live.SPREADER_REAR_TELESCOPE_PATH)
                size = None
                if front and rear:
                    value = read_attr(front, "xformOp:translate:" + live.SPREADER_LIVE_TELESCOPE_OP_SUFFIX, (0, 0, 0))
                    offset = max(0.0, min(live.SPREADER_TELESCOPE_TRAVEL_M, float(value[1])))
                    size = 40.0 - 20.0 * offset / live.SPREADER_TELESCOPE_TRAVEL_M
                result["rtg"] = {"positions_m": positions,
                                 "spreader_size_ft": size,
                                 "limits": {"gantry_m": live.GANTRY_SOFT_LIMITS, "trolley_m": live.TROLLEY_SOFT_LIMITS, "hoist_m": live.HOIST_SOFT_LIMITS},
                                 "motion": self.operations.get(self.motion["id"]) if self.motion else None}
            except Exception as exc:
                result["rtg"] = {"available": False, "error": str(exc)}
            result["rtg"]["work_mode"] = rtg_work_mode(self.stage)
        if args.get("equipment", "all") in {"all", "sts"}:
            from sts_control import INITIAL, LIMITS
            root = self.stage.GetPrimAtPath("/World/STSControls")
            controllers = sts_controllers(self.stage)
            result["sts"] = []
            for prim in root.GetChildren() if root else []:
                name = prim.GetName()
                if imported_sts.cad_crane(self.stage, name) or args.get("crane_id") not in (None, name):
                    continue
                controller = controllers.get(name)
                offset = read_attr(prim, "sts:upperOffset", (0, 0, 0))
                limits = dict(LIMITS, gantry=(read_attr(prim, "sts:gantryMin"), read_attr(prim, "sts:gantryMax")),
                              hoist=(LIMITS["hoist"][0], LIMITS["hoist"][1] + float(offset[2])))
                limits["trolley"] = (LIMITS["trolley"][0], LIMITS["trolley"][1] + 17.32 * (read_attr(prim,"sts:boomLengthScale",1.0)-1))
                home = dict(INITIAL, hoist=INITIAL["hoist"]+read_attr(prim,"sts:raisedHomeOffset",0.0))
                limits = controller.limits if controller else limits
                result["sts"].append({"crane_id": name, "positions": dict(controller.state) if controller else home,
                                      "targets": dict(controller.targets) if controller else dict(home), "limits": limits,
                                      "hoist_axis_increases_upward": True, "hoist_lowest_m": limits["hoist"][0],
                                      "hoist_highest_m": limits["hoist"][1],
                                      "stopped": controller.stopped if controller else False,
                                      "park_hoist": controller.park_hoist if controller else 7.7 + float(offset[2]),
                                      "units": "local scene control metres; boom degrees"})
            imported_root = self.stage.GetPrimAtPath(imported_sts.CRANE_ROOT)
            imported_cranes = imported_root.GetChildren() if imported_root else ()
            for imported in imported_cranes:
                if args.get("crane_id") not in (None, imported.GetName()) or not imported_sts.cad_crane(self.stage, imported.GetName()):
                    continue
                crane_id = imported.GetName()
                controller = self.owned_sts.get(crane_id)
                positions = imported_sts.positions(imported)
                result["sts"].append({
                    "crane_id": crane_id, "positions": positions,
                    "targets": dict(controller.targets) if controller else dict(positions),
                    "limits": imported_sts.limits(imported),
                    "hoist_axis_increases_upward": True,
                    "hoist_lowest_m": imported_sts.limits(imported)["hoist"][0],
                    "hoist_highest_m": imported_sts.limits(imported)["hoist"][1],
                    "stopped": bool(controller and controller.stopped),
                    "guide_flaps": self.sts_guide_state(crane_id),
                    "units": "metres; gantry and trolley relative to CAD home; hoist is spreader bottom height, upward positive",
                })
        return result

    def sts_guide_state(self, crane=imported_sts.CRANE_ID):
        iecs = iecs_runtime(self.stage)
        batch = getattr(iecs, "batch", None)
        managed = getattr(iecs, "port_sts", {}).get(crane)
        if batch:
            actor = batch.actors.get(crane)
            if actor:
                managed = actor.controller
        panel = current_sts_panel(self.stage)
        panel_controller = panel.controllers.get(crane) if panel else None
        controller = managed or self.owned_sts.get(crane) or panel_controller
        return {
            "angle_deg": getattr(controller, "guide_angle", 0.0),
            "target_deg": getattr(controller, "guide_target", 0.0),
            "moving": bool(getattr(controller, "guides_moving", False)),
            "size_moving": bool(getattr(controller, "spreader_moving", False)),
            "size_ready": getattr(controller, "spreader_ready", True),
            "size_ft": getattr(controller, "spreader_size_ft", 20),
            "iecs_owned": managed is not None,
        }

    def _set_cad_spreader(self, crane, operation):
        self._guard_manual("sts", crane)
        if self.sts_guide_state(crane)["iecs_owned"]:
            raise ValueError("请先复位 IECS 作业，释放这台岸桥的仿真姿态。")
        controller = self.owned_sts.get(crane)
        created = controller is None
        if created:
            controller = imported_sts.Controller(self.stage, crane)
        try:
            if controller.state != controller.targets:
                raise ValueError(f"请等待 {crane} 停稳后再操作吊具。")
            operation(controller)
        except Exception:
            if created:
                controller.close()
            raise
        if created:
            self.owned_sts[crane] = controller

    def set_sts_spreader_lock(self, locked, crane=imported_sts.CRANE_ID):
        self._set_cad_spreader(crane, lambda controller: controller.set_spreader_lock(locked))

    def set_sts_spreader_size(self, size_ft, crane=imported_sts.CRANE_ID):
        if type(size_ft) is not int or size_ft not in (20, 40):
            raise ValueError("吊具尺型只能为 20 或 40 尺。")
        self._set_cad_spreader(crane, lambda controller: controller.set_spreader_size(size_ft, smooth=True))

    def move_sts(self, args):
        crane = args["crane_id"]
        self._guard_manual("sts", crane)
        values = {key: args[source] for source, key in (("gantry_m", "gantry"), ("trolley_m", "trolley"), ("hoist_m", "hoist"), ("boom_deg", "boom")) if source in args}
        if crane == imported_sts.CRANE_ID or imported_sts.cad_crane(self.stage, crane):
            if self.sts_guide_state(crane)["iecs_owned"]:
                raise ValueError("请先复位 IECS 作业，释放这台岸桥的仿真姿态。")
            if args.get("park_for_luffing") or "boom" in values:
                raise ValueError(f"{crane} 不支持俯仰。")
            controller = self.owned_sts.get(crane)
            created = controller is None
            if controller is None:
                controller = imported_sts.Controller(self.stage, crane)
            try:
                direction = args.get("hoist_direction")
                if direction:
                    current = controller.state["hoist"]
                    requested = (current + args["hoist_distance_m"] * (1 if direction == "raise" else -1)
                                 if "hoist_distance_m" in args else values["hoist"])
                    delta = requested - current
                    if (direction == "raise" and delta < -1e-6) or (direction == "lower" and delta > 1e-6):
                        raise ValueError(f"{crane} 当前吊具轴值 {current:.2f} 米，目标方向与请求不符。")
                    values["hoist"] = requested
                controller.command(**values)
            except Exception:
                if created:
                    controller.close()
                raise
            if created:
                self.owned_sts[crane] = controller
            return {"crane_id": crane, "status": "moving" if controller.targets != controller.state else "completed",
                    "positions": dict(controller.state), "targets": dict(controller.targets)}
        from sts_control import shared_sts_controller

        existed = crane in sts_controllers(self.stage)
        controller = shared_sts_controller(self.stage, crane)
        self.owned_sts[crane] = controller
        if args.get("park_for_luffing"):
            values = {"trolley": -8.0, "hoist": controller.park_hoist}
        try:
            direction = args.get("hoist_direction")
            if direction:
                current = controller.state["hoist"]
                requested = (current + args["hoist_distance_m"] * (1 if direction == "raise" else -1)
                             if "hoist_distance_m" in args else values["hoist"])
                delta = requested - current
                if (direction == "raise" and delta < -1e-6) or (direction == "lower" and delta > 1e-6):
                    required_direction = "上升" if delta > 0 else "下降"
                    raise ValueError(f"{crane} 当前吊具轴值 {current:.2f} 米，到 {requested:.2f} 米需要{required_direction}。")
                lower, upper = controller.limits["hoist"]
                if math.isclose(requested, lower, rel_tol=0, abs_tol=1e-6):
                    requested = lower
                elif math.isclose(requested, upper, rel_tol=0, abs_tol=1e-6):
                    requested = upper
                values["hoist"] = requested
            controller.command(**values)
        except Exception:
            if not existed:
                controller.close()
                self.owned_sts.pop(crane, None)
            raise
        return {"crane_id": crane, "status": "moving", "positions": dict(controller.state), "targets": dict(controller.targets),
                "message": "Command accepted; existing speed limits and boom interlocks apply. Poll get_equipment_status for arrival."}

    def resume_sts(self, crane):
        self._guard_manual("sts", crane, allow_sts_driver=True)
        controller = self.owned_sts.get(crane) or sts_controllers(self.stage).get(crane)
        if controller is None or controller.closed or not controller.stopped:
            return
        driver = getattr(builtins, "_smartport_sts_driver", None)
        if driver and not driver.closed and driver.controller is controller:
            driver.hold()
        else:
            controller.hold()
        controller.resume()

    def stop_equipment(self, args):
        target = args["equipment"]
        scanner = sys.modules.get(__package__ + ".cad_ship_scan")
        if target in {"sts", "all"} and scanner:
            active = scanner.active_controller(self.stage, args.get("crane_id"))
            if active:
                active.hold()
        selected = args.get("crane_id")
        if target in {"sts", "all"}:
            for crane, controller in self.owned_sts.items():
                if isinstance(controller, imported_sts.Controller) and selected in (None, crane):
                    controller.hold()
            if target == "sts" and selected and imported_sts.cad_crane(self.stage, selected):
                return {"status": "stopped", "equipment": target, "crane_id": selected, "usd_only": True}
        transfer_module=existing_module('ship_to_yard_transfer')
        transfer=transfer_module.active_task(self.stage) if transfer_module else None
        if transfer and (target in ('all','rtg') or not args.get('crane_id') or transfer.plan['crane_id']==args['crane_id']):transfer.pause()
        if target in {"rtg", "all"}:
            plc = getattr(builtins, "_smart_port_rtg_plc_scene_driver", None)
            if plc is not None:
                plc.disarm("agent_stop_equipment")
            self._cancel_motion()
            simulation = existing_module("rtg_simulation_driver")
            if simulation:
                simulation.stop_simulation()
            stop_live = getattr(builtins, "_smart_port_rtg_twin_stop_live_driver", None)
            if callable(stop_live):
                stop_live()
            physics = existing_module("rtg_isaac_physics")
            pick = existing_module("rtg_pick_place_controller")
            if pick: pick.stop_pick_sequence(self.stage)
            if physics:
                physics.stop_rtg_animation(self.stage)
        panel = current_sts_panel(self.stage)
        if panel and panel.unload_task and (target in {"all", "rtg"} or not args.get("crane_id") or panel.unload_task.c.path.endswith("/" + args["crane_id"])):
            panel.unload_task.paused = True
            panel.unload_task.c.stop()
            panel.unload_task._agent_stop_cancelled_targets = True
        if target in {"sts", "all"}:
            for name, controller in sts_controllers(self.stage).items():
                if not args.get("crane_id") or name == args["crane_id"]:
                    controller.stop()
        iecs = iecs_runtime(self.stage)
        if iecs:
            iecs.process({"action": "pause"})
        return {"status": "stopped", "equipment": target, "crane_id": args.get("crane_id"), "usd_only": True}

    def _viewport(self):
        from omni.kit.viewport.utility import get_active_viewport
        viewport = get_active_viewport()
        if viewport is None:
            raise RuntimeError("No viewport is open. Open a Viewport window first.")
        return viewport

    def transfer_camera_state(self):
        result=self.transfer_camera.state() if self.transfer_camera else {'status':'idle','visible':False}
        if self.transfer_camera_error:result['error']=self.transfer_camera_error
        return result

    def pause_transfer_camera(self,reason='manual'):
        if self.transfer_camera:self.transfer_camera.pause(reason)

    def control_transfer_camera(self,action):
        if action=='status':return self.transfer_camera_state()
        if action=='start':
            from ship_to_yard_transfer import active_task
            from transfer_cinema import TransferCinema
            task=active_task(self.stage)
            if not task:raise ValueError('请先启动船舶与堆场搬运任务')
            if self.transfer_camera:self.transfer_camera.close()
            self.follow=self.follow_viewport=None
            self.transfer_camera_error=None
            self.transfer_camera=TransferCinema(self.stage,self._viewport(),task)
        elif action=='pause':self.pause_transfer_camera('paused')
        elif action=='resume':
            if not self.transfer_camera:raise ValueError('没有可继续的自动镜头')
            self.follow=self.follow_viewport=None;self.transfer_camera.resume()
        elif action=='stop':
            if self.transfer_camera:self.transfer_camera.close()
        else:raise ValueError('无效的电影镜头操作')
        return self.transfer_camera_state()

    def list_views(self):
        from pxr import UsdGeom
        cameras = [{"path": str(prim.GetPath()), "name": prim.GetName()} for prim in self.stage.Traverse() if prim.IsA(UsdGeom.Camera)]
        camera_path = str(self._viewport().camera_path)
        properties = runtime_catalog.SCHEMAS["set_viewport_view"]["properties"]
        return {"targets": properties["target"]["enum"], "views": properties["view"]["enum"], "cameras": cameras[:128],
                "camera_count": len(cameras), "active_camera": camera_path, "following": self.follow,
                "active_view": copy.deepcopy(self.active_view) if camera_path == CAMERA_PATH else None,
                "presets": {"truck_cabin": {"target": "truck", "view": "cabin", "follow": True,
                            "truck_numbers": list(range(1, 21))},
                            "under_trolley": {"target": "trolley", "view": "under_trolley", "follow": True,
                            "field_of_view_deg": UNDER_TROLLEY_FOV_DEG,
                            "description": "Below the trolley platform, vertically down onto the spreader/container tops; follows trolley travel, not hoist height."}}}

    def _view_truck(self, number):
        from pxr import UsdGeom
        from ship_to_yard_transfer import active_task
        from truck_driver_runtime import active_driver

        group, bay = divmod(number - 1, 10)
        paths = [f"/World/ParkedYardTrucks/Group{group + 1}_Bay{bay + 1:02d}"]
        if number == 1:
            for owner in (active_driver(self.stage), active_task(self.stage)):
                if owner and owner.truck:
                    paths.insert(0, owner.truck.GetPath())
        for path in paths:
            truck = self.stage.GetPrimAtPath(path)
            if truck and truck.IsActive() and UsdGeom.Imageable(truck).ComputeVisibility() != UsdGeom.Tokens.invisible:
                return truck
        raise ValueError(f"当前场景找不到可见的 {number:02d} 号集卡")

    def _truck_camera_pose(self, truck, view):
        from pxr import Gf, Usd, UsdGeom

        bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
        matrix = UsdGeom.XformCache().GetLocalToWorldTransform(truck)
        forward = matrix.TransformDir(Gf.Vec3d(0, -1, 0))
        forward[2] = 0
        forward = forward.GetNormalized()
        up = Gf.Vec3d(0, 0, 1)
        if view == "cabin":
            windshield = next((p for p in Usd.PrimRange(truck, Usd.TraverseInstanceProxies())
                               if "front_black_windshield" in p.GetName()), None)
            if windshield is None:
                raise ValueError("指定集卡缺少前挡风玻璃模型，无法定位驾驶室视角")
            window = bounds.ComputeRelativeBound(windshield, truck).ComputeAlignedRange()
            mount = window.GetMidpoint()
            mount[1] = window.GetMin()[1]
            eye = matrix.Transform(mount) + forward * .08
            center = eye + forward * 15 - up * .2
        else:
            vehicle = bounds.ComputeWorldBound(truck).ComputeAlignedRange()
            center = vehicle.GetMidpoint() + forward * 1.5
            eye = vehicle.GetMidpoint() - forward * 10 + up * 5
        return eye, center, up, (eye - center).GetLength()

    def _sts_view_path(self, crane):
        from waigaoqiao_runtime import device_records, is_waigaoqiao_kit

        cad = imported_sts.cad_crane(self.stage, crane)
        path = str(cad.GetPath()) if cad else "/World/STSControls/" + crane
        if is_waigaoqiao_kit(self.stage):
            return next((str(prim.GetPath()) for record, prim in device_records(self.stage)
                         if record.GetName() == crane), path)
        return path

    def _target_bounds(self, args, truck=None):
        from pxr import Gf, Usd, UsdGeom
        from waigaoqiao_runtime import is_waigaoqiao_kit, surveyed_bay

        target = args["target"]
        path = args.get("device_path") or {"port": "/World/PortAndRTG", "rtg": GANTRY, "trolley": TROLLEY, "spreader": HOIST}.get(target)
        if truck:
            path = truck.GetPath()
        if target == "sts" and not path:
            path = self._sts_view_path(args["crane_id"])
        if is_waigaoqiao_kit(self.stage):
            if target == "port":
                return Gf.Vec3d(10, 20, 0), 560
            if target == "bay":
                _, _, center, corners = surveyed_bay(self.stage, args["bay_id"])
                return Gf.Vec3d(*center, 2.5), max((corner-center).GetLength() for corner in corners)
            if target == "rtg" and "device_path" not in args:
                path = "/World/RTG_06"
        if target == "task":
            panel = current_sts_panel(self.stage)
            if panel and panel.unload_task:
                path = GANTRY if panel.unload_task.delivering else panel.unload_task.c.path
            else:
                iecs = iecs_runtime(self.stage)
                if iecs and any(order["status"] != "completed" for order in iecs.engine.orders.values()):
                    orders = [order for order in iecs.engine.orders.values() if order.get("vehicle") and order["status"] == "running"]
                    path = iecs.vehicle_path(orders[0]["vehicle"]) if orders else "/World/ParkedYardTrucks"
                elif read_attr(self.stage.GetPrimAtPath("/World/LiveTwinState"), "rtg:taskId"):
                    path = GANTRY
                else:
                    raise ValueError("There is no current task to frame")
        if target == "bay":
            from .yard_queries import query_bay
            from yard_inventory_loader import row_centers_x
            result = query_bay(self.stage, self.project_root, args["bay_id"])
            paths = ["/World/LiveContainers/YardInventory/Bay_" + name.replace("/", "_") for name in result["logical_bay_ids"]]
            path = next((value for value in paths if self.stage.GetPrimAtPath(value)), None)
            if path is None:
                xs = row_centers_x()
                return Gf.Vec3d(sum(xs) / len(xs), result["configured_layout_position_m"]["scene_y_center"], 2.5), 7.0
        prim = self.stage.GetPrimAtPath(path) if path else None
        if not prim:
            raise ValueError(f"View target is not present in the stage: {path}")
        # Use a fixed local equipment envelope and a fresh root transform.
        # The whole crane must not reframe as the trolley and hoist travel.
        is_rtg220 = target == "rtg" and prim.GetAttribute("smartPort:deviceId").Get() == "RTG_220"
        cad_spreader = target == "spreader" and path.startswith("/World/ImportedCranes/")
        cad_sts = target == "sts" and path.startswith("/World/ImportedCranes/")
        if args.get("follow") and (is_rtg220 or cad_sts or cad_spreader):
            size = None
            if cad_spreader:
                controller = self.owned_sts.get(path.split("/")[3])
                size = None if controller is None or controller.spreader_moving else controller.spreader_size_ft
            key = prim.GetPath(), size
            if self._equipment_follow_bounds is None or self._equipment_follow_bounds[0] != key:
                cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"], useExtentsHint=True)
                self._equipment_follow_bounds = (key, cache.ComputeUntransformedBound(prim))
            local = self._equipment_follow_bounds[1]
            pose = UsdGeom.XformCache().GetLocalToWorldTransform(prim)
            bounds = Gf.BBox3d(local.GetRange(), local.GetMatrix() * pose).ComputeAlignedBox()
        else:
            cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"], useExtentsHint=True)
            bounds = cache.ComputeWorldBound(prim).ComputeAlignedBox()
        if bounds.IsEmpty():
            point = UsdGeom.XformCache().GetLocalToWorldTransform(prim).ExtractTranslation()
            return point, 5.0
        return bounds.GetMidpoint(), max(1.0, bounds.GetSize().GetLength() * 0.5)

    def _iecs_order(self, args):
        runtime = iecs_runtime(self.stage)
        if runtime is None:
            raise ValueError("IECS 工作台尚未运行")
        if getattr(runtime, "protocol_jobs", False):
            batch = runtime.external.snapshot().get("job_batch") or {}
            orders = {order["id"]: order for order in batch.get("orders", ())}
        else:
            orders = runtime.engine.orders
        if "order_index" in args:
            index = args["order_index"]
            if not 1 <= index <= len(orders):
                raise ValueError(f"当前订单列表没有第 {index} 条任务")
            order = list(orders.values())[index - 1]
        else:
            order = orders.get(args["order_id"])
            if order is None:
                raise ValueError(f"当前列表没有订单 {args['order_id']}")
        return runtime, order

    @staticmethod
    def _iecs_follow_identity(runtime, order):
        if getattr(runtime, "protocol_jobs", False):
            batch = runtime.external.snapshot().get("job_batch") or {}
            return runtime, batch.get("run_id"), order["id"]
        return order

    def _iecs_subject_bounds(self, prim):
        from pxr import Gf, Usd, UsdGeom

        if self._iecs_truck_bound is None or self._iecs_truck_bound[0] != prim:
            cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"], useExtentsHint=True)
            self._iecs_truck_bound = (prim, cache.ComputeUntransformedBound(prim))
        local_bound = self._iecs_truck_bound[1]
        transform = UsdGeom.XformCache().GetLocalToWorldTransform(prim)
        box = Gf.BBox3d(local_bound.GetRange(), local_bound.GetMatrix() * transform).ComputeAlignedBox()
        if box.IsEmpty():
            return transform.ExtractTranslation(), 8.0
        return box.GetMidpoint(), max(8.0, box.GetSize().GetLength() * 0.5)

    def _iecs_order_bounds(self, args):
        from pxr import Gf, Usd, UsdGeom

        runtime, order = self._iecs_order(args)
        if getattr(runtime, "protocol_jobs", False):
            prim, center, label, vehicle_visible = runtime.order_focus_target(order)
            radius, path = 8.0, ""
            if prim:
                center, radius = self._iecs_subject_bounds(prim)
                path = str(prim.GetPath())
            if center is None:
                raise ValueError(f"订单 {order['id']} 的作业位置尚未就绪")
            return center, radius, path, {
                "order_id": order["id"], "order_status": order["status"],
                "vehicle_id": order.get("vehicle") or order.get("external_vehicle"),
                "phase": order.get("phase"), "wait_reason": order.get("wait_reason"),
                "focus_label": label, "vehicle_visible": vehicle_visible,
            }
        vehicle_id = order.get("vehicle")
        vehicle = runtime.engine.vehicles.get(vehicle_id)
        status = order["status"]
        if status == "completed" or vehicle is None or vehicle.get("order") != order["id"]:
            location = order["target"] if status == "completed" else order["source"]
            center = Gf.Vec3d(*location["stop"])
            label = f"{'目的地' if status == 'completed' else '待派车，源交接点'} {location['id']}"
            if status == "completed" and order["flow"] == "gate_out":
                label = "外集卡已出场 · 出口车道"
            radius, path = 8.0, ""
        else:
            waiting_gate = vehicle["status"] == "waiting_gate"
            path = runtime.vehicle_path(vehicle_id)
            prim = self.stage.GetPrimAtPath(path)
            if prim and UsdGeom.Imageable(prim).ComputeVisibility() != UsdGeom.Tokens.invisible:
                center, radius = self._iecs_subject_bounds(prim)
            else:
                path = ""
                center = Gf.Vec3d(*vehicle["position"]) + Gf.Vec3d(0, 0, 1.5)
                radius = 8.0
            if waiting_gate:
                label = f"{vehicle['number']} · 入口候场" if path else "入口候场点"
            else:
                label = f"{vehicle_id} 当前位置"
        details = {
            "order_id": order["id"], "order_status": status, "vehicle_id": vehicle_id,
            "phase": order["step_name"], "wait_reason": order["wait_reason"],
            "focus_label": label, "vehicle_visible": bool(path),
        }
        return center, radius, path, details

    def _under_trolley_pose(self, device_path=None):
        from pxr import Gf, Usd, UsdGeom

        if device_path:
            from .sim_pointcloud import survey_trolley_pose

            return survey_trolley_pose(self.stage, device_path)
        trolley = self.stage.GetPrimAtPath(TROLLEY)
        if not trolley:
            raise ValueError("The RTG trolley is not present in the current stage")
        transforms = UsdGeom.XformCache(Usd.TimeCode.Default())
        matrix = transforms.GetLocalToWorldTransform(trolley)
        eye = matrix.Transform(Gf.Vec3d(*UNDER_TROLLEY_EYE))
        hoist = self.stage.GetPrimAtPath(HOIST)
        contact_z = transforms.GetLocalToWorldTransform(hoist).Transform(Gf.Vec3d(2.55, -5.0, 2.55))[2] if hoist else eye[2] - 5.0
        distance = max(1.0, float(eye[2] - contact_z))
        center = eye - Gf.Vec3d(0, 0, distance)
        # Strip the imported RTG's non-uniform scale. Keep the long spreader
        # axis horizontal in the image to use the wide viewport efficiently.
        axis = matrix.TransformDir(Gf.Vec3d(1, 0, 0))
        up = Gf.Vec3d(float(axis[0]), float(axis[1]), 0)
        up = up.GetNormalized() if up.GetLength() > 1e-8 else Gf.Vec3d(1, 0, 0)
        return eye, center, up, distance

    @staticmethod
    def _viewport_aspect(viewport):
        resolution = getattr(viewport, "get_texture_resolution", None)
        if callable(resolution):
            try:
                width, height = resolution()
                if width > 0 and height > 0:
                    return float(width) / float(height)
            except (TypeError, ValueError, RuntimeError):
                pass
        return 16.0 / 9.0

    def _apply_view(self, args, viewport=None):
        from pxr import Gf, Sdf, Usd, UsdGeom
        viewport = viewport or self._viewport()
        view = args.get("view", "angled")
        under_trolley = view == "under_trolley"
        under_sts_spreader = view == "under_sts_spreader"
        downward = under_trolley or under_sts_spreader
        mount_path = args.get("device_path", TROLLEY) if under_trolley else None
        truck = None
        order_focus = None
        if args["target"] == "truck":
            if device_path := args.get("device_path"):
                truck = self.stage.GetPrimAtPath(device_path)
                if not truck or UsdGeom.Imageable(truck).ComputeVisibility() == UsdGeom.Tokens.invisible:
                    raise ValueError("所选集卡当前不可见")
            else:
                truck = self._view_truck(args["truck_number"])
        truck_mounted = truck is not None and view in {"cabin", "chase"}
        if under_trolley:
            eye, center, up, distance = self._under_trolley_pose(args.get("device_path"))
        elif under_sts_spreader:
            from sts_lidar_mounts import HOIST_PATH, under_spreader_pose

            eye, center, up, distance = under_spreader_pose(self.stage)
            mount_path = HOIST_PATH
        elif truck_mounted:
            eye, center, up, distance = self._truck_camera_pose(truck, view)
        else:
            if args["target"] == "iecs_order":
                center, radius, order_path, order_focus = self._iecs_order_bounds(args)
            elif "_focus_point" in args:
                center, radius = Gf.Vec3d(*args["_focus_point"]), args.get("_focus_radius", 15.0)
            else:
                center, radius = self._target_bounds(args, truck)
            angles = {"angled": (135.0, 28.0), "front": (90.0, 8.0), "back": (-90.0, 8.0),
                      "left": (180.0, 8.0), "right": (0.0, 8.0), "top": (0.0, 90.0)}
            azimuth, elevation = angles[args.get("view", "angled")]
            azimuth = math.radians(args.get("azimuth_deg", azimuth))
            elevation = math.radians(args.get("elevation_deg", elevation))
            distance = args.get("distance_m", radius * 3.8)
            eye = center + Gf.Vec3d(math.cos(azimuth) * math.cos(elevation), math.sin(azimuth) * math.cos(elevation), math.sin(elevation)) * distance
            up = Gf.Vec3d(*args.get("_top_up", (0, 1, 0))) if abs(math.cos(elevation)) < 0.01 else Gf.Vec3d(0, 0, 1)
        aperture = 36.0 if downward or truck_mounted else 20.955
        default_fov = UNDER_TROLLEY_FOV_DEG if downward else 80.0 if truck_mounted else math.degrees(2 * math.atan(aperture / 48.0))
        fov = args.get("field_of_view_deg", default_fov)
        focal_length = aperture / (2 * math.tan(math.radians(fov) / 2))
        vertical_aperture = aperture / self._viewport_aspect(viewport) if downward or truck_mounted or "field_of_view_deg" in args else 15.2908
        clipping_far = max(10000.0, distance * 10)
        lens_signature = (aperture, vertical_aperture, focal_length, clipping_far)
        if self.camera_layer is None:
            self.camera_layer = Sdf.Layer.CreateAnonymous("smartport_agent_camera.usda")
            self.stage.GetSessionLayer().subLayerPaths.insert(0, self.camera_layer.identifier)
            self.previous_camera = str(viewport.camera_path)
            self.camera_viewport = viewport
        with Usd.EditContext(self.stage, self.camera_layer):
            camera = UsdGeom.Camera.Get(self.stage, CAMERA_PATH) or UsdGeom.Camera.Define(self.stage, CAMERA_PATH)
            if lens_signature != self.camera_lens_signature:
                camera.CreateHorizontalApertureAttr(aperture)
                camera.CreateVerticalApertureAttr(vertical_aperture)
                camera.CreateFocalLengthAttr(focal_length)
                camera.CreateClippingRangeAttr(Gf.Vec2f(0.05, clipping_far))
                self.camera_lens_signature = lens_signature
            xf = UsdGeom.Xformable(camera.GetPrim())
            ops = xf.GetOrderedXformOps()
            op = ops[0] if ops else xf.AddTransformOp()
            pose = Gf.Matrix4d(1).SetLookAt(eye, center, up).GetInverse()
            if op.Get() != pose:
                op.Set(pose)
            # The browser's orbit controller must inherit this view's subject,
            # pivot and lens rather than falling back to the primary RTG.
            prim = camera.GetPrim()
            target_path = args.get("device_path") or {
                "rtg": GANTRY, "trolley": TROLLEY, "spreader": HOIST,
                "port": "/World/PortAndRTG",
            }.get(args["target"], "")
            if truck:
                target_path = str(truck.GetPath())
            if order_focus is not None:
                target_path = order_path
            if args["target"] == "sts":
                target_path = args.get("device_path") or self._sts_view_path(args["crane_id"])
                if self.stage.GetPrimAtPath(target_path + "/Gantry"):
                    target_path += "/Gantry"
            if under_sts_spreader:
                target_path = mount_path
            navigation_radius = max(1.0, distance / 3.8) if downward or truck_mounted else radius
            for name, type_name, value in (
                ("smartport:navigationTarget", Sdf.ValueTypeNames.String, target_path),
                ("smartport:navigationCenter", Sdf.ValueTypeNames.Vector3d, center),
                ("omni:kit:centerOfInterest", Sdf.ValueTypeNames.Vector3d, center),
                ("smartport:navigationRadius", Sdf.ValueTypeNames.Double, navigation_radius),
                ("smartport:navigationMapOverview", Sdf.ValueTypeNames.Bool, bool(args.get("_map_overview"))),
            ):
                attr = prim.GetAttribute(name) or prim.CreateAttribute(name, type_name, custom=True)
                if attr.Get() != value:
                    attr.Set(value)
        if str(viewport.camera_path) != CAMERA_PATH:
            viewport.camera_path = CAMERA_PATH
        result = {"camera_path": CAMERA_PATH, "target": args["target"], "view": view,
                "eye_m": list(eye), "look_at_m": list(center), "distance_m": distance, "following": bool(args.get("follow")),
                "field_of_view_deg": fov, "mount_path": mount_path,
                "vertical_down": downward}
        if truck:
            result.update(truck_path=str(truck.GetPath()),
                          mount_path=str(truck.GetPath()) if truck_mounted else None)
            if "truck_number" in args:
                result["truck_number"] = args["truck_number"]
        if order_focus is not None:
            result.update(order_focus)
        if "rtg_id" in args:
            result.update(rtg_id=args["rtg_id"], device_path=args["device_path"])
        return result

    def set_view(self, args, viewport=None):
        viewport = viewport or self._viewport()
        order = None
        rtg_id = args.get("rtg_id")
        if not rtg_id and args["target"] == "rtg" and not args.get("device_path") and args.get("view") != "under_trolley":
            rtg_id = self.stage.GetRootLayer().customLayerData.get("smartPort", {}).get("liveRtg")
        if rtg_id:
            from pxr import Usd
            from .device_locations import rtg_device

            device = rtg_device(self.stage, rtg_id, getattr(viewport, "time", Usd.TimeCode.Default()))
            if not device or not device.get("visible", True):
                raise ValueError(f"当前场景找不到可见的设备 {rtg_id}")
            args = dict(args, rtg_id=rtg_id, device_path=device.get("view_path", device["id"]))
        if args["target"] == "sts" and not args.get("device_path"):
            args = dict(args, device_path=self._sts_view_path(args["crane_id"]))
        if args["target"] == "iecs_order":
            runtime, order = self._iecs_order(args)
            self._iecs_truck_bound = None
            args = dict(args)
            args.pop("order_index", None)
            args.update(order_id=order["id"],
                        follow=args.get("follow", True) and order["status"] not in {"completed", "failed", "cancelled"})
        self._equipment_follow_bounds = None
        result = self._apply_view(args, viewport)
        self.pause_transfer_camera('manual')
        self.active_view = {**args, "view": result["view"], "field_of_view_deg": result["field_of_view_deg"]}
        self.follow = dict(args) if args.get("follow") else None
        self.follow_viewport = viewport if self.follow else None
        self._follow_iecs_order = self._iecs_follow_identity(runtime, order) if self.follow and order else None
        return result

    def set_map_yard_view(self, yard_id, viewport):
        from .device_locations import map_yard_bounds

        (x0, y0, x1, y1), north = map_yard_bounds(self.stage, yard_id)
        dx, dy = x1-x0, y1-y0
        width, height = (dx, dy) if north[1] else (dy, dx)
        fov = 55.
        # Fit both axes even on a narrow viewport, with clearance for stacked boxes.
        distance = 18. + 1.1 * max(width, height*self._viewport_aspect(viewport)) / (2*math.tan(math.radians(fov/2)))
        return self.set_view({"target": "yard", "yard_id": yard_id, "view": "top", "_top_up": north,
                              "_focus_point": ((x0+x1)/2, (y0+y1)/2, 0), "_focus_radius": math.hypot(dx, dy)/2,
                              "field_of_view_deg": fov, "distance_m": distance, "_map_overview": True}, viewport)

    def set_device_view(self, device, viewport):
        kind, path = device["kind"], device["id"]
        if kind == "sts":
            return self.set_view({"target": "sts", "crane_id": path.rsplit("/", 1)[-1], "_map_overview": True}, viewport)
        if kind == "rtg" and path == RTG_ROOT and self.stage.GetPrimAtPath(GANTRY):
            path = GANTRY
        args = {
            "target": kind, "device_path": device.get("view_path", path),
            "view": "chase" if kind == "truck" and not path.startswith("/World/WaterfrontCadTrucks/") else "angled",
            "follow": kind == "truck",
            "_map_overview": True,
        }
        if device.get("visible") is False:
            args["distance_m"] = 50
        return self.set_view(args, viewport)

    def switch_camera(self, args):
        self.pause_transfer_camera('manual')
        from pxr import UsdGeom
        viewport = self._viewport()
        if "camera_number" in args:
            import rtg_virtual_cameras as cameras
            records = cameras._existing_virtual_camera_records(self.stage)
            if not records:
                records = cameras.create_rtg_virtual_cameras(self.stage, align_labels=False, start_camera_popup=False)
            record = next((item for item in records if item.seq == args["camera_number"]), None)
            if record is None:
                raise ValueError("The requested RTG virtual camera is unavailable")
            path = record.camera_path
        else:
            path = args["camera_path"]
        camera = self.stage.GetPrimAtPath(path)
        if not camera or not camera.IsA(UsdGeom.Camera):
            raise ValueError(f"Not an existing USD camera: {path}")
        self.follow = None
        self.follow_viewport = None
        self._follow_iecs_order = None
        self.active_view = None
        viewport.camera_path = path
        return {"camera_path": path, "following": False}

    def execute(self, stage, name, arguments):
        driver=getattr(builtins,'_smartport_truck_driver',None)
        rtg_driver=getattr(builtins,'_smartport_rtg_driver',None)
        held=read_attr(stage.GetPrimAtPath(HOIST),'smartport:rtgDriverHeldCargo','') if hasattr(stage,'GetPrimAtPath') else ''
        if name=='reload_yard_inventory' and (held or any(d and not d.closed for d in (driver,rtg_driver))):
            raise ValueError('司机正在操作设备，请先退出驾驶模式再重载库存')
        self.bind(stage)
        args = agent_api.validate_tool_arguments(name, arguments)
        if name == "query_equipment_directory":
            from .equipment_directory import query

            return query(stage, args)
        if name == "get_agent_capabilities":
            return {"interface_count": len(agent_api.TOOLS), "interfaces": [
                {"name": item["function"]["name"], "description": item["function"]["description"], "parameters": item["function"]["parameters"]}
                for item in agent_api.TOOLS], "scope": "Project runtime APIs. Asset builders/export scripts are development tools. RTX sensing requires Isaac RTX extensions; physics requires PhysX."}
        if name == "get_current_tasks":
            result = current_tasks(stage)
            result["agent_operations"] = [copy.deepcopy(item) for item in self.operations.values() if item["status"] in {"running", "cancelling"}]
            return result
        if name == "get_iecs_order_review":
            from iecs_order_review import review_order

            report = review_order(self.project_root, iecs_runtime(stage), args["order_id"],
                                  args.get("source", "current"), args.get("run_id"))
            report.pop("runs")
            report["timeline_excerpt"] = len(report["events"]) > 36 or report["truncated"]
            report["events"] = report["events"][-36:]
            report["open_panel"] = args.get("open_panel", False)
            return report
        if name == "get_equipment_status": return self.equipment_status(args)
        if name == "control_transfer_camera":return self.control_transfer_camera(args['action'])
        if name == "move_rtg_to_bay": return self.rtg_move(args, bay=True)
        if name == "set_rtg_axis_positions": return self.rtg_move(args)
        if name == "set_sts_axis_positions": return self.move_sts(args)
        if name == "stop_equipment": return self.stop_equipment(args)
        if name == "list_viewpoints": return self.list_views()
        if name == "set_viewport_view": return self.set_view(args)
        if name == "switch_viewport_camera": return self.switch_camera(args)
        if name == "get_operation_status":
            if args.get("operation_id"):
                if args["operation_id"] not in self.operations: raise ValueError("Unknown operation_id")
                return copy.deepcopy(self.operations[args["operation_id"]])
            return {"operations": copy.deepcopy(list(self.operations.values()))}
        if name == "cancel_operation":
            identifier = args["operation_id"]
            if identifier not in self.operations: raise ValueError("Unknown operation_id")
            if self.motion and self.motion["id"] == identifier: self._cancel_motion()
            if identifier in (self.sim_sts_motion_id, self.sim_sts08_motion_id):
                from .sim_workbench import stop_sts_motion

                stop_sts_motion(self, "sts08" if identifier == self.sim_sts08_motion_id else "sts01")
            if identifier in self.jobs and not self.jobs[identifier].done():
                self.operations[identifier]["status"] = "cancelling"
                self.jobs[identifier].cancel()
            return dict(self.operations[identifier])
        from .project_interfaces import execute_project_interface
        return execute_project_interface(self, name, args)

    def release(self):
        self.sts_statistics = None
        self.sts_analysis_report = None
        self.dataset_reports.clear()
        if self.camera_preview:
            self.camera_preview.close()
            self.camera_preview = None
        if self.transfer_camera:self.transfer_camera.close()
        self.transfer_camera=None;self.transfer_camera_error=None
        if self.transfer_task and not self.transfer_task.closed:self.transfer_task.close()
        self.transfer_task=None
        self._cancel_motion()
        self.close_survey_manual()
        if sim_controller := self._rtg220_sim_control:
            sim_controller.dispose()
        self._rtg220_sim_control = None
        if self.sim_sts_motion_id or self.sim_sts08_motion_id:
            from .sim_workbench import stop_sts_motion

            stop_sts_motion(self)
            stop_sts_motion(self, "sts08")
        self.sim_motion_id = None
        self.sim_sts_motion_id = None
        self.sim_sts08_motion_id = None
        self.sim_capture_id = None
        self.ship_scan_id = None
        self.yard_scan_id = None
        for task in self.jobs.values():
            if not task.done(): task.cancel()
        self.jobs.clear()
        panel = current_sts_panel(self.stage) if self.stage else None
        for controller in self.owned_sts.values():
            if panel is None or controller not in panel.controllers.values(): controller.close()
        self.owned_sts.clear()
        self.follow = None
        self.follow_viewport = None
        self._equipment_follow_bounds = None
        self._follow_iecs_order = None
        self._iecs_truck_bound = None
        if self.camera_layer is not None and self.stage is not None:
            try:
                viewport = self.camera_viewport or self._viewport()
                if str(viewport.camera_path) == CAMERA_PATH and self.previous_camera:
                    viewport.camera_path = self.previous_camera
            except Exception:
                pass
            paths = self.stage.GetSessionLayer().subLayerPaths
            if self.camera_layer.identifier in paths: paths.remove(self.camera_layer.identifier)
        self.camera_layer = None
        self.previous_camera = None
        self.camera_viewport = None
        self.active_view = None
        self.camera_lens_signature = None

    def close(self):
        self.release()
        self.stage = None
