"""Exercise the real Waisi lamp models without loading the whole port or Kit UI."""
from pathlib import Path
from datetime import datetime
from types import ModuleType
import sys
import unittest
from unittest.mock import patch

try:
    from pxr import Gf, Usd, UsdGeom, UsdLux
except ImportError:
    raise unittest.SkipTest("Requires OpenUSD")

PORT = Path(__file__).resolve().parents[1] / "omniverse"
sys.path.insert(0, str(PORT / "scripts"))
import waisi_streetlights as lights  # noqa: E402
import smart_port_time_of_day as tod  # noqa: E402
import smart_port_environment as weather  # noqa: E402


class WaisiStreetlightsTests(unittest.TestCase):
    def setUp(self):
        mask = Usd.StagePopulationMask([
            lights.FIXTURES, lights.FACILITIES + "/Looks", lights.QUAY, "/World/KitDaylight", "/Render",
        ])
        self.stage = Usd.Stage.OpenMasked(str(PORT / "scenes/waisi.usda"), mask)
        self.stage.SetEditTarget(self.stage.GetSessionLayer())

    def tearDown(self):
        self.assertFalse(self.stage.GetCompositionErrors())
        self.assertFalse(any(layer.dirty for layer in self.stage.GetUsedLayers()
                             if layer != self.stage.GetSessionLayer()))

    def test_emitters_follow_surveyed_heads(self):
        lights.set_streetlights(self.stage, 1.)
        lamps = self.stage.GetPrimAtPath(lights.ROOT).GetChildren()
        self.assertEqual(len(lamps), 179 + 145 + 15)
        cache = UsdGeom.XformCache()
        for lamp in lamps:
            self.assertTrue(lamp.IsA(UsdLux.DiskLight))
            self.assertFalse(UsdLux.ShadowAPI(lamp).GetShadowEnableAttr().Get())
            self.assertEqual(UsdLux.ShapingAPI(lamp).GetShapingConeAngleAttr().Get(), 78.)
            kind, name = lamp.GetName().split("_", 1)
            if kind == "Quay":
                heads = self.stage.GetPrimAtPath(lights.QUAY + "/Heads")
                mast = heads.GetAttribute("positions").Get()[int(name)]
                # Arm points along local +Y, 0.88 m above the surveyed mast.
                lens = Gf.Vec3d(mast) + Gf.Vec3d(0, 1.908, .644)
                center = cache.GetLocalToWorldTransform(heads).Transform(lens)
            else:
                pole = self.stage.GetPrimAtPath(f"{lights.FIXTURES}/{kind}/{name}")
                self.assertTrue(pole.IsInstance())
                mesh = pole.GetChild("Detail_EEE7D2" if kind == "Road" else "LEDOptics")
                points = mesh.GetAttribute("points").Get()
                center = cache.GetLocalToWorldTransform(mesh).Transform(Gf.Vec3d(*(
                    (min(axis) + max(axis)) / 2 for axis in zip(*points)
                )))
            position = cache.GetLocalToWorldTransform(lamp).ExtractTranslation()
            self.assertLess((center - position - Gf.Vec3d(0, 0, .06)).GetLength(), .001)

    def test_dim_and_switch_without_changing_hardware(self):
        yard = self.stage.GetPrimAtPath(lights.FIXTURES + "/Yard").GetChildren()[0]
        lenses = [
            lights.FACILITIES + "/Looks/MEEE7D2/PreviewSurface",
            lights.QUAY + "/Looks/Optics/PreviewSurface",
            str(yard.GetPath()) + "/Looks/LEDOptics/Surface",
        ]
        for scale in (0., .5, 1., 1., .5, 0., 1.):
            lights.set_streetlights(self.stage, scale)
            lamps = self.stage.GetPrimAtPath(lights.ROOT).GetChildren()
            self.assertEqual(len(lamps), 339)
            for lamp in lamps:
                self.assertEqual(UsdLux.DiskLight(lamp).GetIntensityAttr().Get(), scale * lights.NIGHT_POWER)
                self.assertEqual(UsdGeom.Imageable(lamp).ComputeVisibility(), "inherited" if scale else "invisible")
            self.assertEqual(UsdGeom.Imageable(yard).ComputeVisibility(), "inherited")
            for path in lenses:
                emission = self.stage.GetPrimAtPath(path).GetAttribute("inputs:emissiveColor")
                self.assertEqual(emission.Get(), Gf.Vec3f(75, 67, 55) * scale)

    def test_no_fixtures_no_edits(self):
        stage = Usd.Stage.CreateInMemory()
        with Usd.EditContext(stage, stage.GetSessionLayer()):
            lights.set_streetlights(stage, 1)
        self.assertTrue(stage.GetSessionLayer().empty)

    def test_real_clock_drives_sky_sun_haze_and_lights_in_session_only(self):
        stage = self.stage
        product = stage.DefinePrim("/Render/Viewport", "RenderProduct")
        stage.SetEditTarget(stage.GetRootLayer())
        self.assertTrue(tod._environment_ready(stage))
        root = weather.WAISI_DAYLIGHT_PATH
        sky = stage.GetPrimAtPath(root + "/DayHarborSky")
        sun = stage.GetPrimAtPath(root + "/DaySun")
        for month, hour, night in ((12, 18, True), (6, 18, False), (6, 23, True), (6, 0, True), (6, 12, False)):
            with patch.object(tod, "port_now", return_value=datetime(2026, month, 21, hour)):
                profile = tod.follow_clock(stage)
            self.assertTrue(tod.follows_clock(stage))
            self.assertEqual(tod.current_hour(stage), hour)
            self.assertEqual(weather.current_environment_mode(stage), "night" if night else "day")
            self.assertTrue(sky.GetRelationship("material:binding").GetTargets())
            shader = stage.GetPrimAtPath(root + "/Looks/HarborProceduralSky/Shader")
            self.assertAlmostEqual(shader.GetAttribute("inputs:elevation").Get(), profile["elevation"], places=4)
            self.assertEqual(sun.GetAttribute("inputs:intensity").Get() == 0, night)
            self.assertIs(product.GetAttribute("omni:rtx:fog:enabled").Get(), True)
            self.assertIs(product.GetAttribute("omni:rtx:rtpt:lightcache:cached:enabled").Get(), not night)
            self.assertEqual(product.GetAttribute("omni:rtx:rtpt:maxBounces").Get(), 4)
            self.assertEqual(product.GetAttribute("omni:rtx:rtpt:maxRoughness").Get(), .5)
            self.assertGreater(product.GetAttribute("omni:rtx:fog:start:distance").Get(), 250)
            self.assertEqual(product.GetAttribute("omni:rtx:fog:color").Get()[0] < .25, night)
            self.assertEqual(product.GetAttribute("omni:rtx:background:source:type").Get(), "domeLight")
            power = UsdLux.DiskLight.Get(stage, lights.SHARED).GetIntensityAttr().Get()
            self.assertEqual(power, lights.NIGHT_POWER if night else 0)
        tod.apply_time(stage, 0)
        self.assertFalse(tod.follows_clock(stage))
        self.assertEqual(len(stage.GetPrimAtPath(lights.ROOT).GetChildren()), 339)

    def test_afternoon_yard_switch_is_independent_of_road_lights(self):
        stage = self.stage
        yard = stage.GetPrimAtPath(lights.FIXTURES + "/Yard").GetChildren()[0]
        optics = stage.GetPrimAtPath(str(yard.GetPath()) + "/Looks/LEDOptics/Surface")
        for hour, minute, on in [(15,59,False),(16,0,True),(18,0,True),(0,0,True),(9,0,False)]:
            with patch.object(tod, "port_now", return_value=datetime(2026,6,21,hour,minute)):
                profile = tod.follow_clock(stage)
            self.assertEqual(bool(optics.GetAttribute("inputs:emissiveColor").Get()[0]),on)
            for prim in stage.GetPrimAtPath(lights.ROOT).GetChildren():
                level = float(on) if prim.GetName().startswith("Yard_") else profile["lamp_fraction"]
                self.assertEqual(UsdLux.DiskLight(prim).GetIntensityAttr().Get(),level*lights.NIGHT_POWER)
                if level:
                    self.assertEqual(UsdGeom.Imageable(prim).ComputeVisibility(),"inherited")

    def test_minute_change_publishes_sky_together_without_rebinding(self):
        from pxr import Tf

        stage = self.stage
        tod.apply_time(stage, 12)
        notifications = []

        def changed(notice, sender):
            notifications.append([str(p) for p in notice.GetChangedInfoOnlyPaths()])

        listener = Tf.Notice.Register(Usd.Notice.ObjectsChanged, changed, stage)
        try:
            tod.apply_time(stage, 12 + 1 / 60)
        finally:
            listener.Revoke()
        self.assertFalse(any("material:binding" in p for paths in notifications for p in paths))
        updates = [paths for paths in notifications if any("HarborProceduralSky/Shader" in p for p in paths)]
        self.assertEqual(len(updates), 1)
        self.assertTrue(any(p.endswith("inputs:cloud_phase") for p in updates[0]))
        self.assertTrue(any(p.endswith("inputs:azimuth") for p in updates[0]))

    def _select_rain_for_lighting(self, amount):
        # This population mask has the actual lighting rig but deliberately
        # excludes the yard, pavement and rain geometry.
        root = self.stage.GetPrimAtPath(weather.WAISI_DAYLIGHT_PATH)
        with weather._session_edit_context(self.stage):
            if amount:
                weather._set_attribute(root, weather.RAIN_AMOUNT_ATTRIBUTE, amount, "Token")
            weather._set_attribute(root, weather.ENVIRONMENT_MODE_ATTRIBUTE, "rain" if amount else "day", "Token")

    def test_rain_preserves_clock_and_restores_daylight_after_grade_changes(self):
        stage = self.stage
        product = stage.DefinePrim("/Render/Viewport", "RenderProduct")
        stage.SetEditTarget(stage.GetRootLayer())
        tod.apply_time(stage, 12)
        root = weather.WAISI_DAYLIGHT_PATH
        sky = stage.GetPrimAtPath(root + "/DayHarborSky")
        binding = sky.GetRelationship("material:binding").GetTargets()
        shader = stage.GetPrimAtPath(root + "/Looks/HarborProceduralSky/Shader")
        strength = shader.GetAttribute("inputs:rain_strength")
        sun = UsdLux.DistantLight.Get(stage, root + "/DaySun")
        lamp = UsdLux.DiskLight.Get(stage, lights.SHARED).GetIntensityAttr()
        fog = product.GetAttribute("omni:rtx:fog:endDist")
        sampling = product.GetAttribute("omni:rtx:rtpt:lightcache:cached:enabled")

        def values():
            return (strength.Get(), sun.GetIntensityAttr().Get(), sun.GetAngleAttr().Get(),
                    lamp.Get(), fog.Get(), product.GetAttribute("omni:rtx:fog:color").Get())

        clear = previous = values()
        for amount in ("light", "medium", "heavy", "torrential"):
            self._select_rain_for_lighting(amount)
            tod.apply_time(stage, 12)
            self.assertFalse(tod.follows_clock(stage))
            self.assertEqual(weather.current_environment_mode(stage), "rain")
            self.assertEqual(sky.GetRelationship("material:binding").GetTargets(), binding)
            self.assertGreater(strength.Get(), previous[0])
            self.assertLess(sun.GetIntensityAttr().Get(), previous[1])
            self.assertGreater(sun.GetAngleAttr().Get(), previous[2])
            self.assertGreater(lamp.Get(), previous[3])
            self.assertLess(lamp.Get(), lights.NIGHT_POWER)
            self.assertLess(fog.Get(), previous[4])
            self.assertFalse(sampling.Get())
            previous = values()
            tod.apply_time(stage, 12)
            self.assertEqual(values(), previous)

        with patch.object(tod, "port_now", return_value=datetime(2026, 6, 21, 23)):
            tod.follow_clock(stage)
        self.assertTrue(tod.follows_clock(stage))
        self.assertEqual(weather.current_environment_mode(stage), "rain")
        self.assertEqual(lamp.Get(), lights.NIGHT_POWER)
        self.assertEqual(sun.GetIntensityAttr().Get(), 0.)
        self.assertEqual(fog.Get(), previous[4])
        self.assertLess(product.GetAttribute("omni:rtx:fog:color").Get()[0], .1)
        self._select_rain_for_lighting(None)
        tod.apply_time(stage, 12)
        self.assertTrue(sampling.Get())
        self.assertEqual(values(), clear)

    def test_night_detail_changes_only_sampling_and_survives_a_day_cycle(self):
        stage = self.stage
        product = stage.DefinePrim("/Render/Viewport", "RenderProduct")
        stage.SetEditTarget(stage.GetRootLayer())
        tod.apply_time(stage, 22.)
        sampling = product.GetAttribute("omni:rtx:rtpt:lightcache:cached:enabled")
        self.assertFalse(sampling.Get())
        tod.set_night_detail(stage, True)
        self.assertTrue(sampling.Get())
        self.assertFalse(tod.follows_clock(stage))
        self.assertEqual(tod.current_hour(stage), 22.)
        tod.apply_time(stage, 12.)
        tod.apply_time(stage, 22.)
        self.assertTrue(sampling.Get())
        tod.set_night_detail(stage, False)
        self.assertFalse(sampling.Get())
        self.assertEqual(len(stage.GetPrimAtPath(lights.ROOT).GetChildren()), 339)
        self.assertEqual(UsdLux.DiskLight.Get(stage, lights.SHARED).GetIntensityAttr().Get(), lights.NIGHT_POWER)

    def test_driver_product_added_after_clock_start_uses_shared_sky(self):
        from pxr import Sdf

        stage = self.stage
        tod.apply_time(stage, 12)
        # DriverViewport has a separate session over the main session layer.
        layer = Sdf.Layer.CreateAnonymous("driver.usda")
        layer.subLayerPaths = [stage.GetSessionLayer().identifier]
        driver = Usd.Stage.OpenMasked(stage.GetRootLayer(), layer, stage.GetPopulationMask())
        driver.SetEditTarget(layer)
        product = driver.DefinePrim("/Render/Driver", "RenderProduct")
        carb = ModuleType("carb")
        carb.settings = ModuleType("carb.settings")
        carb.settings.get_settings = lambda: {tod.STREAM_SKY_SETTING: True}
        with patch.dict(sys.modules, {"carb": carb, "carb.settings": carb.settings}):
            self.assertTrue(tod.sync_stream_background(driver, product.GetPath()))
        self.assertEqual(product.GetAttribute("omni:rtx:background:source:type").Get(), "domeLight")
        daytime = product.GetAttribute("omni:rtx:fog:color").Get()
        self.assertEqual(product.GetAttribute("omni:rtx:rtpt:maxBounces").Get(), 4)
        self.assertFalse(stage.GetPrimAtPath("/Render/Driver"))
        self.assertEqual(UsdLux.DiskLight.Get(driver, lights.SHARED).GetIntensityAttr().Get(), 0)
        tod.apply_time(stage, 0)
        with patch.dict(sys.modules, {"carb": carb, "carb.settings": carb.settings}):
            self.assertTrue(tod.sync_stream_background(driver, product.GetPath()))
        self.assertLess(product.GetAttribute("omni:rtx:fog:color").Get()[0], .1 * daytime[0])
        self.assertEqual(UsdLux.DiskLight.Get(driver, lights.SHARED).GetIntensityAttr().Get(), lights.NIGHT_POWER)
        self.assertEqual(tod.current_hour(driver), 0)
        self._select_rain_for_lighting("heavy")
        tod.apply_time(stage, 12)
        with patch.dict(sys.modules, {"carb": carb, "carb.settings": carb.settings}):
            self.assertTrue(tod.sync_stream_background(driver, product.GetPath()))
        self.assertEqual(product.GetAttribute("omni:rtx:fog:endDist").Get(),
                         weather.RAIN_ATMOSPHERE_PROFILES["heavy"][3])
        self.assertEqual(product.GetAttribute("omni:rtx:background:source:type").Get(), "domeLight")


if __name__ == "__main__":
    unittest.main()
