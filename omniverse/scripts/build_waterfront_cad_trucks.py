"""Fit six SolidWorks trucks to the demo cargo and waterfront bays."""
from functools import cache
from pathlib import Path
import math
from pxr import Usd, UsdGeom, Gf, Sdf
from build_parked_yard_trucks import fleet_number_strokes
ROOT = Path(__file__).resolve().parents[2]
ASSET = ROOT / 'omniverse/assets/truck_cad.usdc'
OUT = ROOT / 'omniverse/scenes/waterfront_cad_trucks.usda'
APRON_PATH = '/World/SMART_PORT_QUAY_YARD_TRAFFIC_LAYOUT/SMART_PORT_QUAY_YARD_TRAFFIC_SHORE_APRON'


def mesh_points(prim, transforms):
    for part in Usd.PrimRange(prim, Usd.TraverseInstanceProxies()):
        if part.IsA(UsdGeom.Mesh):
            matrix = transforms.GetLocalToWorldTransform(part)
            for point in UsdGeom.Mesh(part).GetPointsAttr().Get():
                yield matrix.Transform(point)


def cab_triangles(prim, transforms):
    for part in Usd.PrimRange(prim, Usd.TraverseInstanceProxies()):
        if not part.IsA(UsdGeom.Mesh):
            continue
        mesh = UsdGeom.Mesh(part)
        assert all(count == 3 for count in mesh.GetFaceVertexCountsAttr().Get())
        matrix = transforms.GetLocalToWorldTransform(part)
        points = [tuple(matrix.Transform(point)) for point in mesh.GetPointsAttr().Get()]
        indices = mesh.GetFaceVertexIndicesAttr().Get()
        for i in range(0, len(indices), 3):
            yield tuple(points[index] for index in indices[i:i+3])


def paint_projection(triangles, axes, center, dimensions, side):
    """Project paint to the outermost cab facet in a measured panel area."""
    horizontal, vertical, depth = axes
    half_width, half_height = (abs(value)/2 for value in dimensions)
    faces = []
    for a, b, c in triangles:
        u = tuple(point[horizontal] for point in (a, b, c))
        v = tuple(point[vertical] for point in (a, b, c))
        if (max(u) < center[0]-half_width or min(u) > center[0]+half_width
                or max(v) < center[1]-half_height or min(v) > center[1]+half_height):
            continue
        bu, cu = u[1]-u[0], u[2]-u[0]
        bv, cv = v[1]-v[0], v[2]-v[0]
        determinant = bu*cv-cu*bv
        if abs(determinant) > 1e-6:
            faces.append((a, bu, cu, bv, cv, b[depth]-a[depth], c[depth]-a[depth], determinant))

    @cache
    def project(u, v):
        u = center[0]+u*dimensions[0]
        v = center[1]+v*dimensions[1]
        heights = []
        for a, bu, cu, bv, cv, bd, cd, determinant in faces:
            du, dv = u-a[horizontal], v-a[vertical]
            t = (du*cv-dv*cu)/determinant
            s = (bu*dv-bv*du)/determinant
            if t >= -1e-6 and s >= -1e-6 and t+s <= 1+1e-6:
                heights.append(side*(a[depth]+t*bd+s*cd))
        assert heights, f'Paint point misses CAD cab at {(u, v)}'
        point = [0., 0., 0.]
        point[horizontal], point[vertical] = u, v
        point[depth] = side*(max(heights)+5.)  # Model units are millimetres.
        return Gf.Vec3f(*point)

    return project


def add_painted_number(stage, path, number, project, dimensions):
    width, height, strokes = fleet_number_strokes(number)
    points = []
    for x1, y1, x2, y2 in strokes:
        # Subdivide the strokes so they follow curved panels at the door edges.
        columns = math.ceil((x2-x1)*abs(dimensions[0])/width/125.)
        rows = math.ceil((y2-y1)*abs(dimensions[1])/height/125.)
        u = [(x1+(x2-x1)*i/columns)/width-.5 for i in range(columns+1)]
        v = [-(y1+(y2-y1)*i/rows)/height+.5 for i in range(rows+1)]
        for left, right in zip(u, u[1:]):
            for top, bottom in zip(v, v[1:]):
                points.extend((project(left, bottom), project(right, bottom),
                               project(right, top), project(left, top)))
    paint = UsdGeom.Mesh.Define(stage, path)
    paint.GetPrim().CreateAttribute('vehicle:number', Sdf.ValueTypeNames.String, custom=True).Set(number)
    paint.CreatePointsAttr(points)
    paint.CreateFaceVertexCountsAttr([4]*(len(points)//4))
    paint.CreateFaceVertexIndicesAttr(list(range(len(points))))
    paint.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
    paint.CreateDisplayColorAttr([Gf.Vec3f(.94, .94, .90)])


source = Usd.Stage.Open(str(ASSET))
assert source and UsdGeom.GetStageUpAxis(source) == 'Y'
assembly = source.GetPrimAtPath('/truck/truck/tn__aaa0ab9')
boxes = [p for p in assembly.GetChildren() if p.GetName().startswith(('tn__201_', 'tn__202_'))]
assert len(boxes) == 2 and all(UsdGeom.Imageable(p).ComputeVisibility() == 'invisible' for p in boxes)
unit = UsdGeom.GetStageMetersPerUnit(source)
source_bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render'])
b = source_bounds.ComputeWorldBound(source.GetDefaultPrim()).ComputeAlignedRange()
assert not b.IsEmpty() and 16 < (b.GetMax()[0]-b.GetMin()[0])*unit < 18
platform = next(p for p in assembly.GetChildren() if p.GetName() == 'tn___41_w4ktl2mu5WkSaVr1')
deck = source_bounds.ComputeWorldBound(platform).ComputeAlignedRange()
wheels = [p for p in assembly.GetChildren() if p.GetName().startswith('tn__1_4')]
assert len(wheels) == 14
source_transforms = UsdGeom.XformCache()
wheel_soles = [min(point[1] for point in mesh_points(p, source_transforms)) for p in wheels]
wheel_bottom = min(wheel_soles)
assert max(wheel_soles) - wheel_bottom < 1, 'CAD wheel soles must be coplanar to within 1 mm'
apron = Usd.Stage.Open(str(OUT.with_name('quay_yard_traffic_layout.usda')))
ground_levels = {point[2] for point in mesh_points(apron.GetPrimAtPath(APRON_PATH), UsdGeom.XformCache())}
assert len(ground_levels) == 1, 'The waterfront parking apron must be level'
ground = ground_levels.pop()
deck_top = .685
scale = Gf.Vec3f(.43*unit, (deck_top-ground)/(deck.GetMax()[1]-wheel_bottom), .58*unit)
cx = deck.GetMidpoint()[0]*scale[0]
angle = math.degrees(math.atan2(6.4,19.4))
a = math.radians(angle)
# The CAD cab faces -X, with Y up. Each panel basis faces the outside of the cab.
cab_shell = (assembly.GetChild('tn__MAN_41_d96Zpz4WrSZtX4'),
             assembly.GetChild('tn__MAN_41_d96ipz4teAYbJqbm4'))
panels = (
    ('Roof', (2, 0, 1), (0., 420.), (1035., 1045.), 1),
    ('LeftDoor', (0, 1, 2), (440., -70.), (630., 335.), 1),
    ('RightDoor', (0, 1, 2), (440., -70.), (-630., 335.), -1),
)
facets = [facet for component in cab_shell for facet in cab_triangles(component, source_transforms)]
paint_panels = [
    (name, dimensions, paint_projection(facets, axes, center, dimensions, side))
    for name, axes, center, dimensions, side in panels
]
stage = Usd.Stage.CreateInMemory()
UsdGeom.SetStageUpAxis(stage, 'Z'); UsdGeom.SetStageMetersPerUnit(stage, 1)
world = UsdGeom.Xform.Define(stage, '/World'); stage.SetDefaultPrim(world.GetPrim())
root = UsdGeom.Xform.Define(stage, '/World/WaterfrontCadTrucks')
root.GetPrim().CreateAttribute('source:assembly', Sdf.ValueTypeNames.String, custom=True).Set('集装箱大卡车.SLDASM')
root.GetPrim().CreateAttribute('parking:vehicleCount', Sdf.ValueTypeNames.Int, custom=True).Set(6)
for i in range(6):
    number = f'{i+21:02d}'
    x = UsdGeom.Xform.Define(stage, f'/World/WaterfrontCadTrucks/Truck_{number}')
    body = UsdGeom.Xform.Define(stage, x.GetPath().AppendChild('Body')).GetPrim()
    body.GetReferences().AddReference(str(ASSET), source.GetDefaultPrim().GetPath())
    body.SetInstanceable(True)
    x.GetPrim().CreateAttribute('vehicle:number', Sdf.ValueTypeNames.String, custom=True).Set(number)
    x.GetPrim().CreateAttribute('vehicle:mapAnchor', Sdf.ValueTypeNames.Double3, custom=True).Set(
        Gf.Vec3d(deck.GetMidpoint()[0], deck.GetMax()[1], 0))
    x.GetPrim().CreateAttribute('vehicle:deckSize', Sdf.ValueTypeNames.Double2, custom=True).Set(
        Gf.Vec2d(deck.GetSize()[0]*scale[0], deck.GetSize()[2]*scale[2]))
    x.GetPrim().CreateAttribute('vehicle:bodySize', Sdf.ValueTypeNames.Double2, custom=True).Set(
        Gf.Vec2d(2*max(deck.GetMidpoint()[0]-b.GetMin()[0], b.GetMax()[0]-deck.GetMidpoint()[0])*scale[0],
                 b.GetSize()[2]*scale[2]))
    x.AddTranslateOp().Set(Gf.Vec3d(138-cx*math.cos(a), 298.5+7*i-cx*math.sin(a), ground-wheel_bottom*scale[1]))
    x.AddRotateZOp().Set(angle)
    x.AddRotateXOp().Set(90)
    x.AddScaleOp().Set(scale)
    paint = UsdGeom.Scope.Define(stage, x.GetPath().AppendChild('Paint')).GetPath()
    for panel, dimensions, project in paint_panels:
        add_painted_number(stage, paint.AppendChild(panel), number, project, dimensions)
cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default','render'])
for p in root.GetPrim().GetChildren():
    box = cache.ComputeWorldBound(p).ComputeAlignedRange()
    assert 128 < box.GetMin()[0] and box.GetMax()[0] < 148, box
    assert 290 < box.GetMin()[1] and box.GetMax()[1] < 346, box
    print(p.GetName(), box)
source_path = source.GetDefaultPrim().GetPath()
layer = Sdf.Layer.CreateAnonymous()
layer.TransferContent(stage.GetRootLayer())
with Sdf.ChangeBlock():
    for truck in root.GetPrim().GetChildren():
        body = layer.GetPrimAtPath(truck.GetPath().AppendChild('Body'))
        body.referenceList.prependedItems = [Sdf.Reference('../assets/truck_cad.usdc', source_path)]
layer.Export(str(OUT))
