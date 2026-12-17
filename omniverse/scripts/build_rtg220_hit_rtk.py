"""Build the shared HIT diagonal antenna pair in Waisi RTG220 local metres."""

from math import cos, pi, sin

from pxr import Gf, Usd, UsdGeom

from rtg_product_catalog import DEVICES
from rtg_product_model import MOUNTS, RTK_ASSET, _Parts


def antenna(parts, height):
    # The inspection pivot is the seam under the white radome. The mast
    # length is adapted to the measured deck surface on the Waisi mesh.
    parts.round('Socket', (0, 0, -.055), .036, .055, 'steel', 'Z')
    parts.round('Base', (0, 0, -.022), .094, .020, 'graphite', 'Z')
    parts.round('Gasket', (0, 0, -.010), .098, .006, 'black', 'Z')
    parts.round('Skirt', (0, 0, .001), .100, .016, 'white', 'Z')
    profile = []
    for i in range(25):
        a = min(i * pi / 48, pi/2 - .003)
        normal = Gf.Vec2d(.082 * cos(a), .099 * sin(a)).GetNormalized()
        profile.append((.099 * cos(a), .082 * sin(a), *normal))
    parts._lathe('Radome', (0, 0, .008), profile, 'white', 'Z')

    parts.box('Foot', (0, 0, -height + .008), (.156, .146, .016), 'steel')
    for i, (x, y) in enumerate(((-1, -1), (-1, 1), (1, -1), (1, 1))):
        parts.round(f'Washer{i}', (x*.057, y*.052, -height+.018), .013, .004, 'graphite', 'Z')
        parts.round(f'Bolt{i}', (x*.057, y*.052, -height+.025), .009, .010, 'steel', 'Z')
    top, bottom = -.075, -height + .016
    parts.box('Mast', (0, 0, (top+bottom)/2), (.064, .064, top-bottom), 'steel')
    parts.box('Cap', (0, 0, top), (.074, .074, .009), 'steel')
    parts.box('Heel', (0, 0, bottom+.022), (.084, .084, .044), 'steel')

    # A strain-relief loop enters the post below the antenna connector.
    parts.round('Connector', (.060, 0, -.043), .010, .025, 'steel', 'Z')
    parts.round('Boot', (.060, 0, -.063), .008, .018, 'black', 'Z')
    parts.round('Gland', (.037, 0, -.313), .012, .018, 'black')
    cable = UsdGeom.BasisCurves.Define(parts.stage, parts.root + '/Coax')
    cable.CreateTypeAttr('cubic')
    cable.CreateBasisAttr('bezier')
    cable.CreateWrapAttr('nonperiodic')
    cable.CreateCurveVertexCountsAttr([7])
    cable.CreatePointsAttr([(.060, 0, -.066), (.060, 0, -.138), (.105, 0, -.178),
                            (.105, 0, -.251), (.105, 0, -.302), (.084, 0, -.313), (.040, 0, -.313)])
    cable.CreateWidthsAttr([.008])
    cable.SetWidthsInterpolation('constant')
    parts._finish(cable, (0, 0, 0), 'black')


def build():
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageMetersPerUnit(stage, 1.)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    root = UsdGeom.Xform.Define(stage, '/RTK').GetPrim()
    stage.SetDefaultPrim(root)
    stage.CreateClassPrim('/RTK/Library')
    body = '/RTK/Library/Antenna'
    UsdGeom.Xform.Define(stage, body)
    height = MOUNTS['RTK1'].point[2] - MOUNTS['RTK1'].surface
    antenna(_Parts(stage, body), height)
    for device in DEVICES:
        if device['kind'] != 'rtk':
            continue
        name = device['id']
        mount = MOUNTS[name]
        if abs(mount.point[2] - mount.surface - height) > 1e-6:
            raise ValueError(f'{name} requires a different mast height')
        base = UsdGeom.Xform.Define(stage, '/RTK/' + name)
        base.AddTranslateOp().Set(Gf.Vec3d(*mount.point))
        base.GetPrim().SetDisplayName(name + ' · ' + device['location'])
        component = UsdGeom.Xform.Define(stage, base.GetPath().AppendChild('Body'))
        component.GetPrim().GetReferences().AddInternalReference(body)
        component.GetPrim().SetInstanceable(True)
        if mount.point[0] > 0:
            component.AddRotateZOp().Set(180.)
    if not stage.GetRootLayer().Export(str(RTK_ASSET)):
        raise RuntimeError(f'Could not export {RTK_ASSET}')


if __name__ == '__main__':
    build()
