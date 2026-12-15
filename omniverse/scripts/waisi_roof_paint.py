"""Bake two sets of enamel maps shared by the ISO container prototypes."""
import numpy as np
from PIL import Image
from pxr import Gf, Sdf, UsdGeom, UsdShade, Vt

from build_waisi_yard_wear import noise
from port_container_markings import omni_pbr


def _texture(feet, channel):
    return f'Enamel_{feet}ft_{channel}.png'


def _sheet_maps(folder, feet, size):
    """Match the grain scale across the two physical roof lengths."""
    folder.mkdir(exist_ok=True)
    rng = np.random.default_rng(317 + feet)
    shape = (2048 if feet == 40 else 1024, 384)
    width, length = size
    rows, cols = np.indices(shape, dtype=np.float32)
    x = (cols + .5) * (width / shape[1])
    y = length - (rows + .5) * (length / shape[0])
    edge = np.minimum(np.minimum(x, width-x), np.minimum(y, length-y))
    # Leave the rib relief to the mesh. A second set of ridges in the
    # texture can produce spurious parallel highlights on distant roofs.
    hem = np.exp(-edge / .046)
    n = 6 if feet == 20 else 12
    wear = noise(rng, shape, (3*n, 7))
    streak = noise(rng, shape, (8*n, 86))
    grain = noise(rng, shape, (35*n, 93))
    speckle = rng.standard_normal(shape, dtype=np.float32)
    patina = .021*wear + .009*streak + .012*grain + .015*speckle
    tone = .865 + patina - .12*hem
    rough = .27 - .054*wear + .022*streak + .031*grain + .09*hem

    # Slight waviness of painted steel between the pressed ribs. Bake the
    # tangent normal from gradients in metres, with V increasing up the map.
    panel = noise(rng, shape, (2*n, 5)) * .004 + noise(rng, shape, (9*n, 17)) * .0009
    relief = panel + .00013*grain + .00004*speckle
    dy, dx = np.gradient(relief, length / shape[0], width / shape[1])
    normal = np.stack((-dx, dy, np.ones_like(dx)), axis=-1)
    normal = .5 + .5 * normal / np.linalg.norm(normal, axis=-1, keepdims=True)
    for channel, data in [('Paint', tone), ('Roughness', rough), ('Normal', normal)]:
        pixels = np.rint(np.clip(data, 0, 1)*255).astype(np.uint8)
        Image.fromarray(pixels).save(folder / _texture(feet, channel))


def coat_roof(mesh, feet, bake_folder=None):
    """Bind only upper-facing steel, excluding the corner castings and header."""
    points = np.asarray(mesh.GetPointsAttr().Get())
    vertices = points[np.asarray(mesh.GetFaceVertexIndicesAttr().Get())]
    starts = np.r_[0, np.cumsum(mesh.GetFaceVertexCountsAttr().Get())[:-1]]
    low = np.minimum.reduceat(vertices, starts, axis=0)
    high = np.maximum.reduceat(vertices, starts, axis=0)
    top = np.flatnonzero((low[:, 1] > points[:, 1].min() + .34)
                         & (low[:, 2] > 2.54) & (high[:, 0] - low[:, 0] > 1.9)
                         & (high[:, 1] - low[:, 1] > .05))
    if len(top) != {20: 7, 40: 13}[feet]:
        raise ValueError(f'Unexpected roof layout at {mesh.GetPath()}')
    sheet = top[np.argmax(high[top, 1] - low[top, 1])]
    size = high[sheet, :2] - low[sheet, :2]
    if bake_folder is not None:
        _sheet_maps(bake_folder, feet, size)
    uv = (points[:, :2] - low[sheet, :2]) / size
    types = Sdf.ValueTypeNames
    st = UsdGeom.PrimvarsAPI(mesh).CreatePrimvar('st', types.TexCoord2fArray, 'vertex')
    st.Set(Vt.Vec2fArray.FromNumpy(np.ascontiguousarray(uv)))
    binding = UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim())
    subset = binding.CreateMaterialBindSubset('PaintedRoof', Vt.IntArray.FromNumpy(top.astype(np.int32)))
    # References and the cropped RTG stage both copy the prototype subtree.
    mat = UsdShade.Material.Define(mesh.GetPrim().GetStage(), subset.GetPath().AppendChild('Enamel'))
    paint = np.asarray(mesh.GetDisplayColorAttr().Get())
    tint = Gf.Vec3f(*(float(c) for c in .82*paint[0] + .18*paint[sheet]))
    preview = UsdShade.Shader.Define(mesh.GetPrim().GetStage(), mat.GetPath().AppendChild('Surface'))
    preview.CreateIdAttr('UsdPreviewSurface')
    preview.CreateInput('diffuseColor', types.Color3f).Set(tint)
    preview.CreateInput('roughness', types.Float).Set(.38)
    mat.CreateSurfaceOutput().ConnectToSource(preview.CreateOutput('surface', types.Token))
    shader = omni_pbr(mat, .38)
    shader.CreateInput('diffuse_tint', types.Color3f).Set(tint)
    shader.CreateInput('reflection_roughness_texture_influence', types.Float).Set(1.)
    shader.CreateInput('bump_factor', types.Float).Set(1.)
    for slot, channel in [('diffuse_texture', 'Paint'), ('reflectionroughness_texture', 'Roughness'),
                          ('normalmap_texture', 'Normal')]:
        tex = shader.CreateInput(slot, types.Asset)
        tex.Set(Sdf.AssetPath('./waisi_environment/' + _texture(feet, channel)))
        tex.GetAttr().SetColorSpace('sRGB' if channel == 'Paint' else 'raw')
    UsdShade.MaterialBindingAPI.Apply(subset.GetPrim()).Bind(mat)
