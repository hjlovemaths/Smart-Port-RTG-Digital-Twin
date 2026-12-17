"""End-to-end replay with the actual Waisi road graph and parking geometry."""
from concurrent.futures import wait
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
    from aiv_dispatch import DEMO_ROWS, Dispatch
    from aiv_scene import AivScene, FLEET, vehicle_key
    from aiv_traffic import can_place, truck_envelope
    from build_waigaoqiao_ground import east_north
    from waigaoqiao_iecs_routes import SurveyRoads


@unittest.skipUnless(Usd, 'Requires the Kit USD runtime')
class AivDispatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stage = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/aiv_planning.usda'))
        cls.roads = SurveyRoads(cls.stage, avoid_fixtures=True)

    @classmethod
    def tearDownClass(cls):
        del cls.roads, cls.stage

    def setUp(self):
        self.sim = Dispatch(self.roads)
        self.addCleanup(self.sim.close)

    def ready(self):
        jobs = [o.job for o in self.sim.orders.values() if o.job]
        if jobs:
            self.assertFalse(wait(jobs, timeout=15).not_done)
        self.sim.step(0.)

    def test_ten_vehicle_departure(self):
        sim = self.sim
        sim.demo()
        self.ready()
        self.assertEqual(len(sim.orders), 10)
        for key, car in sim.vehicles.items():
            self.assertIsNotNone(car.route, sim.orders[key].error)
        reserved = waited = False
        for _ in range(2000):
            sim.step(.1)
            reserved |= bool(sim.traffic.reservations)
            bodies = []
            for key, car in sim.vehicles.items():
                waited |= bool(car.blocker)
                self.assertTrue(can_place(car.pose, bodies), (key, sim.elapsed))
                bodies.append(truck_envelope(car.pose))
            if all(v.arrived for v in sim.vehicles.values()):
                break
        self.assertTrue(reserved and waited)
        for key, car in sim.vehicles.items():
            self.assertTrue(car.arrived, (key, car.waiting))
            self.assertAlmostEqual(car.remaining, 0.)
            self.assertEqual(car.pose[:2], car.route.target.pose[:2])
        self.assertFalse(sim.traffic.deadlocks)

    def test_retarget_close_reopen_and_cancel_running_jobs(self):
        sim = self.sim
        key = 'AIV001'
        lane = DEMO_ROWS[0][0]
        target = east_north(self.roads._lane_position(lane, 60.)[0])
        sim.dispatch(key, self.roads.gate_out[:2])
        sim.dispatch(key, target)
        self.ready()
        self.assertEqual(sim.vehicles[key].route.target.lane, lane)
        sim.step(4.)
        position = sim.vehicles[key].pose
        self.assertNotEqual(position, sim.homes[key])
        sim.set_closed({lane})
        self.ready()
        self.assertIn('封闭', sim.orders[key].error)
        self.assertIsNone(sim.vehicles[key].route)
        with self.assertRaises(ValueError):
            sim.dispatch(key, target)
        sim.set_closed(set())
        self.ready()
        self.assertEqual(sim.vehicles[key].route.samples[0], position)
        sim.paused = True
        sim.step(10.)
        self.assertEqual(sim.vehicles[key].pose, position)
        sim.demo()
        sim.reset()
        self.ready()
        self.assertFalse(sim.orders)
        self.assertEqual(sim.vehicles[key].pose, sim.homes[key])

    def test_obstacle_appearing_after_departure_triggers_detour(self):
        from aiv_network import snap_to_lane
        sim = self.sim
        lane = DEMO_ROWS[0][0]

        def pose(distance):
            xy = east_north(self.roads._lane_position(lane, distance)[0])
            return snap_to_lane(self.roads, *xy).pose

        key = 'AIV001'
        sim.vehicles[key].pose = pose(2.)
        sim.dispatch(key, pose(105.)[:2])
        self.ready()
        sim.step(.5)
        self.assertEqual(sim.vehicles[key].route.lanes, (lane,))
        obstacle = pose(54.)
        sim.vehicles['AIV002'].pose = obstacle
        for _ in range(600):
            sim.step(.1)
            if sim.orders[key].job:
                self.ready()
            car = sim.vehicles[key]
            self.assertTrue(can_place(car.pose, [truck_envelope(obstacle)]))
            if car.arrived:
                break
        self.assertTrue(car.arrived, car.waiting)
        self.assertEqual(sim.orders[key].detours, 1)
        self.assertIn(DEMO_ROWS[1][0], car.route.lanes)

    def test_scene_follows_car_without_editing_original(self):
        stage, sim = self.stage, self.sim
        self.assertTrue(stage.GetPrimAtPath('/ParkingVehicleAssets').IsAbstract())
        layers = list(stage.GetSessionLayer().subLayerPaths)
        scene = AivScene(stage, sim.roads, sim.homes)
        key = 'AIV003'
        try:
            sim.dispatch(key, self.roads.gate_out[:2])
            self.ready()
            sim.step(3.)
            scene.sync(sim.vehicles, key)
            scene.view(sim.homes.values(), 1.5)
            self.assertEqual(vehicle_key(FLEET + key + '/Body'), key)
            vehicle = stage.GetPrimAtPath(FLEET + key)
            self.assertFalse(vehicle.GetChild('Body').IsAbstract())
            position = UsdGeom.XformCache().GetLocalToWorldTransform(vehicle).ExtractTranslation()
            self.assertEqual(tuple(position), sim.vehicles[key].pose[:3])
            self.assertTrue(stage.GetPrimAtPath('/World/AivNetworkDebug/Route/Path'))
        finally:
            scene.close()
        self.assertEqual(list(stage.GetSessionLayer().subLayerPaths), layers)
        self.assertFalse(stage.GetRootLayer().dirty)
        self.assertFalse(stage.GetPrimAtPath(FLEET + key))
