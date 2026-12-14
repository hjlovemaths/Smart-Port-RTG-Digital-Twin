from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'omniverse' / name) for name in ('scripts', 'extensions/smartport.agent_panel')]


def test_label_refresh_uses_last_register_while_another_writer_commits(tmp_path):
    Usd = pytest.importorskip('pxr.Usd')
    from contextlib import closing
    import sqlite3
    from port_equipment_labels import EquipmentLabels
    from webrtc_device_store import DeviceStore

    store = DeviceStore(tmp_path/'devices.db')
    record = store.create(dict(category='sts', number='STS-01', name='One'))
    with closing(EquipmentLabels(Usd.Stage.CreateInMemory(), store)) as labels:
        labels.refresh()
        with closing(sqlite3.connect(store.path)) as admin:
            admin.execute('BEGIN EXCLUSIVE')
            admin.execute('UPDATE devices SET name = ? WHERE id = ?', ('Two', record['id']))
            labels.refresh()
            assert labels.registry_rows[0]['name'] == 'One'
            admin.commit()
        labels.refresh()
        assert labels.registry_rows[0]['name'] == 'Two'


def test_survey_shadow_bootstraps_measured_layout_and_preserves_simulation_after_restart(tmp_path):
    pytest.importorskip('pxr')
    from pxr import Usd
    from smartport.agent_panel.port_scene_shadow import PortSceneShadow

    stage = Usd.Stage.Open(str(ROOT / 'outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda'))
    port = PortSceneShadow(stage, tmp_path)
    port.tick(None)
    sim = port.simulation.snapshot('1C')
    twin = port.digital_twin.snapshot('1C')
    assert len(sim['yards']) > 100
    assert 'AIV001' in {d['id'] for d in sim['devices']}
    assert 'STS_08' in {d['id'] for d in sim['devices']}
    assert sim['container_count'] > 1000
    assert twin['container_count'] == 0
    assert len(twin['yards']) == len(sim['yards'])
    port.simulation.update_scene(devices=[dict(id='AIV001', position_m=[1, 2, 3])])
    PortSceneShadow(stage, tmp_path).tick(None)
    assert next(d for d in port.simulation.snapshot()['devices'] if d['id'] == 'AIV001')['position_m'] == [1, 2, 3]


def test_admin_names_and_vehicle_plate_update_the_composed_kit_stage(tmp_path, monkeypatch):
    pytest.importorskip('pxr')
    pytest.importorskip('PIL')
    from pxr import Gf, Usd, UsdGeom, UsdShade
    from PIL import Image
    import port_equipment_labels as labels
    from smartport.agent_panel.device_locations import device_for_hit, device_map_state
    from waigaoqiao_rtg06_motion import survey_axes
    from webrtc_device_store import DeviceStore

    monkeypatch.setattr(labels, 'TEXTURES', tmp_path / 'textures')
    stage = Usd.Stage.Open(str(ROOT / 'outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda'))
    store = DeviceStore(tmp_path / 'devices.sqlite3')
    store.create(dict(category='vehicle', number='WQ-ITT-01', name='场内一号', vehicle_type='internal_truck', license_plate='沪A12345'))
    overlay = labels.EquipmentLabels(stage, store)
    try:
        overlay.refresh()
        truck = store.find_by_scene_id('WQ-ITT-01')
        assert truck and truck['name'] == '场内一号'
        base = '/World/SoutheastParking/TruckFleet/T001/SmartPortEquipmentLabels/'
        roof = UsdGeom.Mesh.Get(stage, base + 'VehicleNumber')
        assert roof.GetPrim().GetAttribute('smartPort:label').Get() == 'WQ-ITT-01\n场内一号'
        uv = UsdGeom.PrimvarsAPI(roof).GetPrimvar('st').Get()
        points = dict(zip(map(tuple, uv), roof.GetPointsAttr().Get()))
        right = points[1, 0] - points[0, 0]
        up = points[0, 1] - points[0, 0]
        assert right[0] > 0 and up[1] > 0 and Gf.Cross(right, up)[2] > 0
        assert stage.GetPrimAtPath(base + 'LicensePlate').GetAttribute('smartPort:label').Get() == '沪A12345'

        def paint(path, name, faces):
            mesh = UsdGeom.Mesh.Get(stage, path)
            assert mesh.GetPrim().GetAttribute('smartPort:label').Get() == name
            assert list(mesh.GetFaceVertexCountsAttr().Get()) == [4] * faces
            assert not mesh.GetDoubleSidedAttr().Get()
            material = UsdShade.MaterialBindingAPI(mesh).ComputeBoundMaterial()[0]
            texture = UsdShade.Shader(material.GetPrim().GetChild('Texture')).GetInput('file').Get().path
            with Image.open(texture) as image:
                assert image.getchannel('A').getextrema() == (0, 255)
            return mesh

        rtg_path = labels.FLEET_LABELS + '/RTG_10'
        native = '/World/RTG_06/' + labels.MARKER + '/GirderNames'
        sts_path = '/World/ImportedCranes/STS_08/' + labels.MARKER
        rig = stage.GetPrimAtPath('/World/SurveyYardRTGs/RTG_10')
        assert rig.IsInstance()
        wide = paint(rtg_path + '/GirderNames', 'RTG_10', 4)
        pts = wide.GetPointsAttr().Get()
        for i in range(0, len(pts), 4):
            center = sum(pts[i:i+4], Gf.Vec3f(0)) / 4
            normal = Gf.Cross(pts[i+1]-pts[i], pts[i+3]-pts[i]).GetNormalized()
            assert center[0] * normal[1] > 8
            assert abs(center[1]) >= 2.88
            assert 19.7 < center[2] < 19.8
        paint(labels.FLEET_LABELS + '/RTG_3M/GirderNames', 'RTG_3M', 4)
        native_mesh = paint(native, 'RTG_06', 4)
        yard, (along, across, up) = survey_axes(stage)
        tracks = yard.GetAttribute('iecs:wheelTrackCenters').Get()
        origin = (tracks[0] + tracks[1]) / 2
        pose = UsdGeom.XformCache().GetLocalToWorldTransform(native_mesh.GetPrim())
        xyz = [pose.Transform(Gf.Vec3d(point)) - origin for point in native_mesh.GetPointsAttr().Get()]
        for i in range(0, len(xyz), 4):
            center = sum(xyz[i:i+4], Gf.Vec3d(0)) / 4
            normal = Gf.Cross(xyz[i+1]-xyz[i], xyz[i+3]-xyz[i]).GetNormalized()
            assert Gf.Dot(center, across) * Gf.Dot(normal, -along) > 8
            assert 19.7 < Gf.Dot(center, up) < 19.8
        for surface, positions in (('FrameName', (-18177, -16823)), ('RearName', (31082,))):
            mesh = paint(sts_path + '/' + surface, 'STS_08', len(positions))
            points = mesh.GetPointsAttr().Get()
            for i, x in enumerate(positions):
                corner, right, _, top = points[i*4:i*4+4]
                normal = Gf.Cross(right-corner, top-corner).GetNormalized()
                assert corner[0] == x
                assert normal[0] == (-1 if x == -18177 else 1)
                assert top[1] > corner[1]

        sts = store.find_by_scene_id('STS_08')
        rtg = store.find_by_scene_id('RTG_06')
        rtg10 = store.find_by_scene_id('RTG_10')
        store.update(sts['id'], dict(name='东侧岸桥'))
        store.update(rtg['id'], dict(name='1C 场桥'))
        store.update(rtg10['id'], dict(name='十号场桥'))
        overlay.refresh()
        paint(native, '1C 场桥', 4)
        paint(rtg_path + '/GirderNames', '十号场桥', 4)
        paint(sts_path + '/FrameName', '东侧岸桥', 2)
        paint(sts_path + '/RearName', '东侧岸桥', 1)
        assert rig.IsInstance()
        hit = device_for_hit(stage, rtg_path + '/GirderNames', Usd.TimeCode.Default())
        assert hit['id'] == str(rig.GetPath()) and hit['name'] == '十号场桥'

        store.update(rtg10['id'], dict(name='', number='RTG10'))
        with Usd.EditContext(stage, stage.GetSessionLayer()):
            rig.SetInstanceable(False)
            operating = UsdGeom.Xform.Define(stage, rig.GetPath().AppendChild('Operating'))
            operating.AddTranslateOp().Set(Gf.Vec3d(0, 2, 0))
        overlay.refresh()
        paint(rtg_path + '/GirderNames', 'RTG10', 4)
        transforms = UsdGeom.XformCache()
        assert transforms.GetLocalToWorldTransform(stage.GetPrimAtPath(rtg_path)) == transforms.GetLocalToWorldTransform(
            operating.GetPrim())
        devices = device_map_state(stage, Usd.TimeCode.Default())['devices']
        assert {'东侧岸桥', '1C 场桥', '场内一号'}.issubset({item['name'] for item in devices})
        store.delete(truck['id'])
        overlay.refresh()
        assert not stage.GetPrimAtPath(base + 'LicensePlate')
        replacement = store.create(dict(category='vehicle', number='WQ-ITT-01', vehicle_type='internal_truck', license_plate='沪B12345'))
        overlay.refresh()
        assert replacement['scene_id'] == 'WQ-ITT-01'
        assert stage.GetPrimAtPath(base + 'LicensePlate').GetAttribute('smartPort:label').Get() == '沪B12345'
    finally:
        overlay.close()
    assert not stage.GetPrimAtPath(rtg_path)
    assert not stage.GetPrimAtPath(sts_path)


@pytest.mark.parametrize(('vehicle_type', 'number', 'name', 'group', 'existing'), [
    ('aiv', 'AIV005', '五号 AIV', 'AGV', 4),
    ('internal_truck', 'WQ-ITT-13', '十三号集卡', 'Truck', 12),
])
def test_registered_vehicle_parks_in_kit_after_reopening_the_register(tmp_path, monkeypatch, vehicle_type, number, name, group, existing):
    pytest.importorskip('pxr')
    pytest.importorskip('PIL')
    from pxr import Usd, UsdGeom
    import port_equipment_labels as labels
    from smartport.agent_panel.device_locations import device_map_state
    from smartport.agent_panel.port_scene_shadow import PortSceneShadow
    from waigaoqiao_iecs_routes import SurveyRoads
    from webrtc_device_store import DeviceStore

    monkeypatch.setattr(labels, 'TEXTURES', tmp_path / 'textures')
    scene = ROOT / 'outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda'
    stage = Usd.Stage.Open(str(scene))
    fleet_path = f'{labels.PARKING}/{group}Fleet'
    dispatch_homes = SurveyRoads(stage).homes
    PortSceneShadow(stage, tmp_path).tick(None)
    store = DeviceStore(tmp_path / 'devices.sqlite3')
    device = store.create(dict(category='vehicle', number=number, name=name, vehicle_type=vehicle_type,
                               license_plate='沪A12345'))
    external = store.create(dict(category='vehicle', number='外集卡001', vehicle_type='external_truck'))
    assert device['scene_id'] is None

    for _ in range(2):
        stage = Usd.Stage.Open(str(scene))
        overlay = labels.EquipmentLabels(stage, DeviceStore(store.path))
        try:
            overlay.refresh()
            overlay.refresh()
            key = store.get(device['id'])['scene_id']
            fleet = stage.GetPrimAtPath(fleet_path).GetChildren()
            assert len(fleet) == existing + 1
            prim, = (item for item in fleet if item.GetAttribute('smartPort:deviceId').Get() == key)
            assert prim.GetChild('Body').IsInstance()
            badge = prim.GetChild(labels.MARKER)
            assert badge.GetChild('VehicleNumber').GetAttribute('smartPort:label').Get() == f'{number}\n{name}'
            assert badge.GetChild('LicensePlate').GetAttribute('smartPort:label').Get() == '沪A12345'
            assert all(UsdGeom.Xformable(item).GetLocalTransformation() !=
                       UsdGeom.Xformable(prim).GetLocalTransformation() for item in fleet if item != prim)
            assert SurveyRoads(stage).homes == dispatch_homes
            assert store.get(external['id'])['scene_id'] is None
            state = device_map_state(stage, Usd.TimeCode.Default())
            assert any(item['name'] == f'{number} · {name}' and item['vehicle_type'] == vehicle_type for item in state['devices'])
            shadow = PortSceneShadow(stage, tmp_path)
            shadow.tick(None)
            assert any(item['id'] == key for item in shadow.simulation.snapshot()['devices'])
        finally:
            overlay.close()

    store.delete(device['id'])
    overlay = labels.EquipmentLabels(stage, store)
    try:
        overlay.refresh()
        assert len(stage.GetPrimAtPath(fleet_path).GetChildren()) == existing
        PortSceneShadow(stage, tmp_path).tick(None)
        assert all(item['id'] != key for item in shadow.simulation.snapshot()['devices'])
    finally:
        overlay.close()


def test_equipment_panel_publishes_complete_material_in_one_notice(tmp_path, monkeypatch):
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import Gf, Sdf, Tf, UsdGeom, UsdShade
    import port_equipment_labels as labels

    monkeypatch.setattr(labels, '_texture', lambda text, kind: tmp_path / (text + '.png'))
    points = labels._quad((0., 0., 1.), 2., 1., roof=True)

    def make(build):
        stage = Usd.Stage.CreateInMemory()
        UsdGeom.Xform.Define(stage, '/World/Truck')
        changes = []
        listener = Tf.Notice.Register(Usd.Notice.ObjectsChanged, lambda notice, sender: changes.append(1), stage)
        build(stage, '/World/Truck/SmartPortEquipmentLabels/VehicleNumber', 'AIV001', 'roof', points)
        count = len(changes)
        listener.Revoke()
        return stage, count

    before, baseline = make(labels._panel_geometry)
    after, batched = make(labels._panel)
    print(f'label USD notices: individual={baseline}, batched={batched}')
    assert 0 < batched < baseline
    path = '/World/Truck/SmartPortEquipmentLabels/VehicleNumber'
    for stage in (before, after):
        mesh = UsdGeom.Mesh.Get(stage, path)
        assert mesh and mesh.GetPrim().GetAttribute('smartPort:label').Get() == 'AIV001'
        assert list(mesh.GetPointsAttr().Get()) == [Gf.Vec3f(*p) for p in points]
        material = UsdShade.MaterialBindingAPI(mesh.GetPrim()).ComputeBoundMaterial()[0]
        assert material and material.GetPath() == Sdf.Path(path + '_Material')
        texture = UsdShade.Shader.Get(stage, material.GetPath().AppendChild('Texture'))
        assert texture.GetInput('file').Get().path.endswith('AIV001.png')
