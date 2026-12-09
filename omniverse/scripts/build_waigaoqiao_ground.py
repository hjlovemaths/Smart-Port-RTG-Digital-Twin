"""Build the Waigaoqiao Phase IV ground layer from the local IECS vectors.

Run with the project's Kit Python runtime, for example:
    python build_waigaoqiao_ground.py --output waigaoqiao_ground.usdc
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from math import ceil, cos, floor, hypot, radians, sin
from pathlib import Path
from statistics import median
import sys

from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics, Vt

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BLENDER_SCRIPTS = PROJECT_ROOT / "blender"
if str(BLENDER_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(BLENDER_SCRIPTS))

from waigaoqiao_arrows import ARROW_Z, mapped_lane_arrows
from waigaoqiao_iecs import LocalENU, geojson_features, shapefile_features
from waigaoqiao_operations import (
    CAD_GEAR, CAD_YARD, FIXED_GEAR_CLEARANCE_HEIGHT_M, GANTRY_STOP_MARGIN_M, STANDARD_GEAR,
    MajorRoads, NUMBER_BAND_WIDTH_FRACTION,
    OPS_ASPHALT, OPS_GUIDE_PAINT, OPS_STACK_PAVING, PAINT_GAP_M, PAINT_WIDTH_M,
    STACK_CONTAINER_WIDTH_M, STACK_CORNER_ACROSS_M, STACK_CORNER_INSET_M, STACK_ROWS_ENVELOPE_WIDTH_M, STACK_ROW_PITCH_M,
    WHEEL_ROAD_CLEARANCE_M, WHEEL_TO_LANE_EDGE_M, annotation_lane_width, contains, fit_operation,
)
from waigaoqiao_pavement_font import lettering, text_width
from waigaoqiao_white_edges import MovedDividerRuns
from yard_coordinate_mapping import BAY_WIDTH_M


MAP_ROOT = PROJECT_ROOT / "doc" / "map" / "iecs"
GROUND_ROOT = "/World/WaigaoqiaoGround"
LANE_MARKING_PATHS = tuple(f"{GROUND_ROOT}/Markings/{name}" for name in ("WhiteMarkings", "YellowMarkings"))
ORIGIN = (121.6457, 31.3348)
QUAY_ANGLE = radians(-28.3983)
QUAY_COS = cos(QUAY_ANGLE)
QUAY_SIN = sin(QUAY_ANGLE)
ROAD_Z = 0.045
LANE_PAINT_Z = 0.062
WHITE_LANE_PAINT = "C8CCC4"
SURVEYED_BAY_Z = 0.075
FITTED_PAD_Z = 0.112
FITTED_BAY_Z = 0.120
ASPHALT = "666E72"
SITE_CONCRETE = "858982"
YARD_CONCRETE = "A0A19A"
YARD_PAINT = "D6D7CA"
DECK_CONCRETE = "989C95"
CORNER_WIDTH_M = 0.105
CORNER_ALONG_M = 0.46
CORNER_ACROSS_M = 0.62
CORNER_PAD_INSET_M = 0.23
BAY_LABEL_HEIGHT_FRACTION = 0.48
LABEL_PANEL_Z = 0.125
LABEL_PAINT_Z = 0.131
LABEL_PAINT = "39443D"
YARD_CODE_PANEL = "C8CCC1"
NUMBER_BAND_COLOR = "A5AAA0"
NUMBER_PLATE_COLOR = "525B57"
NUMBER_DIGIT_COLOR = "ECEDE4"
NUMBER_TICK_COLOR = "CCD1C5"

ROAD_CLASSES = {
    "1": "PrimaryRoads",
    "2": "CrossRoads",
    "3": "YardWorkLanes",
    "4": "QuaysideRoads",
    "5": "ApproachBridgeRoads",
    "9": "InternalServiceRoads",
    "12": "BridgeConnectorRoads",
    "16": "GangjianRoadAndGates",
}

# Inferred site perimeter in quay coordinates, following the mapped road and yard extent.
LAND_OUTLINE = [
    (-943, -72), (-942, 480), (-842, 480), (-838, 529), (-610, 522),
    (-594, 486), (-541, 470), (-538, 415), (-513, 414), (-505, 477),
    (-467, 477), (-224, 456), (-217, 392), (128, 368), (145, 371),
    (145, 422), (226, 419), (244, 362), (340, 357), (340, 378),
    (417, 378), (426, 348), (646, 335), (664, 315), (611, -850),
    (-682, -739), (-689, -395), (-742, -394), (-741, -175),
    (-843, -173), (-856, -75),
]


def quay_coordinates(point):
    east, north = point
    return QUAY_COS * east + QUAY_SIN * north, -QUAY_SIN * east + QUAY_COS * north


def east_north(point):
    along, across = point
    return QUAY_COS * along - QUAY_SIN * across, QUAY_SIN * along + QUAY_COS * across


def attribute(prim, name, value_type, value):
    prim.CreateAttribute(f"iecs:{name}", value_type, custom=True).Set(value)


def rgb(value):
    channels = (int(value[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return Gf.Vec3f(*(v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in channels))


def clean_ring(points):
    clean = []
    for point in points:
        if not clean or clean[-1] != point:
            clean.append(point)
    if clean and clean[-1] == clean[0]:
        clean.pop()
    return clean


def area(points):
    return 0.5 * sum(x0 * y1 - y0 * x1 for (x0, y0), (x1, y1) in zip(points, points[1:] + points[:1]))


def polygon_faces(rings):
    if len(rings) == 1:
        return rings

    # Parity-fill horizontal strips to leave the mapped interior rings open.
    edges = []
    for ring in rings:
        for a, b in zip(ring, ring[1:] + ring[:1]):
            if a[1] != b[1]:
                edges.append((a, b) if a[1] < b[1] else (b, a))
    levels = sorted({y for ring in rings for _, y in ring})

    def x_at(edge, y):
        ((x0, y0), (x1, y1)) = edge
        return x0 + (x1 - x0) * (y - y0) / (y1 - y0)

    faces = []
    for bottom, top in zip(levels, levels[1:]):
        mid = (bottom + top) / 2
        active = sorted((edge for edge in edges if edge[0][1] < mid < edge[1][1]), key=lambda e: x_at(e, mid))
        for left, right in zip(active[::2], active[1::2]):
            faces.append([(x_at(left, bottom), bottom), (x_at(right, bottom), bottom),
                          (x_at(right, top), top), (x_at(left, top), top)])
    return faces


class MeshBatch:
    """Collect flat or raised features without authoring one prim per map record."""

    def __init__(self):
        self.points = []
        self.face_counts = []
        self.face_indices = []
        self.source_ids = []
        self.source_indices = []

    def polygon(self, points, z, source_index=-1):
        points = clean_ring(points)
        signed = area(points) if len(points) >= 3 else 0
        if abs(signed) < 1e-9:
            return
        if signed < 0:
            points.reverse()
        self.face_indices.extend(range(len(self.points), len(self.points) + len(points)))
        self.face_counts.append(len(points))
        self.points.extend((x, y, z) for x, y in points)
        self.source_indices.append(source_index)

    def feature(self, source_id, faces, z):
        source_index = len(self.source_ids)
        self.source_ids.append(source_id)
        for points in faces:
            self.polygon(points, z, source_index)

    def slab(self, points, top, bottom):
        points = clean_ring(points)
        if area(points) < 0:
            points.reverse()
        self.polygon(points, top)
        n = len(points)
        self.points.extend((x, y, bottom) for x, y in points)
        self.face_indices.extend(reversed(range(n, 2 * n)))
        self.face_counts.append(n)
        for i in range(n):
            j = (i + 1) % n
            self.face_indices.extend((j, i, i + n, j + n))
            self.face_counts.append(4)

    def write(self, stage, path, color, source_layer="", collision=False):
        if not self.points:
            return None
        mesh = UsdGeom.Mesh.Define(stage, path)
        mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
        points = Vt.Vec3fArray(self.points)
        mesh.CreatePointsAttr(points)
        mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(points))
        mesh.CreateFaceVertexCountsAttr(Vt.IntArray(self.face_counts))
        mesh.CreateFaceVertexIndicesAttr(Vt.IntArray(self.face_indices))
        mesh.CreateDisplayColorAttr([rgb(color)])
        prim = mesh.GetPrim()
        if collision:
            UsdPhysics.CollisionAPI.Apply(prim)
            UsdPhysics.MeshCollisionAPI.Apply(prim).CreateApproximationAttr(UsdPhysics.Tokens.none)
        if source_layer:
            attribute(prim, "sourceLayer", Sdf.ValueTypeNames.String, source_layer)
        if self.source_ids:
            attribute(prim, "sourceIds", Sdf.ValueTypeNames.StringArray, Vt.StringArray(self.source_ids))
            UsdGeom.PrimvarsAPI(prim).CreatePrimvar(
                "iecs:sourceIndex", Sdf.ValueTypeNames.IntArray, UsdGeom.Tokens.uniform,
            ).Set(Vt.IntArray(self.source_indices))
        return mesh


def convex_hull(points):
    ordered = sorted(set(points))

    def half(sequence):
        path = []
        for cx, cy in sequence:
            while len(path) > 1:
                ax, ay = path[-2]
                bx, by = path[-1]
                if (bx - ax) * (cy - ay) > (by - ay) * (cx - ax):
                    break
                path.pop()
            path.append((cx, cy))
        return path[:-1]

    return half(ordered) + half(reversed(ordered))


def deck_outline(rings, shoulder=0.7):
    edges = [edge for ring in rings for edge in zip(ring, ring[1:] + ring[:1])]
    values = [v for ring in rings for _, v in ring]
    low, high = min(values), max(values)
    count = ceil((high - low) / 3)
    cuts = []
    for i in range(count + 1):
        v = low + (high - low) * i / count
        xs = [a + (c - a) * (v - b) / (d - b)
              for (a, b), (c, d) in edges if b != d and min(b, d) <= v <= max(b, d)]
        if xs:
            cuts.append((min(xs) - shoulder, max(xs) + shoulder, v))
    return [(x, v) for x, _, v in cuts] + [(x, v) for _, x, v in reversed(cuts)]


def slab(stage, path, coordinates, top, bottom, color, basis):
    batch = MeshBatch()
    batch.slab(coordinates, top, bottom)
    mesh = batch.write(stage, path, color, collision=True)
    attribute(mesh.GetPrim(), "geometryBasis", Sdf.ValueTypeNames.String, basis)
    return mesh.GetPrim()


def projected(source, convert):
    for props, parts in source:
        yield props, [[convert(point) for point in part] for part in parts]


def build_roads(stage, roads):
    source = MAP_ROOT / "webapp" / "tb_road_belt.geojson"
    batches = defaultdict(MeshBatch)
    bridge_rings = defaultdict(list)
    quay_points = [(-735, 717), (-735, 766), (722, 766), (722, 720)]
    for props, parts in roads:
        code = props["rfc"]
        rings = [clean_ring(part) for part in parts]
        batches[code].feature(props["rvid"], polygon_faces(rings), ROAD_Z)
        if code == "4":
            quay_points.extend(map(quay_coordinates, rings[0]))
        elif code == "5":
            bridge_rings[props["rname"]].append(list(map(quay_coordinates, rings[0])))
        elif code == "12":
            slab(stage, f"{GROUND_ROOT}/Approaches/Connector_{props['rvid']}", rings[0],
                 -0.012, -1.4, DECK_CONCRETE, "IECS bridge connector outline; modeled thickness")

    for code, batch in batches.items():
        batch.write(stage, f"{GROUND_ROOT}/Roads/{ROAD_CLASSES[code]}", ASPHALT, source.name)

    quay_ring = convex_hull((x + dx, y + dy) for x, y in quay_points
                             for dx, dy in ((-6, -6), (-6, 6), (6, -6), (6, 6)))
    slab(stage, f"{GROUND_ROOT}/MainlineQuay", list(map(east_north, quay_ring)), 0.005, -5.8, DECK_CONCRETE,
         "Inferred from frontage roads and operator's 1469 m berth length")
    for index, (name, rings) in enumerate(sorted(bridge_rings.items()), 1):
        prim = slab(stage, f"{GROUND_ROOT}/Approaches/Bridge_{index:02}",
                    list(map(east_north, deck_outline(rings))), -0.012, -1.7, DECK_CONCRETE,
                    "Inferred shoulders and deck thickness; road surface from IECS")
        attribute(prim, "roadName", Sdf.ValueTypeNames.String, name)
    return sum(len(batch.source_ids) for batch in batches.values()), len(bridge_rings)


def strip(start, finish, width):
    ax, ay = start
    bx, by = finish
    length = hypot(bx - ax, by - ay)
    if length < 1e-5:
        return []
    dx, dy = -(by - ay) * width / (2 * length), (bx - ax) * width / (2 * length)
    return [(ax + dx, ay + dy), (ax - dx, ay - dy), (bx - dx, by - dy), (bx + dx, by + dy)]


def build_markings_and_rails(stage, dividers, moved_runs):
    markings = {"1": MeshBatch(), "2": MeshBatch()}
    painted_segments = set()
    for props, parts in dividers:
        if props["logical"] != "1":
            continue
        width = float(props["swidth"] or "15") / 100
        color = "2" if props["color"] == "2" else "1"
        faces = []
        divider_id = props["ldid"]
        for part in parts:
            for a, b in zip(part, part[1:]):
                segments = moved_runs.retained(divider_id, a, b) if color == "1" else [(a, b)]
                for first, last in segments:
                    endpoints = sorted(tuple(round(n, 2) for n in point) for point in (first, last))
                    key = color, width, *endpoints
                    if key not in painted_segments:
                        painted_segments.add(key)
                        faces.append(strip(first, last, width))
        markings[color].feature(divider_id, faces, LANE_PAINT_Z)
    for code, name, color in (("1", "WhiteMarkings", WHITE_LANE_PAINT), ("2", "YellowMarkings", "C4AA60")):
        markings[code].write(stage, f"{GROUND_ROOT}/Markings/{name}", color, "lane_divider.shp")

    rails = MeshBatch()
    for across in (768.5, 738.5):
        rails.polygon(strip(east_north((-720, across)), east_north((697, across)), 0.32), 0.105)
    reference = rails.write(stage, f"{GROUND_ROOT}/InferredMainlineRails", "736E64")
    reference.MakeInvisible()
    prim = reference.GetPrim()
    attribute(prim, "gaugeM", Sdf.ValueTypeNames.Double, 30.0)
    attribute(prim, "geometryBasis", Sdf.ValueTypeNames.String,
              "2026 SIPG Hudong procurement gauge; inferred rail positions from frontage roads")
    return sum(len(batch.source_ids) for batch in markings.values())


def lane_paint(stage, paths, overlay=None):
    """Index the authored lane strokes in world space."""
    strokes = LabelSpace()
    transforms = UsdGeom.XformCache()
    for path in paths:
        prim = stage.GetPrimAtPath(path)
        updated = overlay.GetPrimAtPath(path) if overlay else None
        source = updated if updated and updated.HasAttribute("faceVertexIndices") else prim
        if not source or not source.HasAttribute("faceVertexIndices"):
            continue
        matrix = transforms.GetLocalToWorldTransform(prim or source)
        points = [tuple(matrix.Transform(Gf.Vec3d(p))[:2]) for p in source.GetAttribute("points").Get()]
        indices = source.GetAttribute("faceVertexIndices").Get()
        start = 0
        for count in source.GetAttribute("faceVertexCounts").Get():
            face = [points[i] for i in indices[start:start + count]]
            start += count
            signed_area = area(face)
            if abs(signed_area) > .00001:
                strokes.add(face if signed_area > 0 else face[::-1])
    return strokes


def _arrow_clear_of_lane_paint(arrow, paint):
    faces = [[p[:2] for p in face] for face in arrow.faces]
    if paint is None:
        return faces
    cx, cy = arrow.center
    for scale in (1., .9, .8):
        adjusted = [[(cx + scale * (x - cx), cy + scale * (y - cy)) for x, y in face] for face in faces]
        if not any(_overlaps_lane_stroke(face, stroke)
                   for face in adjusted for stroke in paint.nearby(face)):
            return adjusted
    return []


def _overlaps_lane_stroke(face, stroke):
    for a, b in zip(stroke, stroke[1:] + stroke[:1]):
        face = clip_side(face, a, b, keep_inside=True)
        if not face:
            return False
    return abs(area(face)) > .00001


def build_arrows(stage, lane_features=None, path=f"{GROUND_ROOT}/Markings/DirectionalArrows", *,
                 include=None, paint=None):
    source = MAP_ROOT / "lane_vector.shp"
    if lane_features is None:
        lane_features = projected(shapefile_features(source), LocalENU(*ORIGIN))
    batch = MeshBatch()
    directions = []
    for arrow in mapped_lane_arrows(lane_features):
        if include is not None and not include(arrow):
            continue
        faces = _arrow_clear_of_lane_paint(arrow, paint)
        if not faces:
            continue
        batch.feature(arrow.lane["lvid"], faces, ARROW_Z)
        directions.append(",".join(sorted(arrow.maneuvers, key=int)))
    mesh = batch.write(stage, path, "E1E4D9", source.name)
    if mesh:
        prim = mesh.GetPrim()
        attribute(prim, "geometryBasis", Sdf.ValueTypeNames.String,
                  "One modeled approach marking per unambiguous IECS lane and its mapped maneuvers")
        attribute(prim, "arrowCount", Sdf.ValueTypeNames.Int, len(directions))
        attribute(prim, "arrowManeuvers", Sdf.ValueTypeNames.StringArray, Vt.StringArray(directions))
    return len(directions)


def center(points):
    xs, ys = zip(*points)
    return sum(xs) / len(points), sum(ys) / len(points)


def lateral_limits(footprint, station):
    edges = zip(footprint, footprint[1:] + footprint[:1])
    intersections = [a + (b - a) * (station - x) / (y - x)
                     for (x, a), (y, b) in edges if x != y and min(x, y) <= station <= max(x, y)]
    return (min(intersections), max(intersections)) if len(intersections) >= 2 else None


def bay_corners(span, footprint, stack_bounds=None, *, calibrated=False):
    """Mark the longitudinal bay extents inside the mapped concrete apron."""
    width = CORNER_WIDTH_M
    across_length = STACK_CORNER_ACROSS_M if calibrated else CORNER_ACROSS_M
    for bearing_sign, edge_station in ((1, span[0]), (-1, span[1])):
        end = edge_station + bearing_sign * 0.08
        bounds = lateral_limits(footprint, end)
        if bounds is None:
            continue
        low, high = bounds[0] + CORNER_PAD_INSET_M, bounds[1] - CORNER_PAD_INSET_M
        if not calibrated:
            low = max(low, -BAY_WIDTH_M / 2)
            high = min(high, BAY_WIDTH_M / 2)
        if stack_bounds is not None:
            inset = STACK_CORNER_INSET_M if calibrated else CORNER_WIDTH_M
            low = max(low, stack_bounds[0] + inset)
            high = min(high, stack_bounds[1] - inset)
        if high - low < 2 * across_length:
            continue
        for side, edge in ((1, low), (-1, high)):
            def at_corner(x, y):
                return end + bearing_sign * x, edge + side * y
            outline = [at_corner(x, y) for x, y in (
                (0, 0), (CORNER_ALONG_M, 0), (CORNER_ALONG_M, width),
                (width, width), (width, across_length), (0, across_length),
            )]
            legs = ([at_corner(x, y) for x, y in ((0, 0), (CORNER_ALONG_M, 0), (CORNER_ALONG_M, width), (0, width))],
                    [at_corner(x, y) for x, y in ((0, width), (width, width), (width, across_length), (0, across_length))])
            yield outline, legs


def label_panel_size(text, height):
    return text_width(text, height) + height * 0.32, height * 1.32


def label_panel(location, text, height, to_world, margin=0.0):
    along, across = location
    width, panel_height = label_panel_size(text, height)
    x, y = width / 2 + margin, panel_height / 2 + margin
    return [to_world((along + tx, across + ty)) for tx, ty in ((-x, -y), (x, -y), (x, y), (-x, y))]


class LabelSpace:
    """Track panel footprints where surveyed yard outlines overlap in plan."""

    def __init__(self):
        self.cells = defaultdict(list)

    @staticmethod
    def panel_cells(panel):
        x, y = zip(*panel)
        return [(a, b) for a in range(floor(min(x) / 4), floor(max(x) / 4) + 1)
                for b in range(floor(min(y) / 4), floor(max(y) / 4) + 1)]

    @staticmethod
    def overlap(first, second):
        for panel in (first, second):
            for (a, b), (c, d) in zip(panel, panel[1:3]):
                x, y = c - a, d - b
                one = [p * x + q * y for p, q in first]
                two = [p * x + q * y for p, q in second]
                if max(one) <= min(two) or max(two) <= min(one):
                    return False
        return True

    def clear(self, panel):
        return all(not self.overlap(panel, known) for known in self.nearby(panel))

    def nearby(self, panel):
        return {id(item): item for cell in self.panel_cells(panel) for item in self.cells.get(cell, ())}.values()

    def add(self, panel):
        for cell in self.panel_cells(panel):
            self.cells[cell].append(panel)


def rectangle_world(to_world, longitudinal, lateral):
    a, b = longitudinal
    c, d = lateral
    return [to_world(point) for point in ((a, c), (b, c), (b, d), (a, d))]


def clip_side(polygon, a, b, keep_inside):
    def signed(point):
        value = (b[0] - a[0]) * (point[1] - a[1]) - (b[1] - a[1]) * (point[0] - a[0])
        return value if keep_inside else -value

    result = []
    for first, second in zip(polygon, polygon[1:] + polygon[:1]):
        first_side, second_side = signed(first), signed(second)
        if first_side >= 0:
            result.append(first)
        if (first_side >= 0) != (second_side >= 0):
            t = first_side / (first_side - second_side)
            result.append(tuple(a + t * (b - a) for a, b in zip(first, second)))
    return result


def paint_clear_of_obstacles(outline, legs, to_world, exclusions, adjacent_stacks=None):
    transformed = list(map(to_world, outline))
    obstacles = [item for item in exclusions.nearby(transformed) if exclusions.overlap(transformed, item)]
    if adjacent_stacks is not None:
        obstacles.extend(item for item in adjacent_stacks.nearby(transformed)
                         if adjacent_stacks.overlap(transformed, item))
    if not obstacles:
        yield transformed
        return
    # A corner is the union of two simple rectangular legs. Cutting those
    # independently avoids connecting separated paint across a wheel area.
    fragments = [list(map(to_world, leg)) for leg in legs]
    for obstacle in obstacles:
        kept = []
        for fragment in fragments:
            remaining = fragment
            for a, b in zip(obstacle, obstacle[1:] + obstacle[:1]):
                exterior = clip_side(remaining, a, b, keep_inside=False)
                if len(exterior) > 2 and abs(area(exterior)) >= 0.0075:
                    kept.append(exterior)
                remaining = clip_side(remaining, a, b, keep_inside=True)
                if not remaining:
                    break
        fragments = kept
    yield from fragments


def label_corridor(footprint, stations, span, side, band_width, to_world, label_space):
    # Some short transverse zones have wide surveyed footprints overlapping
    # the ends of the normal working roads. Find an unobstructed concrete strip
    # outside those roads without changing the bay numbering stations.
    start = lateral_limits(footprint, stations[0])
    finish = lateral_limits(footprint, stations[-1])
    if start is None or finish is None:
        return None
    half_band = band_width / 2
    for cap in (BAY_WIDTH_M / 2, float("inf")):
        low = max(start[0], finish[0], -cap) + half_band + 0.65
        high = min(start[1], finish[1], cap) - half_band - 0.65
        if high < low:
            continue
        preferred, opposite = (low, high) if side < 0 else (high, low)
        steps = max(1, ceil((high - low) / 0.12))
        for step in range(steps + 1):
            across = preferred + step * (opposite - preferred) / steps
            bounds = (across - half_band, across + half_band)
            if label_space.clear(rectangle_world(to_world, span, (bounds[0] - 0.08, bounds[1] + 0.08))):
                return bounds
    return None


def edge_numbering_corridor(footprint, stations, span, side, band_width, to_world, label_space, all_roads):
    """Try a neutral landside margin at a transverse block's mapped edge."""
    land = list(map(east_north, LAND_OUTLINE))
    start, stop = span
    transverse_extents = [lateral_limits(footprint, along) for along in (stations[0], stations[-1])]
    if any(extent is None for extent in transverse_extents):
        return None
    ends = (min(extent[0] for extent in transverse_extents), max(extent[1] for extent in transverse_extents))
    for direction in (side, -side):
        edge = ends[1 if direction > 0 else 0]
        half_width = band_width / 2
        for increment in range(28):
            across = edge + direction * (half_width + 0.25 + increment * 0.45)
            bounds = across - half_width, across + half_width
            box = rectangle_world(to_world, (start, stop), bounds)
            if not label_space.clear(box) or not all(contains(p, land) for p in box):
                continue
            points = (to_world((start + (stop - start) * i / 24, bounds[0] + (bounds[1] - bounds[0]) * j / 5))
                      for i in range(25) for j in range(6))
            if all(not all_roads.contains(point) for point in points):
                return bounds
    return None


def code_position(footprint, first, last, code, to_world, label_space, roads):
    for height in (4.25, 3.70, 3.15, 2.60, 2.05, 1.50, 1.05):
        width, panel_height = label_panel_size(code, height)
        for side, end in ((-1, first), (1, last)):
            # The neutral apron between the cross street and the measured end
            # can carry an end label. Where it is narrow, try the side margin.
            for displacement in (width / 2 + 0.30, -width / 2 - 0.30, -width - 1.0, -width * 2):
                station = end + side * displacement
                sample = min(last - 0.5, max(first + 0.5, station))
                limits = lateral_limits(footprint, sample)
                if limits is None:
                    continue
                clearance = 0.38 + panel_height / 2
                low, high = limits[0] + clearance, limits[1] - clearance
                if high < low:
                    continue
                middle = min(high, max(low, 0.0))
                steps = max(1, ceil((high - low) / 0.35))
                candidates = sorted((low + index * (high - low) / steps for index in range(steps + 1)), key=abs)
                for across in (middle, *candidates):
                    location = station, across
                    panel = label_panel(location, code, height, to_world, margin=0.06)
                    if label_space.clear(panel) and not any(roads.contains(p) for p in [*panel, to_world(location)]):
                        return location, height, "head" if side < 0 else "tail"
    raise ValueError(f"No paved position fits yard code {code}")


def author_labels(stage, path, labels, to_world, sign, direction, panel_code, glyph_name, panel_name, source, label_space,
                  glyph_color=LABEL_PAINT):
    panels, glyphs = MeshBatch(), MeshBatch()
    coordinates = []
    for source_id, text, (along, across), height in labels:
        panel = label_panel((along, across), text, height, to_world)
        panels.feature(source_id, [panel], LABEL_PANEL_Z)
        glyphs.feature(source_id, ([to_world((along + sign * tx, across + sign * ty)) for tx, ty in face]
                                  for face in lettering(text, height)), LABEL_PAINT_Z)
        coordinates.append(to_world((along, across)))
        label_space.add(panel)

    for batch, name, color, elevation in ((panels, panel_name, panel_code, LABEL_PANEL_Z),
                                         (glyphs, glyph_name, glyph_color, LABEL_PAINT_Z)):
        mesh = batch.write(stage, f"{path}/{name}", color, source)
        prim = mesh.GetPrim()
        attribute(prim, "labelTexts", Sdf.ValueTypeNames.StringArray, Vt.StringArray([item[1] for item in labels]))
        attribute(prim, "labelCenters", Sdf.ValueTypeNames.Point3dArray,
                  Vt.Vec3dArray([(x, y, elevation) for x, y in coordinates]))
        attribute(prim, "labelHeightsM", Sdf.ValueTypeNames.FloatArray, Vt.FloatArray([item[3] for item in labels]))
        attribute(prim, "textEastNorth", Sdf.ValueTypeNames.Double2, Gf.Vec2d(*direction))


def author_operation(stage, path, calibration, to_world, footprint, stack_span, source, divider_properties):
    start, stop = calibration.stations
    low, high = calibration.lane_bounds
    stack_low, stack_high = calibration.stack_bounds
    gear = calibration.gear

    def pavement(name, color, span, bounds, z, margin=0.0):
        a, b = bounds
        shape = rectangle_world(to_world, span, (a + margin, b - margin))
        batch = MeshBatch()
        batch.feature(calibration.lane_id, [shape], z)
        return batch.write(stage, f"{path}/{name}", color, source)

    pavement("TruckWorkingLane", OPS_ASPHALT, (start, stop), (low, high), ROAD_Z + 0.003, margin=0.065)
    side = 1 if calibration.lane_center > 0 else -1
    outside_wheel = calibration.wheel_centers[1 if side > 0 else 0]
    outside_edge = high if side > 0 else low
    divider_id = calibration.outside_divider_id
    properties = divider_properties[divider_id]
    white_width = float(properties["swidth"]) / 100
    if properties["logical"] != "1" or properties["color"] != "1" or white_width <= 0:
        raise ValueError(f"Invalid physical white work lane edge {divider_id}")
    nearest_yellow_edge = outside_wheel - side * gear.paint_envelope
    white_center = nearest_yellow_edge - side * (PAINT_GAP_M + white_width / 2)

    # Continue the asphalt finish to the shifted white paint without changing
    # the GIS lane surface or adding an angled join to the intact survey ends.
    shoulder = sorted((outside_edge - side * 0.065, white_center))
    pavement("TruckLanePaintShoulder", OPS_ASPHALT, (start, stop), shoulder, ROAD_Z + 0.003)
    edge = MeshBatch()
    edge.feature(divider_id, [strip(to_world((start, white_center)), to_world((stop, white_center)), white_width)],
                 LANE_PAINT_Z)
    edge_prim = edge.write(stage, f"{path}/RTGTruckLaneEdge", WHITE_LANE_PAINT, "lane_divider.shp").GetPrim()
    attribute(edge_prim, "sourceDividerId", Sdf.ValueTypeNames.String, divider_id)
    attribute(edge_prim, "paintWidthM", Sdf.ValueTypeNames.Double, white_width)
    attribute(edge_prim, "yellowEdgeGapM", Sdf.ValueTypeNames.Double, PAINT_GAP_M)
    attribute(edge_prim, "sourceStationSpanM", Sdf.ValueTypeNames.Double2, Gf.Vec2d(start, stop))
    stack_z = FITTED_PAD_Z + 0.003
    pavement("StackingArea", OPS_STACK_PAVING, stack_span, (stack_low, stack_high), stack_z)
    stripes = MeshBatch()
    axle_positions = []
    mid_bounds = lateral_limits(footprint, 0)
    pad_outline = list(map(to_world, footprint))
    for index, across in enumerate(calibration.wheel_centers, start=1):
        on_concrete = mid_bounds is not None and mid_bounds[0] < across < mid_bounds[1]
        axle_positions.append((*to_world((0, across)), FITTED_PAD_Z))
        tread_width = 2 * (gear.paint_envelope + 0.035)
        tread = strip(to_world((start, across)), to_world((stop, across)), tread_width)
        if not on_concrete:
            support = MeshBatch()
            support.slab(tread, FITTED_PAD_Z, ROAD_Z - 0.002)
            paving = support.write(stage, f"{path}/RTGTreadPaving_{index}", OPS_ASPHALT)
            attribute(paving.GetPrim(), "treadTopZ", Sdf.ValueTypeNames.Double, FITTED_PAD_Z)
        else:
            # Keep the original apron as the support across its entire body;
            # only add the end pieces outside the apron polygon, with no
            # overlapping coplanar deck or extension across the whole yard.
            remaining = tread
            for piece_number, (a, b) in enumerate(zip(pad_outline, pad_outline[1:] + pad_outline[:1]), 1):
                piece = clip_side(remaining, a, b, keep_inside=False)
                if len(piece) >= 3 and abs(area(piece)) >= 0.0001:
                    support = MeshBatch()
                    support.slab(piece, FITTED_PAD_Z, -0.037)
                    paving = support.write(stage, f"{path}/RTGBoxSideEndPaving_{piece_number:02d}", YARD_CONCRETE)
                    attribute(paving.GetPrim(), "treadTopZ", Sdf.ValueTypeNames.Double, FITTED_PAD_Z)
                    attribute(paving.GetPrim(), "geometryBasis", Sdf.ValueTypeNames.String,
                              "Short modeled wheel support on existing neutral apron beyond the surveyed bay footprint")
                remaining = clip_side(remaining, a, b, keep_inside=True)
                if len(remaining) < 3:
                    break
        for offset in (-gear.outer_stripe, -gear.inner_stripe, gear.inner_stripe, gear.outer_stripe):
            points = (to_world((s, across + offset)) for s in (start, stop))
            stripes.polygon(strip(*points, PAINT_WIDTH_M), FITTED_PAD_Z + 0.007)
    stripe = stripes.write(stage, f"{path}/RTGTireMarkings", OPS_GUIDE_PAINT)
    prim = stage.GetPrimAtPath(path)
    attribute(stripe.GetPrim(), "wheelWidthM", Sdf.ValueTypeNames.Double, gear.wheel_width)
    attribute(stripe.GetPrim(), "stripeWidthM", Sdf.ValueTypeNames.Double, PAINT_WIDTH_M)
    attribute(prim, "wheelTrackCenters", Sdf.ValueTypeNames.Point3dArray, Vt.Vec3dArray(axle_positions))
    attribute(prim, "wheelTrackGaugeM", Sdf.ValueTypeNames.Double, gear.gauge)
    attribute(prim, "truckLaneCenter", Sdf.ValueTypeNames.Point3d, Gf.Vec3d(*to_world((0, calibration.lane_center)), ROAD_Z))
    attribute(prim, "truckLaneWidthM", Sdf.ValueTypeNames.Double, high - low)
    attribute(prim, "truckLaneBoundsM", Sdf.ValueTypeNames.Double2, Gf.Vec2d(low, high))
    attribute(prim, "workStationRangeM", Sdf.ValueTypeNames.Double2, Gf.Vec2d(start, stop))
    attribute(prim, "gantryWheelgroupHalfLengthM", Sdf.ValueTypeNames.Double, gear.half_length)
    if gear.body_half_length:
        attribute(prim, "gantryFixedBodyHalfLengthM", Sdf.ValueTypeNames.Double, gear.body_half_length)
    attribute(prim, "gantryStopMarginM", Sdf.ValueTypeNames.Double, GANTRY_STOP_MARGIN_M)
    attribute(prim, "stackingBoundsM", Sdf.ValueTypeNames.Double2, Gf.Vec2d(stack_low, stack_high))
    attribute(prim, "stackingStationRangeM", Sdf.ValueTypeNames.Double2, Gf.Vec2d(*stack_span))
    attribute(prim, "stackingWidthM", Sdf.ValueTypeNames.Double, stack_high - stack_low)
    attribute(prim, "stackRowCenters", Sdf.ValueTypeNames.Point3dArray,
              Vt.Vec3dArray([(*to_world((0, across)), stack_z) for across in calibration.stack_row_centers]))
    attribute(prim, "stackRowPitchM", Sdf.ValueTypeNames.Double, STACK_ROW_PITCH_M)
    attribute(prim, "stackContainerWidthM", Sdf.ValueTypeNames.Double, STACK_CONTAINER_WIDTH_M)
    attribute(prim, "stackRowsEnvelopeWidthM", Sdf.ValueTypeNames.Double, STACK_ROWS_ENVELOPE_WIDTH_M)
    attribute(prim, "mappedLaneId", Sdf.ValueTypeNames.String, calibration.lane_id)
    attribute(prim, "mappedRoadId", Sdf.ValueTypeNames.String, calibration.road_id)
    attribute(prim, "mappedLaneDividerIds", Sdf.ValueTypeNames.StringArray, Vt.StringArray(calibration.divider_ids))
    attribute(prim, "fixedGearEnvelopeHeightM", Sdf.ValueTypeNames.Double, FIXED_GEAR_CLEARANCE_HEIGHT_M)
    attribute(prim, "fixedGearEnvelopeM", Sdf.ValueTypeNames.Double, max(gear.road_inward, gear.box_inward))
    attribute(prim, "fixedGearRoadInwardM", Sdf.ValueTypeNames.Double, gear.road_inward)
    attribute(prim, "fixedGearBoxInwardM", Sdf.ValueTypeNames.Double, gear.box_inward)
    attribute(prim, "fixedGearLaneMarginM", Sdf.ValueTypeNames.Double, WHEEL_ROAD_CLEARANCE_M)
    attribute(prim, "wheelToTruckLaneEdgeM", Sdf.ValueTypeNames.Double, WHEEL_TO_LANE_EDGE_M)
    inner_edge = low if calibration.lane_center > 0 else high
    attribute(prim, "truckLaneStackSideEdgeM", Sdf.ValueTypeNames.Double, inner_edge)
    return divider_id, to_world((start, outside_edge)), to_world((stop, outside_edge))


def yard_transforms(first, last):
    difference_x, difference_y = last[0] - first[0], last[1] - first[1]
    length = hypot(difference_x, difference_y)
    dx, dy = difference_x / length, difference_y / length
    cx, cy = center([first, last])

    def to_local(point):
        x, y = point[0] - cx, point[1] - cy
        return x * dx + y * dy, y * dx - x * dy

    def to_world(point):
        x, y = point
        return cx + dx * x - dy * y, cy + dy * x + dx * y

    return dx, dy, to_local, to_world


def author_numbering_band(stage, path, stations, span, bounds, to_world):
    band = MeshBatch()
    band.polygon(rectangle_world(to_world, span, bounds), FITTED_PAD_Z + 0.004)
    band.write(stage, f"{path}/BayNumberBand", NUMBER_BAND_COLOR)
    ticks = MeshBatch()
    for first, second in zip(stations, stations[1:]):
        middle = (first + second) / 2
        ticks.polygon(rectangle_world(to_world, (middle - 0.022, middle + 0.022),
                                      (bounds[0] + 0.12, bounds[1] - 0.12)), FITTED_PAD_Z + 0.006)
    ticks.write(stage, f"{path}/BayNumberDividers", NUMBER_TICK_COLOR)
    prim = stage.GetPrimAtPath(path)
    attribute(prim, "numberingBandBoundsM", Sdf.ValueTypeNames.Double2, Gf.Vec2d(*bounds))
    attribute(prim, "numberingBandWidthM", Sdf.ValueTypeNames.Double, bounds[1] - bounds[0])


def build_bays(stage, convert, lanes, dividers, roads, divider_properties):
    source = MAP_ROOT / "obj_bayposition.shp"
    surveyed = defaultdict(MeshBatch)
    groups = defaultdict(dict)
    pad_points = defaultdict(list)
    projected_lane_points = defaultdict(list)
    yard_lane_ids = defaultdict(set)
    for props, parts in projected(shapefile_features(source), convert):
        name, number = props["area"], int(props["bayno"])
        key = name, number % 2
        rings = [clean_ring(part) for part in parts]
        surveyed[key].feature(props["id"], polygon_faces(rings), SURVEYED_BAY_Z if number % 2 else 0.073)
        groups[name][number] = props["id"], center(rings[0]), rings[0]
        if number % 2:
            pad_points[name].extend(rings[0])
            yard_lane_ids[name].add(props["lvid"])
            if props.get("projpt"):
                projected_lane_points[name].append(convert(tuple(map(float, props["projpt"].split()))))

    survey_root = UsdGeom.Xform.Define(stage, f"{GROUND_ROOT}/SurveyedBays")
    survey_root.MakeInvisible()
    for (name, odd), batch in surveyed.items():
        frame = "Single" if odd else "Double"
        mesh = batch.write(stage, f"{GROUND_ROOT}/SurveyedBays/Yard_{name}/{frame}", YARD_CONCRETE, source.name)
        attribute(mesh.GetPrim(), "yard", Sdf.ValueTypeNames.String, name)

    fitted_root = UsdGeom.Xform.Define(stage, f"{GROUND_ROOT}/FittedBays")
    label_space = LabelSpace()
    corner_exclusions = LabelSpace()
    stack_exclusions = LabelSpace()
    operating_lanes = set()
    divider_replacements = []
    calibration_counts = defaultdict(int)
    major_roads = MajorRoads(roads)
    all_roads = MajorRoads(roads, include_work=True)
    road_types = {props["rvid"]: props["rfc"] for props, _ in roads}
    attribute(fitted_root.GetPrim(), "bayStationBasis", Sdf.ValueTypeNames.String,
              "Longitudinal centres and end faces projected from each surveyed IECS odd-bay polygon")
    layouts = {}
    for name, records in groups.items():
        odd = sorted(number for number in records if number % 2)
        first, last = records[odd[0]][1], records[odd[-1]][1]
        dx, dy, to_local, to_world = yard_transforms(first, last)
        footprint = convex_hull(map(to_local, pad_points[name]))
        stations = [to_local(records[n][1])[0] for n in odd]
        bay_spans = []
        for n in odd:
            ring = [to_local(p) for p in records[n][2]]
            # The midpoint of each transverse edge locates the bay end face
            # even when the survey quadrilateral is slightly skew to its axis.
            sides = sorted((abs(b[1] - a[1]), (a[0] + b[0]) / 2)
                           for a, b in zip(ring, ring[1:] + ring[:1]))
            bay_spans.append(tuple(sorted(end for _, end in sides[-2:])))
        span = bay_spans[0][0], bay_spans[-1][1]
        gear = CAD_GEAR if name == CAD_YARD else STANDARD_GEAR
        operation, status = fit_operation(yard_lane_ids[name], lanes, dividers, road_types, projected_lane_points[name],
                                          footprint, to_local, to_world, lateral_limits, (stations[0], stations[-1]),
                                          major_roads, gear)
        calibration_counts[status] += 1
        layouts[name] = (odd, dx, dy, to_local, to_world, footprint, stations, operation, status, bay_spans)
        if operation:
            start, stop = operation.stations
            shoulder = gear.paint_envelope + 0.19
            for wheel in operation.wheel_centers:
                avoidance = rectangle_world(to_world, (start - 0.19, stop + 0.19), (wheel - shoulder, wheel + shoulder))
                corner_exclusions.add(avoidance)
                label_space.add(avoidance)
            lane = rectangle_world(to_world, operation.stations, operation.lane_bounds)
            corner_exclusions.add(lane)
            label_space.add(lane)
            numbering = rectangle_world(to_world, span, operation.numbering_bounds)
            corner_exclusions.add(numbering)
            label_space.add(numbering)
            stack_area = rectangle_world(to_world, span, operation.stack_bounds)
            label_space.add(stack_area)
            stack_exclusions.add(stack_area)

    median_work_width = median(layout[7].lane_bounds[1] - layout[7].lane_bounds[0]
                               for layout in layouts.values() if layout[7])
    # Special crossing zones reserve and paint their clearance while all the
    # surveyed lanes and wheel paths already exist as shared exclusions.
    for name, records in sorted(groups.items(), key=lambda item: (len(item[1]), item[0])):
        odd, dx, dy, to_local, to_world, footprint, stations, operation, status, bay_spans = layouts[name]
        span = bay_spans[0][0], bay_spans[-1][1]
        path = f"{GROUND_ROOT}/FittedBays/Yard_{name}"
        number_stations, number_span = stations, span
        sign_offset = 0.0
        yard_prim = UsdGeom.Xform.Define(stage, path).GetPrim()
        attribute(yard_prim, "yardAxisEastNorth", Sdf.ValueTypeNames.Double2, Gf.Vec2d(dx, dy))
        attribute(yard_prim, "calibrationStatus", Sdf.ValueTypeNames.Token, status)
        pad = MeshBatch()
        pad.polygon(list(map(to_world, footprint)), FITTED_PAD_Z)
        pad.write(stage, f"{path}/Pad", YARD_CONCRETE)
        across_values = [to_local(point)[1] for point in projected_lane_points[name]]
        lane_side = 1 if across_values and median(across_values) > 0.5 else -1
        if operation:
            replacement = author_operation(stage, path, operation, to_world, footprint, span,
                                           "lane_vector.shp", divider_properties)
            travel = operation.reachable_gantry_stations
            attribute(yard_prim, "gantryReachableStationRangeM", Sdf.ValueTypeNames.Double2, Gf.Vec2d(*travel))
            attribute(yard_prim, "baysWithinMarkedTravel", Sdf.ValueTypeNames.IntArray, Vt.IntArray(
                [number for number, station in zip(odd, stations)
                 if travel[0] - 1e-6 <= station <= travel[1] + 1e-6]))
            divider_replacements.append(replacement)
            operating_lanes.add(operation.lane_id)
            numbering_bounds = operation.numbering_bounds
            corridor = sum(numbering_bounds) / 2
            reference_width = operation.lane_bounds[1] - operation.lane_bounds[0]
            width_basis = "calibrated-gis-lane"
            stack_bounds = operation.stack_bounds
        else:
            measured = annotation_lane_width(yard_lane_ids[name], lanes, dividers, projected_lane_points[name],
                                             to_local, stations)
            reference_width = median_work_width if measured is None else measured
            width_basis = "median-calibrated-gis-lanes" if measured is None else "linked-parallel-gis-lane"
            band_width = reference_width * NUMBER_BAND_WIDTH_FRACTION
            numbering_bounds = label_corridor(footprint, stations, span, lane_side, band_width, to_world, label_space)
            if numbering_bounds is None:
                numbering_bounds = edge_numbering_corridor(footprint, stations, span, lane_side, band_width,
                                                          to_world, label_space, all_roads)
                if numbering_bounds is not None:
                    attribute(yard_prim, "numberingBasis", Sdf.ValueTypeNames.Token, "landside-edge-annotation")
            if numbering_bounds is None:
                # A transverse administrative zone can overlay a through road
                # and several ordinary yards. Keep its physical bays at survey
                # coordinates and place its index together on the nearest free
                # margin. Keep the survey spacing within the index.
                for step in range(1, 41):
                    for sign_offset in (-step * 0.5, step * 0.5):
                        number_stations = [s + sign_offset for s in stations]
                        number_span = (number_stations[0] - 0.5, number_stations[-1] + 0.5)
                        numbering_bounds = edge_numbering_corridor(footprint, stations, number_span,
                            lane_side, band_width, to_world, label_space, all_roads)
                        if numbering_bounds is not None:
                            break
                    if numbering_bounds is not None:
                        break
                if numbering_bounds is None:
                    raise ValueError(f"No paved area index fits beside the survey bays of yard {name}")
                attribute(yard_prim, "numberingBasis", Sdf.ValueTypeNames.Token, "offset-auxiliary-index")
            corridor = sum(numbering_bounds) / 2
            numbering_shape = rectangle_world(to_world, number_span, numbering_bounds)
            label_space.add(numbering_shape)
            corner_exclusions.add(numbering_shape)
            if corridor < 0:
                stack_bounds = numbering_bounds[1] + 0.20, BAY_WIDTH_M / 2
            else:
                stack_bounds = -BAY_WIDTH_M / 2, numbering_bounds[0] - 0.20
        author_numbering_band(stage, path, number_stations, number_span, numbering_bounds, to_world)
        attribute(yard_prim, "numberingAxisEastNorth", Sdf.ValueTypeNames.Double2, Gf.Vec2d(dx, dy))
        attribute(yard_prim, "numberingStationOffsetM", Sdf.ValueTypeNames.Double, sign_offset)
        attribute(yard_prim, "numberingReferenceLaneWidthM", Sdf.ValueTypeNames.Double, reference_width)
        attribute(yard_prim, "numberingWidthBasis", Sdf.ValueTypeNames.Token, width_basis)
        height = (numbering_bounds[1] - numbering_bounds[0]) * BAY_LABEL_HEIGHT_FRACTION
        batch, corners = MeshBatch(), MeshBatch()
        for number, bay_range in zip(odd, bay_spans):
            ring = rectangle_world(to_world, bay_range, (-BAY_WIDTH_M / 2, BAY_WIDTH_M / 2))
            source_id = records[number][0]
            batch.feature(source_id, [ring], FITTED_BAY_Z)
            paint = [piece for outline, legs in bay_corners(bay_range, footprint, stack_bounds, calibrated=operation is not None)
                     for piece in paint_clear_of_obstacles(outline, legs, to_world, corner_exclusions,
                                                           None if operation else stack_exclusions)]
            corners.feature(source_id, paint, FITTED_BAY_Z)
        mesh = batch.write(stage, f"{path}/OddBays", YARD_CONCRETE, source.name)
        mesh.MakeInvisible()
        attribute(mesh.GetPrim(), "bayNumbers", Sdf.ValueTypeNames.IntArray, Vt.IntArray(odd))
        attribute(mesh.GetPrim(), "surveyCenters", Sdf.ValueTypeNames.Point3dArray,
                  Vt.Vec3dArray([(*records[number][1], FITTED_BAY_Z) for number in odd]))
        corners.write(stage, f"{path}/CornerMarkings", YARD_PAINT, source.name)

        quay_along, quay_across = quay_coordinates((dx, dy))
        reading_axis = quay_along if abs(quay_along) >= abs(quay_across) else quay_across
        sign = 1 if reading_axis >= 0 else -1
        direction = (sign * dx, sign * dy)
        labels = [(records[number][0], f"{number:02d}", (along, corridor), height)
                  for number, along in zip(odd, number_stations)]
        author_labels(stage, path, labels, to_world, sign, direction, NUMBER_PLATE_COLOR,
                      "BayNumbers", "BayNumberPanels", source.name, label_space,
                      glyph_color=NUMBER_DIGIT_COLOR)
        numbers = stage.GetPrimAtPath(f"{path}/BayNumbers")
        attribute(numbers, "bayNumbers", Sdf.ValueTypeNames.IntArray, Vt.IntArray(odd))
        attribute(numbers, "laneSide", Sdf.ValueTypeNames.Int, -1 if corridor < 0 else 1)
        attribute(numbers, "mappedLaneSide", Sdf.ValueTypeNames.Int, lane_side)

        location, size, edge = code_position(footprint, *span, name, to_world, label_space, all_roads)
        author_labels(stage, path, [(name, name, location, size)], to_world, sign, direction, YARD_CODE_PANEL,
                      "YardCode", "YardCodePanel", source.name, label_space)
        attribute(stage.GetPrimAtPath(f"{path}/YardCode"), "end", Sdf.ValueTypeNames.Token, edge)
    return (len(groups), sum(len(records) for records in groups.values()),
            sum(n % 2 for records in groups.values() for n in records), operating_lanes,
            calibration_counts, divider_replacements)


def build(output: Path) -> dict[str, int | dict[str, int]]:
    """Write the metre-based stage to output and return counts of imported features."""
    output = Path(output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    stage.SetDefaultPrim(UsdGeom.Xform.Define(stage, "/World").GetPrim())
    ground = UsdGeom.Xform.Define(stage, GROUND_ROOT).GetPrim()
    attribute(ground, "originLongitude", Sdf.ValueTypeNames.Double, ORIGIN[0])
    attribute(ground, "originLatitude", Sdf.ValueTypeNames.Double, ORIGIN[1])
    attribute(ground, "coordinateSystem", Sdf.ValueTypeNames.String, "WGS84 local ENU; Z elevations are modeled")

    land = list(map(east_north, LAND_OUTLINE))
    slab(stage, f"{GROUND_ROOT}/Landside", land, -0.035, -6.0, SITE_CONCRETE,
         "Inferred pavement outline from IECS road and yard geometry")
    water = MeshBatch()
    water.polygon(list(map(east_north, [(-3200, -2800), (3100, -2800), (3100, 2700), (-3200, 2700)])), -5.4)
    water.write(stage, f"{GROUND_ROOT}/Water", "27404B")

    convert = LocalENU(*ORIGIN)
    road_features = list(projected(geojson_features(MAP_ROOT / "webapp" / "tb_road_belt.geojson"), convert))
    lane_features = list(projected(shapefile_features(MAP_ROOT / "lane_vector.shp"), convert))
    divider_features = list(projected(shapefile_features(MAP_ROOT / "lane_divider.shp"), convert))
    dividers = {attrs["ldid"]: parts for attrs, parts in divider_features}
    divider_properties = {attrs["ldid"]: attrs for attrs, _ in divider_features}
    roads, bridges = build_roads(stage, road_features)
    yards, surveyed_bays, fitted_bays, work_lanes, calibration_counts, replacements = build_bays(
        stage, convert, {attrs["lvid"]: (attrs, parts) for attrs, parts in lane_features}, dividers, road_features,
        divider_properties,
    )
    markings = build_markings_and_rails(stage, divider_features, MovedDividerRuns(dividers, replacements))
    paint = lane_paint(stage, LANE_MARKING_PATHS)
    arrows = build_arrows(stage, lane_features, paint=paint)
    if not stage.GetRootLayer().Export(str(output)):
        raise OSError(f"Could not export Waigaoqiao ground to {output}")
    return {"roads": roads, "bridges": bridges, "physical_lane_markings": markings, "arrows": arrows,
            "yards": yards, "surveyed_bays": surveyed_bays, "fitted_odd_bays": fitted_bays,
            "bay_number_labels": fitted_bays, "yard_code_labels": yards,
            "work_lanes": len(work_lanes), "moved_white_lane_edges": len(replacements),
            "yard_calibrations": dict(calibration_counts)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(build(args.output))
