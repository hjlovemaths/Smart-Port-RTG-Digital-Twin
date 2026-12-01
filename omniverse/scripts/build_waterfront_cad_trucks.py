"""Fit six SolidWorks trucks to the demo cargo and waterfront bays."""
from pathlib import Path
import math
from pxr import Usd, UsdGeom, Gf, Sdf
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
stage = Usd.Stage.CreateNew(str(OUT))
UsdGeom.SetStageUpAxis(stage, 'Z'); UsdGeom.SetStageMetersPerUnit(stage, 1)
world = UsdGeom.Xform.Define(stage, '/World'); stage.SetDefaultPrim(world.GetPrim())
root = UsdGeom.Xform.Define(stage, '/World/WaterfrontCadTrucks')
root.GetPrim().CreateAttribute('source:assembly', Sdf.ValueTypeNames.String, custom=True).Set('集装箱大卡车.SLDASM')
root.GetPrim().CreateAttribute('parking:vehicleCount', Sdf.ValueTypeNames.Int, custom=True).Set(6)
for i in range(6):
    x = UsdGeom.Xform.Define(stage, f'/World/WaterfrontCadTrucks/Truck_{i+21:02d}')
    x.GetPrim().GetReferences().AddReference('../assets/truck_cad.usdc', source.GetDefaultPrim().GetPath())
    x.GetPrim().CreateAttribute('vehicle:number', Sdf.ValueTypeNames.String, custom=True).Set(f'{i+21:02d}')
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
    x.GetPrim().SetInstanceable(True)
cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default','render'])
for p in root.GetPrim().GetChildren():
    box = cache.ComputeWorldBound(p).ComputeAlignedRange()
    assert 128 < box.GetMin()[0] and box.GetMax()[0] < 148, box
    assert 290 < box.GetMin()[1] and box.GetMax()[1] < 346, box
    print(p.GetName(), box)
stage.GetRootLayer().Save()
