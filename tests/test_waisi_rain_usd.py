"""Exercise the same Rain, grade and Clear calls that the Kit panel makes."""
from datetime import datetime
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

try:
    from pxr import Gf, Sdf, Tf, Usd, UsdGeom, UsdShade
except ImportError:
    raise unittest.SkipTest("Requires OpenUSD")

PORT = Path(__file__).resolve().parents[1] / "omniverse"
sys.path.insert(0, str(PORT / "scripts"))
import rain_pavement as pavement  # noqa: E402
import smart_port_environment as weather  # noqa: E402
import smart_port_time_of_day as clock  # noqa: E402
from rain_surface_effects import MOTION_PATH, SPLASH_PATH  # noqa: E402


class RainTests(unittest.TestCase):
    def setUp(self):
        mask = Usd.StagePopulationMask([
            "/World/KitDaylight", "/World/_materials", "/World/QuayWorkLanePavement",
            "/World/QuayLaneMarkings", "/World/MainlineQuay", "/World/Water",
            "/World/Landside", "/World/Bridge_05", weather.WEATHER_ROOT_PATH, "/Render",
        ])
        self.stage = Usd.Stage.OpenMasked(str(PORT / "scenes/waisi.usda"), mask)
        self.root = self.stage.GetRootLayer().ExportToString()
        self.asphalt = self.stage.GetPrimAtPath("/World/QuayWorkLanePavement")
        self.paint = self.stage.GetPrimAtPath("/World/QuayLaneMarkings/MedianWarning")

    def tearDown(self):
        if weather.current_environment_mode(self.stage) == "rain":
            weather.apply_environment_mode(self.stage, "day")
        self.assertIsNone(pavement.rain_layer(self.stage))
        self.assertNotIn(self.stage, weather._RAIN_SURFACE_EFFECTS)
        self.assertNotIn(self.stage, weather._RAIN_PARTICLE_BATCHES)
        self.assertFalse(self.stage.GetCompositionErrors())
        self.assertEqual(self.stage.GetRootLayer().ExportToString(), self.root)
        self.assertEqual(self.stage.GetEditTarget().GetLayer(), self.stage.GetRootLayer())

    def test_wet_bindings_use_original_albedo_without_touching_the_river(self):
        stage = self.stage
        clock.apply_time(stage, 14.)
        targets = [p.GetRelationship("material:binding") for p in (self.asphalt, self.paint)]
        dry = [rel.GetTargets() for rel in targets]
        water = stage.GetPrimAtPath("/World/Water").GetRelationship("material:binding").GetTargets()
        original = stage.GetPrimAtPath(dry[0][0].AppendChild("Image_Texture"))
        file = original.GetAttribute("inputs:file").Get().resolvedPath
        quay = stage.GetPrimAtPath("/World/MainlineQuay")
        mesh = quay.GetRelationship("material:binding")
        wall = quay.GetChild("WGQ_Quay_Wall").GetRelationship("material:binding")
        deck = quay.GetChild("WGQ_Apron_Concrete_Panels").GetRelationship("material:binding")
        original_quay = [r.GetTargets() for r in (mesh, wall, deck)]
        for _ in range(2):
            weather.apply_environment_mode(stage, "雨天")
            self.assertEqual([mesh.GetTargets(), wall.GetTargets()], original_quay[:2])
            self.assertNotEqual(deck.GetTargets(), original_quay[2])
            layer = pavement.rain_layer(stage)
            depth = 0.
            for grade in ("light", "medium", "heavy", "torrential"):
                weather.apply_weather_controls(stage, rain_amount=grade)
                self.assertEqual(pavement.rain_layer(stage), layer)
                offset = UsdGeom.Xformable(self.paint).GetOrderedXformOps()[0].Get()
                self.assertAlmostEqual(offset[2], -.020)
                wet = [UsdShade.Material.Get(stage, r.GetTargets()[0]).ComputeSurfaceSource("mdl")[0]
                       for r in targets]
                self.assertEqual(wet[0].GetSourceAssetSubIdentifier("mdl"), "RainPavement")
                self.assertTrue(wet[0].GetSourceAsset("mdl").resolvedPath)
                self.assertEqual(wet[0].GetInput("albedo_map").Get().resolvedPath, file)
                params = wet[0].GetInput("weather").Get()
                self.assertGreater(params[0], depth)
                self.assertEqual(params, wet[1].GetInput("weather").Get())
                depth = params[0]
                self.assertEqual(stage.GetPrimAtPath("/World/Water").GetRelationship(
                    "material:binding").GetTargets(), water)
            weather.apply_environment_mode(stage, "day")
            self.assertEqual(deck.GetTargets(), original_quay[2])
            self.assertEqual([rel.GetTargets() for rel in targets], dry)
            self.assertFalse(UsdGeom.Xformable(self.paint).GetOrderedXformOps())
            self.assertIsNone(pavement.rain_layer(stage))
            self.assertEqual(clock.current_hour(stage), 14.)
            self.assertFalse(clock.follows_clock(stage))

    def test_bridge_normals_survive_switch(self):
        import numpy as np

        mesh = UsdGeom.Mesh.Get(self.stage, "/World/Bridge_05")
        before = np.asarray(mesh.GetNormalsAttr().Get()).copy()
        weather.apply_environment_mode(self.stage, "rain")
        self.assertEqual(mesh.GetNormalsInterpolation(), UsdGeom.Tokens.uniform)
        packed = np.asarray(mesh.GetNormalsAttr().Get())
        expanded = np.repeat(packed, mesh.GetFaceVertexCountsAttr().Get(), axis=0)
        np.testing.assert_array_equal(expanded, before)
        weather.apply_environment_mode(self.stage, "day")
        self.assertEqual(mesh.GetNormalsInterpolation(), UsdGeom.Tokens.faceVarying)
        np.testing.assert_array_equal(np.asarray(mesh.GetNormalsAttr().Get()), before)

    def test_live_monitor_changes_wetness_without_replacing_bridge_buffers(self):
        from pxr import UsdRender
        from waisi_performance import configure_monitor_product

        stage = self.stage
        with Usd.EditContext(stage, stage.GetSessionLayer()):
            configure_monitor_product(UsdRender.Product.Define(stage, "/Render/Monitor").GetPrim())
        clock.apply_time(stage, 13.)
        bridge = UsdGeom.Mesh.Get(stage, "/World/Bridge_05")
        normals = bridge.GetNormalsAttr().Get()
        road = self.asphalt.GetRelationship("material:binding")
        original = road.GetTargets()
        surface = UsdShade.Material.Get(stage, original[0]).ComputeSurfaceSource()[0]
        coat = surface.GetInput("clearcoat")
        dry = coat.Get()
        for _ in range(2):
            weather.apply_environment_mode(stage, "rain")
            for grade in ("light", "torrential", "light"):
                weather.apply_weather_controls(stage, rain_amount=grade)
                self.assertAlmostEqual(coat.Get(), .75 * pavement.GRADES[grade][1])
                self.assertEqual(road.GetTargets(), original)
                self.assertEqual(bridge.GetNormalsInterpolation(), UsdGeom.Tokens.faceVarying)
                self.assertEqual(bridge.GetNormalsAttr().Get(), normals)
                self.assertFalse(pavement.rain_layer(stage).GetPrimAtPath(bridge.GetPath()))
            weather.apply_environment_mode(stage, "day")
            self.assertEqual(coat.Get(), dry)
            self.assertIsNone(pavement.rain_layer(stage))

    @patch.object(weather, "_active_camera_ground_xy", return_value=(950., 338.))
    def test_outside_classic_box_clock_dusk_and_animation(self, _camera):
        stage = self.stage
        with patch.object(clock, "port_now", return_value=datetime(2026, 6, 21, 12)):
            weather.apply_weather_controls(stage, wind_speed_mps=6, rain_amount="light")
            self.assertFalse(stage.GetPrimAtPath(weather.RAIN_EFFECT_PATH))
            weather.apply_environment_mode(stage, "rain")
            for i, (grade, count) in enumerate((("light", 100), ("medium", 350),
                                                ("heavy", 850), ("torrential", 2000))):
                weather.apply_weather_controls(stage, rain_amount=grade)
                self.assertTrue(weather.update_weather_animation(stage, i*.1))
                points = stage.GetPrimAtPath(MOTION_PATH).GetAttribute("points")
                self.assertEqual(len(points.Get()), 8 * count)
                self.assertEqual(UsdGeom.Imageable(stage.GetPrimAtPath(MOTION_PATH)).ComputeVisibility(),
                                 "inherited")
            self.assertEqual(tuple(stage.GetPrimAtPath(weather.AIR_RAIN_EFFECT_PATH)
                                   .GetAttribute("xformOp:translate").Get()), (950., 340., 0.))
        shader = stage.GetPrimAtPath(SPLASH_PATH + "/Material/Surface")
        light = shader.GetAttribute("inputs:emissiveColor")
        noon = light.Get()
        with patch.object(clock, "port_now", return_value=datetime(2026, 6, 21, 22)):
            clock.follow_clock(stage)
            self.assertLess(light.Get()[0], noon[0])
            self.assertEqual(weather.current_environment_mode(stage), "rain")
            self.assertEqual(weather.apply_environment_mode(stage, "day"), "night")
            self.assertTrue(clock.follows_clock(stage))
            self.assertFalse(weather.update_weather_animation(stage, 1.))
            self.assertEqual(UsdGeom.Imageable(stage.GetPrimAtPath(MOTION_PATH)).ComputeVisibility(),
                             "invisible")


def test_classic_pavement_restores_dry_binding_and_retains_shader():
    mask = Usd.StagePopulationMask(["/World/PortRealism", weather.ENVIRONMENT_ROOT_PATH,
                                    weather.WEATHER_ROOT_PATH, weather.NIGHT_STREET_LIGHTS_PATH])
    stage = Usd.Stage.OpenMasked(str(PORT / "scenes/smart_port.usda"), mask)
    rel = stage.GetPrimAtPath("/World/PortRealism/QuaySurfacing").GetRelationship("material:binding")
    dry = rel.GetTargets()
    weather.apply_environment_mode(stage, "rain")
    wet = UsdShade.Material.Get(stage, rel.GetTargets()[0])
    assert wet.ComputeSurfaceSource("mdl")[0].GetSourceAssetSubIdentifier("mdl") == "RainPavement"
    weather.apply_environment_mode(stage, "day")
    assert rel.GetTargets() == dry
    assert wet and pavement.rain_layer(stage) is None
    assert not stage.GetRootLayer().dirty


def test_rain_on_iso_panels_and_ship_instances_is_reversible():
    from waisi_wear import MODELS, PALETTE

    ship = "/World/PortPopulation/Berths/Vessel_04"
    mask = Usd.StagePopulationMask([MODELS, ship, "/World/KitDaylight", weather.WEATHER_ROOT_PATH])
    stage = Usd.Stage.OpenMasked(str(PORT / "scenes/waisi.usda"), mask)
    clock.apply_time(stage, 15.)
    boxes = [f"{MODELS}/C{size}_{colour}" for size in (20, 40) for colour in PALETTE]
    instance = ship + "/Model/Bay02/R10_T82/C01/Geometry/YardNative_dark_navy"
    assert stage.GetPrimAtPath(instance).IsInstanceProxy()
    boxes.append(instance)

    def materials(path):
        return (stage.GetPrimAtPath(path + "/AgedSides/Coating/Surface"),
                stage.GetPrimAtPath(path + "/PaintedRoof/Enamel/OmniPBR"))

    def paint(path):
        side, roof = materials(path)
        return (side.GetAttribute("inputs:diffuseColor").GetConnections(),
                roof.GetAttribute("inputs:diffuse_tint").Get(),
                roof.GetAttribute("inputs:reflection_roughness_texture_influence").Get())

    dry = [paint(path) for path in boxes]
    weather.apply_environment_mode(stage, "rain")
    for amount in ("light", "medium", "heavy", "torrential", "light"):
        weather.apply_weather_controls(stage, rain_amount=amount)
        strength = pavement.GRADES[amount][1]
        for path, (connections, tint, influence) in zip(boxes, dry):
            side, roof = materials(path)
            runoff = UsdShade.Shader(side).GetInput("normal").GetConnectedSource()[0]
            assert Path(runoff.GetInput("file").Get().resolvedPath).is_file()
            assert runoff.GetInput("sourceColorSpace").Get() == "raw"
            assert abs(runoff.GetInput("scale").Get()[0] - 2. * strength) < 1e-6
            assert abs(runoff.GetInput("bias").Get()[0] + strength) < 1e-6
            assert abs(side.GetAttribute("inputs:clearcoat").Get() - .78 * strength) < 1e-6
            original, current, rough = paint(path)
            assert original == connections and rough < influence
            assert (current - tint * (1. - .12 * strength)).GetLength() < 1e-6
    weather.apply_environment_mode(stage, "day")
    assert [paint(path) for path in boxes] == dry
    for path in boxes:
        side, _ = materials(path)
        assert not side.GetAttribute("inputs:normal").GetConnections()
        assert side.GetAttribute("inputs:clearcoat").Get() is None
    assert stage.GetPrimAtPath(instance).IsInstanceProxy()
    assert not stage.GetCompositionErrors()
    assert not stage.GetRootLayer().dirty


def test_runoff_survives_clear_and_reconnects_without_replacing_custom_normals():
    from waisi_wear import MODELS

    cargo = "/World/WaisiSouth/VisualCargo/C40_dark_navy"
    mask = Usd.StagePopulationMask([MODELS, cargo, "/World/KitDaylight", weather.WEATHER_ROOT_PATH])
    stage = Usd.Stage.OpenMasked(str(PORT / "scenes/waisi.usda"), mask)
    clock.apply_time(stage, 15.)
    session = stage.GetSessionLayer()
    coating = cargo + "/AgedSides/Coating"
    shaders = [Sdf.Path(coating + "/" + name) for name in ("Runoff", "RunoffUV")]
    with Usd.EditContext(stage, session):
        custom = MODELS + "/C40_warm_gray/AgedSides/Coating"
        output = UsdShade.Shader.Define(stage, custom + "/User").CreateOutput("rgb", Sdf.ValueTypeNames.Float3)
        mapped = UsdShade.Shader.Get(stage, custom + "/Surface").CreateInput("normal", Sdf.ValueTypeNames.Normal3f)
        mapped.ConnectToSource(output)
        surface = UsdShade.Shader.Get(stage, MODELS + "/C20_oxide_red/AgedSides/Coating/Surface")
        fixed = surface.CreateInput("normal", Sdf.ValueTypeNames.Normal3f)
        fixed.Set(Gf.Vec3f(0., 0., 1.))

    def check_normals():
        assert mapped.GetAttr().GetConnections() == [output.GetAttr().GetPath()]
        assert fixed.Get() == Gf.Vec3f(0., 0., 1.) and not fixed.GetAttr().GetConnections()

    def check_rain():
        source = stage.GetPrimAtPath(coating + "/Surface").GetAttribute("inputs:normal")
        assert source.GetConnections() == [shaders[0].AppendProperty("outputs:rgb")]
        assert stage.GetPrimAtPath(shaders[0]).GetAttribute("inputs:scale").Get()[0] > 0.
        check_normals()

    weather.apply_environment_mode(stage, "rain")
    check_rain()
    resynced = []

    def changes(notice, sender):
        resynced.extend(p for p in notice.GetResyncedPaths() if any(path.HasPrefix(p) for path in shaders))

    listener = Tf.Notice.Register(Usd.Notice.ObjectsChanged, changes, stage)
    try:
        for _ in range(2):
            weather.apply_environment_mode(stage, "day")
            assert pavement.rain_layer(stage) is None
            assert all(stage.GetPrimAtPath(path) for path in shaders)
            for name in ("inputs:scale", "inputs:bias"):
                assert stage.GetPrimAtPath(shaders[0]).GetAttribute(name).Get() is None
            assert not stage.GetPrimAtPath(coating + "/Surface").GetAttribute("inputs:normal").GetConnections()
            check_normals()
            weather.apply_environment_mode(stage, "rain")
            check_rain()
        assert not resynced, resynced[:5]
    finally:
        listener.Revoke()
        weather.apply_environment_mode(stage, "day")
    assert not stage.GetCompositionErrors() and not stage.GetRootLayer().dirty
