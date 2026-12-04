"""Draw editable pavement arrows from the IECS directed lane graph."""

from bisect import bisect_right
from collections import Counter, defaultdict
import json
from math import hypot

ARROW_Z = 0.075
ARROW_SPACING_M = 55.0
STRAIGHT, LEFT, RIGHT, U_TURN = "1", "2", "4", "32"


def line_distances(points):
    distances = [0.0]
    for (x, y), (nx, ny) in zip(points, points[1:]):
        distances.append(distances[-1] + hypot(nx - x, ny - y))
    return distances


def line_point(points, distances, offset):
    if offset <= 0:
        return points[0]
    if offset >= distances[-1]:
        return points[-1]
    index = bisect_right(distances, offset) - 1
    t = (offset - distances[index]) / (distances[index + 1] - distances[index])
    x, y = points[index]
    nx, ny = points[index + 1]
    return x + t * (nx - x), y + t * (ny - y)


def paint_strip(start, end, width):
    ax, ay = start
    bx, by = end
    length = hypot(bx - ax, by - ay)
    wx, wy = -(by - ay) * width / length / 2, (bx - ax) * width / length / 2
    return [(ax + wx, ay + wy), (ax - wx, ay - wy), (bx - wx, by - wy), (bx + wx, by + wy)]


def arrow_head(base, tip, width):
    ax, ay = base
    bx, by = tip
    length = hypot(bx - ax, by - ay)
    wx, wy = -(by - ay) * width / length / 2, (bx - ax) * width / length / 2
    return [(ax + wx, ay + wy), (ax - wx, ay - wy), tip]


def arrow_faces(maneuvers):
    # X points right of travel and Y points along travel. Branches share a stem.
    hub = (0.0, 0.11)
    faces = [paint_strip((0.0, -1.95), hub, 0.35)]
    if STRAIGHT in maneuvers:
        base = (0.0, 1.04)
        faces.extend([paint_strip(hub, base, 0.35), arrow_head(base, (0.0, 2.03), 1.01)])
    for maneuver, sign in ((LEFT, -1), (RIGHT, 1)):
        if maneuver in maneuvers:
            elbow = (sign * 0.51, 0.73)
            base = (sign * 0.87, 0.73)
            faces.extend([paint_strip(hub, elbow, 0.30), paint_strip(elbow, base, 0.30),
                          arrow_head(base, (sign * 1.49, 0.73), 0.82)])
    if U_TURN in maneuvers:
        points = [hub, (0.0, 1.15), (-0.29, 1.58), (-0.78, 1.58), (-1.04, 1.16), (-1.04, 0.43)]
        faces.extend(paint_strip(a, b, 0.29) for a, b in zip(points, points[1:]))
        faces.append(arrow_head(points[-1], (-1.04, -0.35), 0.79))
    return faces


def lane_arrows(attrs, parts, turns, shared):
    if not parts or len(parts[0]) < 2:
        return
    points = parts[0]
    distances = line_distances(points)
    length = distances[-1]
    if length < 3.2:
        return
    width_cm = min(float(attrs[a]) + float(attrs[b]) for a, b in (
        ("sloffset", "sroffset"), ("eloffset", "eroffset"),
    ))
    width = width_cm * 0.01 if width_cm > 0 else 3.0
    options = turns.get(attrs["elnid"], {STRAIGHT})
    approach = options - {U_TURN} or options
    offset = length / 2 if length < 17 else length - 7
    marks = [(offset, approach, True)]
    if U_TURN in options and len(options) > 1 and offset >= 12:
        marks.append((offset - 6, {U_TURN}, False))
    repeat = offset - ARROW_SPACING_M
    while repeat >= 6:
        marks.append((repeat, {STRAIGHT}, False))
        repeat -= ARROW_SPACING_M

    for distance, directions, terminal in marks:
        cx, cy = line_point(points, distances, distance)
        sx, sy = line_point(points, distances, distance - 0.9)
        ex, ey = line_point(points, distances, distance + 0.9)
        tangent = hypot(ex - sx, ey - sy)
        if tangent < 0.01:
            continue
        dx, dy = (ex - sx) / tangent, (ey - sy) / tangent
        local_faces = arrow_faces(directions)
        lateral_extent = max(abs(x) for face in local_faces for x, _ in face)
        side_offset = min(0.65, width * 0.20) if shared else 0
        available_half_width = width * 0.45 - side_offset
        scale = min(1.0, available_half_width / lateral_extent, length * 0.65 / 4)
        transformed = [
            [(cx + dy * (side_offset + x * scale) + dx * y * scale,
              cy - dx * (side_offset + x * scale) + dy * y * scale, ARROW_Z)
             for x, y in face]
            for face in local_faces
        ]
        yield transformed, directions, terminal


def build_lane_arrows(parent, lanes, material):
    """Use real lanes for geometry and virtual connectors for allowed maneuvers."""
    from waigaoqiao_bays import collection, face_attribute, mesh_object

    target = collection("车道方向箭头 · Lane arrows", parent)
    turns = defaultdict(set)
    physical_by_num = defaultdict(list)
    physical_endpoints = defaultdict(set)
    for attrs, parts in lanes:
        if attrs["dummy"] == "1" and attrs["direction"] in {STRAIGHT, LEFT, RIGHT, U_TURN}:
            turns[attrs["slnid"]].add(attrs["direction"])
        if attrs["dummy"] == "2" and parts and parts[0]:
            start, end = (tuple(round(v, 2) for v in p) for p in (parts[0][0], parts[0][-1]))
            physical_by_num[int(attrs["num"])].append((attrs, parts, (start, end)))
            physical_endpoints[(start, end)].add(attrs["lvid"])

    counts = Counter()
    for lane_number, records in sorted(physical_by_num.items()):
        vertices, faces, source_indexes, arrow_indexes = [], [], [], []
        sources = []
        for attrs, parts, (start, end) in records:
            shared = bool(physical_endpoints.get((end, start), set()) - {attrs["lvid"]})
            marks = list(lane_arrows(attrs, parts, turns, shared))
            if not marks:
                continue
            source_index = len(sources)
            sources.append({"lvid": attrs["lvid"], "rvid": attrs["rvid"],
                            "allowed_turns": sorted(turns.get(attrs["elnid"], {STRAIGHT}))})
            for polygons, directions, terminal in marks:
                arrow_index = counts["symbols"]
                for polygon in polygons:
                    start = len(vertices)
                    vertices.extend(polygon)
                    faces.append(tuple(range(start, start + len(polygon))))
                    source_indexes.append(source_index)
                    arrow_indexes.append(arrow_index)
                counts["symbols"] += 1
                counts["approach_arrows"] += terminal
                counts["arrows_with_turns"] += directions != {STRAIGHT}
        if not faces:
            continue
        obj = mesh_object(f"Lane arrow paint · {lane_number:02d}", target, vertices, faces, material=material)
        face_attribute(obj.data, "lane_source_index", source_indexes)
        face_attribute(obj.data, "arrow_index", arrow_indexes)
        obj["source_layer"] = "lane_vector.shp"
        obj["geometry_basis"] = "Pavement arrow locations and shapes derived from mapped lanes and turn connectivity"
        obj["direction_codes"] = "1 = straight, 2 = left, 4 = right, 32 = U-turn"
        obj["lane_source_index"] = json.dumps(sources, separators=(",", ":"))
        counts["lanes_with_arrows"] += len(sources)
    return dict(counts)
