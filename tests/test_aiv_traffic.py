"""Headless AGV controller checks. No USD files or live devices needed."""
from dataclasses import dataclass
from itertools import combinations
from math import cos, pi, sin
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))

from aiv_traffic import AivTraffic, FOLLOW_DISTANCE, can_place, truck_envelope


@dataclass
class Straight:
    x: float
    y: float
    length: float
    heading: float = 0.

    def pose(self, distance):
        return self.x + distance*cos(self.heading), self.y + distance*sin(self.heading), 0., self.heading

    def speed(self, distance):
        return 6.


def _fleet(**routes):
    fleet = AivTraffic()
    for name, route in routes.items():
        fleet.add(name, route.pose(0.))
        fleet.assign(name, route)
    return fleet


def _no_overlap(fleet):
    for a, b in combinations(fleet.vehicles.values(), 2):
        assert can_place(a.pose, (truck_envelope(b.pose),))


class AivTrafficTests(unittest.TestCase):
    def test_vehicle_accelerates_and_finishes_exactly_without_catching_up(self):
        route = Straight(0., 0., 100.)
        fleet = _fleet(a=route)
        car = fleet.vehicles['a']
        fleet.step(.5)
        assert 0. < car.speed < 1.
        assert 0. < car.distance < .5
        fleet.step(30.)
        assert car.arrived and car.remaining == car.speed == 0.
        assert car.pose == route.pose(route.length)
        with self.assertRaises(ValueError):
            fleet.assign('a', route)
        assert car.pose == route.pose(route.length)

    def test_headway_held_behind_a_moving_leader_then_stopped_traffic(self):
        fleet = _fleet(front=Straight(22., 0., 78.), rear=Straight(0., 0., 79.))
        lead, rear = fleet.vehicles.values()
        for _ in range(300):
            fleet.step(.1)
            assert lead.pose[0] - rear.pose[0] >= FOLLOW_DISTANCE
        assert lead.arrived and rear.arrived
        # A new destination before the parked vehicle must still be reachable.
        fleet.assign('rear', Straight(79., 0., 1.))
        fleet.step(3.)
        assert fleet.vehicles['rear'].arrived

    def test_static_obstacle_requests_one_detour_and_leaves_lane_change_distance(self):
        fleet = _fleet(a=Straight(0., 0., 180.))
        car = fleet.vehicles['a']
        blocked = {'parked': (90., 0., 0., 0.)}
        request, = fleet.step(20., blocked)
        assert request.key == 'a' and request.blocker == 'parked'
        assert request.pose == car.pose and request.obstacle == blocked['parked']
        assert 45. <= 90. - car.distance <= 52.
        assert car.waiting and not car.arrived and not fleet.deadlocks
        assert not fleet.step(3., blocked)
        fleet.step(40.)
        assert car.arrived and not car.waiting

    def test_perpendicular_crossing_has_one_owner_and_both_clear(self):
        fleet = _fleet(west=Straight(-60., 0., 120.), south=Straight(0., -60., 120., pi/2))
        reservations, waited = set(), set()
        for _ in range(200):
            fleet.step(.25)
            _no_overlap(fleet)
            reservations.update(fleet.reservations.values())
            waited.update(k for k, v in fleet.vehicles.items() if v.waiting)
        assert len(reservations) == len(waited) == 1
        assert not reservations.intersection(waited)
        assert not fleet.reservations and not fleet.deadlocks
        assert all(v.arrived for v in fleet.vehicles.values())

    def test_blocked_exit_gives_the_crossing_to_clear_traffic(self):
        fleet = _fleet(a=Straight(-32., 0., 92.), b=Straight(0., -35., 95., pi/2))
        fleet.add('stopped', (21., 0., 0., 0.))
        fleet.step(1.)
        assert set(fleet.reservations.values()) == {'b'}
        fleet.step(24.)
        assert fleet.vehicles['b'].arrived
        assert fleet.vehicles['a'].pose[0] < -8.
        fleet.remove('stopped')
        fleet.step(24.)
        assert fleet.vehicles['a'].arrived

    def test_parallel_lanes_are_not_serialized(self):
        fleet = _fleet(a=Straight(-10., 0., 60.), b=Straight(-10., 3.65, 60.))
        fleet.step(4.)
        a, b = fleet.vehicles.values()
        assert a.distance == b.distance > 0. and not fleet.reservations
        with self.assertRaises(ValueError):
            fleet.add('overlap', a.pose)

    def test_opposing_vehicles_request_one_cycle_break_and_release_on_stop(self):
        fleet = _fleet(a=Straight(-25., 0., 60.), b=Straight(25., 0., 60., pi))
        requests = []
        for _ in range(180):
            requests.extend(fleet.step(.1))
            _no_overlap(fleet)
            if requests:
                break
        assert fleet.deadlocks and set(fleet.deadlocks[0]) == {'a', 'b'}
        assert len(requests) == 1 and requests[0].reason == '循环等待'
        fleet.stop('a')
        assert not fleet.deadlocks and not fleet.reservations
        fleet.remove('a')
        fleet.step(20.)
        assert fleet.vehicles['b'].arrived
