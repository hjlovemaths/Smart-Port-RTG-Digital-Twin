"""Find static crane poses on surveyed paved areas with no modeled RTG guides."""

from math import ceil

from pxr import Gf, UsdGeom

from build_waigaoqiao_ground import LAND_OUTLINE, MAP_ROOT, ORIGIN, convex_hull, east_north
from build_waigaoqiao_parking import PARKING_PATH
from build_waigaoqiao_port_basemap import horizontal_faces
from build_waigaoqiao_stacks import PolygonIndex, bounds, intersects
from waigaoqiao_driving import YARD_RTGS
from waigaoqiao_iecs import LocalENU, shapefile_features
from waigaoqiao_operations import contains
from waigaoqiao_runtime import yard_records


GAUGES_M = (24.15, 14.749611084214)
# Test a larger envelope than the crane's wheelbase and side structures.
OUTSIDE_AXLE_M = 1.9252
HALF_LENGTH_M = 6.4
LANDSIDE_Z_M = -0.035
# Measured compact CAD poses at the ends of these narrow aprons. Each pose
# also passes the current road, stock, fixture and equipment checks.
COMPACT_APRON_ANCHORS = {
    "3M": (182.4631922546261, -501.2211569237405),
    "3N": (165.94014514664164, -527.9008916138459),
}
COMPACT_APRON_HEADING = Gf.Vec2d(.8473083896866503, -.5311012076493664)


def _corners(rect):
    x0, y0, x1, y1 = rect
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def _stations(lo, hi, step):
    if lo > hi:
        return []
    divisions = max(1, ceil((hi - lo) / step))
    return [(lo + hi) / 2] + [lo + (hi - lo) * i / divisions for i in range(divisions + 1)]


def _yard_points(yard):
    return [tuple(p) for p in yard.GetAttribute("iecs:bayCornersENU").Get()]


def _candidate(yard, points, road_obstacles, bay_obstacles, apron, clearance, preferred):
    centers = yard.GetAttribute("iecs:bayCentersENU").Get()
    if len(centers) < 2 or centers[-1] == centers[0]:
        return None
    along = (centers[-1] - centers[0]).GetNormalized()
    def grid(heading):
        transverse = Gf.Vec2d(-heading[1], heading[0])

        def local(p):
            point = Gf.Vec2d(*p)
            return Gf.Dot(point, heading), Gf.Dot(point, transverse)

        hull = convex_hull(map(local, points))
        x0, y0, x1, y1 = bounds(hull)
        roads = [(bounds(ring), ring) for polygon in road_obstacles if (ring := list(map(local, polygon)))]
        bays = [(bounds(ring), ring) for polygon in bay_obstacles if (ring := list(map(local, polygon)))]
        return heading, transverse, hull, roads, bays, x0, x1, y0, y1

    def find(grid_info, gauge, stations, offsets):
        half_width = gauge / 2 + OUTSIDE_AXLE_M
        road_parts, bay_parts = clearance[gauge]
        heading, transverse, hull, roads, bays = grid_info[:5]
        for x in stations:
            lo, hi = x - HALF_LENGTH_M, x + HALF_LENGTH_M
            nearby_roads = [face for face in roads if face[0][0] <= hi and face[0][2] >= lo]
            nearby_bays = [face for face in bays if face[0][0] <= hi and face[0][2] >= lo]
            for y in offsets:
                rect = (lo, y - half_width, hi, y + half_width)
                if not contains((x, y), hull):
                    continue
                if any(intersects((x+x0, y+y0, x+x1, y+y1), nearby_roads) for x0, y0, x1, y1 in road_parts):
                    continue
                if any(intersects((x+x0, y+y0, x+x1, y+y1), nearby_bays) for x0, y0, x1, y1 in bay_parts):
                    continue
                footprint = [tuple(s * heading + t * transverse) for s, t in _corners(rect)]
                if all(contains(p, apron) for p in footprint):
                    center = x * heading + y * transverse
                    return Gf.Vec3d(*center, LANDSIDE_Z_M), heading, gauge, footprint
        return None

    gauges = GAUGES_M
    for center, heading, gauge in preferred:
        if abs(Gf.Dot(heading, along)) < .995:
            continue
        info = grid(heading)
        x, y = Gf.Dot(center, heading), Gf.Dot(center, info[1])
        if fit := find(info, gauge, (x,), (y,)):
            return fit
        gauges = (gauge, *(value for value in gauges if value != gauge))
    info = grid(along)
    x0, x1, y0, y1 = info[5:]
    for gauge in gauges:
        if fit := find(info, gauge, _stations(x0 + HALF_LENGTH_M, x1 - HALF_LENGTH_M, 2),
                       _stations(y0 + .25, y1 - .25, .8)):
            return fit
    return None


def find_static_rtg_positions(stage, clearance, reserved=(), excluded=frozenset()):
    """Yield area, contact center, heading and gauge for extra display cranes.

    The upper envelope can span the free shoulders beyond a narrow map polygon.
    The full crane must stay above the apron. The portal legs have their own
    clearance envelope so the overhead span does not block adjacent lanes.
    """
    roads, bays = PolygonIndex(), PolygonIndex()
    transforms = UsdGeom.XformCache()
    for prim in stage.GetDefaultPrim().GetChildren():
        role = prim.GetAttribute("userProperties:site_role").Get()
        if prim.IsA(UsdGeom.Mesh) and role in {"MainlineQuay", "Approaches", "Roads"}:
            for ring in horizontal_faces(prim, transforms):
                roads.add(ring)
    convert = LocalENU(*ORIGIN)
    for _, parts in shapefile_features(MAP_ROOT / "obj_platform.shp"):
        for part in parts:
            if len(part) >= 3:
                roads.add(list(map(convert, part)))
    parking = stage.GetPrimAtPath(PARKING_PATH)
    if parking and (corners := parking.GetAttribute("parking:cornersENU").Get()):
        roads.add([tuple(p) for p in corners])
    for footprint in reserved:
        roads.add(footprint)

    yards = list(yard_records(stage))
    bay_owners = {}
    for yard in yards:
        points = _yard_points(yard)
        for start in range(0, len(points), 4):
            ring = points[start:start + 4]
            bays.add(ring)
            bay_owners[id(ring)] = yard.GetAttribute("iecs:area").Get()

    apron = list(map(east_north, LAND_OUTLINE))
    reach = GAUGES_M[0] / 2 + OUTSIDE_AXLE_M + HALF_LENGTH_M
    for yard in yards:
        if yard.GetAttribute("iecs:wheelTrackCenters").Get():
            continue
        area = yard.GetAttribute("iecs:area").Get()
        if area in excluded:
            continue
        points = _yard_points(yard)
        if not points:
            continue
        x0, y0, x1, y1 = bounds(points)
        envelope = x0 - reach, y0 - reach, x1 + reach, y1 + reach
        road_obstacles = roads.near(envelope)
        bay_obstacles = [ring for ring in bays.near(envelope) if bay_owners[id(ring)] != area]
        preferred = []
        prim = stage.GetPrimAtPath(f"{YARD_RTGS}/RTG_{area}")
        if prim:
            pose = transforms.GetLocalToWorldTransform(prim)
            center = Gf.Vec2d(*pose.ExtractTranslation()[:2])
            heading = Gf.Vec2d(*pose.TransformDir(Gf.Vec3d.YAxis())[:2]).GetNormalized()
            preferred.append((center, heading, prim.GetAttribute("smartPort:wheelGaugeM").Get()))
        if anchor := COMPACT_APRON_ANCHORS.get(area):
            preferred.append((Gf.Vec2d(*anchor), COMPACT_APRON_HEADING, GAUGES_M[1]))
        candidate = _candidate(yard, points, road_obstacles, bay_obstacles, apron, clearance, preferred)
        if candidate:
            center, heading, gauge, footprint = candidate
            roads.add(footprint)
            yield area, center, heading, gauge
