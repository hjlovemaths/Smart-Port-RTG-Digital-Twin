"""Surveyed road, lane paint and RTG tyre paths during a snowfall."""
from pathlib import Path
import sys
import unittest

try:
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade
except ImportError:
    raise unittest.SkipTest("Requires OpenUSD")

PORT = Path(__file__).resolve().parents[1] / "omniverse"
sys.path.insert(0, str(PORT / "scripts"))
import rain_pavement as rain  # noqa: E402
import snow_pavement as snow  # noqa: E402


def _shader(stage, binding):
    return UsdShade.Material.Get(stage, binding.GetTargets()[0]).ComputeSurfaceSource("mdl")[0]


def test_snow_tracks_and_markings_follow_survey_and_revert():
    names = ["QuayWorkLanePavement", "QuayLaneMarkings/MedianWarning", "Yard_1G_StacksideWheelSurface",
             "MainlineQuay/WGQ_Apron_Concrete_Panels", "MainlineQuay/WGQ_Quay_Wall", "Water"]
    paths = names + ["_materials", "QuayLaneMarkings", "SMART_PORT_WEATHER", "SMART_PORT_SNOW"]
    mask = Usd.StagePopulationMask(["/World/" + name for name in paths])
    stage = Usd.Stage.OpenMasked(str(PORT / "scenes/waisi.usda"), mask)
    bindings = [stage.GetPrimAtPath("/World/" + name).GetRelationship("material:binding") for name in names]
    original = [rel.GetTargets() for rel in bindings]
    paint = UsdGeom.Xformable(bindings[1].GetPrim())
    session = stage.GetSessionLayer()
    layer = Sdf.Layer.CreateAnonymous("TestSnow.usda")
    session.subLayerPaths.insert(0, layer.identifier)
    depth = 0.
    for grade in ("light", "medium", "heavy", "torrential"):
        snow.apply(stage, layer, grade)
        road, stripe, runway, deck = [_shader(stage, rel) for rel in bindings[:4]]
        values = road.GetInput("weather").Get()
        assert values[0] > depth
        depth = values[0]
        assert road.GetSourceAssetSubIdentifier("mdl") == "SnowPavement"
        assert road.GetSourceAsset("mdl").resolvedPath
        assert not road.GetInput("marking").Get() and stripe.GetInput("marking").Get()
        assert not road.GetInput("runway").Get() and runway.GetInput("runway").Get()
        assert deck.GetInput("uv_scale").Get() == Gf.Vec2f(.5)
        for shader in (road, stripe, runway, deck):
            assert shader.GetInput("weather").Get() == values
            assert shader.GetInput("quay_span").Get() == Gf.Vec2f(-720, 697)
            assert shader.GetInput("quay_lanes").Get() == Gf.Vec3f(754.175, 1.54, 3.5)
        for field in ("drift_map", "grain_map", "albedo_map"):
            assert road.GetInput(field).Get().resolvedPath
        assert abs(paint.GetOrderedXformOps()[0].Get()[2] + .020) < 1.e-6
        assert [rel.GetTargets() for rel in bindings[4:]] == original[4:]

    session.subLayerPaths.remove(layer.identifier)
    assert [rel.GetTargets() for rel in bindings] == original
    assert not paint.GetOrderedXformOps()
    rain.wet_materials(stage, "medium", surveyed=True)
    assert _shader(stage, bindings[0]).GetSourceAssetSubIdentifier("mdl") == "RainPavement"
    assert road and road.GetInput("weather").Get() == values
    rain.remove_rain_layer(stage)
    layer = Sdf.Layer.CreateAnonymous("TestSnow.usda")
    session.subLayerPaths.insert(0, layer.identifier)
    snow.apply(stage, layer, "light")
    assert _shader(stage, bindings[0]).GetPrim() == road.GetPrim()
    assert road.GetInput("weather").Get()[0] < depth
    session.subLayerPaths.remove(layer.identifier)
    assert [rel.GetTargets() for rel in bindings] == original
    assert not stage.GetCompositionErrors()
    assert not stage.GetRootLayer().dirty
