"""Snow, cleared wheel bands and slush on the surveyed Waisi pavement."""
from pxr import Gf, Sdf, Usd, UsdShade

from rain_pavement import MATERIALS, SURVEYED, _bind_pavement, _paving_inputs, _texture


LOOKS = "/World/SMART_PORT_SNOW/Looks"
# Snow-line threshold, depth of the compacted paths and melt-film roughness.
GRADES = {
    "light": (.402, .125, .122),
    "medium": (.503, .180, .147),
    "heavy": (.591, .224, .181),
    "torrential": (.675, .246, .238),
}


def _quay_layout(stage):
    markings = stage.GetPrimAtPath("/World/QuayLaneMarkings")
    if markings:
        edges = markings.GetAttribute("smartPort:laneEdges").Get()
        span = markings.GetAttribute("smartPort:longitudinalSpan").Get()
        width = markings.GetAttribute("smartPort:laneWidth").Get()
        if edges and len(edges) == 4 and span and width and width > 0:
            return Gf.Vec3f((edges[1] + edges[2]) / 2, (edges[2] - edges[1]) / 2, width), Gf.Vec2f(*span)
    # A masked stage may contain the road but exclude its paint. No wheel
    # bands on the quay unless we know the lane positions.
    return Gf.Vec3f(0., 0., 1.), Gf.Vec2f(0.)


def _make_shader(mat, path, layout):
    inputs = _paving_inputs(mat)
    if inputs is None:
        return None
    asset, tint, scale = inputs
    stage = mat.GetPrim().GetStage()
    snow = UsdShade.Material.Define(stage, path)
    shader = UsdShade.Shader.Define(stage, path + "/Surface")
    shader.SetSourceAsset(Sdf.AssetPath((MATERIALS / "SnowPavement.mdl").as_posix()), "mdl")
    shader.SetSourceAssetSubIdentifier("SnowPavement", "mdl")
    if asset:
        _texture(shader, "albedo_map", asset.resolvedPath, "sRGB")
    _texture(shader, "drift_map", MATERIALS / "textures/harbor_cloud_density.png")
    _texture(shader, "grain_map", MATERIALS / "textures/port_asphalt_normal.png")
    types = Sdf.ValueTypeNames
    shader.CreateInput("tint", types.Color3f).Set(tint)
    shader.CreateInput("uv_scale", types.Float2).Set(scale)
    shader.CreateInput("quay_lanes", types.Float3).Set(layout[0])
    shader.CreateInput("quay_span", types.Float2).Set(layout[1])
    name = mat.GetPrim().GetName()
    shader.CreateInput("marking", types.Bool).Set(name.endswith("Paint"))
    shader.CreateInput("runway", types.Bool).Set(name == "WaisiRunway")
    snow.CreateSurfaceOutput("mdl").ConnectToSource(shader.CreateOutput("out", types.Token))
    return shader


def apply(stage, layer, amount):
    """Keep RTX graphs alive across switches. Only bindings live in the removable layer."""
    values = Gf.Vec3f(*GRADES[amount])
    layout = _quay_layout(stage)
    bindings = {}
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        for path in SURVEYED:
            mat = UsdShade.Material.Get(stage, path)
            if not mat:
                continue
            _, group, name = path.rsplit("/", 2)
            target = f"{LOOKS}/Snow_{group.lstrip('_')}_{name}"
            shader = UsdShade.Shader.Get(stage, target + "/Surface") or _make_shader(mat, target, layout)
            if shader:
                weather = shader.CreateInput("weather", Sdf.ValueTypeNames.Float3)
                if weather.Get() != values:
                    weather.Set(values)
                bindings[Sdf.Path(path)] = Sdf.Path(target)
    # A new layer needs one pass over the surveyed meshes. Changing snow
    # depth while the layer is active only requires the shader inputs above.
    data = layer.customLayerData
    if bindings and not data.get("snowPavementBound"):
        _bind_pavement(stage, layer, True, bindings)
        data["snowPavementBound"] = True
        layer.customLayerData = data
