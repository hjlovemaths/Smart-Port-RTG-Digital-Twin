"""Bind wet RTX finishes to port paving for the duration of a shower."""
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade


MATERIALS = Path(__file__).resolve().parents[1] / "materials"
LAYER_TAG = "SmartPortRain.usda"
SURVEYED = (
    "/World/_materials/WGQ_Road_Asphalt",
    "/World/_materials/WGQ_Cast_Concrete",
    "/World/_materials/WGQ_Apron_Concrete_Panels",
    "/World/_materials/WGQ_Tire_Runway",
    "/World/_materials/WaisiSlabs",
    "/World/_materials/WaisiRunway",
    "/World/_materials/WGQ_Off_White_Paint",
    "/World/_materials/WGQ_Safety_Yellow_Paint",
    "/World/QuayLaneMarkings/WhiteLaneLines/Paint",
    "/World/QuayLaneMarkings/MedianWarning/Paint",
    "/World/PortDirectionalArrows/Paint",
    "/World/WaisiParking/Looks/Asphalt",
    "/World/WaisiParking/Looks/Panels",
    "/World/WaisiSouth/Looks/Service_aprons",
    "/World/WaisiSouth/Looks/Port_service_pavement",
    "/World/WaisiSouth/Looks/Pedestrian_paving",
)
CLASSIC = ("/World/PortRealism/Looks/asphalt", "/World/PortRealism/Looks/concrete")

# These survey paint batches have a single elevation. The road deck is at
# 45 mm. Keep the linework 2 mm above it and the arrows slightly higher.
PAINT_OFFSETS = {
    "QuayLaneMarkings/WhiteLaneLines": (.067, .047),
    "QuayLaneMarkings/MedianWarning": (.067, .047),
    "WhiteMarkings": (.062, .047),
    "YellowMarkings": (.062, .047),
    "PortDirectionalArrows": (.075, .049),
}

# Depression threshold, saturation of porous surfaces, water roughness.
# A shallow shower leaves a few calm pools. Downpours break up their images.
GRADES = {
    "light": (.357, .43, .050),
    "medium": (.454, .66, .062),
    "heavy": (.504, .84, .087),
    "torrential": (.556, 1., .125),
}


def rain_layer(stage, create=False):
    return weather_layer(stage, LAYER_TAG, create)


def weather_layer(stage, tag, create=False):
    """A removable session sublayer leaves original shader connections intact."""
    session = stage.GetSessionLayer()
    for path in session.subLayerPaths:
        if path.startswith("anon:") and path.endswith(":" + tag):
            return Sdf.Layer.Find(path)
    if create:
        layer = Sdf.Layer.CreateAnonymous(tag)
        session.subLayerPaths.insert(0, layer.identifier)
        return layer


def remove_rain_layer(stage):
    layer = rain_layer(stage)
    if layer:
        stage.GetSessionLayer().subLayerPaths.remove(layer.identifier)


def _texture(shader, name, filename, space="raw"):
    field = shader.CreateInput(name, Sdf.ValueTypeNames.Asset)
    field.GetAttr().SetColorSpace(space)
    field.Set(Sdf.AssetPath(Path(filename).as_posix()))


def _paving_inputs(mat):
    surface = mat.ComputeSurfaceSource()[0]
    if not surface or not surface.GetInput("diffuseColor"):
        return None
    diffuse = surface.GetInput("diffuseColor")
    source = diffuse.GetConnectedSource()
    color = diffuse.Get() or Gf.Vec3f(.12)
    scale = Gf.Vec2f(1.)
    asset = None
    if source:
        tex = source[0].GetPrim()
        asset = tex.GetAttribute("inputs:file").Get()
        if not asset or not asset.resolvedPath:
            return None
        tint = tex.GetAttribute("inputs:scale").Get()
        color = Gf.Vec3f(*tint[:3]) if tint else Gf.Vec3f(1.)
        uv = source[0].GetInput("st").GetConnectedSource()
        if uv and uv[0].GetPrim().GetAttribute("info:id").Get() == "UsdTransform2d":
            scale = uv[0].GetInput("scale").Get()
    return asset, color, scale


def _make_shader(mat, wet_path):
    inputs = _paving_inputs(mat)
    if not inputs:
        return None
    asset, color, scale = inputs
    types = Sdf.ValueTypeNames
    stage = mat.GetPrim().GetStage()
    wet = UsdShade.Material.Define(stage, wet_path)
    shader = UsdShade.Shader.Define(stage, wet_path + "/Surface")
    shader.SetSourceAsset(Sdf.AssetPath((MATERIALS / "RainPavement.mdl").as_posix()), "mdl")
    shader.SetSourceAssetSubIdentifier("RainPavement", "mdl")
    if asset:
        _texture(shader, "albedo_map", asset.resolvedPath, "sRGB")
    shader.CreateInput("tint", types.Color3f).Set(color)
    shader.CreateInput("uv_scale", types.Float2).Set(scale)
    # Reuse the port's seamless scalar noise and fine aggregate data.
    _texture(shader, "basin_map", MATERIALS / "textures/harbor_cloud_density.png")
    _texture(shader, "grain_map", MATERIALS / "textures/port_asphalt_normal.png")
    wet.CreateSurfaceOutput("mdl").ConnectToSource(shader.CreateOutput("out", types.Token))
    return shader


def _paving(stage, surveyed):
    """Skip the equipment, vehicle and stock hierarchies on entering rain."""
    groups = ("WaisiSouth", "WaisiWest", "WaisiParking", "SoutheastParking", "QuayLaneMarkings",
              "WaigaoqiaoReferenceFacilities/PublicSpaces", "WaigaoqiaoReferenceFacilities/WesternService",
              "WaigaoqiaoReferenceFacilities/Customs", "WaigaoqiaoReferenceFacilities/Landside") if surveyed else (
                  "PortRealism", "SMART_PORT_GROUND_COLOR_OVERRIDE", "SMART_PORT_QUAY_YARD_TRAFFIC_LAYOUT")
    for child in stage.GetPrimAtPath("/World").GetChildren():
        if child.IsA(UsdGeom.Mesh):
            # The surveyed bridge and yard meshes have separate deck and
            # retaining wall subsets. Leave their fallback binding (and the
            # associated face-varying normals in Hydra) alone if fully covered.
            parts = UsdShade.MaterialBindingAPI(child).GetMaterialBindSubsets()
            if not parts or sum(len(p.GetIndicesAttr().Get()) for p in parts) != len(
                    child.GetAttribute("faceVertexCounts").Get()):
                yield child
            for part in parts:
                yield part.GetPrim()
    for name in groups:
        root = stage.GetPrimAtPath("/World/" + name)
        if root:
            yield from Usd.PrimRange(root)


def _bridge_normals(stage):
    """Hydra can read repeated corner normals as vertex data on a material switch."""
    import numpy as np

    for prim in stage.GetPrimAtPath("/World").GetChildren():
        if not prim.GetName().startswith("Bridge_") or not prim.IsA(UsdGeom.Mesh):
            continue
        mesh = UsdGeom.Mesh(prim)
        if mesh.GetNormalsInterpolation() != UsdGeom.Tokens.faceVarying:
            continue
        normals = mesh.GetNormalsAttr().Get()
        counts = mesh.GetFaceVertexCountsAttr().Get()
        if not normals or not counts or min(counts) < 3 or sum(counts) != len(normals):
            continue
        # Only pack flat-shaded faces. Re-expansion must be bit-for-bit identical.
        per_face = np.asarray(normals)[np.cumsum(counts) - 1]
        if np.array_equal(np.repeat(per_face, counts, axis=0), np.asarray(normals)):
            from pxr import Vt
            mesh.GetNormalsAttr().Set(Vt.Vec3fArray.FromNumpy(per_face))
            mesh.SetNormalsInterpolation(UsdGeom.Tokens.uniform)


def _live_pavement(stage, layer, strength):
    """Keep the monitor's mesh bindings and normal buffers stable across showers."""
    # Releasing the wet deck subsets while RTX still reads a bridge can
    # cause a GPU page fault. Adjust the existing PreviewSurface inputs
    # instead. The removable layer holds only values, never mesh edits.
    types = Sdf.ValueTypeNames
    with Usd.EditContext(stage, layer):
        for path in SURVEYED:
            mat = UsdShade.Material.Get(stage, path)
            if not mat:
                continue
            surface = mat.ComputeSurfaceSource()[0]
            if not surface or surface.GetIdAttr().Get() != "UsdPreviewSurface":
                continue
            for name, scale in (("diffuseColor", 1. - .33 * strength),
                                ("roughness", 1. - .72 * strength)):
                field = surface.GetInput(name)
                source = field.GetConnectedSource() if field else None
                if source and source[0].GetPrim().GetAttribute("info:id").Get() == "UsdUVTexture":
                    source[0].CreateInput("scale", types.Float4).Set(Gf.Vec4f(scale, scale, scale, 1.))
                elif field and not source and name == "roughness":
                    field.Set(.8 * scale)
            surface.CreateInput("clearcoat", types.Float).Set(.75 * strength)
            surface.CreateInput("clearcoatRoughness", types.Float).Set(.18 - .1 * strength)


def wet_materials(stage, amount, surveyed):
    if surveyed:
        from rain_containers import wet_containers
        from waisi_performance import FAST_MONITOR
        render = stage.GetPrimAtPath("/Render")
        if render and any(p.GetAttribute(FAST_MONITOR).Get() for p in Usd.PrimRange(render)):
            layer = rain_layer(stage, create=True)
            strength = GRADES[amount][1]
            _live_pavement(stage, layer, strength)
            wet_containers(stage, layer, strength, runoff=False)
            return
    # Keep *both* compiled graphs alive for the stage lifetime. Replacing
    # the MDL output of a material in use can invalidate in-flight RTX frames.
    bindings = {}
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        for path in SURVEYED if surveyed else CLASSIC:
            mat = UsdShade.Material.Get(stage, path)
            if not mat:
                continue
            _, group, name = path.rsplit("/", 2)
            wet = f"/World/SMART_PORT_WEATHER/Looks/Wet_{group.lstrip('_')}_{name}"
            shader = UsdShade.Shader.Get(stage, wet + "/Surface") or _make_shader(mat, wet)
            if shader:
                field = shader.CreateInput("weather", Sdf.ValueTypeNames.Float3)
                values = Gf.Vec3f(*GRADES[amount])
                if field.Get() != values:
                    field.Set(values)
                bindings[Sdf.Path(path)] = Sdf.Path(wet)
    layer = rain_layer(stage)
    if not layer:
        layer = rain_layer(stage, create=True)
        _bind_pavement(stage, layer, surveyed, bindings)
    if surveyed:
        wet_containers(stage, layer, GRADES[amount][1])


def _bind_pavement(stage, layer, surveyed, bindings):
    changes = []
    for prim in _paving(stage, surveyed):
        rel = prim.GetRelationship("material:binding")
        targets = rel.GetTargets() if rel else ()
        if len(targets) == 1 and targets[0] in bindings:
            changes.append((rel, bindings[targets[0]]))
    with Usd.EditContext(stage, layer):
        with Sdf.ChangeBlock():
            for rel, path in changes:
                rel.SetTargets([path])
        if surveyed:
            _bridge_normals(stage)
            for name, (source, target) in PAINT_OFFSETS.items():
                mesh = UsdGeom.Mesh.Get(stage, "/World/" + name)
                if not mesh or mesh.GetOrderedXformOps():
                    continue
                bounds = mesh.GetExtentAttr().Get()
                if bounds and all(abs(point[2]-source) < .0001 for point in bounds):
                    mesh.AddTranslateOp(opSuffix="wetPaint").Set(Gf.Vec3d(0, 0, target-source))
