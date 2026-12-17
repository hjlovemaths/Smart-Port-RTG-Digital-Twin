"""Dynamic assignments against the Waisi ship inventory, surveyed roads and RTG slots."""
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
    from aiv_dispatch_center import DispatchCenter, INITIAL
    from aiv_traffic import can_place, truck_envelope
    from aiv_transfer import world_floor
    from waigaoqiao_iecs_routes import SurveyRoads


@unittest.skipUnless(Usd, 'Requires Kit USD')
class DispatchCenterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stage = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/aiv_fleet_transfer.usda'))
        cls.roads = SurveyRoads(cls.stage, avoid_fixtures=True)

    @classmethod
    def tearDownClass(cls):
        del cls.roads, cls.stage

    def center(self, orders=INITIAL):
        run = DispatchCenter(self.stage, self.roads, orders)
        self.addCleanup(run.close)
        return run

    def test_resource_reservations_and_withdrawal(self):
        run = self.center(())
        self.assertTrue(run.done)
        for args in (('STS_03', '17'), ('STS_01', '16')):
            with self.assertRaises(ValueError):
                run.enqueue(*args)
        self.assertFalse(run.tickets)
        for area in ('17', '17', '17', '17', '13'):
            ticket = run.enqueue('STS_01', area)
        self.assertFalse(run.done)
        with self.assertRaisesRegex(ValueError, '船箱'):
            run.enqueue('STS_01', '15')
        with self.assertRaisesRegex(ValueError, '空位'):
            run.enqueue('STS_02', '17')
        self.assertEqual(run.free_stock('STS_02'), 5)
        self.assertEqual(run.free_slots('15'), 2)
        run.cancel(ticket.box_id)
        with self.assertRaises(ValueError):
            run.set_urgent(ticket.box_id, True)
        new = run.enqueue('STS_01', '13')
        self.assertEqual((new.berth, new.slot), (ticket.berth, ticket.slot))
        self.assertNotEqual(new.box_id, ticket.box_id)
        self.assertTrue(all(j.phase == 5 and not j.legs for j in run.jobs))

    def test_priority_and_nearest_eligible_vehicle(self):
        run = self.center()
        for j in run.jobs:
            run.set_enabled(j.key, False)
        run.step(5.)
        self.assertTrue(all(t.state == '待派' for t in run.tickets))
        first = run.tickets[-1]
        run.set_urgent(first.box_id, True)
        # Leave the nearest vehicle disabled. The next closest must take over.
        ordered = sorted(run.jobs, key=lambda j: run._leg(j.home, run.pickups[first.crane]).length)
        for j in ordered[1:]:
            run.set_enabled(j.key, True)
        run.step(0.)
        self.assertFalse(first.vehicle)
        run.step(.1)
        self.assertEqual(first.vehicle, ordered[1].key)
        self.assertEqual(first.state, '执行中')
        self.assertEqual(sum(t.state == '执行中' for t in run.tickets), 1)
        for op in (run.cancel, lambda key: run.set_urgent(key, False)):
            with self.assertRaises(ValueError):
                op(first.box_id)
        # The current ticket survives a stop-accepting request.
        run.set_enabled(first.vehicle, False)
        run.step(2.)
        self.assertGreater(ordered[1].car.distance, 0.)
        self.assertEqual(first.state, '执行中')
        stock = run.quays[first.crane].stock_paths[first.berth]
        run.close()
        self.assertFalse(self.stage.GetSessionLayer().subLayerPaths)
        self.assertFalse(self.stage.GetRootLayer().dirty)
        self.assertNotEqual(UsdGeom.Imageable(self.stage.GetPrimAtPath(stock)).ComputeVisibility(), 'invisible')

    def test_station_outage_drains_committed_work(self):
        run = self.center([('STS_01', '17'), ('STS_02', '15')])
        run.set_station('STS_01', False)
        run.set_station('RTG_15', False)
        run.step(2.)
        self.assertFalse(any(t.vehicle for t in run.tickets))
        run.set_station('RTG_15', True)
        run.step(1.)
        self.assertEqual(run.tickets[1].state, '执行中')
        run.set_station('STS_02', False)
        run.set_station('STS_01', True)
        for _ in range(800):
            run.step(2.)
            if run.done:
                break
        self.assertTrue(run.done)
        self.assertTrue(all(t.state == '已完成' for t in run.tickets))

    def test_live_additions_direct_turnaround_and_return(self):
        run = self.center()
        for _ in range(150):
            run.step(1.)
        self.assertEqual(sum(t.state == '执行中' for t in run.tickets), 4)
        run.enqueue('STS_01', '17')
        run.enqueue('STS_02', '13')
        self.assertEqual(len({t.slot for t in run.tickets}), 8)
        self.assertEqual(len({(t.crane, t.berth) for t in run.tickets}), 8)
        boxes = {}
        continued = set()
        last = {}
        for step in range(2400):
            run.step((.5, 1., 2., 1.5)[step % 4])
            bodies = []
            for j in run.jobs:
                self.assertTrue(can_place(j.car.pose, bodies))
                bodies.append(truck_envelope(j.car.pose))
                if not j.ticket:
                    continue
                boxes[j.box_id] = j.box
                if j.phase in (1, 3):
                    self.assertIs(run.owners[j.crane if j.phase == 1 else j.equipment], j)
                if j.phase == 2:
                    self.assertEqual(run.fleet.cargo(j.key), j.box)
                if j.key in last and j.ticket != last[j.key]:
                    old = last[j.key]
                    self.assertEqual(old.state, '已完成')
                    self.assertEqual(old.completed, j.ticket.assigned)
                    self.assertEqual(j.legs[0].samples[0], run.drops[old.area])
                    continued.add(j.key)
                last[j.key] = j.ticket
            if run.done:
                break
        self.assertTrue(run.done, run.events)
        self.assertTrue(continued)
        self.assertFalse(run.owners)
        self.assertEqual(len(boxes), 8)
        for t in run.tickets:
            self.assertEqual(t.state, '已完成')
            self.assertLess((world_floor(boxes[t.box_id])-run.sites[t.area].slots[t.slot]).GetLength(), .035)
        for j in run.jobs:
            self.assertEqual(j.car.pose, j.home)
            self.assertIsNone(run.fleet.cargo(j.key))

    def test_new_work_after_return(self):
        run = self.center([('STS_02', '15')])
        for _ in range(800):
            run.step(2.)
            if run.done:
                break
        self.assertTrue(run.done)
        ticket = run.enqueue('STS_01', '17')
        self.assertFalse(run.done)
        run.step(1.)
        self.assertEqual(ticket.state, '执行中')
        self.assertEqual(run.tickets[0].state, '已完成')
