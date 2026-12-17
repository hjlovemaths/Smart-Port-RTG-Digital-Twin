"""Verify the dispatch lights against traffic and actual vehicle geometry."""
from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / name) for name in ('services', 'omniverse/scripts', 'blender',
                 'omniverse/extensions/smartport.agent_panel')]


def test_initial_trucks_publish_as_one_batch_and_keep_motion_and_beacons():
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import Gf, Sdf, Tf, UsdGeom, UsdShade
    from waigaoqiao_iecs_truck_beacons import TruckBeacons
    from waigaoqiao_iecs_vehicles import SurveyFleet

    def build(batched):
        stage = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/waisi.usda'))
        layer = Sdf.Layer.CreateAnonymous('truck_notice_test.usda')
        stage.GetSessionLayer().subLayerPaths.insert(0, layer.identifier)
        fleet = SurveyFleet(stage, layer, root='/World/TruckNoticeTest', hide_original=False)
        notices = []
        listener = Tf.Notice.Register(Usd.Notice.ObjectsChanged, lambda notice, sender: notices.append(1), stage)
        if batched:
            target, edit = fleet.begin_batch()
        else:
            target, edit = stage, layer
        beacons = TruckBeacons(target, edit, fleet.root)
        for i in range(30):
            profile = None if i == 1 else {'scene_id': f'AIV{i+1:03}', 'vehicle_type': 'internal_truck' if i < 20 else 'aiv'}
            truck = fleet.spawn(f'AIV{i+1:02}', fleet.yard_deck + Gf.Vec3d(i * 15., 0., 0.),
                                fleet.yard_heading, instance_body=True, registry_profile=profile)
            beacons.mount(f'AIV{i+1:02}', truck)
        if batched:
            assert not stage.GetPrimAtPath(fleet.root + '/Trucks/AIV01')
            assert not notices
            target, edit = fleet.publish_batch()
            beacons.retarget(target, edit)
        count = len(notices)
        listener.Revoke()
        return stage, fleet, beacons, count

    baseline, old_fleet, _, old_notices = build(False)
    stage, fleet, beacons, batch_notices = build(True)
    print(f'truck USD notices: individual={old_notices}, batched={batch_notices}')
    assert 0 < batch_notices < old_notices
    truck = stage.GetPrimAtPath(fleet.path('AIV01'))
    assert truck and truck.GetStage() == stage
    assert truck.GetAttribute('smartPort:deviceId').Get() == 'AIV001'
    record = stage.GetPrimAtPath('/World/PortMapData/Equipment/AIV01')
    assert record.GetRelationship('smartPort:geometry').GetTargets() == [truck.GetPath()]
    assert stage.GetPrimAtPath(fleet.path('AIV02') + '/IECSTruckNumber')
    parked = stage.GetPrimAtPath('/World/SoutheastParking/TruckFleet/T001/Body')
    for i in range(1, 31):
        body = stage.GetPrimAtPath(fleet.path(f'AIV{i:02}') + '/Body')
        flat = stage.GetPrimAtPath('/World/SoutheastParking/AGVFleet/AGV001/Body')
        assert body.IsInstance() and body.GetPrototype() == (parked if i <= 20 else flat).GetPrototype()
        if i <= 20:
            assert body.GetChild('Components').GetChild('Glass')
        else:
            assert body.GetChild('Meshes') and not body.GetChild('Components')
        assert not body.GetChild('RTG_Model_Lane_Truck')
    gate = fleet.spawn('EXT-001', fleet.yard_deck, fleet.yard_heading, instance_body=True,
                       registry_profile={'scene_id': 'EXT001', 'vehicle_type': 'external_truck'})
    assert gate.GetChild('Body').GetPrototype() == parked.GetPrototype()
    beacon = UsdGeom.Mesh.Get(stage, truck.GetPath().AppendChild('DispatchBeacon'))
    start = UsdGeom.XformCache().GetLocalToWorldTransform(beacon.GetPrim()).ExtractTranslation()
    fleet.move('AIV01', fleet.yard_deck + Gf.Vec3d(17., 2., 0.), fleet.yard_heading)
    end = UsdGeom.XformCache().GetLocalToWorldTransform(beacon.GetPrim()).ExtractTranslation()
    assert Gf.IsClose(end - start, Gf.Vec3d(17., 2., 0.), 1e-6)
    beacons.update(dict(job_batch=dict(orders=[dict(id='1', status='queued', vehicle='AIV01')]), devices=[]), {}, {}, {})
    assert beacon.GetPrim().GetAttribute('smartPort:dispatchBeacon').Get() == 'Waiting'
    assert UsdShade.MaterialBindingAPI(beacon.GetPrim().GetChild('Lens')).ComputeBoundMaterial()[0].GetPrim().GetName() == 'Waiting'


def test_aiv_lights_contact_both_shelves_and_clear_a_full_length_box_after_turning():
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import Gf, Sdf, UsdGeom, UsdShade
    from waigaoqiao_iecs_truck_beacons import TruckBeacons
    from waigaoqiao_iecs_vehicles import SurveyFleet

    stage = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/waisi.usda'))
    layer = Sdf.Layer.CreateAnonymous('test_aiv_beacons.usda')
    stage.GetSessionLayer().subLayerPaths.insert(0, layer.identifier)
    fleet = SurveyFleet(stage, layer, root='/World/LampTest', hide_original=False)
    floor = Gf.Vec3d(0., 0., fleet.aiv_deck_height)
    target, edit = fleet.begin_batch()
    lamps = TruckBeacons(target, edit, fleet.root)
    truck = fleet.spawn('AIV01', floor, 0., instance_body=True,
                        registry_profile={'scene_id': 'AIV001', 'vehicle_type': 'aiv'})
    lamps.mount('AIV01', truck)
    lamps.retarget(*fleet.publish_batch())
    truck = stage.GetPrimAtPath(fleet.path('AIV01'))
    beacon = truck.GetChild('DispatchBeacon')
    lens = beacon.GetChild('Lens')
    assert list(lens.GetAttribute('indices').Get()) == [*range(6, 12), *range(18, 24)]
    order = dict(id='1', status='queued', vehicle='AIV01')
    lamps.update(dict(job_batch=dict(orders=[order]), devices=[]), {}, {}, {})
    assert UsdShade.MaterialBindingAPI(lens).ComputeBoundMaterial()[0].GetPrim().GetName() == 'Waiting'

    def check_seating():
        cache = UsdGeom.XformCache()
        def world_points(prim):
            frame = cache.GetLocalToWorldTransform(prim)
            return [frame.Transform(Gf.Vec3d(p)) for p in prim.GetAttribute('points').Get()]

        # Ray-test every foot against the actual CAD triangles, independent
        # of the mount attributes and any tractor scaling in the parent.
        triangles = []
        for prim in Usd.PrimRange(truck.GetChild('Body'), Usd.TraverseInstanceProxies()):
            if prim.IsA(UsdGeom.Mesh) and prim.GetName().startswith('Body_'):
                pts = world_points(prim)
                faces = iter(prim.GetAttribute('faceVertexIndices').Get())
                triangles.extend((pts[a], pts[b], pts[c]) for a, b, c in zip(faces, faces, faces))
        lamps_pts = world_points(beacon)
        assert len(lamps_pts) == 32
        for offset in (0, 16):
            for foot in lamps_pts[offset:offset+4]:
                ray = Gf.Ray(foot + Gf.Vec3d.ZAxis(), -Gf.Vec3d.ZAxis())
                distance = min(hit[1] for tri in triangles if (hit := ray.Intersect(*tri))[0])
                assert 0.998 <= distance <= 1.  # seated within 2 mm, no air gap
        return lamps_pts

    points = check_seating()
    assert min(p[0] for p in points[:16]) > 6.09
    assert max(p[0] for p in points[16:]) < -6.09
    box = fleet.spawn_cargo('IECS0000123', floor, 0.)
    fleet.attach('AIV01', box)
    fleet.move('AIV01', floor + Gf.Vec3d(17., 4., 1.), 1.23)
    points = check_seating()
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render'])
    bottom = bounds.ComputeWorldBound(box).ComputeAlignedRange().GetMin()[2]
    assert max(p[2] for p in points) < bottom - .2


def test_actual_truck_keeps_one_roof_beacon_and_changes_only_its_material():
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import Gf, Sdf, UsdGeom, UsdShade
    from waigaoqiao_iecs_truck_beacons import TruckBeacons
    from waigaoqiao_iecs_vehicles import SurveyFleet

    stage = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/waisi.usda'))
    layer = Sdf.Layer.CreateAnonymous('test_truck_beacon.usda')
    stage.GetSessionLayer().subLayerPaths.insert(0, layer.identifier)
    fleet = SurveyFleet(stage, layer, root='/World/BeaconTest', hide_original=False)
    truck = fleet.spawn('AIV01', fleet.yard_deck, fleet.yard_heading, instance_body=True,
                        registry_profile={'scene_id': 'WQ-ITT-01', 'vehicle_type': 'internal_truck'})
    lamp = TruckBeacons(stage, layer, fleet.root)
    lamp.mount('AIV01', truck)
    mesh = UsdGeom.Mesh.Get(stage, truck.GetPath().AppendChild('DispatchBeacon'))
    points = mesh.GetPointsAttr().Get()
    shell = truck.GetChild('Body').GetChild('Components').GetChild('Roof')
    roof = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render']).ComputeRelativeBound(
        shell, truck).ComputeAlignedRange()
    assert min(p[2] for p in points) == pytest.approx(roof.GetMax()[2])
    assert roof.GetMin()[1] <= min(p[1] for p in points)
    # The beacon base lies on the measured rear roof strip beyond the label.
    assert -2.48 < min(p[1] for p in points) < max(p[1] for p in points) < roof.GetMax()[1]
    assert mesh.GetPrim().IsA(UsdGeom.Mesh) and len(points) == 16
    lens = UsdShade.MaterialBindingAPI(mesh.GetPrim().GetChild('Lens'))
    status = mesh.GetPrim().GetAttribute('smartPort:dispatchBeacon')

    def check(mode):
        assert status.Get() == mode
        material = lens.ComputeBoundMaterial()[0]
        assert material.GetPrim().GetName() == mode
        surface = UsdShade.Shader.Get(stage, material.GetPath().AppendChild('Surface'))
        return surface.GetInput('emissiveColor').Get()

    assert check('Off') == Gf.Vec3f(0.)
    order = dict(id='001', status='queued', vehicle='AIV01')
    traffic = dict(status='running', job_batch=dict(orders=[order]), devices=[])
    lamp.update(traffic, {}, {}, {})
    assert check('Waiting')[0] > check('Waiting')[1] > 0

    order['status'] = 'running'
    row = dict(id='AIV01', role='AIV', online=True, status='running', commandId='11',
               orderId='001', requested_progress=.6, progress=.5)
    traffic['devices'] = [row]
    lamp.update(traffic, {'AIV01': '前车等待'}, {'11': .5}, {})
    check('Waiting')
    lamp.update(traffic, {}, {'11': .5}, {})
    assert check('Working')[1] > check('Working')[0] > 0

    start = UsdGeom.XformCache().GetLocalToWorldTransform(mesh.GetPrim()).Transform(Gf.Vec3d(points[0]))
    offset = Gf.Vec3d(17., 2., 0.)
    fleet.move('AIV01', fleet.yard_deck + offset, fleet.yard_heading)
    end = UsdGeom.XformCache().GetLocalToWorldTransform(mesh.GetPrim()).Transform(Gf.Vec3d(points[0]))
    assert (end - start - offset).GetLength() < 1e-8
    assert mesh.GetPointsAttr().Get() == points

    row['status'] = 'done'
    lamp.update(traffic, {}, {'11': 1.}, {})
    check('Waiting')
    traffic['devices'].append(dict(id='RTG01', role='RTG', online=True, status='running', orderId='001'))
    lamp.update(traffic, {}, {}, {})
    check('Working')
    traffic['status'] = 'paused'
    lamp.update(traffic, {}, {}, {})
    check('Waiting')
    order['status'] = 'completed'
    lamp.update(traffic, {}, {}, {})
    assert check('Off') == Gf.Vec3f(0.)


def test_external_truck_signals_gate_travel_handoff_wait_and_idle():
    pytest.importorskip('pxr.Usd')
    from waigaoqiao_iecs_truck_beacons import dispatch_beacon_states

    order = dict(id='001', status='running', external_vehicle='EXT-001')
    state = dict(job_batch=dict(orders=[order]), gate_motions={
        '001': dict(leg='entry', done=False, progress=.3, requested_progress=.4)})
    assert dispatch_beacon_states(state, {}, {}, {('001', 'entry'): .3}) == {'EXT-001': 'Working'}
    assert dispatch_beacon_states(state, {'EXT-001': '入口等待'}, {}, {('001', 'entry'): .3}) == {'EXT-001': 'Waiting'}
    state['gate_motions']['001'].update(done=True, progress=1.)
    assert dispatch_beacon_states(state, {}, {}, {}) == {'EXT-001': 'Waiting'}
    order['status'] = 'completed'
    assert dispatch_beacon_states(state, {}, {}, {}) == {}
