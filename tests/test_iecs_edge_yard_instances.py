"""Compare batched yard motion against the original surveyed RTG mesh coordinates."""
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'omniverse/scripts'))


def test_30_instances_preserve_cad_materials_strokes_and_all_cable_endpoints():
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import Gf, Sdf, Tf, UsdGeom, UsdShade
    from waigaoqiao_iecs_edge_rtgs import EdgeYardInstances
    from waigaoqiao_iecs_yard import survey_yard_sites

    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    sites = [site for site in survey_yard_sites(stage) if site.rig is not None][:30]
    layer = Sdf.Layer.CreateAnonymous('yard_instances_test.usda')
    layers = stage.GetSessionLayer().subLayerPaths
    layers.insert(0, layer.identifier)
    first_notice = []
    def inspect_publication(_notice, sender):
        if first_notice:
            return
        inst = UsdGeom.PointInstancer.Get(sender, '/World/WaigaoqiaoEdgeFleet/YardRTGs')
        if inst:
            first_notice.append((len(inst.GetPositionsAttr().Get() or ()), len(inst.GetProtoIndicesAttr().Get() or ()),
                                 len(inst.GetPrototypesRel().GetTargets()), len(inst.GetExtentAttr().Get() or ())))
    listener = Tf.Notice.Register(Usd.Notice.ObjectsChanged, inspect_publication, stage)
    parked_model = Sdf.Reference('', '/SurveyYardRTGModel')
    try:
        yard = EdgeYardInstances(stage, layer, '/World/WaigaoqiaoEdgeFleet')
        for i, site in enumerate(sites, 1):
            yard.mount(f'RTG{i:02}', site)
            assert not stage.GetPrimAtPath(yard.path)
            rig = stage.GetPrimAtPath(site.rig)
            assert rig.IsInstance() and rig.GetChild('Structure').IsActive() and rig.GetChild('Tires').IsActive()
        yard.ready()
        assert first_notice == [(180, 180, 6, 2)]
        inst = yard.inst
        prototypes = [stage.GetPrimAtPath(path) for path in inst.GetPrototypesRel().GetTargets()]
        assert len(sites) == 30 and len(prototypes) == 6
        for site in sites:
            rig = stage.GetPrimAtPath(site.rig)
            assert rig and not rig.IsInstance() and parked_model not in rig.GetMetadata('references').GetAppliedItems()
            for name in ('Structure', 'Tires'):
                assert not rig.GetChild(name).IsActive()
            assert all(not UsdGeom.Mesh(prim).GetFaceVertexCountsAttr().Get()
                       for prim in Usd.PrimRange(rig) if prim.IsA(UsdGeom.Mesh))
        drawable = [{p.GetName() for p in proto.GetAllChildren() if p.GetName() != 'Materials'} for proto in prototypes]
        assert drawable == [{'Structure', 'Tires'}, {'Trolley'}, {'Spreader', 'LockCalibration'},
                            {'Ropes'}, {'Ropes'}, {'Ropes'}]
        textures = set()
        for proto in prototypes:
            assert not proto.GetMetadata('references')
            for part in proto.GetAllChildren():
                refs = part.GetMetadata('references').GetAppliedItems()
                assert len(refs) == 1 and refs[0].primPath == Sdf.Path('/SurveyYardOperatingRTGModel').AppendChild(part.GetName())
            for shader in Usd.PrimRange(proto.GetChild('Materials')):
                file = shader.GetAttribute('inputs:file')
                if file and file.Get():
                    texture = Path(file.Get().resolvedPath)
                    assert texture.is_file()
                    textures.add(texture.name)
        assert len(textures) == 12
        assert inst.GetPrim().GetRelationship('iecs:pickTargets').GetTargets() == [site.rig for site in sites]
        meshes = [p for proto in prototypes for p in Usd.PrimRange(proto) if p.IsA(UsdGeom.Mesh)]
        for mesh in meshes:
            for subset in UsdGeom.Subset.GetAllGeomSubsets(UsdGeom.Mesh(mesh)):
                assert UsdShade.MaterialBindingAPI(subset).ComputeBoundMaterial()[0]
        structures = (prototypes[0].GetChild('Structure'), prototypes[0].GetChild('Tires'),
                      prototypes[1].GetChild('Trolley'), prototypes[2].GetChild('Spreader').GetChild('Body'))
        assert [len(UsdGeom.Mesh(p).GetPointsAttr().Get()) for p in structures] == [97593, 9784, 18364, 50695]
        assert all(prototypes[2].GetChild('Spreader').GetChild(f'LockHead_{n}') for n in range(1, 5))
        cables = [UsdGeom.Mesh(proto.GetChild('Ropes')) for proto in prototypes[3:]]
        vertices = [set(mesh.GetFaceVertexIndicesAttr().Get()) for mesh in cables]
        assert set.union(*vertices) == set(range(96))
        assert sum(len(mesh.GetFaceVertexCountsAttr().Get()) for mesh in cables) == 48
        points = cables[0].GetPointsAttr().Get()
        cache = UsdGeom.XformCache()
        for use_hints in (False, True):
            camera = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render'], useExtentsHint=use_hints)
            for site in sites:
                target = stage.GetPrimAtPath(site.rig.AppendChild('Operating'))
                bounds = camera.ComputeWorldBound(target).ComputeAlignedRange()
                assert not bounds.IsEmpty() and bounds.GetSize()[2] > 20.
        for axes in [(0., 0., 0.), (.3, .7, 1.), (1., 1., .5)]:
            with Sdf.ChangeBlock():
                for index in range(len(sites)):
                    yard.move(f'RTG{index+1:02}', *axes)
                yard.flush()
            matrices = inst.ComputeInstanceTransformsAtTime(Usd.TimeCode.Default(), Usd.TimeCode.Default())
            assert len(matrices) == len(sites) * 6
            for index, site in enumerate(sites):
                rig = cache.GetLocalToWorldTransform(stage.GetPrimAtPath(site.rig))
                frame = Gf.Vec3d(0., site.station + 2.*axes[0], 0.)
                carriage = frame + Gf.Vec3d(3.*axes[1], 0., 0.)
                lift = 1.5 * axes[2]
                first = index * 6
                for part, delta in enumerate((frame, carriage, carriage + Gf.Vec3d(0., 0., lift))):
                    point = Gf.Vec3d(10., 2., 21.)
                    assert Gf.IsClose(matrices[first+part].Transform(point), rig.Transform(point + delta), .0002)
                for part, used in enumerate(vertices, first+3):
                    for vertex in used:
                        point = Gf.Vec3d(points[vertex])
                        expected = point + carriage + Gf.Vec3d(0., 0., lift if point[2] < 18. else 0.)
                        assert Gf.IsClose(matrices[part].Transform(point), rig.Transform(expected), .0002)
    finally:
        listener.Revoke()
        layers.remove(layer.identifier)
    assert not stage.GetPrimAtPath('/World/WaigaoqiaoEdgeFleet')
    for site in sites:
        rig = stage.GetPrimAtPath(site.rig)
        assert rig.IsInstance() and parked_model in rig.GetMetadata('references').GetAppliedItems()
        assert rig.GetChild('Structure').IsActive() and rig.GetChild('Tires').IsActive()


def test_live_girder_name_inherits_the_edge_gantry_each_frame(tmp_path, monkeypatch):
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import Sdf, UsdGeom
    import port_equipment_labels as labels
    from waigaoqiao_iecs_edge_rtgs import EdgeYardInstances
    from waigaoqiao_iecs_yard import survey_yard_sites
    from webrtc_device_store import DeviceStore

    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    monkeypatch.setattr(labels, '_texture', lambda *_: tmp_path/'test_texture.png')
    overlay = labels.EquipmentLabels(stage, DeviceStore(tmp_path/'devices.db'))
    try:
        overlay.refresh()
        site = next(s for s in survey_yard_sites(stage) if s.rig)
        old = labels.FLEET_LABELS + '/' + site.rig.name + '/GirderNames'
        assert stage.GetPrimAtPath(old)
        layer = Sdf.Layer.CreateAnonymous('moving_girder_test.usda')
        layers = stage.GetSessionLayer().subLayerPaths
        layers.insert(0, layer.identifier)
        try:
            yard = EdgeYardInstances(stage, layer, '/World/WaigaoqiaoEdgeFleet')
            anchor = yard.mount('RTG01', site)
            yard.ready()
            overlay.refresh()
            assert not stage.GetPrimAtPath(old)
            painted = stage.GetPrimAtPath(anchor + '/' + labels.MARKER + '/GirderNames')
            assert painted and painted.GetAttribute('smartPort:label').Get()
            for axis in (.3, 1., .2):
                yard.move('RTG01', axis, .2, .4)
                cache = UsdGeom.XformCache()
                assert cache.GetLocalToWorldTransform(painted) == cache.GetLocalToWorldTransform(stage.GetPrimAtPath(anchor))
        finally:
            layers.remove(layer.identifier)
        overlay.refresh()
        assert stage.GetPrimAtPath(old) and not stage.GetPrimAtPath(anchor + '/' + labels.MARKER)
    finally:
        overlay.close()


def test_prepared_native_operating_instance_is_replaced_and_restored():
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import Sdf, UsdGeom
    from waigaoqiao_iecs_edge_rtgs import EdgeYardInstances
    from waigaoqiao_iecs_yard import OPERATING_ASSET, OPERATING_MODEL, survey_yard_sites

    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    site = next(s for s in survey_yard_sites(stage) if s.rig)
    layers = stage.GetSessionLayer().subLayerPaths
    setup = Sdf.Layer.CreateAnonymous('prepared_yard_test.usda')
    layers.insert(0, setup.identifier)
    try:
        with Usd.EditContext(stage, setup):
            rig = stage.GetPrimAtPath(site.rig)
            rig.SetInstanceable(False)
            model = UsdGeom.Xform.Define(stage, site.rig.AppendChild('Operating')).GetPrim()
            model.GetReferences().AddReference(OPERATING_ASSET.as_posix(), OPERATING_MODEL)
            model.CreateAttribute('smartPort:preparedOperatingModel', Sdf.ValueTypeNames.Bool).Set(True)
            model.SetInstanceable(True)
        assert model.IsInstance() and model.GetChild('Tires').IsActive()
        session = Sdf.Layer.CreateAnonymous('prepared_yard_run.usda')
        layers.insert(0, session.identifier)
        try:
            yard = EdgeYardInstances(stage, session, '/World/WaigaoqiaoEdgeFleet')
            yard.mount('RTG01', site)
            assert model.IsInstance()
            yard.ready()
            assert not model.IsInstance()
            for name in ('Structure', 'Tires', 'Spreader', 'Trolley', 'Ropes'):
                assert not model.GetChild(name).IsActive()
            assert model.GetChild('SelectionBounds')
        finally:
            layers.remove(session.identifier)
        assert model.IsInstance() and model.GetChild('Tires').IsActive()
    finally:
        layers.remove(setup.identifier)
