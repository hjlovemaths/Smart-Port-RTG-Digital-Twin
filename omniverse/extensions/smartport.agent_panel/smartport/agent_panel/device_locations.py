"""Read device poses in the shared demonstration map coordinates."""

import math
import re

from .viewport_navigation import STATIC_RTG_NAMES
from . import imported_sts, production_devices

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


def _region(name, x_min, y_min, x_max, y_max, kind, yard_id=None):
    region = {"name": name, "kind": kind, "sw": map_coordinates(x_max, y_min), "ne": map_coordinates(x_min, y_max)}
    if yard_id:
        region.update(yard_id=yard_id, scene_bounds=[x_min, y_min, x_max, y_max])
    return region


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
                88, YARD_LAYOUT_START_Y_M + block.end_m, "yard", "main/"+block.name)
        for block in YARD_BLOCKS
    )
    x_max = 166
    if stage.GetPrimAtPath(EXTENSION_ROOT):
        x_max = DECK_END_X + 12
        regions.append(_region("扩建堆场", DECK_START_X, DECK_Y_RANGE[0], DECK_END_X, DECK_Y_RANGE[1], "land"))
        regions.extend(_region(block.name, min(EXTENSION_YARDS.values()) - 5, YARD_LAYOUT_START_Y_M + block.start_m,
                               max(EXTENSION_YARDS.values()) + 11, YARD_LAYOUT_START_Y_M + block.end_m, "yard",
                               "extension/"+block.name)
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
        "size_m": {"width": 548, "height": x_max + 276},
        "regions": regions,
        # Center of the existing control center in build_port_service_areas.py.
        "control_center": map_coordinates(138 + shift, 470),
    }


def _survey_coordinates(stage):
    lon, lat = _attr(stage.GetPrimAtPath("/World/PortMapData"), "iecs:originLonLat")
    phi = math.radians(lat)
    eccentricity = _WGS84_F * (2 - _WGS84_F)
    scale = math.sqrt(1 - eccentricity * math.sin(phi)**2)
    east = _EAST_METRES_PER_DEGREE * math.cos(phi) / scale
    north = _NORTH_METRES_PER_DEGREE / scale**3

    def convert(x, y):
        return {"longitude": lon + x / east, "latitude": lat + y / north}

    return convert


def _survey_yard_corners(yard):
    import numpy as np

    points = np.asarray(_attr(yard, "iecs:bayCornersENU"))
    centers = _attr(yard, "iecs:bayCentersENU")
    dx, dy = (centers[-1] - centers[0]).GetNormalized()
    # Fit the measured footprint in yard axes, then return it in east/north.
    x, y = points.T
    along, across = dx*x + dy*y, -dy*x + dx*y
    lo, hi = float(along.min()), float(along.max())
    left, right = float(across.min()), float(across.max())
    return [(dx*a-dy*b, dy*a+dx*b) for a, b in ((lo,left), (hi,left), (hi,right), (lo,right))]


def _survey_layout(stage, to_geo):
    from build_waigaoqiao_parking import PARKING_ID, PARKING_PATH
    from build_waigaoqiao_port_basemap import basemap_metadata
    from build_waigaoqiao_stacks import bounds
    from waigaoqiao_runtime import yard_records

    regions = []
    for yard in yard_records(stage):
        corners = _survey_yard_corners(yard)
        x0, y0, x1, y1 = bounds(corners)
        area = _attr(yard, "iecs:area")
        regions.append({"name": area, "kind": "yard", "yard_id": area,
                        "polygon": [to_geo(*p) for p in corners],
                        "sw": to_geo(x0, y0), "ne": to_geo(x1, y1)})
    parking = stage.GetPrimAtPath(PARKING_PATH)
    if parking:
        corners = _attr(parking, "parking:cornersENU")
        x0, y0, x1, y1 = bounds(corners)
        regions.append({"name": "停车场", "kind": "parking", "yard_id": PARKING_ID,
                        "polygon": [to_geo(*p) for p in corners],
                        "sw": to_geo(x0, y0), "ne": to_geo(x1, y1)})
    (x0, y0, x1, y1), basemap_url = basemap_metadata()
    width, height = x1 - x0, y1 - y0
    return {"name": "外高桥四期 · 测绘坐标", "origin": to_geo(0, 0),
            "bounds": {"sw": to_geo(x0, y0), "ne": to_geo(x1, y1)},
            "size_m": {"width": width, "height": height}, "aspect_ratio": width / height,
            "basemap_url": basemap_url, "regions": regions}


def map_yard_bounds(stage, yard_id):
    from build_waigaoqiao_parking import PARKING_ID, PARKING_PATH
    from waigaoqiao_runtime import is_waigaoqiao_kit, yard_records
    from build_waigaoqiao_stacks import bounds

    if is_waigaoqiao_kit(stage):
        parking = stage.GetPrimAtPath(PARKING_PATH)
        if yard_id == PARKING_ID and parking:
            return bounds(_attr(parking, "parking:cornersENU")), (0, 1, 0)
        for yard in yard_records(stage):
            if _attr(yard, "iecs:area") == yard_id:
                return bounds(_survey_yard_corners(yard)), (0, 1, 0)
    else:
        for region in _map_layout(stage)["regions"]:
            if region.get("yard_id") == yard_id:
                return region["scene_bounds"], (-1, 0, 0)
    raise ValueError("所选堆场不在当前设备地图中")


def _survey_device(stage, record, prim, transforms, to_geo):
    name = record.GetName()
    if name == "Truck_01":
        active = stage.GetPrimAtPath("/World/TruckDriverDemo/Truck")
        if _visible(active, transforms.GetTime()):
            prim = active
    if not _visible(prim, transforms.GetTime()):
        return None
    path = str(prim.GetPath())
    kind = "rtg" if name.startswith("RTG_") else "sts" if name.startswith("STS_") else "truck"
    anchor = _attr(record, "smartPort:siteAnchor")
    gantry = stage.GetPrimAtPath(path + "/Gantry")
    if gantry or kind in {"truck", "rtg"} or anchor is None:
        anchor = transforms.GetLocalToWorldTransform(gantry or prim).ExtractTranslation()
    axes = {}
    basis = "外高桥场景坐标"
    if path.startswith(imported_sts.CRANE_ROOT + "/"):
        axes = imported_sts.positions(prim)
        basis = "岸桥 CAD 轴位置，单位为米"
    elif kind == "sts" and gantry:
        axes = _sts_axes(stage, path, prim)
        basis = "岸桥轴位置，单位为米"
    elif name == "RTG_06":
        from rtg06_driver_runtime import survey_rtg06_status

        state = survey_rtg06_status(stage)
        if state:
            axes = {axis: state[axis+"_m"] for axis in ("gantry", "trolley", "hoist")}
            basis = "大车和小车相对初始位，吊具为场景高度"
    elif _attr(record, "smartPort:deviceId") == "RTG_220":
        from waigaoqiao_twin_driver import twin_status

        twin = twin_status(stage)
        sample = twin.get("sample") or {}
        pose = sample.get("pose")
        if sample.get("device") == "RTG_220" and isinstance(pose, dict) and not twin.get("stale", True):
            for axis, field in (("gantry", "bigcarElecDistance"), ("trolley", "trolleyMeter"), ("hoist", "hoistMeter")):
                value = pose.get(field)
                if type(value) in (float, int) and math.isfinite(value):
                    axes[axis] = value
        basis = "PLC 米值 · 大车为电气侧位置"
    display = record.GetDisplayName() or name
    device = {"id": path, "kind": kind, "name": display, "position": to_geo(*anchor[:2]),
              "axes": axes, "axis_basis": basis, "view_path": path, "visible": True}
    if kind == 'truck':
        from port_equipment_labels import vehicle_type

        key = _attr(record, 'smartPort:deviceId', name)
        device['vehicle_type'] = vehicle_type(key, prim)
        if load := prim.GetChild('ProtocolLoad'):
            device['container_on_vehicle'] = _attr(load, 'iecs:container') or ''
    if kind == "rtg":
        if area := (_attr(prim, "smartPort:liveYard") or _attr(record, "smartPort:siteArea")):
            device["yard"] = area
        if _attr(record, "smartPort:operatingMode") == "static":
            device["operating_mode"] = "static"
            device["axis_basis"] = f"{area} 堆场 · 静态布置" if area else "静态布置"
    return device


def _attr(prim, name, default=None):
    attribute = prim.GetAttribute(name) if prim else None
    value = attribute.Get() if attribute else None
    return default if value is None else value


def _parking_device(key, prim, transforms, to_geo):
    from port_registered_parking import REGISTERED_PREFIXES
    from port_equipment_labels import vehicle_type

    if not _visible(prim, transforms.GetTime()):
        return None
    path = str(prim.GetPath())
    xyz = transforms.GetLocalToWorldTransform(prim).ExtractTranslation()
    kind = vehicle_type(key, prim)
    name = prim.GetDisplayName() or key
    number = _attr(prim, 'smartPort:registryNumber')
    if number and number != name and (kind == 'aiv' or key.startswith(REGISTERED_PREFIXES)):
        name = f'{number} · {name}'
    return dict(id=path, kind='truck', name=name, position=to_geo(*xyz[:2]), axes={},
                axis_basis='停车场', view_path=path, visible=True, vehicle_type=kind)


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

    fleet = {}
    for number in (*YARD_OFFSETS, *EXTENSION_YARDS):
        path = rtg_path(number)
        prim = stage.GetPrimAtPath(path)
        if prim and prim.IsActive():
            fleet[path] = number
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
    device_id = _attr(prim, "smartPort:deviceId") if path == RTG_ROOT else None
    device = {
        "id": path, "kind": kind, "name": name, "position": map_coordinates(scene_x, scene_y),
        "axes": axes, "axis_basis": basis,
    }
    if yard_number:
        device.update(name=f"RTG_{yard_number:02d} · {yard_number} 号场" + ("（主 RTG）" if path == RTG_ROOT else ""),
                      yard=yard_number, view_path=str(anchor.GetPath()), visible=visible)
    if device_id:
        device.update(name=device_id, view_path=str(anchor.GetPath()), visible=visible)
    return device


def rtg_device(stage, rtg_id, time):
    from waigaoqiao_runtime import device_records, is_waigaoqiao_kit

    if is_waigaoqiao_kit(stage):
        path = next((str(prim.GetPath()) for record, prim in device_records(stage)
                     if rtg_id in (record.GetName(), _attr(record, "smartPort:deviceId"))
                     and _visible(prim, time)), None)
    else:
        from rtg_transfer_motion import rtg_path

        primary_id = _attr(stage.GetPrimAtPath(RTG_ROOT), "smartPort:deviceId")
        path = RTG_ROOT if rtg_id == primary_id else rtg_path(int(rtg_id.split("_")[1]))
    return device_for_hit(stage, path, time) if path else None


def _fleet_hit_path(stage, path, time, world_position):
    from pxr import Gf, Sdf, UsdGeom

    if world_position is None or not path.startswith('/World/WaigaoqiaoEdgeFleet/'):
        return path
    # Kit returns the render prim and the hit in world space for a point instance.
    # Each surveyed yard rig has a separate operating area and a short test stroke.
    for parent in reversed(Sdf.Path(path).GetPrefixes()):
        prim = stage.GetPrimAtPath(parent)
        targets = prim.GetRelationship('iecs:pickTargets') if prim else None
        if targets:
            rigs = [stage.GetPrimAtPath(p) for p in targets.GetTargets()]
            cache = UsdGeom.XformCache(time)
            point = Gf.Vec2d(*world_position[:2])

            def distance(rig):
                anchor = rig.GetChild('Operating') or rig
                position = cache.GetLocalToWorldTransform(anchor).ExtractTranslation()
                return (Gf.Vec2d(*position[:2]) - point).GetLength()

            rig = min((rig for rig in rigs if rig), key=distance, default=None)
            return str(rig.GetPath()) if rig else path
    return path


def device_for_hit(stage, path, time, world_position=None):
    from pxr import UsdGeom
    from waigaoqiao_runtime import device_records, is_waigaoqiao_kit

    if is_waigaoqiao_kit(stage):
        from port_equipment_labels import FLEET_LABELS

        path = _fleet_hit_path(stage, path, time, world_position)
        if path.startswith(FLEET_LABELS + "/"):
            mount = stage.GetPrimAtPath("/".join(path.split("/", 4)[:4]))
            geometry = mount.GetRelationship("smartPort:geometry") if mount else None
            if geometry and (targets := geometry.GetTargets()):
                path = str(targets[0])
        for record, prim in device_records(stage):
            root = str(prim.GetPath())
            if path == root or path.startswith(root + "/") or (
                record.GetName() == "Truck_01" and (path == TRUCK_REPLACEMENTS[0] or path.startswith(TRUCK_REPLACEMENTS[0] + "/"))
            ):
                return _survey_device(stage, record, prim, UsdGeom.XformCache(time), _survey_coordinates(stage))
        if path.startswith('/World/SoutheastParking/'):
            from port_equipment_labels import equipment

            for key, _, prim, record in equipment(stage):
                root = str(prim.GetPath())
                if record is None and (path == root or path.startswith(root + '/')):
                    return _parking_device(key, prim, UsdGeom.XformCache(time), _survey_coordinates(stage))
        return None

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


def _monitor_devices(root, transforms, to_geo):
    # Worker instances are nested under a shared group. Skip its abstract
    # prototype and keep identity fields out of the map snapshot.
    workers = root.GetChild("Workers")
    if workers:
        for person in list(workers.GetChildren()):
            if not _visible(person, transforms.GetTime()):
                continue
            key = _attr(person, "smartPort:monitorKey", "")
            if not key.startswith("worker/"):
                continue
            x, y, _ = transforms.GetLocalToWorldTransform(person).ExtractTranslation()
            if math.isfinite(x) and math.isfinite(y):
                yield {"id": str(person.GetPath()), "monitorKey": key, "kind": "worker",
                       "name": "人员 · " + key[7:13].upper(), "position": to_geo(x, y)}
    # Read only the live roots. Hidden trucks can stay resident for 15 s after
    # expiry, and a root can be removed between slices of the same scan.
    for prim in list(root.GetChildren()):
        if prim == workers or not _visible(prim, transforms.GetTime()):
            continue
        model = _attr(prim, "smartPort:equipmentType")
        key = _attr(prim, "smartPort:monitorKey")
        if model not in production_devices.TYPES or not key:
            continue
        x, y, _ = transforms.GetLocalToWorldTransform(prim).ExtractTranslation()
        if math.isfinite(x) and math.isfinite(y):
            kind, label = production_devices.TYPES[model]
            yield {"id": str(prim.GetPath()), "monitorKey": key, "kind": kind,
                   "name": f"{label} · {_attr(prim, 'smartPort:deviceId')}", "position": to_geo(x, y)}


def device_map_scan(stage, time, *, layout=None):
    """Return the layout and a scan that reads at most one device per step."""
    from pxr import UsdGeom
    from waigaoqiao_runtime import is_waigaoqiao_kit

    transforms = UsdGeom.XformCache(time)
    if is_waigaoqiao_kit(stage):
        to_geo = _survey_coordinates(stage)
        monitor = stage.GetPrimAtPath("/World/ProductionMonitor")
        if layout is None or bool(layout.get("production")) != bool(monitor):
            layout = _survey_layout(stage, to_geo)
            if monitor:
                layout.update(production=True, name="外四 · 生产监视")
        if monitor:
            return layout, _monitor_devices(monitor, transforms, to_geo)
        from port_equipment_labels import equipment

        return layout, (
            _survey_device(stage, record, prim, transforms, to_geo) if record else
            _parking_device(key, prim, transforms, to_geo) for key, _, prim, record in equipment(stage)
        )
    return (layout if layout is not None else _map_layout(stage)), (
        device for _, device in demo_device_scan(stage, transforms)
    )


def demo_device_scan(stage, transforms):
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
    for path in dict.fromkeys(paths):
        if description := _device_root(path):
            yield description, _device(stage, description, transforms, fleet, static_roots)


def device_map_state(stage, time):
    layout, devices = device_map_scan(stage, time)
    return {"map": layout, "devices": [device for device in devices if device is not None]}
