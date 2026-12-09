"""Compose survey-scale RTG guides and equipment without changing measured geometry."""

from argparse import ArgumentParser
from collections import defaultdict
from math import ceil
from os.path import relpath
from pathlib import Path
from tempfile import NamedTemporaryFile

from pxr import Gf, Sdf, Usd, UsdGeom, Vt

from build_waigaoqiao_ground import FITTED_PAD_Z, GROUND_ROOT, MAP_ROOT, ORIGIN, MeshBatch, attribute, clean_ring, projected
from build_waigaoqiao_reference_facilities import FACILITIES_LAYER
from build_waigaoqiao_stacks import PolygonIndex, bounds, intersects, mesh_faces
from build_waigaoqiao_survey_scale import (
    COMPARISON, CONTAINER_HEIGHT_M, CONTAINER_WIDTH_M, DEFAULT_GROUND, DEFAULT_OUTPUT,
    ROW_COUNT, ROW_GAP_M, SAMPLE_YARD, camera, center, stage_setup,
)
from rtg05_cad_finishes import paint_native_cad
from waigaoqiao_iecs import LocalENU, shapefile_features


OUTPUT = DEFAULT_OUTPUT.with_name("waigaoqiao_survey_operational.usda")
YARDS = f"{GROUND_ROOT}/FittedBays"
STANDARD_GAUGE_M, CAD_GAUGE_M = 24.15, 23.470
STANDARD_TIRE_WIDTH_M, CAD_TIRE_WIDTH_M = 0.383267, 0.498606
PAINT_WIDTH_M, PAINT_GAP_M, TIRE_TO_PAINT_M = 0.12, 0.07, 0.08
ROW_PITCH_M = CONTAINER_WIDTH_M + ROW_GAP_M
ROW_ENVELOPE_M = ROW_COUNT * CONTAINER_WIDTH_M + (ROW_COUNT - 1) * ROW_GAP_M
END_MARGIN_M = 0.12
# CAD measurements come from the unscaled assembly. Standard units use the
# existing modeled assembly with extended main bridges and unscaled bogies.
STANDARD_ROAD_IN, STANDARD_BOX_IN, STANDARD_BOX_OUT = 1.5933, 1.5933, 1.83895
CAD_ROAD_IN, CAD_BOX_IN, CAD_BOX_OUT = 1.215, 0.640, 1.3965


def attr(prim, name):
    return prim.GetAttribute(f"iecs:{name}").Get()


def set_values(prim, entries):
    for name, type_name, value in entries:
        attribute(prim, name, getattr(Sdf.ValueTypeNames, type_name), value)


def world_faces(prim):
    return [[(float(p[0]), float(p[1])) for p in face] for face in mesh_faces(UsdGeom.Mesh(prim))]


def project(point, axis):
    return point[0] * axis[0] + point[1] * axis[1]


def rect(corners, point):
    a, b, c, d = corners
    return [point(s, t) for s, t in ((a, b), (c, b), (c, d), (a, d))]


def safe_station_range(span, cross_section, faces):
    """Find the continuous hardware envelope containing the modeled start pose."""
    lo, hi = span
    inner, outer = cross_section
    result = []
    for limit in (lo, hi):
        free, hit = 0.0, None
        for step in range(1, ceil(abs(limit) / 0.75) + 1):
            candidate = (1 if limit > 0 else -1) * min(abs(limit), step * 0.75)
            if intersects((min(0.0, candidate), inner, max(0.0, candidate), outer), faces):
                hit = candidate
                break
            free = candidate
        if hit is not None:
            for _ in range(12):
                middle = (free + hit) / 2
                if intersects((min(0.0, middle), inner, max(0.0, middle), outer), faces):
                    hit = middle
                else:
                    free = middle
            free *= max(0.0, 1.0 - END_MARGIN_M / max(abs(free), END_MARGIN_M))
        result.append(free)
    return tuple(result)


def build_guides(output, source=DEFAULT_GROUND):
    original = Usd.Stage.Open(str(source))
    stage = Usd.Stage.CreateInMemory()
    stage_setup(stage)
    stage.SetDefaultPrim(UsdGeom.Xform.Define(stage, "/World").GetPrim())
    baseline = original.GetPrimAtPath(YARDS)
    root = UsdGeom.Xform.Define(stage, YARDS).GetPrim()
    set_values(root, [("geometryBasis", "String", "Raw GIS bay footprints and modeled wheel corridors. Physical guidance marks are illustrative; source roads and paint are unchanged.")])
    roads = PolygonIndex()
    for group in original.GetPrimAtPath(f"{GROUND_ROOT}/Roads").GetChildren():
        for ring in world_faces(group):
            roads.add(ring)
    bays = PolygonIndex()
    source_bays = defaultdict(list)
    owner = {}
    for properties, parts in projected(shapefile_features(MAP_ROOT / "obj_bayposition.shp"), LocalENU(*ORIGIN)):
        area, number = properties["area"], int(properties["bayno"])
        if number % 2:
            ring = clean_ring(parts[0])
            source_bays[area].append((number, ring))
            bays.add(ring)
            owner[id(ring)] = area
    for records in source_bays.values():
        records.sort()

    accepted, truncated, rejected = [], {}, {}
    for old in baseline.GetChildren():
        area = old.GetName()[5:]
        if not attr(old, "wheelTrackCenters"):
            continue
        yard = UsdGeom.Xform.Define(stage, old.GetPath()).GetPrim()
        result = author_yard(stage, yard, old, source_bays[area], roads, bays, owner)
        if isinstance(result, str):
            rejected[area] = result
            set_values(yard, [("surveyGuideStatus", "String", result)])
        else:
            accepted.append(area)
            if result:
                truncated[area] = result
    set_values(root, [("unmodeledGuideYards", "StringArray", Vt.StringArray(sorted(rejected))),
                      ("trimmedGuideYards", "StringArray", Vt.StringArray(sorted(truncated)))])
    if not stage.GetRootLayer().Export(str(output)):
        raise OSError(f"Cannot export {output}")
    return {"accepted": accepted, "truncated": truncated, "rejected": rejected}


def author_yard(stage, yard, old, records, roads, bays, owner):
    area = old.GetName()[5:]
    cad = area == SAMPLE_YARD
    gauge = CAD_GAUGE_M if cad else STANDARD_GAUGE_M
    tire_width = CAD_TIRE_WIDTH_M if cad else STANDARD_TIRE_WIDTH_M
    in_road, in_box, out_box = (CAD_ROAD_IN, CAD_BOX_IN, CAD_BOX_OUT) if cad else (
        STANDARD_ROAD_IN, STANDARD_BOX_IN, STANDARD_BOX_OUT)
    marker_limit = tire_width / 2 + TIRE_TO_PAINT_M + 2 * PAINT_WIDTH_M + PAINT_GAP_M
    support_limit = marker_limit + 0.025
    center_end_allowance = (5.75 if cad else 3.63) + END_MARGIN_M
    along = tuple(attr(old, "yardAxisEastNorth"))
    across = -along[1], along[0]
    side = attr(old.GetChild("BayNumbers"), "laneSide")
    anchor = attr(old, "wheelTrackCenters")[0 if side < 0 else 1]
    toward_box = -side * across[0], -side * across[1]

    def point(s, t):
        return tuple(a + s * b + t * c for a, b, c in zip(anchor, along, toward_box))

    def local(p):
        delta = p[0] - anchor[0], p[1] - anchor[1]
        return project(delta, along), project(delta, toward_box)

    local_bays = [[local(p) for p in ring] for _, ring in records]
    box_edge = max(center(ring)[1] for ring in local_bays) + ROW_ENVELOPE_M / 2
    raw_edge = max(p[1] for ring in local_bays for p in ring)
    if raw_edge + support_limit > gauge or box_edge + in_box + END_MARGIN_M > gauge:
        return (f"Original bay edge {raw_edge:.3f} m or standard box edge {box_edge:.3f} m "
                f"does not clear the modeled {gauge:.3f} m wheel corridor and fixed hardware.")
    span = tuple(attr(old, "workStationRangeM"))
    cross_section = gauge - max(in_box, support_limit) - END_MARGIN_M, gauge + max(out_box, support_limit) + END_MARGIN_M
    obstacle_box = bounds(rect((span[0], cross_section[0], span[1], cross_section[1]), point))
    exterior = (*roads.near(obstacle_box), *(ring for ring in bays.near(obstacle_box) if owner[id(ring)] != area))
    faces = [(bounds(ring), ring) for ring in ([local(p) for p in poly] for poly in exterior)]
    start, stop = safe_station_range(span, cross_section, faces)
    if not start + center_end_allowance <= 0 <= stop - center_end_allowance:
        return "Adjacent surveyed bay or road intersects the modeled operating hardware at the reference station."
    near_axis, far_axis = (Gf.Vec3d(*point(0, t), FITTED_PAD_Z) for t in (0.0, gauge))
    axes = sorted((near_axis, far_axis), key=lambda p: project(p, across))
    lane_center = attr(old, "truckLaneCenter")
    lane_width = attr(old, "truckLaneWidthM")
    yard_center = center([center(records[i][1]) for i in (0, -1)])
    lane_offset = project(lane_center, across) - project(yard_center, across)
    # Rows follow the surveyed midpoint. The exhibition sample uses the exact
    # centroid of bay 45, so the spreader target coincides with that row.
    center_ring = next((ring for (bay, _), ring in zip(records, local_bays) if cad and bay == 45), None)
    row_s, row_x = center(center_ring) if center_ring else local(yard_center)
    rows = [Gf.Vec3d(*point(row_s, row_x + (row - (ROW_COUNT - 1) / 2) * ROW_PITCH_M), -0.035)
            for row in range(ROW_COUNT)]
    set_values(yard, [
        ("sourceArea", "String", area), ("surveyGuideStatus", "String", "Modeled from the original CAD dimensions" if cad else "Modeled project RTG corridor"),
        ("yardAxisEastNorth", "Double2", Gf.Vec2d(*along)), ("wheelTrackCenters", "Point3dArray", Vt.Vec3dArray(axes)),
        ("wheelTrackGaugeM", "Double", gauge), ("truckLaneCenter", "Point3d", lane_center), ("truckLaneWidthM", "Double", lane_width),
        ("truckLaneBoundsM", "Double2", Gf.Vec2d(lane_offset - lane_width / 2, lane_offset + lane_width / 2)),
        ("workStationRangeM", "Double2", Gf.Vec2d(start, stop)),
        ("reachableGantryCenterStationRangeM", "Double2", Gf.Vec2d(start + center_end_allowance, stop - center_end_allowance)),
        ("gantryEndHardwareAllowanceM", "Double", center_end_allowance), ("fixedGearEnvelopeHeightM", "Double", 4.5),
        ("fixedGearEnvelopeM", "Double", max(in_road, in_box)), ("fixedGearLaneMarginM", "Double", END_MARGIN_M),
        ("fixedGearRoadsideInwardM", "Double", in_road), ("fixedGearStacksideInwardM", "Double", in_box),
        ("stackRowCenters", "Point3dArray", Vt.Vec3dArray(rows)), ("stackRowPitchM", "Double", ROW_PITCH_M),
        ("stackContainerWidthM", "Double", CONTAINER_WIDTH_M), ("stackRowEnvelopeWidthM", "Double", ROW_ENVELOPE_M),
        ("minimumBoxToFixedHardwareClearanceM", "Double", gauge - box_edge - in_box),
        ("minimumPaintToMappedBayClearanceM", "Double", gauge - raw_edge - marker_limit),
    ])
    grid = MeshBatch()
    for _, ring in records:
        grid.polygon(ring, -0.035)
    measurement = grid.write(stage, yard.GetPath().AppendChild("OddBays"), "9A9E99", "obj_bayposition.shp")
    measurement.MakeInvisible()
    set_values(measurement.GetPrim(), [("bayNumbers", "IntArray", Vt.IntArray([bay for bay, _ in records]))])
    for child in ("BayNumbers", "YardCode"):
        source = old.GetChild(child)
        marker = stage.DefinePrim(yard.GetPath().AppendChild(child), "Scope")
        set_values(marker, [("labelCenters", "Point3dArray", attr(source, "labelCenters"))])
    guides = MeshBatch()
    for name, axle in (("Roadside", 0.0), ("Stackside", gauge)):
        strip = MeshBatch()
        strip.slab(rect((start, axle - support_limit, stop, axle + support_limit), point), FITTED_PAD_Z, -0.045)
        strip.write(stage, yard.GetPath().AppendChild(f"{name}WheelSurface"), "53615E")
        for sign in (-1, 1):
            for step in (0.0, PAINT_WIDTH_M + PAINT_GAP_M):
                inside = axle + sign * (tire_width / 2 + TIRE_TO_PAINT_M + step)
                lo, hi = sorted((inside, inside + sign * PAINT_WIDTH_M))
                guides.polygon(rect((start, lo, stop, hi), point), FITTED_PAD_Z + 0.003)
    paint = guides.write(stage, yard.GetPath().AppendChild("RTGTireMarkings"), "C7AA60")
    set_values(paint.GetPrim(), [("wheelWidthM", "Double", tire_width), ("stripeWidthM", "Double", PAINT_WIDTH_M),
                                  ("sameSideStripeGapM", "Double", PAINT_GAP_M)])
    return (start, stop) if start - span[0] + span[1] - stop > 0.02 else None


def write_entry(output, layer_paths, view, eye, target):
    layer = Sdf.Layer.CreateAnonymous(output.name)
    stage = Usd.Stage.Open(layer)
    stage_setup(stage)
    stage.SetDefaultPrim(UsdGeom.Xform.Define(stage, "/World").GetPrim())
    layer.customLayerData = {"cameraSettings": {"boundCamera": str(view), "Perspective": {"position": eye, "target": target}},
                             "surveyScale": {"horizontalGeometry": "IECS source GIS plan in local ENU",
                                             "comparison": "Raw CAD RTG_06, 1C/45, six external ISO container envelopes"}}
    del stage
    layer.subLayerPaths = [Path(relpath(path, output.parent)).as_posix() for path in layer_paths]
    if not layer.Export(str(output)):
        raise OSError(f"Cannot save {output}")


def update_survey_cad(source, target):
    painted = paint_native_cad(source, target.parent)
    # A rebuild may use the existing packaged CAD as its own input. Finish
    # writing a separate crate before replacing the referenced file on disk.
    with NamedTemporaryFile(dir=target.parent, suffix=".usdc", delete=False) as tmp:
        pending = Path(tmp.name)
    try:
        if not painted.GetRootLayer().Export(str(pending)):
            raise OSError(f"Cannot export the painted RTG to {target}")
        pending.replace(target)
    finally:
        pending.unlink(missing_ok=True)
    cached = Sdf.Layer.Find(target.as_posix())
    if cached:
        cached.Reload(True)


def build(output=OUTPUT, source=DEFAULT_GROUND, guides_only=False, cad_source=None):
    output = Path(output).resolve()
    source_entry = output.with_name(DEFAULT_OUTPUT.name)
    if not source_entry.is_file():
        raise FileNotFoundError(f"Build the survey base view at {source_entry} before composing the operational stage.")
    guides = output.with_name("waigaoqiao_survey_guides.usdc")
    equipment = output.with_name("waigaoqiao_survey_guide_views.usdc" if guides_only else "waigaoqiao_survey_rtgs.usdc")
    quay = output.with_name("waigaoqiao_survey_quay.usdc")
    report = build_guides(guides, source)
    stage = Usd.Stage.CreateInMemory()
    edit = Sdf.Layer.CreateAnonymous("waigaoqiao_survey_rtgs.usdc")
    stage.GetRootLayer().subLayerPaths = [edit.identifier, str(guides), str(source_entry)]
    yard = stage.GetPrimAtPath(f"{YARDS}/Yard_{SAMPLE_YARD}")
    if SAMPLE_YARD not in report["accepted"]:
        raise ValueError(report["rejected"][SAMPLE_YARD])
    row = stage.GetPrimAtPath(f"{COMPARISON}/Row_03")
    preview_box = Gf.Vec3d(UsdGeom.XformCache().GetLocalToWorldTransform(row).ExtractTranslation()) + Gf.Vec3d(0, 0, CONTAINER_HEIGHT_M)
    along = Gf.Vec3d(*attr(yard, "yardAxisEastNorth"), 0)
    across = Gf.Vec3d(-along[1], along[0], 0)
    side = 1 if Gf.Dot(attr(yard, "truckLaneCenter") - preview_box, across) > 0 else -1
    target = preview_box + Gf.Vec3d(0, 0, 7.0) - across * side * 2
    eye = target - along * 43 + across * side * 40 + Gf.Vec3d(0, 0, 32)
    layers = [equipment, guides]
    with Usd.EditContext(stage, edit):
        view = camera(stage, "CAD06_Yard1C45", eye, target, 27)
        lock_target = preview_box + Gf.Vec3d(0, 0, 0.52)
        lock_eye = lock_target - along * 6.0 + across * side * 6.7 + Gf.Vec3d(0, 0, 4.5)
        camera(stage, "CAD06_Spreader_Row03", lock_eye, lock_target, 32)
        UsdGeom.Imageable(stage.GetPrimAtPath(f"{GROUND_ROOT}/BayNumberAnnotations/OtherSingleBayLabels")).MakeVisible()
        if not guides_only:
            from waigaoqiao_survey_rtg import DEFAULT_CAD_SOURCE, author_survey_rtgs

            original_cad = Path(cad_source or DEFAULT_CAD_SOURCE).resolve()
            local_cad = output.with_name("waigaoqiao_survey_cad06.usdc")
            update_survey_cad(original_cad, local_cad)
            report["rtgs"] = author_survey_rtgs(stage, numbers=(6,), preview_box=preview_box, source_asset=local_cad)
    del stage
    if not guides_only and not edit.UpdateCompositionAssetDependency(local_cad.as_posix(), f"./{local_cad.name}"):
        raise ValueError("Cannot relocate the CAD dependency to the operational stage directory")
    if not edit.Export(str(equipment)):
        raise OSError(f"Cannot export {equipment}")
    if not guides_only:
        from waigaoqiao_survey_quay import FLEET_OVERLAYS, build_quay_layer

        report["quay"] = build_quay_layer(quay)
        layers.extend((FACILITIES_LAYER, *FLEET_OVERLAYS, quay))
    layers.append(source_entry)
    write_entry(output, layers, view, eye, target)
    return report


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--ground", type=Path, default=DEFAULT_GROUND)
    parser.add_argument("--guides-only", action="store_true")
    parser.add_argument("--cad-source", type=Path, help="Override the original Y-up CAD assembly in millimetres.")
    args = parser.parse_args()
    print(build(args.output, args.ground, args.guides_only, args.cad_source))
