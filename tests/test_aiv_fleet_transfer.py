"""Integration checks against surveyed vehicles, ship inventory, cranes and yard slots."""
import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'omniverse/scripts'), str(ROOT / 'omniverse/extensions/smartport.agent_panel')]
try:
    from pxr import Usd, UsdGeom
except ImportError:
    Usd = None

if Usd:
    from aiv_traffic import can_place, truck_envelope
    from aiv_transfer import CRANE_HEADWAY_S, EXIT_CLEARANCE, FleetTransfer, world_floor
    from waigaoqiao_iecs_routes import SurveyRoads


@unittest.skipUnless(Usd, 'Requires Kit USD')
class FleetTransferTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stage = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/aiv_fleet_transfer.usda'))
        cls.roads = SurveyRoads(cls.stage, avoid_fixtures=True)

    @classmethod
    def tearDownClass(cls):
        del cls.roads, cls.stage

    def setUp(self):
        self.run_fleet = FleetTransfer(self.stage, self.roads)
        self.addCleanup(self.run_fleet.close)

    def test_shared_cranes_unique_boxes_and_safe_return(self):
        fleet = self.run_fleet
        self.assertEqual({job.crane for job in fleet.jobs}, {'STS_01', 'STS_02'})
        self.assertEqual({job.equipment for job in fleet.jobs}, {'RTG_17', 'RTG_15'})
        for field in ('key', 'box_id', 'slot', 'home'):
            self.assertEqual(len({getattr(job, field) for job in fleet.jobs}), 4)
        self.assertEqual(len({tuple(job.berth) for job in fleet.jobs}), 4)
        self.assertEqual(len({id(job.quay) for job in fleet.jobs}), 2)
        self.assertEqual(len({id(job.yard) for job in fleet.jobs}), 2)
        phases = {job.key: [job.phase] for job in fleet.jobs}
        self.assertEqual([job.departed for job in fleet.jobs], [0., None, None, None])
        peak_moving = 0
        parallel = {1: 0, 3: 0}
        for _ in range(3200):
            previous = [(job.departed, job.car.distance) for job in fleet.jobs]
            fleet.step(.5)
            bodies = []
            handlers = set()
            for i, job in enumerate(fleet.jobs):
                if previous[i][0] is None and job.departed is not None:
                    self.assertGreaterEqual(previous[i-1][1], EXIT_CLEARANCE)
                    if i >= 2:
                        self.assertGreaterEqual(previous[i-2][1], CRANE_HEADWAY_S * fleet.traffic.speed_mps)
                if phases[job.key][-1] != job.phase:
                    phases[job.key].append(job.phase)
                if job.phase in (1, 3):
                    station = job.crane if job.phase == 1 else job.equipment
                    self.assertNotIn(station, handlers)
                    handlers.add(station)
                    self.assertIs(fleet.owners[station], job)
                    self.assertEqual(job.car.speed, 0.)
                if job.phase == 2:
                    self.assertEqual(fleet.fleet.cargo(job.key), job.box)
                    self.assertLess((world_floor(job.box) - fleet.fleet.deck(job.key)).GetLength(), .035)
                if job.phase >= 4:
                    self.assertIsNone(fleet.fleet.cargo(job.key))
                    self.assertLess((world_floor(job.box) - job.destination).GetLength(), .035)
                self.assertTrue(can_place(job.car.pose, bodies), (job.key, fleet.elapsed))
                bodies.append(truck_envelope(job.car.pose))
            peak_moving = max(peak_moving, sum(job.car.speed > 0 for job in fleet.jobs))
            for phase in parallel:
                if sum(job.phase == phase for job in fleet.jobs) == 2:
                    parallel[phase] += .5
            if fleet.done:
                break
        self.assertTrue(fleet.done, [(j.key, j.status) for j in fleet.jobs])
        self.assertEqual(peak_moving, 4)
        self.assertGreater(min(parallel.values()), 10.)
        self.assertFalse(fleet.owners)
        self.assertFalse(fleet.traffic.deadlocks)
        self.assertEqual([j.departed for j in fleet.jobs], sorted(j.departed for j in fleet.jobs))
        for job in fleet.jobs:
            self.assertEqual(phases[job.key], list(range(6)))
            self.assertEqual(job.car.pose, job.home)
        elapsed = fleet.elapsed
        fleet.step(1.)
        self.assertEqual(elapsed, fleet.elapsed)

    def test_interrupt_during_shared_handoff_then_restart(self):
        fleet = self.run_fleet
        for _ in range(500):
            fleet.step(1.)
            if sum(job.phase == 1 for job in fleet.jobs) == 2:
                break
        self.assertEqual(len(fleet.owners), 2)
        before = [j.car.pose for j in fleet.jobs]
        fleet.step(0.)
        self.assertEqual(before, [j.car.pose for j in fleet.jobs])
        for dt in (-1., math.nan, math.inf):
            with self.assertRaises(ValueError):
                fleet.step(dt)
        stock = [path for j in fleet.jobs[:2] for path in j.quay.stock_paths]
        self.assertEqual(len(set(stock)), 4)
        fleet.close()
        self.assertFalse(self.stage.GetRootLayer().dirty)
        self.assertFalse(self.stage.GetSessionLayer().subLayerPaths)
        for path in stock:
            prim = self.stage.GetPrimAtPath(path)
            self.assertNotEqual(UsdGeom.Imageable(prim).ComputeVisibility(), 'invisible')
        second = FleetTransfer(self.stage, self.roads)
        self.addCleanup(second.close)
        self.assertEqual(second.elapsed, 0.)
        self.assertFalse(second.owners)
        self.assertTrue(all(j.phase == 0 and j.car.pose == j.home for j in second.jobs))
