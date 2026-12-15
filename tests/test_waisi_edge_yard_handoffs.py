"""Check real 20-foot box pick, lock, carry and release on surveyed Waisi RTGs."""

import math
from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / name) for name in ('services', 'omniverse/scripts', 'blender',
                 'omniverse/extensions/smartport.agent_panel')]


def test_bay_aligned_stops_are_used_by_internal_and_external_routes():
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import Tf, UsdGeom
    from iecs_edge_order_plan import default_manifest, plan, registered_names
    from waigaoqiao_iecs_edge_jobs import EdgeJobScene
    from waigaoqiao_iecs_vehicles import TRUCK

    scene = EdgeJobScene(Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda')))
    reference_truck = UsdGeom.Imageable(scene.stage.GetPrimAtPath(TRUCK))
    original_visibility = reference_truck.ComputeVisibility()
    assert original_visibility != UsdGeom.Tokens.invisible
    try:
        list(scene.prepare())
        assert reference_truck.ComputeVisibility() == UsdGeom.Tokens.invisible
        first_truck = UsdGeom.Imageable(scene.stage.GetPrimAtPath(scene.paths['AIV01']))
        assert first_truck.ComputeVisibility() != UsdGeom.Tokens.invisible
        x, y, ground, _ = scene.stops['AIV01']
        assert tuple(scene.trucks.deck('AIV01')) == pytest.approx((x, y, ground + scene.trucks.deck_height))
        manifest = default_manifest()
        jobs = [plan(manifest[0], registered_names()),
                plan(next(job for job in manifest if job['flow'] == 'gate_in'), registered_names())]
        for job in jobs:
            for index, step in enumerate(job['steps']):
                step['command_id'] = f"{job['id']}-{index}"
        timings, gates = {}, {}
        list(scene.prepare_layout({'orders': jobs}, timings, gates))
        internal, external = jobs
        yard = scene.order_station(internal['id'], internal['rtg'])
        quay = scene.order_station(internal['id'], internal['qc'])
        assert (quay, yard) in scene.legs
        external_stop = scene.order_station(external['id'], external['rtg'])
        assert scene.external_routes[external['id']]['entry'].samples[-1] == pytest.approx(scene.stops[external_stop])
        key = external['external_vehicle']
        actor = UsdGeom.Imageable(scene.trucks.vehicles[key]['prim'])
        assert scene.external_trucks[key] is None
        assert actor.ComputeVisibility() == UsdGeom.Tokens.invisible
        assert scene.boxes[key].ComputeVisibility() == UsdGeom.Tokens.invisible
        changes = []
        listener = Tf.Notice.Register(Usd.Notice.ObjectsChanged,
                                      lambda event, sender: changes.extend(event.GetResyncedPaths()), scene.stage)
        try:
            state = dict(job_batch={'orders': jobs}, gate_motions={
                external['id']: dict(leg='entry', done=False, progress=0., requested_progress=.1)})
            assert scene.apply_external_traffic(state) == 0
            assert actor.ComputeVisibility() == UsdGeom.Tokens.invisible
            scene.gate_approvals[external['id'], 'entry'] = .1
            assert scene.apply_external_traffic(state) == 1
            assert actor.ComputeVisibility() == UsdGeom.Tokens.inherited
            assert scene.boxes[key].ComputeVisibility() == UsdGeom.Tokens.inherited
            assert scene.apply_external_traffic(state) == 0
            assert not changes
        finally:
            listener.Revoke()
    finally:
        scene.close()
    assert reference_truck.ComputeVisibility() == original_visibility


def test_default_manifest_prepares_routes_and_stationary_loaded_gantries():
    Usd = pytest.importorskip('pxr.Usd')
    from iecs_edge_order_plan import default_manifest, plan, registered_names
    from waigaoqiao_iecs_edge_jobs import EdgeJobScene

    scene = EdgeJobScene(Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda')))
    try:
        list(scene.prepare())
        jobs = [plan(job, registered_names()) for job in default_manifest()]
        for job in jobs:
            for index, step in enumerate(job['steps']):
                step['command_id'] = f"{job['id']}-{index}"
        timings, gates = {}, {}
        list(scene.prepare_layout({'orders': jobs}, timings, gates))
        for (order, device), station in scene.yard_stations.items():
            location = station.split('@')[1]
            assert scene.bay_stops[device, location[:-2]] == scene.stops[station]
        for _, transfer in scene.yard_handoffs.commands.values():
            assert transfer.source[0] == transfer.target[0]
        for plan in scene.quay_handoffs.plans.values():
            assert len({pose[0] for pose in plan['poses'][4:10]}) == 1
    finally:
        scene.close()


def test_yard_commands_use_surveyed_slots_and_actual_truck_seat():
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import Gf, UsdGeom
    from iecs_edge_order_plan import default_manifest, plan, registered_names
    from waigaoqiao_iecs_edge_jobs import EdgeJobScene

    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    root = stage.GetRootLayer().ExportToString()
    scene = EdgeJobScene(stage)
    try:
        list(scene.prepare())
        jobs = [plan(order, registered_names()) for order in default_manifest()]
        for order in jobs:
            for i, step in enumerate(order['steps']):
                step['command_id'] = f"{order['id']}-{i}"
        times = {}
        list(scene.yard_handoffs.prepare({'run_id': 'yard-proof', 'orders':jobs}, times))
        assert len(times) == 48 and min(times.values()) > 0.
        for _, transfer in scene.yard_handoffs.commands.values():
            states, _ = transfer.sequence((0., 0., 0.))
            assert all(state[0] == pytest.approx(states[4][0], abs=1e-6) for state in states[4:9])
        checks = [entry for entry in scene.yard_handoffs.commands.items() if entry[1][0].get('vehicle')=='AIV27']
        assert len(checks) == 2
        for token, (order, transfer) in checks:
            sample = {'commandId':token, 'duration_s': times[token], 'progress':0.}
            carrier = transfer.carrier
            x, y, road_z, yaw = scene.stops[scene.order_station(order['id'], transfer.device)]
            deck = Gf.Vec3d(x, y, road_z + scene.trucks.deck_height)
            with pytest.raises(ValueError, match='等待'):
                scene.yard_handoffs.advance(dict(sample, requested_progress=.1))
            scene.trucks.move(carrier, deck, yaw)
            seat = scene.trucks.short_slot_forward('front')
            truck_floor = deck + Gf.Vec3d(math.cos(yaw)*seat, math.sin(yaw)*seat, 0.)
            if transfer.operation=='place':
                scene.show_load(carrier, order['container'])
            assert scene.yard_handoffs.advance(dict(sample, requested_progress=0.))
            sequence = scene.yard_handoffs.active[token]
            times_at = sequence[1]
            index = scene.yard_instances.sites[transfer.device][0] + 3 + len(scene.yard_instances.cable_ends)
            world = UsdGeom.XformCache().GetLocalToWorldTransform(scene.yard_instances.inst.GetPrim())
            def advance(seconds):
                wanted = min(seconds, times_at[-1])
                for _ in times_at:
                    if scene.yard_handoffs.applied_time[token] >= wanted - 1e-8:
                        break
                    assert scene.yard_handoffs.advance(dict(sample, requested_progress=seconds/times[token]))
                    scene.yard_instances.flush()
                assert scene.yard_handoffs.applied_time[token] == pytest.approx(wanted)

            contact, rotated = times_at[3], times_at[4]
            if transfer.operation == 'pick':
                inst, identity = scene.yard_handoffs.picks[token]
                advance(times_at[3])
                assert identity not in (inst.GetInvisibleIdsAttr().Get() or ())
                advance(times_at[4])
                assert identity in inst.GetInvisibleIdsAttr().Get()
                contact, rotated = times_at[7], times_at[8]
            advance(contact)
            heads = [world.Transform(Gf.Vec3d(p)) for p in scene.yard_instances.positions[index:index+4]]
            midpoint = sum(heads, Gf.Vec3d())/4
            assert tuple(midpoint[:2]) == pytest.approx(tuple(truck_floor[:2]), abs=.004)
            assert abs(midpoint[2] - truck_floor[2] - 2.591) < .09
            assert (heads[2] - heads[0]).GetLength() == pytest.approx(5.853, abs=.004)
            assert (heads[1] - heads[0]).GetLength() == pytest.approx(2.259, abs=.004)
            before = scene.yard_instances.rotations[index]
            advance(rotated)
            after = scene.yard_instances.rotations[index]
            assert abs(Gf.Dot(before.GetImaginary(), after.GetImaginary()) +
                       before.GetReal()*after.GetReal()) == pytest.approx(math.sqrt(.5), abs=.002)
            assert scene.handoff_approvals[token] < 1.
            advance(times[token])
            assert scene.handoff_approvals[token] == 1.
            box = scene.yard_handoffs.boxes[order['container']][0]
            truck_box = scene.boxes[carrier]
            if transfer.operation == 'pick':
                assert truck_box.ComputeVisibility() == UsdGeom.Tokens.inherited
                assert box.ComputeVisibility() == UsdGeom.Tokens.invisible
            else:
                assert truck_box.ComputeVisibility() == UsdGeom.Tokens.invisible
                assert box.ComputeVisibility() == UsdGeom.Tokens.inherited
                cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render'])
                bounds = cache.ComputeWorldBound(box.GetPrim()).ComputeAlignedRange()
                _, floor, _, _ = transfer.sample(sequence, times_at[7])
                assert tuple(bounds.GetMidpoint()[:2]) == pytest.approx(tuple(floor[:2]), abs=.02)
                assert bounds.GetMin()[2] == pytest.approx(floor[2], abs=.02)
    finally:
        scene.close()
    assert stage.GetRootLayer().ExportToString() == root
