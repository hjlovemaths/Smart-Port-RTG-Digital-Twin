"""A high-speed handoff should only update the existing scene properties."""

from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / name) for name in ('services', 'omniverse/scripts', 'blender',
                                             'omniverse/extensions/smartport.agent_panel')]


def test_prepared_crane_and_truck_cargo_changes_custody_without_resync():
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import Gf, Tf, UsdGeom
    from iecs_edge_order_plan import batch_orders, default_manifest, registered_names
    from waigaoqiao_iecs_edge_jobs import EdgeJobScene

    stage = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/waisi.usda'))
    original = list(stage.GetSessionLayer().subLayerPaths)
    scene = EdgeJobScene(stage)
    try:
        list(scene.prepare())
        manifest = default_manifest()
        jobs = batch_orders(registered_names(), [next(j for j in manifest if j['flow'] == flow)
                                                for flow in ('unload', 'load')], (), 'cargo')
        durations = {}
        list(scene.prepare_layout(dict(run_id='cargo', orders=jobs), durations, {}))
        assert not scene.loads
        resynced = []
        listener = Tf.Notice.Register(Usd.Notice.ObjectsChanged,
                                      lambda event, sender: resynced.extend(event.GetResyncedPaths()), stage)
        try:
            for job in jobs:
                carrier = job['vehicle']
                truck = scene.boxes[carrier]
                yard = scene.yard_handoffs.boxes[job['container']][0]
                commands = {step['device']: step['command_id'] for step in job['steps']}
                quay = scene.quay_handoffs.plans[commands[job['qc']]]
                ship = quay['cargo'][0]
                badge = UsdGeom.Mesh(truck.GetPrim().GetParent().GetChild('ContainerNumber'))
                for parent in (truck.GetPrim().GetParent(), yard.GetPrim(), ship.GetPrim()):
                    assert parent.GetChild('ContainerNumber').GetAttribute('smartPort:label').Get() == job['container']
                assert truck.GetPrim().GetAttribute('iecs:container').Get() == ''
                assert all(box.ComputeVisibility() == UsdGeom.Tokens.invisible for box in (truck, yard, ship))
                if quay['stock']:
                    stock = UsdGeom.Imageable(stage.GetPrimAtPath(quay['stock']))
                    assert stock.ComputeVisibility() == UsdGeom.Tokens.inherited
                else:
                    inst, identity = scene.yard_handoffs.picks[commands[job['rtg']]]
                    assert identity not in (inst.GetInvisibleIdsAttr().Get() or ())

                for device in (job['source_device'], job['target_device']):
                    station = scene.order_station(job['id'], device)
                    x, y, ground, yaw = scene.stops[station]
                    scene.trucks.move(carrier, Gf.Vec3d(x, y, ground + scene.trucks.deck_height), yaw)
                    token = commands[device]
                    if device == job['qc']:
                        # A delayed feedback sample crosses both contact points.
                        row = dict(id=device, commandId=token, requested_progress=1.)
                        assert scene.quay_handoffs.apply(row) == (1., 1)
                        assert scene.quay_handoffs.apply(row) == (1., 0)
                    else:
                        row = dict(commandId=token, duration_s=durations[token], progress=1., requested_progress=1.)
                        for _ in range(10):
                            if not scene.yard_handoffs.advance(row):
                                break
                        assert scene.handoff_approvals[token] == 1.
                        assert not scene.yard_handoffs.advance(row)
                    loaded = device == job['source_device']
                    assert (truck.ComputeVisibility() == UsdGeom.Tokens.inherited) == loaded
                    assert badge.ComputeVisibility() == truck.ComputeVisibility()
                    assert truck.GetPrim().GetAttribute('iecs:container').Get() == (job['container'] if loaded else '')
                if quay['stock']:
                    assert stock.ComputeVisibility() == UsdGeom.Tokens.invisible
                    assert yard.ComputeVisibility() == UsdGeom.Tokens.inherited
                    assert ship.ComputeVisibility() == UsdGeom.Tokens.invisible
                else:
                    assert identity in inst.GetInvisibleIdsAttr().Get()
                    assert yard.ComputeVisibility() == UsdGeom.Tokens.invisible
                    assert ship.ComputeVisibility() == UsdGeom.Tokens.inherited
            assert not resynced
        finally:
            listener.Revoke()
        # A later job on the same truck may use a different stock prototype.
        previous, following = jobs
        carrier = previous['vehicle']
        truck = scene.boxes[carrier]
        scene.show_load(carrier, following['container'])
        assert truck.GetPrim().GetPrototype() == scene.boxes[following['vehicle']].GetPrim().GetPrototype()
        assert truck.GetPrim().GetAttribute('iecs:container').Get() == following['container']
        assert truck.GetPrim().GetParent().GetChild('ContainerNumber').GetAttribute('smartPort:label').Get() == following['container']
    finally:
        scene.close()
    assert list(stage.GetSessionLayer().subLayerPaths) == original
