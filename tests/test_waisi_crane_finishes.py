"""Check composed materials on the actual parked, operating and masked CAD models."""
from pathlib import Path
import sys

import pytest

Usd = pytest.importorskip("pxr.Usd")
from pxr import Sdf, UsdShade

ROOT = Path(__file__).resolve().parents[1]
SCENES = ROOT / "omniverse/scenes"
sys.path.insert(0, str(ROOT / "omniverse/scripts"))


@pytest.fixture(scope="module")
def site():
    stage = Usd.Stage.Open(str(SCENES / "waisi.usda"))
    assert not stage.GetCompositionErrors()
    return stage


def _texture(shader, name):
    source = shader.GetInput(name).GetConnectedSource()
    assert source, (shader.GetPath(), name)
    texture = source[0]
    file = texture.GetInput("file").Get()
    assert file.resolvedPath and Path(file.resolvedPath).is_file(), file
    assert texture.GetInput("st").HasConnectedSource()
    return texture


def _rtg_finish(model):
    materials = model.GetChild("Materials")
    paint = UsdShade.Material(materials.GetChild("RTG_deep_cobalt_blue_steel")).ComputeSurfaceSource()[0]
    rubber = UsdShade.Material(materials.GetChild("RTG_matte_black_tires")).ComputeSurfaceSource()[0]
    gloss = paint.GetInput("clearcoat").Get()
    rough = paint.GetInput("roughness").Get()
    tire_rough = rubber.GetInput("roughness").Get()
    assert 0 < gloss <= 1 and 0 < rough < .45 < tire_rough <= 1, model.GetPath()
    _texture(paint, "normal")
    _texture(rubber, "normal")
    tint = _texture(paint, "diffuseColor").GetInput("scale").Get()
    assert tint and tuple(tint) != (1, 1, 1, 1)
    return gloss, rough, tire_rough, tint


def test_rtg_finish_survives_instancing_motion_and_sim2real(site):
    from waigaoqiao_iecs_edge_rtgs import EdgeYardInstances
    from waigaoqiao_iecs_yard import mount_yard_operating_model

    finish = _rtg_finish(site.GetPrimAtPath("/SurveyYardRTGModel"))
    assert _rtg_finish(site.GetPrimAtPath("/SurveyYardCompactRTGModel")) == finish
    rigs = site.GetPrimAtPath("/World/SurveyYardRTGs").GetChildren()
    assert len(rigs) == 96 and sum(rig.IsInstance() for rig in rigs) == 95
    for rig in rigs:
        assert _rtg_finish(rig.GetChild("Operating") or rig) == finish, rig.GetPath()
    crop = Usd.Stage.Open(str(SCENES / "sim2real_rtg220.usda"))
    assert _rtg_finish(crop.GetPrimAtPath("/World/Sim2Real/RTG220")) == finish

    fleet = EdgeYardInstances(site, Sdf.Layer.CreateAnonymous(), "/World/WaigaoqiaoEdgeFleet")
    assert _rtg_finish(fleet.authoring.GetPrimAtPath(fleet.path.AppendChild("Frame"))) == finish
    session = Sdf.Layer.CreateAnonymous()
    layers = site.GetSessionLayer().subLayerPaths
    layers.insert(0, session.identifier)
    try:
        with Usd.EditContext(site, session):
            operating = mount_yard_operating_model(site, next(rig for rig in rigs if rig.IsInstance()))
            assert _rtg_finish(operating.GetPrim()) == finish
    finally:
        layers.remove(session.identifier)


def _bound(prim):
    material = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()[0]
    assert material and material.ComputeSurfaceSource()[0], prim.GetPath()
    return material


def _check_sts(crane):
    assembly, = crane.GetChild("assembly").GetChildren()
    parts = assembly.GetChildren()
    frame, = [p.GetChild("Mesh_2") for p in parts if "岸桥柱架" in p.GetDisplayName()]
    looks = crane.GetChild("Looks")
    for name in ("weathered_warm_white", "deep_teal_blue"):
        material = _bound(frame.GetChild("Paint_" + name))
        assert material.GetPrim() == looks.GetChild("STS01_" + name)
        surface = material.ComputeSurfaceSource()[0]
        _texture(surface, "normal")
        tint = _texture(surface, "diffuseColor").GetInput("scale").Get()
        assert tuple(tint[:3]) == pytest.approx(tuple(surface.GetInput("diffuseColor").Get()))
        _texture(surface, "roughness")
        assert 0 < surface.GetInput("roughness").Get() < .55
    trolley, = [p for p in parts if p.GetDisplayName().startswith("小车架02")]
    cables = crane.GetChild("HongKongSpreader").GetChild("SuspensionCables")
    assert _bound(trolley.GetChild("Mesh_1")).GetPrim() == looks.GetChild("STS01_trolley_blue")
    assert _bound(cables).GetPrim() == looks.GetChild("STS01_hoist_rope")
    frame_blue = looks.GetChild("STS01_deep_teal_blue").GetChild("Surface")
    frame_color = frame_blue.GetAttribute("inputs:diffuseColor").Get()
    steel = _bound(frame.GetChild("Paint_oiled_steel")).ComputeSurfaceSource()[0]
    assert steel.GetInput("metallic").Get() > .5 > frame_blue.GetAttribute("inputs:metallic").Get()
    bogies = [p for p in parts if p.GetDisplayName().startswith("大车架-")]
    assert len(bogies) == 4
    for bogie in bogies:
        assert bogie.IsInstance(), bogie.GetPath()
        material = _bound(bogie.GetChild("Mesh").GetChild("Paint_deep_teal_blue"))
        assert material.ComputeSurfaceSource()[0].GetInput("diffuseColor").Get() != frame_color


def test_sts_paint_steel_and_trolley_are_bound_across_the_fleet(site):
    cranes = site.GetPrimAtPath("/World/ImportedCranes").GetChildren()
    assert len(cranes) == 16
    for crane in cranes:
        _check_sts(crane)


def test_ship_scan_population_mask_keeps_the_crane_finishes():
    pytest.importorskip("numpy")
    from sim2real_ship_stage import _open_stage

    stage = _open_stage("STS_08")
    assert not stage.GetCompositionErrors()
    _check_sts(stage.GetPrimAtPath("/World/ImportedCranes/STS_08"))


def test_project_scene_preserves_its_patina_and_matches_the_web_palette(site):
    root = "/World/PortAndRTG/_materials"
    mask = Usd.StagePopulationMask()
    mask.Add(root)
    stage = Usd.Stage.OpenMasked(str(SCENES / "smart_port_waigaoqiao.usda"), mask)
    for name in ("RTG_deep_cobalt_blue_steel", "RTG_safety_yellow_rails"):
        shader = UsdShade.Shader.Get(stage, f"{root}/{name}/Principled_BSDF")
        web = UsdShade.Shader.Get(site, f"/SurveyYardRTGModel/Materials/{name}/Principled_BSDF")
        assert _texture(shader, "diffuseColor").GetPrim().GetName() == "PortFinishpatina"
        assert _texture(shader, "roughness").GetPrim().GetName() == "PortFinishroughness"
        for key in ("roughness", "metallic", "clearcoat", "clearcoatRoughness"):
            assert shader.GetInput(key).Get() == web.GetInput(key).Get()
