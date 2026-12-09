"""Draw editable pavement arrows from the IECS directed lane graph."""

from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
import json
from math import floor, hypot

ARROW_Z = 0.075
STRAIGHT, LEFT, RIGHT, U_TURN = "1", "2", "4", "32"
MANEUVERS = {STRAIGHT, LEFT, RIGHT, U_TURN}


@dataclass(frozen=True)
class LaneArrow:
    lane: dict
    center: tuple
    heading: tuple
    maneuvers: frozenset
    faces: list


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
        # Put the hook below the straight/turn branches when they share a stem.
        if len(maneuvers) > 1:
            points = [(0.0, -0.75), (-0.29, -0.18), (-0.78, -0.18), (-1.14, -0.58), (-1.14, -1.04)]
            tip = (-1.14, -1.82)
        else:
            points = [hub, (0.0, 1.15), (-0.29, 1.58), (-0.78, 1.58), (-1.04, 1.16), (-1.04, 0.43)]
            tip = (-1.04, -0.35)
        faces.extend(paint_strip(a, b, 0.29) for a, b in zip(points, points[1:]))
        faces.append(arrow_head(points[-1], tip, 0.79))
    return faces


def approach_arrow(attrs, points, distances, directions, shared):
    length = distances[-1]
    width_cm = min(float(attrs[a]) + float(attrs[b]) for a, b in (
        ("sloffset", "sroffset"), ("eloffset", "eroffset"),
    ))
    width = width_cm * 0.01 if width_cm > 0 else 3.0
    offset = length - min(7, length * (0.30 if shared else 0.50))
    cx, cy = line_point(points, distances, offset)
    sx, sy = line_point(points, distances, offset - 0.9)
    ex, ey = line_point(points, distances, offset + 0.9)
    tangent = hypot(ex - sx, ey - sy)
    if tangent < 0.01:
        return None
    dx, dy = (ex - sx) / tangent, (ey - sy) / tangent
    local_faces = arrow_faces(directions)
    lateral_extent = max(abs(x) for face in local_faces for x, _ in face)
    side_offset = min(0.65, width * 0.20) if shared else 0
    scale = min(1.0, (width * 0.45 - side_offset) / lateral_extent, length * 0.65 / 4)
    faces = [
        [(cx + dy * (side_offset + x * scale) + dx * y * scale,
          cy - dx * (side_offset + x * scale) + dy * y * scale, ARROW_Z)
         for x, y in face]
        for face in local_faces
    ]
    return LaneArrow(attrs, (cx, cy), (dx, dy), frozenset(directions), faces)


def _endpoint_key(points):
    return tuple(tuple(round(v, 2) for v in p) for p in (points[0], points[-1]))


def _coincident_approaches(first, second):
    delta = tuple(b - a for a, b in zip(first.center, second.center))
    dx, dy = first.heading
    sx, sy = second.heading
    aligned = dx * sx + dy * sy
    return (abs(aligned) > .93 and abs(dx * delta[1] - dy * delta[0]) < .85
            and abs(dx * delta[0] + dy * delta[1]) < (8 if aligned < 0 else 3.9))


def mapped_lane_arrows(lanes):
    """Yield one supported approach marking per lane, clear of ambiguous shared approaches."""
    turns = defaultdict(set)
    physical = []
    endpoints = set()
    for attrs, parts in lanes:
        if attrs["dummy"] == "1" and attrs["direction"] in MANEUVERS:
            turns[attrs["slnid"]].add(attrs["direction"])
        if attrs["dummy"] == "2" and parts and len(parts[0]) >= 2:
            points = parts[0]
            physical.append((attrs, points))
            endpoints.add(_endpoint_key(points))

    candidates = []
    for attrs, points in physical:
        directions = turns.get(attrs["elnid"])
        if not directions:
            continue
        start, end = _endpoint_key(points)
        shared = start != end and (end, start) in endpoints
        distances = line_distances(points)
        if distances[-1] < (8 if shared else 3.2) or (shared and directions == {STRAIGHT}):
            continue
        arrow = approach_arrow(attrs, points, distances, directions, shared)
        if arrow:
            candidates.append(arrow)

    # Physical records can coincide even when their starts/ends do not match.
    # Shared strokes with different routing instructions have no unique paint.
    cells = defaultdict(list)
    ambiguous = set()
    for index, arrow in enumerate(candidates):
        x, y = (floor(coordinate / 9) for coordinate in arrow.center)
        for i in range(x - 1, x + 2):
            for j in range(y - 1, y + 2):
                for other in cells[i, j]:
                    known = candidates[other]
                    if _coincident_approaches(known, arrow) or _coincident_approaches(arrow, known):
                        ambiguous.add(index)
                        same_direction = sum(a * b for a, b in zip(known.heading, arrow.heading)) > 0
                        if known.maneuvers != arrow.maneuvers or not same_direction:
                            ambiguous.add(other)
        cells[x, y].append(index)
    return [arrow for index, arrow in enumerate(candidates) if index not in ambiguous]


def build_lane_arrows(parent, lanes, material):
    """Use real lanes for geometry and virtual connectors for allowed maneuvers."""
    from waigaoqiao_bays import collection, face_attribute, mesh_object

    target = collection("车道方向箭头 · Lane arrows", parent)
    physical_by_num = defaultdict(list)
    for arrow in mapped_lane_arrows(lanes):
        physical_by_num[int(arrow.lane["num"])].append(arrow)
    counts = Counter()
    for lane_number, records in sorted(physical_by_num.items()):
        vertices, faces, source_indexes, arrow_indexes = [], [], [], []
        sources = []
        for arrow in records:
            attrs = arrow.lane
            source_index = len(sources)
            sources.append({"lvid": attrs["lvid"], "rvid": attrs["rvid"],
                            "allowed_turns": sorted(arrow.maneuvers)})
            for polygon in arrow.faces:
                start = len(vertices)
                vertices.extend(polygon)
                faces.append(tuple(range(start, start + len(polygon))))
                source_indexes.append(source_index)
                arrow_indexes.append(counts["symbols"])
            counts["symbols"] += 1
            counts["approach_arrows"] += 1
            counts["arrows_with_turns"] += arrow.maneuvers != {STRAIGHT}
        obj = mesh_object(f"Lane arrow paint · {lane_number:02d}", target, vertices, faces, material=material)
        face_attribute(obj.data, "lane_source_index", source_indexes)
        face_attribute(obj.data, "arrow_index", arrow_indexes)
        obj["source_layer"] = "lane_vector.shp"
        obj["geometry_basis"] = "Pavement arrow locations and shapes derived from mapped lanes and turn connectivity"
        obj["direction_codes"] = "1 = straight, 2 = left, 4 = right, 32 = U-turn"
        obj["lane_source_index"] = json.dumps(sources, separators=(",", ":"))
        counts["lanes_with_arrows"] += len(sources)
    return dict(counts)
