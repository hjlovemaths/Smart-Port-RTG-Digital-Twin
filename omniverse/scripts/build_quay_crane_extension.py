"""Add the five cranes indicated on the quay without moving the existing fleet."""

from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom

from build_third_berth import CAD_ROOT, TEMPLATE, SHIP_03, fit_suspension_cables
from large_vessel_layout import SHIP
from yard_inventory_loader import CONTAINER_LENGTH_20FT_Y_M, CONTAINER_WIDTH_X_M

SCENES = Path(__file__).resolve().parents[1] / "scenes"
OUTPUT = SCENES / "quay_crane_extension.usda"
BLUE_ROOT = "/World/STSControls"
BLUE_TEMPLATE = f"{BLUE_ROOT}/STS_03"
NEW_CAD_HOMES = {13: 408., 14: 434., 15: 463., 16: 492.}
NEW_BLUE_HOME = 109.5
NEW_SHIP = SHIP + "_BERTH_04"


def freeze_rest_transform(transform):
    rest = transform.GetLocalTransformation()
    op = transform.AddTransformOp(opSuffix="quayRest")
    op.Set(rest)
    transform.SetXformOpOrder([op], transform.GetResetXformStack())


def set_home(prim, y):
    attr = prim.GetAttribute("xformOp:translate")
    value = Gf.Vec3d(attr.Get())
    attr.Set(Gf.Vec3d(value[0], y, value[2]))
    prim.CreateAttribute("sts:homeY", Sdf.ValueTypeNames.Double, custom=True).Set(y)
    prim.CreateAttribute("sts:servingVessel", Sdf.ValueTypeNames.String, custom=True).Set("")


def build():
    stage = Usd.Stage.Open(str(SCENES / "smart_port.usda"))
    if OUTPUT.exists():
        stage.MuteLayer(str(OUTPUT))
    layer = Sdf.Layer.CreateAnonymous("quay_crane_extension.usda")
    stage.GetSessionLayer().subLayerPaths.insert(0, layer.identifier)
    stage.SetEditTarget(layer)
    source = Sdf.Layer.FindOrOpen(str(SCENES / "third_berth.usdc"))
    UsdGeom.Xform.Define(stage, NEW_SHIP)
    assert Sdf.CopySpec(source, Sdf.Path(SHIP_03), layer, Sdf.Path(NEW_SHIP))
    ship = stage.GetPrimAtPath(NEW_SHIP)
    ship.SetDisplayName("4 号泊位货船")
    attr = ship.GetAttribute("xformOp:translate")
    position = Gf.Vec3d(attr.Get())
    position[1] = 392.
    attr.Set(position)

    blue_path = f"{BLUE_ROOT}/STS_12"
    blue = UsdGeom.Xform.Define(stage, blue_path).GetPrim()
    blue.GetReferences().AddInternalReference(BLUE_TEMPLATE)
    blue.SetDisplayName("STS_12 · 蓝色岸桥")
    set_home(blue, NEW_BLUE_HOME)
    blue.GetAttribute("sts:servingVessel").Set(SHIP)
    for part in ("Gantry", "Gantry/Boom", "Gantry/Trolley", "Gantry/Trolley/Hoist",
                 "Gantry/Trolley/Hoist/STS_SpreaderEndFront", "Gantry/Trolley/Hoist/STS_SpreaderEndRear"):
        freeze_rest_transform(UsdGeom.Xformable.Get(stage, f"{blue_path}/{part}"))

    cad_layers = ("sts08_spreader.usda", "fangchenggang_sts.usda")
    width = CONTAINER_WIDTH_X_M / 2.438
    length = CONTAINER_LENGTH_20FT_Y_M / 6.096
    for number, home in NEW_CAD_HOMES.items():
        path = f"{CAD_ROOT}/STS_{number:02d}"
        crane = UsdGeom.Xform.Define(stage, path).GetPrim()
        crane.GetReferences().SetReferences([Sdf.Reference(str(SCENES / file), TEMPLATE) for file in cad_layers])
        crane.SetDisplayName(f"STS_{number:02d} · 防城港 65t–65m 岸桥")
        set_home(crane, home)
        crane.GetAttribute("sts:servingVessel").Set(NEW_SHIP)
        spreader = path + "/HongKongSpreader"
        UsdGeom.Xformable.Get(stage, spreader + "/spreader").AddScaleOp(opSuffix="demoCargo").Set(
            Gf.Vec3f(width, 1., length))
        fit_suspension_cables(stage, crane, UsdGeom.BasisCurves.Get(stage, spreader + "/SuspensionCables"),
                              width, length)

    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
    fleet = []
    for root in (BLUE_ROOT, CAD_ROOT):
        for crane in stage.GetPrimAtPath(root).GetChildren():
            home = crane.GetAttribute("sts:homeY")
            if home and home.HasValue():
                bounds = cache.ComputeWorldBound(crane).ComputeAlignedRange()
                fleet.append((home.Get(), crane, bounds.GetMin()[1], bounds.GetMax()[1]))
    fleet.sort(key=lambda item: item[0])
    rail = cache.ComputeWorldBound(stage.GetPrimAtPath("/World/SMART_PORT_OFFSHORE_QUAY/Rails/STS_Rail_01")).ComputeAlignedRange()
    for index, (home, crane, lo, hi) in enumerate(fleet):
        lower = (fleet[index - 1][0] + home) / 2 + 1.5 if index else rail.GetMin()[1]
        upper = (fleet[index + 1][0] + home) / 2 - 1.5 if index < len(fleet) - 1 else rail.GetMax()[1]
        assert lower < lo <= hi < upper, (crane.GetName(), lower, lo, hi, upper)
        for name, value in (("gantryMin", lower - lo), ("gantryMax", upper - hi)):
            attr = crane.GetAttribute(f"sts:{name}")
            if int(crane.GetName().split("_")[1]) <= 11:
                current = attr.Get()
                value = max(value, current) if name == "gantryMin" else min(value, current)
            attr.Set(value)

    with Sdf.ChangeBlock():
        for number in NEW_CAD_HOMES:
            layer.GetPrimAtPath(f"{CAD_ROOT}/STS_{number:02d}").referenceList.explicitItems = [
                Sdf.Reference(f"./{file}", TEMPLATE) for file in cad_layers]
    temporary = OUTPUT.with_name("quay_crane_extension.building.usda")
    assert layer.Export(str(temporary))
    temporary.replace(OUTPUT)


if __name__ == "__main__":
    build()
