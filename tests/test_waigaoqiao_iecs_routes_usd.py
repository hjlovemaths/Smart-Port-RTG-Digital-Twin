"""Check the truck loop against the composed Waigaoqiao pavement."""
import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'omniverse/scripts'))


class WaigaoqiaoIecsRoutesTests(unittest.TestCase):
    def test_conflicts_across_spatial_cell_boundaries(self):
        try:
            import pxr.Usd
        except ImportError:
            self.skipTest('Requires the Kit USD runtime')
        from waigaoqiao_iecs_batch import RouteLeg, SurveyBatch
        from waigaoqiao_iecs_traffic import can_place, truck_envelope

        outbound = RouteLeg([(-14., -.1, 0., 0.), (1., .1, 0., 0.)])
        for x in (-32., -20., -.1, 0., 1., 17., 19.):
            for heading in (0., math.pi / 2, math.pi):
                stop = (x, -.1, 0., heading)
                truck = truck_envelope(stop)
                self.assertEqual(outbound.blocks(stop),
                                 any(not can_place(sample, (truck,)) for sample in outbound.samples))

        batch = SurveyBatch.__new__(SurveyBatch)
        batch.lane_cells, batch.lane_conflicts = {}, {}
        batch.parking_bounds = (100., 100., 110., 110.)
        # Cross the Y cell boundary on opposed trajectories, then miss with
        # precisely the same headings outside the existing lateral tolerance.
        for y, conflict in ((.1, True), (2.6, False)):
            returning = RouteLeg([(-13., y, 0., math.pi), (-14., y, 0., math.pi)])
            self.assertEqual(batch._opposing_road(outbound, returning), conflict)
            self.assertEqual(batch._opposing_road(returning, outbound), conflict)

    def test_dispatch_connects_parking_gate_and_east_quay(self):
        try:
            from pxr import Gf, Usd, UsdGeom
        except ImportError:
            self.skipTest('Requires the Kit USD runtime')
        from build_waigaoqiao_ground import QUAY_ANGLE, ROAD_Z, east_north
        from build_waigaoqiao_parking import HEADING, PARKING_PATH
        from truck_driving import corners
        from waigaoqiao_iecs_batch import RouteLeg
        from waigaoqiao_iecs_routes import QUAY_MARKINGS, SurveyRoads
        from waigaoqiao_iecs_traffic import can_place, truck_envelope

        stage = Usd.Stage.Open(str(ROOT / 'outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda'))
        roads = SurveyRoads(stage)
        self.assertEqual(len(roads.homes), 12)
        marks = stage.GetPrimAtPath(QUAY_MARKINGS)
        handoff = marks.GetAttribute('smartPort:handoffAcross').Get()
        quay = (*east_north((569.95, handoff)), ROAD_Z, math.remainder(QUAY_ANGLE + math.pi, math.tau))
        for start, end in ((roads.gate_in, quay), (quay, roads.gate_out)):
            route = roads.route(start, end)
            self.assertEqual((route[0], route[-1]), (start, end))
            self.assertIs(route, roads.route(start, end))
            for sample in route:
                x, y, _, _ = truck_envelope(sample)
                for wheel in corners(x, y, sample[3], 7., 1.15):
                    self.assertIsNotNone(roads.pavement.height(*wheel), (wheel, sample))

        fleet = stage.GetPrimAtPath(f'{PARKING_PATH}/TruckFleet')
        cache = UsdGeom.XformCache()
        parked = {}
        for prim in fleet.GetChildren():
            matrix = cache.GetLocalToWorldTransform(prim)
            x, y, _ = matrix.ExtractTranslation()
            forward = matrix.TransformDir(Gf.Vec3d(0., -1., 0.)).GetNormalized()
            parked[str(prim.GetPath())] = (x, y, forward[0], forward[1])
        for path, home in roads.homes:
            angle = math.remainder(home[3] - HEADING, math.tau)
            self.assertAlmostEqual(angle, math.radians(-60.), places=6)
            obstacles = tuple(pose for key, pose in parked.items() if key != path)
            departing = roads.route(home, roads.gate_out)
            arriving = roads.route(roads.gate_in, home)
            self.assertEqual((departing[0], arriving[-1]), (home, home))
            departure, arrival = RouteLeg(departing), RouteLeg(arriving)
            for sample_index in range(1000):
                distance = sample_index * .05
                for pose in (departure.pose(distance), arrival.pose(arrival.length - distance)):
                    self.assertTrue(can_place(pose, obstacles), (path, pose))
            before, after = arriving[-2:]
            toward = ((after[0] - before[0]) * math.cos(before[3]) +
                      (after[1] - before[1]) * math.sin(before[3]))
            self.assertLess(toward, 0.)

    def test_truck_loop_reaches_both_handoffs_on_pavement(self):
        try:
            from pxr import Gf, Usd, UsdGeom
        except ImportError:
            self.skipTest('Requires the Kit USD runtime')
        from truck_driving import body_intersects_rect, corners
        from waigaoqiao_driving import SurveyPavement, YARD_RTGS, static_rtg_boxes
        from build_waigaoqiao_ground import QUAY_ANGLE, east_north, quay_coordinates
        from waigaoqiao_iecs_routes import (
            QUAY_EAST_APPROACH, QUAY_MARKINGS, STATIONS, YARD_WESTBOUND, build_routes, directed_lanes,
        )
        from waigaoqiao_iecs_runtime import TRUCK, truck_deck
        from waigaoqiao_iecs_vehicles import quay_deck
        from waigaoqiao_arrows import line_distances, line_point
        from waigaoqiao_sts_operations import CARGO_ROOT

        stage = Usd.Stage.Open(str(ROOT / 'outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda'))
        frame = UsdGeom.XformCache().GetLocalToWorldTransform(stage.GetPrimAtPath(CARGO_ROOT))
        quay = quay_deck(stage)
        yard = truck_deck(stage)
        routes = build_routes(stage, quay, yard)
        pavement = SurveyPavement(stage)
        fleet = stage.GetPrimAtPath(YARD_RTGS)
        obstacles = [entry for crane in fleet.GetChildren() for entry in static_rtg_boxes(crane)] if fleet else []
        quay_pose, yard_pose = routes['quay', 'yard_wait'][0], routes['yard_wait', 'yard'][-1]
        markings = stage.GetPrimAtPath(QUAY_MARKINGS)
        self.assertTrue(markings, 'The Kit quay layout must provide its six marked lane centers')
        centers = markings.GetAttribute('smartPort:laneCenters').Get()
        self.assertEqual(len(centers), 6)
        handoff = markings.GetAttribute('smartPort:handoffAcross').Get()
        self.assertAlmostEqual(quay_coordinates(quay_pose[:2])[1], handoff, places=3)
        self.assertLess(abs(handoff - centers[0]), .2)
        self.assertAlmostEqual(math.dist(quay_pose[:2], tuple(quay)[:2]), 0., places=8)
        self.assertAlmostEqual(math.dist(yard_pose[:2], tuple(yard)[:2]), 0., places=8)
        along_quay = frame.TransformDir(Gf.Vec3d.YAxis())
        self.assertAlmostEqual(quay_pose[3], math.atan2(-along_quay[1], -along_quay[0]), places=8)
        parked_yaw = stage.GetPrimAtPath(TRUCK).GetAttribute('vehicle:driverHeadingDeg').Get()
        self.assertAlmostEqual(abs(math.remainder(yard_pose[3] - math.radians(parked_yaw), math.tau)), math.pi, places=8)

        lanes, outbound, returning = directed_lanes()
        self.assertEqual(outbound[-1], YARD_WESTBOUND)
        self.assertEqual(returning[0], YARD_WESTBOUND)
        for chain in (outbound, returning):
            self.assertTrue(all(lanes[a].end == lanes[b].start for a, b in zip(chain, chain[1:])))
        east = returning.index(QUAY_EAST_APPROACH)
        for chain, route in ((outbound, routes['quay', 'yard_wait']), (returning[:east + 1], routes['yard', 'quay_wait'])):
            for key in chain[1:-1]:
                lane = lanes[key]
                if lane.length < 24.:
                    continue
                distances = line_distances(lane.points)
                middle = lane.length / 2
                center = east_north(line_point(lane.points, distances, middle))
                a = line_point(lane.points, distances, middle - 1.)
                b = line_point(lane.points, distances, middle + 1.)
                yaw = math.atan2(b[1] - a[1], b[0] - a[0]) + QUAY_ANGLE
                selected = min(route, key=lambda pose: math.dist(pose[:2], center))
                self.assertLess(math.dist(selected[:2], center), .6, key)
                self.assertLess(abs(math.remainder(selected[3] - yaw, math.tau)), math.radians(15), key)

        # The quay through lane replaces the offset survey vector inside the
        # painted section. Both queued vehicles sit on it before the merge.
        quay_track = routes['yard', 'quay_wait']
        x0 = lanes[QUAY_EAST_APPROACH].points[0][0] - 30.
        x1 = quay_coordinates(quay_track[-1][:2])[0]
        through_lane = []
        for x, y, _, _ in quay_track:
            along, across = quay_coordinates((x, y))
            if x1 <= along <= x0 and across > 745.:
                through_lane.append(across)
        self.assertGreater(len(through_lane), 250)
        for across in through_lane:
            self.assertAlmostEqual(across, centers[1], places=4)
        for offset in (0., 22.):
            stop = min(quay_track, key=lambda pose: abs(math.dist(pose[:2], quay_track[-1][:2]) - offset))
            self.assertAlmostEqual(quay_coordinates(stop[:2])[1], centers[1], places=4)

        for i, start in enumerate(STATIONS):
            end = STATIONS[(i + 1) % len(STATIONS)]
            prev = STATIONS[i - 1]
            route = routes[start, end]
            self.assertLess(math.dist(routes[prev, start][-1], route[0]), 1e-8)
            for x, y, ground, heading in route:
                self.assertAlmostEqual(pavement.height(x, y), ground, places=7)
                # Deck-centred poses include the 1.434 m rearward offset
                # to the native tractor/trailer rig's chassis centre.
                c, s = math.cos(heading), math.sin(heading)
                cx, cy = x + 1.43435 * c, y + 1.43435 * s
                for wx, wy in corners(cx, cy, heading, 7., 1.15):
                    self.assertIsNotNone(pavement.height(wx, wy), (start, end, x, y))
                for rect, name in obstacles:
                    if rect[0] - 8. <= cx <= rect[2] + 8. and rect[1] - 8. <= cy <= rect[3] + 8.:
                        self.assertFalse(body_intersects_rect(cx, cy, c, s, 7.7, 1.35, rect),
                                         (start, end, name, x, y))
            for first, second in zip(route, route[1:]):
                self.assertLessEqual(math.dist(first[:2], second[:2]), 1.001)
                self.assertLess(abs(math.remainder(second[3] - first[3], math.tau)), math.radians(18))
                dx, dy = second[0] - first[0], second[1] - first[1]
                self.assertGreater(dx * math.cos(first[3]) + dy * math.sin(first[3]), 0.)
