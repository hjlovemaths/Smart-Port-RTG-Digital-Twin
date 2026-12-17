"""Protocol travel approvals are tied to safe truck movement, including the finish."""
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / path) for path in ('services', 'omniverse/scripts', 'blender',
                                             'omniverse/extensions/smartport.agent_panel')]


def test_follower_keeps_five_metre_gap_without_catching_up_while_held():
    pytest.importorskip('pxr.Usd')
    from waigaoqiao_iecs_batch import RouteLeg
    from waigaoqiao_iecs_edge_traffic import EdgeRoadTraffic, FOLLOW_DISTANCE, RoadCommand

    route = RouteLeg([(x, 0., 0., 0.) for x in range(0, 101, 2)])
    controller = EdgeRoadTraffic()
    active = {'rear': RoadCommand(('AIV', 'step-1'), route, 1., route.travel_time)}
    poses = {'rear': route.samples[0], 'front': route.pose(35.)}
    for _ in range(30):
        state = controller.step(active, poses, .4)['rear']
        poses['rear'] = route.pose(state.distance)
        assert 35. - state.distance >= FOLLOW_DISTANCE - 1e-7
    assert 'front' in state.waiting and state.fraction < 1.
    held = state.distance
    poses.pop('front')
    state = controller.step(active, poses, .5)['rear']
    assert 0. < state.distance - held <= 4.00001
    for _ in range(80):
        state = controller.step(active, poses, .4)['rear']
        poses['rear'] = route.pose(state.distance)
    assert state.fraction == 1.


def test_perpendicular_trucks_both_clear_intersection_without_body_overlap():
    pytest.importorskip('pxr.Usd')
    from math import pi
    from waigaoqiao_iecs_batch import RouteLeg
    from waigaoqiao_iecs_edge_traffic import EdgeRoadTraffic, RoadCommand
    from waigaoqiao_iecs_traffic import can_place, truck_envelope

    east = RouteLeg([(x, 0., 0., 0.) for x in range(-60, 61, 2)])
    north = RouteLeg([(0., y, 0., pi / 2) for y in range(-60, 61, 2)])
    commands = {'truck-east': RoadCommand(('AIV', 'east'), east, 1., east.travel_time),
                'truck-north': RoadCommand(('gate', 'order', 'entry'), north, 1., north.travel_time)}
    poses = {key: command.route.samples[0] for key, command in commands.items()}
    controller = EdgeRoadTraffic()
    yielded = False
    for _ in range(100):
        update = controller.step(commands, poses, .4)
        yielded |= any(state.waiting for state in update.values())
        poses = {key: commands[key].route.pose(state.distance) for key, state in update.items()}
        assert can_place(poses['truck-east'], [truck_envelope(poses['truck-north'])])
    assert yielded
    assert all(state.fraction == 1. for state in update.values())


def test_converging_lanes_yield_before_trucks_get_wedged_side_by_side():
    pytest.importorskip('pxr.Usd')
    from math import atan
    from waigaoqiao_iecs_batch import RouteLeg
    from waigaoqiao_iecs_edge_traffic import EdgeRoadTraffic, RoadCommand
    from waigaoqiao_iecs_traffic import can_place, truck_envelope

    main = RouteLeg([(x, 0., 0., 0.) for x in range(-60, 111, 2)])
    ramps = []
    for x in range(-60, 111, 2):
        if x < 0:
            y, yaw = -x / 2, atan(-.5)
        elif x > 55:
            y, yaw = (x - 55) / 2, atan(.5)
        else:
            y, yaw = 0., 0.
        ramps.append((x, y, 0., yaw))
    branch = RouteLeg(ramps)
    commands = {'main': RoadCommand(('AIV', 'main'), main, 1., main.travel_time),
                'branch': RoadCommand(('AIV', 'branch'), branch, 1., branch.travel_time)}
    poses = {key: command.route.samples[0] for key, command in commands.items()}
    controller = EdgeRoadTraffic()
    for _ in range(170):
        motion = controller.step(commands, poses, .4)
        poses = {key: commands[key].route.pose(state.distance) for key, state in motion.items()}
        assert can_place(poses['main'], [truck_envelope(poses['branch'])])
    assert all(state.fraction == 1. for state in motion.values())


def test_surveyed_quay_approaches_and_yard_returns_release_their_turns():
    Usd = pytest.importorskip('pxr.Usd')
    from itertools import combinations
    from waigaoqiao_iecs_edge_jobs import EdgeJobScene, _in_truck_parking
    from waigaoqiao_iecs_edge_traffic import EdgeRoadTraffic, RoadCommand, RoadProgress, RoadReservations
    from waigaoqiao_iecs_traffic import can_place, truck_envelope

    # Recorded distances at the bend near ENU (278, 241). One group turns
    # west as a third vehicle approaches the adjacent northbound turn.
    junction = {'AIV01': ('STS01@1', 1430.03), 'AIV04': ('STS03@5', 1394.70),
                'AIV13': ('STS09@1', 1417.85)}
    scene = EdgeJobScene(Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda')))
    try:
        list(scene.prepare())
        routes = {key: scene.prepare_leg(key, dock) for key, (dock, _) in junction.items()}
        # The other measured queue had three returning trucks on the straight
        # lane behind the bend where RTG06 traffic merges.
        yard = {'AIV04': ('RTG04', '1E47', 225.87), 'AIV21': ('RTG06', '1G49', 182.02),
                'AIV01': ('RTG01', '1D47', 254.40), 'AIV18': ('RTG01', '1D49', 239.93)}
        returning = {}
        for truck, (rtg, bay, _) in yard.items():
            station = f'{rtg}@{bay}'
            scene.stops[station] = scene.bay_stops[rtg, bay]
            returning[truck] = scene.prepare_leg(station, truck)
        for legs, points, variable, parking in ((routes, junction, 'AIV13', 'leave'),
                                                 (returning, yard, 'AIV21', 'arrive')):
            reservations = RoadReservations(_in_truck_parking)
            for offset in (-15., -5., 10.):
                traffic = EdgeRoadTraffic(_in_truck_parking, reserve_legs=True)
                traffic.reservations = reservations
                commands, poses = {}, {}
                for key, leg in legs.items():
                    distance = points[key][-1] - 110. - (offset if key == variable else 0.)
                    commands[key] = RoadCommand((key,), leg, 1., leg.travel_time, parking)
                    traffic.progress[key] = RoadProgress((key,), leg.progress_at_distance(distance), distance, True)
                    poses[key] = leg.pose(distance)
                for _ in range(300):
                    motion = traffic.step(commands, poses, .5)
                    poses = {key: legs[key].pose(state.distance) for key, state in motion.items()}
                    assert all(can_place(a, [truck_envelope(b)]) for a, b in combinations(poses.values(), 2))
                    if all(state.distance > points[key][-1] + 85. for key, state in motion.items()):
                        break
                else:
                    pytest.fail('集卡未全部驶离测绘转弯区')
    finally:
        scene.close()


def test_road_claim_allows_parallel_lanes_and_releases_a_cleared_crossing():
    pytest.importorskip('pxr.Usd')
    from math import pi
    from waigaoqiao_iecs_batch import RouteLeg
    from waigaoqiao_iecs_edge_traffic import EdgeRoadTraffic, RoadCommand

    x = RouteLeg([(n, 0., 0., 0.) for n in range(-70, 151, 2)])
    parallel = RouteLeg([(n, 4., 0., 0.) for n in range(-70, 151, 2)])
    crossing = RouteLeg([(0., n, 0., pi / 2) for n in range(-70, 151, 2)])
    commands = {'east': RoadCommand(('AIV', 'east'), x, 1., x.travel_time),
                'parallel': RoadCommand(('AIV', 'parallel'), parallel, 1., parallel.travel_time),
                'south': RoadCommand(('gate', 'order', 'entry'), crossing, 1., crossing.travel_time)}
    poses = {key: command.route.samples[0] for key, command in commands.items()}
    controller = EdgeRoadTraffic(reserve_legs=True)
    overlapped = False
    for tick in range(180):
        progress = controller.step(commands, poses, .4)
        for key, value in progress.items():
            poses[key] = commands[key].route.pose(value.distance)
        if tick == 2:
            assert {'east','parallel'} <= controller.moving
            assert not progress['south'].admitted
        overlapped |= 'south' in controller.moving and 'east' in controller.moving
    assert overlapped
    assert all(value.fraction == 1. for value in progress.values())


def test_parking_claim_detects_reversing_into_the_same_aisle():
    pytest.importorskip('pxr.Usd')
    from waigaoqiao_iecs_batch import RouteLeg
    from waigaoqiao_iecs_edge_traffic import RoadCommand, RoadReservations

    returning = RouteLeg([(x, 0., 0., 0.) for x in range(80, 29, -2)])
    leaving = RouteLeg([(x, 0., 0., 0.) for x in range(0, 101, 2)])
    other_aisle = RouteLeg([(x, 8., 0., 0.) for x in range(0, 101, 2)])
    parking = RoadReservations(lambda _: True)
    live = {'inbound': (RoadCommand(('back',), returning, 1., returning.travel_time, 'arrive'), 0.)}
    overlapping = RoadCommand(('out',), leaving, 1., leaving.travel_time, 'leave')
    separate = RoadCommand(('other-aisle',), other_aisle, 1., other_aisle.travel_time, 'leave')
    assert parking.claim('out', overlapping, live, {}, {}) == '等待停车场交叉或倒车区放行（inbound）'
    assert parking.claim('other-aisle', separate, live, {}, {}) == ''


def test_quay_dock_is_reserved_when_a_turn_clips_it_between_surveyed_vertices():
    pytest.importorskip('pxr.Usd')
    from waigaoqiao_iecs_batch import RouteLeg
    from waigaoqiao_iecs_edge_traffic import RoadCommand, RoadReservations
    from waigaoqiao_iecs_traffic import can_place, truck_envelope

    # Relative to the STS03 lane 1 dock, the direct STS01 entry clears both
    # measured vertices but sweeps a trailer corner through the occupied berth.
    dock = (0., 0., 0., 2.64594882)
    turn = RouteLeg([(-7.61831869, -7.35740072, 0., 1.72432118),
                     (-8.04735896, -5.40547650, 0., 1.85313198)])
    parked = truck_envelope(dock)
    assert all(can_place(pose, [parked]) for pose in turn.samples)
    assert not can_place(turn.pose(1.), [parked])
    inbound = RoadCommand(('01',), turn, 1., turn.travel_time)
    dock_leg = RouteLeg([(50., 0., 0., dock[3]), dock])
    docking = RoadCommand(('04',), dock_leg, 1., dock_leg.travel_time, handoff=True)
    reservations = RoadReservations(lambda _: False)
    assert '04' in reservations.claim('01', inbound, {}, {'04': dock}, {'04': dock_leg})
    assert '01' in reservations.claim('04', docking, {'01': (inbound, 0.)}, {}, {})
    assert reservations._blocks_remaining(turn, 0., dock)


@pytest.mark.parametrize('from_gate', [False, True])
def test_departures_use_a_distant_crossing_concurrently_and_yield_when_they_reach_it(from_gate):
    pytest.importorskip('pxr.Usd')
    from math import pi
    from waigaoqiao_iecs_batch import RouteLeg
    from waigaoqiao_iecs_edge_traffic import EdgeRoadTraffic, RoadCommand
    from waigaoqiao_iecs_traffic import can_place, truck_envelope

    east = RouteLeg([(n, 0., 0., 0.) for n in range(-100, 101, 2)])
    north = RouteLeg([(0., n, 0., pi / 2) for n in range(-100, 101, 2)])
    commands = {key: RoadCommand((key,), route, 1., route.travel_time, 'leave')
                for key, route in [('AIV01', east), ('AIV02', north)]}
    if from_gate:
        commands['AIV02'] = RoadCommand(('gate', 'inbound', 'entry'), north, 1., north.travel_time, handoff=True)
    poses = {key: cmd.route.samples[0] for key, cmd in commands.items()}
    traffic = EdgeRoadTraffic(lambda pose: min(pose[:2]) < -80., reserve_legs=True)
    crossing_wait = False
    for tick in range(200):
        progress = traffic.step(commands, poses, .4)
        poses = {key: commands[key].route.pose(state.distance) for key, state in progress.items()}
        if tick == 2:
            assert traffic.moving == set(commands)
        crossing_wait |= any('让行' in state.waiting for state in progress.values())
        assert can_place(poses['AIV01'], [truck_envelope(poses['AIV02'])])
    assert crossing_wait
    assert all(state.fraction == 1. for state in progress.values())


def test_distant_return_releases_outgoing_lane_then_waits_before_the_entrance():
    pytest.importorskip('pxr.Usd')
    from dataclasses import replace
    from math import pi
    from waigaoqiao_iecs_batch import RouteLeg
    from waigaoqiao_iecs_edge_traffic import EdgeRoadTraffic, RoadCommand
    from waigaoqiao_iecs_traffic import can_place, truck_envelope

    inbound = RouteLeg([(x, 0., 0., 0.) for x in range(0, 1031, 2)]
                       + [(x, 0., 0., 0.) for x in range(1028, 999, -2)])
    outbound = RouteLeg([(x, 0., 0., pi) for x in range(980, 859, -2)]
                        + [(x, -(860 - x) * .5, 0., pi) for x in range(858, 835, -2)]
                        + [(x, -12., 0., pi) for x in range(834, 699, -2)])
    commands = {'in': RoadCommand(('in',), inbound, 1., inbound.travel_time, 'arrive')}
    poses = {'in': inbound.samples[0], 'out': outbound.samples[0]}
    traffic = EdgeRoadTraffic(lambda p: p[0] >= 900., reserve_legs=True)
    traffic.step(commands, poses, 1.)
    commands['out'] = RoadCommand(('out',), outbound, 0., outbound.travel_time, 'leave')
    for _ in range(150):
        motion = traffic.step(commands, poses, 1.)
        poses = {key: commands[key].route.pose(state.distance) for key, state in motion.items()}
    assert motion['out'].admitted
    assert 750. < motion['in'].distance < 800.
    assert 'out' in motion['in'].waiting
    commands['out'] = replace(commands['out'], requested=1.)
    for _ in range(220):
        motion = traffic.step(commands, poses, 1.)
        poses = {key: commands[key].route.pose(state.distance) for key, state in motion.items()}
        assert can_place(poses['in'], [truck_envelope(poses['out'])])
    assert all(state.fraction == 1. for state in motion.values())


def test_returning_trucks_clear_their_work_lanes_before_a_distant_crossing():
    pytest.importorskip('pxr.Usd')
    from math import pi
    from waigaoqiao_iecs_batch import RouteLeg
    from waigaoqiao_iecs_edge_traffic import EdgeRoadTraffic, RoadCommand
    from waigaoqiao_iecs_traffic import can_place, truck_envelope

    east = RouteLeg([(n, 0., 0., 0.) for n in range(-400, 501, 2)])
    north = RouteLeg([(0., n, 0., pi / 2) for n in range(-400, 501, 2)])
    routes = {'AIV01': east, 'AIV02': north}
    commands = {key: RoadCommand((key,), route, 1., route.travel_time, 'arrive')
                for key, route in routes.items()}
    poses = {key: route.samples[0] for key, route in routes.items()}
    traffic = EdgeRoadTraffic(lambda p: max(p[:2]) >= 450., reserve_legs=True)

    traffic.step({'AIV02': commands['AIV02']}, poses, .4)
    crossing_wait = False
    for tick in range(500):
        motion = traffic.step(commands, poses, .4, routes)
        poses = {key: routes[key].pose(state.distance) for key, state in motion.items()}
        if tick == 2:
            assert traffic.moving == set(routes)
        crossing_wait |= any('让行' in state.waiting for state in motion.values())
        assert can_place(poses['AIV01'], [truck_envelope(poses['AIV02'])])
    assert crossing_wait
    assert all(state.fraction == 1. for state in motion.values())


@pytest.mark.parametrize('parking,handoff', [('', True), ('arrive', False), ('', False)])
def test_work_lane_egress_starts_before_a_distant_conflict_clears(parking, handoff):
    pytest.importorskip('pxr.Usd')
    from dataclasses import replace
    from math import pi
    from waigaoqiao_iecs_batch import RouteLeg
    from waigaoqiao_iecs_edge_traffic import EdgeRoadTraffic, RoadCommand
    from waigaoqiao_iecs_traffic import can_place, truck_envelope

    exit_route = RouteLeg([(x, 0., 0., 0.) for x in range(0, 601, 2)])
    crossing = RouteLeg([(340., y, 0., pi / 2) for y in range(-100, 201, 2)])
    commands = {
        'departing': RoadCommand(('departure',), exit_route, 1., exit_route.travel_time,
                                 parking, handoff=handoff, egress=True),
        'crossing': RoadCommand(('crossing',), crossing, 0., crossing.travel_time),
    }
    poses = {'departing': exit_route.samples[0], 'crossing': crossing.samples[0]}
    traffic = EdgeRoadTraffic(lambda p: p[0] >= 555., reserve_legs=True)
    traffic.step({'crossing': commands['crossing']}, poses, .4)

    poses['front'] = exit_route.pose(20.)
    for _ in range(3):
        motion = traffic.step(commands, poses, .4)
    assert motion['departing'].distance == 0.
    assert 'front' in motion['departing'].waiting
    poses.pop('front')

    for tick in range(70):
        motion = traffic.step(commands, poses, .4)
        poses['departing'] = exit_route.pose(motion['departing'].distance)
        if tick == 1:
            assert 'departing' in traffic.moving
    assert 20. <= motion['departing'].distance <= 70.
    assert 'crossing' in motion['departing'].waiting

    commands['crossing'] = replace(commands['crossing'], requested=1.)
    for _ in range(400):
        motion = traffic.step(commands, poses, .4)
        poses['departing'] = exit_route.pose(motion['departing'].distance)
        poses['crossing'] = crossing.pose(motion['crossing'].distance)
        assert can_place(poses['departing'], [truck_envelope(poses['crossing'])])
    assert all(state.fraction == 1. for state in motion.values())


def test_egress_can_move_on_admission_only_when_present_and_clear():
    pytest.importorskip('pxr.Usd')
    from waigaoqiao_iecs_batch import RouteLeg
    from waigaoqiao_iecs_edge_traffic import EdgeRoadTraffic, RoadCommand

    route = RouteLeg([(x, 0., 0., 0.) for x in range(101)])
    command = RoadCommand(('gate', 'job', 'exit'), route, 1., route.travel_time, egress=True)

    def first_tick(poses):
        traffic = EdgeRoadTraffic(reserve_legs=True)
        return traffic.step({'truck': command}, poses, .4)['truck']

    assert first_tick({}).distance == 0.
    blocked = first_tick({'truck': route.pose(0.), 'front': route.pose(20.)})
    assert blocked.distance == 0. and 'front' in blocked.waiting
    clear = first_tick({'truck': route.pose(0.)})
    assert clear.fraction == pytest.approx(.4 / route.travel_time)
    assert clear.distance > 0.


def test_detour_egress_finds_a_straight_hold_after_the_join_and_bends():
    pytest.importorskip('pxr.Usd')
    from math import cos, pi, sin
    from waigaoqiao_iecs_batch import RouteLeg
    from waigaoqiao_iecs_edge_traffic import EdgeRoadTraffic, FOLLOW_DISTANCE, RoadCommand, RoadProgress
    from waigaoqiao_iecs_quay_detour import DetourLeg

    original = RouteLeg([(x, 0., 0., 0.) for x in range(601)])
    # The nominal stops at 21, 42 and 63 metres ahead all lie in an S bend.
    join = 100.
    points = [original.pose(join)]
    for i in range(1, 501):
        x, y, _, yaw = points[-1]
        angle = (i if i <= 16 else 32 - i if i <= 48 else min(0, i - 64)) / 16.
        points.append((x + cos(yaw), y + sin(yaw), 0., angle))
    detour = DetourLeg(original, join, RouteLeg(points))
    crossing = RouteLeg([(340., y, 0., pi / 2) for y in range(-100, 201, 2)])
    commands = {
        'return': RoadCommand(('return',), detour, 1., original.travel_time, 'arrive', egress=True),
        'crossing': RoadCommand(('crossing',), crossing, 0., crossing.travel_time),
    }
    poses = {'return': detour.pose(join), 'crossing': crossing.samples[0]}
    traffic = EdgeRoadTraffic(lambda p: p[0] >= 525., reserve_legs=True)
    traffic.step({'crossing': commands['crossing']}, poses, .4)
    traffic.progress['return'] = RoadProgress(('return',), detour.join_progress, join)
    state = traffic.step(commands, poses, .4)['return']
    assert state.distance > join and state.fraction > detour.join_progress
    prefix, onward = state.egress
    assert join + 3 * FOLLOW_DISTANCE < prefix.length < join + 4 * FOLLOW_DISTANCE
    assert prefix.samples[-1] == onward.samples[0]
    for _ in range(100):
        previous = state.distance
        poses['return'] = detour.pose(previous)
        state = traffic.step(commands, poses, .4)['return']
        assert previous <= state.distance <= prefix.length + 1e-7
    assert state.distance == pytest.approx(prefix.length) and 'crossing' in state.waiting


@pytest.mark.parametrize('parking', ['arrive', ''])
def test_quay_return_retries_bridge_before_distant_yard_is_released(parking):
    pytest.importorskip('pxr.Usd')
    from math import pi
    from waigaoqiao_iecs_batch import RouteLeg
    from waigaoqiao_iecs_edge_traffic import EdgeRoadTraffic, RoadCommand

    route = RouteLeg([(x, 0., 0., 0.) for x in range(0, 901, 2)])
    route.bridge_holds = (360., 280.)
    opposing = RouteLeg([(x, 0., 0., pi) for x in range(660, 500, -2)])
    commands = {'empty': RoadCommand(('empty',), route, 1., route.travel_time, parking,
                                     handoff=not parking, egress=True),
                'other': RoadCommand(('other',), opposing, 0., opposing.travel_time)}
    traffic = EdgeRoadTraffic(lambda p: p[0] >= 850., reserve_legs=True)
    poses = {'empty': route.pose(0.), 'other': opposing.pose(0.), 'parked': route.pose(140.)}
    traffic.step({'other': commands['other']}, poses, .5)
    departure = RouteLeg(route.samples[70:])
    for _ in range(36):
        p = traffic.step(commands, poses, .5, {'parked': departure})['empty']
        poses['empty'] = route.pose(p.distance)
    assert 20. < p.distance < 85.
    poses.pop('parked')
    for _ in range(120):
        p = traffic.step(commands, poses, .5)['empty']
        poses['empty'] = route.pose(p.distance)
    assert p.distance == pytest.approx(360.)
    assert 'other' in p.waiting
    assert traffic.reservations._clashes(route, opposing, bridge_merge=True)


@pytest.mark.parametrize('early', [True, False])
def test_turn_prefetch_keeps_the_same_yield_point_even_when_late(early):
    pytest.importorskip('pxr.Usd')
    from concurrent.futures import Future
    from types import SimpleNamespace
    from waigaoqiao_iecs_batch import RouteLeg
    from waigaoqiao_iecs_edge_traffic import EdgeRoadTraffic, RoadCommand, RoadProgress

    pending = Future()
    traffic = EdgeRoadTraffic(reserve_legs=True, planner=SimpleNamespace(submit=lambda *args: pending))
    ready = {}
    for key, y in [('a', 0.), ('b', 4.)]:
        route = RouteLeg([(x, y, 0., 0.) for x in range(501)])
        traffic.reservations._cells(route)
        ready[key] = RoadCommand((key,), route, 1., route.travel_time)
        traffic.progress[key] = RoadProgress((key,), admitted=True)
    traffic.progress['a'].distance = 250.
    traffic._hold_turns(ready, {})
    assert traffic.pending_turns[-1] is pending
    zones = [(280., 285., 290., 295.)]
    if early:
        pending.set_result(zones)
    else:
        traffic.reservations.compute_turns = lambda *args: zones
    traffic.progress['b'].distance = 250.
    limits = {}
    traffic._hold_turns(ready, limits)
    assert 250. < limits['b'] < 290. and 'a' not in limits
    if not early:
        pending.set_result([])
        traffic._hold_turns(ready, {})
    assert traffic.reservations.turn_zones(ready['a'].route,ready['b'].route) == zones


def test_short_egress_only_reserves_turns_it_can_reach(monkeypatch):
    pytest.importorskip('pxr.Usd')
    from waigaoqiao_iecs_batch import RouteLeg
    from waigaoqiao_iecs_edge_traffic import EdgeRoadTraffic, RoadCommand, RoadProgress

    traffic = EdgeRoadTraffic(reserve_legs=True)
    ready = {}
    for key, y in [('a', 0.), ('b', 5.)]:
        route = RouteLeg([(x, y, 0., 0.) for x in range(101)])
        ready[key] = RoadCommand((key,), route, 1., route.travel_time)
        traffic.progress[key] = RoadProgress((key,), admitted=True)
    monkeypatch.setattr(traffic.reservations, 'turn_zones', lambda a, b: [(60., 75., 65., 80.)])
    limits = {'a': 42.}
    traffic._hold_turns(ready, limits)
    assert 'b' not in limits and not traffic.turn_owners
    limits = {'a': 70.}
    traffic._hold_turns(ready, limits)
    assert limits['b'] < 65. and list(traffic.turn_owners.values()) == ['a']


def test_queued_gate_truck_cannot_keep_a_second_merge_ahead_of_the_leading_truck(monkeypatch):
    pytest.importorskip('pxr.Usd')
    from waigaoqiao_iecs_batch import RouteLeg
    from waigaoqiao_iecs_edge_traffic import BODY_REACH, CROSSING_STRIDE, EdgeRoadTraffic, RoadCommand, RoadProgress

    traffic = EdgeRoadTraffic(reserve_legs=True)
    ready = {}
    for key, y in [('AIV06', 0.), ('EXT-003', 5.)]:
        route = RouteLeg([(x, y, 0., 0.) for x in range(151)])
        ready[key] = RoadCommand((key,), route, 1., route.travel_time)
        traffic.progress[key] = RoadProgress((key,), admitted=True)
    # Recreate the measured 3M/3N queue. The external truck had priority
    # but stalled at an earlier turn behind AIV06's follower AIV20.
    start = 10. + BODY_REACH + CROSSING_STRIDE
    monkeypatch.setattr(traffic.reservations, 'turn_zones', lambda a, b: [(start, 32., 79., 107.)])
    gate = ('AIV06',), ('EXT-003',), start, 79.
    traffic.turn_owners[gate] = 'EXT-003'
    traffic.progress['AIV06'].distance = 10.
    limits = {}
    traffic._hold_turns(ready, limits)
    assert 'AIV06' not in limits and traffic.turn_owners[gate] == 'AIV06'
    # Once the external truck has crossed its yield line it keeps priority.
    traffic.turn_owners[gate] = 'EXT-003'
    traffic.progress['EXT-003'].distance = 79. - BODY_REACH - CROSSING_STRIDE + .1
    limits = {}
    traffic._hold_turns(ready, limits)
    assert limits['AIV06'] == pytest.approx(10.) and 'EXT-003' not in limits


def test_reservation_sees_oncoming_trailer_sweep_between_road_vertices():
    pytest.importorskip('pxr.Usd')
    from waigaoqiao_iecs_batch import RouteLeg
    from waigaoqiao_iecs_edge_traffic import RoadReservations
    from waigaoqiao_iecs_traffic import _overlap, truck_envelope

    turn = RouteLeg([(-34.054, -236.613, 0., -.610), (-32.449, -237.799, 0., -.740),
                     (-31.080, -239.246, 0., -1.065), (-30.467, -241.111, 0., -1.614)])
    oncoming = RouteLeg([(-34.021, -261.127, 0., 1.011), (-32.959, -259.433, 0., 1.011),
                         (-31.897, -257.739, 0., 1.011), (-30.834, -256.046, 0., 1.011)])
    for a in map(truck_envelope, turn.samples[::2]):
        for b in map(truck_envelope, oncoming.samples[::2]):
            assert a[2] * b[2] + a[3] * b[3] >= -.25 or not _overlap(a, b)
    assert RoadReservations(lambda _: False)._clashes(turn, oncoming, local_crossings=True)


def test_dock_segment_bounds_preserve_swept_collision_and_following_checks():
    pytest.importorskip('pxr.Usd')
    import math
    import random
    from waigaoqiao_iecs_batch import RouteLeg
    from waigaoqiao_iecs_edge_traffic import RoadReservations, _too_close_ahead
    from waigaoqiao_iecs_traffic import _overlap, SWEEP_STEP, truck_envelope

    rng = random.Random(76)
    for _ in range(20):
        x, y = rng.uniform(-40., 40.), rng.uniform(-40., 40.)
        poses = []
        for _ in range(35):
            yaw = rng.uniform(-math.pi, math.pi)
            x += rng.uniform(1., 4.) * math.cos(yaw)
            y += rng.uniform(1., 4.) * math.sin(yaw)
            poses.append((x, y, 0., yaw))
        route = RouteLeg(poses)
        reservations = RoadReservations(lambda _: False)
        for _ in range(8):
            pose = rng.choice(poses)
            dock = (pose[0] + rng.uniform(-30., 30.), pose[1] + rng.uniform(-30., 30.),
                    0., rng.uniform(-math.pi, math.pi))
            body = truck_envelope(dock)
            for keep_gap in (False, True):
                expected = -float('inf')
                for index in sorted(reservations._near_dock_segments(route, dock), reverse=True):
                    start, end = route.distances[index:index + 2]
                    steps = max(1, math.ceil((end - start) / (SWEEP_STEP * .5)))
                    for tick in range(steps, -1, -1):
                        distance = start + (end - start) * tick / steps
                        probe = truck_envelope(route.pose(distance))
                        if _overlap(probe, body) or (keep_gap and _too_close_ahead(probe, body)):
                            expected = distance
                            break
                    if expected >= 0.:
                        break
                reservations._blocks_remaining(route, 0., dock, keep_gap=keep_gap)
                assert reservations.stop_conflicts[route, dock, keep_gap] == expected


def test_prepared_reservations_reuse_only_exact_routes_and_rebuild_outbound_set():
    pytest.importorskip('pxr.Usd')
    from waigaoqiao_iecs_batch import RouteLeg
    from waigaoqiao_iecs_edge_traffic import RoadReservations

    parking = lambda pose: pose[0] < 0.
    one = RouteLeg([(float(x), 0., 0., 0.) for x in range(-40, 201, 2)])
    two = RouteLeg([(float(x), 5., 0., 0.) for x in range(-40, 201, 2)])
    changed = RouteLeg([(float(x), 6., 0., 0.) for x in range(-40, 201, 2)])
    old = RoadReservations(parking)
    old._cells(one)
    old._cells(two)
    old._clashes(one, two)
    old.work_lane_egresses(one)
    old.return_legs[one] = ('dependent', 'on old outbound set')

    new = RoadReservations(parking)
    new.reuse_routes(old, [one, changed])
    assert (one, False) in new.lane_cells and (two, False) not in new.lane_cells
    assert not new.lane_conflicts and not new.return_legs and not new.outbound_legs
    assert new.egress_legs[one] is old.egress_legs[one]
    new._cells(one)  # A cached lookup still registers the active departure.
    new._cells(changed)
    assert new.outbound_legs == {one, changed}
    assert two not in new.outbound_legs
    different_parking = RoadReservations(lambda pose: pose[0] < 0.)
    different_parking.reuse_routes(old, [one, two])
    assert not different_parking.lane_cells


@pytest.mark.parametrize('terminal_status', ['completed', 'failed', 'cancelled'])
def test_terminal_orders_keep_stopped_trucks_but_release_their_claims(terminal_status):
    pytest.importorskip('pxr.Usd')
    from types import SimpleNamespace
    from waigaoqiao_iecs_edge_jobs import EdgeJobScene

    class Traffic:
        def step(self, commands, poses, seconds, departures):
            assert not commands and not departures
            assert set(poses) == {'AIV01', 'EXT-001'}
            return {}

    state = {'devices': [dict(id='AIV01', orderId='01', role='AIV', online=True,
                              status='running', requested_progress=1., commandId='drive')],
             'job_batch': {'orders': [dict(id='01', status=terminal_status, vehicle='AIV01'),
                                      dict(id='02', status='cancelled', external_vehicle='EXT-001')]},
             'gate_motions': {'02': dict(leg='entry', requested_progress=1., done=False)}}
    actor = {'floor': (1., 2., 3.), 'heading': 0.}
    scene = SimpleNamespace(traffic=Traffic(), traffic_time=None, paths={'AIV01'},
        external_trucks={'EXT-001':('02','entry',.2,None)},
        trucks=SimpleNamespace(vehicles={'AIV01':actor,'EXT-001':actor},deck_height_for=lambda key: 1.),
        _waiting_departures=lambda orders,gates: {})
    EdgeJobScene.advance_traffic(scene, state)
    assert not scene.travel_approvals and not scene.gate_approvals


def test_completed_transport_releases_its_path_while_crane_works():
    pytest.importorskip('pxr.Usd')
    from types import SimpleNamespace
    from waigaoqiao_iecs_edge_jobs import EdgeJobScene

    inbound, outbound = object(), object()
    motion = SimpleNamespace(token=('AIV', 'transport'), fraction=1., waiting='', admitted=True)

    class Traffic:
        progress = {'AIV01': motion}

        def step(self, commands, poses, seconds, departures):
            assert departures == {'AIV01': outbound}
            return self.progress

    scene = SimpleNamespace(traffic=Traffic(), traffic_time=None, scene_faults={}, next_routes={},
        trucks=SimpleNamespace(vehicles={}), truck_route=lambda row: ('STS01', 'RTG02', inbound),
        _waiting_departures=lambda orders, gates: {'AIV01': outbound})
    row = dict(role='AIV', id='AIV01', commandId='transport', operation='transport', online=True, status='done',
               requested_progress=1., duration_s=20.)
    EdgeJobScene.advance_traffic(scene, {'devices':[row]})
    assert scene.travel_approvals == {'transport':1.}


def test_admission_protects_stationary_handoff_egress_and_queue_space():
    pytest.importorskip('pxr.Usd')
    from math import atan2
    from waigaoqiao_iecs_batch import RouteLeg
    from waigaoqiao_iecs_edge_traffic import RoadCommand, RoadReservations

    def straight(y, end):
        return RouteLeg([(x, y, 0., 0.) for x in range(-25, end+1, 2)])

    reservations = RoadReservations(lambda _: False)
    parked = (53., 0., 0., 0.)
    clear_egress = RouteLeg([(x, 0., 0., 0.) for x in range(53,111,2)])
    adjacent_approach = straight(6., 35)
    conflicting_exit = RouteLeg([(35.,6.,0.,atan2(-6.,18.)),(53.,0.,0.,0.),(70.,0.,0.,0.)])
    assert not adjacent_approach.blocks(parked)
    assert not clear_egress.blocks(adjacent_approach.samples[-1])
    first = RoadCommand(('AIV', 'dock'), adjacent_approach, 1., adjacent_approach.travel_time,
                        handoff=True, next_route=conflicting_exit)
    assert reservations.claim('loaded', first, {}, {'parked':parked},
                              {'parked':clear_egress}) == '等待前车离开交接位（parked）'

    close_queue = straight(0., 35)
    assert not close_queue.blocks(parked)
    second = RoadCommand(('AIV', 'queue'), close_queue, 1., close_queue.travel_time)
    assert reservations.claim('loaded', second, {}, {'parked':parked},
                              {'parked':clear_egress}) == '等待前车离开交接位（parked）'
