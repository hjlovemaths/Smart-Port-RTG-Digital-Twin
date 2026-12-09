"""Place instances of the finished CAD RTG on the surveyed yards."""

from argparse import ArgumentParser
from math import atan2, ceil, degrees, floor
from pathlib import Path

import numpy as np
from pxr import Gf, Sdf, Usd, UsdGeom

from build_waigaoqiao_ground import FITTED_PAD_Z, MAP_ROOT, ORIGIN, PROJECT_ROOT, projected
from build_waigaoqiao_stacks import PolygonIndex, bounds, intersects
from waigaoqiao_cad_display import bake_cad_model
from waigaoqiao_driving import YARD_RTGS
from waigaoqiao_iecs import LocalENU, geojson_features, shapefile_features
from waigaoqiao_kit_population import HEIGHT, ROOT as POPULATION_ROOT, WIDTH
from waigaoqiao_operations import MajorRoads
from waigaoqiao_rtg_display_positions import (
    GAUGES_M, HALF_LENGTH_M, OUTSIDE_AXLE_M, find_static_rtg_positions,
)


LAYER_NAME = "Waigaoqiao_YardRTGs.usdc"
KIT_STAGE = PROJECT_ROOT / "outputs" / "waigaoqiao_blender" / "Waigaoqiao_Kit.usda"
SITE = "/World/PortMapData"
FLEET = Sdf.Path(YARD_RTGS)
WIDE_MODEL = Sdf.Path("/SurveyYardRTGModel")
COMPACT_MODEL = Sdf.Path("/SurveyYardCompactRTGModel")
OPERATING_MODEL = Sdf.Path("/SurveyYardOperatingRTGModel")
OPERATING_LAYER = "Waigaoqiao_YardRTG_Operating.usdc"
GUIDE_GAUGE_M, COMPACT_GAUGE_M = GAUGES_M
PLACEMENT_MARGIN_M = .2
# Keep the aprons around the WL loop and the facing rows clear of display RTGs.
DISPLAY_AREAS_TO_KEEP_CLEAR = frozenset({
    "72", "WL", "WR", "2P", "2Q", "2R", "2S", "2T", "SA", "S1", "S2",
})


def build_model(site, stage, template, wheel_gauge, output, native):
    yard = site.GetPrimAtPath(SITE + "/Yard_1C")
    parts = bake_cad_model(site, stage, template, wheel_gauge, output, native,
                           yard.GetAttribute("iecs:wheelTrackCenters").Get())
    reach = np.abs(parts).max(axis=(0, 1))
    if reach[0] > wheel_gauge / 2 + OUTSIDE_AXLE_M or reach[1] > HALF_LENGTH_M:
        raise ValueError(f"{template} CAD geometry exceeds the placement envelope")
    return parts


def build_operating_model(site, output):
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1.)
    yard = site.GetPrimAtPath(SITE + "/Yard_1C")
    record = site.GetPrimAtPath(SITE + "/Equipment/RTG_06")
    native = site.GetPrimAtPath(record.GetRelationship("smartPort:geometry").GetTargets()[0])
    tracks = yard.GetAttribute("iecs:wheelTrackCenters").Get()
    bake_cad_model(site, stage, OPERATING_MODEL, GUIDE_GAUGE_M, output, native, tracks, operating=True)
    if not stage.GetRootLayer().Export(str(output)):
        raise OSError(output)


def obstructed_stations(site, area, yard_center, cross, direction, model_parts):
    boxes = UsdGeom.PointInstancer.Get(site, f"{POPULATION_ROOT}/Yards/Yard_{area}")
    if not boxes:
        return []
    names = [path.name for path in boxes.GetPrototypesRel().GetTargets()]
    positions = boxes.GetPositionsAttr().Get()
    types = boxes.GetProtoIndicesAttr().Get()
    ids = boxes.GetIdsAttr().Get()
    invisible = set(boxes.GetInvisibleIdsAttr().Get())
    transform = UsdGeom.XformCache().GetLocalToWorldTransform(boxes.GetPrim())
    origin = transform.ExtractTranslation()
    offset_x = Gf.Dot(origin - yard_center, cross)
    low, high = model_parts[:, 0], model_parts[:, 1]
    intervals = []
    margins = {}
    for point, kind, identity in zip(positions, types, ids):
        if identity in invisible:
            continue
        center_x = (point[0] + offset_x) * direction
        floor_z = point[2] + origin[2] - yard_center[2]
        half_length = 6.096 if names[kind].startswith("C40_") else 3.029
        key = (center_x, floor_z)
        if key not in margins:
            crossing = ((high[:, 0] >= center_x - WIDTH / 2 - PLACEMENT_MARGIN_M) &
                        (low[:, 0] <= center_x + WIDTH / 2 + PLACEMENT_MARGIN_M) &
                        (high[:, 2] >= floor_z - PLACEMENT_MARGIN_M) &
                        (low[:, 2] <= floor_z + HEIGHT + PLACEMENT_MARGIN_M))
            margins[key] = (min(low[crossing, 1]), max(high[crossing, 1])) if crossing.any() else None
        if extents := margins[key]:
            ymin, ymax = sorted(value * direction for value in extents)
            reserve = half_length + PLACEMENT_MARGIN_M
            intervals.append((point[1] - ymax - reserve, point[1] - ymin + reserve))
    return intervals


def placement(site, yard, model_parts, major_roads, fixtures):
    def field(name):
        return yard.GetAttribute("iecs:" + name).Get()

    tracks = field("wheelTrackCenters")
    if not tracks:
        return None
    area = field("area")
    if (abs((tracks[1] - tracks[0]).GetLength() - GUIDE_GAUGE_M) > .002 or
            any(abs(point[2] - FITTED_PAD_Z) > .002 for point in tracks)):
        raise ValueError(f"{area}: unsupported modeled guide geometry")
    midpoint = (tracks[0] + tracks[1]) / 2
    axis = field("yardAxisEastNorth")
    along = Gf.Vec3d(*axis, 0.)
    side = Gf.Vec3d(axis[1], -axis[0], 0.)
    direction = 1 if Gf.Dot(field("truckLaneCenter") - midpoint, side) < 0 else -1
    min_station, max_station = field("reachableGantryCenterStationRangeM")
    obstacles = obstructed_stations(site, area, midpoint, side, direction, model_parts)
    # The gantry can straddle the inventory. Exclude only stations where the
    # actual hanging gear, bridge or running assemblies would touch a box.
    candidates = {min_station, max_station, (min_station + max_station)*.5, 0.,
                  *range(ceil(min_station), floor(max_station) + 1)}
    existing = site.GetPrimAtPath(FLEET.AppendChild("RTG_" + area))
    previous_station = existing.GetAttribute("smartPort:gantryStationM").Get() if existing else None
    preferred = 0. if previous_station is None else previous_station
    candidates.add(preferred)
    for start, end in obstacles:
        candidates.update((start, end))
    lo = model_parts[:, 0].min(axis=0) - PLACEMENT_MARGIN_M
    hi = model_parts[:, 1].max(axis=0) + PLACEMENT_MARGIN_M
    fixed_gear = [(low, high) for low, high in model_parts
                  if low[2] < 4.5 and max(abs(low[0]), abs(high[0])) >= GUIDE_GAUGE_M*.35]
    for station in sorted(candidates, key=lambda s: (abs(s - preferred), s)):
        if not min_station <= station <= max_station:
            continue
        if any(start + 1e-8 < station < end - 1e-8 for start, end in obstacles):
            continue
        anchor = midpoint + along * station
        heading = along * direction
        footprint = reserved_ring(anchor, heading, model_parts)
        rects = []
        for ring in fixtures.near(bounds(footprint)):
            rotated = []
            for x, y in ring:
                delta = Gf.Vec3d(x, y, anchor[2]) - anchor
                rotated.append((Gf.Dot(delta, side) * direction, Gf.Dot(delta, along) * direction))
            rects.append((bounds(rotated), rotated))
        if intersects((lo[0], lo[1], hi[0], hi[1]), rects):
            continue
        # The surveyed running lanes may pass under a bridge. Keep all low
        # wheels and fixed hardware out of through roads and intersections.
        if any(major_roads.contains(tuple(anchor + direction * (side*x + along*y))[:2])
               for low, high in fixed_gear
               for x in (low[0], (low[0]+high[0])*.5, high[0])
               for y in (low[1], (low[1]+high[1])*.5, high[1])):
            continue
        return anchor, heading, station
    raise ValueError(f"{area}: no stock- and road-clear RTG station remains within the surveyed guides")


def add_crane(stage, area, anchor, heading, gauge, station):
    name = "RTG_" + area
    rig = UsdGeom.Xform.Define(stage, FLEET.AppendChild(name))
    prim = rig.GetPrim()
    model = WIDE_MODEL if gauge == GUIDE_GAUGE_M else COMPACT_MODEL
    prim.GetReferences().AddInternalReference(model)
    prim.SetInstanceable(True)
    prim.SetDisplayName(f"RTG · {area}")
    rig.AddTranslateOp().Set(anchor)
    rig.AddRotateZOp(UsdGeom.XformOp.PrecisionDouble).Set(degrees(atan2(-heading[0], heading[1])))
    record = stage.DefinePrim(f"{SITE}/Equipment/{name}", "Scope")
    record.CreateRelationship("smartPort:geometry", custom=True).SetTargets([prim.GetPath()])
    for target in (prim, record):
        for key, value in (("deviceId", name), ("siteArea", area),
                           ("sitePlacement", "demonstration"), ("operatingMode", "static")):
            target.CreateAttribute("smartPort:" + key, Sdf.ValueTypeNames.String, custom=True).Set(value)
        target.CreateAttribute("smartPort:siteAnchor", Sdf.ValueTypeNames.Double3, custom=True).Set(anchor)
        target.CreateAttribute("smartPort:wheelGaugeM", Sdf.ValueTypeNames.Double, custom=True).Set(gauge)
        target.CreateAttribute("smartPort:guideFitted", Sdf.ValueTypeNames.Bool, custom=True).Set(station is not None)
        if station is not None:
            target.CreateAttribute("smartPort:gantryStationM", Sdf.ValueTypeNames.Double, custom=True).Set(station)


def reserved_ring(anchor, heading, model_parts):
    along = Gf.Vec3d(heading[0], heading[1], 0.)
    cross = Gf.Vec3d(heading[1], -heading[0], 0.)
    lo = model_parts[:, 0].min(axis=0) - PLACEMENT_MARGIN_M
    hi = model_parts[:, 1].max(axis=0) + PLACEMENT_MARGIN_M
    return [tuple(anchor + x*cross + y*along)[:2] for x, y in
            ((lo[0], lo[1]), (hi[0], lo[1]), (hi[0], hi[1]), (lo[0], hi[1]))]


def display_clearance(model_parts):
    def below(height):
        margin = PLACEMENT_MARGIN_M
        return [(lo[1] - margin, -hi[0] - margin, hi[1] + margin, -lo[0] + margin)
                for lo, hi in model_parts if lo[2] < height]

    return below(4.5), below(14.)


def build_yard_rtgs(site, output):
    stage = Usd.Stage.CreateInMemory()
    world = UsdGeom.Xform.Define(stage, "/World").GetPrim()
    stage.SetDefaultPrim(world)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1.)
    stage.DefinePrim(FLEET, "Scope")
    stage.DefinePrim(SITE + "/Equipment", "Scope")
    convert = LocalENU(*ORIGIN)
    roads = MajorRoads(projected(geojson_features(MAP_ROOT / "webapp/tb_road_belt.geojson"), convert))
    fixtures = PolygonIndex()
    for kind in ("obj_poles", "obj_pillar", "obj_platform"):
        for _, parts in shapefile_features(MAP_ROOT / f"{kind}.shp"):
            for ring in parts:
                if len(ring) >= 3:
                    fixtures.add(list(map(convert, ring)))
    existing = site.GetPrimAtPath(SITE + "/Equipment/RTG_06")
    if existing.GetAttribute("smartPort:siteArea").Get() != "1C":
        raise ValueError("The native RTG06 record must occupy 1C")
    added, reserved = [], []
    native = site.GetPrimAtPath(existing.GetRelationship("smartPort:geometry").GetTargets()[0])
    model_parts = build_model(site, stage, WIDE_MODEL, GUIDE_GAUGE_M, output, native)
    compact_parts = build_model(site, stage, COMPACT_MODEL, COMPACT_GAUGE_M, output, native)
    native_bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"]).ComputeWorldBound(native).ComputeAlignedRange()
    if not native_bounds.IsEmpty():
        lo, hi = native_bounds.GetMin(), native_bounds.GetMax()
        reserved.append([(lo[0], lo[1]), (hi[0], lo[1]), (hi[0], hi[1]), (lo[0], hi[1])])
    for yard in site.GetPrimAtPath(SITE).GetChildren():
        if not yard.GetName().startswith("Yard_"):
            continue
        area = yard.GetAttribute("iecs:area").Get()
        if area == "1C":
            continue
        fit = placement(site, yard, model_parts, roads, fixtures)
        if not fit:
            continue
        anchor, heading, station = fit
        add_crane(stage, area, anchor, heading, GUIDE_GAUGE_M, station)
        reserved.append(reserved_ring(anchor, heading, model_parts))
        added.append(area)
    clearance = {GUIDE_GAUGE_M: display_clearance(model_parts), COMPACT_GAUGE_M: display_clearance(compact_parts)}
    extra = list(find_static_rtg_positions(
        site, clearance, reserved=reserved + [ring for _, ring in fixtures.polygons],
        excluded=DISPLAY_AREAS_TO_KEEP_CLEAR))
    for area, anchor, heading, gauge in extra:
        add_crane(stage, area, anchor, heading, gauge, None)
    if not stage.GetRootLayer().Export(str(output)):
        raise OSError(output)
    return added, [area for area, _, _, _ in extra]


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, default=KIT_STAGE)
    parser.add_argument("--output", type=Path, default=KIT_STAGE.with_name(LAYER_NAME))
    parser.add_argument("--operating-model", type=Path, help="Build just the animated RTG prototype at this path.")
    args = parser.parse_args()
    site = Usd.Stage.Open(str(args.stage))
    if args.operating_model:
        build_operating_model(site, args.operating_model)
        print(f"Built the surveyed RTG motion prototype at {args.operating_model}")
        raise SystemExit(0)
    guided, display = build_yard_rtgs(site, args.output)
    print(f"Placed {len(guided)} guide-aligned survey RTGs: {', '.join(guided)}")
    print(f"Placed {len(display)} display RTGs on untracked aprons: {', '.join(display)}")
