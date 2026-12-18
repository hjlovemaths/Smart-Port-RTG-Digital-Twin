"""Weathering on Waisi's shared source meshes. All edits belong to the session."""
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

MODELS = '/World/PortPopulation/Models'
SHELL = MODELS + '/Vessel/Hull/ContinuousTopsides'
PALETTE = ('weathered_blue', 'oxide_red', 'warm_gray', 'faded_teal', 'sand_yellow', 'dark_navy')
MAPS = Path(__file__).resolve().parents[1] / 'materials/textures'
TYPES = Sdf.ValueTypeNames


def _maps(surface, name):
    """Feed the preview surface in linear space with raw data for non-colour slots."""
    stage = surface.GetPrim().GetStage()
    root = surface.GetPath().GetParentPath()
    reader = UsdShade.Shader.Define(stage, root.AppendChild('WearUV'))
    reader.CreateIdAttr('UsdPrimvarReader_float2')
    reader.CreateInput('varname', TYPES.String).Set('st')
    uv = reader.CreateOutput('result', TYPES.Float2)
    for slot, kind, suffix in (('diffuseColor', TYPES.Color3f, '.jpg'),
                               ('roughness', TYPES.Float, '_roughness.png'),
                               ('normal', TYPES.Normal3f, '_normal.jpg')):
        if slot == 'normal' and name != 'shell':
            continue
        path = MAPS / ('waisi_' + name + suffix)
        sampler = UsdShade.Shader.Define(stage, root.AppendChild('Wear_' + slot))
        sampler.CreateIdAttr('UsdUVTexture')
        sampler.CreateInput('st', TYPES.Float2).ConnectToSource(uv)
        sampler.CreateInput('file', TYPES.Asset).Set(Sdf.AssetPath(path.as_posix()))
        sampler.CreateInput('sourceColorSpace', TYPES.Token).Set('sRGB' if slot == 'diffuseColor' else 'raw')
        for axis in ('S', 'T'):
            sampler.CreateInput('wrap' + axis, TYPES.Token).Set('clamp')
        if slot == 'normal':
            sampler.CreateInput('scale', TYPES.Float4).Set(Gf.Vec4f(2, 2, 2, 1))
            sampler.CreateInput('bias', TYPES.Float4).Set(Gf.Vec4f(-1, -1, -1, 0))
        out = ('r', TYPES.Float) if slot == 'roughness' else ('rgb', TYPES.Float3)
        surface.CreateInput(slot, kind).ConnectToSource(sampler.CreateOutput(*out))


def _hull(stage):
    """Apply once on the referenced source. Preserve the raised marks and red antifouling."""
    mesh = UsdGeom.Mesh.Get(stage, SHELL)
    look = MODELS + '/Vessel/Looks/HullNavy'
    surface = UsdShade.Shader.Get(stage, look + '/Surface')
    if not mesh or not surface or stage.GetPrimAtPath(look + '/WearUV'):
        return
    points = mesh.GetPointsAttr().Get()
    indices = mesh.GetFaceVertexIndicesAttr().Get()
    counts = mesh.GetFaceVertexCountsAttr().Get()
    if not points or not counts or not indices:
        return
    points, indices = memoryview(points).tolist(), memoryview(indices).tolist()
    uv = []
    start = 0
    for count in counts:
        face = [points[i] for i in indices[start:start+count]]
        start += count
        # Port and starboard share the fairlead stations. Give the transom
        # its own across-beam projection so it doesn't smear a single column.
        transom = all(p[1] >= 243.99 for p in face)
        for x, y, z in face:
            station = 222. + x if transom else y
            uv.append(Gf.Vec2f((station + 4.) / 248., (z + .25) / 11.))
    UsdGeom.PrimvarsAPI(mesh).CreatePrimvar('st', TYPES.TexCoord2fArray, 'faceVarying').Set(Vt.Vec2fArray(uv))
    _maps(surface, 'shell')


def _plates(mesh, row, long):
    """Project the original side sheets and the faces of their pressed ribs."""
    st = UsdGeom.PrimvarsAPI(mesh).GetPrimvar('st')
    if not st or st.IsIndexed() or st.GetInterpolation() != 'vertex':
        return None
    uv = st.Get()
    points = mesh.GetPointsAttr().Get()
    indices = mesh.GetFaceVertexIndicesAttr().Get()
    if not uv or not points or len(uv) != len(points):
        return None
    # Convert the two buffers in bulk rather than wrapping a Gf vector for
    # every corner through Python for each of the 12 referenced prototypes.
    points, indices = memoryview(points).tolist(), memoryview(indices).tolist()
    faces = []
    width = 12.192 if long else 6.058
    start = 0
    for face, count in enumerate(mesh.GetFaceVertexCountsAttr().Get()):
        start += count
        # Fittings, door seals and castings are separate pieces in the mesh.
        # They don't reach between these two heights on either side plate.
        x, y, z = points[indices[start-count]]
        if abs(x) < 1.15 or abs(y) > width / 2 - .09 or .34 < z < 2.18:
            continue
        corners = indices[start-count:start]
        vertices = [points[i] for i in corners]
        xs, ys, zs = zip(*vertices)
        if (max(xs) - min(xs) > .001 or max(zs) - min(zs) < 1.8
                or max(ys) - min(ys) < .15 or min(zs) < .1 or max(zs) > 2.5):
            continue
        faces.append(face)
        for i in corners:
            _, along, height = points[i]
            u = along / width + .5
            uv[i] = Gf.Vec2f(u * 2 / 3 if long else (2 + u) / 3, 1 - (row + 1 - height / 2.591) / 6)
    if len(faces) != (66 if long else 34):
        # The atlas is only valid for the measured 16- and 8-rib versions.
        return None
    return uv, faces


def _containers(stage):
    # Author in memory and publish the twelve prototype updates together.
    # Never de-instance the cargo or iterate through individual boxes.
    temp = Usd.Stage.CreateInMemory()
    publish = []
    for size in (20, 40):
        for row, colour in enumerate(PALETTE):
            path = Sdf.Path(f'{MODELS}/C{size}_{colour}')
            mesh = UsdGeom.Mesh.Get(stage, path)
            if not mesh or mesh.GetPrim().GetChild('AgedSides'):
                continue
            result = _plates(mesh, row, size == 40)
            if not result:
                continue
            uv, faces = result
            target = UsdGeom.Mesh.Define(temp, path)
            UsdGeom.PrimvarsAPI(target).CreatePrimvar('st', TYPES.TexCoord2fArray, 'vertex').Set(uv)
            binding = UsdShade.MaterialBindingAPI.Apply(target.GetPrim())
            subset = binding.CreateMaterialBindSubset('AgedSides', Vt.IntArray(faces))
            mat = UsdShade.Material.Define(temp, subset.GetPath().AppendChild('Coating'))
            surface = UsdShade.Shader.Define(temp, mat.GetPath().AppendChild('Surface'))
            surface.CreateIdAttr('UsdPreviewSurface')
            surface.CreateInput('metallic', TYPES.Float).Set(.07)
            _maps(surface, 'boxes')
            mat.CreateSurfaceOutput().ConnectToSource(surface.CreateOutput('surface', TYPES.Token))
            UsdShade.MaterialBindingAPI.Apply(subset.GetPrim()).Bind(mat)
            publish.append(path)
    destination = stage.GetSessionLayer()
    with Sdf.ChangeBlock():
        for path in publish:
            Sdf.CreatePrimInLayer(destination, path)
            for spec in (path.AppendProperty('primvars:st'), path.AppendChild('AgedSides')):
                Sdf.CopySpec(temp.GetRootLayer(), spec, destination, spec)


def configure_wear(stage):
    """Called on clock changes. Skip stages without the Waisi prototype library."""
    models = stage.GetPrimAtPath(MODELS)
    if not models or models.GetAttribute('smartPort:wearApplied').Get():
        return
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        if all((MAPS / ('waisi_shell' + ext)).is_file() for ext in ('.jpg', '_normal.jpg', '_roughness.png')):
            _hull(stage)
        if all((MAPS / ('waisi_boxes' + ext)).is_file() for ext in ('.jpg', '_roughness.png')):
            _containers(stage)
        models.CreateAttribute('smartPort:wearApplied', TYPES.Bool).Set(True)
