"""Check the actual hull and both ISO prototype families in the Waisi composition."""
from pathlib import Path
import sys
import unittest

try:
    from pxr import Usd, UsdShade
except ImportError:
    raise unittest.SkipTest("Requires OpenUSD")

PORT = Path(__file__).resolve().parents[1] / "omniverse"
sys.path.insert(0, str(PORT / "scripts"))
import waisi_wear as wear  # noqa: E402


class WearTests(unittest.TestCase):
    def setUp(self):
        self.boat = "/World/PortPopulation/Berths/Vessel_04"
        mask = Usd.StagePopulationMask([wear.MODELS, self.boat])
        self.stage = Usd.Stage.OpenMasked(str(PORT / "scenes/waisi.usda"), mask)

    def tearDown(self):
        self.assertFalse(self.stage.GetCompositionErrors())
        self.assertFalse(any(layer.dirty for layer in self.stage.GetUsedLayers()
                             if layer != self.stage.GetSessionLayer()))

    def assert_maps(self, surface, slots):
        for slot in slots:
            sampler = UsdShade.Shader(surface).GetInput(slot).GetConnectedSource()[0].GetPrim()
            file = sampler.GetAttribute("inputs:file").Get()
            self.assertTrue(Path(file.resolvedPath).is_file())
            self.assertEqual(sampler.GetAttribute("inputs:sourceColorSpace").Get(),
                             "sRGB" if slot == "diffuseColor" else "raw")

    def test_hull_uses_fairlead_stations_and_does_not_repaint_fittings(self):
        shell = self.stage.GetPrimAtPath(self.boat + "/Hull/ContinuousTopsides")
        points = shell.GetAttribute("points").Get()
        paint = self.stage.GetPrimAtPath(self.boat + "/Looks/HullNavy/Surface")
        colour = paint.GetAttribute("inputs:diffuseColor").Get()
        wear.configure_wear(self.stage)
        self.assertEqual(points, shell.GetAttribute("points").Get())
        self.assertEqual(colour, paint.GetAttribute("inputs:diffuseColor").Get())
        self.assert_maps(paint, ("diffuseColor", "normal", "roughness"))
        uv = shell.GetAttribute("primvars:st").Get()
        indices = shell.GetAttribute("faceVertexIndices").Get()
        self.assertEqual(len(uv), len(indices))
        for (u, v), corner in zip(uv, indices):
            _, station, height = points[corner]
            if station < 244:
                self.assertAlmostEqual(u * 248 - 4, station, places=4)
            self.assertAlmostEqual(v * 11 - .25, height, places=4)
        bottom = self.stage.GetPrimAtPath(self.boat + "/Looks/AntifoulingRed/Surface")
        self.assertFalse(bottom.GetAttribute("inputs:diffuseColor").GetConnections())
        before = self.stage.GetSessionLayer().ExportToString()
        wear.configure_wear(self.stage)
        self.assertEqual(before, self.stage.GetSessionLayer().ExportToString())

    def test_boxes_keep_roof_uvs_colours_markings_and_instancing(self):
        boxes = [p for p in self.stage.GetPrimAtPath(wear.MODELS).GetAllChildren()
                 if p.GetName().startswith(("C20_", "C40_"))]
        self.assertEqual(len(boxes), 12)
        attributes = ("points", "faceVertexCounts", "faceVertexIndices", "primvars:displayColor",
                      "smartPort:lowerOpeningCenters")
        before = [[p.GetAttribute(k).Get() for k in attributes] for p in boxes]
        old_uv = [p.GetAttribute("primvars:st").Get() for p in boxes]
        wear.configure_wear(self.stage)
        for i, prim in enumerate(boxes):
            self.assertEqual(before[i], [prim.GetAttribute(k).Get() for k in attributes])
            faces = set(prim.GetChild("AgedSides").GetAttribute("indices").Get())
            long = prim.GetName().startswith("C40_")
            self.assertEqual(len(faces), 66 if long else 34)
            roof = set(prim.GetChild("PaintedRoof").GetAttribute("indices").Get())
            self.assertTrue(faces.isdisjoint(roof))
            uv = prim.GetAttribute("primvars:st").Get()
            row = wear.PALETTE.index(prim.GetName()[4:])
            indices = memoryview(before[i][2]).tolist()
            offset = 0
            for face, count in enumerate(before[i][1]):
                corners = indices[offset:offset+count]
                offset += count
                if face in faces:
                    for index in corners:
                        u, v = uv[index]
                        self.assertEqual(u < 2 / 3, long)
                        self.assertEqual(int((1 - v) * 6), row)
                elif face in roof:
                    for index in corners:
                        self.assertEqual(uv[index], old_uv[i][index])
        path = self.boat + "/Model/Bay02/R10_T82/C01/Geometry/YardNative_dark_navy/AgedSides"
        part = self.stage.GetPrimAtPath(path)
        self.assertTrue(part.IsInstanceProxy())
        material = UsdShade.MaterialBindingAPI(part).ComputeBoundMaterial()[0]
        self.assert_maps(material.GetPrim().GetChild("Surface"), ("diffuseColor", "roughness"))

    def test_empty_stage_remains_empty(self):
        stage = Usd.Stage.CreateInMemory()
        wear.configure_wear(stage)
        self.assertTrue(stage.GetSessionLayer().empty)
