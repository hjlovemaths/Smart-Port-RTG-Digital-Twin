"""Every internal protocol truck starts at a marked southeast parking bay."""
import math
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / path) for path in ('services', 'omniverse/scripts', 'blender',
                                             'omniverse/extensions/smartport.agent_panel')]


def test_all_edge_parking_bays_are_separate_with_a_paved_exit():
    Usd = pytest.importorskip('pxr.Usd')
    from build_waigaoqiao_ground import east_north
    from build_waigaoqiao_parking import PARKING_BOUNDS, PARKING_PATH, ROWS
    from waigaoqiao_iecs_routes import PARKING_EXIT, PARKING_EXIT_INNER, SurveyRoads, _parking_local, _track
    from waigaoqiao_iecs_traffic import BODY_HALF_LENGTH, BODY_HALF_WIDTH, can_place, truck_envelope

    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    roads = SurveyRoads(stage, avoid_fixtures=True)
    homes = roads.workbench_parking_homes(30)
    assert homes[:12] == roads.homes
    assert sum(path is None for path, _ in homes) == 18
    assert all(path.startswith(f'{PARKING_PATH}/TruckFleet/') for path, _ in homes[:12])
    hulls = [truck_envelope(pose) for _, pose in homes]
    rows = {row for row in ROWS if row.group == 'Truck'}
    left, bottom, right, top = PARKING_BOUNDS
    for index, (_, pose) in enumerate(homes):
        x, y = _parking_local(pose[:2])
        assert left < x < right and bottom < y < top
        assert any(row.bottom <= y <= row.top for row in rows)
        parked = hulls[:index] + hulls[index+1:]
        assert can_place(pose, parked)
        entry, = roads._road_options(pose, True)
        assert entry.lane == (PARKING_EXIT_INNER if index % 2 else PARKING_EXIT)
        assert roads._is_paved(entry.points)
        points = [east_north(point) for point in entry.points]
        assert math.dist(points[0], pose[:2]) < 1e-5
        assert math.dist(points[-1], pose[:2]) > 18.
        for x, y, yaw in _track(entry.points, .75, first_heading=pose[3]):
            assert can_place((x, y, pose[2], yaw), parked)
            assert not roads.clearance.first_obstacle(x, y, yaw)
            cx, cy, c, s = truck_envelope((x, y, pose[2], yaw))
            assert all(roads.pavement.height(cx + u*c - v*s, cy + u*s + v*c) is not None
                       for u in (-BODY_HALF_LENGTH, BODY_HALF_LENGTH)
                       for v in (-BODY_HALF_WIDTH, BODY_HALF_WIDTH))


def test_adjacent_edge_departures_have_room_to_run_abreast():
    Usd = pytest.importorskip('pxr.Usd')
    from waigaoqiao_iecs_batch import RouteLeg
    from waigaoqiao_iecs_edge_jobs import _in_truck_parking
    from waigaoqiao_iecs_edge_traffic import EdgeRoadTraffic, RoadCommand
    from waigaoqiao_iecs_routes import SurveyRoads, _parking_local
    from waigaoqiao_iecs_traffic import can_place, truck_envelope

    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    roads = SurveyRoads(stage, sample_m=2., avoid_fixtures=True)
    homes = roads.workbench_parking_homes(30)
    poses = {f'AIV{i:02}': pose for i, (_, pose) in enumerate(homes, 1)}
    traffic = EdgeRoadTraffic(_in_truck_parking, reserve_legs=True)
    stops = roads.protocol_quay_staging_stops()
    commands = {}
    for key, destination in (('AIV01', 'QSTAGE-01'), ('AIV02', 'QSTAGE-02')):
        leg = RouteLeg(roads.route(poses[key], stops[destination]))
        commands[key] = RoadCommand((key, 'stage'), leg, 1., leg.travel_time, 'leave', handoff=True)
    ticks_abreast = 0
    for _ in range(600):
        states = traffic.step(commands, poses, .2)
        for key, state in states.items():
            poses[key] = commands[key].route.pose(state.distance)
        for key in commands:
            assert can_place(poses[key], (truck_envelope(other) for j, other in poses.items() if j != key))
        if len(traffic.moving) == 2:
            (ax, ay), (bx, by) = [_parking_local(poses[i][:2]) for i in commands]
            if -35. < ax < 45. and abs(ax - bx) < 14. and abs(abs(ay - by) - 4.2) < .05:
                ticks_abreast += 1
        if all(not _in_truck_parking(poses[key]) for key in commands):
            break
    assert ticks_abreast >= 5
    assert all(not _in_truck_parking(poses[key]) for key in commands)


def test_trucks_can_move_abreast_on_both_surveyed_southbound_exit_lanes():
    Usd = pytest.importorskip('pxr.Usd')
    from waigaoqiao_iecs_batch import RouteLeg
    from waigaoqiao_iecs_edge_jobs import _in_truck_parking
    from waigaoqiao_iecs_edge_traffic import EdgeRoadTraffic, RoadCommand
    from waigaoqiao_iecs_routes import SurveyRoads, _parking_local, _track
    from waigaoqiao_iecs_traffic import BODY_HALF_WIDTH, can_place, truck_envelope

    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    roads = SurveyRoads(stage)
    homes = roads.workbench_parking_homes(30)
    commands = {}
    for i in (2, 3):
        key = f'AIV{i:02}'
        home = homes[i-1][1]
        link, = roads._road_options(home, True)
        # Compare the same longitudinal interval on the two measured GIS lanes,
        # downstream of the driveway bends and upstream of the next junction.
        track = _track(roads.lanes[link.lane].points, .5)
        samples = [(x, y, home[2], yaw) for x, y, yaw in track if -56. <= _parking_local((x, y))[1] <= -43.]
        road = RouteLeg(samples)
        commands[key] = RoadCommand((key, 'approach'), road, 1., road.travel_time, 'leave')
    poses = {key: command.route.samples[0] for key, command in commands.items()}
    traffic = EdgeRoadTraffic(_in_truck_parking, reserve_legs=True)
    ticks_abreast = 0
    for _ in range(100):
        states = traffic.step(commands, poses, .2)
        for key, state in states.items():
            poses[key] = commands[key].route.pose(state.distance)
        a, b = poses.values()
        assert can_place(a, (truck_envelope(b),))
        if len(traffic.moving) == 2:
            (ax, ay), (bx, by) = _parking_local(a[:2]), _parking_local(b[:2])
            assert not _in_truck_parking(a) and not _in_truck_parking(b)
            assert abs(ay - by) < .6
            assert .65 < abs(ax - bx) - 2 * BODY_HALF_WIDTH < 1.
            ticks_abreast += 1
        if all(state.fraction == 1. for state in states.values()):
            break
    assert ticks_abreast >= 10
    assert all(state.fraction == 1. for state in states.values())


def test_separate_entrance_and_exit_can_move_at_the_same_time():
    Usd = pytest.importorskip('pxr.Usd')
    from waigaoqiao_iecs_batch import RouteLeg
    from waigaoqiao_iecs_edge_jobs import _in_truck_parking
    from waigaoqiao_iecs_edge_traffic import EdgeRoadTraffic, RoadCommand
    from waigaoqiao_iecs_routes import SurveyRoads
    from waigaoqiao_iecs_traffic import can_place, truck_envelope

    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    roads = SurveyRoads(stage, sample_m=2., avoid_fixtures=True)
    homes = [pose for _, pose in roads.workbench_parking_homes(30)]
    stand = roads.protocol_quay_staging_stops()['QSTAGE-01']
    entering = roads.route(stand, homes[0])
    leaving = roads.route(homes[8], stand)
    entry = next(i for i, pose in enumerate(entering) if _in_truck_parking(pose))
    exit_ = next(i for i, pose in enumerate(leaving) if not _in_truck_parking(pose))
    inbound = RouteLeg(entering[entry - 3:])
    outbound = RouteLeg(leaving[:exit_ + 4])
    commands = {
        'AIV01': RoadCommand(('return',), inbound, 1., inbound.travel_time, 'arrive'),
        'AIV09': RoadCommand(('leave',), outbound, 1., outbound.travel_time, 'leave'),
    }
    poses = {f'AIV{i:02}': pose for i, pose in enumerate(homes, 1)}
    poses['AIV01'] = inbound.samples[0]
    traffic = EdgeRoadTraffic(_in_truck_parking, reserve_legs=True)
    moved_together = False
    for _ in range(240):
        progress = traffic.step(commands, poses, .25)
        for key, motion in progress.items():
            poses[key] = commands[key].route.pose(motion.distance)
        moved_together |= len(traffic.moving) == 2 and all(_in_truck_parking(poses[key]) for key in commands)
        for key in commands:
            assert can_place(poses[key], (truck_envelope(pose) for other, pose in poses.items() if other != key))
        if all(motion.fraction == 1. for motion in progress.values()):
            break
    assert moved_together
    assert all(motion.fraction == 1. for motion in progress.values())
