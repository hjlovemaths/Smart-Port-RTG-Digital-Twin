"""Place the unscaled Waigaoqiao CAD RTG in the separate survey-scale stage."""

from dataclasses import dataclass
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom, Vt

from build_rtg06_cad import (
    LIDAR, NUMBER, SPREADER_CAMERAS, TROLLEY_CAMERAS, TROLLEY_LIDARS, cad_triangles, trolley_support,
)
from build_waigaoqiao_ground import MAP_ROOT, ORIGIN
from build_waigaoqiao_kit import midpoint, translation, world_vertices
from waigaoqiao_iecs import LocalENU, shapefile_features


ROOT = Sdf.Path("/World/SurveyScaleRTGs")
PROJECT = Path(__file__).resolve().parents[2]
DEFAULT_CAD_SOURCE = PROJECT / "omniverse" / "assets" / "rtg" / "Waigaoqiao_RTG_CAD_mm.usdc"
YARD_ROOT = "/World/WaigaoqiaoGround/FittedBays"
STAGE_DEFAULT = Usd.TimeCode.Default()
MM_TO_M = 0.001
PREVIEW_GAP_M = 0.25
PLACEMENT_TOLERANCE_M = 0.002
TREAD_FLOOR_TOLERANCE_MM = 0.12
CONFIGURATION = "tn__aaa0ab9"
EXCLUDED = ("普通重箱区标线", "集装箱大卡车", "外四轮胎吊吊具")
CAD_LOCK_HEIGHT_MM = 9898.0
SAMPLE_RTG = 6
SAMPLE_YARD = "1C"
SAMPLE_BAY = 45


@dataclass(frozen=True)
class Guide:
    road: Gf.Vec3d
    stack: Gf.Vec3d
    target: Gf.Vec3d
    pickup: Gf.Vec3d

    @property
    def across(self):
        return (self.stack - self.road).GetNormalized()

    @property
    def along(self):
        return Gf.Vec3d(-self.across[1], self.across[0], 0)


def metadata(prim, name, kind, value):
    prim.CreateAttribute(f"smartPort:{name}", kind).Set(value)


def bay_position(yard, area, bay):
    grid = UsdGeom.Mesh(yard.GetChild("OddBays"))
    numbers = list(grid.GetPrim().GetAttribute("iecs:bayNumbers").Get())
    if bay in numbers:
        face = numbers.index(bay)
        counts = grid.GetFaceVertexCountsAttr().Get()
        start = sum(counts[:face])
        vertices = grid.GetPointsAttr().Get()
        indices = grid.GetFaceVertexIndicesAttr().Get()[start:start + counts[face]]
        to_world = UsdGeom.Xformable(grid).ComputeLocalToWorldTransform(STAGE_DEFAULT)
        return midpoint([to_world.Transform(Gf.Vec3d(vertices[i])) for i in indices])
    # The operational ground only draws the odd-bay surfaces. A 40-foot
    # comparison still uses the measured even-bay polygon's own station.
    if bay % 2 == 0:
        convert = LocalENU(*ORIGIN)
        for fields, rings in shapefile_features(MAP_ROOT / "obj_bayposition.shp"):
            if fields["area"] != area or int(fields["bayno"]) != bay:
                continue
            ring = rings[0][:-1] if rings[0][0] == rings[0][-1] else rings[0]
            return midpoint([Gf.Vec3d(*convert(node), 0) for node in ring])
    raise ValueError(f"Survey yard {area} does not have a measured station {bay}")


def guide_at_bay(stage, yard_root, area, bay, preview_box):
    yard = stage.GetPrimAtPath(f"{yard_root}/Yard_{area}")
    tracks = yard.GetAttribute("iecs:wheelTrackCenters").Get() or ()
    rows = yard.GetAttribute("iecs:stackRowCenters").Get() or ()
    lane = yard.GetAttribute("iecs:truckLaneCenter").Get()
    if len(tracks) != 2 or len(rows) != 6 or lane is None:
        raise ValueError(f"Survey yard {area} needs two wheel guides, six rows, and a real truck lane")
    road, stack = sorted(tracks, key=lambda point: (point - lane).GetLength())
    if abs(road[2] - stack[2]) > PLACEMENT_TOLERANCE_M:
        raise ValueError(f"Survey yard {area}'s two wheel guides must have the same pavement height")
    across = (stack - road).GetNormalized()
    along = Gf.Vec3d(-across[1], across[0], 0)
    target = (road + stack) / 2
    center = bay_position(yard, area, bay)
    target += along * Gf.Dot(center - target, along)
    if preview_box is None:
        height = yard.GetAttribute("iecs:stackContainerHeightM").Get() or 2.591
        box = rows[2] + Gf.Vec3d(0, 0, height)
        box += along * Gf.Dot(target - box, along)
    else:
        box = Gf.Vec3d(preview_box)
        if abs(Gf.Dot(box - target, along)) > PLACEMENT_TOLERANCE_M:
            raise ValueError(f"The selected box is not centered at {area}/{bay:02d}")
    return Guide(road, stack, target, box + Gf.Vec3d(0, 0, PREVIEW_GAP_M))


def native_source(cad_source):
    source = Usd.Stage.Open(Path(cad_source).resolve().as_posix())
    if source is None or UsdGeom.GetStageUpAxis(source) != UsdGeom.Tokens.y or UsdGeom.GetStageMetersPerUnit(source) != MM_TO_M:
        raise ValueError("Expected the original Waigaoqiao CAD assembly, Y-up and in millimetres")
    root = source.GetDefaultPrim()
    config = root.GetChild(root.GetName()).GetChild(CONFIGURATION)
    if not config:
        raise ValueError("The original CAD RTG configuration is missing")
    return source, root, config


def native_treads(config):
    """Measure the eight contact patches of the original four dual-tire bogies."""
    cache = UsdGeom.XformCache(STAGE_DEFAULT)
    wheels = [part for part in config.GetChildren() if part.GetDisplayName().startswith("大车行走")]
    if len(wheels) != 4:
        raise ValueError("Expected four running assemblies in the original CAD crane")
    groups = [[vertex for mesh in Usd.PrimRange(part, Usd.TraverseInstanceProxies())
               if mesh.IsA(UsdGeom.Mesh) for vertex in world_vertices(cache, mesh)] for part in wheels]
    floor = min(point[1] for group in groups for point in group)
    treads = []
    for group in groups:
        low = sorted((pt for pt in group if pt[1] < floor + TREAD_FLOOR_TOLERANCE_MM), key=lambda pt: pt[0])
        split = max(range(1, len(low)), key=lambda i: low[i][0] - low[i - 1][0])
        if low[split][0] - low[split - 1][0] < 500:
            raise ValueError("Could not separate the two original tires in a CAD bogie")
        for patch in (low[:split], low[split:]):
            x, _, z = zip(*patch)
            center = Gf.Vec3d((min(x) + max(x)) / 2, floor, (min(z) + max(z)) / 2)
            treads.append((center, (min(x), max(x)), (min(z), max(z))))
    return treads


def native_to_site(guide, cad_origin):
    """Convert raw CAD X/Y/Z travel/height/span to site ENU with no shape change."""
    basis = Gf.Matrix4d(
        *(guide.along * MM_TO_M), 0,
        0, 0, MM_TO_M, 0,
        *(guide.across * MM_TO_M), 0,
        0, 0, 0, 1,
    )
    return translation(-cad_origin) * basis * translation(guide.target)


def sensor_mount(name):
    if match := NUMBER.fullmatch(name):
        number = int(match[1])
        host = "SurveyTrolley" if number in TROLLEY_CAMERAS else "SurveySpreader" if number in SPREADER_CAMERAS else "CADAssembly"
        return f"C{number}", host
    if match := LIDAR.fullmatch(name):
        number = int(match[1])
        host = "SurveyTrolley" if number in TROLLEY_LIDARS else "SurveySpreader" if 6 <= number <= 11 else "CADAssembly"
        return f"L{number}", host
    return None, None


def mount_original(stage, rig, source_root, raw_config, source_asset, matrix, guide):
    pickup_origin = matrix.Transform(Gf.Vec3d(9750, CAD_LOCK_HEIGHT_MM, 1235))
    trolley_shift = guide.across * Gf.Dot(guide.pickup - pickup_origin, guide.across)
    for host, pose in (("CADAssembly", matrix), ("SurveyTrolley", matrix * translation(trolley_shift))):
        mounted = UsdGeom.Xform.Define(stage, rig.GetPath().AppendChild(host))
        mounted.GetPrim().GetReferences().SetReferences([Sdf.Reference(Path(source_asset).as_posix(), source_root.GetPath())])
        mounted.MakeMatrixXform().Set(pose)
        config_path = raw_config.GetPath().ReplacePrefix(source_root.GetPath(), mounted.GetPath())
        for source_part in raw_config.GetChildren():
            name = source_part.GetDisplayName()
            sensor_id, owner = sensor_mount(name)
            if owner is None:
                owner = "SurveyTrolley" if name.startswith("小车架") else "CADAssembly"
            part = stage.GetPrimAtPath(config_path.AppendChild(source_part.GetName()))
            if name.startswith(EXCLUDED) or owner != host:
                part.SetActive(False)
            elif sensor_id:
                metadata(part, "sensorId", Sdf.ValueTypeNames.String, sensor_id)
                metadata(part, "mountHost", Sdf.ValueTypeNames.Token, host)
    return trolley_shift


def draw_ropes(stage, rig, config, matrix, shift, spreader):
    lower = spreader.GetAttribute("smartPort:sheaveTangentPointsWorld").Get()
    if lower is None or len(lower) != 8:
        raise ValueError("The CAD spreader must provide eight world points at its four sheave tangents")
    source_trolley = next(part for part in config.GetChildren() if part.GetDisplayName().startswith("小车架"))
    deck = list(cad_triangles(source_trolley, UsdGeom.XformCache(STAGE_DEFAULT)))
    inverse = matrix.GetInverse()
    curves = UsdGeom.BasisCurves.Define(stage, rig.GetPath().AppendChild("SurveyHoistRopes"))
    points = []
    for destination in lower:
        anchor = inverse.Transform(destination - shift)
        upper = matrix.Transform(trolley_support(deck, anchor)) + shift
        points.extend((upper, destination))
    curves.CreateTypeAttr(UsdGeom.Tokens.linear)
    curves.CreateCurveVertexCountsAttr([2] * len(lower))
    curves.CreatePointsAttr(Vt.Vec3fArray([Gf.Vec3f(p) for p in points]))
    curves.CreateWidthsAttr([0.034])
    curves.SetWidthsInterpolation(UsdGeom.Tokens.constant)
    curves.CreateDisplayColorAttr([(0.11, 0.12, 0.13)])


def author_survey_rtgs(stage, numbers=(SAMPLE_RTG,), preview_box=None, yard_root=YARD_ROOT,
                       source_asset=DEFAULT_CAD_SOURCE, include_spreader=True, feet=20, bay_number=SAMPLE_BAY,
                       area=SAMPLE_YARD):
    """Mount the original CAD06 portal at the measured sample station and row."""
    if tuple(numbers) != (SAMPLE_RTG,):
        raise ValueError("Only RTG_06 has a native unscaled CAD assembly in this scene")
    source, source_root, config = native_source(source_asset)
    guide = guide_at_bay(stage, yard_root, area, bay_number, preview_box)
    treads = native_treads(config)
    centers = [center for center, _, _ in treads]
    gauge = (max(center[2] for center in centers) - min(center[2] for center in centers)) * MM_TO_M
    mapped_gauge = (guide.stack - guide.road).GetLength()
    if abs(mapped_gauge - gauge) > PLACEMENT_TOLERANCE_M:
        raise ValueError(f"Original CAD RTG wheel gauge is {gauge:.3f} m, but {area} wheel guides are {mapped_gauge:.3f} m")

    rig = UsdGeom.Xform.Define(stage, ROOT.AppendChild("RTG_06")).GetPrim()
    matrix = native_to_site(guide, midpoint(centers))
    shift = mount_original(stage, rig, source_root, config, source_asset, matrix, guide)
    contacts = [matrix.Transform(center) for center in centers]
    error = max(min(abs(Gf.Dot(point - axis, guide.across)) for axis in (guide.road, guide.stack)) for point in contacts)
    if error > PLACEMENT_TOLERANCE_M or any(abs(point[2] - guide.road[2]) > PLACEMENT_TOLERANCE_M for point in contacts):
        raise ValueError("Original CAD wheel treads are off the survey guides")
    if include_spreader:
        from waigaoqiao_survey_spreader import author_site_spreader

        spreader = author_site_spreader(stage, rig.GetPath(), guide.pickup, guide.along, feet=feet,
                                        source_asset=source_asset, include_sensors=True)
        draw_ropes(stage, rig, config, matrix, shift, spreader)
    metadata(rig, "deviceId", Sdf.ValueTypeNames.String, "RTG_06")
    metadata(rig, "siteArea", Sdf.ValueTypeNames.String, area)
    metadata(rig, "siteBay", Sdf.ValueTypeNames.Int, bay_number)
    metadata(rig, "surveyScaleBasis", Sdf.ValueTypeNames.Token, "native_unscaled_waigaoqiao_cad")
    metadata(rig, "sourceMetersPerUnit", Sdf.ValueTypeNames.Double, MM_TO_M)
    metadata(rig, "siteAnchor", Sdf.ValueTypeNames.Point3d, guide.target)
    metadata(rig, "wheelGaugeM", Sdf.ValueTypeNames.Double, gauge)
    metadata(rig, "wheelTreadWidthM", Sdf.ValueTypeNames.Double, max((z[1] - z[0]) * MM_TO_M for _, _, z in treads))
    metadata(rig, "outerWheelCenterLengthM", Sdf.ValueTypeNames.Double,
             (max(center[0] for center in centers) - min(center[0] for center in centers)) * MM_TO_M)
    metadata(rig, "treadContactLengthM", Sdf.ValueTypeNames.Double,
             (max(x[1] for _, x, _ in treads) - min(x[0] for _, x, _ in treads)) * MM_TO_M)
    metadata(rig, "wheelContacts", Sdf.ValueTypeNames.Point3dArray, Vt.Vec3dArray(contacts))
    metadata(rig, "wheelGuideErrorM", Sdf.ValueTypeNames.Double, error)
    metadata(rig, "previewBoxTop", Sdf.ValueTypeNames.Point3d, guide.pickup - Gf.Vec3d(0, 0, PREVIEW_GAP_M))
    metadata(rig, "previewTwistlockGapM", Sdf.ValueTypeNames.Double, PREVIEW_GAP_M)
    return {SAMPLE_RTG: rig.GetPath().pathString}
