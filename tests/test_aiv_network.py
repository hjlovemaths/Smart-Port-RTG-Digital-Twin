"""Exercise the interactive AIV map against the composed port, without a Kit viewport."""
import math
import sys
import unittest
from copy import copy
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'omniverse/scripts'))

try:
    from pxr import Sdf, Usd, UsdGeom, UsdShade
except ImportError:
    Usd = None

if Usd:
    from aiv_network import NetworkOverlay, OVERLAY_PATH, snap_to_lane
    from build_waigaoqiao_ground import east_north
    from waigaoqiao_iecs_routes import GATE_IN, GATE_OUT, SurveyRoads, YARD_ENTRY_TURN, YARD_TIGHT_ENTRY


@unittest.skipUnless(Usd, 'Requires the Kit USD runtime')
class AivNetworkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stage = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/waisi.usda'))
        cls.roads = SurveyRoads(cls.stage)

    @classmethod
    def tearDownClass(cls):
        del cls.roads, cls.stage

    def test_world_click_respects_heading_radius_closure_and_clearance(self):
        roads = self.roads
        x, y, z, yaw = roads.gate_in
        hit = snap_to_lane(roads, x, y, max_distance=0., yaw=yaw + math.tau)
        self.assertEqual(hit.lane, GATE_IN)
        self.assertAlmostEqual(hit.distance, .23 * roads.lanes[GATE_IN].length)
        self.assertAlmostEqual(hit.offset, 0.)
        self.assertAlmostEqual(math.dist(hit.pose, roads.gate_in), 0.)
        self.assertIsNone(snap_to_lane(roads, x, y, max_distance=.05, closed={GATE_IN}))
        self.assertIsNone(snap_to_lane(roads, x, y, max_distance=.05, yaw=yaw + math.pi))
        self.assertIsNone(snap_to_lane(roads, 1e4, 1e4))
        self.assertIsNone(snap_to_lane(roads, math.nan, y))
        obstructed = copy(roads)
        obstructed.clearance = Mock()
        obstructed.clearance.first_obstacle.return_value = 'pole'
        self.assertIsNone(snap_to_lane(obstructed, x, y, max_distance=.05))
        obstructed.clearance.first_obstacle.assert_called_once()

    def test_turn_picking_only_when_requested_and_never_for_prohibited_lanes(self):
        roads = self.roads
        for key in (YARD_ENTRY_TURN, YARD_TIGHT_ENTRY):
            point, _ = roads._lane_position(key, roads.lanes[key].length / 2)
            xy = east_north(point)
            self.assertIsNone(snap_to_lane(roads, *xy, max_distance=.05))
            hit = snap_to_lane(roads, *xy, max_distance=.05, straight_only=False)
            if key == YARD_ENTRY_TURN:
                self.assertEqual(hit.lane, key)
                self.assertAlmostEqual(hit.distance, roads.lanes[key].length / 2)
            else:
                self.assertIsNone(hit)

    def test_topology_has_all_enabled_survey_lanes_and_leaves_scene_untouched(self):
        stage, roads = self.stage, self.roads
        target = stage.GetEditTarget().GetLayer()
        sibling = Sdf.Layer.CreateAnonymous()
        paths = stage.GetSessionLayer().subLayerPaths
        paths.append(sibling.identifier)
        self.addCleanup(paths.remove, sibling.identifier)
        previous = list(paths)
        overlay = NetworkOverlay(stage, roads)
        self.addCleanup(overlay.close)
        path = OVERLAY_PATH + '/Topology'
        overlay.show_network(False)
        self.assertFalse(stage.GetPrimAtPath(path))
        overlay.show_network()
        expected = {k for k in roads.lanes if roads._lane_allowed.get(k) is not False}
        self.assertGreater(len(expected), 6000)
        drawn = set()
        for name in ('Lanes', 'Turns', 'Directions', 'Branches'):
            mesh = UsdGeom.Mesh.Get(stage, path + '/' + name)
            self.assertTrue(mesh.GetPointsAttr().Get())
            self.assertTrue(UsdShade.MaterialBindingAPI(mesh.GetPrim()).ComputeBoundMaterial()[0])
            if name in ('Lanes', 'Turns'):
                drawn.update(mesh.GetPrim().GetAttribute('iecs:sourceIds').Get())
                self.assertEqual(len(mesh.GetFaceVertexCountsAttr().Get()),
                                 len(mesh.GetPrim().GetAttribute('primvars:iecs:sourceIndex').Get()))
        self.assertEqual(drawn, expected)
        overlay.show_network(False)
        self.assertEqual(UsdGeom.Imageable.Get(stage, path).ComputeVisibility(), 'invisible')
        overlay.show_network()
        self.assertEqual(UsdGeom.Imageable.Get(stage, path).ComputeVisibility(), 'inherited')
        overlay.close()
        self.assertEqual(list(paths), previous)
        self.assertFalse(stage.GetPrimAtPath(OVERLAY_PATH))
        self.assertEqual(stage.GetEditTarget().GetLayer(), target)
        self.assertFalse(stage.GetRootLayer().dirty)

    def test_closures_and_route_can_be_replaced_and_cleared_independently(self):
        stage, roads = self.stage, self.roads
        overlay = NetworkOverlay(stage, roads)
        self.addCleanup(overlay.close)
        closed = OVERLAY_PATH + '/Closed'
        route = OVERLAY_PATH + '/Route'
        overlay.show_closed([GATE_IN])
        overlay.show_closed([GATE_OUT])
        overlay.show_route([roads.gate_in, roads.gate_in, roads.gate_out])
        self.assertEqual(list(stage.GetPrimAtPath(closed).GetAttribute('iecs:sourceIds').Get()), [GATE_OUT])
        self.assertTrue(stage.GetPrimAtPath(route + '/Directions'))
        overlay.show_route([roads.gate_in])
        self.assertFalse(stage.GetPrimAtPath(route + '/Directions'))
        points = UsdGeom.Mesh.Get(stage, route + '/Path').GetPointsAttr().Get()
        self.assertTrue(all(2. < math.dist(p[:2], roads.gate_in[:2]) < 3. for p in points))
        overlay.show_closed([])
        self.assertFalse(stage.GetPrimAtPath(closed))
        self.assertTrue(stage.GetPrimAtPath(route))
        overlay.show_route([])
        self.assertFalse(stage.GetPrimAtPath(route))


if __name__ == '__main__':
    unittest.main()
