"""CPU-only checks against the project's actual RTG220 USD operating layer."""

from math import radians, tan
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))

try:
    from pxr import Gf, Usd, UsdGeom
except ImportError:
    raise unittest.SkipTest('Requires the Kit USD Python environment')

import numpy as np

from sim2real_amls_scene import AmlsScene, PATH, SLOT_CORNERS
from sim2real_amls_view import CORNERS, SENSOR_RESOLUTION
from sim2real_stage_motion import RIG


# Waisi 4C / R03, projected from PortMapData into the RTG220 survey frame.
BAY_016 = (0.60988546, -3.25076063)
BAY_PITCH = 3.25076145


def _screen(spec, position):
    eye, aim, up, angle = spec
    view = Gf.Matrix4d().SetLookAt(Gf.Vec3d(*eye), Gf.Vec3d(*aim), Gf.Vec3d(*up))
    x, y, z = view.Transform(Gf.Vec3d(*position))
    assert z < 0
    scale = -.5 / (z * tan(radians(angle / 2)))
    return .5 + x * scale, .5 - y * scale * 16 / 9


class SpreaderCameras(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scene = AmlsScene()

    def test_sensor_frame_keeps_target_and_spreader_marks(self):
        scene = self.scene
        width, height = SENSOR_RESOLUTION
        for area in ('yard', 'internal', 'external'):
            for feet in (20, 40):
                for operation in ('pick', 'place'):
                    for tier in (range(1, 5) if area == 'yard' else (1,)):
                        scene.select(area, operation, feet, tier, 'normal')
                        focal = (width / 2) / tan(radians(scene.optics('C3')[-1] / 2))
                        target = (scene.arm + .25) * focal / (scene.distance - scene.target_z)
                        # Include approach offset, 2 degrees of yaw and half the marker width.
                        span = scene.marker_arm + .25 + scene.half * radians(2) + .10
                        z = scene.marker_z + 1.55 + (2.591 if operation == 'place' else 0.)
                        spreader = span * focal / (scene.distance - z)
                        self.assertLess(max(target, spreader), height / 2)

    def test_40ft_uses_both_odd_bays_with_the_original_centre_seam(self):
        scene = self.scene
        mesh = UsdGeom.Mesh.Get(scene.stage, SLOT_CORNERS)
        original = mesh.GetPointsAttr().GetPropertyStack()[-1].default
        scene.select('yard', 'place', 40, 1, 'normal')
        self.assertFalse(mesh.GetHoleIndicesAttr().Get())
        np.testing.assert_array_equal(mesh.GetPointsAttr().Get(), original)
        faces = np.asarray(mesh.GetFaceVertexIndicesAttr().Get()).reshape(-1, 4)
        yellow = np.asarray(mesh.GetDisplayColorPrimvar().ComputeFlattened())[:, 0] > .5
        paint = np.asarray(mesh.GetPointsAttr().Get())[faces[yellow], :2]
        # Each odd bay retains all four Ls, including the inward-facing
        # pair at the seam. Each L consists of two yellow strokes.
        for bay, center_y in ((15, 0.), (17, -2 * BAY_PITCH)):
            for side, end in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
                with self.subTest(bay=bay, side=side, end=end):
                    local = (paint - (BAY_016[0], center_y)) * (side, end)
                    work = local[((local > 0) & (local < (1.4, 3.2))).all(axis=(1, 2))]
                    self.assertEqual(len(work), 2)
                    np.testing.assert_allclose(work.min(axis=1).max(axis=0), (1.2355, 3.0875), atol=1e-5)

    def test_40ft_yard_stack_is_on_even_bay_016_between_existing_stacks(self):
        scene = self.scene
        for operation in ('pick', 'place'):
            for tier in range(1, 5):
                with self.subTest(operation=operation, tier=tier):
                    scene.select('yard', operation, 40, tier, 'normal')
                    scene.move(*scene.target, 0., False, 1)
                    np.testing.assert_allclose((scene.cx, scene.cy), BAY_016, atol=1e-5)
                    target = scene.stage.GetPrimAtPath(PATH + '/Target')
                    center = UsdGeom.XformCache().GetLocalToWorldTransform(target).ExtractTranslation()
                    np.testing.assert_allclose(center, (*BAY_016, scene.contact), atol=1e-5)
                    # Instance IDs encode bay, row, tier. Keep the adjacent
                    # 40 ft stacks in 012 and 020 when replacing 015/R03.
                    hidden = set(scene.stock.GetInvisibleIdsAttr().Get())
                    visible = set(scene.stock.GetIdsAttr().Get()) - hidden
                    self.assertIn(1531, hidden)
                    self.assertTrue({1231, 2031} <= visible)
                    inner = np.array((1.2355, BAY_PITCH + 3.0875))
                    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default'])
                    for name in ['Cargo'] + [f'Stack{i}' for i in range(tier - 1)]:
                        prim = scene.stage.GetPrimAtPath(PATH + '/' + name)
                        box = bounds.ComputeWorldBound(prim).ComputeAlignedRange()
                        for edge in (box.GetMin(), box.GetMax()):
                            clearance = inner - abs(np.array(edge)[:2] - BAY_016)
                            np.testing.assert_allclose(clearance, (.0165, .24226145), atol=1e-5)
                    floor = operation == 'place' and tier == 1
                    self.assertAlmostEqual(scene.target_z, .008 if floor else .001, places=5)
                    self.assertAlmostEqual(scene.arm, 1.268 if floor else 1.138)
                    self.assertAlmostEqual(scene.reach, BAY_PITCH + 3.12 if floor else 6.007, places=5)

    def test_40ft_overview_frames_both_ground_slots_and_raised_spreader(self):
        scene = self.scene
        for operation in ('pick', 'place'):
            for tier in range(1, 5):
                with self.subTest(operation=operation, tier=tier):
                    scene.select('yard', operation, 40, tier, 'normal')
                    overview = scene.optics('overview')
                    np.testing.assert_allclose(overview[1][:2], BAY_016, atol=1e-5)
                    for side in (-1, 1):
                        for end in (-1, 1):
                            for z in (-.137, scene.pose[2] + scene.marker_z):
                                point = (BAY_016[0] + side * 1.268, BAY_016[1] + end * (BAY_PITCH + 3.12), z)
                                u, v = _screen(overview, point)
                                self.assertTrue(0 < u < 1 and 0 < v < 1, (point, u, v))

    def test_40ft_motion_is_relative_to_even_bay_for_rig_cargo_and_lenses(self):
        scene = self.scene
        scene.select('yard', 'place', 40, 2, 'normal')
        sensor = scene.optics('C3')
        np.testing.assert_allclose(_screen(sensor, (*BAY_016, scene.contact)), (.5, .5), atol=1e-6)
        scene.move(0., 0., 0., .58, True, 1)
        before = [scene.optics(name)[0] for name in CORNERS]
        for i, eye in enumerate(before):
            self.assertGreater((1 if i % 2 == 0 else -1) * (eye[1] - BAY_016[1]), 5.9925)
        scene.move(.12, -.19, 0., .58, True, 1)
        xy = np.array(BAY_016) + (.12, -.19)
        world = UsdGeom.XformCache().GetLocalToWorldTransform(scene.body.GetPrim())
        for point in (world.Transform(scene.contact_datum), scene.pads.Get(), scene.cargo.Get()):
            np.testing.assert_allclose(point[:2], xy, atol=1e-5)
        self.assertEqual(scene.optics('C3'), sensor)
        after = [scene.optics(name)[0] for name in CORNERS]
        np.testing.assert_allclose(np.subtract(after, before), [(.12, -.19, 0.)] * 4, atol=1e-6)
        scene.move(.12, -.19, 0., .58, False, 1)
        np.testing.assert_allclose(scene.cargo.Get()[:2], BAY_016, atol=1e-5)

    def test_switching_away_from_40ft_yard_restores_survey(self):
        scene = self.scene
        mesh = UsdGeom.Mesh.Get(scene.stage, SLOT_CORNERS)
        original = mesh.GetPointsAttr().GetPropertyStack()[-1].default
        paint = scene.stage.GetPrimAtPath(RIG + '/Materials/rtg_spreader_safety_yellow/Principled_BSDF')
        for area, feet in (('yard', 20), ('internal', 40), ('external', 40)):
            with self.subTest(area=area, feet=feet):
                scene.select('yard', 'pick', 40, 2, 'normal')
                self.assertAlmostEqual(scene.cy, BAY_016[1], places=5)
                self.assertTrue(scene.stage.GetPrimAtPath(PATH + '/BayFill'))
                self.assertTrue(paint.GetAttribute('inputs:emissiveColor').Get()[0] > 0)
                self.assertFalse(mesh.GetHoleIndicesAttr().Get())
                np.testing.assert_array_equal(mesh.GetPointsAttr().Get(), original)
                scene.select(area, 'place', feet, 1, 'normal')
                self.assertFalse(scene.stage.GetPrimAtPath(PATH + '/BayFill'))
                self.assertFalse(paint.GetAttribute('inputs:emissiveColor').HasAuthoredValueOpinion())
                self.assertEqual(scene.cy, 0.)
                self.assertEqual(scene.pose[1], 0.)
                self.assertEqual(scene.optics('C3')[0][1], 0.)
                self.assertEqual(scene.optics('overview')[1][1], 0.)
                self.assertAlmostEqual(scene.reach, 3.12 if feet == 20 else 6.007)
                self.assertFalse(mesh.GetHoleIndicesAttr().Get())
                np.testing.assert_array_equal(mesh.GetPointsAttr().Get(), original)

    def test_cad_tracks_contact_datum_and_retracts(self):
        scene = self.scene
        for feet, length in ((40, 12.317), (20, 6.185), (40, 12.317)):
            scene.select('internal', 'pick', feet, 1, 'normal')
            scene.move(.12, -.19, 1.8, .58, False, 1)
            self.assertEqual(scene.size.Get(), feet)
            self.assertTrue(scene.body.GetPrim().IsActive())
            self.assertTrue(scene.body.GetPrim().GetChild('rtg_spreader_twistlock_red'))
            low, high = scene.body.GetExtentAttr().Get()
            self.assertAlmostEqual(high[1] - low[1], length, places=3)
            world = UsdGeom.XformCache().GetLocalToWorldTransform(scene.body.GetPrim())
            contact = world.Transform(scene.contact_datum)
            self.assertTrue(Gf.IsClose(contact, Gf.Vec3d(*scene.pose[:3]), 1e-6))

    def test_cab_is_left_and_each_camera_follows_its_corner(self):
        scene = self.scene
        self.assertEqual(CORNERS, ('C5', 'C4', 'C6', 'C7'))
        for feet, pitch in ((20, 2.9265), (40, 5.9925)):
            scene.select('internal', 'pick', feet, 1, 'normal')
            scene.move(0., 0., 0., 1.32, False, 1)
            cab = (scene.cx, pitch + 1.5, 2.)
            self.assertLess(_screen(scene.optics('C3'), cab)[0], .5)
            before = {}
            for i, name in enumerate(CORNERS):
                side, end = (1 if i < 2 else -1), (1 if i % 2 == 0 else -1)
                lens = scene.optics(name)
                eye = before[name] = lens[0]
                self.assertGreater(side * (eye[0] - scene.cx), 1.)
                self.assertGreater(end * eye[1], pitch)
                if end == 1:
                    self.assertLess(_screen(lens, cab)[0], .5)
                for x in (-1.1295, 1.1295):
                    u, v = _screen(lens, (scene.cx + x, end * pitch, scene.contact))
                    self.assertTrue(0 < u < 1 and 0 < v < 1)
            scene.move(0., 0., 0., 0., False, 1)
            for name in CORNERS:
                eye = scene.optics(name)[0]
                self.assertEqual(before[name][:2], eye[:2])
                self.assertAlmostEqual(before[name][2] - eye[2], 1.32)


if __name__ == '__main__':
    unittest.main()
