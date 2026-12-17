"""The IECS overlay reports live commands without advancing traffic or writing USD."""
import json
from math import hypot
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

pytest.importorskip('pxr.Usd')
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / path) for path in ('services', 'omniverse/scripts', 'blender',
                                             'omniverse/extensions/smartport.agent_panel')]
from waigaoqiao_iecs_batch import RouteLeg
from waigaoqiao_iecs_edge_traffic import EdgeRoadTraffic, RoadProgress
from waigaoqiao_iecs_quay_detour import DetourLeg
from waisi_aiv_inspector import AivInspector, LAYERS


def _fixture():
    truck = dict(floor=(0., 0., 2.076), heading=0., deck_height=2.076)
    traffic = EdgeRoadTraffic(reserve_legs=True)
    traffic.progress['AIV01'] = RoadProgress(('AIV', 'move'))
    roads = SimpleNamespace(lanes={}, _lane_cells={}, clearance=None)
    leg = RouteLeg([(float(x), 0., 0., 0.) for x in range(101)])
    step = dict(device='AIV01', operation='approach', command_id='move', target_device='STS01', status='sent')
    job = dict(id='IECS-01', vehicle='AIV01', status='running', source_device='STS01', target_device='RTG01',
               source='017944', target='2A4711', steps=[step])
    vehicle = dict(id='AIV01', machType='AIV', role='AIV', online=True, orderId='IECS-01', runId='wave',
                   commandId='move', operation='approach', duration_s=leg.travel_time,
                   source='PARK-AIV01', target='017944', targetDevice='STS01')
    state = dict(elapsed_s=0., status='running', job_batch=dict(orders=[job], run_id='wave'),
                 devices=[vehicle, dict(id='AIV02', role='AIV', machType='ITK', online=True)])
    scene = SimpleNamespace(trucks=SimpleNamespace(vehicles={'AIV01':truck, 'AIV02':dict(truck, floor=(40.,0.,2.076))}),
                            scale_profiles={'AIV01':dict(display_name='AIV001', vehicle_type='aiv'),
                                            'AIV02':dict(display_name='ITT002', vehicle_type='internal_truck')},
                            roads=roads, truck_commands={'AIV01':(('wave','move'),'AIV01','STS01')},
                            traffic=traffic, traffic_wait={}, loads={}, parking_test=lambda _: False,
                            legs={('AIV01','STS01'):leg}, stage_assignments={}, order_station=lambda _, k:k,
                            return_options={}, truck_detours={})
    return scene, state, traffic.progress['AIV01'], leg


def test_wait_clock_tracks_one_continuous_hold_not_idle_or_elapsed_wall_time():
    scene, state, progress, leg = _fixture()
    inspector = AivInspector()
    job, = state['job_batch']['orders']
    def tick(t, status='running'):
        state.update(elapsed_s=t, status=status)
        inspector.update(scene, state)
        data = inspector.snapshot()
        row, = data['vehicles']
        assert not any(data['layers'].values())
        return row

    state['job_batch']['orders'] = []
    assert tick(10)['status'] == '待派单'
    assert not tick(120)['waiting']
    state['job_batch']['orders'] = [job]
    scene.traffic_wait['AIV01'] = '等待道路区段放行（AIV02）'
    assert tick(121)['wait_s'] == 0.
    assert tick(124)['wait_reason'] == '等待道路区段放行（ITT002）'
    assert tick(124, 'paused')['wait_s'] == 3.
    scene.traffic_wait['AIV01'] = '交叉口或并道让行'
    assert tick(126)['wait_s'] == 5.
    progress.admitted, progress.distance, progress.fraction = True, 8., leg.progress_at_distance(8.)
    scene.traffic_wait.clear()
    active = tick(128)
    assert not active['waiting'] and active['wait_s'] == 0.
    assert active['speed_kmh'] == 14.4 and active['remaining_m'] == 92.
    assert active['eta_s'] == round(leg.travel_time*(1-progress.fraction), 1)
    assert active['permission'] == '已授权' and active['can_replan']
    assert active['source'] == 'AIV001 车位' and active['target'] == 'STS01 · 017944'
    progress.distance, progress.fraction = leg.length, 1.
    tick(154)
    assert tick(155)['status'] == '等待交接'
    assert tick(161)['wait_s'] == 6.
    job['status'] = 'completed'
    assert not tick(162)['waiting']


def test_claim_limits_blockers_and_predicted_footprints_use_current_traffic():
    scene, state, progress, leg = _fixture()
    inspector = AivInspector()
    scene.traffic_wait['AIV01'] = '等待交接车道放行（AIV02）'
    inspector.update(scene, state)
    data = inspector.snapshot('AIV01')
    json.dumps(data, allow_nan=False)
    assert set(data['layers']) == set(LAYERS)
    assert not data['layers']['granted']
    assert data['layers']['pending'][0][-1] == (100., 0., 0.)
    polygon, = data['layers']['conflict']
    assert len(polygon) == 5 and polygon[0] == polygon[-1]
    assert sum(p[0] for p in polygon[:-1])/4 == 40.
    progress.admitted = True
    scene.traffic_wait.clear()
    progress.egress = RouteLeg(leg.samples[:21]), RouteLeg(leg.samples[20:])
    state['elapsed_s'] = 1.
    inspector.update(scene, state)
    data = inspector.snapshot('AIV01', ['granted', 'pending', 'prediction'])
    granted, pending = (data['layers'][layer][0] for layer in ('granted','pending'))
    assert granted[-1] == pending[0] == (20.,0.,0.)
    assert data['vehicles'][0]['permission'] == '部分授权'
    assert data['layers'].keys() == {'granted','pending','prediction'}
    assert len(data['layers']['prediction']) == 3
    for t, box in enumerate(data['layers']['prediction'], 1):
        assert box[0] == box[-1]
        assert sum(p[0] for p in box[:4])/4 == pytest.approx(leg.distance_at_progress(t/leg.travel_time))
    assert inspector.snapshot('AIV01', [])['layers'] == {}
    assert progress.distance == 0. and progress.fraction == 0.


def test_detour_counts_once_and_stale_commands_do_not_leak_into_a_new_wave():
    scene, state, progress, leg = _fixture()
    inspector = AivInspector()
    detour = DetourLeg(leg, 10., RouteLeg([leg.pose(10.), (50., 8., 0., 0.), leg.pose(100.)]))
    scene.truck_detours['wave', 'move'] = detour
    progress.distance = detour.join
    progress.fraction = detour.join_progress
    inspector.update(scene, state)
    state['elapsed_s'] += 1.
    inspector.update(scene, state)
    data = inspector.snapshot('AIV01')
    assert data['vehicles'][0]['replans'] == 1
    assert data['layers']['detour'][0] == [p[:3] for p in detour.onward.samples]
    assert all(y == 0. for x, y, z in data['layers']['plan'][0])
    order = state['job_batch']['orders'][0]
    state['job_batch']['run_id'] = 'next'
    order.update(id='IECS-02', status='queued', wait_reason='等待设备')
    inspector.update(scene, state)
    next_wave = inspector.snapshot('AIV01')
    assert not next_wave['layers']['detour'] and not next_wave['layers']['granted']
    assert next_wave['vehicles'][0]['replans'] == 0
    assert next_wave['vehicles'][0]['wait_s'] == 0.


def test_operator_replanning_is_counted_once_and_uses_its_revised_duration():
    scene, state, progress, leg = _fixture()
    inspector = AivInspector()
    scene.batch = state['job_batch']
    scene._aiv_replans = {'AIV01':SimpleNamespace(run='wave', pending=True, count=0, message='计算中')}
    inspector.update(scene, state)
    row, = inspector.snapshot()['vehicles']
    assert row['replan_pending'] and not row['can_replan']
    scene._aiv_replans['AIV01'] = SimpleNamespace(run='wave', pending=False, count=1, message='已换路')
    detour = DetourLeg(leg, 10., RouteLeg([leg.pose(10.), (50., 8., 0., 0.), leg.pose(100.)]))
    detour.manual = True
    detour.replan_duration = 2*leg.travel_time
    scene.truck_detours['wave', 'move'] = detour
    progress.distance = detour.join
    progress.fraction = detour.join_progress
    inspector.update(scene, state)
    row, = inspector.snapshot()['vehicles']
    assert row['replans'] == 1 and row['replan_message'] == '已换路'
    assert row['eta_s'] == round((1-progress.fraction)*detour.replan_duration, 1)


def test_surveyed_parking_lane_and_next_lane_from_the_real_stage():
    from pxr import Usd
    from waigaoqiao_iecs_routes import PARKING_EXIT_INNER, SurveyRoads
    from waisi_aiv_parking import in_parking, parking_homes
    scene, state, progress, _ = _fixture()
    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    roads = SurveyRoads(stage, sample_m=2., avoid_fixtures=True)
    _, origin = parking_homes(roads)[0]
    destination = roads.protocol_quay_staging_stops()['QSTAGE-01']
    leg = RouteLeg(roads.route(origin, destination))
    scene.roads, scene.stops, scene.parking_test = roads, {'AIV01':origin}, in_parking
    scene.legs['AIV01','STS01'] = leg
    truck = scene.trucks.vehicles['AIV01']
    truck.update(floor=(*origin[:2], origin[2]+truck['deck_height']), heading=origin[3])
    inspector = AivInspector()
    inspector.update(scene, state)
    data = inspector.snapshot('AIV01')
    assert data['vehicles'][0]['lane'] == '停车位'
    assert data['vehicles'][0]['next_lane'] == PARKING_EXIT_INNER
    assert data['layers']['topology']
    assert data['layers']['plan'][0][-1] == destination[:3]
    progress.distance = leg.length/2
    progress.fraction = leg.progress_at_distance(progress.distance)
    x, y, z, yaw = leg.pose(progress.distance)
    truck.update(floor=(x, y, z+truck['deck_height']), heading=yaw)
    inspector.update(scene, state)
    row = inspector.snapshot('AIV01')['vehicles'][0]
    assert row['lane'] in roads.lanes and row['next_lane'] in roads.lanes
    assert row['lane'] != row['next_lane']
    assert hypot(row['xyz'][0]-x, row['xyz'][1]-y) < .001
