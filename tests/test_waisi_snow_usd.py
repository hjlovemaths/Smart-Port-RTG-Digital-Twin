"""Snow, manual time and rain must coexist without editing any source layers."""
from pathlib import Path
import sys

import pytest

pytest.importorskip("pxr")
from pxr import Usd, UsdGeom, UsdRender, UsdShade  # noqa: E402

PORT = Path(__file__).resolve().parents[1] / "omniverse"
sys.path.insert(0, str(PORT / "scripts"))
import harbor_daylight  # noqa: E402
import rain_pavement  # noqa: E402
import smart_port_environment as env  # noqa: E402
import smart_port_time_of_day as clock  # noqa: E402
import snow_particles  # noqa: E402
import waisi_snow  # noqa: E402
from waisi_wear import MODELS, PALETTE  # noqa: E402


@pytest.fixture
def stage():
    mask = Usd.StagePopulationMask([
        env.WAISI_DAYLIGHT_PATH, env.WEATHER_ROOT_PATH, waisi_snow.ROOT, "/Render",
        MODELS, "/World/_materials", "/World/QuayWorkLanePavement", "/World/QuayLaneMarkings",
        "/World/WaigaoqiaoReferenceFacilities/Landside/StreetOffice", "/World/WaisiFacades",
        "/World/SurveyYardRTGs/RTG_4A", "/World/SurveyYardRTGs/RTG_4C",
    ])
    stage = Usd.Stage.OpenMasked(str(PORT / "scenes/waisi.usda"), mask)
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        UsdRender.Product.Define(stage, "/Render/Yard")
    clock.apply_time(stage, 13.)
    yield stage
    env.apply_environment_mode(stage, "day")
    assert not stage.GetCompositionErrors()
    assert not stage.GetRootLayer().dirty
    assert stage.GetEditTarget().GetLayer() == stage.GetRootLayer()
    assert not stage.GetSessionLayer().subLayerPaths
    assert stage not in snow_particles._active


def _binding(stage, path):
    return stage.GetPrimAtPath(path).GetRelationship("material:binding").GetTargets()[0]


def test_roofs_preserve_paint_and_rain_switch_restores_bindings(stage):
    boxes = [f"{MODELS}/C{feet}_{color}" for feet in (20, 40) for color in PALETTE]
    roofs = [box + "/PaintedRoof" for box in boxes]
    sides = [box + "/AgedSides" for box in boxes]
    paths = roofs + [MODELS + "/Vessel/Deck/Forecastle",
                     "/World/WaigaoqiaoReferenceFacilities/Landside/StreetOffice/Roof",
                     "/World/QuayWorkLanePavement"]
    original = {p: _binding(stage, p) for p in paths + sides}
    for previous in ("day", "rain"):
        env.apply_environment_mode(stage, previous)
        env.apply_environment_mode(stage, "雪天")
        assert not rain_pavement.rain_layer(stage)
        assert all(_binding(stage, p) != original[p] for p in paths)
        assert all(_binding(stage, p) == original[p] for p in sides)
        for roof in roofs:
            snowy = _binding(stage, roof)
            assert snowy.HasPrefix(roof)
            shader = UsdShade.Material.Get(stage, snowy).ComputeSurfaceSource("mdl")[0]
            assert shader.GetSourceAssetSubIdentifier("mdl") == "SnowCoating"
            assert shader.GetSourceAsset("mdl").resolvedPath
            assert shader.GetInput("box_roof").Get() and shader.GetInput("paint_map").Get().resolvedPath
        assert env.update_weather_animation(stage, 3.)
        flakes = UsdGeom.Mesh.Get(stage, snow_particles.FLAKES)
        assert flakes.ComputeVisibility() == "inherited"
        env.apply_environment_mode(stage, "rain")
        assert flakes.ComputeVisibility() == "invisible"
        assert not waisi_snow.snow_layer(stage) and rain_pavement.rain_layer(stage)
        assert all(_binding(stage, p) == original[p] for p in roofs)
        env.apply_environment_mode(stage, "day")
        assert all(_binding(stage, p) == original[p] for p in paths + sides)


def test_snow_grades_clock_and_late_viewport(stage):
    sky = stage.GetPrimAtPath(env.WAISI_DAYLIGHT_PATH + "/Looks/HarborProceduralSky/Shader")
    product = stage.GetPrimAtPath("/Render/Yard")
    sun = stage.GetPrimAtPath(env.WAISI_DAYLIGHT_PATH + "/DaySun").GetAttribute("inputs:intensity")
    strength = sky.GetAttribute("inputs:snow_strength")
    assert strength.Get() == 0.
    dry = sun.Get()
    env.apply_environment_mode(stage, "snow")
    layer = waisi_snow.snow_layer(stage)
    path = _binding(stage, MODELS + "/C40_oxide_red/PaintedRoof").AppendChild("Surface")
    cover = stage.GetPrimAtPath(path).GetAttribute("inputs:cover")
    previous = (0., 0., 0., 0., -dry)
    for i, amount in enumerate(env.SNOW_AMOUNT_LABELS):
        controls = env.apply_weather_controls(stage, snow_amount=amount, wind_speed_mps=i*3.)
        assert controls["snow_amount"] == env.current_snow_amount(stage) == amount
        assert env.update_weather_animation(stage, 3.+i)
        count = len(UsdGeom.Mesh.Get(stage, snow_particles.FLAKES).GetFaceVertexCountsAttr().Get())
        visibility = product.GetAttribute("omni:rtx:fog:endDist").Get()
        values = (count, strength.Get(), cover.Get(), 1./visibility, -sun.Get())
        assert all(a < b for a, b in zip(previous, values))
        previous = values
        assert waisi_snow.snow_layer(stage) == layer
    clock.apply_time(stage, 21.)
    assert sky.GetAttribute("inputs:daylight").Get() == 0.
    assert env.current_snow_amount(stage) == "torrential" and strength.Get() == 1.
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        late = UsdRender.Product.Define(stage, "/Render/Driver").GetPrim()
        harbor_daylight.configure_sky_product(late, estuary=True)
    assert late.GetAttribute("omni:rtx:fog:endDist").Get() == visibility
    env.apply_environment_mode(stage, "day")
    assert env.current_environment_mode(stage) == "night" and clock.current_hour(stage) == 21.
    assert strength.Get() == 0. and not env.update_weather_animation(stage, 8.)
