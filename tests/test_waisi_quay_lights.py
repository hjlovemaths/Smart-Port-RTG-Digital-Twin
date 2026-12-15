"""The unclassified quay poles get a single fitted head, with no phantom obstacles."""
from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / path) for path in ("omniverse/scripts", "blender", "services")]


def test_composed_quay_light_positions_and_rebuild(tmp_path):
    pytest.importorskip("pxr.Usd")
    from pxr import Gf, Usd, UsdGeom
    import build_waisi_quay_lights as lights
    from build_waigaoqiao_ground import quay_coordinates
    from truck_driver_runtime import WAISI_SCENERY

    road = "/World/WaigaoqiaoReferenceFacilities/Lighting/Road"
    mask = Usd.StagePopulationMask([lights.ROOT, lights.POLES, road])
    site = Usd.Stage.OpenMasked(str(lights.SCENES / "waisi.usda"), mask)
    assert not site.GetCompositionErrors()
    assert lights.QUAY in WAISI_SCENERY
    inst = UsdGeom.PointInstancer.Get(site, lights.ROOT + "/Heads")
    assert inst and inst.ComputeVisibility() == "inherited"
    assert len(inst.GetPrototypesRel().GetTargets()) == 1
    ids = list(inst.GetIdsAttr().Get())
    target = dict(lights.mast_tops(site))
    assert len(ids) == len(set(ids)) == len(target) == 15
    cache = UsdGeom.XformCache()
    existing = [p for p in site.GetPrimAtPath(road).GetChildren()
                if quay_coordinates(cache.GetLocalToWorldTransform(p).ExtractTranslation()[:2])[1] > 700]
    assert len(existing) == 33
    assert not set(ids).intersection(int(p.GetCustomDataByKey("fixtureSourceId")) for p in existing)
    matrix = cache.GetLocalToWorldTransform(inst.GetPrim())
    for source, point in zip(ids, inst.GetPositionsAttr().Get(), strict=True):
        world = matrix.Transform(Gf.Vec3d(point))
        assert (*quay_coordinates(world[:2]), world[2]) == pytest.approx(target[source], abs=.001)
    prototype = inst.GetPrototypesRel().GetTargets()[0]
    optics = UsdGeom.Mesh.Get(site, prototype.AppendChild("Optics"))
    low, high = optics.GetExtentAttr().Get()
    assert low[1] > 1.5 and high[1] > 2 and low[2] > .6
    assert UsdGeom.Mesh.Get(site, prototype.AppendChild("Joint")).GetExtentAttr().Get()[0][2] < 0

    layer = tmp_path / "lights.usdc"
    lights.build(layer)
    lights.build(layer)
    rebuilt = Usd.Stage.Open(str(layer))
    duplicate = UsdGeom.PointInstancer.Get(rebuilt, inst.GetPath())
    assert duplicate.GetIdsAttr().Get() == inst.GetIdsAttr().Get()
    assert duplicate.GetPositionsAttr().Get() == inst.GetPositionsAttr().Get()
