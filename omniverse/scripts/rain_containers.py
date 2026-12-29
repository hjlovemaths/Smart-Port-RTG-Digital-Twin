"""Thin water films on the shared Waisi ISO box prototypes."""
from pxr import Gf, Sdf, Usd, UsdShade

from waisi_wear import MAPS, MODELS, PALETTE, configure_wear


T = Sdf.ValueTypeNames
RUNOFF = MAPS / "waisi_runoff.png"


def _side(stage, path, row, wet, runoff):
    surface = UsdShade.Shader.Get(stage, path + "/Surface")
    if not surface:
        return
    # Keep the original paint, rust and roughness maps connected. Their input
    # scales and the water film exist only on the temporary weather layer.
    for slot, scale in (("diffuseColor", 1. - .18 * wet), ("roughness", 1. - .47 * wet)):
        sampler = UsdShade.Shader.Get(stage, path + "/Wear_" + slot)
        if sampler:
            sampler.CreateInput("scale", T.Float4).Set(Gf.Vec4f(scale, scale, scale, 1.))
    surface.CreateInput("clearcoat", T.Float).Set(.78 * wet)
    surface.CreateInput("clearcoatRoughness", T.Float).Set(.29 - .16 * wet)
    reader = UsdShade.Shader.Get(stage, path + "/WearUV")
    if not runoff or not reader or not RUNOFF.is_file():
        return
    # A supplied normal map or vector takes precedence over the wet film.
    normal = surface.GetPrim().GetAttribute("inputs:normal")
    sources = normal.GetConnections() if normal else []
    if normal and (normal.HasAuthoredValue() or
                   (sources and sources != [Sdf.Path(path + "/Runoff.outputs:rgb")])):
        return
    drops = UsdShade.Shader.Get(stage, path + "/Runoff")
    if not drops:
        # Fabric may still be reading a referenced container after clearing
        # the rain layer. Keep the sampler graph alive for the whole session.
        with Usd.EditContext(stage, stage.GetSessionLayer()):
            drops = _runoff(stage, path, row, reader)
    if not sources:
        surface.CreateInput("normal", T.Normal3f).ConnectToSource(drops.GetOutput("rgb"))
    drops.CreateInput("scale", T.Float4).Set(Gf.Vec4f(2. * wet, 2. * wet, 2., 1.))
    drops.CreateInput("bias", T.Float4).Set(Gf.Vec4f(-wet, -wet, -1., 0.))


def _runoff(stage, path, row, reader):
    uv = UsdShade.Shader.Define(stage, path + "/RunoffUV")
    uv.CreateIdAttr("UsdTransform2d")
    uv.CreateInput("in", T.Float2).ConnectToSource(reader.GetOutput("result"))
    # The paint atlas has six rows, with one 40' and one 20' box per row.
    uv.CreateInput("scale", T.Float2).Set(Gf.Vec2f(6.))
    uv.CreateInput("translation", T.Float2).Set(Gf.Vec2f(row * .373, 0.))
    drops = UsdShade.Shader.Define(stage, path + "/Runoff")
    drops.CreateIdAttr("UsdUVTexture")
    drops.CreateInput("file", T.Asset).Set(Sdf.AssetPath(RUNOFF.as_posix()))
    drops.CreateInput("sourceColorSpace", T.Token).Set("raw")
    drops.CreateInput("st", T.Float2).ConnectToSource(uv.CreateOutput("result", T.Float2))
    for axis in ("S", "T"):
        drops.CreateInput("wrap" + axis, T.Token).Set("repeat")
    drops.CreateOutput("rgb", T.Float3)
    return drops


def _roof(stage, path, wet):
    shader = UsdShade.Shader.Get(stage, path + "/OmniPBR")
    preview = UsdShade.Shader.Get(stage, path + "/Surface")
    if not shader or not preview:
        return
    # Keep enamel scratches, roof rib normals and paint. Use the unmodified
    # preview tint so successive grade changes never darken it cumulatively.
    tint = preview.GetInput("diffuseColor").Get()
    shader.GetInput("diffuse_tint").Set(tint * (1. - .12 * wet))
    shader.GetInput("reflection_roughness_constant").Set(.28 - .17 * wet)
    shader.GetInput("reflection_roughness_texture_influence").Set(1. - .83 * wet)
    shader.GetInput("bump_factor").Set(1. - .32 * wet)
    preview.GetInput("roughness").Set(.38 - .23 * wet)


def wet_containers(stage, layer, wet, *, runoff=True):
    if not stage.GetPrimAtPath(MODELS):
        return
    configure_wear(stage)
    with Usd.EditContext(stage, layer):
        for feet in (20, 40):
            for row, colour in enumerate(PALETTE):
                path = f"{MODELS}/C{feet}_{colour}"
                _side(stage, path + "/AgedSides/Coating", row, wet, runoff)
                _roof(stage, path + "/PaintedRoof/Enamel", wet)
