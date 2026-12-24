"""Join equipment identities from the register with observations from the USD stage."""

import re
from collections import Counter

from . import device_locations as locations


def _key(value):
    compact = re.sub(r"[\s_-]+", "", str(value).casefold())
    if match := re.fullmatch(r"(rtg|sts)([0-9]+)", compact):
        return f"{match[1]}{int(match[2])}"
    return compact


def _survey_entries(stage, transforms):
    from port_equipment_labels import attribute, equipment, vehicle_type

    to_geo = locations._survey_coordinates(stage)
    for key, category, prim, record in equipment(stage):
        info = (locations._survey_device(stage, record, prim, transforms, to_geo) if record else
                locations._parking_device(key, prim, transforms, to_geo))
        details = {
            "area": attribute(record, "smartPort:siteArea"),
            "operating_mode": attribute(record, "smartPort:operatingMode"),
        }
        if category == "vehicle":
            details["vehicle_type"] = vehicle_type(key, prim)
            if not record:
                details["area"] = "东南停车场"
        aliases = (record.GetName(),) if record else (prim.GetName(),)
        yield key, category, prim, info, aliases, details


def _demo_entries(stage, transforms):
    for (path, kind, name), info in locations.demo_device_scan(stage, transforms):
        prim = stage.GetPrimAtPath(path)
        if not prim or not prim.IsActive():
            continue
        key = prim.GetName()
        aliases = [name]
        details = {"area": info.get("yard") if info else None}
        if path == locations.RTG_ROOT:
            key = "RTG_05"
        if kind == "truck":
            if match := re.fullmatch(r"Group([12])_Bay(\d{2})", key):
                number = (int(match[1]) - 1) * 10 + int(match[2])
                key = f"Truck_{number:02d}"
                aliases.append(f"ITT_{number:03d}")
            details["vehicle_type"] = "external_truck" if path.startswith(locations.EXTERNAL + "/") else "internal_truck"
        yield key, "vehicle" if kind == "truck" else kind, prim, info, aliases, details


def _directory_rows(stage, profiles):
    rows = {}
    if stage is not None:
        from pxr import UsdGeom
        from waigaoqiao_runtime import is_waigaoqiao_kit

        transforms = UsdGeom.XformCache()
        entries = _survey_entries if is_waigaoqiao_kit(stage) else _demo_entries
        for key, category, prim, info, aliases, details in entries(stage, transforms):
            visible = bool(info and info.get("visible", True))
            if key in rows and (rows[key]["visible_in_scene"] or not visible):
                continue
            row = dict(device_id=key, number=key, category=category, name=prim.GetDisplayName() or key,
                       present_in_scene=True, visible_in_scene=visible, prim_path=str(prim.GetPath()),
                       aliases=list(aliases), **{field: value for field, value in details.items() if value is not None})
            if visible:
                row["position"] = {axis: round(value, 7) for axis, value in info["position"].items()}
                if info["axes"]:
                    row.update(scene_axes_m=info["axes"], axis_basis=info["axis_basis"])
            rows[key] = row

    for profile in profiles:
        scene_id = profile["scene_id"]
        if scene_id and scene_id in rows and rows[scene_id]["category"] == profile["category"]:
            row = rows[scene_id]
        else:
            row = rows[profile["id"]] = dict(device_id=scene_id or profile["number"], category=profile["category"],
                                             present_in_scene=False, visible_in_scene=False, aliases=[])
        row.update(number=profile["number"], name=profile["name"] or profile["number"], registered=True)
        if profile["vehicle_type"]:
            row["vehicle_type"] = profile["vehicle_type"]
    return rows.values()


def query(stage, args, *, store=None):
    from webrtc_device_store import DeviceStore

    store = store or DeviceStore()
    profiles = store.list_devices() if store.path.is_file() else []
    rows = list(_directory_rows(stage, profiles))
    return _search(rows, args, stage is not None)


def query_monitor(monitor, args):
    from .production_devices import TYPES, devices

    to_geo = locations._survey_coordinates(monitor.stage)
    rows = []
    for key, device in devices(monitor):
        kind, label = TYPES[device['model']]
        category = kind if kind in ('rtg', 'sts') else 'vehicle'
        name = device['name']
        rows.append(dict(device_id=name, number=name, name=label+' '+name, category=category,
                         model=kind.upper(), aliases=[key], monitor_key=key, present_in_scene=True,
                         visible_in_scene=True, area=(device.get('site') or '').removeprefix('Yard_'),
                         slot=device.get('slot'), position=to_geo(device['x'], device['y']),
                         held=(device.get('info') or {}).get('trackingState') == 'held'))
    result = _search(rows, args, True)
    result['position_source'] = '生产监视场景显示位置，held 表示保留上次定位'
    result['model_counts'] = dict(Counter(row['model'] for row in rows))
    return result


def _search(rows, args, scene_open):
    category = args.get("category", "all")
    area = args.get("area")
    identifier = args.get("identifier")
    matches = [row for row in rows if (category == "all" or category == row["category"])
               and (not area or _key(row.get("area", "")) == _key(area))]
    if identifier:
        needle = _key(identifier)
        matches = [row for row in matches if needle and any(needle == _key(value) for value in (
            row["device_id"], row["number"], row["name"], *row["aliases"],
        ))]
    matches.sort(key=lambda row: (row["category"], row["device_id"].casefold(), row["number"].casefold()))
    offset, limit = args.get("offset", 0), args.get("limit", 20)
    page = matches[offset:offset + limit]
    end = offset + len(page)
    kinds = ("rtg", "sts", "vehicle")
    counts = Counter(row["category"] for row in rows)
    scene_counts = Counter(row["category"] for row in rows if row["present_in_scene"])
    return {
        "scene_open": scene_open, "directory_counts": {kind: counts[kind] for kind in kinds},
        "scene_counts": {kind: scene_counts[kind] for kind in kinds},
        "total_matches": len(matches), "offset": offset, "next_offset": end if end < len(matches) else None,
        "devices": [{field: value for field, value in row.items() if field != "aliases"} for row in page],
        "position_source": "当前 USD 场景。外高桥使用测绘坐标，演示场景使用本地地图坐标。轴值和位置不代表已核实的实机遥测。",
    }
