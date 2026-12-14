"""Verify actual ship/deck contact and cargo custody in the 76-device stage."""
from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / name) for name in ('services', 'omniverse/scripts', 'blender',
                 'omniverse/extensions/smartport.agent_panel')]


def test_reused_spreader_geometry_keeps_device_materials_and_independent_locks():
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import Sdf, UsdShade
    from smartport.agent_panel import imported_sts
    from smartport.agent_panel.imported_sts_spreader import Spreader

    stage = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/waisi.usda'))
    layer = Sdf.Layer.CreateAnonymous()
    cache = {}
    spreaders = []
    for name in ('STS_01', 'STS_02', 'STS_09'):
        crane = imported_sts.cad_crane(stage, name)
        root = crane.GetChild('HongKongSpreader').GetChild('spreader')
        spreaders.append(Spreader(stage, root, layer, batch_geometry=True, mount_cache=cache))
    assert len({id(template) for template in cache.values()}) == 1
    stage.GetSessionLayer().subLayerPaths.append(layer.identifier)
    for item in spreaders:
        gear = item.root.GetChild('TelescopicGear')
        for rail in gear.GetChildren():
            shapes = rail.GetChildren() if rail.GetName().startswith('Twistlock') else [rail]
            for part in shapes:
                material = UsdShade.MaterialBindingAPI(part).ComputeBoundMaterial()[0]
                assert material.GetPath().HasPrefix(item.root.GetParent().GetPath())
    spreaders[1].apply(90., 20)
    assert all(turn.default == 0. for _, turn, _, _ in spreaders[0].locks)
    assert all(turn.default == 90. for _, turn, _, _ in spreaders[1].locks)


def test_survey_quay_hoist_locks_and_carries_the_iso20_box():
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import Gf, UsdGeom
    from iecs_edge_order_plan import default_manifest, plan, registered_names
    from waigaoqiao_iecs_edge_jobs import EdgeJobScene

    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    scene = EdgeJobScene(stage)
    try:
        for _ in scene.prepare():
            pass
        orders = [plan(item, registered_names()) for item in default_manifest() if item.get('qc')]
        for order in orders:
            for i, step in enumerate(order['steps']):
                step['command_id'] = f"{order['id']}-{i}"
        timings = {}
        list(scene.quay_handoffs.prepare({'orders':orders}, timings))
        assert len(timings) == 16
        for order in (orders[0], orders[1]):
            key = order['qc']
            command = next(s['command_id'] for s in order['steps'] if s['device'] == key)
            handling = scene.quay_handoffs.plans[command]
            assert all(pose[0] == pytest.approx(handling['poses'][4][0], abs=1e-6)
                       for pose in handling['poses'][4:10])
            crane = scene.cranes[key][0]
            stops = handling['stops']
            x, y, z, yaw = scene.stops[key]
            scene.trucks.move(order['vehicle'], Gf.Vec3d(x, y, z + scene.trucks.deck_height), yaw)
            def apply(progress):
                return scene.quay_handoffs.apply({'id':key,'commandId':command,'requested_progress':progress})
            if not handling['loading']:
                stock = UsdGeom.Imageable(stage.GetPrimAtPath(handling['stock']))
                assert stock.GetPrim().GetAttribute('ship:location').Get() == order['source']
                assert apply(stops[3])[0] < 1.
                assert stock.ComputeVisibility() == UsdGeom.Tokens.inherited
            assert apply(stops[4])[0] < 1.
            if not handling['loading']:
                assert stock.ComputeVisibility() == UsdGeom.Tokens.invisible
            locks = crane.spreader.roof_points()
            assert len(locks) == 4
            assert (sum(locks, Gf.Vec3d()) / 4 - handling['source'] - Gf.Vec3d(0., 0., 2.591)).GetLength() < .03
            cargo, op = scene.quay_handoffs.active[command][1:]
            assert cargo.ComputeVisibility() == UsdGeom.Tokens.inherited
            initial = op.Get().ExtractTranslation()
            assert apply(stops[6])[0] < 1.
            assert (op.Get().ExtractTranslation() - initial).GetLength() > 5
            assert apply(stops[9])[0] < 1.
            locks = crane.spreader.roof_points()
            assert (sum(locks, Gf.Vec3d()) / 4 - handling['target'] - Gf.Vec3d(0., 0., 2.591)).GetLength() < .03
            assert apply(1.)[0] == 1.
            if not handling['loading']:
                assert cargo.ComputeVisibility() == UsdGeom.Tokens.invisible
                assert scene.boxes[order['vehicle']].ComputeVisibility() == UsdGeom.Tokens.inherited
    finally:
        scene.close()
