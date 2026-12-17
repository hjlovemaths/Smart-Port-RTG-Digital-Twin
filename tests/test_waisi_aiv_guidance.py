"""Exercise the Kit road meshes with real USD notices, without opening a live session."""

from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

pytest.importorskip('pxr.Usd')
from pxr import Gf, Sdf, Tf, Usd, UsdGeom, UsdShade

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / directory) for directory in (
    'services', 'omniverse/scripts', 'blender', 'omniverse/extensions/smartport.agent_panel')]
from waigaoqiao_iecs_batch import RouteLeg
from waigaoqiao_iecs_edge_traffic import EdgeRoadTraffic, RoadProgress
from waigaoqiao_iecs_quay_detour import DetourLeg
from waigaoqiao_iecs_routes import LANE_INDEX_CELL
from build_waigaoqiao_ground import quay_coordinates
from waisi_aiv_guidance import AivGuidance
from waisi_aiv_inspector import AivInspector, LAYERS


@pytest.fixture
def road():
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageMetersPerUnit(stage, 1.)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    camera = UsdGeom.Camera.Define(stage, '/Camera')
    transform = camera.AddTransformOp()
    viewport = SimpleNamespace(camera_path='/Camera', resolution=(1920, 1080))
    layer = Sdf.Layer.CreateAnonymous()
    stage.GetSessionLayer().subLayerPaths.insert(0, layer.identifier)
    with Usd.EditContext(stage, layer):
        UsdGeom.Xform.Define(stage, '/World/Fleet')
    trucks = SimpleNamespace(root='/World/Fleet', vehicles={
        'AIV01': dict(floor=(10., 20., 2.121), heading=0., deck_height=2.076)})
    # The real surveyed route crosses joins at -.035 and -.012, below the asphalt.
    leg = RouteLeg([(10. + i*8., 20., z, 0.) for i, z in enumerate((.045, -.035, -.012, .005, .045))])
    traffic = EdgeRoadTraffic(reserve_legs=True)
    progress = RoadProgress(('AIV', 'move'))
    traffic.progress['AIV01'] = progress
    job = dict(id='order', status='running', vehicle='AIV01', steps=[
        dict(device='AIV01', command_id='move', operation='approach', target_device='STS01', status='sent')])
    batch = dict(run_id='wave', orders=[job])
    row = dict(id='AIV01', role='AIV', machType='AIV', online=True, runId='wave', orderId='order',
               commandId='move', operation='approach', duration_s=leg.travel_time)
    state = dict(status='running', job_batch=batch, elapsed_s=0., devices=[row])
    scene = SimpleNamespace(stage=stage, layer=layer, trucks=trucks, batch=batch, traffic=traffic,
                            roads=SimpleNamespace(lanes={}, clearance=None, _lane_cells={}),
                            legs={('AIV01', 'STS01'): leg}, scale_profiles={}, loads={}, traffic_wait={},
                            truck_commands={'AIV01': (('wave', 'move'), 'AIV01', 'STS01')},
                            order_station=lambda _, key: key, stage_assignments={}, return_options={}, truck_detours={})
    inspector, guidance = AivInspector(), AivGuidance(scene)

    def tick():
        inspector.update(scene, state)
        guidance.tick(inspector, viewport)

    def visible():
        return {p.GetName() for p in stage.Traverse() if p.IsA(UsdGeom.Mesh)
                and UsdGeom.Imageable(p).ComputeVisibility() != UsdGeom.Tokens.invisible}

    def mesh(style):
        return UsdGeom.Mesh.Get(stage, guidance.root + '/' + style)

    return SimpleNamespace(stage=stage, scene=scene, state=state, job=job, guidance=guidance,
                           transform=transform, progress=progress, tick=tick, mesh=mesh, visible=visible)


def test_ground_ribbon_clears_road_paint_and_lives_only_in_the_session(road):
    original = road.stage.GetRootLayer().ExportToString()
    road.progress.admitted = True
    road.guidance.configure('AIV01', timers=False)
    road.tick()
    assert road.visible() == {'granted', 'granted_edge'}
    for name in road.visible():
        mesh = road.mesh(name)
        assert UsdGeom.PrimvarsAPI(mesh).GetPrimvar('doNotCastShadows').Get()
        assert mesh.GetSubdivisionSchemeAttr().Get() == UsdGeom.Tokens.none
        assert UsdShade.MaterialBindingAPI(mesh.GetPrim()).ComputeBoundMaterial()[0]
        vertices = mesh.GetPointsAttr().Get()
        assert all(.082 < p[2] < .115 for p in vertices)
        assert mesh.GetExtentAttr().Get() == UsdGeom.PointBased.ComputeExtent(vertices)
    assert road.stage.GetRootLayer().ExportToString() == original
    road.stage.GetSessionLayer().subLayerPaths.remove(road.scene.layer.identifier)
    assert not road.stage.GetPrimAtPath(road.guidance.root)
    assert road.stage.GetPrimAtPath('/Camera')


def test_camera_orbit_does_not_rewrite_roads_but_permission_changes_do(road):
    road.guidance.configure('AIV01', ['plan', 'granted', 'pending'], timers=False)
    road.tick()
    assert road.visible() == {'plan', 'plan_edge', 'pending', 'pending_edge'}
    writes = set()

    def changed(notice, sender):
        writes.update(str(path) for path in notice.GetChangedInfoOnlyPaths())
        writes.update(str(path) for path in notice.GetResyncedPaths())

    listener = Tf.Notice.Register(Usd.Notice.ObjectsChanged, changed, road.stage)
    try:
        for eye in ((0., -30., 15.), (75., 30., 8.), (-10., 20., 2.5)):
            view = Gf.Matrix4d(1.).SetLookAt(Gf.Vec3d(*eye), Gf.Vec3d(20., 20., 0.), Gf.Vec3d.ZAxis())
            road.transform.Set(view.GetInverse())
            road.tick()
        assert writes and all(path.startswith('/Camera.') for path in writes)
        writes.clear()
        road.progress.admitted = True
        road.tick()
        assert road.visible() == {'plan', 'plan_edge', 'granted_edge', 'granted'}
        assert any('/granted' in path for path in writes)
        assert not any('/plan' in path for path in writes)
    finally:
        listener.Revoke()


def test_toggle_cancel_and_hide_do_not_leave_edges_or_duplicate_meshes(road):
    def choose(key, layers):
        road.guidance.configure(key, layers, timers=False)
        road.tick()
        return road.visible()

    assert choose('AIV01', ['plan', 'pending']) == {'plan', 'plan_edge', 'pending', 'pending_edge'}
    assert choose('AIV01', ['pending']) == {'pending', 'pending_edge'}
    assert not choose('AIV01', [])
    assert choose('AIV01', ['plan']) == {'plan', 'plan_edge'}
    assert not choose('', ['plan'])
    assert choose('AIV01', ['plan']) == {'plan', 'plan_edge'}
    road.guidance.hide()
    assert not road.visible()


def test_seven_layers_keep_their_own_materials_and_can_be_isolated(road):
    scene = road.scene
    x, y = quay_coordinates((10., 20.))
    scene.roads.lanes['road'] = SimpleNamespace(points=[(x, y), (x + 30., y)], length=30.)
    scene.roads.distances = {'road': [0., 30.]}
    scene.roads._lane_allowed = {'road': True}
    tile = (int(x // LANE_INDEX_CELL), int(y // LANE_INDEX_CELL))
    scene.roads._lane_cells[tile] = [('road', 0)]
    scene.trucks.vehicles['AIV02'] = dict(floor=(32., 20., 2.121), heading=0., deck_height=2.076)
    scene.traffic.crossing_owners[road.progress.token, ('AIV', 'other')] = 'AIV02'
    leg = scene.legs['AIV01', 'STS01']
    bypass = RouteLeg([leg.samples[1], (28., 24., .045, 0.), leg.samples[-1]])
    scene.truck_detours['wave', 'move'] = DetourLeg(leg, leg.distances[1], bypass)
    road.progress.admitted = True
    road.progress.egress = RouteLeg(leg.samples[:3]), RouteLeg(leg.samples[2:])

    road.guidance.configure('AIV01', LAYERS, timers=False)
    road.tick()
    assert road.visible() == set(LAYERS) | {key + '_edge' for key in LAYERS if key != 'prediction'}
    bindings = {UsdShade.MaterialBindingAPI(road.mesh(key).GetPrim()).ComputeBoundMaterial()[0].GetPath()
                for key in LAYERS}
    assert len(bindings) == 7
    road.guidance.configure('AIV01', LAYERS, timers=False, transparency=63)
    road.tick()
    for kind in ('granted', 'plan', 'pending', 'detour', 'topology'):
        for name in (kind, kind + '_edge'):
            surface = UsdShade.Shader.Get(road.stage, road.guidance.root + '/Looks/' + name + '/Surface')
            assert surface.GetInput('opacity').Get() == pytest.approx(.37)
            assert not surface.GetInput('emissiveColor').Get().GetLength()
            assert surface.GetInput('ior').Get() == 1.
    road.guidance.configure('AIV01', LAYERS, timers=False, transparency=100)
    road.tick()
    assert road.visible() == {'prediction', 'conflict', 'conflict_edge'}
    for key in LAYERS:
        road.guidance.configure('AIV01', [key], timers=False, transparency=70)
        road.tick()
        assert road.visible() == ({key, key + '_edge'} if key != 'prediction' else {key})


def test_job_completion_run_switch_and_missing_vehicle_clear_stale_routes(road):
    road.guidance.configure('AIV01', ['plan'], timers=False)
    road.tick()
    assert 'plan' in road.visible()
    road.job['status'] = 'completed'
    road.tick()
    assert not road.visible()
    road.job['status'] = 'running'
    road.tick()
    assert 'plan' in road.visible()
    road.scene.batch = {'run_id': 'new-wave'}
    road.tick()
    assert not road.visible()
    road.scene.batch = road.state['job_batch']
    road.tick()
    assert 'plan' in road.visible()
    road.state['devices'].clear()
    road.tick()
    assert not road.visible()


def test_invalid_options_preserve_the_last_valid_selection(road):
    road.guidance.configure('AIV01', ['plan'], timers=False)
    before = road.guidance.state()
    for layers, timers in ((['other'], False), ('plan', False), (['plan'], 'off')):
        with pytest.raises(ValueError):
            road.guidance.configure('AIV01', layers, timers)
        assert road.guidance.state() == before


def test_transparency_is_live_on_all_enabled_bands_and_preserves_regions(road):
    display = road.guidance
    display.configure('AIV01', timers=False)
    road.progress.admitted = True
    road.tick()
    assert display.layers == ('granted',)
    assert road.visible() == {'granted', 'granted_edge'}
    assert display.state()['transparency'] == 70
    display.configure('AIV01', ['granted', 'plan'], timers=False)
    road.tick()
    shaders = {style: UsdShade.Shader.Get(road.stage, display.root + '/Looks/' + style + '/Surface')
               for style in ('plan', 'plan_edge', 'granted_edge', 'granted')}
    for percent in (70, 48, 100, 0, 81):
        display.configure('AIV01', ['granted', 'plan', 'prediction'], timers=False, transparency=percent)
        road.tick()
        for name in shaders:
            assert shaders[name].GetInput('opacity').Get() == pytest.approx(1.-percent/100)
            assert (name in road.visible()) == (percent < 100)
        assert 'prediction' in road.visible()
        orange = UsdShade.Shader.Get(road.stage, display.root + '/Looks/prediction/Surface')
        assert orange.GetInput('opacity').Get() == pytest.approx(.1)
    for invalid in (-1, 101, 2.5, '60', True):
        with pytest.raises(ValueError):
            display.configure('', [], False, invalid)
        assert display.vehicle == 'AIV01' and display.transparency == 81


def test_static_preview_never_creates_a_task_and_clears_on_deselection_or_real_work(road):
    display, scene = road.guidance, road.scene
    batch = scene.batch
    scene.batch = road.state['job_batch'] = None
    scene.scale_profiles = {'AIV01': dict(vehicle_type='aiv')}
    scene.stops = {'AIV01': (10., 20., .045, 0.)}
    points = tuple(quay_coordinates(p) for p in ((10., 20.), (30., 20.)))
    scene.roads._road_options = lambda pose, leaving: (SimpleNamespace(points=points),)
    display.preview_exit('AIV01')
    road.tick()
    assert display.state()['preview'] and 'granted' in road.visible()
    assert not scene.batch and road.state['job_batch'] is None
    palette = ['granted', 'plan', 'pending', 'detour', 'topology']
    display.configure('AIV01', palette, False)
    road.tick()
    samples = {kind: [] for kind in palette}
    display.apply_preview(samples)
    assert all(kind in road.visible() and kind + '_edge' in road.visible() for kind in palette)
    assert samples['granted'][0][0][:2] == pytest.approx((10., 20.))
    assert samples['topology'][0][-1][:2] == pytest.approx((30., 20.))
    for first, second in zip(palette, palette[1:]):
        assert samples[first][0][-1] == samples[second][0][0]
    display.configure('AIV01', ['plan'], False, 69)
    road.tick()
    assert display.state()['preview'] and 'plan' in road.visible()
    display.configure('')
    road.tick()
    assert not display.state()['preview'] and not road.visible()
    display.preview_exit('AIV01')
    road.progress.admitted = True
    scene.batch = road.state['job_batch'] = batch
    road.tick()
    assert not display.state()['preview'] and 'granted' in road.visible()
