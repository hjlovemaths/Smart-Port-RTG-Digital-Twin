"""Exercise visible, road-connected yard handoffs in the composed waisi scene."""

from concurrent.futures import ThreadPoolExecutor
from math import pi, remainder, tau
from pathlib import Path
import sys
import time
from types import SimpleNamespace

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'services'), str(ROOT / 'omniverse/scripts'),
                str(ROOT / 'omniverse/extensions/smartport.agent_panel')]


@pytest.fixture(scope='module')
def waisi_stage():
    Usd = pytest.importorskip('pxr.Usd')
    return Usd.Stage.Open(str(ROOT / 'omniverse/scenes/waisi.usda'))


def test_waisi_uses_visible_calibrated_yard_sites(waisi_stage):
    from pxr import UsdGeom
    from waigaoqiao_iecs_routes import SurveyRoads
    from waigaoqiao_iecs_vehicles import SurveyFleet
    from waigaoqiao_iecs_yard import survey_yard_sites
    from waigaoqiao_rtg06_motion import ROOT as RTG06

    native = waisi_stage.GetPrimAtPath(RTG06)
    assert native.IsActive()
    assert UsdGeom.Imageable(native).ComputeVisibility() == UsdGeom.Tokens.invisible

    sites = {site.equipment: site for site in survey_yard_sites(waisi_stage)}
    assert not {'RTG_06', 'RTG_2C', 'RTG_3C'} & sites.keys()
    assert {'RTG_1D', 'RTG_1B', 'RTG_1A', 'RTG_1E'} <= sites.keys()
    for site in sites.values():
        crane = waisi_stage.GetPrimAtPath(site.rig)
        assert crane.IsActive()
        assert UsdGeom.Imageable(crane).ComputeVisibility() != UsdGeom.Tokens.invisible
        assert site.slots

    deck_height = SurveyFleet(waisi_stage, None, hide_original=False).deck_height
    roads = SurveyRoads(waisi_stage)
    site = sites['RTG_1D']
    stop = (*site.dock[:2], site.dock[2] - deck_height)
    assert '1D/048/R01' in site.slots
    assert roads.can_connect((*stop, remainder(site.heading + pi, tau)))


def test_waisi_respects_explicit_rtg_selection(waisi_stage, tmp_path):
    from iecs_external_http import ExternalConfig
    from port_shadow import PortShadowStore
    from waigaoqiao_iecs_external import SurveyExternalRuntime

    options = dict(subscribe=False, db_path=':memory:', guard=None,
                   shadow_store=PortShadowStore(tmp_path, mode='digital_twin'))
    hidden = ExternalConfig(port=0, qc='STS01', rtg='RTG06')
    with pytest.raises(ValueError, match=r'RTG_?06'):
        SurveyExternalRuntime(waisi_stage, config=hidden, **options)

    visible = ExternalConfig(port=0, qc='STS01', rtg='RTG_1B')
    runtime = SurveyExternalRuntime(waisi_stage, config=visible, **options)
    try:
        status = runtime.external.snapshot()
        assert status['scene_rtg'] == 'RTG_1B'
        assert status['rtg'] == 'RTG_1B'
        assert status['sample']['yard_slot'] == '1B048/R4/T1'
    finally:
        runtime.close()


def test_waisi_unloads_through_visible_rtg_and_returns_truck(waisi_stage, tmp_path):
    from pxr import UsdGeom
    from iecs_external_http import ExternalConfig
    from iecs_launch import launch
    from iecs_test_peer import TestPeer, unload
    from port_shadow import PortShadowStore
    from waigaoqiao_iecs_vehicles import world_floor

    peer = TestPeer(0)
    runtime = None
    pool = ThreadPoolExecutor(max_workers=1)
    session = waisi_stage.GetSessionLayer()
    initial_layers = list(session.subLayerPaths)
    try:
        config = ExternalConfig(port=0, callback=f'http://127.0.0.1:{peer.port}', qc='STS01', rtg='RTG',
                                token='test-loopback')
        runtime = launch(stage=waisi_stage, port=None, with_ui=False, subscribe=False, restart=True,
                         db_path=':memory:', external_config=config,
                         shadow_store=PortShadowStore(tmp_path, mode='digital_twin'))
        runtime.process({'action': 'speed', 'value': 20})
        external = runtime.external
        assert external.snapshot()['scene_rtg'] == 'RTG_1D'
        assert external.snapshot()['rtg'] == 'RTG_1D'
        assert external.snapshot()['sample']['yard_slot'] == '1D048/R1/T1'
        spreader_path = runtime.batch.yard.rig.AppendPath('Operating/Spreader')
        vehicle = external.vehicle_id
        home = runtime.batch.homes[vehicle]
        job = pool.submit(unload, peer, external.snapshot()['listen'], config.token, 45,
                          local_visual=True, log=lambda _: None)
        deadline = time.monotonic() + 45
        spreader_positions = set()
        truck_positions = set()
        while time.monotonic() < deadline and not job.done():
            runtime.advance(.1)
            spreader = waisi_stage.GetPrimAtPath(spreader_path)
            if spreader:
                assert UsdGeom.Imageable(spreader).ComputeVisibility() != UsdGeom.Tokens.invisible
                spreader_positions.add(tuple(round(value, 3) for value in world_floor(spreader)))
            truck_positions.add(tuple(round(value, 2) for value in runtime.batch.poses[vehicle][:3]))
            time.sleep(.002)
        result = job.result(timeout=.2)

        assert result['status'] == 'completed'
        assert len(spreader_positions) > 2
        assert len(truck_positions) > 2
        order = external.order
        box = runtime.batch.cargo[order['container']]
        assert box['station'] == 'RTG_1D'
        assert box['location'] == order['target']['id']
        assert UsdGeom.Imageable(box['prim']).ComputeVisibility() != UsdGeom.Tokens.invisible
        assert tuple(world_floor(box['prim'])) == pytest.approx(order['target']['point'], abs=.02)
        assert runtime.batch.poses[vehicle] == home
    finally:
        if runtime is not None:
            runtime.close()
        peer.close()
        pool.shutdown(wait=True)
    assert list(session.subLayerPaths) == initial_layers


def test_reused_wire_task_keeps_shadow_receipts_separate(tmp_path):
    pytest.importorskip('pxr.Usd')
    from iecs_external_http import ExternalConfig
    from port_shadow import PortShadowStore
    from waigaoqiao_iecs_external import SurveyExternalDispatch

    store = PortShadowStore(tmp_path, mode='digital_twin')
    orders = {}
    dispatch = SurveyExternalDispatch.__new__(SurveyExternalDispatch)
    dispatch.store = store
    dispatch.config = ExternalConfig(qc='STS01', rtg='RTG_1D')
    dispatch.runtime = SimpleNamespace(engine=SimpleNamespace(orders=orders))
    dispatch.qc = {'taskId': 'QC-001', 'oisVlocation': '010182'}
    dispatch.rtg = None
    packet = {'pid': 146, 'machType': 'QC', 'machNo': 'STS01', 'taskId': 'QC-001',
              'receiptType': 0, 'updateStatus': 1, 'curTime': '1000'}

    for revision, (order_id, box) in enumerate((
        ('IECS-00001', 'TWIN0000001'),
        ('IECS-00001', 'TWIN0000002'),
        ('IECS-00002', 'TWIN0000002'),
    ), 1):
        orders[order_id] = {'id': order_id, 'container': box}
        dispatch.order_id = order_id
        dispatch.receipt(packet['pid'], packet)
        assert store.snapshot()['revision'] == revision

        dispatch.receipt(packet['pid'], dict(packet, curTime='2000'))
        assert store.snapshot()['revision'] == revision
