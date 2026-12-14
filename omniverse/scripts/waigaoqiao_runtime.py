"""Read the surveying and equipment records embedded in the Kit stage."""

import re

MAP_ROOT = "/World/PortMapData"
EQUIPMENT_ROOT = MAP_ROOT + "/Equipment"
YARD_POPULATION = "/World/PortPopulation/Yards"


def is_waigaoqiao_kit(stage):
    return hasattr(stage, "GetPrimAtPath") and bool(stage.GetPrimAtPath(MAP_ROOT))


def device_records(stage):
    root = stage.GetPrimAtPath(EQUIPMENT_ROOT)
    if root:
        for record in root.GetChildren():
            # A map scan yields between Kit frames. Removing a fleet session can
            # invalidate children that were present when this iteration started.
            if not record:
                continue
            relationship = record.GetRelationship("smartPort:geometry")
            if relationship:
                for path in relationship.GetTargets():
                    prim = stage.GetPrimAtPath(path)
                    if record and prim and prim.IsActive():
                        yield record, prim


def yard_records(stage):
    return (prim for prim in stage.GetPrimAtPath(MAP_ROOT).GetChildren()
            if prim.GetName().startswith("Yard_"))


def parse_bay_id(value):
    text = re.sub(r"\s+", "", str(value or "").upper())
    match = re.fullmatch(r"([A-Z0-9]{2})[/-]?(\d{1,3})", text)
    if not match or not int(match[2]):
        raise ValueError("贝位格式为箱区/贝号，例如 1C/046 或 35/025")
    return match[1], int(match[2])


def surveyed_bay(stage, bay_id):
    area, number = parse_bay_id(bay_id)
    record = stage.GetPrimAtPath(f"{MAP_ROOT}/Yard_{area}")
    numbers = list(record.GetAttribute("iecs:bayNumbers").Get()) if record else []
    if number not in numbers:
        raise ValueError(f"外高桥地图中没有贝位 {area}/{number:03d}")
    index = numbers.index(number)
    center = record.GetAttribute("iecs:bayCentersENU").Get()[index]
    corners = record.GetAttribute("iecs:bayCornersENU").Get()[4 * index:4 * index + 4]
    return area, number, center, corners
