"""Lay out the third berth and derive crane travel limits from the composed models."""
from pathlib import Path
from pxr import Gf, Sdf, Usd, UsdGeom
from build_port_expansion import SECOND_SHIP
from large_vessel_layout import SHIP
from yard_inventory_loader import CONTAINER_LENGTH_20FT_Y_M, CONTAINER_WIDTH_X_M

SCENES = Path(__file__).resolve().parents[1] / 'scenes'
OUTPUT = SCENES / 'third_berth.usdc'
SHIP_03 = SHIP + '_BERTH_03'
CAD_ROOT = '/World/ImportedCranes'
TEMPLATE = CAD_ROOT + '/STS_08'


def fit_suspension_cables(stage, crane, ropes, width, length):
    frame = stage.GetPrimAtPath(crane.GetRelationship('sts:trolleyParts').GetTargets()[0])
    cache = UsdGeom.XformCache()
    underside = cache.GetLocalToWorldTransform(frame).ExtractTranslation() + Gf.Vec3d(0, 0, .01)
    # Both resized anchor pairs are under the flat central trolley deck.
    top_y = cache.GetLocalToWorldTransform(ropes.GetPrim()).GetInverse().Transform(underside)[1]
    points = []
    for lower in ropes.GetPointsAttr().Get()[::2]:
        x, z = lower[0] * width, lower[2] * length
        points.extend([Gf.Vec3f(x, lower[1], z), Gf.Vec3f(x, top_y, z)])
    ropes.GetPointsAttr().Set(points)


def build():
    stage = Usd.Stage.Open(str(SCENES / 'smart_port.usda'))
    if OUTPUT.exists():
        stage.MuteLayer(str(OUTPUT))
    layer = Sdf.Layer.CreateAnonymous('third_berth.usda')
    stage.GetSessionLayer().subLayerPaths.insert(0, layer.identifier)
    stage.SetEditTarget(layer)

    def set_attr(path, name, kind, value):
        stage.OverridePrim(path).CreateAttribute(name, kind, custom=True).Set(value)

    def set_y(path, y):
        attr = stage.GetPrimAtPath(path).GetAttribute('xformOp:translate')
        value = Gf.Vec3d(attr.Get())
        attr.Set(Gf.Vec3d(value[0], y, value[2]))

    # The three 128.7 m hulls then have approximately 7.8 m clear between them.
    for ship, y in ((SHIP, -15.), (SECOND_SHIP, 258.)):
        set_y(ship, y)
    # Copy the ship and its cargo records from the saved layer so each berth
    # can hide or unload a box independently even when its bay number matches.
    source = Sdf.Layer.FindOrOpen(str(SCENES / 'port_expansion_demo.usdc'))
    third_path = Sdf.Path(SHIP_03)
    UsdGeom.Xform.Define(stage, third_path)
    assert Sdf.CopySpec(source, Sdf.Path(SECOND_SHIP), layer, third_path)
    third = stage.GetPrimAtPath(third_path)
    third.SetDisplayName('3 号泊位货船')
    set_y(SHIP_03, 121.5)
    # Each ship has its own motion stack even though the hull is referenced.
    for ship in (SECOND_SHIP, SHIP_03):
        transform = UsdGeom.Xformable(stage.GetPrimAtPath(ship))
        transform.SetXformOpOrder(transform.GetOrderedXformOps())
    for number, home in ((9, 155.), (10, 207.), (11, 233.)):
        path = f'{CAD_ROOT}/STS_{number:02d}'
        crane = UsdGeom.Xform.Define(stage, path).GetPrim()
        crane.SetDisplayName(f'STS_{number:02d} · 防城港 65t–65m 岸桥')
        crane.GetReferences().SetReferences([Sdf.Reference(str(SCENES / filename), TEMPLATE)
                                             for filename in ('sts08_spreader.usda', 'fangchenggang_sts.usda')])
        set_y(path, home)
    cranes = []
    for number in range(1, 12):
        path = f"{'/World/STSControls' if number < 8 else CAD_ROOT}/STS_{number:02d}"
        crane = stage.GetPrimAtPath(path)
        home = crane.GetAttribute('xformOp:translate').Get()[1]
        if number <= 7:
            # Keep STS_07 clear of the approach turn at the last causeway.
            home += (-15, -15, -15, 18, 14, 1, 0)[number-1]
            set_y(path, home)
        set_attr(path, 'sts:homeY', Sdf.ValueTypeNames.Double, home)
        vessel = SHIP if number <= 3 else SECOND_SHIP if number <= 7 else SHIP_03
        set_attr(path, 'sts:servingVessel', Sdf.ValueTypeNames.String, vessel)
        if number >= 8:
            spreader = path + '/HongKongSpreader'
            # Fit the CAD lock spacing to the demo vessel's compact 20 ft cargo.
            width = CONTAINER_WIDTH_X_M / 2.438
            length = CONTAINER_LENGTH_20FT_Y_M / 6.096
            xform = UsdGeom.Xformable(stage.GetPrimAtPath(spreader + '/spreader'))
            xform.AddScaleOp(opSuffix='demoCargo').Set(Gf.Vec3f(width, 1, length))
            ropes = UsdGeom.BasisCurves(stage.GetPrimAtPath(spreader + '/SuspensionCables'))
            fit_suspension_cables(stage, crane, ropes, width, length)
        cranes.append((home, path))

    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render'])
    def bounds(path):
        return cache.ComputeWorldBound(stage.GetPrimAtPath(path)).ComputeAlignedRange()

    rail = bounds('/World/SMART_PORT_OFFSHORE_QUAY/Rails/STS_Rail_01')
    cranes.sort()
    for index, (home, path) in enumerate(cranes):
        envelope = bounds(path)
        low = (cranes[index-1][0] + home)/2 + 1.5 if index else rail.GetMin()[1]
        high = (cranes[index+1][0] + home)/2 - 1.5 if index+1 < len(cranes) else 399.
        assert low < envelope.GetMin()[1] <= envelope.GetMax()[1] < high, (path, low, envelope, high)
        set_attr(path, 'sts:gantryMin', Sdf.ValueTypeNames.Double, low - envelope.GetMin()[1])
        set_attr(path, 'sts:gantryMax', Sdf.ValueTypeNames.Double, high - envelope.GetMax()[1])
    vessels = [bounds(path) for path in (SHIP, SHIP_03, SECOND_SHIP)]
    for left, right in zip(vessels, vessels[1:]):
        assert right.GetMin()[1] - left.GetMax()[1] > 7
    with Sdf.ChangeBlock():
        for number in (9, 10, 11):
            path = f'{CAD_ROOT}/STS_{number:02d}'
            layer.GetPrimAtPath(path).referenceList.explicitItems = [
                Sdf.Reference('./' + name, TEMPLATE) for name in ('sts08_spreader.usda', 'fangchenggang_sts.usda')]
    assert layer.Export(str(OUTPUT))


if __name__ == '__main__':
    build()
