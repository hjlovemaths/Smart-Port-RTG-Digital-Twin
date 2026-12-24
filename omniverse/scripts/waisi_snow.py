"""Reversible snow cover on Waisi's paving, container prototypes and exposed steel."""
from pxr import Sdf, Usd, UsdShade

import smart_port_environment as weather
import snow_pavement
from rain_pavement import MATERIALS, _paving_inputs, _texture, weather_layer
from waisi_wear import MODELS, PALETTE, configure_wear


ROOT = "/World/SMART_PORT_SNOW"
LAYER_TAG = "SmartPortSnow.usda"
COVER = {"light": .444, "medium": .536, "heavy": .612, "torrential": .705}


def snow_layer(stage, create=False):
    return weather_layer(stage, LAYER_TAG, create)


def _surfaces(stage):
    # Material targets inside a referenced prototype must stay inside its
    # namespace. One edit here reaches both stock and vessel instances.
    for feet in (20, 40):
        for colour in PALETTE:
            roof = stage.GetPrimAtPath(f"{MODELS}/C{feet}_{colour}/PaintedRoof")
            if roof:
                yield roof
    for deck in ("Forecastle", "PoopDeck"):
        prim = stage.GetPrimAtPath(f"{MODELS}/Vessel/Deck/{deck}")
        if prim:
            yield prim
    facilities = stage.GetPrimAtPath("/World/WaigaoqiaoReferenceFacilities")
    if facilities:
        for prim in Usd.PrimRange(facilities):
            if prim.GetName() in ("Roof", "PorchRoof", "RoofEdge", "LoadingDeck"):
                yield prim
    rtgs = stage.GetPrimAtPath("/World/SurveyYardRTGs")
    if rtgs:
        for rtg in rtgs.GetChildren():
            structure = rtg.GetChild("Structure")
            if structure:
                for part in structure.GetChildren():
                    if part.GetName() in ("RTG_deep_cobalt_blue_steel", "RTG_equipment_room_off_white",
                                          "RTG_photo_blue_slightly_worn", "RTG_light_gray_upper_panels"):
                        yield part
    cranes = stage.GetPrimAtPath("/World/ImportedCranes")
    if cranes:
        for crane in cranes.GetChildren():
            assembly = crane.GetChild("assembly")
            if not assembly or crane.IsInstance():
                continue
            for part in Usd.PrimRange(assembly):
                if part.GetTypeName() in ("Mesh", "GeomSubset"):
                    targets = part.GetRelationship("material:binding").GetTargets()
                    if targets and targets[0].name.endswith(("_weathered_warm_white", "_deep_teal_blue",
                                                           "_edge_blue_highlight", "_trolley_blue")):
                        yield part


def _finish(stage, original, path):
    mat = UsdShade.Material.Get(stage, original)
    inputs = _paving_inputs(mat) if mat else None
    if not inputs:
        return None
    paint, color, scale = inputs
    # The original box PreviewSurface has a solid tint. Restore its separate
    # RTX enamel map in the patches between the deposits.
    enamel = UsdShade.Shader.Get(stage, original.AppendChild("OmniPBR"))
    if enamel and enamel.GetInput("diffuse_texture"):
        paint = enamel.GetInput("diffuse_texture").Get()
    snow = UsdShade.Material.Define(stage, path)
    shader = UsdShade.Shader.Define(stage, path.AppendChild("Surface"))
    shader.SetSourceAsset(Sdf.AssetPath((MATERIALS / "SnowCoating.mdl").as_posix()), "mdl")
    shader.SetSourceAssetSubIdentifier("SnowCoating", "mdl")
    if paint and paint.resolvedPath:
        _texture(shader, "paint_map", paint.resolvedPath, "sRGB")
    _texture(shader, "drift_map", MATERIALS / "textures/harbor_cloud_density.png")
    _texture(shader, "grain_map", MATERIALS / "textures/port_asphalt_normal.png")
    shader.CreateInput("tint", Sdf.ValueTypeNames.Color3f).Set(color)
    shader.CreateInput("uv_scale", Sdf.ValueTypeNames.Float2).Set(scale)
    shader.CreateInput("box_roof", Sdf.ValueTypeNames.Bool).Set(original.GetParentPath().name == "PaintedRoof")
    shader.CreateInput("cover", Sdf.ValueTypeNames.Float)
    snow.CreateSurfaceOutput("mdl").ConnectToSource(shader.CreateOutput("out", Sdf.ValueTypeNames.Token))
    return shader


def _bind_coatings(stage, layer, root):
    changes = []
    shaders = {}
    for prim in _surfaces(stage):
        if prim.IsInstanceProxy():
            continue
        rel = prim.GetRelationship("material:binding")
        targets = rel.GetTargets() if rel else ()
        if len(targets) != 1:
            continue
        source = targets[0]
        # Reuse the same finish for repeated equipment made from the same
        # asset. Preserve all other bindings, including glass and safety rails.
        if source.HasPrefix(MODELS):
            path = source.GetParentPath().AppendChild("Snow_" + source.name)
        else:
            path = Sdf.Path(snow_pavement.LOOKS).AppendChild("Frost_" + source.name)
        if path not in shaders:
            shader_path = path.AppendChild("Surface")
            shader = UsdShade.Shader.Get(stage, shader_path) or _finish(stage, source, path)
            if not shader:
                continue
            shaders[path] = shader_path
        changes.append((rel, path))
    # Record the paths in the removable layer so a grade change doesn't
    # traverse the crane assemblies or re-read the already snowy materials.
    with Usd.EditContext(stage, layer):
        root.CreateRelationship("smartPort:snowCoatings").SetTargets(list(shaders.values()))
        with Sdf.ChangeBlock():
            for rel, path in changes:
                rel.SetTargets([path])


def configure(stage, amount):
    layer = snow_layer(stage)
    root = stage.GetPrimAtPath(ROOT)
    if layer and root and root.GetAttribute(weather.SNOW_AMOUNT_ATTRIBUTE).Get() == amount:
        return
    first = not layer
    with weather._session_edit_context(stage):
        root = stage.DefinePrim(ROOT, "Xform")
        configure_wear(stage)
        if first:
            layer = snow_layer(stage, create=True)
        try:
            snow_pavement.apply(stage, layer, amount)
            if first:
                _bind_coatings(stage, layer, root)
            for path in root.GetRelationship("smartPort:snowCoatings").GetTargets():
                stage.GetPrimAtPath(path).GetAttribute("inputs:cover").Set(COVER[amount])
            weather._set_attribute_if_changed(root, weather.SNOW_AMOUNT_ATTRIBUTE, amount, "Token")
            weather._set_attribute_if_changed(root, "visibility", "inherited", "Token")
        except Exception:
            if first:
                clear(stage)
            raise


def clear(stage):
    import snow_particles
    with weather._session_edit_context(stage):
        snow_particles.clear(stage)
        root = stage.GetPrimAtPath(ROOT)
        if root:
            weather._set_attribute_if_changed(root, "visibility", "invisible", "Token")
        layer = snow_layer(stage)
        if layer:
            stage.GetSessionLayer().subLayerPaths.remove(layer.identifier)
