"""Exercise all 76 edge endpoints against the composed, surveyed Kit scene."""
from collections import Counter
from pathlib import Path
import sys
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'services'), str(ROOT/'omniverse/scripts'),
                str(ROOT/'omniverse/extensions/smartport.agent_panel')]


def test_scene_timing_counts_only_updates_with_new_poses():
    pytest.importorskip('pxr.Usd')
    from waigaoqiao_iecs_edge_fleet import _scene_timing

    assert _scene_timing([])['samples'] == 0
    frames = [(1., .1, 0), (1.01, 2., 76), (1.02, .1, 0), (1.04, 3., 75)]
    assert _scene_timing(frames) == dict(update_fps=75., updated_fps=50., p95_frame_ms=20.,
                                        p95_apply_ms=3., max_frame_ms=20., window_s=.04,
                                        samples=4, last_changed=75)


def test_parked_and_job_cranes_share_thicker_wire_and_bogie_details():
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import Sdf, UsdGeom
    from waigaoqiao_iecs_edge_rtgs import EdgeYardInstances
    from waisi_crane_detail import RTG_DIAMETER_M, STS_DIAMETER_M

    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    for crane in stage.GetPrimAtPath('/World/ImportedCranes').GetChildren():
        assert crane.GetChild('BogieGuards').IsDefined()
        cable = crane.GetChild('HongKongSpreader').GetChild('SuspensionCables')
        assert cable.GetAttribute('widths').Get()[0] == pytest.approx(STS_DIAMETER_M * 1000)
    operating = '/World/SurveyYardRTGs/RTG_4C/Operating'
    for parent in ('/SurveyYardCompactRTGModel', '/SurveyYardRTGModel', operating):
        structure = stage.GetPrimAtPath(parent+'/Structure')
        assert structure.GetChild('BogieGuards').IsDefined() or structure.GetChild('BogieGuards').IsAbstract()
    wire = stage.GetPrimAtPath(operating+'/Ropes').GetAttribute('points').Get()
    for start in range(0, len(wire), 6):
        assert (wire[start]-wire[start+3]).GetLength() == pytest.approx(RTG_DIAMETER_M, abs=.00001)
    fleet = EdgeYardInstances(stage, Sdf.Layer.CreateAnonymous(), '/World/WaigaoqiaoEdgeFleet', iso20=True)
    gears = fleet.authoring.GetPrimAtPath(fleet.path.AppendPath('Frame/BogieGuards'))
    assert gears.IsDefined() and not gears.IsAbstract() and gears.IsA(UsdGeom.Mesh)
    for i in range(len(fleet.cable_ends)):
        mesh = fleet.authoring.GetPrimAtPath(fleet.path.AppendPath(f'Cables{i+1}/Ropes'))
        assert mesh.GetAttribute('points').Get() == wire


@pytest.mark.parametrize('iso20', [True, False])
def test_rtg_reeving_terminates_on_actual_sheaves_and_trolley_at_full_stroke(iso20):
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import Gf, Sdf, UsdGeom
    from types import SimpleNamespace
    from waigaoqiao_iecs_edge_rtgs import EdgeYardInstances
    from rtg_cad_telescope import LOCK_PITCH

    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    fleet = EdgeYardInstances(stage, stage.GetSessionLayer(), '/World/WaigaoqiaoEdgeFleet', iso20=iso20)
    site = SimpleNamespace(rig=Sdf.Path('/World/SurveyYardRTGs/RTG_4C'), station=1.)
    fleet.mount('yard', site)
    fleet.ready()
    root = stage.GetPrimAtPath(fleet.path)
    trolley = UsdGeom.Mesh(root.GetChild('Trolley').GetChild('Trolley'))
    body = root.GetChild('Spreader').GetChild('Spreader').GetChild('Body')
    sheaves = [Gf.Vec3d(p) for p in body.GetAttribute('points').Get() if p[2] > 15.45]
    assert max(abs(p[1]-fleet.datum[1]) for p in sheaves) == pytest.approx(2.169, abs=.001)
    if iso20:
        seats = [seat[1] for _, seat, _ in fleet.lock_heads]
        assert max(seats) - min(seats) == pytest.approx(LOCK_PITCH[20], abs=.002)

    # The drum cable exits lie inside the CAD faces, not at their vertices.
    # Project to the actual triangle fan to obtain fixed upper anchors.
    vertices = [Gf.Vec3d(p) for p in trolley.GetPointsAttr().Get()]
    indices = trolley.GetFaceVertexIndicesAttr().Get()
    faces = []
    start = 0
    for count in trolley.GetFaceVertexCountsAttr().Get():
        face = indices[start:start+count]
        if count >= 3 and max(vertices[i][2] for i in face) > 19.6:
            faces.extend((vertices[face[0]], vertices[face[i]], vertices[face[i+1]])
                         for i in range(1, count-1))
        start += count

    def drum_anchor(point):
        for a, b, c in faces:
            u, v, w = b-a, c-a, point-a
            n = Gf.Cross(u, v)
            area = Gf.Dot(n, n)
            if area < 1e-14 or abs(Gf.Dot(w, n)) > .0001 * area**.5:
                continue
            x = Gf.Dot(Gf.Cross(w, v), n)/area
            y = Gf.Dot(Gf.Cross(u, w), n)/area
            if min(x, y, 1.-x-y) >= -.0001:
                return a + x*u + y*v
        pytest.fail(f'Missing trolley attachment at {point}')

    anchors = []
    for i in range(len(fleet.cable_ends)):
        mesh = UsdGeom.Mesh(root.GetChild(f'Cables{i+1}').GetChild('Ropes'))
        points = mesh.GetPointsAttr().Get()
        # Each prototype draws only the indexed ropes for its winch height.
        for offset in sorted({idx//12 * 12 for idx in mesh.GetFaceVertexIndicesAttr().Get()}):
            top, bottom = [sum((Gf.Vec3d(p) for p in points[j:j+6]), Gf.Vec3d(0.))/6.
                           for j in (offset, offset+6)]
            wheel = min(sheaves, key=lambda p: (p-bottom).GetLength())
            anchors.append((3+i, top, bottom, drum_anchor(top), wheel))
    assert len(anchors) == 8
    t = Usd.TimeCode.Default()
    for shift, cross, lift in ((0., 0., 0.), (-40., -10.5, -13.), (40., 7.8, 2.)):
        fleet.move_metres('yard', shift, cross, lift, 90.)
        fleet.flush()
        matrices = fleet.inst.ComputeInstanceTransformsAtTime(t, t)
        for index, top, bottom, drum, wheel in anchors:
            assert Gf.IsClose(matrices[index].Transform(top), matrices[1].Transform(drum), .0005)
            assert Gf.IsClose(matrices[index].Transform(bottom), matrices[2].Transform(wheel), .0005)


def test_detailed_quay_fleet_copies_complete_cached_gear_with_materials():
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import Gf, Sdf, Tf, UsdGeom, UsdShade
    from types import SimpleNamespace
    from smartport.agent_panel import imported_sts
    from waigaoqiao_iecs_edge_fleet import EdgeMotionScene
    from waigaoqiao_iecs_quay_instances import QuayPointFleet

    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    layer = Sdf.Layer.CreateAnonymous()
    layers = stage.GetSessionLayer().subLayerPaths
    layers.insert(0, layer.identifier)
    try:
        root = stage.GetPrimAtPath('/World/ImportedCranes')
        original_parts = root.GetChild('STS_01').GetRelationship('sts:trolleyParts').GetTargets()
        original_children = [child.GetPath() for child in root.GetChild('STS_01').GetChildren()]
        fleet = QuayPointFleet(stage, layer, root.GetChild('STS_01'), detailed_hoist=True)
        changes = []
        listener = Tf.Notice.Register(Usd.Notice.ObjectsChanged, lambda notice, sender: changes.append(notice), stage)
        actors = [fleet.add(root.GetChild(name), index) for index, name in enumerate(imported_sts.CRANES)]
        assert 1 <= len(fleet.parts.head_cache) < 16
        assert not changes
        assert not stage.GetPrimAtPath(actors[0].spreader.root.GetPath().AppendChild('TelescopicGear'))
        fleet.finish()
        assert len(changes) == 1
        for index in range(1, 5):
            paths = [actor.spreader.root.GetPath().AppendPath(f'TelescopicGear/Twistlock_{index}/Head')
                     for actor in actors]
            meshes = [UsdGeom.Mesh(stage.GetPrimAtPath(path)) for path in paths]
            assert all(mesh and mesh.GetPointsAttr().Get() for mesh in meshes)
            assert meshes[0].GetPointsAttr().Get() == meshes[1].GetPointsAttr().Get()
            assert all(UsdShade.MaterialBindingAPI(mesh.GetPrim()).ComputeBoundMaterial()[0] for mesh in meshes)
        for actor in actors:
            before = actor.spreader.roof_points()
            gantry, trolley, hoist = (actor.state[axis] for axis in ('gantry', 'trolley', 'hoist'))
            actor.set_axes(gantry + 2., trolley + 3., hoist - 1.)
            after = actor.spreader.roof_points()
            delta = actor.gantry * 2. + actor.trolley * 3. - Gf.Vec3d(0., 0., 1.)
            assert all(Gf.IsClose(end - start, delta, .0001) for start, end in zip(before, after))
            actor.spreader.apply(90., 20)
            pin = stage.GetPrimAtPath(actor.spreader.root.GetPath().AppendPath('TelescopicGear/Twistlock_1/Head'))
            assert pin.GetAttribute('xformOp:rotateY').Get() == pytest.approx(90.)
            crane = stage.GetPrimAtPath(actor.path)
            assert crane.GetAttribute('sts:gantryPosition').Get() == pytest.approx(gantry + 2.)
        fleet.flush()
        cable = UsdGeom.PointInstancer.Get(stage, '/World/WaigaoqiaoEdgeFleet/Quay/Cables')
        drawn = cable.ComputeInstanceTransformsAtTime(Usd.TimeCode.Default(), Usd.TimeCode.Default())
        assert len(drawn) == 64
        for actor in actors:
            gantry, trolley, hoist = (actor.state[axis] for axis in ('gantry', 'trolley', 'hoist'))
            cart = actor.gantry * (gantry + 2.) + actor.trolley * (trolley + 3.)
            raised = Gf.Vec3d(0., 0., hoist - 1. - actor.home)
            for index in range(4):
                transform = drawn[actor.index * 4 + index]
                assert Gf.IsClose(transform.Transform(Gf.Vec3d(0., 0., 0.)),
                                  actor.ends[index * 2] + cart + raised, .0002)
                assert Gf.IsClose(transform.Transform(Gf.Vec3d(0., 0., 1.)),
                                  actor.ends[index * 2 + 1] + cart, .0002)
        actors[0].set_axes(*[v + d for v, d in zip(actors[0].last_axes, (0., 1., 0.))])
        assert not fleet.groups['Cables'].shape_dirty
        assert {k for k, v in fleet.groups.items() if v.pose_dirty} == {'Trolley', 'Cables'}
        fleet.flush()
        assert not any(g.pose_dirty or g.shape_dirty for g in fleet.groups.values())
    finally:
        listener.Revoke()
        EdgeMotionScene.close(SimpleNamespace(stage=stage, layer=layer))
    assert not stage.GetPrimAtPath('/World/ImportedCranes/STS_01/HongKongSpreader/spreader/TelescopicGear')
    assert layer.identifier not in stage.GetSessionLayer().subLayerPaths
    assert root.GetChild('STS_01').GetRelationship('sts:trolleyParts').GetTargets() == original_parts
    assert [child.GetPath() for child in root.GetChild('STS_01').GetChildren()] == original_children


def test_every_quay_render_group_matches_its_device_anchors_and_suspension_ends():
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import Gf, Sdf, UsdGeom
    from smartport.agent_panel import imported_sts
    from waigaoqiao_iecs_quay_instances import QUAY, QuayPointFleet

    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    layer = Sdf.Layer.CreateAnonymous()
    layers = stage.GetSessionLayer().subLayerPaths
    layers.insert(0, layer.identifier)
    timecode = Usd.TimeCode.Default()
    try:
        root = stage.GetPrimAtPath('/World/ImportedCranes')
        fleet = QuayPointFleet(stage, layer, root.GetChild('STS_01'))
        with Usd.EditContext(stage, layer):
            badge = UsdGeom.Xform.Define(stage, root.GetChild('STS_01').GetPath().AppendChild('SmartPortEquipmentLabels'))
        # No partial PointInstancer may reach the render delegate during setup.
        assert not stage.GetPrimAtPath(QUAY)
        anchors, cable_ends = [], []
        for index, name in enumerate(imported_sts.CRANES):
            crane = root.GetChild(name)
            rig = crane.GetChild('HongKongSpreader')
            chosen = next(p for p in crane.GetRelationship('sts:trolleyParts').GetTargets() if p != rig.GetPath())
            trolley = stage.GetPrimAtPath(chosen)
            relative = UsdGeom.XformCache().ComputeRelativeTransform(trolley, crane)[0]
            values = dict(gantry=1.+index*.02, trolley=3.75-index*.03,
                          hoist=crane.GetAttribute('sts:hoistHome').Get()-1.-index*.02)
            original = imported_sts.Controller(stage, name)
            try:
                original.command(**values)
                original.tick(100.)
                cache = UsdGeom.XformCache()
                for group, part, rest in (('Gantry', crane, Gf.Matrix4d(1)), ('Trolley', trolley, relative),
                                          ('Hoist', rig.GetChild('spreader'), Gf.Matrix4d(1))):
                    anchors.append((group, index, rest, cache.GetLocalToWorldTransform(part)))
                cable = rig.GetChild('SuspensionCables')
                pose = cache.GetLocalToWorldTransform(cable)
                cable_ends.extend((index*4+i//2, i%2, pose.Transform(Gf.Vec3d(p)))
                                  for i,p in enumerate(cable.GetAttribute('points').Get()))
            finally:
                original.close()
            actor = fleet.add(crane, index)
            actor.set_axes(*values.values())
            assert sum(1 for _ in Usd.PrimRange(crane)) == (5 if index == 0 else 4)
            assert not UsdGeom.BBoxCache(timecode, ['default','render']).ComputeWorldBound(crane).GetRange().IsEmpty()
        assert not stage.GetPrimAtPath(QUAY)
        fleet.finish()
        fleet.flush()
        assert badge.GetPrim().IsActive()
        draws = {}
        for group in fleet.groups:
            inst = UsdGeom.PointInstancer.Get(stage, QUAY+'/'+group)
            assert len(inst.GetOrientationsAttr().Get()) == len(inst.GetOrientationsfAttr().Get())
            draws[group] = inst.ComputeInstanceTransformsAtTime(timecode, timecode)
        # Kit renders the cable as a mesh instance, while its centreline
        # retains the calibrated 0..1 endpoints used by the pose calculation.
        cable_inst = UsdGeom.PointInstancer.Get(stage, QUAY+'/Cables')
        prototype = UsdGeom.Mesh(stage.GetPrimAtPath(cable_inst.GetPrototypesRel().GetTargets()[0]))
        assert prototype and prototype.GetSubdivisionSchemeAttr().Get() == UsdGeom.Tokens.none
        color = UsdGeom.PrimvarsAPI(prototype).GetPrimvar('displayColor')
        assert color.GetInterpolation() == UsdGeom.Tokens.uniform and len(color.Get()) == 8
        assert len(set(tuple(value) for value in color.Get())) == 1
        points = prototype.GetPointsAttr().Get()
        assert len(points) == 16 and len(prototype.GetFaceVertexCountsAttr().Get()) == 8
        assert {p[2] for p in points} == {0., 1.}
        assert max(abs(p[0]) for p in points) == pytest.approx(.040)
        for group, index, local, expected in anchors:
            base = fleet.parts.library.GetAttributeAtPath('/'+group+'.iecs:bakedBasis').default
            observed = local * base * draws[group][index]
            assert Gf.IsClose(observed, expected, .0002), (group, index)
        for index, end, expected in cable_ends:
            assert Gf.IsClose(draws['Cables'][index].Transform(Gf.Vec3d(0., 0., end)), expected, .0002)
            assert draws['Cables'][index].TransformDir(Gf.Vec3d.XAxis()).GetLength() == pytest.approx(1.)
    finally:
        layers.remove(layer.identifier)


def test_all_76_edge_encoders_drive_separate_visible_scene_assets_and_restore():
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import Gf, UsdGeom
    from iecs_motion_fleet import MotionFleet, local_request
    from waigaoqiao_iecs_edge_fleet import GROUPS, SurveyEdgeFleetRuntime
    from waigaoqiao_iecs_yard import _visible_geometry

    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    layers = list(stage.GetSessionLayer().subLayerPaths)
    original = stage.GetRootLayer().ExportToString()
    runtime = SurveyEdgeFleetRuntime(stage, subscribe=False, fleet=MotionFleet(port=0, first_device_port=0))
    def poses(devices):
        cache = UsdGeom.XformCache()
        return {d['id']: cache.GetLocalToWorldTransform(stage.GetPrimAtPath(d['scene_path'])).ExtractTranslation()
                for d in devices}
    try:
        assert runtime.cached['speed'] == 10
        runtime.process({'action': 'speed', 'value': 5})
        assert runtime.cached['speed'] == 5
        runtime.process({'action': 'speed', 'value': 10})
        runtime.advance(.01)
        devices = runtime.external.snapshot()['fleet_76']['devices']
        assert runtime.external.snapshot()['fleet_76']['moving'] == 76
        assert Counter(d['role'] for d in devices) == GROUPS
        assert len({d['scene_path'] for d in devices}) == len({d['port'] for d in devices}) == 76
        quay = stage.GetPrimAtPath('/World/WaigaoqiaoEdgeFleet/Quay')
        assert list(map(str, quay.GetRelationship('iecs:pickTargets').GetTargets())) == [
            d['scene_path'] for d in devices if d['role'] == 'STS']
        for group, expected_count in (('Gantry', 16),('Trolley', 16),('Hoist', 16),('Cables', 64)):
            drawable = UsdGeom.PointInstancer(quay.GetChild(group))
            assert len(drawable.GetPrototypesRel().GetTargets()) == 1
            assert list(drawable.GetIdsAttr().Get()) == list(range(expected_count))
        assert all(UsdGeom.Imageable(stage.GetPrimAtPath(d['scene_path'])).ComputeVisibility() != UsdGeom.Tokens.invisible
                   for d in devices)
        first = poses(devices)
        time.sleep(.25)
        runtime.advance(.25)
        second = poses(devices)
        timing = local_request(runtime.fleet.port, '/state')['scene_timing']
        assert timing['updated_fps'] > 0 and timing['last_changed'] > 0
        assert 0 <= timing['age_s'] < 4
        assert Counter(d['role'] for d in devices if (second[d['id']] - first[d['id']]).GetLength() > .001) == GROUPS
        sections = list(runtime.scene.sections.values())
        for i, (base, stroke, _) in enumerate(sections):
            assert all((base + stroke * .5 - other - other_stroke * .5).GetLength() >= 52.99
                       for other, other_stroke, _ in sections[:i])
        bodies = [stage.GetPrimAtPath(d['scene_path'] + '/Body') for d in devices if d['role'] == 'AIV']
        assert all(body.IsInstance() and _visible_geometry(body) for body in bodies)
        # A command to a single truck must hold its visual pose without stopping its neighbour.
        truck = next(d for d in devices if d['id'] == 'AIV01')
        local_request(truck['port'], '/process', {'action':'pause', 'id':truck['id']})
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            snapshot = runtime.fleet.snapshot()
            if any(d['id'] == truck['id'] and d['status'] == 'paused' for d in snapshot['devices']):
                break
            time.sleep(.02)
        assert snapshot['moving'] == 75
        assert snapshot['sampling']['last_round_successes'] == 76
        runtime.advance(.01)
        held = poses(devices)
        time.sleep(.12)
        runtime.advance(.12)
        current = poses(devices)
        assert held['AIV01'] == current['AIV01']
        assert held['AIV02'] != current['AIV02']
    finally:
        runtime.close()
    assert list(stage.GetSessionLayer().subLayerPaths) == layers
    assert stage.GetRootLayer().ExportToString() == original
    assert not stage.GetPrimAtPath('/World/WaigaoqiaoEdgeFleet')
