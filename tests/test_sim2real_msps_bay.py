"""Read existing 4C lane numbers in the private MSPS session."""
from importlib.util import find_spec
import json
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))
import sim2real_msps_bay as bay


@unittest.skipUnless(find_spec('pxr'), 'Needs OpenUSD')
class BayCameraTest(unittest.TestCase):
    def setUp(self):
        from pxr import Usd
        from sim2real_stage_motion import SCENE

        self.stage = Usd.Stage.Open(SCENE.as_posix())
        self.camera = bay.BayCamera(self.stage)

    def test_travel_in_both_directions_including_bay_seams(self):
        centers = self.camera.centers
        for number, y in centers.items():
            n, delta = self.camera.read(y)
            self.assertEqual(n, number)
            self.assertAlmostEqual(delta, 0., delta=.005)
        for mm in range(-6560, 6561, 5):
            y = mm / 1000
            number, delta = self.camera.read(y)
            self.assertIn(number, centers)
            self.assertAlmostEqual(centers[number] + delta, y, delta=.005)
            self.assertLessEqual(abs(delta), 3.26)
        for y in (-3.26, -3.24, 3.24, 3.26):
            self.assertEqual(self.camera.read(y)[0], min(centers, key=lambda n: abs(y - centers[n])))

    def test_reading_depends_on_visible_word_and_offset_not_station_lookup(self):
        camera = self.camera
        center = camera.origin
        source = center - round(camera.centers[17] * bay.SCALE)
        camera.strip[:, center-100:center+100] = camera.strip[:, source-100:source+100]
        self.assertEqual(camera.read(0.)[0], 17)
        camera.strip = np.roll(camera.strip, 25, axis=1)
        self.assertAlmostEqual(camera.read(0.)[1], .125, delta=.005)
        camera.strip[:] = False
        self.assertEqual(camera.read(0.), (None, None))
        for y in (-12., 12., float('nan')):
            self.assertEqual(camera.read(y), (None, None))

    def test_references_original_mesh_and_material_without_painting_a_second_set(self):
        from pxr import Usd, UsdShade
        from sim2real_stage_motion import SCENE

        original = Usd.Stage.Open(SCENE.with_name('waisi.usda').as_posix())
        lane = original.GetPrimAtPath(bay.LABELS)
        mesh = self.stage.GetPrimAtPath(bay.LABELS)
        self.assertTrue(mesh.HasAuthoredReferences())
        for field in ('points', 'faceVertexIndices', 'faceVertexCounts'):
            self.assertEqual(mesh.GetAttribute(field).Get(), lane.GetAttribute(field).Get())
        binding = UsdShade.MaterialBindingAPI(mesh).ComputeBoundMaterial()[0]
        self.assertEqual(binding.GetPath(), lane.GetRelationship('material:binding').GetTargets()[0])
        self.assertAlmostEqual(self.camera.x, -6.76, delta=.02)
        self.assertFalse(self.stage.GetPrimAtPath('/World/Sim2Real/Yard/MspsPaint'))
        self.assertFalse(self.stage.GetRootLayer().dirty)
        self.assertFalse(self.stage.GetCompositionErrors())
        self.stage.GetSessionLayer().Clear()
        self.assertFalse(self.stage.GetPrimAtPath(bay.LABELS))

    def test_normal_and_satellite_loss_follow_the_same_original_markings(self):
        from pxr import Gf
        from sim2real_msps_motion import Exercise
        from sim2real_msps_view import lens

        for signal in ('fixed', 'lost', 'backup'):
            sim = Exercise(self.camera)
            sim.configure('assist', 13, signal, False, 0)
            json.dumps(sim.result, allow_nan=False)
            if signal == 'backup':
                continue
            seen = set()
            for _ in range(180):
                number = sim.result['bay']
                seen.add(number)
                _, _, boxes = lens(sim, Gf.Matrix4d(1.), 'auto')
                self.assertEqual(list(boxes), [str(number)])
                self.assertAlmostEqual(boxes[str(number)][0], .5 + sim.result['bayDelta'] / bay.VIEW_WIDTH, places=5)
                sim.advance()
            self.assertEqual(seen, {13, 15, 17})
            self.assertTrue(sim.aligned)
            self.assertLess(abs(sim.pose['gantry'] - self.camera.centers[13]), .05)


if __name__ == '__main__':
    unittest.main()
