"""Exercise click targets, detours and replans against the live Waisi survey data."""
import math
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / path) for path in
                ('omniverse/scripts', 'omniverse/extensions/smartport.agent_panel', 'services')]

try:
    from pxr import Usd
except ImportError:
    Usd = None

if Usd:
    from aiv_planner import plan_route
    from aiv_traffic import AivTraffic, can_place, truck_envelope
    from build_waigaoqiao_ground import QUAY_ANGLE, east_north
    from waigaoqiao_iecs_routes import SurveyRoads


# Parallel westbound lanes beyond the southeast parking exit.
LANE = '1030000762821531301'
NEIGHBOR = '1030000760901529301'


@unittest.skipUnless(Usd, 'Requires the Kit USD runtime')
class AivPlannerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stage = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/waisi.usda'))
        cls.roads = SurveyRoads(stage, avoid_fixtures=True)
        cls.home = cls.roads.workbench_parking_homes(30)[20][1]
        cls.stop = cls.roads.protocol_quay_staging_stops()['QSTAGE-01'][:2]

    @classmethod
    def tearDownClass(cls):
        del cls.roads

    def position(self, distance, lane=LANE):
        point, yaw = self.roads._lane_position(lane, distance)
        x, y = east_north(point)
        return x, y, self.roads.pavement.height(x, y), math.remainder(yaw + QUAY_ANGLE, math.tau)

    def test_click_snaps_to_partial_lane_and_reverse_requires_directed_loop(self):
        start, end = self.position(30.), self.position(80.)
        click = (end[0] - math.sin(end[3]), end[1] + math.cos(end[3]))
        route = plan_route(self.roads, start, click)
        self.assertEqual(route.lanes, (LANE,))
        self.assertAlmostEqual(route.target.offset, 1.)
        self.assertAlmostEqual(route.length, 50.)
        self.assertAlmostEqual(math.dist(route.pose(route.length), end), 0.)
        reverse = plan_route(self.roads, end, start[:2])
        self.assertGreater(reverse.length, 50.)
        self.assertEqual(reverse.lanes[0], reverse.lanes[-1])
        for a, b in zip(reverse.lanes, reverse.lanes[1:]):
            self.assertIn(b, dict(self.roads.next[a]))

    def test_departure_replans_with_closures_and_delays_are_query_local(self):
        route = plan_route(self.roads, self.home, self.stop)
        key = route.lanes[len(route.lanes) // 2]
        self.assertGreater(route.join, 20.)
        for distance in (route.join * .5, route.join + 5.):
            start = route.pose(distance)
            updated = plan_route(self.roads, start, self.stop, previous=route,
                                 distance=distance, closed={key})
            self.assertEqual(updated.samples[0], start)
            self.assertEqual(updated.target, route.target)
            self.assertNotIn(key, updated.lanes)
            for i in range(int(updated.join)):
                self.assertLess(math.dist(updated.pose(i)[:2], route.pose(distance + i)[:2]), .05)
        slow = plan_route(self.roads, self.home, self.stop, delays={key: 120.})
        self.assertNotIn(key, slow.lanes)
        self.assertEqual(plan_route(self.roads, self.home, self.stop).lanes, route.lanes)

    def test_stationary_vehicle_can_force_an_alternate_junction(self):
        initial = plan_route(self.roads, self.home, self.stop)
        obstacle = initial.pose(initial.length * .5)
        route = plan_route(self.roads, self.home, self.stop, obstacles=(obstacle,))
        self.assertNotEqual(route.lanes, initial.lanes)
        self.assertEqual(route.target, initial.target)
        self.assertTrue(all(can_place(sample, (truck_envelope(obstacle),)) for sample in route.samples))

    def test_pass_stopped_vehicle_in_parallel_lane_and_rejoin(self):
        start, parked, end = self.position(3.), self.position(53.), self.position(105.)
        route = plan_route(self.roads, start, end[:2], obstacles=(parked,))
        self.assertEqual(route.lanes, (LANE, NEIGHBOR, LANE))
        self.assertAlmostEqual(math.dist(route.pose(route.length), end), 0.)
        traffic = AivTraffic()
        traffic.add('stopped', parked)
        traffic.add('active', start)
        state = traffic.assign('active', route)
        for _ in range(400):
            traffic.step(.1)
            self.assertTrue(can_place(state.pose, (truck_envelope(parked),)))
            if state.arrived:
                break
        self.assertTrue(state.arrived)
        with self.assertRaisesRegex(ValueError, '绕行'):
            plan_route(self.roads, start, end[:2], closed={NEIGHBOR}, obstacles=(parked,))
        with self.assertRaisesRegex(ValueError, '绕行'):
            plan_route(self.roads, start, end[:2], obstacles=(parked, self.position(53., NEIGHBOR)))

    def test_parking_outside_requested_section_does_not_close_lane(self):
        route = plan_route(self.roads, self.position(35.), self.position(75.)[:2],
                           obstacles=(self.position(5.), self.position(105.)))
        self.assertEqual(route.lanes, (LANE,))
        self.assertAlmostEqual(route.length, 40.)

    def test_invalid_and_unreachable_targets_fail_explicitly(self):
        start, end = self.position(3.), self.position(53.)
        with self.assertRaisesRegex(ValueError, '已封闭'):
            plan_route(self.roads, self.home, end[:2], closed={LANE})
        with self.assertRaisesRegex(ValueError, '已被占用'):
            plan_route(self.roads, start, end[:2], obstacles=(end,))
        with self.assertRaisesRegex(ValueError, '已在目标'):
            plan_route(self.roads, start, start[:2])
        with self.assertRaisesRegex(ValueError, '目标附近'):
            plan_route(self.roads, start, (1e5, 1e5))
        with self.assertRaisesRegex(ValueError, '当前位置'):
            plan_route(self.roads, (1e5, 1e5, 0., 0.), end[:2])
        with self.assertRaisesRegex(ValueError, '等待时间'):
            plan_route(self.roads, start, end[:2], delays={LANE: -1.})
        with self.assertRaisesRegex(ValueError, '有向路线'):
            plan_route(self.roads, end, start[:2], closed=dict(self.roads.next[LANE]))
