"""A blocked quay departure can change lanes without jumping or colliding."""
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / name) for name in ('services', 'omniverse/scripts', 'blender',
                 'omniverse/extensions/smartport.agent_panel')]


def test_detour_preserves_progress_and_swept_clearance(monkeypatch):
    pytest.importorskip('pxr.Usd')
    import waigaoqiao_iecs_quay_detour as detour_module
    from waigaoqiao_iecs_batch import RouteLeg
    from waigaoqiao_iecs_edge_traffic import _safe_distance
    from waigaoqiao_iecs_traffic import truck_envelope

    monkeypatch.setattr(detour_module, 'quay_coordinates', lambda xy: xy)
    original = RouteLeg([(float(x), 0., 0., 0.) for x in range(201)])
    blocker = (75., 0., 0., 0.)

    class Roads:
        _quay_docks = {}

        def _nearby_links(self, start, leaving):
            assert self._quay_docks[start] == (-1., 10.)
            return ('blocked', 'adjacent')

        def _build_route(self, start, destination, *, starts):
            # Smoothly merge into the neighbouring lane while travelling forward.
            points = []
            for x in range(int(start[0]), 201):
                t = min(1., max(0., (x - start[0]) / 35.))
                y = 5. * (t*t*(3.-2.*t)) if starts == ('adjacent',) else 0.
                slope = 5. * (6.*t - 6.*t*t) / 35. if t < 1. else 0.
                points.append((float(x), y, 0., math.atan(slope)))
            return points

    roads = Roads()
    distance = 10.
    new = detour_module.blocked_quay_detour(roads, original, distance, original.samples[-1],
                                             (-1., 10.), {'truck': original.pose(distance), 'front': blocker},
                                             'truck')
    assert new is not None
    assert not roads._quay_docks
    assert new.pose(distance) == pytest.approx(original.pose(distance))
    fraction = original.progress_at_distance(distance)
    assert new.progress_at_distance(distance) == pytest.approx(fraction)
    assert new.distance_at_progress(fraction) == pytest.approx(distance)
    assert new.pose_at_progress(fraction) == pytest.approx(original.pose(distance))
    swept, _ = _safe_distance(new, distance, new.length - distance, [('front', truck_envelope(blocker))])
    assert swept == pytest.approx(new.length - distance)

    # An occupied adjacent lane cannot be selected either.
    poses = {'truck': original.pose(distance), 'front': blocker, 'other': (75., 5., 0., 0.)}
    assert detour_module.blocked_quay_detour(roads, original, distance, original.samples[-1],
                                            (-1., 10.), poses, 'truck') is None

    # A clear bypass that skips the assigned bridge must also be rejected.
    original.bridge_holds = ()
    original.bridge_x = 100.
    del poses['other']
    assert detour_module.blocked_quay_detour(roads, original, distance, original.samples[-1],
                                            (-1., 10.), poses, 'truck') is None


@pytest.mark.parametrize('distance,blocked,accepted', [
    (10., {'old'}, True), (13., {'old'}, False),
    (10., set(), False), (10., {'old', 'new'}, False),
])
def test_worker_result_rechecks_merge_and_live_queue(monkeypatch, distance, blocked, accepted):
    pytest.importorskip('pxr.Usd')
    from concurrent.futures import Future
    from types import SimpleNamespace
    import waigaoqiao_iecs_edge_jobs as jobs

    future = Future()
    route = SimpleNamespace(name='old')
    candidate = SimpleNamespace(original=route, join=12., name='new')
    scene = SimpleNamespace(pending_detours={'return': future}, detour_retry={'return': (2., None)})
    command = SimpleNamespace(token='return', route=route)
    state = SimpleNamespace(distance=distance)
    monkeypatch.setattr(jobs, 'quay_blocked', lambda leg, *args: leg.name in blocked)
    args = scene, 'AIV14', command, state, None, (740., 762.), {}, 1.
    assert jobs.EdgeJobScene._quay_bypass(*args) is None
    assert scene.pending_detours['return'] is future
    future.set_result(candidate)
    assert jobs.EdgeJobScene._quay_bypass(*args) is (candidate if accepted else None)
    assert not scene.pending_detours


def test_detour_reservation_segments_keep_valid_geometry():
    pytest.importorskip('pxr.Usd')
    from waigaoqiao_iecs_batch import RouteLeg
    from waigaoqiao_iecs_edge_traffic import RoadReservations
    from waigaoqiao_iecs_quay_detour import DetourLeg

    original = RouteLeg([(float(x), 0., 0., 0.) for x in range(301)])
    onward = RouteLeg([(float(x), 0., 0., 0.) for x in range(10, 301)])
    route = DetourLeg(original, 10., onward)
    reservations = RoadReservations(lambda pose: pose[0] >= 250.)
    approach, parking = reservations.return_approach(route)
    assert approach.samples[0] == route.samples[0]
    assert approach.samples[-1] == parking.samples[0]
    assert parking.samples[-1] == route.samples[-1]
    segments = reservations.work_lane_egresses(route)
    assert segments
    for prefix, suffix in segments:
        assert prefix.samples[0] == route.samples[0]
        assert prefix.samples[-1] == suffix.samples[0]
        assert suffix.samples[-1] == route.samples[-1]


def test_surveyed_quay_can_bypass_a_stopped_truck():
    Usd = pytest.importorskip('pxr.Usd')
    from build_waigaoqiao_ground import quay_coordinates
    from waigaoqiao_iecs_edge_jobs import EdgeJobScene
    from waigaoqiao_iecs_quay_detour import blocked_quay_detour
    from waigaoqiao_iecs_edge_traffic import _safe_distance
    from waigaoqiao_iecs_traffic import truck_envelope

    stage = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/waisi.usda'))
    scene = EdgeJobScene(stage)
    try:
        list(scene.prepare())
        found = False
        for stations in scene.quay_lanes.stops_by_crane.values():
            for station in stations.values():
                source = scene.stops[station]
                carriageway = scene.roads._quay_docks[source]
                target = scene.stops['AIV01']
                try:
                    route = scene.prepare_leg(station, 'AIV01')
                except ValueError:
                    continue
                blocker = route.pose(65.)
                if not carriageway[0] <= quay_coordinates(blocker[:2])[1] <= carriageway[1]:
                    continue
                poses = {'AIV01': source, 'blocker': blocker}
                candidate = blocked_quay_detour(scene.roads, route, 0., target, carriageway, poses, 'AIV01')
                if candidate is None:
                    continue
                cleared, _ = _safe_distance(candidate, 0., min(85., candidate.length),
                                            [('blocker', truck_envelope(blocker))])
                assert cleared == pytest.approx(min(85., candidate.length))
                assert candidate.samples[0] == source and candidate.samples[-1] == target
                found = True
                break
            if found:
                break
        assert found, 'No surveyed quay departure could bypass a stopped vehicle'
    finally:
        scene.close()
