"""Exercise the composed near/far water, including the driver's idle mode."""
from pathlib import Path
import sys
import unittest

try:
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdShade
except ImportError:
    raise unittest.SkipTest("Requires OpenUSD")

PORT = Path(__file__).resolve().parents[1] / "omniverse"
sys.path.insert(0, str(PORT / "scripts"))
import smart_port_time_of_day as tod  # noqa: E402
import waisi_horizon as horizon  # noqa: E402
import waisi_water as water  # noqa: E402


class EstuaryTests(unittest.TestCase):
    def test_night_spill_reaches_all_four_container_faces_without_specular_glare(self):
        stage = Usd.Stage.OpenMasked(str(PORT / "scenes/waisi.usda"), Usd.StagePopulationMask(
            ["/World/WGQ_Inland_Background", "/World/KitDaylight"]))
        for hour in (22, 12, 22):
            tod.apply_time(stage, hour)
            sky = UsdLux.DistantLight.Get(stage, horizon.SKY_RETURN)
            self.assertEqual(sky.GetIntensityAttr().Get() > 0, hour == 12)
            self.assertEqual(sky.GetSpecularAttr().Get(), 0.)
            directions = []
            for path in (horizon.LAND_RETURN, horizon.SEA_RETURN):
                lamp = UsdLux.DistantLight.Get(stage, path)
                self.assertEqual(lamp.GetIntensityAttr().Get() > 0, hour == 22)
                self.assertEqual(UsdGeom.Imageable(lamp).ComputeVisibility(),
                                 "inherited" if hour == 22 else "invisible")
                self.assertEqual(lamp.GetSpecularAttr().Get(), 0.)
                self.assertFalse(lamp.GetPrim().GetAttribute("visibleInPrimaryRay").Get())
                directions.append(UsdGeom.Xformable(lamp).GetLocalTransformation().TransformDir(Gf.Vec3d.ZAxis()))
            for heading in (-28.3983, -32.1):
                for side in (0, 90, 180, 270):
                    normal = Gf.Rotation(Gf.Vec3d.ZAxis(), heading + side).TransformDir(Gf.Vec3d.XAxis())
                    self.assertGreater(max(Gf.Dot(normal, direction) for direction in directions), .5)
        self.assertFalse(stage.GetRootLayer().dirty)

    def test_horizon_and_window_lighting_are_visual_session_edits(self):
        windows = ["/World/PortPopulation/Berths/Vessel_01/Looks/BridgeGlass/Surface",
                   "/World/WaisiRiver/Looks/Glass/Surface",
                   "/World/WaisiEnvironment/Looks/M394F5F/PreviewSurface"]
        mask = Usd.StagePopulationMask(windows + ["/World/WGQ_Inland_Background", "/World/KitDaylight", horizon.ROOT])
        stage = Usd.Stage.OpenMasked(str(PORT / "scenes/waisi.usda"), mask)
        for hour in (12, 22, 12):
            tod.apply_time(stage, hour)
            for window in windows:
                value = stage.GetPrimAtPath(window).GetAttribute("inputs:emissiveColor").Get()
                self.assertEqual(value[0] > 0, hour == 22)
            fill = stage.GetPrimAtPath(horizon.FILL)
            self.assertFalse(fill.GetAttribute("visibleInPrimaryRay").Get())
            self.assertEqual(fill.GetAttribute("inputs:intensity").Get() > 0, hour == 22)
            for mesh in stage.GetPrimAtPath(horizon.ROOT).GetChildren():
                if mesh.GetTypeName() == "Mesh":
                    self.assertFalse(mesh.HasAPI("PhysicsCollisionAPI"))
                    self.assertTrue(all(abs(x) > 2850 and y < 190 for x, y, _ in mesh.GetAttribute("points").Get()))
        self.assertFalse(any(layer.dirty for layer in stage.GetUsedLayers() if layer != stage.GetSessionLayer()))

    def test_silt_and_geometry_stay_fixed_while_ripples_move(self):
        paths = ["/World/Water", "/World/WGQ_Distant_Estuary"]
        mask = Usd.StagePopulationMask(paths + [water.MATERIAL, "/World/KitDaylight", "/Render"])
        stage = Usd.Stage.OpenMasked(str(PORT / "scenes/waisi.usda"), mask)
        meshes = [stage.GetPrimAtPath(path) for path in paths]
        points = [mesh.GetAttribute("points").Get() for mesh in meshes]
        surface = stage.GetPrimAtPath(water.MATERIAL + "/Principled_BSDF")
        albedo = surface.GetAttribute("inputs:diffuseColor").GetConnections()
        self.assertTrue(albedo)
        tod.apply_time(stage, 12)
        uv = stage.GetPrimAtPath(water.WAVE_UV)
        self.assertAlmostEqual(uv.GetAttribute("inputs:scale").Get()[0], 22 / 96)
        for tex in ("Image_Texture", "Image_Texture_001"):
            texture = stage.GetPrimAtPath(water.MATERIAL + "/" + tex)
            self.assertEqual(texture.GetAttribute("inputs:st").GetConnections(),
                             [Sdf.Path(water.WAVE_UV + ".outputs:result")])
            self.assertTrue(Path(texture.GetAttribute("inputs:file").Get().resolvedPath).is_file())
        translation = uv.GetAttribute("inputs:translation")
        water.drift(stage, 11, None)
        moved = translation.Get()
        self.assertNotEqual(moved, Gf.Vec2f(0))
        tod.apply_time(stage, 21)
        self.assertEqual(translation.Get(), moved)
        water.drift(stage, 911, None)
        self.assertEqual(translation.Get(), moved)
        with Usd.EditContext(stage, stage.GetSessionLayer()):
            product = stage.DefinePrim("/Render/Idle", "RenderProduct")
            product.CreateAttribute("omni:rtx:rt:ecoMode:enabled", Sdf.ValueTypeNames.Bool).Set(True)
        water.drift(stage, 915, product.GetPath())
        self.assertEqual(translation.Get(), moved)
        self.assertEqual(surface.GetAttribute("inputs:diffuseColor").GetConnections(), albedo)
        for mesh, expected in zip(meshes, points):
            self.assertEqual(mesh.GetAttribute("points").Get(), expected)
            material, _ = UsdShade.MaterialBindingAPI(mesh).ComputeBoundMaterial()
            self.assertEqual(str(material.GetPath()), water.MATERIAL)
        self.assertFalse(any(layer.dirty for layer in stage.GetUsedLayers() if layer != stage.GetSessionLayer()))
