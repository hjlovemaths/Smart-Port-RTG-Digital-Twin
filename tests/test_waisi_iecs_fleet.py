"""Run five independent IECS handshakes against one surveyed USD stage."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
import sys
import time

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'services'), str(ROOT / 'omniverse/scripts'),
                str(ROOT / 'omniverse/extensions/smartport.agent_panel')]


def test_five_visual_orders_use_their_own_equipment(tmp_path):
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import UsdGeom
    from iecs_external_http import ExternalConfig
    from iecs_test_peer import TestPeer, unload_visual_fleet
    from port_shadow import PortShadowStore
    from waigaoqiao_iecs_fleet import SurveyFleetExternalRuntime
    from waigaoqiao_iecs_vehicles import world_floor

    stage = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/waisi.usda'))
    session = stage.GetSessionLayer()
    layers = list(session.subLayerPaths)
    original_stage = stage.GetRootLayer().ExportToString()
    with ExitStack() as cleanup:
        peer = TestPeer(0)
        cleanup.callback(peer.close)
        config = ExternalConfig(port=0, callback=f'http://127.0.0.1:{peer.port}', token='isolated-iecs-fleet')
        runtime = SurveyFleetExternalRuntime(stage, subscribe=False, db_path=':memory:', config=config, guard=None,
                                             shadow_store=PortShadowStore(tmp_path, mode='digital_twin'))
        cleanup.callback(runtime.close)
        runtime.process({'action': 'speed', 'value': 20})
        state = runtime.external.snapshot()
        groups = tuple(runtime.batch.groups.values())
        assert len({link.transport.port for link in runtime.external.links}) == 5
        assert len({row['scene_ship_path'] for row in state['fleet']}) == 5
        assert len({row['sample']['yard_slot'] for row in state['fleet']}) == 5
        spreaders = {group.yard_key: group.yard.rig.AppendPath('Operating/Spreader') for group in groups}
        positions = {key: set() for key in spreaders}
        greatest_concurrency = 0
        with ThreadPoolExecutor(max_workers=1) as executor:
            job = executor.submit(unload_visual_fleet, peer, state['listen'], config.token, 100, log=lambda _: None)
            deadline = time.monotonic() + 120
            frames = 0
            while not job.done() and time.monotonic() < deadline:
                runtime.advance(.1)
                if frames % 4 == 0:
                    for key, path in spreaders.items():
                        spreader = stage.GetPrimAtPath(path)
                        if spreader:
                            assert UsdGeom.Imageable(spreader).ComputeVisibility() != UsdGeom.Tokens.invisible
                            positions[key].add(tuple(round(value, 3) for value in world_floor(spreader)))
                greatest_concurrency = max(greatest_concurrency, len(runtime.batch.trips))
                frames += 1
                time.sleep(.001)
            results = job.result(timeout=.2)

        assert len(results) == 5
        assert greatest_concurrency >= 2
        assert len({result['box'] for result in results}) == 5
        assert all(result['status'] == 'completed' for result in results)
        assert runtime.external.snapshot()['status'] == 'completed'
        assert not runtime.batch.leases and not runtime.batch.road
        for group, link in zip(groups, runtime.external.links):
            order = link.order
            assert (order['source']['equipment'], order['vehicle'], order['target']['equipment']) == (
                group.crane, group.vehicle_id, group.yard_key)
            cargo = runtime.batch.cargo[order['container']]
            assert cargo['location'] == order['target']['id']
            assert tuple(world_floor(cargo['prim'])) == pytest.approx(order['target']['point'], abs=.02)
            assert len(positions[group.yard_key]) >= 2
            assert runtime.batch.poses[group.vehicle_id] == runtime.batch.homes[group.vehicle_id]
        dispatches = [entry for entry in runtime.external.transport.traffic.read() if entry['pid'] == 225]
        assert {entry['machine'] for entry in dispatches} == {group.yard_key for group in groups}
    assert stage.GetRootLayer().ExportToString() == original_stage
    assert list(session.subLayerPaths) == layers
