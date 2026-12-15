"""Waisi-only finishes. Keep the exported UVs on all pavements and on both water meshes."""

import numpy as np
from PIL import Image
from pxr import Gf, Sdf, UsdGeom, UsdShade

from build_waigaoqiao_ground import quay_coordinates
from build_waisi_yard_wear import noise


def breakstone(rng, bake):
    """Split stone revetment, with damp mortar and a dark tidal band near the toe."""
    shape = (512, 1024)
    v, u = np.indices(shape, dtype=np.float32)
    y = v / 31 + .05 * noise(rng, shape, (93, 167))
    x = u / 32 + .04 * noise(rng, shape, (82, 168))
    cells = rng.uniform(.07, .93, (20, 32, 3)).astype(np.float32)
    first, second, seed = (np.full(shape, 100., np.float32) for _ in range(3))
    for j in (-1, 0, 1):
        for i in (-1, 0, 1):
            a, b = np.floor(x).astype(int)+i, np.floor(y).astype(int)+j
            cx, cy, h = cells[b % 20, a % 32].transpose(2, 0, 1)
            d = np.hypot(x-a-cx, y-b-cy)
            second = np.minimum(second, np.maximum(first, d))
            seed = np.where(d < first, h, seed)
            first = np.minimum(first, d)
    relief = np.clip((second-first)*4.4, 0., 1.)
    surface = noise(rng, shape, (220, 452))
    wet = np.clip((v/512 - .696 + .016*surface + .034*noise(rng, shape, (7, 33))) * 16, 0, 1)
    tone = (84 + 42*seed + 8*surface + 11*rng.standard_normal(shape) + 12*noise(rng, shape, (22, 45))
            - (1-relief)*51 - wet*41)
    bake("Stone", tone[..., None] + [7, 5, -.5] - wet[..., None]*[12, 3, 9])
    dy, dx = np.gradient(relief*(.7 + .6*seed) + .109*surface)
    n = np.stack((-2.4*dx, 2.4*dy, np.ones(shape)), axis=-1)
    bake("StoneNormal", 127.5 + 127.5*n/np.linalg.norm(n, axis=-1, keepdims=True))


def make_tiles(folder):
    """Bake seamless albedo variation over the existing fine-scale aggregate and wave normals."""
    folder.mkdir(exist_ok=True)
    rng = np.random.default_rng(1408)

    def bake(name, field):
        image = Image.fromarray(np.clip(field, 0, 255).astype(np.uint8))
        image.save(folder / (name + ".jpg"), quality=94, subsampling=0)

    size = (1024, 1024)
    y, x = np.indices(size, dtype=np.float32)
    grime = noise(rng, size, (17, 19))
    grit = noise(rng, size, (135, 134))
    panel = rng.uniform(-7, 7, (4, 4))[y.astype(int) // 256, x.astype(int) // 256]
    distance = np.minimum(abs((x + 128.5) % 256 - 128), abs((y + 128.5) % 256 - 128))
    joint = np.exp(-((distance / .97) ** 2))
    stains = np.exp(-distance / 7) * np.clip(10 - 6 * grime + 4 * grit, 0, 32)
    tone = (panel + 5.7 * grime + 4.0 * grit + 6.1 * rng.standard_normal(size, dtype=np.float32)
            - 58 * joint - stains)
    bake("Paving", tone[..., None] + [157, 158, 153])

    # A different spatial frequency for each octave prevents long straight bands in the distance.
    size = (512, 512)
    silt = sum(amp * noise(rng, size, (n * 3, n)) for n, amp in ((3, 1.), (8, .68), (22, .41), (62, .17)))
    bake("Turbidity", [54, 74, 73] + np.tanh(silt[..., None]) * [4.9, 3.6, 1.7])
    leaves = sum(amp*noise(rng, size, (n, n)) for n, amp in ((7, 13), (29, 17), (104, 20), (246, 25)))
    bake("Leaves", [75, 99, 64] + leaves[..., None] * [.96, 1, .61])
    breakstone(rng, bake)

    # A single mapped field replaces a repeating plain all the way to the horizon.
    size = (1536, 1536)
    v, u = np.indices(size, dtype=np.float32)
    u, v = (u/1536-.5)*14800, (.5-v/1536)*14800
    distance = np.hypot(u, v)
    mask = np.clip((distance-1900)/1250, 0, 1)
    parcels = rng.uniform(-12, 14, (115, 96))[(v/131).astype(int), (u/156).astype(int)]
    roads = (abs((v + .08*u) % 266 - 133) < 7) | (abs((u - .08*v) % 345 - 172) < 8)
    ground = sum(amp * noise(rng, size, (n, n)) for n, amp in ((29, 6), (100, 6), (646, 9), (1312, 12)))
    ground += mask*(parcels + roads*22)
    haze = np.clip((distance-2300)/4300, 0, 1)[..., None]
    tint = [84, 98, 74] + haze*[93, 99, 135]
    bake("Verge", tint + (1-.92*haze)*ground[..., None] * [1, .9, .73])


def natural_material(stage, path, tile, tint=None):
    """USDA Preview Surface shared by rough, diffuse landscape meshes."""
    types = Sdf.ValueTypeNames
    mat = UsdShade.Material.Define(stage, path)
    surface = UsdShade.Shader.Define(stage, path + "/Surface")
    surface.CreateIdAttr("UsdPreviewSurface")
    mat.CreateSurfaceOutput().ConnectToSource(surface.CreateOutput("surface", types.Token))
    surface.CreateInput("roughness", types.Float).Set(.93)
    reader = UsdShade.Shader.Define(stage, path + "/UV")
    reader.CreateIdAttr("UsdPrimvarReader_float2")
    reader.CreateInput("varname", types.String).Set("st")
    st = reader.CreateOutput("result", types.Float2)
    for is_normal in ([False, True] if tile == "Stone" else [False]):
        name = tile + ("Normal" if is_normal else "")
        tex = UsdShade.Shader.Define(stage, path + "/" + name)
        tex.CreateIdAttr("UsdUVTexture")
        tex.CreateInput("file", types.Asset).Set(Sdf.AssetPath(f"./waisi_environment/{name}.jpg"))
        tex.CreateInput("sourceColorSpace", types.Token).Set("raw" if is_normal else "sRGB")
        tex.CreateInput("wrapS", types.Token).Set("repeat")
        tex.CreateInput("wrapT", types.Token).Set("repeat")
        tex.CreateInput("st", types.Float2).ConnectToSource(st)
        if is_normal:
            tex.CreateInput("scale", types.Float4).Set(Gf.Vec4f(2))
            tex.CreateInput("bias", types.Float4).Set(Gf.Vec4f(-1))
            channel = surface.CreateInput("normal", types.Normal3f)
        else:
            if tint is not None:
                tex.CreateInput("scale", types.Float4).Set(Gf.Vec4f(*tint, 1.))
            channel = surface.CreateInput("diffuseColor", types.Color3f)
        channel.ConnectToSource(tex.CreateOutput("rgb", types.Float3))
    return mat


def apply_surfaces(stage, folder):
    make_tiles(folder)
    types = Sdf.ValueTypeNames

    def albedo(name, file, scale):
        path = "/World/_materials/WGQ_" + name
        surface = UsdShade.Shader.Get(stage, path + "/Principled_BSDF")
        if not surface:
            raise ValueError(f"Missing site material {path}")
        reader = UsdShade.Shader.Define(stage, path + "/WaisiUV")
        reader.CreateIdAttr("UsdPrimvarReader_float2")
        reader.CreateInput("varname", types.String).Set("st")
        transform = UsdShade.Shader.Define(stage, path + "/WaisiPeriod")
        transform.CreateIdAttr("UsdTransform2d")
        transform.CreateInput("in", types.Float2).ConnectToSource(reader.CreateOutput("result", types.Float2))
        transform.CreateInput("scale", types.Float2).Set(Gf.Vec2f(scale))
        tex = UsdShade.Shader.Define(stage, path + "/WaisiAlbedo")
        tex.CreateIdAttr("UsdUVTexture")
        tex.CreateInput("file", types.Asset).Set(Sdf.AssetPath(f"./{folder.name}/{file}.jpg"))
        tex.CreateInput("sourceColorSpace", types.Token).Set("sRGB")
        for axis in ("S", "T"):
            tex.CreateInput("wrap" + axis, types.Token).Set("clamp" if file == "Verge" else "repeat")
        tex.CreateInput("st", types.Float2).ConnectToSource(transform.CreateOutput("result", types.Float2))
        surface.GetInput("diffuseColor").ConnectToSource(tex.CreateOutput("rgb", types.Float3))
        return surface

    # Source UV repeat = 10 m / 12 m. Four panels per tile, hence 5 m / 6 m per slab.
    for name, normal in (("Cast_Concrete", "001"), ("Apron_Concrete_Panels", "002")):
        shader = albedo(name, "Paving", .5)
        detail = UsdShade.Shader.Get(stage, f"/World/_materials/WGQ_{name}/Image_Texture_{normal}")
        shader.GetInput("normal").ConnectToSource(detail.GetOutput("rgb"))

    albedo("Estuary_Water", "Turbidity", 22 / 585)
    # Slightly soften the wind ripples while preserving existing wave direction, IOR and roughness.
    normal = UsdShade.Shader.Get(stage, "/World/_materials/WGQ_Estuary_Water/Image_Texture_001")
    normal.GetInput("scale").Set((1.56, 1.56, 2, 2))
    normal.GetInput("bias").Set((-.78, -.78, -1, -1))
    land = stage.GetPrimAtPath("/World/WGQ_Inland_Background")
    uv = [Gf.Vec2f(*quay_coordinates(pt[:2])) / 14800 + Gf.Vec2f(.5) for pt in land.GetAttribute("points").Get()]
    UsdGeom.PrimvarsAPI(land).CreatePrimvar("st", types.TexCoord2fArray, UsdGeom.Tokens.vertex).Set(uv)
    albedo("Distant_Land", "Verge", 1.)
