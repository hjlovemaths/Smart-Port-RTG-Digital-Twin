"""Surface detail for the two surveyed estuary meshes. No geometry or physics edits."""
from pathlib import Path

MATERIAL = "/World/_materials/WGQ_Estuary_Water"
WAVE_UV = MATERIAL + "/WaveUV"
NORMAL = Path(__file__).resolve().parents[1] / "materials/textures/estuary_slopes.png"


def configure_water(stage):
    """Called inside the clock's session edit. Leave the 585 m silt layer in place."""
    from pxr import Gf, Sdf, UsdShade

    if stage.GetPrimAtPath(WAVE_UV):
        return
    normal = UsdShade.Shader.Get(stage, MATERIAL + "/Image_Texture_001")
    roughness = UsdShade.Shader.Get(stage, MATERIAL + "/Image_Texture")
    reader = UsdShade.Shader.Get(stage, MATERIAL + "/uvmap")
    if not (normal and roughness and reader and NORMAL.is_file()):
        return
    types = Sdf.ValueTypeNames
    transform = UsdShade.Shader.Define(stage, WAVE_UV)
    transform.CreateIdAttr("UsdTransform2d")
    transform.CreateInput("in", types.Float2).ConnectToSource(reader.GetOutput("result"))
    # Original UVs repeat every 22 m on both sides of the mesh boundary.
    transform.CreateInput("scale", types.Float2).Set(Gf.Vec2f(22 / 96))
    transform.CreateInput("translation", types.Float2).Set(Gf.Vec2f(0))
    uv = transform.CreateOutput("result", types.Float2)
    normal.GetInput("st").ConnectToSource(uv)
    normal.GetInput("file").Set(Sdf.AssetPath(NORMAL.as_posix()))
    normal.GetInput("scale").Set(Gf.Vec4f(2, 2, 2, 1))
    normal.GetInput("bias").Set(Gf.Vec4f(-1, -1, -1, 0))
    roughness.GetInput("st").ConnectToSource(uv)
    roughness.CreateInput("scale", types.Float4).Set(Gf.Vec4f(.63, .63, .63, 1))


def drift(stage, seconds, product_path):
    """Move only the ripple UVs. Preserve idle rendering on power-saving viewports."""
    from pxr import Gf, Usd

    product = stage.GetPrimAtPath(product_path) if product_path else None
    if product and product.GetAttribute("omni:rtx:rt:ecoMode:enabled").Get():
        # Private product/Sim2Real views explicitly put the main viewport
        # to sleep after 30 unchanged frames. Normal Kit defaults to 500.
        idle = product.GetAttribute("omni:rtx:rt:ecoMode:maxFramesWithoutChange").Get()
        if idle is None or idle <= 30:
            return
    transform = stage.GetPrimAtPath(WAVE_UV)
    if not transform:
        return
    # A full 96 m tile in five minutes. Integer wraps keep float precision
    # on long-running installations and are seamless with repeat sampling.
    phase = Gf.Vec2f((-seconds / 300) % 1, (-seconds / 900) % 1)
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        transform.GetAttribute("inputs:translation").Set(phase)
