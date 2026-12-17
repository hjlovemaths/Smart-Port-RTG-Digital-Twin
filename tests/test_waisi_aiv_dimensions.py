"""Measure the full-size AIV tyres, deck and cargo after USD composition."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import numpy as np
import pytest


pytest.importorskip('pxr')
from pxr import Gf, Usd, UsdGeom, UsdShade

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / p) for p in ('services', 'omniverse/scripts', 'blender',
                                          'omniverse/extensions/smartport.agent_panel')]

from build_waigaoqiao_parking import PARKING_PATH, ROAD_Z
from iecs_edge_order_plan import batch_orders, default_manifest, registered_names
from port_registered_parking import RegisteredParking
from waigaoqiao_iecs_edge_jobs import EdgeJobScene
from webrtc_device_store import DeviceStore


def _check_cream_body(truck):
    stage = truck.GetStage()
    cab = stage.GetPrimAtPath('/ParkingVehicleAssets/Truck/Looks/Enamel/PreviewSurface')
    body = truck.GetChild('Body')
    covers = {'Slice', 'Slice_001', 'Cube_002', 'Cube_003'}
    panels = [part for part in Usd.PrimRange(body, Usd.TraverseInstanceProxies())
              if part.IsA(UsdGeom.Mesh) and (part.GetName().startswith('Body_')
                                             or part.GetName().split('_Baked')[0] in covers)]
    assert len(panels) == 3 + len(covers)
    for panel in panels:
        material = UsdShade.MaterialBindingAPI(panel).ComputeBoundMaterial()[0]
        shader = material.ComputeSurfaceSource()[0].GetPrim()
        if panel.GetName().split('_Baked')[0] in covers:
            assert shader.GetAttribute('inputs:normal').GetConnections()
        for channel in ('inputs:diffuseColor', 'inputs:roughness', 'inputs:metallic'):
            assert not shader.GetAttribute(channel).GetConnections()
            assert shader.GetAttribute(channel).Get() == cab.GetAttribute(channel).Get()


def _check_wheels(truck, ground):
    cache = UsdGeom.XformCache()
    body = truck.GetChild('Body')
    pose = cache.GetLocalToWorldTransform(truck)
    seat = cache.GetLocalToWorldTransform(body.GetChild('DeckLocks')).ExtractTranslation()
    assert seat[2] == pytest.approx(ground + 2.076, abs=1e-5)
    tyre = next(p for p in Usd.PrimRange(body, Usd.TraverseInstanceProxies())
                if p.IsA(UsdGeom.Mesh) and p.GetName().startswith('Tyre_'))
    matrix = np.asarray(cache.GetLocalToWorldTransform(tyre))
    pts = np.asarray(tyre.GetAttribute('points').Get()) @ matrix[:3, :3] + matrix[3, :3]
    along = (pts - np.asarray(seat)) @ np.asarray(pose.TransformDir(Gf.Vec3d.YAxis()).GetNormalized())
    across = (pts - np.asarray(seat)) @ np.asarray(pose.TransformDir(Gf.Vec3d.XAxis()).GetNormalized())
    for x in (-1, 1):
        for y in (-1, 1):
            wheel = (across*x > 0.) & (along*y > 0.)
            assert pts[wheel, 2].min() == pytest.approx(ground, abs=1e-5)
            assert np.ptp(pts[wheel, 2]) == pytest.approx(1.541, abs=.001)
            assert np.ptp(pts[wheel, 2]) == pytest.approx(np.ptp(along[wheel]), abs=.001)


def test_scale_parking_all_200_aiv_tyres_are_round_and_touch_the_road():
    from iecs_yard_devices import YardDeviceFleet

    stage = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/waisi.usda'))
    profiles = YardDeviceFleet(0, 0, aiv_only=True).registry_devices
    scene = EdgeJobScene(stage, scale_profiles=profiles)
    try:
        list(scene.prepare())
        assert len(scene.trucks.vehicles) == 50
        for key, actor in scene.trucks.vehicles.items():
            _check_cream_body(actor['prim'])
            _check_wheels(actor['prim'], scene.stops[key][2])
    finally:
        scene.close()


def test_parked_and_moving_aiv_keep_circular_tyres_and_both_crane_contacts():
    stage = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/waisi.usda'))
    original = stage.GetRootLayer().ExportToString()
    with TemporaryDirectory() as folder:
        store = DeviceStore(Path(folder) / 'fleet.sqlite')
        RegisteredParking(stage, stage.GetSessionLayer(), store)
        for key in ('AGV001', 'AGV009'):
            _check_cream_body(stage.GetPrimAtPath(f'{PARKING_PATH}/AGVFleet/{key}'))
            _check_wheels(stage.GetPrimAtPath(f'{PARKING_PATH}/AGVFleet/{key}'), ROAD_Z)
        scene = EdgeJobScene(stage, registry_store=store)
        try:
            list(scene.prepare())
            key = 'AIV21'
            truck = scene.trucks.vehicles[key]['prim']
            _check_cream_body(truck)
            _check_wheels(truck, scene.stops[key][2])
            assert scene.trucks.deck_height_for('AIV01') == pytest.approx(1.296, abs=.001)
            assert scene.trucks.deck_height_for(key) == pytest.approx(2.076)
            manifest = [dict(default_manifest()[0], vehicle=key)]
            orders = batch_orders(registered_names(), manifest, (), 'aiv')
            timings = {}
            list(scene.prepare_layout(dict(run_id='aiv', orders=orders), timings, {}))
            order = orders[0]
            _, pick, _, place, _ = order['steps']
            quay = scene.quay_handoffs.plans[pick['command_id']]
            x, y, road, yaw = quay['dock']
            assert quay['target'][2] == pytest.approx(road + 2.076)
            scene.trucks.move(key, Gf.Vec3d(x, y, road + 2.076), yaw)
            scene.quay_handoffs.apply(dict(id=pick['device'], commandId=pick['command_id'], requested_progress=1.))
            assert scene.boxes[key].ComputeVisibility() == UsdGeom.Tokens.inherited
            _check_wheels(truck, road)
            dst = scene.order_station(order['id'], place['device'])
            x, y, road, yaw = scene.stops[dst]
            scene.trucks.move(key, Gf.Vec3d(x, y, road + 2.076), yaw)
            _check_wheels(truck, road)
            cargo = scene.boxes[key].GetPrim()
            bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render'])
            assert bounds.ComputeWorldBound(cargo).ComputeAlignedRange().GetMin()[2] == pytest.approx(road+2.076, abs=.01)
            cmd = place['command_id']
            _, plan = scene.yard_handoffs.commands[cmd]
            sequence = plan.sequence((0., 0., 0.))
            _, source, _, _ = plan.sample(sequence, sequence[1][3])
            assert source[2] == pytest.approx(road + 2.076)
            for _ in sequence[1]:
                scene.yard_handoffs.advance(dict(commandId=cmd, duration_s=timings[cmd], progress=1.))
            assert scene.boxes[key].ComputeVisibility() == UsdGeom.Tokens.invisible
            assert scene.handoff_approvals[cmd] == 1.
        finally:
            scene.close()
    assert stage.GetRootLayer().ExportToString() == original
