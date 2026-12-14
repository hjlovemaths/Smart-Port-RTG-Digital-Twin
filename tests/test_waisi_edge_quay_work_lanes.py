"""The 76-device exercise aligns the actual crane and truck in its assigned lane."""

from collections import Counter
from pathlib import Path
import math
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / folder) for folder in ('services', 'omniverse/scripts', 'blender',
                                              'omniverse/extensions/smartport.agent_panel')]


def test_default_quay_jobs_use_measured_reachable_lanes_and_keep_through_lanes_clear():
    Usd = pytest.importorskip('pxr.Usd')
    from build_waigaoqiao_ground import QUAY_ANGLE, quay_coordinates
    from iecs_edge_order_plan import default_manifest, plan, registered_names, task_packet
    from waigaoqiao_iecs_edge_jobs import EdgeJobScene
    from waigaoqiao_iecs_quay_work_lanes import THROUGH_LANES, WORK_LANES
    from waigaoqiao_iecs_routes import QUAY_MARKINGS

    stage = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/waisi.usda'))
    scene = EdgeJobScene(stage)
    try:
        for _ in scene.prepare():
            pass
        orders = [plan(job, registered_names()) for job in default_manifest() if 'qc' in job]
        for order in orders:
            for index, step in enumerate(order['steps']):
                step['command_id'] = f"{order['id']}-{index}"
        for _ in scene.quay_lanes.assign({'orders':orders}, {}):
            pass
        timings = {}
        for _ in scene.quay_handoffs.prepare({'orders':orders}, timings):
            pass
        counts = Counter(scene.quay_lanes.numbers().values())
        assert sum(counts.values()) == 16
        assert set(counts) == set(WORK_LANES) and not set(counts).intersection(THROUGH_LANES)
        centers = stage.GetPrimAtPath(QUAY_MARKINGS).GetAttribute('smartPort:laneCenters').Get()
        spans = stage.GetPrimAtPath(QUAY_MARKINGS).GetAttribute('smartPort:paintedSpans').Get()
        edges = stage.GetPrimAtPath(QUAY_MARKINGS).GetAttribute('smartPort:laneEdges').Get()
        for leg in scene.legs.values():
            samples = getattr(leg, 'samples', ())
            track = [quay_coordinates(pose[:2]) for pose in samples]
            for (x, y), (next_x, next_y) in zip(track, track[1:]):
                if edges[0] <= y <= edges[-1] and any(lo <= x <= hi for lo, hi in spans):
                    # A truck entering across a junction may travel across the quay.
                    # Its longitudinal motion on the marked road must be westbound.
                    assert next_x - x <= abs(next_y - y) + 1e-6
        from waigaoqiao_iecs_traffic import BODY_HALF_LENGTH
        for order in orders:
            lane = scene.quay_lanes.numbers()[order['id']]
            step = next(item for item in order['steps'] if item['device'] == order['qc'])
            job_plan = scene.quay_handoffs.plans[step['command_id']]
            x, y, _, heading = job_plan['dock']
            assert quay_coordinates((x, y))[1] == pytest.approx(centers[lane-1], abs=1e-7)
            station = quay_coordinates((x, y))[0]
            assert any(lo + BODY_HALF_LENGTH + 2. <= station <= hi - BODY_HALF_LENGTH - 2.
                       for lo, hi in spans)
            assert math.cos(heading - QUAY_ANGLE) < -.99
            crane = scene.cranes[order['qc']][0]
            for index, endpoint in ((4,'source'),(9,'target')):
                crane.set_axes(*job_plan['poses'][index])
                crane.spreader.apply(0.,20)
                scene.quay_handoffs._verify_contact(crane, job_plan[endpoint], heading)
            packet = task_packet(dict(order,quay_lane=lane),step,1,'test',step['command_id'],49000)
            assert packet['taskList'][0]['soaWorklane'] == str(lane)
            approach = next(item for item in order['steps'] if item['operation'] == 'approach')
            row = task_packet(dict(order, quay_lane=lane), approach, 1, 'test',
                              approach['command_id'], 49000)['taskList'][0]
            assert row['qcWorkLaneNo'] == lane and row['curWorkPosition'] == 1
            assert row['parkingDir'] == 'L'
    finally:
        scene.close()
