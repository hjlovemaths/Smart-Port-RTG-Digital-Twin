"""Fit the converted Hong Kong spreader beneath STS_08's CAD trolley."""
from pathlib import Path
from pxr import Gf, Sdf, Usd, UsdGeom
ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'tmp/spreader.usdc'
ASSET = ROOT / 'omniverse/assets/sts/hong_kong_spreader.usdc'
OUT = ROOT / 'omniverse/scenes/sts08_spreader.usda'
CRANE = '/World/ImportedCranes/STS_08'
PATH = CRANE + '/HongKongSpreader'
source = Usd.Stage.Open(str(SOURCE))
assert source and UsdGeom.GetStageUpAxis(source) == 'Y' and UsdGeom.GetStageMetersPerUnit(source) == .001
assembly = source.GetPrimAtPath('/spreader/spreader/tn__aaa0ab9')
children = list(assembly.GetChildren())
assert len(children) == 2
# The supplied assembly includes a 20 ft container; exclude the container instance.
container = next(p for p in children if p.GetName().startswith('tn__201_'))
source.RemovePrim(container.GetPath())
source.GetRootLayer().Export(str(ASSET))
asset = Usd.Stage.Open(str(ASSET))
b = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default','render']).ComputeWorldBound(asset.GetDefaultPrim()).ComputeAlignedRange()
assert 6.0 < (b.GetMax()[2]-b.GetMin()[2])*.001 < 6.6
port = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/smart_port.usda'))
if OUT.exists(): port.MuteLayer(str(OUT))
crane = port.GetPrimAtPath(CRANE)
parts = crane.GetRelationship('sts:trolleyParts').GetTargets()
assert crane and len(parts) > 1
cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default','render'])
trolley_frame = port.GetPrimAtPath(parts[0])
trolley = cache.ComputeWorldBound(trolley_frame).ComputeAlignedRange()
center = trolley.GetMidpoint()
# World metres, true source dimensions; put its top well below the trolley.
top_z = 25.5
origin_z = top_z - b.GetMax()[1]*.001
world = Gf.Matrix4d(1).SetScale(.001) * Gf.Matrix4d(1).SetRotate(Gf.Rotation(Gf.Vec3d(1,0,0),90)) * Gf.Matrix4d(1).SetTranslate(Gf.Vec3d(center[0],center[1],origin_z))
parent = UsdGeom.XformCache().GetLocalToWorldTransform(crane)
stage = Usd.Stage.CreateInMemory()
stage.OverridePrim('/World'); target = stage.OverridePrim(CRANE)
node = UsdGeom.Xform.Define(stage, PATH)
node.GetPrim().GetReferences().AddReference(str(ASSET), str(asset.GetDefaultPrim().GetPath()))
node.AddTransformOp().Set(world * parent.GetInverse())
node.GetPrim().CreateAttribute('source:assembly',Sdf.ValueTypeNames.String,custom=True).Set('吊具（香港）.SLDASM')
for name, value in (('hoistHome', origin_z + b.GetMin()[1]*.001), ('hoistMin', 1.0), ('hoistMax', 28.0)):
    target.CreateAttribute('sts:'+name, Sdf.ValueTypeNames.Double, custom=True).Set(value)
# The anchor pairs sit on the top plates (parts 15 and 16). On the unscaled
# spreader the positive-Z pair falls under the raised part of the trolley deck.
trolley_z = UsdGeom.XformCache().GetLocalToWorldTransform(trolley_frame).ExtractTranslation()[2]
lower_y = b.GetMax()[1] - 8.
upper_y = (trolley_z + .01 - origin_z) * 1000
ropes = UsdGeom.BasisCurves.Define(stage, PATH+'/SuspensionCables')
points = [Gf.Vec3f(x, y, z) for x in (-420, 420) for z in (-1700, 1700)
          for y in (lower_y, upper_y + (386.3 if z > 0 else 0.))]
ropes.CreateTypeAttr('linear'); ropes.CreateCurveVertexCountsAttr([2]*4); ropes.CreatePointsAttr(points)
ropes.CreateWidthsAttr([45.0]); ropes.SetWidthsInterpolation('constant'); ropes.CreateDisplayColorAttr([Gf.Vec3f(.12,.13,.14)])
target.CreateRelationship('sts:trolleyParts', custom=True).SetTargets(parts + [Sdf.Path(PATH)])
# Use a portable asset path in the exported layer.
stage.GetRootLayer().GetPrimAtPath(PATH).referenceList.prependedItems=[Sdf.Reference('../assets/sts/hong_kong_spreader.usdc',str(asset.GetDefaultPrim().GetPath()))]
stage.GetRootLayer().Export(str(OUT))
print('trolley bounds',trolley,'spreader location',center[0],center[1],origin_z,'cable top',trolley_z)
