"""Native first-tier slot markings on a composed, read-only Waisi stage."""

from importlib.util import find_spec
import json
import math
from pathlib import Path
import sys
import unittest

import numpy as np


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'omniverse/scripts'))


@unittest.skipUnless(find_spec('pxr'), 'Needs OpenUSD')
class YardCornersTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from pxr import Usd

        cls.stage = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/waisi.usda'))

    def setUp(self):
        from sim2real_yard_corners import CornerDetector
        from sim2real_yard_data import scan

        self.detector = CornerDetector()
        self.data = scan(self.stage, 'RTG_220')

    def test_coverage_includes_all_rows_but_never_targets_occupied_slots(self):
        from sim2real_yard_data import catalog, scan

        before = self.stage.GetSessionLayer().ExportToString()
        for device in catalog(self.stage):
            data = scan(self.stage, device['id'])
            results = self.detector.sample(self.stage, data)
            json.dumps(results, allow_nan=False)
            rows = [(b['bay'], row) for b in data['bays'] for row in b['rows']]
            self.assertEqual(len(rows), len(results))
            for (bay, row), result in zip(rows, results):
                self.assertEqual((result['bay'], result['row']), (bay, row['row']))
                if row['tier']:
                    self.assertEqual(result['status'], 'occupied')
                    self.assertIsNone(result['center'])
                    self.assertIsNone(result['errorMm'])
                    continue
                self.assertEqual(result['status'], 'ok', (device['id'], result))
                self.assertLess(math.dist(result['center'], row['position']), .003)
                self.assertAlmostEqual(result['errorMm'], math.hypot(*result['offsetMm']), delta=.002)
                for corner, (sx, sy) in zip(result['corners'], ((-1, 1), (1, 1), (-1, -1), (1, -1))):
                    x, y = corner['point']
                    self.assertAlmostEqual(x, sx * 1.268, delta=.003)
                    self.assertAlmostEqual(y, sy * 3.12, delta=.003)
                    horizontal, vertical = corner['lines']
                    self.assertEqual(horizontal[1:], [y, x, y])
                    self.assertEqual(vertical[2:], [x, y])
                    self.assertEqual(vertical[0], x)
        self.assertEqual(before, self.stage.GetSessionLayer().ExportToString())

    def read_slot(self):
        return next(r for r in self.detector.sample(self.stage, self.data)
                    if r['bay'] == 17 and r['row'] == 1)

    def test_three_centimetre_limit_is_strict(self):
        # Move the survey datum relative to fixed paint, keeping the projection unchanged.
        ax, ay = self.data['axis']
        row = self.data['bays'][1]['rows'][0]
        east, north, z = row['position']
        across, along = self.read_slot()['offsetMm']
        for shift, expected in ((29.9, 'ok'), (30., 'offset'), (30.1, 'offset')):
            dx, dy = (across - shift) / 1000, along / 1000
            row['position'] = [east + ay * dx + ax * dy, north - ax * dx + ay * dy, z]
            result = self.read_slot()
            self.assertEqual(result['errorMm'], shift)
            self.assertEqual(result['status'], expected)

    def test_repeated_samples_follow_native_paint_transform_and_occupancy(self):
        from pxr import Gf, Usd, UsdGeom

        first = self.read_slot()
        self.assertIs(self.read_slot(), first)
        self.assertEqual(first['status'], 'ok')
        ax, ay = self.data['axis']
        session = self.stage.GetSessionLayer()
        self.addCleanup(session.Clear)
        with Usd.EditContext(self.stage, session):
            mesh = UsdGeom.Mesh.Get(self.stage, '/World/ContainerMarkings/Yard_4C_Corners')
            dx, dy = .040, -.028
            mesh.AddTranslateOp().Set(Gf.Vec3d(ay*dx + ax*dy, -ax*dx + ay*dy, 0.))
            shifted = self.read_slot()
            self.assertEqual(shifted['status'], 'offset')
            self.assertAlmostEqual(shifted['offsetMm'][0], 40, delta=2)
            self.assertAlmostEqual(shifted['offsetMm'][1], -28, delta=2)
            self.assertAlmostEqual(math.dist(first['center'], shifted['center']), math.hypot(dx, dy), delta=.001)
            self.data['bays'][1]['rows'][0]['tier'] = 1
            self.assertEqual(self.read_slot()['status'], 'occupied')
            self.data['bays'][1]['rows'][0]['tier'] = 0
            mesh.MakeInvisible()
            self.assertEqual(self.read_slot()['status'], 'missing')

    def test_one_missing_leg_cannot_use_an_adjacent_slot_or_the_survey(self):
        from pxr import Gf, Usd, UsdGeom

        self.assertEqual(self.read_slot()['status'], 'ok')
        session = self.stage.GetSessionLayer()
        self.addCleanup(session.Clear)
        with Usd.EditContext(self.stage, session):
            mesh = UsdGeom.Mesh.Get(self.stage, '/World/ContainerMarkings/Yard_4C_Corners')
            colors = mesh.GetDisplayColorPrimvar().Get()
            faces = np.asarray(mesh.GetFaceVertexIndicesAttr().Get()).reshape(-1, 4)
            centers = np.asarray(mesh.GetPointsAttr().Get())[faces].mean(axis=1)[:, :2]
            ax, ay = self.data['axis']
            origin = self.data['bays'][1]['rows'][0]['position'][:2]
            # Remove only the top-left upright in the session, retaining its dark outline.
            xy = (centers - origin) @ np.array([[ay, ax], [-ax, ay]])
            distance = np.linalg.norm(xy - [-1.268, 2.874], axis=1)
            index, = np.flatnonzero((distance < .008) & (np.asarray(colors)[:, 0] > .5))
            colors[int(index)] = Gf.Vec3f(.02, .02, .02)
            mesh.GetDisplayColorPrimvar().Set(colors)
            target = self.read_slot()
            self.assertEqual(target['status'], 'missing')
            self.assertEqual([bool(c) for c in target['corners']], [False, True, True, True])
            self.assertIsNone(target['center'])
            self.assertIsNone(target['offsetMm'])


if __name__ == '__main__':
    unittest.main()
