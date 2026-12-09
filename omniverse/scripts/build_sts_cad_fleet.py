"""Place the STS_08 CAD assembly at the established quay crane stations."""

from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom


SCENES = Path(__file__).resolve().parents[1] / "scenes"
CAD_ROOT = "/World/ImportedCranes"
LEGACY_ROOT = "/World/STSControls"
TEMPLATE = f"{CAD_ROOT}/STS_08"
CRANE_IDS = tuple(f"STS_{number:02d}" for number in range(1, 17))
REPLACED_IDS = (*CRANE_IDS[:7], "STS_12")
CAD_ASSEMBLY_LAYERS = tuple(SCENES / name for name in ("sts08_spreader.usda", "fangchenggang_sts.usda"))
NEIGHBOR_CLEARANCE = 1.5
MAX_GANTRY_TRAVEL = 18.0
QUAY_RAIL_PATH = "/World/WaigaoqiaoProjectRails"
SITE_LAND_RAIL = 739.85
SITE_SEA_RAIL = 768.50
SITE_GAUGE = SITE_SEA_RAIL - SITE_LAND_RAIL
SITE_BAY_30_BOUNDARIES = {("STS_02", "STS_03"), ("STS_05", "STS_06"),
                         ("STS_09", "STS_10"), ("STS_14", "STS_15")}
SPREADER_ROOF_Y = -50.0  # CAD mm, relative to the Hong Kong spreader datum.


def corners(box):
    return [box.GetMatrix().Transform(box.GetRange().GetCorner(i)) for i in range(8)]


def projected_extent(bound, direction):
    values = [Gf.Dot(point, direction) for point in corners(bound)]
    return min(values), max(values)


def attribute(prim, name, type_name, value):
    prim.CreateAttribute(name, type_name, custom=True).Set(value)


def rail_limits(stage, bounds, along, site):
    if not site:
        rail = stage.GetPrimAtPath("/World/SMART_PORT_OFFSHORE_QUAY/Rails/STS_Rail_01")
        return projected_extent(bounds.ComputeWorldBound(rail), along)
    rail = UsdGeom.BasisCurves.Get(stage, QUAY_RAIL_PATH)
    stations = [Gf.Dot(Gf.Vec3d(point), along) for point in rail.GetPointsAttr().Get()]
    return min(stations), max(stations)


def template_travel():
    # The original template is axis-aligned. Its CAD geometry and scale match
    # the rotated site template, and its bounds are tight along both rails.
    mask = Usd.StagePopulationMask()
    mask.Add(TEMPLATE)
    stage = Usd.Stage.OpenMasked(str(SCENES / "smart_port.usda"), mask)
    crane = stage.GetPrimAtPath(TEMPLATE)
    pose = UsdGeom.XformCache().GetLocalToWorldTransform(crane)
    along = pose.TransformDir(-Gf.Vec3d.ZAxis()).GetNormalized()
    trolley = pose.TransformDir(-Gf.Vec3d.XAxis()).GetNormalized()
    station = Gf.Dot(pose.ExtractTranslation(), along)
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_, UsdGeom.Tokens.render])
    low, high = projected_extent(bounds.ComputeWorldBound(crane), along)
    trolley_parts = crane.GetRelationship("sts:trolleyParts").GetTargets()
    moving_front = max(projected_extent(bounds.ComputeWorldBound(stage.GetPrimAtPath(path)), trolley)[1]
                       for path in trolley_parts)
    frame = next(prim for prim in crane.GetChild("assembly").GetChildren()[0].GetChildren()
                 if prim.GetDisplayName().startswith("防城港65t"))
    girder_end = projected_extent(bounds.ComputeWorldBound(frame), trolley)[1]
    # Leave 0.3 m before the CAD rail ends, accounting for the foremost trolley part.
    return low - station, high - station, girder_end - moving_front - .3


def build_cad_fleet(source, output, *, site=False):
    """Author CAD poses without baking the assembly or the site geometry into the layer."""
    mask = Usd.StagePopulationMask()
    for path in (CAD_ROOT, LEGACY_ROOT, QUAY_RAIL_PATH,
                 "/World/SMART_PORT_OFFSHORE_QUAY/Rails/STS_Rail_01"):
        mask.Add(path)
    if site:
        mask.Add("/World/PortMapData/Equipment")
    stage = Usd.Stage.OpenMasked(str(source), mask)
    if Path(output).exists():
        stage.MuteLayer(str(Path(output).resolve()))
    layer = Sdf.Layer.CreateAnonymous("sts_cad_fleet.usda")
    stage.GetSessionLayer().subLayerPaths.insert(0, layer.identifier)
    stage.SetEditTarget(layer)

    cache = UsdGeom.XformCache()
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_, UsdGeom.Tokens.render])
    template = stage.GetPrimAtPath(TEMPLATE)
    template_pose = cache.GetLocalToWorldTransform(template)
    template_origin = template_pose.ExtractTranslation()
    along = template_pose.TransformDir(-Gf.Vec3d.ZAxis()).GetNormalized()
    envelope_min, envelope_max, trolley_max = template_travel()
    rail_min, rail_max = rail_limits(stage, bounds, along, site)
    rig = template.GetChild("HongKongSpreader")
    rope = UsdGeom.BasisCurves(rig.GetChild("SuspensionCables"))
    scale = rig.GetChild("spreader").GetAttribute("xformOp:scale:demoCargo").Get()
    cable_points = rope.GetPointsAttr().Get()
    if site:
        across = template_pose.TransformDir(-Gf.Vec3d.XAxis()).GetNormalized()
        center = (SITE_LAND_RAIL + SITE_SEA_RAIL) / 2
        railhead = template.GetAttribute("smartPort:siteAnchor").Get()[2]
        cad_scale = SITE_GAUGE / template.GetAttribute("sts:cadTrackGaugeMeters").Get()
        ratio = cad_scale / (1000 * template_pose.TransformDir(Gf.Vec3d.YAxis()).GetLength())
        site_pose = Gf.Matrix4d(1).SetScale(ratio) * template_pose
        site_z = railhead - (railhead - template_origin[2]) * ratio
        envelope_min *= ratio
        envelope_max *= ratio
        trolley_max = (trolley_max + .3) * ratio - .3
        trolley_min = template.GetAttribute("sts:trolleyMin").Get() * ratio
        hoist_max = railhead + (template.GetAttribute("sts:hoistMax").Get() - railhead) * ratio
        mount = Gf.Matrix4d(1).SetScale(1 / ratio) * UsdGeom.Xformable(rig).GetLocalTransformation()
        # The lower rope ends stay with the full-size spreader. The upper
        # ends follow the enlarged trolley at their original CAD points.
        cable_points = [Gf.Vec3f(p[0] / scale[0], p[1], p[2] / scale[2]) * (ratio if i % 2 else 1.)
                        for i, p in enumerate(cable_points)]
        rail = UsdGeom.BasisCurves.Get(stage, QUAY_RAIL_PATH)
        rail_points = rail.GetPointsAttr().Get()
        rail.GetPointsAttr().Set([
            Gf.Vec3f(along * Gf.Dot(Gf.Vec3d(point), along)
                     + across * (SITE_SEA_RAIL if i < 2 else SITE_LAND_RAIL)
                     + Gf.Vec3d(0, 0, point[2]))
            for i, point in enumerate(rail_points)
        ])
        attribute(rail.GetPrim(), "smartPort:trackGaugeM", Sdf.ValueTypeNames.Double, SITE_GAUGE)

    stations = []
    for identity in CRANE_IDS:
        path = f"{CAD_ROOT}/{identity}"
        source_path = f"{LEGACY_ROOT}/{identity}" if identity in REPLACED_IDS else path
        original = stage.GetPrimAtPath(source_path)
        pose = cache.GetLocalToWorldTransform(original)
        origin = pose.ExtractTranslation()
        if identity in REPLACED_IDS:
            if not site:
                origin = template_origin + along * Gf.Dot(origin - template_origin, along)
            crane = UsdGeom.Xform.Define(stage, path)
            if not site:
                # A source asset reference keeps this crane's runtime edits
                # independent of the active STS_08 crane and rebases all targets.
                crane.GetPrim().GetReferences().SetReferences(
                    [Sdf.Reference(asset.as_posix(), TEMPLATE) for asset in CAD_ASSEMBLY_LAYERS])
            if not site:
                crane.MakeMatrixXform().Set(Gf.Matrix4d(template_pose).SetTranslateOnly(origin))
            prim = crane.GetPrim()
            prim.SetDisplayName(f"{identity} · 防城港 65t–65m 岸桥")
            for name in ("sts:homeY", "sts:servingVessel", "smartPort:siteAnchor",
                         "smartPort:siteArea", "smartPort:sitePlacement"):
                field = original.GetAttribute(name)
                if field and field.HasAuthoredValueOpinion():
                    attribute(prim, name, field.GetTypeName(), field.Get())
            attribute(prim, "smartPort:deviceId", Sdf.ValueTypeNames.String, identity)
            legacy_visibility = UsdGeom.Imageable(original).CreateVisibilityAttr()
            legacy_visibility.Set(UsdGeom.Tokens.invisible)
        else:
            prim = original
        if site:
            origin += across * (center - Gf.Dot(origin, across))
            origin[2] = site_z
            cad_pose = Gf.Matrix4d(site_pose).SetTranslateOnly(origin)
            UsdGeom.Xformable(prim).MakeMatrixXform().Set(cad_pose)
            anchor = Gf.Vec3d(origin[0], origin[1], railhead)
            record = stage.OverridePrim(f"/World/PortMapData/Equipment/{identity}")
            for target in prim, record:
                attribute(target, "smartPort:siteAnchor", Sdf.ValueTypeNames.Double3, anchor)
                attribute(target, "sts:trackGaugeMeters", Sdf.ValueTypeNames.Double, SITE_GAUGE)
            attribute(prim, "sts:displayScale", Sdf.ValueTypeNames.Double, cad_scale)
            attribute(prim, "sts:trolleyMin", Sdf.ValueTypeNames.Double, trolley_min)
            attribute(prim, "sts:hoistMax", Sdf.ValueTypeNames.Double, hoist_max)
        station = Gf.Dot(origin, along)
        stations.append((station, prim))
        attribute(prim, "sts:trolleyMax", Sdf.ValueTypeNames.Double, trolley_max)
        if site or identity in REPLACED_IDS:
            spreader = prim.GetChild("HongKongSpreader").GetChild("spreader")
            xform = UsdGeom.Xformable(spreader)
            scale_op = spreader.GetAttribute("xformOp:scale:demoCargo")
            if not scale_op:
                scale_op = xform.AddScaleOp(opSuffix="demoCargo").GetAttr()
            # The surveyed scene uses full-size ISO containers. The original
            # demonstration scene retains its compact cargo scale at startup.
            scale_op.Set(Gf.Vec3f(1) if site else scale)
            if site:
                UsdGeom.Xformable(spreader.GetParent()).MakeMatrixXform().Set(mount)
                spreader_pose = xform.GetLocalTransformation() * mount * cad_pose
                roof = spreader_pose.Transform(Gf.Vec3d(0, SPREADER_ROOF_Y, 0))[2]
                attribute(prim, "sts:hoistHome", Sdf.ValueTypeNames.Double, roof)
            cable = UsdGeom.BasisCurves.Get(stage, f"{path}/HongKongSpreader/SuspensionCables")
            cable.GetPointsAttr().Set(cable_points)

    stations.sort(key=lambda entry: entry[0])
    boundaries = []
    for (station, crane), (next_station, next_crane) in zip(stations, stations[1:]):
        boundary = (station + next_station) / 2
        pair = crane.GetName(), next_crane.GetName()
        if site and pair in SITE_BAY_30_BOUNDARIES:
            # The first crane serves hatch 29–31. Move the shared limit while
            # keeping both machines' clearance to the same boundary.
            boundary += 1.5
        if not site and pair == ("STS_03", "STS_12"):
            # STS_12 serves berth 1's last demo box, just inside this span.
            boundary -= .35
        boundaries.append(boundary)
    for i, (station, crane) in enumerate(stations):
        low = max(rail_min, boundaries[i-1] + NEIGHBOR_CLEARANCE) if i else rail_min
        high = min(rail_max, boundaries[i] - NEIGHBOR_CLEARANCE) if i < len(boundaries) else rail_max
        min_travel = max(-MAX_GANTRY_TRAVEL, low - station - envelope_min)
        max_travel = min(MAX_GANTRY_TRAVEL, high - station - envelope_max)
        if not min_travel < 0 < max_travel:
            raise ValueError(f"{crane.GetName()} CAD assembly does not fit its quay station "
                             f"({min_travel:.3f} to {max_travel:.3f} m available)")
        attribute(crane, "sts:gantryMin", Sdf.ValueTypeNames.Double, min_travel)
        attribute(crane, "sts:gantryMax", Sdf.ValueTypeNames.Double, max_travel)

    if not site:
        for asset in CAD_ASSEMBLY_LAYERS:
            if not layer.UpdateCompositionAssetDependency(asset.as_posix(), "./" + asset.name):
                raise ValueError(f"Could not make the CAD reference portable: {asset}")
    if not layer.Export(str(output)):
        raise OSError(f"Could not save {output}")
    return Path(output)


if __name__ == "__main__":
    build_cad_fleet(SCENES / "smart_port.usda", SCENES / "sts_cad_fleet.usda")
    build_cad_fleet(SCENES / "smart_port_waigaoqiao.usda", SCENES / "waigaoqiao_sts_cad_placement.usda", site=True)
