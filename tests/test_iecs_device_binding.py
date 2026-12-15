"""Preserve managed device identities and render only their current labels."""
from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / name) for name in ('services', 'omniverse/scripts', 'blender',
                 'omniverse/extensions/smartport.agent_panel')]


def test_registry_reuses_managed_records_and_only_creates_missing_vehicles(tmp_path):
    from webrtc_device_store import DeviceStore

    store = DeviceStore(tmp_path / 'devices.sqlite3')
    number_only = store.create(dict(category='vehicle', number='AIV001', name='调度车一',
                                    vehicle_type='aiv', license_plate='沪TEST-1'))
    store.ensure_scene_devices([dict(category='vehicle', scene_id='AIV01', number='AIV01', vehicle_type='aiv')])
    spare = store.create(dict(category='vehicle', number='3007', name='备用水平运输车', vehicle_type='aiv'))
    aliases = {'AIV01':'aiv', 'AIV02':'aiv', 'AIV03':'aiv', 'AIV04':'aiv', 'EXT-001':'external_truck'}
    bound = store.bind_iecs_vehicles(aliases)
    assert bound['AIV01']['id'] == number_only['id']
    assert bound['AIV01']['license_plate'] == '沪TEST-1'
    assert spare['id'] in {p['id'] for p in bound.values()}
    assert len({p['scene_id'] for p in bound.values()}) == 5
    # Three registered AIVs (including the nonselected alias duplicate),
    # plus two missing internal vehicles and one missing external vehicle.
    assert len(store.list_devices()) == 6
    store.update(number_only['id'], dict(number='场内一号', name='一号集卡'))
    after = DeviceStore(store.path).bind_iecs_vehicles(aliases)
    assert {key: row['id'] for key,row in bound.items()} == {key:row['id'] for key,row in after.items()}
    assert after['AIV01']['number'] == '场内一号'
    assert len(store.list_devices()) == 6


def test_managed_edge_roof_renders_one_registry_label_after_movement(tmp_path, monkeypatch):
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import Gf, UsdGeom
    import port_equipment_labels as labels
    from waigaoqiao_iecs_edge_jobs import EdgeJobScene
    from waigaoqiao_iecs_vehicles import TRUCK
    from webrtc_device_store import DeviceStore

    monkeypatch.setattr(labels, 'TEXTURES', tmp_path/'textures')
    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    store = DeviceStore(tmp_path/'devices.sqlite3')
    store.ensure_scene_devices([dict(category='vehicle', scene_id='AIV001', number='AIV001',
                                    vehicle_type='aiv', name='一号调度车')])
    overlay = labels.EquipmentLabels(stage, store)
    overlay.refresh()
    assert stage.GetPrimAtPath(TRUCK + '/SmartPortEquipmentLabels/VehicleNumber')
    scene = EdgeJobScene(stage, registry_store=store)
    try:
        for _ in scene.prepare():
            pass
        overlay.refresh()
        path = scene.paths['AIV21']
        actor = stage.GetPrimAtPath(path)
        assert actor.GetAttribute('smartPort:deviceId').Get() == 'AIV001'
        assert not stage.GetPrimAtPath(path + '/IECSTruckNumber')
        assert not stage.GetPrimAtPath(path + '/Body/SmartPortEquipmentLabels')
        light = stage.GetPrimAtPath(path + '/Body/env_light')
        assert not light or not light.IsActive()
        body = stage.GetPrimAtPath(path + '/Body')
        assert body.IsInstance()
        parked = stage.GetPrimAtPath('/World/SoutheastParking/TruckFleet/T001/Body')
        cache = UsdGeom.XformCache()
        for i in range(1, 31):
            live = stage.GetPrimAtPath(scene.paths[f'AIV{i:02}'] + '/Body')
            name = f'TruckFleet/T{i:03}' if i <= 20 else f'AGVFleet/AGV{i-20:03}'
            original = stage.GetPrimAtPath(f'/World/SoutheastParking/{name}/Body')
            assert live.GetPrototype() == original.GetPrototype()
            assert (live.GetPrototype() == parked.GetPrototype()) == (i <= 20)
            assert Gf.IsClose(cache.GetLocalToWorldTransform(live),
                              cache.GetLocalToWorldTransform(original), 1e-8 if i <= 12 else .00001)
            assert UsdGeom.Imageable(original).ComputeVisibility() == 'invisible'
            assert UsdGeom.Imageable(live).ComputeVisibility() == 'inherited'
        number_path = path + '/SmartPortEquipmentLabels/VehicleNumber'
        plate = stage.GetPrimAtPath(number_path)
        assert plate.GetAttribute('smartPort:label').Get() == 'AIV001\n一号调度车'
        record = stage.GetPrimAtPath('/World/PortMapData/Equipment/AIV21')
        assert record.GetAttribute('smartPort:deviceId').Get() == 'AIV001'
        assert UsdGeom.Imageable(stage.GetPrimAtPath('/World/SoutheastParking/AGVFleet/AGV001')).ComputeVisibility() == 'invisible'
        position = UsdGeom.XformCache().GetLocalToWorldTransform(plate)
        home = scene.trucks.vehicles['AIV21']
        scene.trucks.move('AIV21', home['floor'] + Gf.Vec3d(17,0,0), home['heading'])
        overlay.refresh()
        assert stage.GetPrimAtPath(number_path) == plate
        new_position = UsdGeom.XformCache().GetLocalToWorldTransform(plate)
        assert (new_position.ExtractTranslation() - position.ExtractTranslation() - Gf.Vec3d(17,0,0)).GetLength() < 1e-8
        assert scene.registry.state(scene.paths)['AIV21']['display_name'] == '一号调度车'
        managed = scene.registry.state(scene.paths)['AIV21']['registry_id']
        store.update(managed, dict(number='AIV001', name='港区一号'))
        overlay.refresh()
        assert stage.GetPrimAtPath(number_path).GetAttribute('smartPort:label').Get() == 'AIV001\n港区一号'
        assert scene.registry.state(scene.paths)['AIV21']['display_name'] == '港区一号'
    finally:
        scene.close()
        overlay.close()


def test_pid_names_round_trip_without_rewriting_cargo_or_routing():
    from iecs_edge_identity import translate
    registry = {
        'STS01': dict(display_name='H101', registry_number='STS_01'),
        'RTG28': dict(display_name='', registry_number='RTG_21'),
        'AIV01': dict(display_name='场内一号', registry_number='ITT01', vehicle_type='internal_truck'),
        'AIV22': dict(display_name='AAA02', registry_number='AIV002', vehicle_type='aiv'),
    }
    row = dict(soaStsId='STS01', soatgId='RTG28', soaTruckHb='AIV01', vehicleNo='AIV01',
               soaTruckType='AIV', qcNo='STS01', targetDeviceNo='RTG28', containerNo='AIV01')
    packet = dict(machNo='RTG28', machType='RTG', taskList=[row])
    out = translate(packet, registry)
    assert out['machNo'] == 'RTG_21'
    assert out['taskList'] == [dict(soaStsId='H101', soatgId='RTG_21', soaTruckHb='场内一号',
                                   vehicleNo='场内一号', soaTruckType='ITK', qcNo='H101',
                                   targetDeviceNo='RTG_21', containerNo='AIV01')]
    assert translate(out, registry, incoming=True)['taskList'][0]['vehicleNo'] == 'AIV01'
    assert row['soaTruckType'] == 'AIV'
    for slot, name, kind in [('AIV01','场内一号','ITK'), ('AIV22','AAA02','AIV')]:
        for pid in (412, 413, 414, 417):
            raw = dict(machNo=slot, machType='AIV', pid=pid, taskId='RTG28')
            wire = translate(raw, registry)
            assert wire == dict(raw, machNo=name, machType=kind)
            assert translate(wire, registry, incoming=True) == raw
    registry['STS01']['display_name'] = 'RTG_21'
    with pytest.raises(ValueError, match='重复'):
        translate({}, registry, incoming=True)
