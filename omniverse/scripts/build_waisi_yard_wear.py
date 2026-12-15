"""Bake a visual-only surfacing layer for the surveyed Waisi container yards.

Requires OpenUSD, NumPy and Pillow. Run after exporting Waigaoqiao_Kit.usda.
The two shared materials use the existing mesh faces. There are no decals,
new draw surfaces, changes of elevation or changes to the survey records.
"""

from pathlib import Path
from zlib import crc32

import numpy as np
from PIL import Image
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda"
OUTPUT = ROOT / "omniverse/scenes/waisi_yard_wear.usdc"
TEXTURES = OUTPUT.with_suffix("")
LOOKS = "/World/_materials"


def noise(rng, shape, cells):
    """Smooth value noise with periodic neighbours in both dimensions."""
    field = rng.standard_normal(cells, dtype=np.float32)
    for axis, count in enumerate(shape):
        t = np.arange(count, dtype=np.float32) * (cells[axis] / count)
        i = t.astype(np.int32)
        t -= i
        weight = (t * t * (3 - 2 * t)).reshape((-1, 1) if axis == 0 else (1, -1))
        lower = field.take(i, axis)
        field = lower + (field.take((i + 1) % cells[axis], axis) - lower) * weight
    return field


def save_maps(name, color, roughness):
    Image.fromarray(np.clip(color, 0, 255).astype(np.uint8)).save(TEXTURES / f"{name}.png")
    rough = Image.fromarray(np.clip(roughness * 255, 0, 255).astype(np.uint8))
    rough.resize((rough.width // 2, rough.height // 2), Image.Resampling.BOX).save(
        TEXTURES / f"{name}_roughness.png"
    )


def concrete_maps():
    """Eight surveyed 20-foot slots across, four poured panels deep."""
    rng = np.random.default_rng(413)
    shape = (1024, 2048)
    y, x = np.indices(shape, dtype=np.float32)
    u, v = (x + .5) / 256, (y + .5) / 256
    # Thin sealed joints parallel to the stack rows. Transverse breaks
    # already exist in the mesh at the ends of each measured slot.
    joint = np.minimum(v % 1, 1 - v % 1)
    edge = np.minimum(u % 1, 1 - u % 1)
    grain = rng.standard_normal(shape, dtype=np.float32)
    mottling = noise(rng, shape, (87, 256))
    dust = noise(rng, shape, (11, 32))
    batch = rng.uniform(-9, 9, (4, 8)).astype(np.float32)[y.astype(int) // 256, x.astype(int) // 256]
    seam = np.exp(-np.square(joint / .004))
    dirt = np.exp(-joint * 42) + np.exp(-edge * 32)
    # Corner castings contact the slab near the ends of the bay.
    rust = np.maximum(0, -mottling - .65) * np.exp(-np.square((edge - .038) / .033))
    tone = batch + 5 * dust + 3 * mottling + 5.5 * grain - 46 * seam - dirt * (12 + 4 * dust)
    rgb = np.array([156, 160, 159]) + tone[..., None] - rust[..., None] * [11, 26, 35]
    save_maps("Slabs", rgb, .83 + .017 * dust + .024 * grain + .07 * seam - .045 * rust)


def wheel_maps():
    """Longitudinal deposits, coarse aggregate and a polished running band."""
    rng = np.random.default_rng(220)
    shape = (128, 4096)
    y = (np.arange(shape[0], dtype=np.float32)[:, None] + .5) / shape[0] - .5
    offset = noise(rng, (1, shape[1]), (1, 10)) * .016
    distance = abs(y + offset + .004 * noise(rng, shape, (4, 95)))
    dust = noise(rng, shape, (6, 41))
    streaks = noise(rng, shape, (87, 53))
    grain = rng.standard_normal(shape, dtype=np.float32)
    rubber = np.exp(-np.power(distance / .197, 6))
    grooves = np.exp(-np.square((distance - .092) / .012))
    # Blend the centre of the runway into its cleaner shoulders.
    deposits = rubber * np.clip(.79 + .17 * dust + .12 * streaks - .19 * grooves, .15, 1.25)
    tone = 5 * dust + 5.5 * grain + 2.3 * streaks - 35 * deposits
    rgb = np.array([101, 103, 100]) + tone[..., None]
    save_maps("Runway", rgb, .81 - .24 * deposits + .024 * grain + .012 * dust)


def material(stage, name, normal, scale):
    types = Sdf.ValueTypeNames
    path = f"{LOOKS}/Waisi{name}"
    mat = UsdShade.Material.Define(stage, path)

    def shader(child, identifier):
        node = UsdShade.Shader.Define(stage, f"{path}/{child}")
        node.CreateIdAttr(identifier)
        return node

    surface = shader("Surface", "UsdPreviewSurface")
    mat.CreateSurfaceOutput().ConnectToSource(surface.CreateOutput("surface", types.Token))
    reader = shader("UV", "UsdPrimvarReader_float2")
    reader.CreateInput("varname", types.String).Set("st")
    st = reader.CreateOutput("result", types.Float2)
    # Keep the original project's aggregate detail at metre scale independently
    # of the much longer repeats of the albedo and roughness maps.
    detail = shader("GrainScale", "UsdTransform2d")
    detail.CreateInput("in", types.Float2).ConnectToSource(st)
    detail.CreateInput("scale", types.Float2).Set(Gf.Vec2f(*scale))
    grain_st = detail.CreateOutput("result", types.Float2)
    for field, kind, file in (
        ("diffuseColor", types.Color3f, f"./{TEXTURES.name}/{name}.png"),
        ("roughness", types.Float, f"./{TEXTURES.name}/{name}_roughness.png"),
        ("normal", types.Normal3f, f"../materials/textures/port_{normal}_normal.png"),
    ):
        node = shader(field, "UsdUVTexture")
        node.CreateInput("file", types.Asset).Set(Sdf.AssetPath(file))
        node.CreateInput("sourceColorSpace", types.Token).Set("sRGB" if field == "diffuseColor" else "raw")
        node.CreateInput("wrapS", types.Token).Set("repeat")
        node.CreateInput("wrapT", types.Token).Set("repeat")
        node.CreateInput("st", types.Float2).ConnectToSource(grain_st if field == "normal" else st)
        if field == "normal":
            node.CreateInput("bias", types.Float4).Set(Gf.Vec4f(-1))
            node.CreateInput("scale", types.Float4).Set(Gf.Vec4f(2))
        channel = node.CreateOutput("r", types.Float) if kind == types.Float else node.CreateOutput("rgb", types.Float3)
        surface.CreateInput(field, kind).ConnectToSource(channel)
    return mat


def apply_finish(prim, data, mat, runway):
    # These Blender exports use world coordinates. Work along each surveyed
    # yard axis, including the seven untracked yards without RTG telemetry.
    centers = np.asarray(data.GetAttribute("iecs:bayCentersENU").Get())
    centers = centers[np.asarray(data.GetAttribute("iecs:bayNumbers").Get()) % 2 == 1]
    axis = data.GetAttribute("iecs:yardAxisEastNorth").Get()
    if axis is None:
        axis = centers[-1] - centers[0]
        axis /= np.linalg.norm(axis)
    basis = np.column_stack((axis, (-axis[1], axis[0])))
    mesh = UsdGeom.Mesh(prim)
    xyz = np.asarray(mesh.GetPointsAttr().Get())
    along, across = ((xyz[:, :2] - centers[0]) @ basis).T
    phase = np.random.default_rng(crc32(prim.GetName().encode()))
    v = (across - across.min()) / np.ptp(across)
    if runway:
        # The aperture between the inner yellow lines straddles v = 0.5.
        u = along / phase.uniform(62, 83) + phase.random()
        v = .5 + (v - .5) * phase.uniform(.95, 1.04)
        # Route the UVs of the vertical return down the shoulder of the strip.
        v += (xyz[:, 2].max() - xyz[:, 2]) * np.sign(.5 - v) / np.ptp(across)
        binding = prim
    else:
        # Piecewise projection keeps panel edges on the measured slot ends
        # even where the survey pitch changes at the access roads.
        stations = (centers - centers[0]) @ np.asarray(axis)
        if not np.all(np.diff(stations) > 0):
            raise ValueError(f"Unexpected bay order on {prim.GetPath()}")
        samples = np.r_[stations[0] - 6.5, stations, stations[-1] + 6.5]
        u = (np.interp(along, samples, np.arange(len(samples))) + phase.integers(8) - .5) / 8
        v += phase.integers(4) / 4
        binding = prim.GetChild("WGQ_Cast_Concrete")

    # Preserve the wall subset UVs and the face-varying interpolation used
    # when the Sim2Real builder clips this mesh into individual polygons.
    uv = UsdGeom.PrimvarsAPI(prim).GetPrimvar("st")
    indices = np.asarray(mesh.GetFaceVertexIndicesAttr().Get())
    mapped = np.column_stack((u, v))[indices].astype(np.float32)
    if not runway:
        top = np.zeros(len(mesh.GetFaceVertexCountsAttr().Get()), dtype=bool)
        top[np.asarray(UsdGeom.Subset(binding).GetIndicesAttr().Get())] = True
        wall = ~np.repeat(top, mesh.GetFaceVertexCountsAttr().Get())
        mapped[wall] = np.asarray(uv.ComputeFlattened())[wall]
    if uv.GetInterpolation() != UsdGeom.Tokens.faceVarying or not np.isfinite(mapped).all():
        raise ValueError(f"Invalid pavement UVs on {prim.GetPath()}")
    uv.BlockIndices()
    uv.Set(Vt.Vec2fArray.FromNumpy(mapped))
    UsdShade.MaterialBindingAPI.Apply(binding).Bind(mat)


def weather_containers(stage):
    """Treat painted faces of the shared prototypes, never the stock instances."""
    models = stage.GetPrimAtPath("/World/PortPopulation/Models")
    for prefix in ("C20_", "C40_"):
        meshes = [UsdGeom.Mesh(p) for p in models.GetAllChildren() if p.GetName().startswith(prefix)]
        # Only the coating varies between liveries. Identical colours across
        # each size mark castings, rods, door hinges and identification plates.
        palette = np.stack([m.GetDisplayColorAttr().Get() for m in meshes])
        painted = np.any(np.ptp(palette, axis=0) > 0, axis=1)
        painted[0] = False  # Preserve the fallback colour for hoisted load copies.

        for mesh, colors in zip(meshes, palette):
            primvar = mesh.GetDisplayColorPrimvar()
            counts = np.asarray(mesh.GetFaceVertexCountsAttr().Get())
            if primvar.GetInterpolation() != "uniform" or primvar.IsIndexed() or len(colors) != len(counts):
                raise ValueError(f"Expected per-face container paint on {mesh.GetPath()}")
            vertices = np.asarray(mesh.GetPointsAttr().Get())[mesh.GetFaceVertexIndicesAttr().Get()]
            starts = np.r_[0, np.cumsum(counts)[:-1]]
            low = np.minimum.reduceat(vertices, starts, axis=0)[painted]
            high = np.maximum.reduceat(vertices, starts, axis=0)[painted]
            x, y, z = ((low + high) / 2).T
            roof = z > 2.45
            flange = np.sort(high - low, axis=1)[:, 1] < .085
            rng = np.random.default_rng(crc32(mesh.GetPath().name.encode()))
            age, phase = rng.random(2)
            # Coherent fading across nearby corrugations. The narrow flanges
            # collect oxidised paint and the bottom rail picks up road grime.
            exposure = .5 + .5 * np.sin(3.1 * y + 1.7 * x + phase * 6.28)
            rgb = colors[painted]
            gray = rgb @ [.2126, .7152, .0722]
            fade = .12 + .10 * age + .045 * roof
            rgb = rgb + (gray[:, None] - rgb) * fade[:, None]
            tone = .96 - .12 * age - .12 * roof - .15 * (z < .3) + .08 * (exposure - .5)
            oxide = flange * (.045 + .15 * exposure**3) + .04 * (z < .3)
            colors[painted] = rgb * (tone * (1 - oxide))[:, None] + oxide[:, None] * [.215, .09, .04]
            primvar.Set(Vt.Vec3fArray.FromNumpy(colors))


def build():
    stage = Usd.Stage.Open(str(SOURCE), Usd.Stage.LoadNone)
    layer = Sdf.Layer.CreateAnonymous(OUTPUT.name)
    stage.GetSessionLayer().subLayerPaths.insert(0, layer.identifier)
    TEXTURES.mkdir(exist_ok=True)
    concrete_maps()
    wheel_maps()
    with Usd.EditContext(stage, layer):
        weather_containers(stage)
        concrete = material(stage, "Slabs", "concrete", (6, 2))
        wheel = material(stage, "Runway", "asphalt", (18, .31))
        counts = [0, 0]
        for prim in stage.GetPrimAtPath("/World").GetChildren():
            name = prim.GetName()
            runway = name.startswith("Yard_") and name.endswith("WheelSurface")
            if not runway and not name.startswith("MappedBaySurfaces_Yard_"):
                continue
            yard = name.rsplit("_", 1)[0] if runway else name.removeprefix("MappedBaySurfaces_")
            data = stage.GetPrimAtPath(f"/World/PortMapData/{yard}")
            apply_finish(prim, data, wheel if runway else concrete, runway)
            counts[runway] += 1
    if not all(counts) or not layer.Export(str(OUTPUT)):
        raise RuntimeError(f"Could not build {OUTPUT} from {SOURCE}")
    print(f"Finished {counts[0]} surveyed yards and {counts[1]} wheel runways")


if __name__ == "__main__":
    build()
