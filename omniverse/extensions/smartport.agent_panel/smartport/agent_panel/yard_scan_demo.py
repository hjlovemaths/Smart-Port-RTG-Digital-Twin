"""RTG travel, rendered sweep and ray-measured bay cross-section."""

import asyncio
import re

from rtg_lidar_mounts import (
    GANTRY_PATH, TROLLEY_LIDAR_MOUNTS, YARD_TRANSLATION, install_sim_housings,
    mount_transform, trolley_scan_pose, trolley_transform,
)
from yard_coordinate_mapping import bay_scene_y_m, parse_bay_id
from yard_inventory_loader import PAD_TOP_Z_M, PRIMARY_DEMO_YARD_ROOT, row_centers_x

from .sim_pointcloud import _raycast, trolley_scan_grid

YARD_ROOTS = ("/World/LiveContainers/YardInventory/", PRIMARY_DEMO_YARD_ROOT + "/")
CONTAINER = re.compile(r"^(.*?/R\d+_T\d+_Container)(?=$|[_/])")


def sectors(bay_id):
    block, number = parse_bay_id(bay_id)
    numbers = (number,) if number % 2 else (number - 1, number + 1)
    return [bay_scene_y_m(block, slot) for slot in numbers]


def profile(stage, groups, hits, scale):
    rows = []
    for row, samples in enumerate(groups, 1):
        peaks, ground = [], 0
        for index in samples:
            hit = hits[index]
            if not hit.valid:
                continue
            path = hit.get_target_usd_path()
            z = (hit.hit_position[2] - PAD_TOP_Z_M) * scale
            if path.startswith(YARD_ROOTS) and (match := CONTAINER.match(path)):
                box = stage.GetPrimAtPath(match[1])
                if box and box.GetAttribute("live:row").Get() == row:
                    peaks.append((z, box))
            elif abs(z) < .25:
                ground += 1
        height = 0.0 if ground >= len(samples) / 2 else None
        result = {"row": row, "height_m": height}
        if peaks:
            z, box = max(peaks, key=lambda peak: peak[0])
            result.update(height_m=round(max(0.0, z), 2),
                          tier=box.GetAttribute("live:tier").Get(),
                          container=box.GetAttribute("live:containerNo").Get())
        rows.append(result)
    return rows


async def _move(runtime, app, args, operation, phase, *, bay=False):
    started = runtime.rtg_move(args, bay=bay, simulation=True)
    motion_id = started["operation_id"]
    motion = runtime.operations[motion_id]
    operation.update(phase=phase, progress=0)
    try:
        async with asyncio.timeout(args["duration_s"] * 3 + 15):
            while motion["status"] == "running":
                await app.next_update_async()
                operation["progress"] = motion["progress"]
        if motion["status"] == "cancelled":
            raise asyncio.CancelledError
        if motion["status"] != "completed":
            raise ValueError(motion.get("error") or "RTG 未到达目标位置。")
    finally:
        if runtime.motion and runtime.motion["id"] == motion_id:
            runtime._cancel_motion()


async def _measure(stage, app, ys, scan_z):
    import omni.kit.raycast.query as query
    from pxr import UsdGeom

    scale = UsdGeom.GetStageMetersPerUnit(stage)
    rays, groups = [], []
    for x in row_centers_x():
        start = len(rays)
        for y in ys:
            for dx in (-.34, 0, .34):
                for dy in (-.55, 0, .55):
                    rays.append(query.Ray((x + dx, y + dy, scan_z), (0, 0, -1), .02, scan_z + 2, False))
        groups.append(range(start, len(rays)))
    hits = await _raycast(query, query.acquire_raycast_query_interface(), app, rays)
    return profile(stage, groups, hits, scale)


def _center_trolley(stage, position):
    import rtg_live_control as live
    from pxr import Gf

    rows = row_centers_x()
    center_x = (rows[0] + rows[-1]) / 2
    mount_center = sum((Gf.Vec3d(*mount.offset) for mount in TROLLEY_LIDAR_MOUNTS), Gf.Vec3d(0)) / len(TROLLEY_LIDAR_MOUNTS)
    current_x = trolley_transform(stage).Transform(mount_center)[0]
    # The SIM controller updates the trolley's parent-local X translation.
    axis_x = mount_transform(stage, GANTRY_PATH, None).TransformDir(Gf.Vec3d(1, 0, 0))[0]
    if abs(axis_x) < 1e-6:
        raise ValueError("无法标定 RTG 小车的横向行程。")
    target_usd = live.trolley_sim_to_usd(position) + (center_x - current_x) / axis_x
    limits = sorted(live.trolley_sim_to_usd(limit) for limit in live.TROLLEY_SOFT_LIMITS)
    if not limits[0] <= target_usd <= limits[1]:
        raise ValueError("箱区中心超出 RTG 小车的安全行程。")
    return live.trolley_usd_to_sim(target_usd)


async def _sweep(runtime, stage, app, poses, operation):
    from pxr import Gf, Sdf, Usd, UsdGeom

    fans = [(Gf.Vec3d(*origin), trolley_scan_grid(yaw)[:, ::10]) for origin, yaw in poses]
    rays_per_fan = fans[0][1].shape[1]
    layer = Sdf.Layer.CreateAnonymous("smartport_yard_scan.usda")
    layers = stage.GetSessionLayer().subLayerPaths
    layers.insert(0, layer.identifier)
    try:
        with Usd.EditContext(stage, layer):
            beam = UsdGeom.BasisCurves.Define(stage, "/World/SmartPortYardScan/Sweep")
            beam.CreateTypeAttr(UsdGeom.Tokens.linear)
            beam.SetWidthsInterpolation(UsdGeom.Tokens.constant)
            beam.CreateWidthsAttr([.065])
            colors = (Gf.Vec3f(.12, 1, .85), Gf.Vec3f(1, .31, .79))
            beam.CreateDisplayColorPrimvar(UsdGeom.Tokens.uniform).Set(
                [colors[index // 2] for index in range(len(fans)) for _ in range(rays_per_fan)])
            beam.CreateCurveVertexCountsAttr([2] * (len(fans) * rays_per_fan))
        clock = asyncio.get_running_loop()
        start = clock.time()
        scale = UsdGeom.GetStageMetersPerUnit(stage)
        while clock.time() - start < 3:
            runtime._guard_manual("rtg")
            if runtime.motion:
                raise ValueError("RTG 已切换到其他动作，扫描演示结束。")
            t = (clock.time() - start) / 3
            operation["progress"] = t
            fraction = 1 - abs(2 * (t * 2 % 1) - 1)
            points = []
            for origin, grid in fans:
                for x, y, z in grid[round((len(grid) - 1) * fraction)]:
                    distance = min(60 / scale, (PAD_TOP_Z_M - origin[2]) / float(z))
                    end = origin + Gf.Vec3d(float(x), float(y), float(z)) * distance
                    points.extend((Gf.Vec3f(origin), Gf.Vec3f(end)))
            with Usd.EditContext(stage, layer):
                beam.GetPointsAttr().Set(points)
            await app.next_update_async()
    finally:
        if layer.identifier in layers:
            layers.remove(layer.identifier)


async def run(runtime, stage, bay_id):
    import omni.kit.app
    import rtg_live_control as live
    from pxr import Gf

    runtime._guard_manual("rtg")
    if runtime.motion:
        raise ValueError("请等待 RTG 当前动作结束后再演示。")
    ys = sectors(bay_id)
    target = live.gantry_usd_to_actual(live.gantry_bay_id_to_usd(bay_id))
    if not live.GANTRY_SOFT_LIMITS[0] <= target <= live.GANTRY_SOFT_LIMITS[1]:
        raise ValueError(f"{bay_id} 超出主 RTG 的对贝行程。")
    operation = runtime.operations[runtime.yard_scan_id]
    operation.update(bay_id=bay_id, phase="prepare")
    app = omni.kit.app.get_app()
    gantry, trolley, hoist = live.RTGController(stage, simulation=True).get_positions()
    runtime.set_view({"target": "rtg", "view": "angled", "azimuth_deg": 144, "elevation_deg": 22,
                      "distance_m": 29, "field_of_view_deg": 55, "follow": True})
    if hoist < live.HOIST_SOFT_LIMITS[1] - .01:
        await _move(runtime, app, {"hoist_m": live.HOIST_SOFT_LIMITS[1], "duration_s": 3}, operation, "raise")
    if abs(target - gantry) > .02:
        await _move(runtime, app, {"bay_id": bay_id, "duration_s": max(3, abs(target - gantry) / 6)},
                    operation, "travel", bay=True)
    trolley_target = _center_trolley(stage, trolley)
    if abs(trolley_target - trolley) > .02:
        await _move(runtime, app, {"trolley_m": trolley_target, "duration_s": 2}, operation, "center")
    runtime._guard_manual("rtg")
    operation.update(phase="scan", progress=0)
    install_sim_housings(stage, TROLLEY_LIDAR_MOUNTS)
    transform = trolley_transform(stage)
    poses = [trolley_scan_pose(transform, mount) for mount in TROLLEY_LIDAR_MOUNTS]
    scan_z = transform.Transform(Gf.Vec3d(0, 0, YARD_TRANSLATION[2] - .35))[2]
    rows = await _measure(stage, app, ys, scan_z)
    await _sweep(runtime, stage, app, poses, operation)
    operation["progress"] = 1
    return {"bay_id": bay_id, "rows": rows}
