"""Shared number stencils for Waisi stock and individual moving loads.

The atlas is indexed per vertex. One mesh covers a whole stack field. A lift
only blanks the corresponding UV indices, leaving the stock topology intact.
"""
from functools import lru_cache
from pathlib import Path
import string

import numpy as np
from pxr import Gf, Sdf, UsdGeom, UsdShade, Vt


ROOT = '/World/ContainerMarkings'
INK = ROOT + '/Ink'
ATLAS = Path(__file__).resolve().parents[1] / 'scenes' / 'waisi_stencils.png'
GLYPHS = ' ' + string.digits + string.ascii_uppercase + '-_./'
# Two rows per ink, including a second set of digits with a check-digit frame.
COLUMNS = 32
FACES = 4
DIGITS = 11
STRIDE = (FACES * DIGITS + 1) * 4  # one extra quad for the two leaves' service markings
HEIGHT = 2.591
LIGHT_PAINT = ('warm_gray', 'sand_yellow')


def demo_number(serial):
    # Simulated SPTU stock only. Never change a number supplied by the TOS.
    stem = f'SPTU{serial:06d}'
    check = sum(v << i for i, v in enumerate((30, 27, 31, 32, *map(int, stem[4:]))))
    return stem + str(check % 11 % 10)


def material(stage, texture='./waisi_stencils.png'):
    types = Sdf.ValueTypeNames
    mat = UsdShade.Material.Define(stage, INK)
    surface = UsdShade.Shader.Define(stage, INK + '/Surface')
    surface.CreateIdAttr('UsdPreviewSurface')
    surface.CreateInput('roughness', types.Float).Set(.72)
    mat.CreateSurfaceOutput().ConnectToSource(surface.CreateOutput('surface', types.Token))
    reader = UsdShade.Shader.Define(stage, INK + '/UV')
    reader.CreateIdAttr('UsdPrimvarReader_float2')
    reader.CreateInput('varname', types.String).Set('st')
    image = UsdShade.Shader.Define(stage, INK + '/Atlas')
    image.CreateIdAttr('UsdUVTexture')
    image.CreateInput('file', types.Asset).Set(Sdf.AssetPath(texture))
    image.CreateInput('sourceColorSpace', types.Token).Set('sRGB')
    image.CreateInput('st', types.Float2).ConnectToSource(reader.CreateOutput('result', types.Float2))
    surface.CreateInput('diffuseColor', types.Color3f).ConnectToSource(image.CreateOutput('rgb', types.Float3))
    surface.CreateInput('opacity', types.Float).ConnectToSource(image.CreateOutput('a', types.Float))
    surface.CreateInput('opacityThreshold', types.Float).Set(.42)
    # Composer can render the preview-surface decals as solid rectangles in
    # the full yard. Keep that portable network and read alpha natively in RTX.
    mdl = omni_pbr(mat, .72)
    for name in ('diffuse_texture', 'opacity_texture'):
        mdl.CreateInput(name, types.Asset).Set(Sdf.AssetPath(texture))
    mdl.CreateInput('enable_opacity', types.Bool).Set(True)
    mdl.CreateInput('enable_opacity_texture', types.Bool).Set(True)
    mdl.CreateInput('opacity_mode', types.Int).Set(0)  # MDL base::mono_alpha
    mdl.CreateInput('opacity_constant', types.Float).Set(0.)
    mdl.CreateInput('opacity_threshold', types.Float).Set(.42)
    return mat


def omni_pbr(mat, roughness):
    shader = UsdShade.Shader.Define(mat.GetPrim().GetStage(), mat.GetPath().AppendChild('OmniPBR'))
    shader.SetSourceAsset(Sdf.AssetPath('OmniPBR.mdl'), 'mdl')
    shader.SetSourceAssetSubIdentifier('OmniPBR', 'mdl')
    shader.CreateInput('reflection_roughness_constant', Sdf.ValueTypeNames.Float).Set(roughness)
    mat.CreateSurfaceOutput('mdl').ConnectToSource(shader.CreateOutput('out', Sdf.ValueTypeNames.Token))
    return shader


def _tiles():
    letters = [((col + u) / COLUMNS, 1 - (row + v) / 8)
            for row in range(4) for col in range(COLUMNS)
            for u, v in ((.035, .97), (.965, .97), (.965, .03), (.035, .03))]
    layouts = [((col + u)/6, v/2) for col in range(6) for u,v in ((0,0),(1,0),(1,1),(0,1))]
    return letters + layouts


TILES = Vt.Vec2fArray(_tiles())


def glyphs(text, dark):
    text = str(text).strip().upper()
    cells = [max(0, GLYPHS.find(c)) for c in text]
    if len(text) == DIGITS and text[4:].isdigit():
        cells[-1] = len(GLYPHS) + int(text[-1])
    return [cell + (2 * COLUMNS if dark else 0) for cell in cells]


def artwork(text, dark, feet, height=HEIGHT):
    layout = 0 if feet == 20 else 2 if height >= 2.8 else 1
    return glyphs(text, dark) * FACES + [4*COLUMNS + 3*int(dark) + layout]


@lru_cache(maxsize=64)
def stencils(feet, count=DIGITS, height_scale=1.):
    """Bottom origin, doors at -Y. Right and up vectors keep every face readable."""
    end = {20: 3.029, 40: 6.096}[feet]
    # Measured faces of the shared C20/C40 meshes, plus 3-4 mm clearance.
    # Centre on the recessed strip between the door header and roof sheet.
    # The strip is at Z 2.4873, 57 mm below the raised sheet.
    strip_start, strip_end = {20: (.1761, .3493), 40: (.1746, .5319)}[feet]
    roof_y = -end + (strip_start + strip_end) / 2
    # All four faces use the same glyph rectangles as the right-hand door.
    # Only the glyph centres change for the upright vertical stack.
    glyph_height = min(.126, 1.44/count)  # keep long simulation IDs below the upper rail
    if count == DIGITS:
        # Split owner / serial / boxed check digit around the right bar.
        centers = np.r_[.294 + .073*np.arange(4), .686 + .057*np.arange(6), 1.05] - .67
        widths = np.array([.073]*4 + [.057]*6 + [.077])
    else:
        widths = np.full(count, .81/count)
        centers = (np.arange(count) - (count-1)/2) * widths
    corners = np.array([[-.5, -.5], [.5, -.5], [.5, .5], [-.5, .5]])
    upright = corners * np.column_stack((widths, np.full(count, glyph_height)))[:, None, :]
    line = upright.copy()
    line[:, :, 0] += centers[:, None]
    upright[:, :, 1] += ((count-1)/2 - np.arange(count))[:, None] * glyph_height
    # A high cube's local Z is stretched by its parent. The roof glyphs
    # stand along Y, so apply that same factor explicitly on the roof.
    labels = np.vstack((
        line @ [(1, 0, 0), (0, 0, 1)] + (.67, -end + .059, 1.997),
        line @ [(1, 0, 0), (0, height_scale, 0)] + (0, roof_y, 2.491),
        line @ [(0, 1, 0), (0, 0, 1)] + (1.222, end - 1.04, 2.356),
        upright @ [(0, -1, 0), (0, 0, 1)] + (-1.166, -end + .60, 1.55),
    )).reshape(-1, 3)
    panel = corners @ np.array([(2.2, 0, 0), (0, 0, 2.3)]) + (0, -end+.060, 1.29)
    return np.vstack((labels, panel))


def quads(stage, path, xyz):
    mesh = UsdGeom.Mesh.Define(stage, path)
    points = Vt.Vec3fArray.FromNumpy(np.ascontiguousarray(xyz, dtype=np.float32).reshape(-1, 3))
    mesh.CreatePointsAttr().Set(points)
    if points:
        mesh.CreateExtentAttr().Set(UsdGeom.PointBased.ComputeExtent(points))
    else:
        mesh.CreateExtentAttr().Clear()
    mesh.CreateFaceVertexCountsAttr().Set(Vt.IntArray(len(points) // 4, 4))
    mesh.CreateFaceVertexIndicesAttr().Set(Vt.IntArray.FromNumpy(np.arange(len(points), dtype=np.int32)))
    mesh.CreateSubdivisionSchemeAttr('none')
    mesh.CreateDoubleSidedAttr(False)
    return mesh


def write_numbers(stage, path, points, codes):
    mesh = quads(stage, path, points)
    uv = UsdGeom.PrimvarsAPI(mesh).CreatePrimvar('st', Sdf.ValueTypeNames.TexCoord2fArray, 'vertex')
    uv.Set(TILES)
    cells = np.asarray([code for row in codes for code in row], dtype=np.int32)
    indices = cells[:, None] * 4 + np.arange(4, dtype=np.int32)
    uv.SetIndices(Vt.IntArray.FromNumpy(indices.ravel()))
    mat = UsdShade.Material.Get(stage, INK) or material(stage, ATLAS.as_posix())
    UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(mat)
    return mesh


def number_box(stage, parent, text, feet, paint, height=HEIGHT):
    path = Sdf.Path(parent).AppendChild('ContainerNumber')
    text = str(text).strip()
    if not text:
        return
    codes = artwork(text, paint.endswith(LIGHT_PAINT), feet, height)
    mesh = write_numbers(stage, path, stencils(feet, len(text), height / HEIGHT), [codes])
    mesh.GetPrim().CreateAttribute('smartPort:label', Sdf.ValueTypeNames.String).Set(text)
    return mesh


def update_stock(stage, path, changes):
    """Override the selected baked slots in the caller's temporary stock layer."""
    prim = stage.GetPrimAtPath(path)
    if not prim or not changes:
        return
    keys = prim.GetAttribute('marking:slots').Get()
    dark = prim.GetAttribute('marking:dark').Get()
    attr = prim.GetAttribute('primvars:st:indices')
    data = np.array(attr.Get()).reshape(-1, STRIDE)
    for i, key in enumerate(keys):
        if key in changes:
            label = changes[key]
            cells = glyphs(label, dark[i]) if label else []
            # Non-standard, longer job IDs are printed in full on the moving
            # mesh. The stock atlas has exactly eleven cells per face.
            cells = cells if len(cells) <= DIGITS else []
            if not label:
                data[i, -4:] = np.arange(4)
            data[i, :-4] = np.tile(np.asarray(cells + [0] * (DIGITS - len(cells)))[:, None] * 4 +
                              np.arange(4), (FACES, 1)).ravel()
    attr.Set(Vt.IntArray.FromNumpy(data.ravel()))


def stock_path(area):
    return ROOT + '/Yard_' + area


def ship_path(box):
    return str(box.GetPath()).split('/Model/')[0] + '/ContainerNumbers'
