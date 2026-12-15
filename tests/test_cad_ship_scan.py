"""Exercise the CAD scan in a private masked USD stage with simulated raycasts."""
import asyncio
from collections import Counter
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "omniverse/extensions/smartport.agent_panel"))
sys.path.insert(0, str(ROOT / "omniverse/scripts"))

from smartport.agent_panel import cad_ship_scan as scan, imported_sts, ship_scan_demo


class CadScanTests(unittest.TestCase):
    def test_laser_fan_angles_are_about_nadir(self):
        import numpy as np

        rays = scan.directions()
        self.assertEqual(rays.shape, (21, 121, 3))
        np.testing.assert_allclose(np.linalg.norm(rays, axis=-1), 1.)
        angles = np.degrees(np.arctan2(rays[..., :2], -rays[..., 2, None]))
        np.testing.assert_allclose(angles.min(axis=(0, 1)), [-60, -10])
        np.testing.assert_allclose(angles.max(axis=(0, 1)), [60, 10])

    def _stage(self, crane):
        try:
            from pxr import Sdf, Usd
        except ImportError:
            self.skipTest("Requires OpenUSD")
        mask = Usd.StagePopulationMask()
        mask.Add(f"{imported_sts.CRANE_ROOT}/{crane}")
        mask.Add("/World/PortPopulation/Berths")
        mask.Add(ship_scan_demo.ROOT)
        scene = Sdf.Layer.FindOrOpen(str(ROOT / "omniverse/scenes/waisi.usda"))
        return Usd.Stage.OpenMasked(scene, Sdf.Layer.CreateAnonymous(), mask)

    def test_full_beam_at_nearest_reachable_bay(self):
        for crane, number in zip(("STS_08", "STS_09", "STS_10", "STS_11"), (17, 29, 39, 45)):
            with self.subTest(crane=crane):
                stage = self._stage(crane)
                scanner = scan.Scanner(stage, crane)
                bay, gantry, start, end = scanner.demo_targets()
                self.assertEqual(bay.number, number)
                self.assertAlmostEqual(end - start, 40.6)
                controller = imported_sts.Controller(stage, crane)
                try:
                    for trolley, edge in ((start, 20.3), (end, -20.3)):
                        controller.command(gantry=gantry, trolley=trolley)
                        controller.tick(100.)
                        x, y, _ = scanner.world_to_ship.Transform(scanner.origin())
                        self.assertAlmostEqual(x, edge, places=5)
                        self.assertAlmostEqual(y, bay.y, places=5)
                finally:
                    controller.close()

    def _run(self, initial_size, locked):
        crane = "STS_08"
        stage = self._stage(crane)
        controller = imported_sts.Controller(stage, crane)
        self.addCleanup(controller.close)
        controller.set_spreader_size(initial_size)
        controller.set_spreader_lock(locked)
        controller.tick(1.)
        bay, gantry, start, end = scan.Scanner(stage, crane).demo_targets()
        operation, progress, samples = {}, [], []
        runtime = SimpleNamespace(stage=stage, owned_sts={crane: controller}, ship_scan_id=1,
                                  operations={1: operation}, project_root=ROOT,
                                  _guard_manual=lambda *a, **kw: None, set_view=lambda view: None)
        clock = 0.

        async def update():
            nonlocal clock
            clock += .08
            progress.append(operation["progress"])
            if controller.state["trolley"] != 0:
                self.assertEqual(controller.state["gantry"], gantry)
                self.assertEqual(controller.targets["gantry"], gantry)
            await asyncio.sleep(0)

        async def sample(scanner, station, range_m):
            self.assertEqual(station, bay)
            self.assertEqual(controller.spreader_size_ft, 20)
            self.assertTrue(controller.spreader_ready)
            self.assertEqual(bool(controller.guide_angle), locked)
            self.assertEqual(controller.state["gantry"], gantry)
            samples.append((operation["direction"], controller.state["trolley"], clock))
            await asyncio.sleep(0)
            return [tuple(scanner.origin())], [1], {"returns": {scan.SCANNER: 1}, "ship_faces": {"top": 1}}

        async def export(root, points, labels, stats, *args, **kwargs):
            return dict(stats, point_count=len(points))

        app = SimpleNamespace(get_app=lambda: SimpleNamespace(next_update_async=update))
        kit = SimpleNamespace(app=app)
        modules = {"omni": SimpleNamespace(kit=kit), "omni.kit": kit, "omni.kit.app": app}
        timers = SimpleNamespace(get_running_loop=lambda: SimpleNamespace(time=lambda: clock),
                                 timeout=asyncio.timeout, create_task=asyncio.create_task,
                                 sleep=lambda delay: asyncio.sleep(0), gather=asyncio.gather)
        with (patch.dict(sys.modules, modules), patch.object(scan, "asyncio", timers),
              patch.object(scan.Scanner, "sample", sample), patch.object(scan.sim_pointcloud, "export_capture", export),
              patch.object(controller, "command", wraps=controller.command) as command,
              patch.object(controller, "set_spreader_size", wraps=controller.set_spreader_size) as resize,
              patch.object(controller, "set_spreader_lock", wraps=controller.set_spreader_lock) as lock):
            if locked and initial_size == 40:
                with self.assertRaisesRegex(ValueError, "先开锁"):
                    asyncio.run(scan.run(runtime, stage, crane))
                command.assert_not_called()
                resize.assert_not_called()
                lock.assert_not_called()
                self.assertIsNone(scan.active_controller(stage))
                return
            result = asyncio.run(scan.run(runtime, stage, crane))
            lock.assert_not_called()
            if locked:
                resize.assert_not_called()
        self.assertIsNone(scan.active_controller(stage))
        self.assertFalse(stage.GetPrimAtPath(ship_scan_demo.ROOT + "/Sweep"))
        self.assertEqual(controller.state["trolley"], start)
        self.assertEqual(operation["phase"], "show_returns")
        self.assertEqual(progress, sorted(progress))
        self.assertEqual((progress[0], progress[-1]), (0., 1.))
        self.assertEqual(result["fov"], {"trolley": [-60, 60], "gantry": [-10, 10]})
        self.assertAlmostEqual(result["travel_m"], 81.2)
        self.assertEqual(result["sample_count"], len(samples))
        self.assertEqual(result["samples_by_direction"], Counter(s[0] for s in samples))
        self.assertEqual(result["returns"][scan.SCANNER], len(samples))
        self.assertEqual(result["ship_faces"]["top"], len(samples))
        self.assertTrue(all(b[2] - a[2] >= scan.SAMPLE_PERIOD for a, b in zip(samples, samples[1:])))
        for direction in ("outbound", "return"):
            leg = [x for name, x, _ in samples if name == direction]
            self.assertGreater(len(leg), 2)
            self.assertEqual(leg, sorted(leg, reverse=direction == "return"))
            self.assertEqual((min(leg), max(leg)), (start, end))

    def test_unlocked_40_retracts_before_round_trip(self):
        self._run(40, False)

    def test_locked_20_preserves_lock(self):
        self._run(20, True)

    def test_locked_40_is_rejected_before_any_motion(self):
        self._run(40, True)


if __name__ == "__main__":
    unittest.main()
