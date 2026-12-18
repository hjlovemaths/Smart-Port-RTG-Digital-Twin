"""Exercise Waisi river traffic in memory, without a renderer or live controls."""
import math
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

try:
    from pxr import Gf, Sdf, Tf, Usd, UsdGeom
except ImportError:
    raise unittest.SkipTest("Requires OpenUSD")

PORT = Path(__file__).resolve().parents[1] / "omniverse"
sys.path.insert(0, str(PORT / "scripts"))
import waisi_wakes as wakes  # noqa: E402


class WakeTests(unittest.TestCase):
    def setUp(self):
        mask = Usd.StagePopulationMask([wakes.RIVER, "/Render"])
        self.stage = Usd.Stage.OpenMasked(str(PORT / "scenes/waisi.usda"), mask)
        self.owner = SimpleNamespace()
        self.name = "HarborTugWest"
        self.boat = self.stage.GetPrimAtPath(wakes.RIVER + "/" + self.name)

    def tearDown(self):
        self.assertFalse(self.stage.GetCompositionErrors())
        self.assertFalse(any(layer.dirty for layer in self.stage.GetUsedLayers()
                             if layer != self.stage.GetSessionLayer()))

    def tick(self, time):
        wakes.tick_wakes(self.stage, self.owner, time)
        return self.boat.GetChild("UnderwayFoam")

    def test_river_boats_keep_their_positions_and_one_surface_per_boat(self):
        boats = [self.stage.GetPrimAtPath(wakes.RIVER + "/" + name) for name in wakes.BOATS]
        poses = [UsdGeom.Xformable(boat).GetLocalTransformation() for boat in boats]
        mesh = self.tick(0)
        before = mesh.GetAttribute("primvars:st").Get()
        self.tick(.125)
        self.assertNotEqual(before, mesh.GetAttribute("primvars:st").Get())
        self.assertTrue(wakes.FOAM.is_file())
        for boat, pose in zip(boats, poses):
            self.assertEqual(UsdGeom.Xformable(boat).GetLocalTransformation(), pose)
            for old in ("Froth", "Ripple", "Swirl"):
                self.assertEqual(UsdGeom.Imageable(boat.GetChild(old)).ComputeVisibility(), "invisible")
            mesh = UsdGeom.Mesh(boat.GetChild("UnderwayFoam"))
            points = mesh.GetPointsAttr().Get()
            self.assertEqual(len(points), len(mesh.GetPrim().GetAttribute("primvars:st").Get()))
            self.assertLess(max(mesh.GetFaceVertexIndicesAttr().Get()), len(points))
            self.assertEqual(mesh.GetExtentAttr().Get(), UsdGeom.PointBased.ComputeExtent(points))
            self.assertTrue(all(0 < p[2] < .3 for p in points))
        self.assertEqual(self.stage.GetEditTarget().GetLayer(), self.stage.GetRootLayer())
        self.tick(124)
        self.assertEqual(self.owner._wake_tracks[self.name].speed, wakes.BOATS[self.name][2])

    def test_cached_shapes_match_direct_evaluation_at_arbitrary_phases(self):
        # Exercise arbitrary moments and the wrap, including speeds high
        # enough to reach both the power and trail length limits.
        for length, beam, speed in (*wakes.BOATS.values(), (74., 13., 15.)):
            for phase in (.0002, 8.2725, 20.778, 71.314, 95.9999):
                track = wakes.Track(speed, phase)
                xyz, st = wakes._geometry(track, Gf.Matrix4d(1.), length, beam)
                fast_xyz, fast_st = wakes._steady_geometry(track, length, beam)
                self.assertEqual(len(xyz), len(fast_xyz))
                self.assertEqual(len(st), len(fast_st))
                self.assertLess(max((p-q).GetLength() for p, q in zip(xyz, fast_xyz)), 3e-5)
                self.assertLess(max((p-q).GetLength() for p, q in zip(st, fast_st)), 3e-6)

    def test_one_notice_for_the_fleet_and_no_rewrite_when_time_repeats(self):
        self.tick(0.)
        mesh = self.tick(1.)
        self.assertEqual(mesh.GetRelationship("material:binding").GetTargets(), [Sdf.Path(wakes.LOOK)])
        changes = []

        def collect(notice, stage):
            changes.append(list(notice.GetChangedInfoOnlyPaths()))

        listener = Tf.Notice.Register(Usd.Notice.ObjectsChanged, collect, self.stage)
        try:
            self.tick(1.125)
            self.assertEqual(len(changes), 1)
            self.assertEqual(len(changes[0]), len(wakes.BOATS)*3)
            with patch.object(wakes, "_steady_geometry", side_effect=AssertionError("duplicate draw")):
                self.tick(1.125)
            self.assertEqual(len(changes), 1)
        finally:
            listener.Revoke()

    def test_inherited_mesh_updates_only_the_current_session(self):
        mesh = self.tick(0.)
        first = mesh.GetAttribute("points").Get()
        layer = Sdf.Layer.CreateAnonymous("preview.usda")
        layer.subLayerPaths = [self.stage.GetSessionLayer().identifier]
        preview = Usd.Stage.OpenMasked(self.stage.GetRootLayer(), layer, self.stage.GetPopulationMask())
        wakes.tick_wakes(preview, self.owner, 1.)
        wakes.tick_wakes(preview, self.owner, 1.33)
        self.assertNotEqual(preview.GetPrimAtPath(mesh.GetPath()).GetAttribute("points").Get(), first)
        self.assertEqual(mesh.GetAttribute("points").Get(), first)
        self.tick(2.)
        self.tick(2.125)
        self.assertNotEqual(mesh.GetAttribute("points").Get(), first)

    def test_forward_turn_keeps_earlier_wash_in_world_space_and_fades_on_stop(self):
        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
            center = self.boat.GetAttribute("xformOp:translate")
            yaw = self.boat.GetAttribute("xformOp:rotateZ")
            yaw.Set(0.)
            center.Set(Gf.Vec3d(0., 0., -5.4))
            self.tick(0)
            for t in range(1, 16):
                center.Set(Gf.Vec3d(5*t, 0., -5.4))
                self.tick(t)
            state = self.owner._wake_tracks[self.name]
            self.assertAlmostEqual(state.speed, 5.)
            for j in range(1, 7):
                theta = math.radians(j*10)
                yaw.Set(j*10.)
                center.Set(Gf.Vec3d(75 + 30*math.sin(theta), 30*(1-math.cos(theta)), -5.4))
                mesh = self.tick(15+j)
            # The older wash is on the inside of the bend, offset from a
            # straight continuation of the boat's current longitudinal axis.
            tip = mesh.GetAttribute("points").Get()[3*(wakes.STEPS - 4)+1]
            self.assertGreater(tip[1], 12.)
            self.tick(22)
            self.assertTrue(.14 < state.speed < 5.)
            for t in range(23, 32):
                self.tick(t)
            self.assertEqual(UsdGeom.Imageable(mesh).ComputeVisibility(), "invisible")
            center.Set(Gf.Vec3d(2000., 1000., -5.4))
            self.tick(32)
            self.assertEqual(len(state.history), 1)
            self.assertEqual(state.speed, 0.)

    def test_explicit_speed_including_zero_is_stable_across_frame_rates(self):
        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
            command = self.boat.CreateAttribute(wakes.SPEED_ATTR, Sdf.ValueTypeNames.Float)
            results = []
            for hz in (8, 15):
                self.owner = SimpleNamespace()
                command.Set(0.)
                mesh = self.tick(0)
                self.assertEqual(UsdGeom.Imageable(mesh).ComputeVisibility(), "invisible")
                command.Set(4.)
                for step in range(1, 3*hz+1):
                    self.tick(step/hz)
                state = self.owner._wake_tracks[self.name]
                self.assertEqual(UsdGeom.Imageable(mesh).ComputeVisibility(), "inherited")
                current_speed = state.speed
                command.Set(0.)
                self.tick(3.)
                self.assertEqual(state.speed, current_speed)
                for step in range(1, hz+1):
                    self.tick(3+step/hz)
                results.append((state.speed, state.phase))
                self.tick(80.)
                self.assertEqual(UsdGeom.Imageable(mesh).ComputeVisibility(), "invisible")
            for a, b in zip(*results):
                self.assertAlmostEqual(a, b, places=6)

    def test_phase_wrap_and_sleeping_viewport(self):
        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
            product = self.stage.DefinePrim("/Render/Viewport", "RenderProduct")
            product.CreateAttribute("omni:rtx:rt:ecoMode:enabled", Sdf.ValueTypeNames.Bool).Set(True)
            product.CreateAttribute("omni:rtx:rt:ecoMode:maxFramesWithoutChange", Sdf.ValueTypeNames.Int).Set(30)
        wakes.tick_wakes(self.stage, self.owner, 3., product.GetPath())
        self.assertFalse(self.boat.GetChild("UnderwayFoam"))
        mesh = self.tick(4.)
        state = self.owner._wake_tracks[self.name]
        state.phase = 96.
        points = mesh.GetAttribute("points").Get()
        uv = mesh.GetAttribute("primvars:st").Get()
        end, end_uv = wakes._geometry(state, UsdGeom.XformCache().GetLocalToWorldTransform(self.boat), 30., 10.8)
        for a, b in zip(points, end):
            self.assertTrue(Gf.IsClose(a, b, 1e-5))
        for a, b in zip(uv, end_uv):
            self.assertAlmostEqual(a[0]-b[0], round(a[0]-b[0]), places=5)
            self.assertAlmostEqual(a[1], b[1])

    def test_keyframed_ship_uses_displayed_pose_and_speed(self):
        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
            position = self.boat.GetAttribute("xformOp:translate")
            speed = self.boat.CreateAttribute(wakes.SPEED_ATTR, Sdf.ValueTypeNames.Float)
            for frame, meters in ((0., 0.), (24., 3.)):
                position.Set(Gf.Vec3d(meters, 0., -5.4), frame)
                speed.Set(meters, frame)
        with patch.object(wakes, "_sample_time", side_effect=(Usd.TimeCode(0.), Usd.TimeCode(24.))):
            mesh = self.tick(0.)
            self.assertEqual(UsdGeom.Imageable(mesh).ComputeVisibility(), "invisible")
            self.tick(1.)
            self.assertEqual(UsdGeom.Imageable(mesh).ComputeVisibility(), "inherited")
            self.assertEqual(self.owner._wake_tracks[self.name].center[0], 3.)
