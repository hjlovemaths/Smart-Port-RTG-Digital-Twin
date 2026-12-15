"""Check the environment against the composed site and the driver's collision index."""

import os
from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
SCENES = ROOT / "omniverse/scenes"
sys.path[:0] = [str(ROOT / "omniverse/scripts"), str(ROOT / "services")]


@pytest.fixture(scope="module")
def site():
    usd = pytest.importorskip("pxr.Usd")
    stage = usd.Stage.Open(str(SCENES / "waisi.usda"))
    assert not stage.GetCompositionErrors()
    return stage


def test_driver_prunes_only_the_illustrative_groups(site):
    from pxr import Usd, UsdGeom
    from truck_driver_runtime import SceneObstacles

    # Use the actual point instancers and meshes, plus a nearby solid obstacle.
    # Even one aggregate tree bounding box would block the entire test lane.
    trial = Usd.Stage.CreateInMemory()
    UsdGeom.Xform.Define(trial, "/World")
    for name in (
        "WaisiEnvironment",
        "WaisiQuayDetail",
        "WaisiBridgeDetail",
        "WaisiRiver",
        "WaisiWest",
        "WaisiSouth",
        "WaisiFacades",
        "WaisiParking",
    ):
        path = "/World/" + name
        assert site.GetPrimAtPath(path).IsDefined()
        trial.OverridePrim(path).GetReferences().AddReference(str(SCENES / "waisi.usda"), path)
        assert trial.GetPrimAtPath(path).GetChildren()
    solid = "/World/WaisiEnvironmentCabinet"
    UsdGeom.Cube.Define(trial, solid).CreateSizeAttr(1.5)
    index = SceneObstacles(trial, center=(0, 0), radius=16, snap=False)
    assert index.ready
    assert set(index.geometry_cache) == {solid}
    assert {path for _, path in index.static[0, 0]} == {solid + "#0"}


def test_visual_layers_resolve_and_keep_operating_records(site):
    from pxr import Ar, Sdf, Usd, UsdGeom, UsdUtils

    files = (
        "environment",
        "bridges",
        "river",
        "quay_detail",
        "yard_wear",
        "south",
        "west",
        "parking_detail",
        "facades",
    )
    layers = [Sdf.Layer.FindOrOpen(str(SCENES / f"waisi_{name}.usdc")) for name in files]
    assert set(layers) <= set(site.GetLayerStack())
    # Standalone OpenUSD needs the same built-in MDL search path as Kit.
    kit = Path(os.getenv("SMARTPORT_KIT_ROOT", "D:/Software/kit-app-template"))
    mdl = kit / "_build/windows-x86_64/release/kit/mdl/core/Base"
    with Ar.ResolverContextBinder(Ar.DefaultResolverContext([str(mdl)])):
        _, _, missing = UsdUtils.ComputeAllDependencies(str(SCENES / "waisi.usda"))
    assert not missing

    baseline = Usd.Stage.Open(str(SCENES / "waisi.usda"))
    baseline.MuteAndUnmuteLayers([layer.identifier for layer in layers], [])
    markings = "/World/Yard_1C_RTGTireMarkings"
    assert site.GetPrimAtPath(markings).IsDefined()
    assert not any(layer.GetPrimAtPath(markings) for layer in layers)
    for prim in baseline.GetPrimAtPath("/World").GetChildren():
        if not prim.GetName().startswith(("Bridge_", "Connector_")):
            continue
        deck = UsdGeom.Mesh(prim)
        current_deck = UsdGeom.Mesh(site.GetPrimAtPath(prim.GetPath()))
        assert list(current_deck.GetHoleIndicesAttr().Get()) == [0]
        count = deck.GetFaceVertexCountsAttr().Get()[0]
        points = deck.GetPointsAttr().Get()
        assert all(points[i][2] <= -1 for i in deck.GetFaceVertexIndicesAttr().Get()[:count])
        assert current_deck.GetPointsAttr().Get() == points
        assert current_deck.GetFaceVertexIndicesAttr().Get() == deck.GetFaceVertexIndicesAttr().Get()
    for name in ("Yard_4C", "Yard_1C"):
        path = "/World/PortMapData/" + name
        for field in ("iecs:bayCentersENU", "iecs:stackRowCenters", "iecs:stackRowPitchM"):
            value = site.GetPrimAtPath(path).GetAttribute(field).Get()
            assert value is not None and value == baseline.GetPrimAtPath(path).GetAttribute(field).Get()
    inventory = "/World/PortPopulation/Yards"
    assert (
        site.GetPrimAtPath(inventory).GetChildrenNames()
        == baseline.GetPrimAtPath(inventory).GetChildrenNames()
    )
    for yard in baseline.GetPrimAtPath(inventory).GetChildren():
        current = site.GetPrimAtPath(yard.GetPath())
        for field in ("positions", "ids", "protoIndices"):
            assert current.GetAttribute(field).Get() == yard.GetAttribute(field).Get()
    for fleet in ("TruckFleet", "AGVFleet"):
        group = "/World/SoutheastParking/" + fleet
        original = baseline.GetPrimAtPath(group)
        assert (
            original.GetChildrenNames()
            and original.GetChildrenNames() == site.GetPrimAtPath(group).GetChildrenNames()
        )
        for vehicle in original.GetChildren():
            current = site.GetPrimAtPath(vehicle.GetPath())
            number = vehicle.GetAttribute("vehicle:number").Get()
            assert number is not None and current.GetAttribute("vehicle:number").Get() == number
            assert (
                UsdGeom.Xformable(vehicle).GetLocalTransformation()
                == UsdGeom.Xformable(current).GetLocalTransformation()
            )
    for path in ("/World/SurveyYardRTGs/RTG_4C", "/World/ImportedCranes/STS_01", "/World/Port_Overview"):

        def pose(stage):
            return UsdGeom.XformCache().GetLocalToWorldTransform(stage.GetPrimAtPath(path))

        assert pose(site) == pose(baseline)


def test_scenery_replaces_placeholders_and_lights_the_site(site):
    from pxr import UsdGeom

    park = site.GetPrimAtPath("/World/WaigaoqiaoReferenceFacilities/PublicSpaces")
    proxies = [p for p in park.GetChildren() if p.GetName().startswith(("Backlot_", "Reference_storage_"))]
    assert proxies and all(UsdGeom.Imageable(p).ComputeVisibility() == "invisible" for p in proxies)
    assert len(UsdGeom.PointInstancer.Get(site, "/World/WaisiSouth/VisualCargo").GetPositionsAttr().Get()) > 0
    for code in "S1 SA S2 2P 2Q 2R 2S 2T WL 72".split():
        apron = UsdGeom.Mesh.Get(site, f"/World/WaisiSouth/Hardstand_{code}")
        assert apron and apron.GetFaceVertexCountsAttr().Get()
    for code in "HA HB HC H5 H6 H7 H8 T1 T2 T3 T4 T5 T6 T7 T8".split():
        stacks = UsdGeom.PointInstancer.Get(site, f"/World/WaisiWest/Block_{code}/VisualStacks")
        assert len(stacks.GetPositionsAttr().Get()) > 0
    sky = site.GetPrimAtPath("/World/KitDaylight/DayHarborSky")
    texture = sky.GetAttribute("inputs:texture:file").Get()
    assert texture.resolvedPath and Path(texture.resolvedPath).is_file()
    assert sky.GetAttribute("inputs:intensity").Get() > 0
    assert sky.GetAttribute("visibleInPrimaryRay").Get()


def test_pavement_keeps_existing_meshes_and_markings(site):
    from pxr import UsdGeom, UsdShade

    counts = {"WaisiSlabs": 0, "WaisiRunway": 0}
    for prim in site.GetPrimAtPath("/World").GetChildren():
        if prim.GetName().startswith("MappedBaySurfaces_Yard_"):
            target = prim.GetChild("WGQ_Cast_Concrete")
            expected = "WaisiSlabs"
        elif prim.GetName().endswith("WheelSurface"):
            target = prim
            expected = "WaisiRunway"
        else:
            continue
        mat = UsdShade.MaterialBindingAPI(target).ComputeBoundMaterial()[0]
        assert mat.GetPrim().GetName() == expected
        for attr in ("points", "faceVertexCounts", "faceVertexIndices"):
            assert all(
                "waisi_yard_wear" not in spec.layer.identifier
                for spec in prim.GetAttribute(attr).GetPropertyStack()
            )
        st = UsdGeom.PrimvarsAPI(prim).GetPrimvar("st")
        assert len(st.ComputeFlattened()) == len(UsdGeom.Mesh(prim).GetFaceVertexIndicesAttr().Get())
        counts[expected] += 1
    assert counts == {"WaisiSlabs": 88, "WaisiRunway": 162}
    wall = site.GetPrimAtPath("/World/MainlineQuay/WGQ_Quay_Wall")
    assert UsdShade.MaterialBindingAPI(wall).ComputeBoundMaterial()[0].GetPrim().GetName() == "TidalConcrete"
