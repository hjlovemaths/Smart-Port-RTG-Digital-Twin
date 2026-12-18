"""Work-light alignment and isolation on the actual Waisi USD crane fleet."""
from pathlib import Path
import math
import sys
import unittest

try:
    from pxr import Gf, Usd, UsdGeom, UsdLux
except ImportError:
    raise unittest.SkipTest("Requires OpenUSD")

PORT = Path(__file__).resolve().parents[1] / "omniverse"
sys.path.insert(0, str(PORT / "scripts"))
import waisi_crane_lighting as lights  # noqa: E402


def fixtures(crane):
    return [light for root in (crane, crane.GetChild("HongKongSpreader"))
            for light in root.GetChild("WaisiWorkLights").GetChildren() if light.IsA(UsdLux.DiskLight)]


def position(prim):
    return UsdGeom.XformCache().GetLocalToWorldTransform(prim).ExtractTranslation()


class CraneLightingTests(unittest.TestCase):
    def setUp(self):
        mask = Usd.StagePopulationMask([lights.FLEET, "/World/KitDaylight", "/World/STSControls/STS_01"])
        self.stage = Usd.Stage.OpenMasked(str(PORT / "scenes/waisi.usda"), mask)
        self.stage.SetEditTarget(self.stage.GetSessionLayer())
        self.crane = self.stage.GetPrimAtPath(lights.FLEET + "/STS_01")

    def tearDown(self):
        self.assertFalse(self.stage.GetCompositionErrors())
        self.assertFalse(any(layer.dirty for layer in self.stage.GetUsedLayers()
                             if layer != self.stage.GetSessionLayer()))

    def test_all_surveyed_cranes_dim_without_unhiding_legacy_lights(self):
        legacy = self.stage.GetPrimAtPath("/World/STSControls/STS_01/Gantry/Boom/NightWorkLights")
        old_power = legacy.GetChild("Deck_0_0").GetChild("Flood").GetAttribute("inputs:intensity")
        self.assertEqual(old_power.Get(), 1500000.)
        cranes = self.stage.GetPrimAtPath(lights.FLEET).GetChildren()
        self.assertEqual(len(cranes), 16)
        for scale in (0, 1, .5, .5, 0, 1):
            lights.set_crane_lights(self.stage, scale)
            lamps = [lamp for crane in cranes for lamp in fixtures(crane)]
            self.assertEqual(len(lamps), 64)
            for name in ("Red", "LED"):
                surface = self.stage.GetPrimAtPath(f"{lights.ROOT}/Looks/{name}/Surface")
                self.assertEqual(surface.GetAttribute("inputs:emissiveColor").Get()[0] > 0, scale > 0)
            for lamp in lamps:
                self.assertTrue(lamp.IsA(UsdLux.DiskLight))
                self.assertFalse(UsdLux.ShadowAPI(lamp).GetShadowEnableAttr().Get())
                self.assertEqual(UsdGeom.Imageable(lamp).ComputeVisibility(), "inherited" if scale else "invisible")
                self.assertEqual(lamp.GetAttribute("inputs:intensity").Get(), scale * lights.DECK_POWER)
            self.assertEqual(legacy.GetAttribute("visibility").Get(), "invisible")
            self.assertEqual(legacy.GetParent().GetParent().GetParent().GetAttribute("visibility").Get(), "invisible")
            self.assertEqual(old_power.Get(), 1500000.)

    def test_fixtures_ride_the_gantry_and_trolley_without_changing_cad(self):
        trolley = self.crane.GetChild("HongKongSpreader")
        before = [position(anchor) for anchor in (self.crane, trolley)]
        lights.set_crane_lights(self.stage, 1.)
        self.assertEqual(before, [position(anchor) for anchor in (self.crane, trolley)])
        head, inner, portal, pickup = fixtures(self.crane)
        for lamp, height in ((head, 40.94), (inner, 40.94), (portal, 11.67), (pickup, 38.85)):
            world = UsdGeom.XformCache().GetLocalToWorldTransform(lamp)
            self.assertAlmostEqual(world.ExtractTranslation()[2], height, delta=.02)
            self.assertTrue(Gf.IsClose(world.TransformDir(-Gf.Vec3d.ZAxis()), -Gf.Vec3d.ZAxis(), .0001))
        old_head, old_pickup = position(head), position(pickup)
        frame = self.crane.GetChild("WaisiWorkLights")
        mast, tip = (frame.GetChild(name) for name in ("Mast", "Tip"))
        self.assertGreater(position(mast)[2], position(head)[2] + 20)
        self.assertGreater((position(tip) - old_head).GetLength(), 10)
        self.assertLess(abs(position(tip)[2] - old_head[2]), 1.)
        # Move only the anonymous test session, without starting Kit or any controller.
        UsdGeom.Xformable(trolley).AddTranslateOp().Set(Gf.Vec3d(1000, 0, 0))
        self.assertAlmostEqual((position(pickup) - old_pickup).GetLength(), 1., places=5)
        self.assertEqual(position(head), old_head)
        UsdGeom.Imageable(self.crane).MakeInvisible()
        lights.set_crane_lights(self.stage, .75)
        self.assertEqual(UsdGeom.Imageable(pickup).ComputeVisibility(), "invisible")
        self.assertEqual(UsdGeom.Imageable(head).ComputeVisibility(), "invisible")

    def test_ground_return_follows_the_portal_dimmer_without_specular_highlights(self):
        for scale in (0., 1., .5, 0.):
            lights.set_crane_lights(self.stage, scale)
            patch = self.crane.GetChild("WaisiWorkLights").GetChild("GroundReturn")
            portal = fixtures(self.crane)[2]
            world = UsdGeom.XformCache().GetLocalToWorldTransform(patch)
            normal = world.TransformDir(-Gf.Vec3d.ZAxis())
            self.assertTrue(Gf.IsClose(normal, Gf.Vec3d.ZAxis(), .0001))
            # Waisi rail datum lies slightly above the global Z origin.
            self.assertAlmostEqual(position(patch)[2] - position(self.crane)[2], .22, places=3)
            self.assertLess(math.dist(position(patch)[:2], position(portal)[:2]), .001)
            self.assertFalse(patch.GetAttribute("visibleInPrimaryRay").Get())
            self.assertEqual(patch.GetAttribute("inputs:specular").Get(), 0.)
            self.assertEqual(patch.GetAttribute("inputs:intensity").Get(), 147000. * scale)
            self.assertEqual(UsdGeom.Imageable(patch).ComputeVisibility(), "inherited" if scale else "invisible")

    def test_instance_preview_keeps_cad_instanced_and_honors_hiding(self):
        self.crane.SetInstanceable(True)
        self.assertTrue(self.crane.IsInstance())
        lights.set_crane_lights(self.stage, 1.)
        self.assertFalse(self.crane.GetChild("WaisiWorkLights"))
        root = self.stage.GetPrimAtPath(lights.ROOT + "/STS_01_Trolley")
        pickup = root.GetChild("Pickup")
        self.assertAlmostEqual(position(pickup)[2], 38.85, delta=.02)
        UsdGeom.Imageable(self.crane).MakeInvisible()
        lights.set_crane_lights(self.stage, 1.)
        self.assertEqual(UsdGeom.Imageable(pickup).ComputeVisibility(), "invisible")
        self.assertTrue(self.crane.IsInstance())


if __name__ == "__main__":
    unittest.main()
