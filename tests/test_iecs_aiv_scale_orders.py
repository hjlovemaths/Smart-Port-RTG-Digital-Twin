"""Validate the Waisi AIV replay against the wire format and the working USD inventory."""

from collections import Counter
from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / p) for p in ('services', 'omniverse/scripts', 'blender',
                                          'omniverse/extensions/smartport.agent_panel')]

from iecs_aiv_scale_orders import TOTAL_ORDERS, WAVE_COUNT, WAVE_SIZE, scale_manifest
from iecs_edge_order_plan import batch_orders, default_manifest, registered_names, task_packet


DEVICES = registered_names(aiv_only=True)


def test_every_wave_uses_all_96_endpoints_without_reassigning_gate_jobs():
    assert Counter(key[:3] for key in DEVICES) == {'AIV': 50, 'RTG': 30, 'STS': 16}
    original = default_manifest()
    jobs, boxes, commands = set(), set(), set()
    routes = None
    for wave in range(WAVE_COUNT):
        manifest = scale_manifest(wave)
        assert len(manifest) == WAVE_SIZE == 50
        assert {j['vehicle'] for j in manifest} == {f'AIV{i:02}' for i in range(1, 51)}
        assert Counter(j['flow'] for j in manifest) == {'load': 8, 'unload': 8, 'transfer': 34}
        assert all('external_vehicle' not in j for j in manifest)
        assignments = [{k: v for k, v in j.items() if k not in ('id', 'container')} for j in manifest]
        if routes is None:
            routes = assignments
        assert routes == assignments
        # Reuse a run prefix to ensure IDs remain unique even if a gateway
        # retains old receipts after the previous stock layer is retired.
        orders = batch_orders(DEVICES, manifest, (), 'replay')
        assert {s['device'] for j in orders for s in j['steps']} == DEVICES
        for j in orders:
            jobs.add(j['id'])
            boxes.add(j['container'])
            for i, step in enumerate(j['steps'], 1):
                commands.add(step['command_id'])
                packet = task_packet(j, step, i, 'replay', step['command_id'], 50000)
                assert packet['pid'] in (114, 211, 412)
                if packet['pid'] != 412:
                    assert packet['taskList'][0]['soaTruckHb'] == j['vehicle']
    assert len(jobs) == len(boxes) == TOTAL_ORDERS == 1000
    assert len(commands) == 5000
    assert default_manifest() == original


@pytest.mark.parametrize('wave', [-1, 20, True, 1.5])
def test_replay_does_not_wrap_invalid_wave_numbers(wave):
    with pytest.raises(ValueError):
        scale_manifest(wave)


def test_replay_restores_real_pick_inventory_and_all_handoff_slots():
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import Gf, UsdGeom
    from iecs_yard_devices import YardDeviceFleet
    from waigaoqiao_iecs_edge_jobs import EdgeJobScene, EdgeRoadLayout

    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    original = stage.GetRootLayer().ExportToString()
    profiles = YardDeviceFleet(0, 0, aiv_only=True).registry_devices
    scene = EdgeJobScene(stage, scale_profiles=profiles)
    try:
        list(scene.prepare())
        for wave in (0, 1):
            run = f'wave-{wave}'
            orders = batch_orders(DEVICES, scale_manifest(wave), (), run)
            batch = {'run_id': run, 'orders': orders}
            timings = {}
            list(scene.yard_handoffs.prepare(batch, timings))
            list(scene.quay_handoffs.prepare(batch, timings))
            assert len(scene.yard_handoffs.commands) == 84
            assert len(scene.quay_handoffs.plans) == 16
            assert len(timings) == 100 and min(timings.values()) > 0.
            for order, transfer in scene.yard_handoffs.commands.values():
                motion = transfer.sequence((0., 0., 0.))
                contact = motion[1][7 if transfer.operation == 'pick' else 3]
                _, floor, _, _ = transfer.sample(motion, contact)
                road = scene.stops[scene.order_station(order['id'], transfer.device)][2]
                assert floor[2] == pytest.approx(road + 2.076, abs=.0001)
            for plan in scene.quay_handoffs.plans.values():
                floor = plan['source' if plan['loading'] else 'target']
                assert floor[2] == pytest.approx(plan['dock'][2] + 2.076, abs=.0001)
            if wave == 0:
                roads = EdgeRoadLayout(scene)
                for job in orders:
                    if job['flow'] == 'transfer':
                        src = scene.order_station(job['id'], job['source_rtg'])
                        dst = scene.order_station(job['id'], job['target_rtg'])
                        assert roads.prepare_leg(src, dst).travel_time > 0.
            # Perform two real stock withdrawals. The next wave must start
            # with both the ship box and the point-instanced yard box visible.
            for job in orders[:2]:
                step = next(s for s in job['steps'] if s['operation'] == 'pick')
                cmd, key = step['command_id'], step['device']
                pose = scene.stops[scene.order_station(job['id'], key)]
                height = scene.trucks.deck_height_for(job['vehicle'])
                scene.trucks.move(job['vehicle'], Gf.Vec3d(*pose[:2], pose[2] + height), pose[3])
                row = dict(id=key, commandId=cmd, progress=0., duration_s=timings[cmd], requested_progress=1.)
                if key.startswith('STS'):
                    stock = UsdGeom.Imageable(stage.GetPrimAtPath(scene.quay_handoffs.plans[cmd]['stock']))
                    assert stock.ComputeVisibility() == UsdGeom.Tokens.inherited
                    scene.quay_handoffs.apply(row)
                    assert stock.ComputeVisibility() == UsdGeom.Tokens.invisible
                else:
                    inst, identity = scene.yard_handoffs.picks[cmd]
                    assert identity not in (inst.GetInvisibleIdsAttr().Get() or ())
                    for _ in range(10):
                        scene.yard_handoffs.advance(row)
                    assert identity in inst.GetInvisibleIdsAttr().Get()
                cargo = scene.boxes[job['vehicle']]
                assert cargo.ComputeVisibility() == UsdGeom.Tokens.inherited
                assert cargo.GetPrim().GetAttribute('iecs:container').Get() == job['container']
                scene.show_load(job['vehicle'], None)
    finally:
        scene.close()
    assert stage.GetRootLayer().ExportToString() == original
