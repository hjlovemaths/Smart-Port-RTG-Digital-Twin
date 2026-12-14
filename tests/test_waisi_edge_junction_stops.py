"""Staging stops for early truck departure are clear of the normal routes."""

from itertools import product
from concurrent.futures import ThreadPoolExecutor
import math
from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / name) for name in ('blender', 'omniverse/scripts',
                 'omniverse/extensions/smartport.agent_panel')]


def test_quay_junction_staging_pockets_leave_the_main_road_clear():
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import UsdGeom
    from build_waigaoqiao_ground import east_north, quay_coordinates
    from smartport.agent_panel import imported_sts
    from waigaoqiao_iecs_batch import RouteLeg
    from waigaoqiao_iecs_routes import SurveyRoads
    from waigaoqiao_iecs_vehicles import quay_heading

    stage = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/waisi.usda'))
    capture = SurveyRoads.capture_inputs(stage)
    try:
        while True:
            next(capture)
    except StopIteration as ready:
        sources = ready.value
    with ThreadPoolExecutor(max_workers=1) as worker:
        roads = worker.submit(SurveyRoads, None, sample_m=2., avoid_fixtures=True, sources=sources).result()
    stops = roads.protocol_quay_staging_stops()
    assert set(stops) == {'QSTAGE-01', 'QSTAGE-02', 'QSTAGE-03'}
    assert all(math.dist(first[:2], second[:2]) > 100.
               for first, second in product(stops.values(), repeat=2) if first != second)
    homes = [pose for _, pose in roads.workbench_parking_homes(30)]
    cache = UsdGeom.XformCache()
    yaw = quay_heading(stage)
    docks = []
    markings = stage.GetPrimAtPath('/World/QuayLaneMarkings')
    centers = markings.GetAttribute('smartPort:laneCenters').Get()
    edges = markings.GetAttribute('smartPort:laneEdges').Get()
    # At the far eastern berth the mapped inbound turn serves the waterside
    # group. The reverse-use survey records cannot be used to enter lanes 5/6.
    for name, lanes in (('STS_01', (1, 5)), ('STS_08', (1, 5)), ('STS_16', (1, 2))):
        crane = imported_sts.cad_crane(stage, name)
        x, y, _ = cache.GetLocalToWorldTransform(crane).ExtractTranslation()
        along = quay_coordinates((x, y))[0]
        for lane in lanes:
            carriageway = tuple(edges[2:] if lane <= 3 else edges[:2])
            x, y = east_north((along, centers[lane - 1]))
            dock = (x, y, roads.pavement.height(x, y), yaw)
            roads.register_quay_dock(dock, carriageway)
            docks.append(dock)
    for stop in stops.values():
        neighbors = [other for other in stops.values() if other != stop]
        assert not roads.clearance.first_obstacle(stop[0], stop[1], stop[3])
        for home in homes[::10]:
            leg = RouteLeg(roads.route(home, stop))
            assert not any(leg.blocks(neighbor) for neighbor in neighbors)
            assert leg.pose(leg.length) == stop
        for dock in docks:
            leg = RouteLeg(roads.route(stop, dock))
            assert not any(leg.blocks(neighbor) for neighbor in neighbors)
    for home, dock in product(homes[::10], docks):
        leg = RouteLeg(roads.route(home, dock))
        assert not any(leg.blocks(pocket) for pocket in stops.values())
