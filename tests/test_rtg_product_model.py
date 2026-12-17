"""Check product mounts with Python or run the full geometry check with OpenUSD."""

from importlib.util import find_spec
from math import cos, radians, sin
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))
from rtg_product_catalog import DEVICES
from rtg_product_model import CAD, DEVICE_VIEWS, MOUNTS, RIG, TARGETS, build_model


def _cad_meshes(stage):
    """World-space polygon data and bounds for the five static CAD meshes."""
    import numpy as np
    from pxr import Usd, UsdGeom

    cache = UsdGeom.XformCache()
    for prim in Usd.PrimRange(stage.GetPrimAtPath(RIG)):
        if not prim.IsA(UsdGeom.Mesh):
            continue
        mesh = UsdGeom.Mesh(prim)
        matrix = np.asarray(cache.GetLocalToWorldTransform(prim))
        vertices = np.asarray(mesh.GetPointsAttr().Get()) @ matrix[:3, :3] + matrix[3, :3]
        points = vertices[np.asarray(mesh.GetFaceVertexIndicesAttr().Get())]
        counts = np.asarray(mesh.GetFaceVertexCountsAttr().Get())
        starts = counts.cumsum() - counts
        yield (points, starts, counts, np.minimum.reduceat(points, starts),
               np.maximum.reduceat(points, starts))


def _intersects(meshes, start, end):
    import numpy as np
    from pxr import Gf

    ray = Gf.Ray(start, end - start)
    lo, hi = np.minimum(start, end), np.maximum(start, end)
    for points, starts, counts, minimum, maximum in meshes:
        for i in np.flatnonzero(((minimum <= hi) & (maximum >= lo)).all(axis=1)):
            face = points[starts[i]:starts[i] + counts[i]]
            for j in range(1, len(face) - 1):
                hit, distance, *_ = ray.Intersect(Gf.Vec3d(*face[0]), Gf.Vec3d(*face[j]),
                                                  Gf.Vec3d(*face[j + 1]))
                if hit and 0 <= distance <= 1:
                    return True
    return False


class ProductModelTest(unittest.TestCase):
    @unittest.skipUnless(find_spec('pxr'), 'Needs OpenUSD')
    def test_idle_threshold_is_scoped_to_headless_product_lifetime(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from pxr import Sdf, Usd
        from rtg_product_view import ProductView, _shorten_idle_rendering

        stage = Usd.Stage.CreateInMemory()
        prim = stage.DefinePrim('/PortView')
        enabled = prim.CreateAttribute('omni:rtx:rt:ecoMode:enabled', Sdf.ValueTypeNames.Bool)
        threshold = prim.CreateAttribute('omni:rtx:rt:ecoMode:maxFramesWithoutChange', Sdf.ValueTypeNames.UInt)
        enabled.Set(True)
        threshold.Set(500)
        root = stage.GetRootLayer().ExportToString()
        settings = {'/smartport/webrtc/browserAgentOnly': True}
        viewport = SimpleNamespace(stage=stage, render_product_path=prim.GetPath())
        carb = SimpleNamespace(settings=SimpleNamespace(get_settings=lambda: settings))
        utility = SimpleNamespace(get_viewport_from_window_name=lambda name: viewport)
        view = ProductView.__new__(ProductView)
        view.closed = True  # No RTX context needed for checking USD overrides.
        with patch.dict(sys.modules, {'carb': carb, 'carb.settings': carb.settings,
                                      'omni.kit.viewport.utility': utility}):
            settings['/app/window/enabled'] = True
            self.assertIsNone(_shorten_idle_rendering())
            settings['/app/window/enabled'] = False
            for original in (500, 90):
                if original == 90:
                    with Usd.EditContext(stage, stage.GetSessionLayer()):
                        threshold.Set(original)
                view._idle_override = _shorten_idle_rendering()
                self.assertEqual(threshold.Get(), 30)
                view.close()
                self.assertEqual(threshold.Get(), original)
            view._idle_override = _shorten_idle_rendering()
            with Usd.EditContext(stage, stage.GetSessionLayer()):
                threshold.Set(12)
            view.close()
            self.assertEqual(threshold.Get(), 12)
            self.assertIsNone(_shorten_idle_rendering())
        self.assertEqual(stage.GetRootLayer().ExportToString(), root)

    def test_inspection_targets_cover_catalog_and_follow_mounting_axes(self):
        self.assertEqual(set(TARGETS), {device['id'] for device in DEVICES})
        self.assertEqual(DEVICE_VIEWS.keys(), TARGETS.keys())
        self.assertEqual(len(set(TARGETS.values())), len(TARGETS))
        for left, right in (('C8', 'C9'), ('L14', 'L17'), ('C18', 'C19'), ('C21', 'C20')):
            self.assertGreater(TARGETS[left][1], 0.)
            self.assertLess(TARGETS[right][1], 0.)
        self.assertLess(TARGETS['RTK1'][0], 0.)
        self.assertGreater(TARGETS['RTK2'][0], 0.)
        self.assertEqual(TARGETS['C22'][2], 9.8)
        self.assertEqual(TARGETS['C26'][1], 2.)
        for n in range(18, 22):
            self.assertEqual(TARGETS[f'C{n}'][2], 4.65)
            self.assertEqual(TARGETS[f'L{n}'][2], 1.3)

    @unittest.skipUnless(find_spec('pxr') and find_spec('numpy'), 'Needs OpenUSD and NumPy')
    def test_inspection_rays_are_clear_and_mounts_touch_unmodified_cad(self):
        from pxr import Gf, Sdf, Usd, UsdGeom

        stage = Usd.Stage.CreateInMemory()
        self.assertEqual(build_model(stage), TARGETS)
        self.assertFalse(Sdf.Layer.FindOrOpen(CAD.as_posix()).dirty)
        self.assertEqual(UsdGeom.GetStageUpAxis(stage), 'Z')
        self.assertEqual(UsdGeom.GetStageMetersPerUnit(stage), 1.)
        meshes = list(_cad_meshes(stage))
        self.assertEqual(len(meshes), 5)
        for key, mount in MOUNTS.items():
            with self.subTest(key=key):
                body = stage.GetPrimAtPath(f'/World/Devices/{key}/Body')
                self.assertTrue(body.IsInstance())
                self.assertTrue(body.GetPrototype().GetChildren())
                center = Gf.Vec3d(*mount.point)
                yaw, pitch, radius = mount.view
                a, b = radians(yaw), radians(pitch)
                eye = center + radius * Gf.Vec3d(cos(a)*cos(b), sin(a)*cos(b), sin(b))
                self.assertFalse(_intersects(meshes, center, eye))
                # Probe 9 mm either side of the intended contact surface.
                axis = 'xyz'.index(mount.anchor)
                face = Gf.Vec3d(center)
                face[axis] = mount.surface
                delta = Gf.Vec3d(0.)
                delta[axis] = .009
                self.assertTrue(_intersects(meshes, face - delta, face + delta))

    @unittest.skipUnless(find_spec('pxr'), 'Needs OpenUSD')
    def test_shared_rtk_pair_sits_on_deck_outside_trolley_travel(self):
        from pxr import Usd, UsdGeom

        stage = Usd.Stage.CreateInMemory()
        build_model(stage)
        bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default'])
        trolley = bounds.ComputeWorldBound(stage.GetPrimAtPath(RIG + '/Trolley')).ComputeAlignedRange()
        transforms = UsdGeom.XformCache()
        for key in ('RTK1', 'RTK2'):
            with self.subTest(key=key):
                body = stage.GetPrimAtPath(f'/World/Devices/{key}/Body')
                self.assertTrue(body.GetChild('Radome') and body.GetChild('Foot'))
                # The packed asset must match the inspection markers after a rebuild.
                self.assertEqual(tuple(transforms.GetLocalToWorldTransform(body).ExtractTranslation()),
                                 MOUNTS[key].point)
                antenna = bounds.ComputeWorldBound(body).ComputeAlignedRange()
                self.assertAlmostEqual(antenna.GetMin()[2], MOUNTS[key].surface, places=5)
                if key == 'RTK1':
                    self.assertLess(antenna.GetMax()[1], trolley.GetMin()[1])
                else:
                    self.assertGreater(antenna.GetMin()[1], trolley.GetMax()[1])


if __name__ == '__main__':
    unittest.main()
