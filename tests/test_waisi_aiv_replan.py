"""Apply an operator reroute only to the selected active simulated AIV."""

from concurrent.futures import Future
from dataclasses import replace
from math import atan
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

pytest.importorskip('pxr.Usd')
from pxr import Usd

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / p) for p in ('services', 'omniverse/scripts', 'blender',
                                       'omniverse/extensions/smartport.agent_panel')]
from waigaoqiao_iecs_batch import RouteLeg
from waigaoqiao_iecs_edge_traffic import EdgeRoadTraffic, RoadCommand, RoadProgress
from waigaoqiao_iecs_traffic import truck_envelope
import waisi_aiv_replan as replan


class Roads:
    """A straight section and a legal parallel passing lane that rejoins the same dock."""
    _quay_docks = {}
    _lane_cells, _links, _lane_allowed, _fixture_cost = {}, {}, {}, {}

    def _road_options(self, start, leaving):
        return 'straight', 'parallel'

    def _build_route(self, start, target, *, starts, return_lane):
        samples = []
        for x in range(int(start[0]), int(target[0])+1):
            t = min(1., (x-start[0])/35., (target[0]-x)/35.)
            scale = 5. if starts == ('parallel',) else 0.
            slope = scale * 6.*t*(1.-t)/35. * (-1. if x > 100. else 1.)
            samples.append((float(x), scale*t*t*(3.-2.*t), 0., atan(slope)))
        return samples


@pytest.fixture
def fleet():
    route = RouteLeg([(float(x), 0., 0., 0.) for x in range(201)])
    traffic = EdgeRoadTraffic(reserve_legs=True)
    token = ('AIV', 'drive')
    traffic.progress['AIV01'] = RoadProgress(token, route.progress_at_distance(10.), 10., True)
    return SimpleNamespace(
        roads=Roads(), traffic=traffic, road_executor=None, truck_detours={},
        batch=dict(run_id='wave', orders=[dict(id='job', vehicle='AIV01', status='running')]),
        truck_commands={'AIV01': (('wave', 'drive'), 'dock', 'yard')},
        rows={'AIV01': dict(commandId='drive', runId='wave', operation='transport')},
        commands={'AIV01': RoadCommand(token, route, 1., route.travel_time, handoff=True, egress=True)},
        poses={'AIV01': route.pose(10.), 'AIV02': route.pose(75.)}, departures={})


def runtime(scene):
    return SimpleNamespace(aiv_only=True, closed=False, paused=False, last_error='', scene=scene)


def tick(scene):
    replan.apply_replans(scene, scene.rows, scene.commands, scene.poses, scene.departures, 123.)


def test_manual_plan_preserves_command_position_handoff_and_requires_new_claim(fleet):
    original = fleet.commands['AIV01']
    progress = fleet.traffic.progress['AIV01']
    replan.request_replan(runtime(fleet), 'AIV01')
    assert replan.replan_info(fleet, 'AIV01')['pending']
    with pytest.raises(ValueError, match='正在重新规划'):
        replan.request_replan(runtime(fleet), 'AIV01')
    tick(fleet)
    new = fleet.truck_detours['wave', 'drive']
    assert new.original is original.route and new.manual
    assert new.samples[-1] == original.route.samples[-1]
    assert fleet.commands['AIV01'] == replace(original, route=new, duration=new.replan_duration)
    assert new.replan_duration >= new.onward.travel_time / (1. - new.join_progress)
    # The next gateway readback rebuilds RoadCommand with the device's
    # original duration. Its requested speed remains capped in the scene.
    fleet.commands['AIV01'] = replace(original, route=new)
    tick(fleet)
    assert fleet.commands['AIV01'].duration == new.replan_duration
    assert fleet.departures['AIV01'] is new
    assert new.pose_at_progress(progress.fraction) == pytest.approx(fleet.poses['AIV01'])
    assert not progress.admitted and not progress.egress
    assert replan.replan_info(fleet, 'AIV01')['count'] == 1
    assert not replan._blocked(new, progress.distance, [('AIV02', truck_envelope(fleet.poses['AIV02']))])
    fleet.traffic.step(fleet.commands, fleet.poses, .1, fleet.departures)
    assert progress.admitted and progress.distance >= 10.


@pytest.mark.parametrize('change', ['cleared', 'new_blocker', 'new_command', 'too_late', 'conflict'])
def test_worker_rechecks_live_conditions_and_retains_claim(fleet, change, monkeypatch):
    planned = Future()
    fleet.road_executor = SimpleNamespace(submit=lambda *args: planned)
    replan.request_replan(runtime(fleet), 'AIV01')
    tick(fleet)
    original = fleet.commands['AIV01']
    result = replan._plan(fleet.roads, original.route, 10., {'AIV02': fleet.poses['AIV02']}, None)
    assert result
    if change == 'cleared':
        del fleet.poses['AIV02']
    elif change == 'new_blocker':
        fleet.poses['AIV03'] = result.pose(56.)
    elif change == 'new_command':
        fleet.rows['AIV01']['commandId'] = 'other'
    elif change == 'too_late':
        fleet.traffic.progress['AIV01'].distance = 22.
    else:
        monkeypatch.setattr(fleet.traffic.reservations, 'claim', lambda *a: '冲突')
    planned.set_result(result)
    tick(fleet)
    assert not fleet.truck_detours and fleet.commands['AIV01'] is original
    assert fleet.traffic.progress['AIV01'].admitted
    assert not replan.replan_info(fleet, 'AIV01')['pending']


def test_no_idle_or_paused_replan_and_no_stale_count(fleet):
    paused = runtime(fleet)
    paused.paused = True
    with pytest.raises(ValueError, match='继续'):
        replan.request_replan(paused, 'AIV01')
    with pytest.raises(ValueError, match='没有'):
        replan.request_replan(runtime(fleet), 'AIV03')
    del fleet.poses['AIV02']
    replan.request_replan(runtime(fleet), 'AIV01')
    tick(fleet)
    assert not fleet.truck_detours and replan.replan_info(fleet, 'AIV01')['count'] == 1
    fleet.batch['run_id'] = 'next'
    assert replan.replan_info(fleet, 'AIV01')['count'] == 0


def test_prior_round_and_reverse_parking_cannot_replace_current_path(fleet):
    changed = runtime(fleet)
    changed.local_dispatch = SimpleNamespace(run_id='next')
    with pytest.raises(ValueError, match='新一轮'):
        replan.request_replan(changed, 'AIV01')
    fleet.traffic.progress['AIV01'].parking_entry = True
    replan.request_replan(runtime(fleet), 'AIV01')
    tick(fleet)
    assert replan.replan_info(fleet, 'AIV01')['count'] == 0
    assert '最后停靠段' in replan.replan_info(fleet, 'AIV01')['message']
    assert not fleet.truck_detours


def test_planner_failure_does_not_interrupt_the_original_command(fleet):
    failed = Future()
    failed.set_exception(ValueError('无可用连接'))
    fleet.road_executor = SimpleNamespace(submit=lambda *args: failed)
    replan.request_replan(runtime(fleet), 'AIV01')
    original = fleet.commands['AIV01']
    tick(fleet)
    tick(fleet)
    assert not fleet.truck_detours and fleet.commands['AIV01'] is original
    assert '无可用连接' in replan.replan_info(fleet, 'AIV01')['message']


def test_real_waisi_reroutes_around_stopped_vehicle_without_changing_parking_bay():
    from iecs_yard_devices import YardDeviceFleet
    from waigaoqiao_iecs_edge_jobs import EdgeJobScene
    from waigaoqiao_iecs_quay_detour import mark_quay_exit

    stage = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/waisi.usda'))
    profiles = YardDeviceFleet(aiv_only=True).registry_devices
    scene = EdgeJobScene(stage, scale_profiles=profiles)
    try:
        list(scene.prepare())
        for stations in scene.quay_lanes.stops_by_crane.values():
            for station in stations.values():
                try:
                    original = scene.prepare_leg(station, 'AIV01')
                except ValueError:
                    continue
                mark_quay_exit(original)
                blocker = original.pose(65.)
                detour = replan._plan(scene.roads, original, 0., {'AIV02': blocker}, None)
                if detour:
                    assert detour.samples[0] == scene.stops[station]
                    assert detour.samples[-1] == scene.stops['AIV01']
                    assert abs(detour.bridge_x - original.bridge_x) <= 15.
                    assert not replan._blocked(detour, 0., [('AIV02', truck_envelope(blocker))])
                    return
        pytest.fail('Could not find a valid passing lane on the surveyed apron')
    finally:
        scene.close()
