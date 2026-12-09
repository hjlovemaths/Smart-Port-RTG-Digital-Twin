"""Build the standalone, metre-scale Waigaoqiao GIS comparison for Kit.

Run with the project's Kit Python environment. The entry and companion layer
are self-contained and can be moved together to another directory.
"""

from argparse import ArgumentParser
from collections import defaultdict
import json
from math import atan2, degrees, hypot
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, Vt

from build_waigaoqiao_ground import (
    GROUND_ROOT, LANE_MARKING_PATHS, MAP_ROOT, ORIGIN, PROJECT_ROOT, MeshBatch, attribute, build_arrows,
    build_markings_and_rails, clean_ring, east_north, lane_paint, projected, rgb, strip,
)
from build_waigaoqiao_stacks import MODEL_LIBRARY, PAINTS, SHIP, mesh_prototype
from waigaoqiao_iecs import LocalENU, geojson_features, shapefile_features
from waigaoqiao_pavement_font import lettering, text_width
from waigaoqiao_survey_spreader import CONTAINER_LENGTH, SIGNS, add_top_corner_castings
from waigaoqiao_white_edges import MovedDividerRuns


DEFAULT_OUTPUT = PROJECT_ROOT / "outputs" / "waigaoqiao" / "waigaoqiao_survey_scale.usda"
DEFAULT_GROUND = PROJECT_ROOT / "omniverse" / "scenes" / "waigaoqiao_ground.usdc"
OUTLINE_Z = 0.072
SAMPLE_YARD, SAMPLE_BAY = "1C", 45
CONTAINER_LENGTH_M, CONTAINER_WIDTH_M, CONTAINER_HEIGHT_M = 6.058, 2.438, 2.591
ROW_GAP_M, ROW_COUNT = 0.20, 6
COMPARISON = "/World/SurveyScaleComparison_1C45"
VIEWS = "/World/SurveyScaleViews"
CONTEXT_PRIMS = ("Landside", "Roads", "Approaches", "MainlineQuay", "Water")
REFERENCE_LAYERS = (
    ("road_vector", "RoadVectors", "rvid", False),
    ("lane_vector", "LaneVectors", "lvid", False),
    ("lane_divider", "AllLaneDividers", "ldid", False),
    ("road_jnetwork", "JunctionNetwork", "rvid", False),
    ("obj_road_connection", "RoadConnections", "id", False),
    ("obj_pillar", "Pillars", "id", True),
    ("obj_platform", "Platforms", "id", True),
    ("obj_poles", "Poles", "id", True),
)


def copy_context(stage, ground_path):
    source = Sdf.Layer.FindOrOpen(str(ground_path))
    if source is None:
        raise FileNotFoundError(f"Cannot open the formal road layer: {ground_path}")
    root = UsdGeom.Xform.Define(stage, GROUND_ROOT).GetPrim()
    attribute(root, "originLongitude", Sdf.ValueTypeNames.Double, ORIGIN[0])
    attribute(root, "originLatitude", Sdf.ValueTypeNames.Double, ORIGIN[1])
    attribute(root, "coordinateSystem", Sdf.ValueTypeNames.String, "WGS84 local ENU, horizontal positions in metres")
    attribute(root, "modeledSurfaces", Sdf.ValueTypeNames.String,
              "Land boundary, bridge and quay profiles and relative heights are modeled from a two-dimensional source.")
    for child in CONTEXT_PRIMS:
        path = Sdf.Path(f"{GROUND_ROOT}/{child}")
        Sdf.CreatePrimInLayer(stage.GetRootLayer(), path.GetParentPath())
        if not Sdf.CopySpec(source, path, stage.GetRootLayer(), path):
            raise ValueError(f"The formal ground layer lacks {path}")

    convert = LocalENU(*ORIGIN)
    dividers = list(projected(shapefile_features(MAP_ROOT / "lane_divider.shp"), convert))
    marking_count = build_markings_and_rails(stage, dividers, MovedDividerRuns({}, ()))
    stage.RemovePrim(f"{GROUND_ROOT}/InferredMainlineRails")
    build_arrows(stage, paint=lane_paint(stage, LANE_MARKING_PATHS))
    return marking_count


def road_reference_layers(stage, convert):
    root = UsdGeom.Xform.Define(stage, f"{GROUND_ROOT}/SourceReferences")
    root.MakeInvisible()
    totals = {}
    for name, label, id_key, close_path in REFERENCE_LAYERS:
        source = MAP_ROOT / (name + ".shp")
        vertices, counts, face_ids, feature_ids, metadata = [], [], [], [], []
        for index, (properties, parts) in enumerate(projected(shapefile_features(source), convert)):
            feature_ids.append(properties.get(id_key) or str(index + 1))
            metadata.append(json.dumps(properties, ensure_ascii=False, separators=(",", ":")))
            for part in parts:
                if len(part) < 2:
                    continue
                if close_path and part[0] != part[-1]:
                    part = [*part, part[0]]
                vertices.extend((x, y, OUTLINE_Z + 0.015) for x, y in part)
                counts.append(len(part))
                face_ids.append(index)
        path = root.GetPath().AppendChild(label)
        curves = UsdGeom.BasisCurves.Define(stage, path)
        curves.CreateTypeAttr(UsdGeom.Tokens.linear)
        curves.CreateCurveVertexCountsAttr(Vt.IntArray(counts))
        curves.CreatePointsAttr(Vt.Vec3fArray(vertices))
        curves.CreateWidthsAttr([0.065])
        curves.SetWidthsInterpolation(UsdGeom.Tokens.constant)
        curves.CreateDisplayColorAttr([rgb("A8BEC1")])
        prim = curves.GetPrim()
        attribute(prim, "sourceLayer", Sdf.ValueTypeNames.String, source.name)
        attribute(prim, "sourceIds", Sdf.ValueTypeNames.StringArray, Vt.StringArray(feature_ids))
        attribute(prim, "sourcePropertiesJson", Sdf.ValueTypeNames.StringArray, Vt.StringArray(metadata))
        UsdGeom.PrimvarsAPI(prim).CreatePrimvar("iecs:sourceIndex", Sdf.ValueTypeNames.IntArray,
                                              UsdGeom.Tokens.uniform).Set(Vt.IntArray(face_ids))
        totals[name] = len(feature_ids)
    return totals


def measured_bays(stage, convert):
    source = MAP_ROOT / "obj_bayposition.shp"
    outlines = UsdGeom.Xform.Define(stage, f"{GROUND_ROOT}/MappedBayOutlines")
    double = UsdGeom.Xform.Define(stage, outlines.GetPath().AppendChild("DoubleBayReferences"))
    double.MakeInvisible()
    reference = UsdGeom.Xform.Define(stage, outlines.GetPath().AppendChild("SourcePolygons"))
    reference.MakeInvisible()
    attribute(outlines.GetPrim(), "geometryBasis", Sdf.ValueTypeNames.String,
              "Measured IECS plan footprints, not surveyed paint or engineered yard slots.")
    batches = defaultdict(MeshBatch)
    polygons = defaultdict(MeshBatch)
    numbers = defaultdict(list)
    singles_by_yard = defaultdict(dict)
    for props, parts in projected(shapefile_features(source), convert):
        area, bay = props["area"], int(props["bayno"])
        rings = [clean_ring(p) for p in parts]
        odd = bay % 2
        if odd:
            singles_by_yard[area][bay] = (props, rings[0])
        highlight = area == SAMPLE_YARD and bay == SAMPLE_BAY
        key = area, odd, highlight
        thickness = 0.085 if highlight else 0.041
        edges = [strip(a, b, thickness) for ring in rings for a, b in zip(ring, ring[1:] + ring[:1])]
        batches[key].feature(props["id"], edges, OUTLINE_Z)
        polygons[area, odd].feature(props["id"], rings, OUTLINE_Z - 0.002)
        numbers[key].append(bay)

    for (area, odd, highlight), batch in batches.items():
        category = "SingleBays" if odd else "DoubleBayReferences"
        name = f"Yard_{area}_Bay_{SAMPLE_BAY:03d}" if highlight else f"Yard_{area}"
        mesh = batch.write(stage, f"{outlines.GetPath()}/{category}/{name}",
                           "E2BE78" if highlight else "889D9E", source.name)
        attribute(mesh.GetPrim(), "bayNumbers", Sdf.ValueTypeNames.IntArray, Vt.IntArray(numbers[area, odd, highlight]))
    for (area, odd), batch in polygons.items():
        category = "Single" if odd else "Double"
        batch.write(stage, f"{reference.GetPath()}/Yard_{area}/{category}", "889D9E", source.name)
    return singles_by_yard, sum(len(value) for (_, odd, _), value in numbers.items() if odd), sum(
        len(value) for (_, odd, _), value in numbers.items() if not odd
    )


def center(points):
    return tuple(sum(axis) / len(points) for axis in zip(*points))


def bay_axis(yard):
    first, last = (center(yard[number][1]) for number in (min(yard), max(yard)))
    dx, dy = last[0] - first[0], last[1] - first[1]
    norm = hypot(dx, dy)
    return dx / norm, dy / norm


def text_faces(text, height, point, along, side):
    cross = -along[1], along[0]
    return [[tuple(a + side * (b * x + c * y) for a, b, c in zip(point, along, cross)) for x, y in face]
            for face in lettering(text, height)]


def bay_annotations(stage, bay_groups, convert):
    reference = UsdGeom.Xform.Define(stage, f"{GROUND_ROOT}/BayNumberAnnotations")
    other = UsdGeom.Xform.Define(stage, reference.GetPath().AppendChild("OtherSingleBayLabels"))
    other.MakeInvisible()
    attribute(reference.GetPrim(), "geometryBasis", Sdf.ValueTypeNames.String,
              "Projected bay-number annotations for source identification, not mapped pavement paint.")
    lanes = {fields["lvid"]: fields for fields, _ in shapefile_features(MAP_ROOT / "lane_vector.shp")}
    dividers = {fields["ldid"]: (float(fields["swidth"] or "15") / 100, parts)
                for fields, parts in projected(shapefile_features(MAP_ROOT / "lane_divider.shp"), convert)
                if fields["logical"] == "1"}
    road_types = {fields["rvid"]: fields["rfc"] for fields, _ in geojson_features(MAP_ROOT / "webapp" / "tb_road_belt.geojson")}
    omitted = []
    visible = 0
    for area, records in bay_groups.items():
        along = bay_axis(records)
        batch = MeshBatch()
        numbers, positions, gaps = [], [], []
        for bay, (properties, ring) in sorted(records.items()):
            lane = lanes.get(properties['lvid'])
            if lane and lane['dummy'] == '2' and lane['lv_fc'] == '3' and road_types.get(lane['rvid']) == '3':
                placement = annotation_position(properties, ring, along, lane, dividers, convert)
            else:
                placement = None
            if placement is None:
                omitted.append(f"{area}/{bay:02d}")
                continue
            visible += 1
            annotation_center, direction, gap_to_center, clear_gap = placement
            size = min(0.41, clear_gap * 0.59)
            if (area, bay) == (SAMPLE_YARD, SAMPLE_BAY):
                sample_annotation(stage, reference.GetPath(), properties, along, annotation_center, direction, size, gap_to_center)
                continue
            text = f"{bay:02d}"
            batch.feature(properties["id"], text_faces(text, size, annotation_center, along, -direction), OUTLINE_Z + 0.005)
            numbers.append(bay)
            positions.append(Gf.Vec3d(*annotation_center, OUTLINE_Z + 0.005))
            gaps.append(clear_gap)
        if numbers:
            mesh = batch.write(stage, f"{other.GetPath()}/Yard_{area}", "DADDCF", "obj_bayposition.shp")
            prim = mesh.GetPrim()
            attribute(prim, "bayNumbers", Sdf.ValueTypeNames.IntArray, Vt.IntArray(numbers))
            attribute(prim, "annotationCenters", Sdf.ValueTypeNames.Point3dArray, Vt.Vec3dArray(positions))
            attribute(prim, "gapsToPaintM", Sdf.ValueTypeNames.DoubleArray, Vt.DoubleArray(gaps))
    attribute(reference.GetPrim(), "baysWithoutSuitableMarkingGap", Sdf.ValueTypeNames.StringArray, Vt.StringArray(omitted))
    if not stage.GetPrimAtPath(reference.GetPath().AppendChild("Yard_1C_Bay_045_Number")):
        raise ValueError("The source markings do not bound a suitable annotation location at 1C/45")
    return visible


def annotation_position(properties, ring, along, lane, dividers, convert):
    normal = -along[1], along[0]
    midpoint = center(ring)

    def station(point):
        return sum((a - b) * c for a, b, c in zip(point, midpoint, along))

    def lateral(point):
        return sum((a - b) * c for a, b, c in zip(point, midpoint, normal))

    def intersections(parts):
        return [lateral(a) + (lateral(b) - lateral(a)) * -station(a) / (station(b) - station(a))
                for part in parts for a, b in zip(part, part[1:])
                if station(a) != station(b) and min(station(a), station(b)) <= 0 <= max(station(a), station(b))]

    if not properties["projpt"]:
        return None
    direction = 1 if lateral(convert(tuple(map(float, properties["projpt"].split())))) > 0 else -1
    bay_side = max(direction * c for c in intersections([ring + ring[:1]]))
    painted = []
    for source_id in (lane['lldid'], lane['rldid']):
        if source_id in dividers:
            width, parts = dividers[source_id]
            painted.extend((direction * crossing, width) for crossing in intersections(parts)
                           if direction * crossing > bay_side)
    if not painted:
        return None
    road_center, width = min(painted)
    road_edge = road_center - width / 2
    clear_gap = road_edge - bay_side
    if not 0.22 <= clear_gap <= 2.0:
        return None
    across = direction * (road_edge + bay_side) / 2
    annotation_center = tuple(p + d * across for p, d in zip(midpoint, normal))
    return annotation_center, direction, road_center - bay_side, clear_gap


def sample_annotation(stage, path, properties, along, annotation_center, direction, size, gap_to_center):
    normal = -along[1], along[0]
    number = int(properties["bayno"])
    text = f"{number:02d}"
    name = f"Yard_{properties['area']}_Bay_{number:03d}"
    half_width, half_height = (text_width(text, size) + 0.104) / 2, (size + 0.090) / 2
    panel = [tuple(a + b * x + c * y for a, b, c in zip(annotation_center, along, normal))
             for x, y in ((-half_width, -half_height), (half_width, -half_height),
                          (half_width, half_height), (-half_width, half_height))]
    plate = MeshBatch()
    plate.feature(properties["id"], [panel], OUTLINE_Z + 0.004)
    plate.write(stage, f"{path}/{name}_Panel", "425555", "obj_bayposition.shp")
    marker = MeshBatch()
    marker.feature(properties["id"], text_faces(text, size, annotation_center, along, -direction), OUTLINE_Z + 0.010)
    label = marker.write(stage, f"{path}/{name}_Number", "F4E3BB", "obj_bayposition.shp").GetPrim()
    attribute(label, "labelText", Sdf.ValueTypeNames.String, text)
    attribute(label, "annotationCenter", Sdf.ValueTypeNames.Point3d, Gf.Vec3d(*annotation_center, OUTLINE_Z + 0.010))
    attribute(label, "mappedGapToLaneMarkingCenterM", Sdf.ValueTypeNames.Double, gap_to_center)


def split_face(face, axis, sign, edge):
    inner, outer = [], []
    previous = face[-1]
    previous_distance = previous[axis] * sign - edge
    for point in face:
        distance = point[axis] * sign - edge
        if (previous_distance >= 0) != (distance >= 0):
            fraction = previous_distance / (previous_distance - distance)
            crossing = previous + (point - previous) * fraction
            inner.append(crossing)
            outer.append(crossing)
        (inner if distance >= 0 else outer).append(point)
        previous, previous_distance = point, distance
    return inner, outer


def remove_casting_volume(face, planes):
    if any(max(point[axis] * sign for point in face) < edge for axis, sign, edge in planes):
        return [face]
    outside = []
    for axis, sign, edge in planes:
        face, piece = split_face(face, axis, sign, edge)
        if len(piece) >= 3:
            outside.append(piece)
        if len(face) < 3:
            break
    return outside


def install_container_castings(stage, prototype, mesh, feet, top_z):
    """Trim the donor shell where the open full-size ISO castings replace it."""
    corners = [((2, 1, top_z - 0.118), (0, sx, CONTAINER_WIDTH_M / 2 - 0.162),
                (1, sy, CONTAINER_LENGTH[feet] / 2 - 0.178)) for sx, sy in SIGNS]
    points = mesh.GetPointsAttr().Get()
    counts = mesh.GetFaceVertexCountsAttr().Get()
    indices = mesh.GetFaceVertexIndicesAttr().Get()
    colors = mesh.GetDisplayColorAttr().Get()
    new_points, new_counts, new_indices, new_colors = [], [], [], []
    start = 0
    for count, color in zip(counts, colors):
        pieces = [[points[i] for i in indices[start:start + count]]]
        start += count
        for planes in corners:
            pieces = [outside for face in pieces for outside in remove_casting_volume(face, planes)]
        for piece in pieces:
            new_indices.extend(range(len(new_points), len(new_points) + len(piece)))
            new_points.extend(piece)
            new_counts.append(len(piece))
            new_colors.append(color)
    mesh.GetPointsAttr().Set(Vt.Vec3fArray(new_points))
    mesh.GetExtentAttr().Set(UsdGeom.PointBased.ComputeExtent(mesh.GetPointsAttr().Get()))
    mesh.GetFaceVertexCountsAttr().Set(Vt.IntArray(new_counts))
    mesh.GetFaceVertexIndicesAttr().Set(Vt.IntArray(new_indices))
    mesh.GetDisplayColorAttr().Set(Vt.Vec3fArray(new_colors))
    return add_top_corner_castings(stage, prototype, feet, top_z)


def full_size_container(stage, prototype, feet):
    library = Usd.Stage.Open(str(MODEL_LIBRARY))
    if not library:
        raise FileNotFoundError(f"The project's container models were not found in {MODEL_LIBRARY}")
    model = library.GetPrimAtPath(f"{SHIP}/YardContainerPrototypes/C{feet}_{PAINTS[0]}")
    body_path = prototype.GetPath().AppendChild("Model")
    mesh_prototype(stage, model, str(body_path), feet)
    mesh = UsdGeom.Mesh.Get(stage, body_path)
    points = mesh.GetPointsAttr().Get()
    low, high = (tuple(op(axis) for axis in zip(*points)) for op in (min, max))
    xmid, ymid = ((low[i] + high[i]) / 2 for i in (0, 1))
    scale = tuple(target / (b - a) for a, b, target in zip(low, high, (CONTAINER_WIDTH_M, CONTAINER_LENGTH[feet],
                                                                     CONTAINER_HEIGHT_M)))
    scaled = Vt.Vec3fArray([((x - xmid) * scale[0], (y - ymid) * scale[1], (z - low[2]) * scale[2]) for x, y, z in points])
    mesh.GetPointsAttr().Set(scaled)
    install_container_castings(stage, prototype, mesh, feet, CONTAINER_HEIGHT_M)


def build_sample(stage, yards, convert):
    properties, ring = yards[SAMPLE_BAY]
    centroid = center(ring)
    along = bay_axis(yards)
    cross = (-along[1], along[0])
    lane = convert(tuple(map(float, properties["projpt"].split())))
    side = 1 if sum((a - b) * c for a, b, c in zip(lane, centroid, cross)) > 0 else -1
    row_pitch = CONTAINER_WIDTH_M + ROW_GAP_M
    prototypes = UsdGeom.Xform.Define(stage, "/World/SurveyScalePrototypes")
    prototypes.MakeInvisible()
    prototype = UsdGeom.Xform.Define(stage, prototypes.GetPath().AppendChild("TwentyFootContainer"))
    full_size_container(stage, prototype, 20)

    sample = UsdGeom.Xform.Define(stage, COMPARISON)
    root = sample.GetPrim()
    attribute(root, "sourceArea", Sdf.ValueTypeNames.String, SAMPLE_YARD)
    attribute(root, "sourceBayNumber", Sdf.ValueTypeNames.Int, SAMPLE_BAY)
    attribute(root, "sourceBayId", Sdf.ValueTypeNames.String, properties["id"])
    length, width = (max(sum(b * c for b, c in zip(point, orientation)) for point in ring)
                     - min(sum(b * c for b, c in zip(point, orientation)) for point in ring)
                     for orientation in (along, cross))
    attribute(root, "mappedBayLengthWidthM", Sdf.ValueTypeNames.Double2, Gf.Vec2d(length, width))
    attribute(root, "rowGapM", Sdf.ValueTypeNames.Double, ROW_GAP_M)
    attribute(root, "rowPitchM", Sdf.ValueTypeNames.Double, row_pitch)
    attribute(root, "totalRowEnvelopeWidthM", Sdf.ValueTypeNames.Double, ROW_COUNT * CONTAINER_WIDTH_M + (ROW_COUNT - 1) * ROW_GAP_M)
    attribute(root, "boxLengthWidthHeightM", Sdf.ValueTypeNames.Double3,
              Gf.Vec3d(CONTAINER_LENGTH_M, CONTAINER_WIDTH_M, CONTAINER_HEIGHT_M))
    attribute(root, "geometryBasis", Sdf.ValueTypeNames.String,
              "Illustrative six-box test, not live inventory. Uses the rescaled project container mesh.")
    heading = degrees(atan2(-along[0], along[1]))
    for row in range(ROW_COUNT):
        offset = -side * (row - (ROW_COUNT - 1) / 2) * row_pitch
        x, y = (a + b * offset for a, b in zip(centroid, cross))
        path = sample.GetPath().AppendChild(f"Row_{row + 1:02d}")
        placed = UsdGeom.Xform.Define(stage, path)
        placed.GetPrim().GetReferences().AddInternalReference(prototype.GetPath())
        placed.GetPrim().SetInstanceable(True)
        placed.AddTranslateOp(UsdGeom.XformOp.PrecisionDouble).Set(Gf.Vec3d(x, y, -0.035))
        placed.AddRotateZOp(UsdGeom.XformOp.PrecisionDouble).Set(heading)
        attribute(placed.GetPrim(), "rowNumber", Sdf.ValueTypeNames.Int, row + 1)
    return Gf.Vec3d(*centroid, 0), Gf.Vec3d(*along, 0), Gf.Vec3d(*cross, 0), side


def camera(stage, name, eye, target, focal):
    model = UsdGeom.Camera.Define(stage, f"{VIEWS}/{name}")
    model.MakeMatrixXform().Set(Gf.Matrix4d(1).SetLookAt(eye, target, Gf.Vec3d(0, 0, 1)).GetInverse())
    model.CreateClippingRangeAttr(Gf.Vec2f(0.1, 10000))
    model.CreateFocalLengthAttr(focal)
    return model.GetPath()


def scene_views(stage, point, along, cross, side):
    UsdLux.DomeLight.Define(stage, "/World/SurveyScaleDaylight").CreateIntensityAttr(440)
    sun = UsdLux.DistantLight.Define(stage, "/World/SurveyScaleSun")
    sun.CreateIntensityAttr(2500)
    sun.CreateAngleAttr(1.5)
    sun.AddRotateXYZOp().Set(Gf.Vec3f(36, -20, 22))
    overview_eye = Gf.Vec3d(*east_north((-470, -1070)), 1510)
    overview_target = Gf.Vec3d(*east_north((-98, -10)), 0)
    camera(stage, "Overview", overview_eye, overview_target, 32)
    eye = point + along * -12 + cross * (side * 21) + Gf.Vec3d(0, 0, 26)
    target = point + Gf.Vec3d(0, 0, 0.7)
    return camera(stage, "Yard1C45", eye, target, 35), eye, target


def stage_setup(stage):
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)


def build(output=DEFAULT_OUTPUT, ground_path=DEFAULT_GROUND):
    output = Path(output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    context_output = output.with_name("waigaoqiao_survey_context.usdc")
    stage = Usd.Stage.CreateInMemory()
    stage_setup(stage)
    stage.SetDefaultPrim(UsdGeom.Xform.Define(stage, "/World").GetPrim())
    marking_count = copy_context(stage, ground_path)
    project = LocalENU(*ORIGIN)
    references = road_reference_layers(stage, project)
    yards, singles, doubles = measured_bays(stage, project)
    annotations = bay_annotations(stage, yards, project)
    view = scene_views(stage, *build_sample(stage, yards[SAMPLE_YARD], project))
    if not stage.GetRootLayer().Export(str(context_output)):
        raise OSError(f"Cannot save {context_output}")

    entry_layer = Sdf.Layer.CreateAnonymous("waigaoqiao_survey_scale.usda")
    entry = Usd.Stage.Open(entry_layer)
    stage_setup(entry)
    entry.SetDefaultPrim(UsdGeom.Xform.Define(entry, "/World").GetPrim())
    entry_layer.customLayerData = {
        "cameraSettings": {"boundCamera": str(view[0]), "Perspective": {"position": view[1], "target": view[2]}},
        "surveyScale": {"horizontalGeometry": "Source GIS plan in local ENU", "operationalSimulation": False,
                        "comparison": "1C/45, six standard external shells in one tier"},
    }
    del entry
    entry_layer.subLayerPaths = [f"./{context_output.name}"]
    if not entry_layer.Export(str(output)):
        raise OSError(f"Cannot save {output}")
    return {"entry": str(output), "companion": str(context_output), "single_bays": singles, "double_bays": doubles,
            "physical_markings": marking_count, "references": references, "comparison_boxes": ROW_COUNT,
            "suitable_projected_annotations": annotations}


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--ground", type=Path, default=DEFAULT_GROUND)
    options = parser.parse_args()
    print(build(options.output, options.ground))
