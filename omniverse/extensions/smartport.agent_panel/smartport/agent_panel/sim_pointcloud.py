"""Capture and export RTG yard and STS_01 ship point clouds."""

import asyncio
from collections import Counter
from datetime import datetime, timezone
from itertools import chain
import json
from math import atan2, ceil, degrees
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from uuid import uuid4

from rtg_lidar_mounts import (
    GANTRY_PATH, HAP_ROI_EQUIVALENT_LINES, HAP_ROI_HALF_FOV_DEG, HAP_ROI_RESOLUTION_DEG,
    HOIST_PATH, SIM_MOUNTS, TROLLEY_PATH, TROLLEY_HORIZONTAL_FOV_DEG,
    TROLLEY_LIDAR_MOUNTS, TROLLEY_VERTICAL_FOV_DEG,
    mount_transform, trolley_scan_pose, world_pose,
)
from sts_lidar_mounts import STS_MOUNTS


RANGES_M = (20, 40, 60)
FORMATS = ("ply", "pcd", "npy")
RTG_PATH = GANTRY_PATH.rsplit("/", 1)[0]
POINT_COLORS = ((123, 145, 161), (245, 179, 89), (90, 217, 237))
LATEST_FILES = {"rtg": "latest-combined.json", "rtg06": "latest-rtg06.json",
                "rtg220": "latest-rtg220.json", "sts01": "latest-sts01.json",
                "sts01_cad": "latest-sts01-cad.json",
                **{f"sts{number:02d}": f"latest-sts{number:02d}.json" for number in range(8, 12)}}
MOUNTS = {"rtg": SIM_MOUNTS, "sts01": STS_MOUNTS}
RTG06 = "/World/RTG_06"
CAD_GROUPS = {"CADAssembly": "gantry", "SurveyTrolley": "trolley", "SurveySpreader": "spreader"}


def survey_rtg_path(stage):
    from waigaoqiao_rtg220_live import RIG, uses_rtg220

    if uses_rtg220(stage):
        return RIG
    return RTG06 if stage.GetPrimAtPath(RTG06 + "/SurveyTrolley") else None


def _cad_sts01(stage):
    from .imported_sts import cad_crane

    return cad_crane(stage, "STS_01")


def _cad_sts01_mounts(stage, crane):
    spreader = crane.GetPath().AppendPath("HongKongSpreader/spreader")
    root = stage.GetPrimAtPath(spreader)
    rel = root.GetRelationship("smartPort:lidarMounts") if root else None
    return [prim for path in (rel.GetForwardedTargets() if rel else [])
            if path.HasPrefix(spreader) and (prim := stage.GetPrimAtPath(path)) and prim.IsActive()]


def _cad_rtg_mounts(stage):
    return [(part, group) for host, group in CAD_GROUPS.items()
            if (parent := stage.GetPrimAtPath(RTG06 + "/" + host))
            for part in parent.GetChildren() if re.fullmatch(r"L\d+(?:_\d+)?", part.GetName())]


def capture_unavailable(stage, equipment):
    if equipment == "sts01" and (crane := _cad_sts01(stage)) and not _cad_sts01_mounts(stage, crane):
        return "STS_01 吊具 CAD 缺少已标定的雷达机位，暂不能采集。"
    return None


def capture_key(stage, equipment):
    if equipment == "rtg":
        rig = survey_rtg_path(stage)
        return "rtg06" if rig == RTG06 else "rtg220" if rig else equipment
    return "sts01_cad" if equipment == "sts01" and _cad_sts01(stage) else equipment


def mount_settings(equipment="rtg", stage=None):
    if stage is not None and equipment == "rtg" and survey_rtg_path(stage):
        return [{"id": part.GetName(), "group": group, "model": f"{part.GetName()} · CAD 机位"}
                for part, group in _cad_rtg_mounts(stage)]
    if stage is not None and equipment == "sts01" and (crane := _cad_sts01(stage)):
        return [{"id": mount.GetName(), "group": "spreader", "model": f"{mount.GetName()} · 吊具 CAD 机位"}
                for mount in _cad_sts01_mounts(stage, crane)]
    if equipment == "sts08":
        from .cad_ship_scan import HORIZONTAL_FOV, SCANNER, VERTICAL_FOV

        return [{"id": SCANNER, "group": "trolley", "model": "EMX 激光 110 · CAD 机位",
                 "horizontal_fov_deg": HORIZONTAL_FOV, "vertical_fov_deg": VERTICAL_FOV}]
    return [
        {
            "id": mount.id,
            "group": mount.group,
            "offset_m": mount.offset,
            "yaw_deg": mount.angles[0],
            "pitch_down_deg": mount.angles[1],
            **({"model": "Livox HAP", "roi_equivalent_lines": HAP_ROI_EQUIVALENT_LINES,
                "horizontal_fov_deg": TROLLEY_HORIZONTAL_FOV_DEG, "vertical_fov_deg": TROLLEY_VERTICAL_FOV_DEG}
               if mount in TROLLEY_LIDAR_MOUNTS else {}),
        }
        for mount in MOUNTS[equipment]
    ]


def _direction_grid(yaw, pitch, azimuth_angles, elevation_angles):
    import numpy as np

    azimuth, elevation = np.meshgrid(
        np.deg2rad(azimuth_angles), np.deg2rad(elevation_angles),
    )
    x, y, z = np.cos(elevation) * np.cos(azimuth), np.cos(elevation) * np.sin(azimuth), np.sin(elevation)
    yaw, pitch = np.deg2rad([yaw, pitch])
    horizontal = x * np.cos(pitch) + z * np.sin(pitch)
    vertical = -x * np.sin(pitch) + z * np.cos(pitch)
    return np.stack((
        horizontal * np.cos(yaw) - y * np.sin(yaw),
        horizontal * np.sin(yaw) + y * np.cos(yaw),
        vertical,
    ), axis=-1)


def _scan_directions(yaw, pitch, *, rotary, downward=False):
    azimuth = range(0, 360, 2) if rotary else range(-70, 71, 2)
    directions = _direction_grid(yaw, pitch, azimuth, range(-22, 24, 2))
    return directions[directions[..., 2] < 0] if rotary or downward else directions.reshape(-1, 3)


def trolley_scan_grid(travel_yaw, *, roi=False):
    """Angles from nadir in the trolley-travel and gantry-travel planes."""
    import numpy as np

    horizontal, vertical = TROLLEY_HORIZONTAL_FOV_DEG, TROLLEY_VERTICAL_FOV_DEG
    step_x, step_y = 2, 2
    if roi:
        half_x, half_y = HAP_ROI_HALF_FOV_DEG
        horizontal, vertical = (-half_x, half_x), (-half_y, half_y)
        step_x, step_y = HAP_ROI_RESOLUTION_DEG
    left, right = horizontal
    bottom, top = vertical
    across, along = np.meshgrid(
        np.tan(np.deg2rad(np.linspace(left, right, ceil((right - left) / step_x) + 1))),
        np.tan(np.deg2rad(np.linspace(bottom, top, ceil((top - bottom) / step_y) + 1))),
    )
    yaw = np.deg2rad(travel_yaw)
    rays = np.stack((across * np.cos(yaw) - along * np.sin(yaw),
                     across * np.sin(yaw) + along * np.cos(yaw),
                     -np.ones_like(across)), axis=-1)
    return rays / np.linalg.norm(rays, axis=-1, keepdims=True)


async def _raycast(query, raycast, app, rays):
    sequence = raycast.add_raycast_sequence()
    if sequence < 0:
        raise RuntimeError("三维场景无法创建射线采集队列。")
    try:
        result = raycast.submit_ray_to_raycast_sequence_array(sequence, rays)
        if result != query.Result.SUCCESS:
            raise RuntimeError(f"射线采集提交失败（{result.name}）。")
        try:
            async with asyncio.timeout(12):
                while True:
                    await app.next_update_async()
                    status, _, hits = raycast.get_latest_result_from_raycast_sequence_array(sequence)
                    if status == query.Result.SUCCESS and len(hits) == len(rays):
                        if any(hit.valid for hit in hits):
                            return hits
                    elif status not in (query.Result.SUCCESS, query.Result.RAYCAST_RESULT_NOT_READY):
                        raise RuntimeError(f"射线采集失败（{status.name}）。")
        except TimeoutError as error:
            raise RuntimeError("未收到有效点云。请确认数字港区画面正在渲染后重试。") from error
    finally:
        raycast.remove_raycast_sequence(sequence)


def _mounted_rays(query, stage, time_code, metres_per_unit, range_m, equipment):
    mounts = MOUNTS[equipment]
    parent_paths = dict.fromkeys(mount.parent_path for mount in mounts)
    transforms = {path: mount_transform(stage, path, time_code) for path in parent_paths}
    rays = []
    segments = {}
    for mount in mounts:
        transform = transforms[mount.parent_path]
        first = len(rays)
        if mount in TROLLEY_LIDAR_MOUNTS:
            position, yaw = trolley_scan_pose(transform, mount)
            directions = chain(trolley_scan_grid(yaw).reshape(-1, 3),
                               trolley_scan_grid(yaw, roi=True).reshape(-1, 3))
        else:
            position, yaw, pitch = world_pose(transform, mount.offset, mount.angles)
            directions = _scan_directions(yaw, pitch, rotary=mount.group == "trolley", downward=equipment == "sts01")
        rays.extend(
            query.Ray(position, tuple(direction), 0.25 / metres_per_unit, range_m / metres_per_unit, False)
            for direction in directions
        )
        segments[mount.id] = slice(first, len(rays))
    return rays, segments


def _survey_frame(stage, rig):
    from pxr import Gf, UsdGeom

    tracks = stage.GetPrimAtPath("/World/PortMapData/Yard_1C").GetAttribute("iecs:wheelTrackCenters").Get()
    across = (tracks[1] - tracks[0]).GetNormalized()
    along = Gf.Cross(Gf.Vec3d.ZAxis(), across)
    basis = Gf.Matrix4d(*across, 0., *along, 0., 0., 0., 1., 0., 0., 0., 0., 1.)
    source_to_model = Gf.Matrix4d(1).SetTranslate(-(tracks[0] + tracks[1]) / 2) * basis.GetInverse()
    transforms = UsdGeom.XformCache()
    rig_prim = stage.GetPrimAtPath(rig)
    return source_to_model, transforms, rig_prim


def _survey_mount_frame(stage, rig, host, bounds, survey):
    from pxr import Gf
    from waigaoqiao_cad_display import PARKED_SPREADER_FLOOR_M

    if rig == RTG06:
        return Gf.Matrix4d(1.)
    source_to_model, transforms, rig_prim = survey
    if host == "SurveySpreader":
        source = stage.GetPrimAtPath(RTG06 + "/SurveySpreader")
        bottom = bounds.ComputeWorldBound(source).ComputeAlignedRange().GetMin()[2]
        shift = PARKED_SPREADER_FLOOR_M - source_to_model.Transform(Gf.Vec3d(0, 0, bottom))[2]
        source_to_model *= Gf.Matrix4d(1).SetTranslate(Gf.Vec3d(0, 0, shift))
    operating = rig_prim.GetChild("Operating")
    moving = operating.GetChild(host.removeprefix("Survey")) if operating and host != "CADAssembly" else None
    return source_to_model * transforms.GetLocalToWorldTransform(moving if moving else rig_prim)


def survey_trolley_pose(stage, rig):
    from pxr import Gf, Usd, UsdGeom

    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"], False, True)
    trolley = stage.GetPrimAtPath(RTG06 + "/SurveyTrolley")
    deck = bounds.ComputeWorldBound(trolley).ComputeAlignedRange()
    if deck.IsEmpty():
        raise ValueError("当前场景缺少 RTG CAD 小车")
    frame = _survey_mount_frame(stage, rig, "SurveyTrolley", bounds, _survey_frame(stage, rig))
    local = deck.GetMidpoint()
    local[2] = deck.GetMin()[2] - .25
    eye = frame.Transform(local)
    axis = frame.TransformDir(Gf.Vec3d.XAxis())
    up = Gf.Vec3d(axis[0], axis[1], 0).GetNormalized()
    distance = max(1., eye[2] - frame.Transform(Gf.Vec3d(local[0], local[1], 0.))[2])
    return eye, eye - Gf.Vec3d(0., 0., distance), up, distance


def _cad_mount_rays(query, stage, time_code, scale, range_m, equipment, rig):
    from pxr import Gf, Usd, UsdGeom

    time = Usd.TimeCode.Default() if time_code is None else time_code
    bounds = UsdGeom.BBoxCache(time, ["default", "render"], False, True)
    rays, segments = [], {}
    if rig:
        survey = _survey_frame(stage, rig)
        frames = {host: _survey_mount_frame(stage, rig, host, bounds, survey) for host in CAD_GROUPS}
        for part, group in _cad_rtg_mounts(stage):
            body = part.GetChild("RTG_satin_black_machine_h")
            glass = part.GetChild("RTG_dark_glass")
            case = bounds.ComputeWorldBound(body if body else part).ComputeAlignedRange()
            if case.IsEmpty():
                continue
            frame = frames[part.GetParent().GetName()]
            face = bounds.ComputeWorldBound(glass).ComputeAlignedRange() if glass else None
            origin = frame.Transform(face.GetMidpoint() if face and not face.IsEmpty() else case.GetMidpoint())
            forward = origin - frame.Transform(case.GetMidpoint())
            yaw = degrees(atan2(forward[1], forward[0]))
            pitch = degrees(atan2(-forward[2], (forward[0] ** 2 + forward[1] ** 2) ** .5))
            # In the absence of an optical face, model the CAD-mounted scanners
            # with a simulated wide sweep; installation positions still come from CAD.
            directions = (_scan_directions(yaw, pitch, rotary=False) if forward.GetLength() > .005 else
                          _scan_directions(0., 70. if group == "spreader" else 0.,
                                           rotary=group != "spreader", downward=group == "spreader"))
            first = len(rays)
            rays.extend(query.Ray(tuple(origin), tuple(ray), .22 / scale, range_m / scale, False) for ray in directions)
            segments[part.GetName()] = slice(first, len(rays))
    else:
        cache = UsdGeom.XformCache(time)
        for mount in _cad_sts01_mounts(stage, _cad_sts01(stage)):
            pose = cache.GetLocalToWorldTransform(mount)
            origin = pose.ExtractTranslation()
            first = len(rays)
            # CAD mount local -Z denotes the optical axis.
            directions = _scan_directions(0., 90., rotary=False, downward=True)
            rays.extend(query.Ray(tuple(origin), tuple(pose.TransformDir(Gf.Vec3d(*ray)).GetNormalized()),
                                  .03 / scale, range_m / scale, False) for ray in directions)
            segments[mount.GetName()] = slice(first, len(rays))
    if not rays:
        raise ValueError("当前场景缺少可用的 CAD 雷达机位")
    return rays, segments


def _structure_views(stage, time_code):
    import numpy as np
    from pxr import Usd, UsdGeom

    prim = stage.GetPrimAtPath(RTG_PATH)
    if not prim:
        raise ValueError("场景中找不到主 RTG。")
    cache = UsdGeom.BBoxCache(
        Usd.TimeCode.Default() if time_code is None else time_code,
        [UsdGeom.Tokens.default_, UsdGeom.Tokens.render],
    )
    bounds = cache.ComputeWorldBound(prim).ComputeAlignedRange()
    if bounds.IsEmpty():
        raise ValueError("主 RTG 暂无可扫描的结构。")
    lower = np.asarray(bounds.GetMin())
    upper = np.asarray(bounds.GetMax())
    center = (lower + upper) / 2
    half_span = (upper - lower) / 2
    corners = np.array(np.meshgrid(*zip(lower, upper))).reshape(3, -1).T

    # Scan the sides and underside from low stations, then the top from above.
    for height in (lower[2] + half_span[2] * .44, upper[2] + half_span[2] * .85):
        for azimuth in np.deg2rad(np.arange(0, 360, 45)):
            offset = (half_span[:2] + 6) * [np.cos(azimuth), np.sin(azimuth)]
            origin = np.array([*(center[:2] + offset), height])
            yield origin, center, corners


def _structure_rays(query, views, metres_per_unit, range_m):
    import numpy as np

    for origin, center, corners in views:
        forward = center - origin
        forward /= np.linalg.norm(forward)
        right = np.cross(forward, [0, 0, 1])
        right /= np.linalg.norm(right)
        up = np.cross(right, forward)
        relative = corners - origin
        depths = relative @ forward
        u, v = np.vstack((relative @ right, relative @ up)) / depths
        horizontal = np.linspace(u.min() - .025, u.max() + .025, 76)
        vertical = np.linspace(v.min() - .025, v.max() + .025, 62)
        x, y = np.meshgrid(horizontal, vertical)
        directions = forward + x.reshape(-1, 1) * right + y.reshape(-1, 1) * up
        directions /= np.linalg.norm(directions, axis=1, keepdims=True)
        yield [
            query.Ray(tuple(origin), tuple(direction), .15 / metres_per_unit, range_m / metres_per_unit, False)
            for direction in directions
        ]


def _structure_part(path):
    if path.startswith(HOIST_PATH + "/"):
        return "spreader"
    name = path.rsplit("/", 1)[-1].lower()
    if path.startswith(TROLLEY_PATH + "/"):
        return "trolley"
    if any(term in name for term in ("wheel", "bogie", "tire", "tyre", "running_gear")):
        return "running_gear"
    if any(term in name for term in ("column", "diagonal_brace", "portal_side_diagonal")):
        return "columns"
    if "girder" in name or "beam" in name:
        return "beams"
    return "other"


def _yard_stats(hits, paths, segments):
    return_counts = {name: sum(hit.valid for hit in hits[segment]) for name, segment in segments.items()}
    container_hits = ["container" in path.lower() for path in paths]
    return_counts["containers"] = sum(container_hits)
    return_counts["column_containers"] = sum(
        sum(container_hits[segments[mount.id]]) for mount in SIM_MOUNTS
        if mount.group == "column" and mount.id in segments
    )
    # The main gantry travels along scene Y. Use the hit normal to distinguish
    # longitudinal box ends from box roofs and the sides parallel to travel.
    end_faces = Counter(positive_y=0, negative_y=0)
    end_face_scanners = {}
    for name, segment in segments.items():
        faces = Counter(
            "positive_y" if normal_y > 0 else "negative_y"
            for hit, is_container in zip(hits[segment], container_hits[segment])
            if is_container and abs(normal_y := hit.normal[1]) >= .9
        )
        end_faces.update(faces)
        end_face_scanners[name] = sum(faces.values())
    return {"returns": return_counts, "end_faces": dict(end_faces), "end_face_scanners": end_face_scanners}


async def _scan_structure(query, raycast, app, stage, time_code, metres_per_unit, range_m):
    views = list(_structure_views(stage, time_code))
    point_hits = []
    parts = Counter()
    rays = []
    for index, view_rays in enumerate(_structure_rays(query, views, metres_per_unit, range_m), 1):
        rays.extend(view_rays)
        if index % 4 and index < len(views):
            continue
        for hit in await _raycast(query, raycast, app, rays):
            if not hit.valid:
                continue
            path = hit.get_target_usd_path()
            if path.startswith(RTG_PATH + "/"):
                point_hits.append(tuple(hit.hit_position))
                parts[_structure_part(path)] += 1
        rays.clear()
    if not point_hits:
        raise ValueError("未命中主 RTG。请确认设备已加载，或增大量程后重试。")
    return point_hits, {"view_count": len(views), "parts": dict(parts)}


def _ship_points(hits, paths, segments, *, vessel=None, bay_window=None, world_to_ship=None, crane="STS_01"):
    from pxr import Gf
    from large_vessel_layout import SHIP

    vessel = vessel or SHIP
    points, labels = [], []
    faces = Counter(top=0, side=0)
    returns = {}
    for name, segment in segments.items():
        count = 0
        for hit, path in zip(hits[segment], paths[segment]):
            if not path.startswith(vessel + "/"):
                continue
            point = tuple(hit.hit_position)
            station = world_to_ship.Transform(Gf.Vec3d(*point))[1] if world_to_ship is not None else point[1]
            if bay_window and not bay_window[0] <= station <= bay_window[1]:
                continue
            relative = path[len(vessel):]
            box = relative.startswith(("/StructureSlots/", "/DemoCargo/", "/DispatchCargo/", "/Model/Bay", "/Model/HoldBay", "/Model/STS03_Double20")) or "container" in relative.lower()
            points.append(point)
            labels.append(int(box))
            count += 1
            if box:
                if hit.normal[2] >= .9:
                    faces["top"] += 1
                elif abs(hit.normal[2]) <= .15:
                    faces["side"] += 1
        returns[name] = count
    if not points and not bay_window:
        raise ValueError(f"本次未扫到船体。请将 {crane} 小车移到船箱区上方，或选用更大量程。")
    return points, labels, {"returns": returns, "ship_faces": dict(faces)}


async def _scan_mounted(stage, range_m, equipment):
    import omni.kit.app
    import omni.kit.raycast.query as query
    from omni.kit.viewport.utility import get_active_viewport
    from pxr import UsdGeom

    viewport = get_active_viewport()
    app = omni.kit.app.get_app()
    time_code = viewport.time if viewport else None
    metres_per_unit = UsdGeom.GetStageMetersPerUnit(stage)
    raycast = query.acquire_raycast_query_interface()
    rig = survey_rtg_path(stage) if equipment == "rtg" else None
    if rig or (equipment == "sts01" and _cad_sts01(stage)):
        rays, segments = _cad_mount_rays(query, stage, time_code, metres_per_unit, range_m, equipment, rig)
    else:
        rays, segments = _mounted_rays(query, stage, time_code, metres_per_unit, range_m, equipment)
    hits = await _raycast(query, raycast, app, rays)
    paths = [hit.get_target_usd_path() if hit.valid else "" for hit in hits]
    return hits, paths, segments, (query, raycast, app, time_code, metres_per_unit)


async def scan_ship(stage, range_m):
    if message := capture_unavailable(stage, "sts01"):
        raise ValueError(message)
    hits, paths, segments, _ = await _scan_mounted(stage, range_m, "sts01")
    crane = _cad_sts01(stage)
    vessel = crane.GetAttribute("sts:servingVessel").Get() if crane else None
    return _ship_points(hits, paths, segments, vessel=vessel)


async def capture(stage, project_root, range_m, equipment="rtg"):
    if equipment.startswith("sts") and equipment != "sts01":
        from .cad_ship_scan import capture_current_bay

        return await capture_current_bay(stage, project_root, range_m, equipment.upper().replace("STS", "STS_"))

    if message := capture_unavailable(stage, equipment):
        raise ValueError(message)
    hits, paths, segments, context = await _scan_mounted(stage, range_m, equipment)
    query, raycast, app, time_code, metres_per_unit = context
    if equipment == "sts01":
        crane = _cad_sts01(stage)
        vessel = crane.GetAttribute("sts:servingVessel").Get() if crane else None
        points, labels, stats = _ship_points(hits, paths, segments, vessel=vessel)
    else:
        rig = survey_rtg_path(stage)
        stats = _yard_stats(hits, paths, segments)
        points = [tuple(hit.hit_position) for hit in hits if hit.valid]
        labels = [
            2 if path.startswith((rig or RTG_PATH) + "/") else int("container" in path.lower())
            for hit, path in zip(hits, paths) if hit.valid
        ]
        if not rig:
            structure_points, structure_stats = await _scan_structure(
                query, raycast, app, stage, time_code, metres_per_unit, range_m,
            )
            points.extend(structure_points)
            labels.extend([2] * len(structure_points))
            stats.update(structure_stats)
        elif not points:
            raise ValueError("CAD 雷达在所选量程内没有返回点，请检查设备位置和量程。")
    return await export_capture(project_root, points, labels, stats, metres_per_unit, range_m, capture_key(stage, equipment),
                                len(segments), mode="ship" if equipment == "sts01" else "combined")


async def export_capture(project_root, points, labels, stats, metres_per_unit, range_m, equipment,
                         scanner_count, *, mode):
    import numpy as np

    points = np.asarray(points, dtype=np.float32) * metres_per_unit
    labels = np.asarray(labels, dtype=np.uint8)
    # Prefer the RTG or box classification if neighbouring surfaces share a voxel.
    priority = np.argsort(-labels.astype(np.int8), kind="stable")
    _, keep = np.unique(np.floor(points[priority] / 0.035).astype(np.int32), axis=0, return_index=True)
    keep = priority[keep]
    points, labels = points[keep], labels[keep]
    surroundings, containers, rtg = (int(count) for count in np.bincount(labels, minlength=3))
    capture_id = uuid4().hex
    result = {
        "point_count": len(points),
        "point_counts": {"surroundings": surroundings, "containers": containers, "rtg": rtg},
        "equipment": equipment,
        "mode": mode,
        "frame": "world",
        "range_m": range_m,
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "scanner_count": scanner_count,
        **stats,
        "preview": {"url": f"/api/sim/pointcloud/{capture_id}/preview", "colors": POINT_COLORS},
        "files": {
            extension: f"/api/sim/pointcloud/{capture_id}/{extension}"
            for extension in FORMATS
        },
    }
    await asyncio.to_thread(_export, project_root, capture_id, points, labels, result)
    return result


def _directory(project_root):
    return Path(project_root) / "outputs" / "rtg_pointcloud" / "sim"


def _export(project_root, capture_id, points, labels, result):
    import numpy as np
    from rtg_yard_lidar import write_npy, write_pcd

    directory = _directory(project_root)
    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory) as temporary:
        bundle = Path(temporary) / capture_id
        bundle.mkdir()
        stem = bundle / f"{result['equipment']}_{capture_id}"
        colors = np.asarray(POINT_COLORS, dtype=np.uint8)[labels]
        with stem.with_suffix(".ply").open("w", encoding="ascii", newline="\n") as stream:
            stream.write(
                f"ply\nformat ascii 1.0\nelement vertex {len(points)}\n"
                "property float x\nproperty float y\nproperty float z\n"
                "property uchar red\nproperty uchar green\nproperty uchar blue\nend_header\n"
            )
            np.savetxt(stream, np.column_stack((points, colors)), fmt="%.6f %.6f %.6f %d %d %d")
        write_pcd(stem.with_suffix(".pcd"), points)
        write_npy(stem.with_suffix(".npy"), points)
        with stem.with_suffix(".preview").open("wb") as stream:
            stream.write(points.astype("<f4", copy=False).tobytes())
            stream.write(labels.tobytes())
        bundle.rename(directory / capture_id)
        latest = Path(temporary) / LATEST_FILES[result["equipment"]]
        latest.write_text(json.dumps(result), encoding="utf-8")
        latest.replace(directory / latest.name)


def latest_result(project_root, equipment="rtg"):
    try:
        return json.loads((_directory(project_root) / LATEST_FILES[equipment]).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def download(project_root, capture_id, extension):
    if not re.fullmatch(r"[0-9a-f]{32}", capture_id) or extension not in (*FORMATS, "preview"):
        return None
    directory = _directory(project_root).resolve()
    for equipment in LATEST_FILES:
        path = (directory / capture_id / f"{equipment}_{capture_id}.{extension}").resolve()
        if path.is_relative_to(directory) and path.is_file():
            return path
    return None
