"""Actual USD ship-to-yard handoffs with a parked AGV."""
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'omniverse/scripts'), str(ROOT / 'omniverse/extensions/smartport.agent_panel')]
try:
    from pxr import Usd
except ImportError:
    Usd = None


@unittest.skipUnless(Usd, 'Requires Kit USD')
class AivTransferTests(unittest.TestCase):
    def test_discharge_and_replay(self):
        from aiv_transfer import CAR, Transfer, world_floor
        from waigaoqiao_iecs_routes import SurveyRoads

        stage = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/aiv_transfer.usda'))
        roads = SurveyRoads(stage, avoid_fixtures=True)
        for _ in range(2):
            job = Transfer(stage, roads)
            try:
                phases = [0]
                for _ in range(1800):
                    job.step(1.)
                    if job.phase != phases[-1]:
                        phases.append(job.phase)
                    if job.phase == 2:
                        self.assertEqual(job.fleet.cargo(CAR), job.box)
                        self.assertLess((world_floor(job.box) - job.fleet.deck(CAR)).GetLength(), .035)
                    if job.phase == 5:
                        break
                self.assertEqual(phases, list(range(6)))
                self.assertEqual(job.car.pose, job.home)
                self.assertIsNone(job.fleet.cargo(CAR))
                self.assertLess((world_floor(job.box) - job.destination).GetLength(), .035)
            finally:
                job.close()
            self.assertFalse(stage.GetRootLayer().dirty)
            self.assertFalse(stage.GetSessionLayer().subLayerPaths)
