"""Build non-destructive RTG and STS finishes for the surveyed port.

Run this script with OpenUSD Python, then build_waigaoqiao_edge_quay.py to
refresh the merged meshes used for multi-crane operations.
"""
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

SCENES = Path(__file__).resolve().parents[1] / 'scenes'
OUTPUT = SCENES / 'waisi_crane_finishes.usdc'
BOGIE = '/STS_BogieFinish'
T = Sdf.ValueTypeNames

# Linear base colour, roughness, metallic, clearcoat, grain map, XY strength.
# The paint film is dielectric even where the substrate is steel.
FRAME = {
    'weathered_warm_white': ((.76, .802, .81), .342, .018, .19, 'paint', .30),
    'deep_teal_blue': ((.009, .177, .296), .307, .032, .27, 'paint', .35),
    'edge_blue_highlight': ((.037, .268, .376), .294, .034, .28, 'paint', .30),
    'oiled_steel': ((.315, .363, .404), .339, .81, .026, 'metal', .35),
    'trolley_blue': ((.014, .28, .515), .275, .027, .32, 'paint', .31),
    'hoist_rope': ((.123, .14, .161), .442, .72, .0, None, .0),
}
RUNNING_GEAR = {
    'deep_teal_blue': ((.022, .078, .144), .378, .052, .16, 'paint', .42),
    'oiled_steel': ((.199, .227, .267), .362, .79, .018, 'metal', .43),
}
SPREADER = {
    'spreader_safety_yellow': ((.99, .524, .012), .315, .025, .255, 'paint', .38),
    'warning_black': ((.013, .015, .018), .475, .013, .055, 'paint', .42),
    'oiled_steel': ((.405, .446, .476), .264, .855, .025, 'metal', .30),
}


def _define(stage, path, schema):
    # Define the node only. Its ancestors must remain overs, including the
    # assembly, or a masked/absent CAD reference would acquire empty prims.
    prim = stage.OverridePrim(path)
    prim.SetSpecifier(Sdf.SpecifierDef)
    prim.SetTypeName(schema)
    return prim


def _texture(stage, path, asset, uv, scale, bias, fallback):
    if not (SCENES / asset).is_file():
        raise FileNotFoundError(asset)
    tex = UsdShade.Shader(_define(stage, path, 'Shader'))
    tex.CreateIdAttr('UsdUVTexture')
    tex.CreateInput('file', T.Asset).Set(Sdf.AssetPath(asset))
    tex.CreateInput('sourceColorSpace', T.Token).Set('raw')
    for axis in 'ST':
        tex.CreateInput('wrap' + axis, T.Token).Set('repeat')
    tex.CreateInput('st', T.Float2).ConnectToSource(uv)
    tex.CreateInput('fallback', T.Float4).Set(fallback)
    tex.CreateInput('scale', T.Float4).Set(scale)
    tex.CreateInput('bias', T.Float4).Set(bias)
    return tex


def _texture_finish(stage, material, surface, grain, strength, rgb, roughness):
    st = UsdShade.Shader(_define(stage, material + '/FinishUV', 'Shader'))
    st.CreateIdAttr('UsdPrimvarReader_float2')
    st.CreateInput('varname', T.Token).Set('st')
    uv = st.CreateOutput('result', T.Float2)
    tex = _texture(stage, material + '/FinishNormal', './rtg05_finish_textures/' + grain + '_normal.png',
                   uv, (2*strength, 2*strength, 2., 1.), (-strength, -strength, -1., 0.), (.5, .5, 1., 1.))
    surface.CreateInput('normal', T.Normal3f).ConnectToSource(tex.CreateOutput('rgb', T.Float3))
    if grain != 'paint':
        return
    # The STS CAD has one UV tile per metre. Keep the enamel grain fine,
    # but spread slight weathering and gloss variation over several metres.
    mapping = UsdShade.Shader(_define(stage, material + '/CoatingScale', 'Shader'))
    mapping.CreateIdAttr('UsdTransform2d')
    mapping.CreateInput('in', T.Float2).ConnectToSource(uv)
    mapping.CreateInput('scale', T.Float2).Set((.121, .137))
    mapped = mapping.CreateOutput('result', T.Float2)
    src = '../materials/textures/port_equipment_'
    color = _texture(stage, material + '/PaintFilm', src + 'patina.png', mapped,
                     (*rgb, 1.), (0., 0., 0., 0.), (1., 1., 1., 1.))
    surface.GetInput('diffuseColor').ConnectToSource(color.CreateOutput('rgb', T.Float3))
    # The shared roughness map has a .65 midpoint. Keep each subsystem's
    # calibrated roughness there and broaden highlights on weathered spots.
    finish = _texture(stage, material + '/PaintRoughness', src + 'roughness.png', mapped,
                      (.78, .78, .78, 1.), (roughness - .65*.78, 0., 0., 0.), (.65, .65, .65, 1.))
    surface.GetInput('roughness').ConnectToSource(finish.CreateOutput('r', T.Float))


def _finish(stage, base, palette):
    result = {}
    for key, (rgb, roughness, metal, coat, texture, strength) in palette.items():
        path = base + '/Looks/STS01_' + key
        mat = UsdShade.Material(_define(stage, path, 'Material'))
        shader = UsdShade.Shader(_define(stage, path + '/Surface', 'Shader'))
        shader.CreateIdAttr('UsdPreviewSurface')
        shader.CreateInput('diffuseColor', T.Color3f).Set(Gf.Vec3f(*rgb))
        shader.CreateInput('metallic', T.Float).Set(metal)
        shader.CreateInput('roughness', T.Float).Set(roughness)
        shader.CreateInput('clearcoat', T.Float).Set(coat)
        shader.CreateInput('clearcoatRoughness', T.Float).Set(.223 if coat > .1 else .305)
        if texture:
            _texture_finish(stage, path, shader, texture, strength, rgb, roughness)
        mat.CreateSurfaceOutput().ConnectToSource(shader.CreateOutput('surface', T.Token))
        result[key] = mat
    return result


def _bind(stage, source, material):
    if not source:
        raise ValueError('Missing STS component for ' + str(material.GetPath()))
    UsdShade.MaterialBindingAPI.Apply(stage.OverridePrim(source.GetPath())).Bind(material)


def author_sts_finishes(stage, source):
    stage.CreateClassPrim(BOGIE)
    _finish(stage, BOGIE, RUNNING_GEAR)
    for n in range(1, 17):
        path = f'/World/ImportedCranes/STS_{n:02}'
        crane = source.GetPrimAtPath(path)
        parts = crane.GetChild('assembly').GetChildren()[0].GetChildren()
        bogies = [p for p in parts if p.GetDisplayName().startswith('大车架-')]
        trolleys = [p for p in parts if p.GetDisplayName().startswith('小车架02-')]
        if len(bogies) != 4 or len(trolleys) != 1:
            raise ValueError(f'Unexpected STS assembly at {path}')
        # These are instances of two different CAD exports. A common class
        # on the instance roots keeps both sets instanced and available in
        # the restricted population mask used by the ship scanner.
        for part in bogies:
            stage.OverridePrim(part.GetPath()).GetInherits().AddInherit(BOGIE)
        looks = _finish(stage, path, FRAME)
        _finish(stage, path + '/HongKongSpreader', SPREADER)
        _bind(stage, trolleys[0].GetChild('Mesh_1'), looks['trolley_blue'])
        _bind(stage, crane.GetChild('HongKongSpreader').GetChild('SuspensionCables'), looks['hoist_rope'])


def build():
    from waisi_rtg_finishes import author_project_rtg_finishes, author_rtg_finishes
    source = Usd.Stage.Open(str(SCENES / 'waisi.usda'))
    source.MuteLayer(str(OUTPUT))
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    author_rtg_finishes(stage)
    author_project_rtg_finishes(stage)
    author_sts_finishes(stage, source)
    stage.GetRootLayer().Export(str(OUTPUT))
    print('Wrote', OUTPUT)


if __name__ == '__main__':
    build()
