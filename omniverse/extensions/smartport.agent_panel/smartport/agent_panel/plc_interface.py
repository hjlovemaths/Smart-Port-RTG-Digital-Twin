"""Allowlisted local PLC service and cargo-physics actions; no velocity commands."""
from __future__ import annotations

import asyncio
import importlib
import time


def control_plc_zmq(owner, args, load):
    manager = load("rtg_plc_service_manager").get_plc_service_manager()
    adapter = load("rtg_plc_scene_driver")

    def status():
        scene = adapter.get_rtg_plc_status()
        service = manager.status()
        service["managed_ready"] = service["ready"]
        service["ready"] = bool(service["ready"] or scene["connected"])
        service["externally_managed"] = bool(scene["connected"] and not service["managed_running"])
        return {"service": service, "adapter": scene,
                "ready_for_commands": scene["connected"] and scene["scene_ready"],
                "note": "首次连接以控制关接入数字场景。physics_on 申请本地控制合并开启箱体接触联锁。"
                        "外高桥使用 CAD RTG06 的运动和着箱标定。"}

    action = args["action"]
    if action == "status":
        return status()
    if action == "disconnect":
        adapter.stop_rtg_plc_driver()
        return status()
    if action in {"physics_on", "physics_off"}:
        adapter.set_rtg_plc_physics(action == "physics_on")
        return status()

    async def connected_within(seconds, *, require_state=False):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            scene = adapter.get_rtg_plc_status()
            if scene["connected"] and (not require_state or scene["scene_ready"]):
                return True
            await asyncio.sleep(.05)
        return False

    async def run():
        nonlocal adapter
        if action == "stop":
            # Disarm on the Kit thread before terminating the owned network process.
            adapter.stop_rtg_plc_driver()
            await manager.stop()
            return status()
        service_started = adapter_started = False
        try:
            port = (manager.ports if manager.status()["ready"] else manager.config()).get("scene_port", 48720)
            scene = adapter.get_rtg_plc_status()
            if action == 'reconnect':
                if scene['armed'] or scene['physics_enabled'] or scene.get('contact_enabled'):
                    raise ValueError('请先停止 RTG 并释放控制合和接触联锁，再重新连接。')
                adapter.stop_rtg_plc_driver()
                importlib.invalidate_caches()
                for module_name in ('rtg_plc_protocol', 'waigaoqiao_rtg06_motion', 'waigaoqiao_rtg_control'):
                    importlib.reload(load(module_name))
                adapter = importlib.reload(adapter)
                scene = adapter.get_rtg_plc_status()
            if scene["running"]:
                if scene["scene_port"] != port:
                    raise RuntimeError("Kit 适配器连接的是另一个端口，请先 disconnect 再连接。")
            else:
                adapter.start_rtg_plc_driver(port=port)
                adapter_started = True
            # A compatible service may already have been started in a terminal
            # or by an earlier Kit session. Its welcome identifies the protocol;
            # connecting first avoids spawning a duplicate that cannot bind.
            if action == "start" and not await connected_within(.4):
                try:
                    service_started = (await manager.start())["started"]
                except RuntimeError:
                    if not await connected_within(.4):
                        raise
            stage = getattr(owner, 'stage', None)
            require_state = False
            if stage is not None:
                from waigaoqiao_iecs_runtime import survey_layout

                require_state = survey_layout(stage)
            if await connected_within(4, require_state=require_state):
                return status()
            scene = adapter.get_rtg_plc_status()
            if scene['connected']:
                raise RuntimeError('Kit 已连接 ZMQ，但未收到 RTG06 场景状态。' + (scene.get('error') or ''))
            raise RuntimeError("Kit 适配器未连接到 ZMQ 服务。请检查服务是否已启动及 scene_port 配置；"
                               + (scene.get('error') or ''))
        except BaseException:
            if adapter_started:
                adapter.stop_rtg_plc_driver()
            if service_started:
                await manager.stop()
            raise

    return owner.job("plc_zmq_" + action, run())
