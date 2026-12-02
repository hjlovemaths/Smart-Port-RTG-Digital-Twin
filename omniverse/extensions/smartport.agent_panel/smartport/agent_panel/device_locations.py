"""Read device poses in the shared demonstration map coordinates."""

import math
import re

from .viewport_navigation import STATIC_RTG_NAMES
from . import imported_sts

RTG_ROOT = "/World/PortAndRTG/RTG_PRIMARY_DYNAMIC"
PORT_ROOT = "/World/PortAndRTG"
STS_ROOT = "/World/STSControls"
PARK = "/World/ParkedYardTrucks"
CAD_PARK = "/World/WaterfrontCadTrucks"
EXTERNAL = "/World/IECS/ExternalTrucks"
TRUCK_MARKERS = "/World/IECS/TruckMarkers/"
RTG_STATIC = "/World/PortAndRTG/SMART_PORT_STATIC_RTG_YARD_"
TRUCK_REPLACEMENTS = (
    "/World/TruckDriverDemo/Truck",
    "/World/ShipToYardTransfer/Truck",
    "/World/YardToShipTransfer/Truck",
)
TASK_TRUCK = "/World/LiveContainers/LiveTaskTruck"

# WGS 84 local east/north scale at the demonstration origin (0°, 0°).
# A tangent-plane approximation is sufficient for this sub-kilometre scene.
_WGS84_A = 6378137.0
_WGS84_F = 1 / 298.257223563
_EAST_METRES_PER_DEGREE = math.radians(1) * _WGS84_A
_NORTH_METRES_PER_DEGREE = _EAST_METRES_PER_DEGREE * (1 - _WGS84_F * (2 - _WGS84_F))


def map_coordinates(scene_x_m, scene_y_m):
    # The quay is toward -X; the control center is toward +X and +Y.
    return {"longitude": scene_y_m / _EAST_METRES_PER_DEGREE, "latitude": -scene_x_m / _NORTH_METRES_PER_DEGREE}


def _region(name, x_min, y_min, x_max, y_max, kind):
    return {"name": name, "kind": kind, "sw": map_coordinates(x_max, y_min), "ne": map_coordinates(x_min, y_max)}


def _map_layout(stage):
    from build_ground_traffic_network import CAUSEWAYS, GATE_Y
    from yard_coordinate_mapping import YARD_BLOCKS, YARD_LAYOUT_START_Y_M
    from yard_extension_layout import (
        DECK_END_X, DECK_START_X, DECK_Y_RANGE, EXTENSION_ROOT, EXTENSION_YARDS,
        PUBLIC_AREA_ROOT, PUBLIC_AREA_X_RANGE, PUBLIC_AREA_Y_RANGE,
    )

    shift = _attr(stage.GetPrimAtPath(EXTENSION_ROOT), "yard:parkingShiftX", 0)
    regions = [
        _region("岸桥码头", -256, -10, -201.5, 505, "land"),
        _region("堆场", -101.5, -12, 154, 503, "land"),
    ]
    regions.extend(_region("", -202, y - 3.7, -101, y + 3.7, "bridge") for y in CAUSEWAYS)
    regions.extend(
        _region(block.name, -73, YARD_LAYOUT_START_Y_M + block.start_m,
                88, YARD_LAYOUT_START_Y_M + block.end_m, "yard")
        for block in YARD_BLOCKS
    )
    x_max = 166
    if stage.GetPrimAtPath(EXTENSION_ROOT):
        x_max = DECK_END_X + 12
        regions.append(_region("扩建堆场", DECK_START_X, DECK_Y_RANGE[0], DECK_END_X, DECK_Y_RANGE[1], "land"))
        regions.extend(_region(block.name, min(EXTENSION_YARDS.values()) - 5, YARD_LAYOUT_START_Y_M + block.start_m,
                               max(EXTENSION_YARDS.values()) + 11, YARD_LAYOUT_START_Y_M + block.end_m, "yard")
                       for block in YARD_BLOCKS)
        if stage.GetPrimAtPath(PUBLIC_AREA_ROOT):
            regions.append(_region("公共服务区", PUBLIC_AREA_X_RANGE[0], PUBLIC_AREA_Y_RANGE[0],
                                   PUBLIC_AREA_X_RANGE[1], PUBLIC_AREA_Y_RANGE[1], "public"))
    regions.extend((
        _region("停车区", 129 + shift, 63, 148 + shift, 212, "parking"),
        _region("停车区", 128 + shift, 290, 148 + shift, 346, "parking"),
        _region("闸口", 125 + shift, GATE_Y - 5, 151 + shift, GATE_Y + 5, "bridge"),
    ))
    return {
        "name": "演示坐标 · 场景 +Y 向东，−X 向北",
        "origin": map_coordinates(0, 0),
        "bounds": _region("", -276, -26, x_max, 522, "water"),
        "aspect_ratio": 548 / (x_max + 276),
        "regions": regions,
        # Center of the existing control center in build_port_service_areas.py.
        "control_center": map_coordinates(138 + shift, 470),
    }


def _attr(prim, name, default=None):
    attribute = prim.GetAttribute(name) if prim else None
    value = attribute.Get() if attribute else None
    return default if value is None else value


def _truck_name(number):
    return f"{number:02d} 号集卡"


def _park_name(name):
    match = re.fullmatch(r"Group([12])_Bay(0[1-9]|10)", name)
    if match:
        return _truck_name((int(match[1]) - 1) * 10 + int(match[2]))
    return None


def _device_root(hit_path):
    suffix = hit_path.split("/")
    if hit_path == RTG_ROOT or hit_path.startswith(RTG_ROOT + "/"):
        return RTG_ROOT, "rtg", "主 RTG"
    if hit_path.startswith(PORT_ROOT + "/") and re.fullmatch(r"RTG_(0[1-9]|1\d|2[0-4])", suffix[3]):
        return "/".join(suffix[:4]), "rtg", suffix[3]
    if hit_path.startswith(RTG_STATIC):
        root = "/".join(suffix[:4])
        suffix_code = root[len(RTG_STATIC):]
        if suffix_code in STATIC_RTG_NAMES:
            return root, "rtg", suffix_code + " RTG"
    if hit_path.startswith(STS_ROOT + "/") and re.fullmatch(r"STS_\d{2}", suffix[3]):
        return "/".join(suffix[:4]), "sts", suffix[3]
    if hit_path.startswith(imported_sts.CRANE_ROOT + "/") and suffix[3] in imported_sts.CRANES:
        return "/".join(suffix[:4]), "sts", suffix[3] + " · 防城港岸桥"
    if hit_path.startswith(PARK + "/") and (label := _park_name(suffix[3])):
        return "/".join(suffix[:4]), "truck", label
    if hit_path.startswith(CAD_PARK + "/") and (match := re.fullmatch(r"Truck_(2[1-6])", suffix[3])):
        return "/".join(suffix[:4]), "truck", _truck_name(int(match[1]))
    if hit_path.startswith(EXTERNAL + "/") and re.fullmatch(r"EXT_\d+", suffix[4]):
        return "/".join(suffix[:5]), "truck", suffix[4].replace("_", "-")
    for path in (*TRUCK_REPLACEMENTS, TASK_TRUCK, "/World/STSUnloadTask/Truck"):
        if hit_path == path or hit_path.startswith(path + "/"):
            label = _truck_name(1) if path in TRUCK_REPLACEMENTS else "作业集卡"
            return path, "truck", label
    return None


def _local_position(stage, path, time):
    from pxr import UsdGeom

    prim = stage.GetPrimAtPath(path)
    if prim:
        return UsdGeom.Xformable(prim).GetLocalTransformation(time).ExtractTranslation()
    return None


def _rtg_axes(stage, time, path=RTG_ROOT):
    from pxr import UsdGeom, UsdPhysics
    import rtg_live_control as rtg

    paths = tuple(path + axis.removeprefix(RTG_ROOT) for axis in (rtg.GANTRY_PATH, rtg.TROLLEY_PATH, rtg.HOIST_PATH))
    gantry = stage.GetPrimAtPath(paths[0])
    task_motion = gantry and any(
        op.GetOpName() in ("xformOp:transform:shipTransfer", "xformOp:transform:stsYardTask", "xformOp:transform:iecsRtg")
        for op in UsdGeom.Xformable(gantry).GetOrderedXformOps()
    )
    if path != RTG_ROOT or task_motion:
        g, t, h = (_local_position(stage, axis, time) for axis in paths)
        if g is not None and t is not None and h is not None:
            return {"gantry": rtg.gantry_usd_to_actual(g[1]), "trolley": t[0], "hoist": h[2]}, "大车为工程坐标，小车与吊具为场景轴位移"
        if path != RTG_ROOT:
            return {}, "RTG 场景轴位置暂不可用"

    values = {}
    for axis, path, converter in (
        ("gantry", rtg.GANTRY_JOINT_PATH, rtg.gantry_usd_to_actual),
        ("trolley", rtg.TROLLEY_JOINT_PATH, rtg.trolley_usd_to_actual),
        ("hoist", rtg.HOIST_JOINT_PATH, rtg.hoist_usd_to_actual),
    ):
        joint = stage.GetPrimAtPath(path)
        if joint:
            value = UsdPhysics.DriveAPI.Get(joint, UsdPhysics.Tokens.linear).GetTargetPositionAttr().Get()
            if value is not None and math.isfinite(value):
                values[axis] = converter(value)
    return values, "RTG 工程轴位置"


def _sts_axes(stage, path, prim):
    from sts_control import INITIAL

    # The STS controller authors these actual motion deltas for manual and task moves.
    axes = dict(INITIAL)
    axes["hoist"] += _attr(prim, "sts:raisedHomeOffset", 0)
    for axis, part, index, sign in (
        ("gantry", "/Gantry", 0, -1),
        ("trolley", "/Gantry/Trolley", 1, -1),
        ("hoist", "/Gantry/Trolley/Hoist", 2, 1),
    ):
        delta = _attr(stage.GetPrimAtPath(path + part), "xformOp:transform:stsControl")
        if delta is not None:
            axes[axis] += sign * delta.ExtractTranslation()[index]
    return {axis: axes[axis] for axis in ("gantry", "trolley", "hoist")}


def _port_rtgs(stage):
    from rtg_transfer_motion import YARD_OFFSETS, rtg_path
    from yard_coordinate_mapping import RTG_LATERAL_ALIGNMENT_X_M, YARD_COLUMN_CENTERS_X
    from yard_extension_layout import EXTENSION_YARDS

    fleet = {rtg_path(number): number for number in (*YARD_OFFSETS, *EXTENSION_YARDS)
             if stage.GetPrimAtPath(rtg_path(number))}
    if not any(path != RTG_ROOT for path in fleet):
        return {}, {}
    centers = tuple(reversed(YARD_COLUMN_CENTERS_X))
    static_roots = {}
    for name in STATIC_RTG_NAMES:
        path = RTG_STATIC + name
        x = _attr(stage.GetPrimAtPath(path), "rtg:yardColumnCenterX")
        if x is not None:
            number = min(YARD_OFFSETS, key=lambda n: abs(centers[n - 1] + RTG_LATERAL_ALIGNMENT_X_M - x))
            if abs(centers[number - 1] + RTG_LATERAL_ALIGNMENT_X_M - x) < 1:
                dynamic_path = rtg_path(number)
                if dynamic_path in fleet and dynamic_path != RTG_ROOT:
                    static_roots[path] = dynamic_path
    return fleet, static_roots


def _visible(prim, time):
    from pxr import UsdGeom

    return bool(prim and prim.IsActive() and UsdGeom.Imageable(prim).ComputeVisibility(time) != UsdGeom.Tokens.invisible)


def _device(stage, description, transforms, fleet, static_roots):
    from pxr import UsdGeom

    path, kind, name = description
    prim = stage.GetPrimAtPath(path)
    time = transforms.GetTime()
    visible = _visible(prim, time)
    yard_number = fleet.get(path)
    if not prim or not prim.IsActive() or (not visible and not yard_number):
        return None
    axes, basis = {}, ""
    anchor = prim
    if path.startswith(imported_sts.CRANE_ROOT + "/"):
        axes, basis = imported_sts.positions(prim), "大车和小车相对 CAD 初始位置；吊具为底面高度，向上为正"
    elif kind == "sts":
        anchor = stage.GetPrimAtPath(path + "/Gantry") or prim
        axes, basis = _sts_axes(stage, path, prim), "STS 本机轴位置"
    elif path == RTG_ROOT or yard_number:
        from rtg_live_control import GANTRY_PATH

        anchor = stage.GetPrimAtPath(path + GANTRY_PATH.removeprefix(RTG_ROOT)) or prim
        if visible and prim.IsInstance():
            basis = "扩建堆场待命模型"
        elif visible:
            axes, basis = _rtg_axes(stage, time, path)
        else:
            basis = "待命 · 全港联动时显示作业模型"
            for fallback, equipment in static_roots.items():
                if equipment == path and _visible(parked := stage.GetPrimAtPath(fallback), time):
                    anchor = parked
                    visible = True
                    break
    elif kind == "rtg":
        basis = "静态模型，无独立轴读数"

    position = transforms.GetLocalToWorldTransform(anchor).ExtractTranslation()
    if path.startswith(CAD_PARK + "/"):
        local_anchor = _attr(prim, "vehicle:mapAnchor")
        if local_anchor is not None:
            position = transforms.GetLocalToWorldTransform(prim).Transform(local_anchor)
    unit = UsdGeom.GetStageMetersPerUnit(stage)
    scene_x, scene_y = position[0] * unit, position[1] * unit
    if kind == "rtg" and str(anchor.GetPath()).startswith(RTG_STATIC):
        scene_x = _attr(anchor, "rtg:yardColumnCenterX", scene_x)
        scene_y = _attr(anchor, "rtg:parkingCenterY", scene_y)
    device = {
        "id": path, "kind": kind, "name": name, "position": map_coordinates(scene_x, scene_y),
        "axes": axes, "axis_basis": basis,
    }
    if yard_number:
        device.update(name=f"RTG_{yard_number:02d} · {yard_number} 号场" + ("（主 RTG）" if path == RTG_ROOT else ""),
                      yard=yard_number, view_path=str(anchor.GetPath()), visible=visible)
    return device


def device_for_hit(stage, path, time):
    from pxr import UsdGeom

    if path.startswith(TRUCK_MARKERS):
        marker = path[len(TRUCK_MARKERS):].split("/", 1)[0]
        if marker.startswith("EXT_"):
            path = f"{EXTERNAL}/{marker}"
        elif (match := re.fullmatch(r"ITT_(00[1-9]|01\d|020)", marker)):
            group, slot = divmod(int(match[1]) - 1, 10)
            path = f"{PARK}/Group{group + 1}_Bay{slot + 1:02d}"
    description = _device_root(path)
    if path.startswith("/World/ParkedTruckNumbers/Truck"):
        match = re.fullmatch(r"Truck(0[1-9]|1\d|20)", path.split("/")[3])
        if match:
            number = int(match[1])
            group, slot = divmod(number - 1, 10)
            description = (f"{PARK}/Group{group + 1}_Bay{slot + 1:02d}", "truck", _truck_name(number))
    if not description:
        return None
    fleet, static_roots = _port_rtgs(stage) if description[1] == "rtg" else ({}, {})
    if description[0] in static_roots:
        if not _visible(stage.GetPrimAtPath(description[0]), time):
            return None
        description = _device_root(static_roots[description[0]])
    return _device(stage, description, UsdGeom.XformCache(time), fleet, static_roots)


def device_map_scan(stage, time):
    """Return the layout and a scan that reads at most one device per step."""
    from pxr import UsdGeom

    transforms = UsdGeom.XformCache(time)
    fleet, static_roots = _port_rtgs(stage)
    paths = list(fleet) or [RTG_ROOT]
    paths.extend((TASK_TRUCK, "/World/STSUnloadTask/Truck", *TRUCK_REPLACEMENTS))
    # The port root also contains thousands of visual assets. Only named
    # static RTGs can contribute map entries from this part of the stage.
    paths.extend(path for name in STATIC_RTG_NAMES if (path := RTG_STATIC + name) not in static_roots)
    for parent in (STS_ROOT, imported_sts.CRANE_ROOT, PARK, CAD_PARK, EXTERNAL):
        root = stage.GetPrimAtPath(parent)
        if root:
            paths.extend(str(child.GetPath()) for child in root.GetChildren())
    def devices():
        for path in dict.fromkeys(paths):
            description = _device_root(path)
            yield _device(stage, description, transforms, fleet, static_roots) if description else None

    return _map_layout(stage), devices()


def device_map_state(stage, time):
    layout, devices = device_map_scan(stage, time)
    return {"map": layout, "devices": [device for device in devices if device is not None]}
