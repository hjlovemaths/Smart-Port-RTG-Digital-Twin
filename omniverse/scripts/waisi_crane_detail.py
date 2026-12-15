"""Shared running-gear details and hoist cable silhouettes for the surveyed fleet."""
from pathlib import Path
from pxr import Gf, Sdf, Usd, UsdGeom, Vt

DETAIL = Path(__file__).resolve().parents[1] / 'scenes/waisi_crane_detail.usdc'
STS_DIAMETER_M = .080
RTG_DIAMETER_M = .060


def widen_ropes(points):
    """The CAD export has eight ropes, each with two six-vertex end rings."""
    if len(points) != 96:
        raise ValueError('Unexpected RTG rope topology')
    result = []
    for i in range(0, len(points), 6):
        ring = [Gf.Vec3d(p) for p in points[i:i + 6]]
        centre = sum(ring, Gf.Vec3d()) / 6.
        for point in ring:
            delta = point - centre
            # Keep the original attachment plane. In particular, the small
            # Z offsets in slanted ropes identify their animation groups.
            radius = Gf.Vec2d(delta[0], delta[1]).GetLength()
            if not .012 < radius < .04:
                raise ValueError('Unexpected RTG cable end ring')
            factor = RTG_DIAMETER_M / (2.*radius)
            result.append(Gf.Vec3f(centre[0]+factor*delta[0], centre[1]+factor*delta[1], point[2]))
    return Vt.Vec3fArray(result)


def fit_operating_ropes(mesh):
    points = widen_ropes(mesh.GetPointsAttr().Get())
    mesh.GetPointsAttr().Set(points)
    mesh.GetExtentAttr().Set(UsdGeom.PointBased.ComputeExtent(points))


def attach_running_gear(parent, kind):
    if DETAIL.is_file():
        child = parent.GetStage().DefinePrim(parent.GetPath().AppendChild('BogieGuards'), 'Mesh')
        child.GetReferences().AddReference(DETAIL.as_posix(), '/'+kind)


def _guards(stage, name, matrix, offset, y, z, length, height):
    # Side plates bolt to the measured bogie housings. One uniform-colour
    # mesh per prototype, with no individual light objects or per-frame ops.
    points, colors = [], []
    steel = (.057, .089, .115)
    black = (.012, .016, .020)
    amber = (1., .55, .012)
    for side in (-1, 1):
        for end in (-1, 1):
            def quad(coords, color):
                for x, u, v in coords:
                    points.append(Gf.Vec3f(matrix.Transform(Gf.Vec3d(
                        side*(offset+x), end*y+u, z+v))))
                colors.append(Gf.Vec3f(*color))

            def box(x0, x1, u, v, w, h, color):
                rect = [(u-w/2, v-h/2), (u+w/2, v-h/2), (u+w/2, v+h/2), (u-w/2, v+h/2)]
                quad([(x1,*a) for a in rect], color)
                quad([(x0,*a) for a in rect[::-1]], color)
                for i, a in enumerate(rect):
                    b = rect[(i+1)%4]
                    quad([(x0,*a), (x0,*b), (x1,*b), (x1,*a)], color)

            box(-.16, .036, 0., 0., length, height, steel)
            box(.036, .048, 0., 0., length-.06, height-.06, black)
            for sign in (-1, 1):
                # Mirrored reflective chevrons and recessed marker lamps.
                span = (length/2.-.19)/4.
                h = height/2. - .055
                for i in range(3):
                    a = sign*(i*span+.04)
                    b = a + sign*.54*span
                    d = sign*.7*span
                    quad([(.052,a,-h), (.052,b,-h), (.052,b+d,h), (.052,a+d,h)], amber)
                u = sign*(length/2.-.115)
                box(.048, .076, u, 0., .135, .17, steel)
                box(.076, .086, u, 0., .096, .116, (1., .18, .012))
                box(.086, .089, u, .023, .08, .03, (1., .79, .37))
    mesh = UsdGeom.Mesh.Define(stage, '/'+name)
    mesh.CreateDoubleSidedAttr(True)
    mesh.CreatePointsAttr(points)
    mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(points))
    mesh.CreateFaceVertexCountsAttr([4]*len(colors))
    mesh.CreateFaceVertexIndicesAttr(list(range(len(points))))
    mesh.CreateSubdivisionSchemeAttr('none')
    UsdGeom.PrimvarsAPI(mesh).CreatePrimvar('displayColor', Sdf.ValueTypeNames.Color3fArray,
                                           UsdGeom.Tokens.uniform).Set(colors)
    return mesh.GetPrim()


def build():
    """Author only visual overrides. Operating and parked CAD stay untouched."""
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageMetersPerUnit(stage, 1.)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    root = DETAIL.parents[2]
    baked = Sdf.Layer.FindOrOpen(str(root/'omniverse/assets/sts/waigaoqiao_edge_quay.usdc'))
    basis = baked.GetAttributeAtPath('/Gantry.iecs:bakedBasis').default
    unit = basis.TransformDir(Gf.Vec3d.XAxis()).GetLength()
    local = Gf.Matrix4d(1)
    for i, j in enumerate((0, 2, 1)):
        local.SetRow(i, basis.GetRow(j)/unit)
    _guards(stage, 'STS', local, 14.804, 6.4, 1.97, 3.8, .48)
    _guards(stage, 'RTG', Gf.Matrix4d(1.), 12.718, 4.64, 1.76, 1.47, .34)
    for i in range(1, 17):
        crane = f'/World/ImportedCranes/STS_{i:02d}'
        path = crane+'/HongKongSpreader/SuspensionCables'
        attr = stage.OverridePrim(path).CreateAttribute('widths', Sdf.ValueTypeNames.FloatArray, custom=False)
        attr.Set([STS_DIAMETER_M * 1000.])
        detail = stage.OverridePrim(crane+'/BogieGuards')
        detail.SetSpecifier(Sdf.SpecifierDef)
        detail.GetReferences().AddInternalReference('/STS')
        UsdGeom.Xformable(detail).MakeMatrixXform().Set(basis.GetInverse())

    source = Usd.Stage.Open(str(root/'outputs/waigaoqiao_blender/Waigaoqiao_YardRTGs.usdc'))
    for model in ('SurveyYardRTGModel', 'SurveyYardCompactRTGModel'):
        path = '/'+model+'/Structure'
        source_mesh = UsdGeom.Mesh.Get(source, path)
        faces = set(source_mesh.GetPrim().GetChild('Kit_paint_1C_1F_21').GetAttribute('indices').Get())
        indices = source_mesh.GetFaceVertexIndicesAttr().Get()
        cursor, vertices = 0, set()
        for i, count in enumerate(source_mesh.GetFaceVertexCountsAttr().Get()):
            if i in faces:
                vertices.update(indices[cursor:cursor+count])
            cursor += count
        points = source_mesh.GetPointsAttr().Get()
        ring = sorted(vertices)
        for index, point in zip(ring, widen_ropes([points[i] for i in ring])):
            points[index] = point
        stage.OverridePrim(path).CreateAttribute('points', Sdf.ValueTypeNames.Point3fArray, custom=False).Set(points)
        plate = stage.OverridePrim(path+'/BogieGuards')
        plate.SetSpecifier(Sdf.SpecifierDef)
        if model == 'SurveyYardCompactRTGModel':
            _guards(stage, 'Compact', Gf.Matrix4d(1.), 8.018, 4.64, 1.76, 1.47, .34)
            plate.GetReferences().AddInternalReference('/Compact')
        else:
            plate.GetReferences().AddInternalReference('/RTG')
    operating = '/World/SurveyYardRTGs/RTG_4C/Operating'
    plate = stage.OverridePrim(operating+'/Structure/BogieGuards')
    plate.SetSpecifier(Sdf.SpecifierDef)
    plate.GetReferences().AddInternalReference('/RTG')
    source = Usd.Stage.Open(str(root/'outputs/waigaoqiao_blender/Waigaoqiao_YardRTG_Operating.usdc'))
    ropes = source.GetPrimAtPath('/SurveyYardOperatingRTGModel/Ropes').GetAttribute('points').Get()
    dest = UsdGeom.Mesh(stage.OverridePrim(operating+'/Ropes'))
    dest.CreatePointsAttr(widen_ropes(ropes))
    dest.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(dest.GetPointsAttr().Get()))
    # Abstract templates supply geometry to references without rendering
    # three additional unplaced guard assemblies at the scene origin.
    for name in ('RTG', 'Compact', 'STS'):
        stage.GetPrimAtPath('/'+name).SetSpecifier(Sdf.SpecifierClass)
    if not stage.GetRootLayer().Export(str(DETAIL)):
        raise OSError(DETAIL)


if __name__ == '__main__':
    build()
