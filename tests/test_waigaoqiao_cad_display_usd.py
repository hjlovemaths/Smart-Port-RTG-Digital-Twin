"""Verify the finished CAD fleet against the composed Waigaoqiao stage."""
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "omniverse/scripts"))


def test_cad_display_instances_preserve_materials_and_wheel_guides():
    pytest.importorskip("pxr")
    from pxr import Gf, Usd, UsdGeom, UsdShade

    stage = Usd.Stage.Open(str(ROOT / "outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda"))
    fleet = stage.GetPrimAtPath("/World/SurveyYardRTGs").GetChildren()
    assert len(fleet) == 98
    assert len({crane.GetPrototype().GetPath() for crane in fleet}) == 2
    cache = UsdGeom.XformCache()
    for crane in fleet:
        assert crane.IsInstance()
        assert crane.GetAttribute("smartPort:modelSource").Get() == "/World/RTG_06"
        area = crane.GetAttribute("smartPort:siteArea").Get()
        yard = stage.GetPrimAtPath("/World/PortMapData/Yard_" + area)
        tracks = yard.GetAttribute("iecs:wheelTrackCenters").Get()
        tires = UsdGeom.Mesh(crane.GetChild("Tires"))
        tread = [pt for pt in tires.GetPointsAttr().Get() if abs(pt[2]) < .0001]
        sides = [[p for p in tread if p[0] * sign > 0] for sign in (-1., 1.)]
        axle_centers = [(min(p[0] for p in side) + max(p[0] for p in side)) / 2 for side in sides]
        assert axle_centers[1] - axle_centers[0] == pytest.approx(
            crane.GetAttribute("smartPort:wheelGaugeM").Get(), abs=.002)
        if tracks:
            pose = cache.GetLocalToWorldTransform(crane)
            axis = Gf.Vec3d(*yard.GetAttribute("iecs:yardAxisEastNorth").Get(), 0)
            for axle in axle_centers:
                contact = pose.Transform(Gf.Vec3d(axle, 0, 0))
                assert min((contact - track - axis * Gf.Dot(contact - track, axis)).GetLength()
                           for track in tracks) < .002

    for area in ("2C", "3M"):
        crane = stage.GetPrimAtPath("/World/SurveyYardRTGs/RTG_" + area)
        structure = UsdGeom.Mesh(crane.GetChild("Structure"))
        subsets = UsdShade.MaterialBindingAPI(structure).GetMaterialBindSubsets()
        materials = {subset.GetPath().name: UsdShade.MaterialBindingAPI(subset).ComputeBoundMaterial()[0]
                     for subset in subsets}
        for name in ("RTG_deep_cobalt_blue_steel", "RTG_safety_yellow_rails", "rtg_spreader_safety_yellow"):
            shader, _, _ = materials[name].ComputeSurfaceSource()
            texture, _, _ = shader.GetInput("diffuseColor").GetConnectedSource()
            assert texture.GetInput("file").Get().resolvedPath
        uvs = UsdGeom.PrimvarsAPI(structure).GetPrimvar("st")
        assert len(uvs.Get()) == len(structure.GetFaceVertexIndicesAttr().Get())
