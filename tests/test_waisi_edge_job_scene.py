"""A real loopback IECS order drives the Kit scene and its temporary cargo."""
from pathlib import Path
import sys
import time
import math

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / name) for name in ('services', 'omniverse/scripts', 'blender',
                 'omniverse/extensions/smartport.agent_panel')]


def test_departure_warm_up_tracks_resource_availability_without_mutating_the_plan():
    pytest.importorskip('pxr.Usd')
    from waigaoqiao_iecs_edge_jobs import _first_departures

    def order(vehicle, crane):
        return dict(vehicle=vehicle, steps=[dict(operation='stage', command_id=vehicle),
                    dict(operation='pick', device=crane, source=vehicle)])

    orders = [order('a', 'STS1'), order('b', 'STS1'), order('c', 'STS1'), order('d', 'STS2')]
    slots = dict(a='bay', b='bay', c='bay')
    assert list(_first_departures(orders, slots)) == [(orders[0], None), (orders[1], 'bay'), (orders[3], None)]
    assert len(list(_first_departures(orders, slots, limit=2))) == 2
    assert all('stage_departure' not in job for job in orders)


def test_cancel_during_route_preparation_never_installs_the_partial_plan(monkeypatch):
    pytest.importorskip('pxr.Usd')
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from types import SimpleNamespace
    import waigaoqiao_iecs_edge_jobs as jobs

    started, release, continued = Event(), Event(), Event()

    class PendingPlan:
        def __init__(self, scene):
            pass

        def prepare_roads(self, batch, timings, gates):
            started.set()
            assert release.wait(3.)
            yield
            continued.set()

    monkeypatch.setattr(jobs, 'EdgeRoadLayout', PendingPlan)
    scene = SimpleNamespace(bind_external_trucks=lambda batch: None, legs={'current': 'old'},
                            yard_handoffs=SimpleNamespace(prepare=lambda batch, timings: iter(())))
    with ThreadPoolExecutor(max_workers=1) as worker:
        work = jobs.EdgeJobScene.prepare_layout(scene, {'orders': []}, {}, {}, executor=worker)
        try:
            next(work)
            assert started.wait(3.)
            work.close()
        finally:
            release.set()
    assert scene.legs == {'current': 'old'}
    assert not continued.is_set()


def test_first_registration_stops_preview_and_keeps_completed_legs():
    pytest.importorskip('pxr.Usd')
    from contextlib import closing
    from threading import Event
    from types import SimpleNamespace
    from iecs_yard_devices import HOST, YardDeviceFleet
    from waigaoqiao_iecs_edge_jobs import EdgeRoadLayout

    with closing(YardDeviceFleet(0, 0)) as fleet:
        def prepare(batch, timings, gates):
            scene.legs['finished'] = 1
            fleet.job_update('/jobs/register', dict(run_id='early', callbackHost=HOST, callbackPort=58473))
            yield
            pytest.fail('continued speculative routing after registration')
        scene = SimpleNamespace(stops={}, bay_stops={}, roads=None, legs={}, prepare_roads=prepare)
        preview = EdgeRoadLayout.warm_default(scene, Event(), fleet.first_batch_registered)
        assert preview.legs == {'finished': 1}
        preview.legs.clear()
        EdgeRoadLayout.warm_default(scene, Event(), fleet.first_batch_registered)
        assert not preview.legs


def test_complete_manifest_routes_and_acknowledged_cargo_on_the_surveyed_stage():
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import UsdGeom
    from iecs_edge_order_plan import default_manifest, plan, registered_names
    from waigaoqiao_iecs_edge_jobs import EdgeJobScene

    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    original = stage.GetRootLayer().ExportToString()
    scene = EdgeJobScene(stage)
    try:
        for _ in scene.prepare():
            pass
        orders = [plan(job, registered_names()) for job in default_manifest()]
        batch = {'orders':orders}
        scene.index_orders(batch)
        assert len(scene.paths) == 76 and not scene.loads
        legs = 0
        for order in orders:
            for step in order['steps']:
                if step['device'].startswith('AIV'):
                    sample = dict(id=step['device'],orderId=order['id'],runId='local-test',role='AIV',
                                  operation=step['operation'],source=step['source'],target=step['target'],
                                  sourceDevice=step['source_device'],targetDevice=step['target_device'],
                                  commandId=order['id']+step['operation'],online=True,status='running',progress=.5)
                    if not legs:
                        first = sample
                    if step['operation'] == 'approach':
                        floor, start_yaw = scene.truck_pose(sample, 0.)
                        x, y, ground, yaw = scene.stops[step['device']]
                        assert tuple(floor) == pytest.approx((x,y,ground+scene.trucks.deck_height), abs=1e-6)
                        assert start_yaw == pytest.approx(yaw)
                    point, yaw = scene.truck_pose(sample, .5)
                    assert scene.roads.pavement.height(*point[:2]) is not None
                    leg = scene.legs[(step['source_device'], step['target_device'])]
                    assert leg.travel_time >= leg.length / 8.
                    assert leg.pose_at_progress(0.) == leg.samples[0]
                    assert leg.pose_at_progress(1.) == leg.samples[-1]
                    for tick in range(20):
                        position = tick / 20
                        assert leg.progress_at_distance(leg.distance_at_progress(position)) == pytest.approx(position, abs=1e-8)
                        a = leg.pose_at_progress(position)
                        b = leg.pose_at_progress((tick + 1) / 20)
                        assert math.dist(a[:2], b[:2]) <= 8. * leg.travel_time / 20 + 1e-6
                    legs += 1
        assert legs == 90
        scene.truck_commands.clear()
        order = orders[0]
        scene.apply_jobs(dict(job_batch=batch, devices=[first]))
        assert not scene.boxes
        order['location'] = order['vehicle']
        transport = next(step for step in order['steps'] if step['operation']=='transport')
        row = dict(first, operation='transport',source=transport['source'],target=transport['target'],
                   sourceDevice=transport['source_device'],targetDevice=transport['target_device'],
                   commandId='transport',progress=.1)
        scene.apply_jobs(dict(job_batch={'orders':orders},devices=[row]))
        cargo = scene.boxes[row['id']]
        def box_bounds():
            cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(),['default','render'])
            return cache.ComputeWorldBound(cargo.GetPrim()).ComputeAlignedRange()
        first_bounds = box_bounds()
        assert cargo.ComputeVisibility() == UsdGeom.Tokens.inherited
        assert cargo.GetPrim().GetAttribute('iecs:container').Get() == order['container']
        assert first_bounds.GetMin()[2] == pytest.approx(scene.trucks.deck(row['id'])[2], abs=.03)
        assert first_bounds.GetSize()[2] == pytest.approx(2.591, abs=.03)
        assert scene.apply_jobs(dict(job_batch=scene.batch,devices=[row])) == 0
        scene.apply_jobs(dict(job_batch=scene.batch,devices=[dict(row,progress=.9)]))
        assert (first_bounds.GetMidpoint()-box_bounds().GetMidpoint()).GetLength() > 20.
        assert not scene.scene_faults
        order['location'] = order['target']
        scene.apply_jobs(dict(job_batch={'orders':orders}, devices=[]))
        assert cargo.ComputeVisibility() == UsdGeom.Tokens.invisible
        gate_order = next(item for item in orders if item['flow'] == 'gate_in')
        rtg = gate_order['rtg']
        initial_trucks = {key: scene.trucks.deck(key) for key in scene.trucks.vehicles}
        gate_step = gate_order['steps'][0]
        gate_step['command_id'] = 'gate-place'
        durations = {}
        list(scene.yard_handoffs.prepare({'run_id':'gate-test', 'orders':[gate_order]}, durations))
        dock_x, dock_y, dock_z, dock_yaw = scene.stops[scene.order_station(gate_order['id'], rtg)]
        ext = gate_order['external_vehicle']
        scene.trucks.spawn(ext, (dock_x, dock_y, dock_z + scene.trucks.deck_height), dock_yaw)
        scene.show_load(ext, gate_order['container'])
        first_instance = int(stage.GetPrimAtPath(scene.paths[rtg]).GetAttribute('iecs:firstInstance').Get())
        lift = scene.yard_instances.inst.GetPositionsAttr()
        before = lift.Get()[first_instance+2]
        gate_feedback = dict(id=rtg,role='RTG',status='running',runId='local-test',commandId='gate-place',
                             operation='place',progress=0.,requested_progress=.17,
                             duration_s=durations['gate-place'],online=True)
        assert scene.apply_jobs(dict(job_batch=scene.batch,devices=[gate_feedback])) == 1
        for _ in range(10):
            scene.apply_jobs(dict(job_batch=scene.batch,devices=[gate_feedback]))
        assert scene.apply_jobs(dict(job_batch=scene.batch,devices=[gate_feedback])) == 0
        assert (lift.Get()[first_instance+2] - before).GetLength() > .5
        assert all(scene.trucks.deck(key)==value for key,value in initial_trucks.items())
        assert set(scene.boxes) == {'AIV01', ext}
    finally:
        scene.close()
    assert stage.GetRootLayer().ExportToString() == original


def test_workbench_dispatch_prepositions_empty_spreaders_before_handoff(monkeypatch, tmp_path):
    pytest.importorskip('pxr.Usd')
    from pxr import Usd
    import iecs_edge_orders
    from iecs_edge_order_plan import default_manifest
    from iecs_yard_devices import YardDeviceFleet
    from waigaoqiao_iecs_edge_jobs import SurveyEdgeJobRuntime
    from webrtc_device_store import DeviceStore

    # Exercise the web action using one registered AIV on a surveyed ship-to-yard job.
    job = dict(default_manifest()[0], vehicle='AIV21')
    monkeypatch.setattr(iecs_edge_orders, 'mixed_manifest', lambda registry: [job])
    reports = []
    monkeypatch.setattr(iecs_edge_orders, 'write_report', reports.append)
    fleet = YardDeviceFleet(port=0, first_device_port=0)
    runtime = SurveyEdgeJobRuntime(Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda')), subscribe=False,
                                   fleet=fleet, registry_store=DeviceStore(tmp_path/'devices.sqlite'))
    try:
        runtime.process({'action':'speed', 'value':20})
        runtime.dispatch_jobs()
        with pytest.raises(ValueError, match='重复派单'):
            runtime.dispatch_jobs()
        observed = set()
        deadline = time.monotonic() + 135.
        while runtime.local_dispatch and time.monotonic() < deadline:
            runtime.advance(.03)
            scene = runtime.scene
            for key, prep in scene.preparing_cranes.items():
                observed.add(key)
                if key == job['qc']:
                    assert not scene.loads and not scene.quay_handoffs.active
                if key == job['rtg']:
                    assert not scene.yard_handoffs.active and not scene.cleared_trucks
            assert not scene.scene_faults
            time.sleep(.025)
        assert observed == {job['qc'], job['rtg']}
        assert len(reports) == 1 and reports[0]['completed'] == 1
        assert len(reports[0]['prepositioned_s']) == 2
        assert min(reports[0]['prepositioned_s'].values()) > 0.
        assert reports[0]['orders'][0]['carrier_type'] == 'AIV'
        assert not fleet.owner and not runtime.scene.loads
    finally:
        runtime.close()


def test_real_feedback_controls_truck_cranes_and_carried_container(monkeypatch):
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import Gf, UsdGeom
    from iecs_edge_order_plan import default_manifest
    from iecs_edge_orders import OrderDispatcher
    from iecs_yard_devices import YardDevice, YardDeviceFleet
    from build_waigaoqiao_ground import ORIGIN
    from waigaoqiao_iecs import LocalENU
    from waigaoqiao_iecs_edge_jobs import SurveyEdgeJobRuntime

    issued = {}
    decode = YardDevice._decode
    def capture(device, packet):
        command = decode(device, packet)
        if packet.get('pid') == 412:
            issued[command[0]['operation']] = packet['taskList'][0]
        return command
    monkeypatch.setattr(YardDevice, '_decode', capture)
    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    layers = list(stage.GetSessionLayer().subLayerPaths)
    original = stage.GetRootLayer().ExportToString()
    fleet = YardDeviceFleet(port=0, first_device_port=0)
    runtime = SurveyEdgeJobRuntime(stage, subscribe=False, fleet=fleet)
    scene = runtime.scene
    dispatcher = None
    try:
        ext = runtime.external.snapshot()
        assert (ext['mode'], ext['status'], ext['fleet_76']['online']) == ('edge_protocol_fleet', 'waiting', 76)
        assert ext['fleet_76']['moving'] == 0 and not scene.last and not scene.boxes
        waiting = scene.trucks.deck('AIV02')
        home = scene.trucks.deck('AIV01')
        job = default_manifest()[0]
        gate = next(item for item in default_manifest() if item['flow'] == 'gate_in')
        dispatcher = OrderDispatcher(fleet.snapshot()['devices'], [job, gate], gateway_port=fleet.port)
        dispatcher.start()
        observed, loaded, custody = set(), [], False
        runtime.process({'action':'speed', 'value':20})
        deadline = time.monotonic() + 125.
        while time.monotonic() < deadline:
            runtime.advance(.03)
            state = runtime.external.snapshot()
            if state['status'] == 'failed':
                pytest.fail(str(state['job_batch']))
            observed.update(scene.last)
            observed.update(scene.quay_handoffs.axes)
            observed.update(scene.yard_handoffs.current)
            cargo = scene.boxes.get('AIV01')
            if cargo and cargo.ComputeVisibility() == UsdGeom.Tokens.inherited:
                custody = True
                assert cargo.GetPrim().GetAttribute('iecs:container').Get() == job['container']
                bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default','render']).ComputeWorldBound(cargo.GetPrim()).ComputeAlignedRange()
                assert bounds.GetMin()[2] == pytest.approx(scene.trucks.deck('AIV01')[2], abs=.03)
                loaded.append(Gf.Vec3d(bounds.GetMidpoint()))
            if state['status'] == 'completed':
                break
            time.sleep(.04)
        assert runtime.external.snapshot()['job_batch']['completed'] == 2
        assert {job['qc'],job['rtg'],job['vehicle'],gate['rtg']} <= observed
        assert scene.trucks.deck('AIV02') == waiting and 'AIV02' not in observed
        assert custody and max((pos-loaded[0]).GetLength() for pos in loaded) > 10.
        assert scene.boxes['AIV01'].ComputeVisibility() == UsdGeom.Tokens.invisible
        assert not scene.loads and not scene.scene_faults
        assert (scene.trucks.deck('AIV01') - home).GetLength() < .01
        completed = {order['id']: order for order in runtime.external.snapshot()['job_batch']['orders']}
        # All three 3M/3N turn connectors must lead to this truck's own bay.
        from waigaoqiao_iecs_routes import PARKING_RETURN_LANES, _parking_local
        returned = completed[job['id']]['steps'][-1]
        token = returned['command_id']
        variants = scene.return_options[token]
        assert variants.keys() == PARKING_RETURN_LANES.keys()
        assert returned['return_lane'] == 'direct'
        assert issued['return']['roadPlanning'] == scene.navigation[token]['direct']
        for name, leg in variants.items():
            assert scene.roads.uses_return_lane(leg.samples, PARKING_RETURN_LANES[name])
            assert leg.samples[0] == variants['direct'].samples[0]
            assert leg.samples[-1] == scene.stops['AIV01']
            assert scene.return_timings[token][name] == leg.travel_time
            sample = min((_parking_local(p) for p in leg.samples), key=lambda p: abs(p[0] + 145.))
            assert sample[1] == pytest.approx({'direct': -73.4, 'middle': -77., 'outer': -80.7}[name], abs=.25)
        assert all(s['command_id'] in scene.cleared_trucks for o in completed.values()
                   for s in o['steps'] if s['operation'] == 'place')
        quay_stop = scene.order_station(job['id'], job['qc'])
        yard_stop = scene.order_station(job['id'], job['rtg'])
        assert completed[job['id']]['quay_lane'] == scene.quay_lanes.numbers()[job['id']]
        enu = LocalENU(*ORIGIN)
        for op, stop in (('approach', quay_stop), ('transport', yard_stop), ('return', 'AIV01')):
            row = issued[op]
            assert row['curWorkPosition'] == 1
            assert row['qcWorkLaneNo'] == completed[job['id']]['quay_lane']
            points = row['roadPlanning']
            assert (points[0]['oisPointType'], points[-1]['oisPointType']) == (1, 2)
            assert row['taskEnd'] == points[-1]['coordinate']
            assert enu(tuple(map(float, row['taskEnd'].split(',')))) == pytest.approx(scene.stops[stop][:2], abs=.005)
        expected = [scene.legs[pair].travel_time for pair in
                    (('AIV01', quay_stop), (quay_stop, yard_stop), (yard_stop, 'AIV01'))]
        actual = [step['route_duration_s'] for step in completed[job['id']]['steps']
                  if step['device'] == 'AIV01' and step['status'] == 'completed']
        assert actual == pytest.approx(expected, abs=.01)
        assert set(completed[gate['id']]['gate_route_seconds']) == {'entry','exit'}
    finally:
        if dispatcher:
            dispatcher.close()
        runtime.close()
    assert list(stage.GetSessionLayer().subLayerPaths) == layers
    assert stage.GetRootLayer().ExportToString() == original


def test_second_truck_waits_at_a_surveyed_junction_before_same_crane():
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import Gf
    from iecs_edge_order_plan import default_manifest
    from iecs_edge_orders import OrderDispatcher
    from iecs_yard_devices import YardDeviceFleet
    from waigaoqiao_iecs_edge_jobs import SurveyEdgeJobRuntime

    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    fleet = YardDeviceFleet(port=0, first_device_port=0)
    runtime = SurveyEdgeJobRuntime(stage, subscribe=False, fleet=fleet)
    dispatcher = None
    try:
        first, second = [job for job in default_manifest() if job['flow'] == 'unload'][:2]
        # Two exposed, separate ISO20s in different rows of the same ship bay.
        first = dict(first, qc=second['qc'], source='410086')
        runtime.process({'action':'speed', 'value':20})
        dispatcher = OrderDispatcher(fleet.snapshot(), [first, second], gateway_port=fleet.port, workers=2)
        dispatcher.start()
        scene = runtime.scene
        waited = False
        deadline = time.monotonic() + 135.
        while time.monotonic() < deadline and not dispatcher.done.is_set():
            runtime.advance(.04)
            order = dispatcher.snapshot()['orders'][1]
            if order.get('staging_wait'):
                stand = scene.stops[order['stage_slot']]
                deck = Gf.Vec3d(stand[0], stand[1], stand[2] + scene.trucks.deck_height)
                assert (scene.trucks.deck(second['vehicle']) - deck).GetLength() < .02
                if scene.truck_beacons.modes.get(second['vehicle']) == 'Waiting':
                    waited = True
            time.sleep(.04)
        final = dispatcher.snapshot()
        assert final['completed'] == 2, [(row['id'], row['phase'], row['error']) for row in final['orders']]
        assert waited
        assert final['orders'][1]['steps'][0]['status'] == 'completed'
        assert final['orders'][0]['quay_lane'] != final['orders'][1]['quay_lane']
    finally:
        if dispatcher:
            dispatcher.close()
        runtime.close()
