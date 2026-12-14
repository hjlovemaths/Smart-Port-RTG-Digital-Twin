"""The 76-device session displays outside trucks at the real gate before RTG work."""
from copy import deepcopy
from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / name) for name in ('services', 'omniverse/scripts', 'blender',
                 'omniverse/extensions/smartport.agent_panel')]


def test_outside_truck_routes_and_box_custody_on_surveyed_pavement():
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import Gf, UsdGeom
    from iecs_edge_order_plan import default_manifest, plan, registered_names
    from waigaoqiao_iecs_edge_jobs import EdgeJobScene
    from waigaoqiao_iecs_routes import TWELVE_LANE_ENTRY, east_north
    import math
    from waigaoqiao_iecs import shapefile_features

    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    scene = EdgeJobScene(stage)
    try:
        for _ in scene.prepare():
            pass
        assert scene.stops['gate_in'] != scene.roads.gate_in
        assert scene.stops['gate_out'] != scene.roads.gate_out
        assert 160 < scene.stops['gate_in'][0] < 185 and -850 < scene.stops['gate_in'][1] < -800
        lanes = [attrs for attrs, _ in shapefile_features(ROOT/'doc/map/iecs/lane_vector.shp')]
        entry = next(row for row in lanes if row['lvid'] == TWELVE_LANE_ENTRY)
        assert entry['rvid'] == '1000000889111592032'
        assert sum(row['rvid'] == entry['rvid'] and row['direction'] == '1' for row in lanes) == 12
        aiv = {key: scene.trucks.deck(key) for key in scene.paths if key.startswith('AIV')}
        orders = [plan(job, registered_names()) for job in default_manifest()
                  if job.get('external_vehicle')]
        batch = {'orders': orders}
        durations = dict(scene.prepare_external_routes(batch))
        for order in orders:
            key = order['external_vehicle']
            legs = scene.external_routes[order['id']]
            assert legs['entry'].samples[0] == scene.stops['gate_in']
            assert legs['entry'].samples[-1] == legs['exit'].samples[0] == scene.stops[order['rtg']]
            assert legs['exit'].samples[-1] == scene.stops['gate_out']
            for leg, route in legs.items():
                assert durations[order['id']][leg] > 0 and route.length > 100
                assert all(scene.roads.pavement.height(*pose[:2]) is not None for pose in route.samples)
                # Check the travelled poses, including routes that pass other yards.
                # Midpoints of the parallel service strips must stay unoccupied.
                if key == 'EXT-001':
                    forbidden = [east_north(lane.points[len(lane.points)//2]) if len(lane.points) > 2
                                 else east_north(tuple((a+b)/2 for a,b in zip(*lane.points)))
                                 for lane_id, lane in scene.roads.lanes.items()
                                 if lane.turn == '1' and lane.road in scene.work_roads and lane.length > 100.
                                 and lane_id not in scene.yard_lanes[order['rtg']]]
                    assert forbidden and all(math.dist(pose[:2], point) > 1.5
                                             for point in forbidden for pose in route.samples)
            state = {'job_batch': deepcopy(batch), 'devices': [], 'gate_motions': {
                order['id']: {'leg': 'entry', 'progress': 0., 'done': False}}}
            assert scene.apply_jobs(state) == 1
            assert key not in scene.paths
            truck = scene.trucks.vehicles[key]['prim']
            image = UsdGeom.Imageable(truck)
            assert truck.GetAttribute('vehicle:type').Get() == 'external_truck'
            assert image.ComputeVisibility() == UsdGeom.Tokens.inherited
            assert tuple(scene.trucks.deck(key))[:2] == pytest.approx(scene.stops['gate_in'][:2])
            if order['flow'] == 'gate_in':
                assert scene.boxes[key].ComputeVisibility() == UsdGeom.Tokens.inherited
            else:
                assert key not in scene.boxes
            state['gate_motions'][order['id']].update(progress=1., done=True)
            scene.apply_jobs(state)
            assert tuple(scene.trucks.deck(key))[:2] == pytest.approx(scene.stops[order['rtg']][:2])

            # Refresh the same order with the RTG's completed handoff.
            order['location'] = key if order['flow'] == 'gate_out' else order['target']
            state['job_batch'] = deepcopy(batch)
            state['gate_motions'][order['id']].update(leg='exit', progress=.5, done=False)
            scene.apply_jobs(state)
            assert (scene.trucks.deck(key) - Gf.Vec3d(*scene.stops[order['rtg']][:3])).GetLength() > 10
            expected = 'inherited' if order['flow'] == 'gate_out' else 'invisible'
            assert scene.boxes[key].ComputeVisibility() == expected
            state['gate_motions'][order['id']].update(progress=1., done=True)
            scene.apply_jobs(state)
            assert image.ComputeVisibility() == UsdGeom.Tokens.invisible
            assert scene.boxes[key].ComputeVisibility() == UsdGeom.Tokens.invisible
        assert all(scene.trucks.deck(key) == pose for key, pose in aiv.items())
    finally:
        scene.close()
