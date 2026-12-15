"""Numerically compare the batched quay render asset to the individual surveyed CAD faces."""
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'omniverse/scripts'), str(ROOT/'omniverse/extensions/smartport.agent_panel')]


def test_quay_texture_rebases_against_the_export_and_rejects_invalid_assets(tmp_path):
    Usd = pytest.importorskip('pxr.Usd')
    pytest.importorskip('numpy')
    from pxr import Sdf, UsdShade
    from build_waigaoqiao_edge_quay import copy_material, material_description

    image = tmp_path / 'paint.png'
    image.write_bytes((ROOT/'omniverse/assets/task_truck_lane.png').read_bytes())
    stage = Usd.Stage.CreateNew(str(tmp_path/'source.usda'))
    source = UsdShade.Material.Define(stage, '/Source')
    texture = UsdShade.Shader.Define(stage, '/Source/Paint')
    texture.CreateIdAttr('UsdUVTexture')
    file = texture.CreateInput('file', Sdf.ValueTypeNames.Asset)
    file.Set(Sdf.AssetPath('./paint.png'))
    file.GetAttr().SetColorSpace('raw')
    output = tmp_path/'sts'/'model.usdc'
    output.parent.mkdir()
    target = Sdf.Path('/Looks/Copy')
    result = Usd.Stage.CreateInMemory()
    copy_material(result, target, source, output)
    assert result.GetRootLayer().Export(str(output))
    reopened = Usd.Stage.Open(str(output))
    copied = UsdShade.Material.Get(reopened, target)
    asset = copied.GetPrim().GetChild('Paint').GetAttribute('inputs:file').Get()
    assert asset.path == '../paint.png'
    assert Path(asset.resolvedPath).samefile(image)
    assert material_description(source) == material_description(copied)

    file.Set(Sdf.AssetPath('./missing.png'))
    with pytest.raises(ValueError, match='Unresolved texture'):
        copy_material(result, target, source, output)
    file.Set(Sdf.AssetPath('./paint.png'))
    texture.CreateIdAttr().Set('OtherShader')
    with pytest.raises(ValueError, match='Unsupported shader asset'):
        copy_material(result, target, source, output)


def test_baked_quay_preserves_every_rendered_vertex_face_and_material():
    Usd = pytest.importorskip('pxr.Usd')
    np = pytest.importorskip('numpy')
    from pxr import Sdf, UsdGeom, UsdShade
    from build_waigaoqiao_edge_quay import material_description
    from smartport.agent_panel import imported_sts
    from waigaoqiao_iecs_quay_instances import BAKED_QUAY, QuayPointFleet

    source = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    installed = Usd.Stage.Open(str(BAKED_QUAY))
    assert not installed.GetRootLayer().GetExternalReferences()
    for node in installed.Traverse():
        for attr in node.GetAuthoredAttributes():
            if attr.GetTypeName() == Sdf.ValueTypeNames.Asset:
                assert node.GetAttribute('info:id').Get() == 'UsdUVTexture'
                assert attr.GetName() == 'inputs:file'
                asset = attr.Get()
                assert asset.path.startswith(('./', '../')) and '\\' not in asset.path
                assert Path(asset.resolvedPath).samefile(BAKED_QUAY.parent / asset.path)
    meshes = [p for p in installed.Traverse() if p.IsA(UsdGeom.Mesh)]
    assert len(meshes) == 3
    cached_graphs = {}

    def graph(prim):
        material = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()[0]
        if not material:
            return ''
        if material.GetPrim() not in cached_graphs:
            cached_graphs[material.GetPrim()] = material_description(material)
        return cached_graphs[material.GetPrim()]

    def materials(mesh):
        ids = np.full(len(mesh.GetFaceVertexCountsAttr().Get()), graph(mesh.GetPrim()), dtype=object)
        for child in mesh.GetPrim().GetChildren():
            if child.IsA(UsdGeom.Subset):
                ids[np.asarray(UsdGeom.Subset(child).GetIndicesAttr().Get())] = graph(child)
        return ids

    baked = {}
    for p in meshes:
        m = UsdGeom.Mesh(p)
        name = p.GetParent().GetName()
        api = UsdGeom.PrimvarsAPI(p)
        baked[name] = dict(points=np.asarray(m.GetPointsAttr().Get()), counts=np.asarray(m.GetFaceVertexCountsAttr().Get()),
                           corners=np.asarray(m.GetFaceVertexIndicesAttr().Get()), material=materials(m),
                           normals=np.asarray(api.GetPrimvar('normals').ComputeFlattened()),
                           uv=np.asarray(api.GetPrimvar('st').ComputeFlattened()),
                           color=np.asarray(api.GetPrimvar('displayColor').ComputeFlattened()))
    # Evaluate one independent 10x-safe pose using different nonzero values on all three axes.
    name = 'STS_08'
    root = source.GetPrimAtPath('/World/ImportedCranes/' + name)
    cable_material = graph(root.GetChild('HongKongSpreader').GetChild('SuspensionCables'))
    assert cable_material
    home = root.GetAttribute('sts:hoistHome').Get()
    axes = dict(gantry=1.25, trolley=3., hoist=home - 1.5)
    session = Sdf.Layer.CreateAnonymous()
    layers = source.GetSessionLayer().subLayerPaths
    layers.insert(0, session.identifier)
    try:
        adapter = QuayPointFleet(source, session, root)
        actor = adapter.add(root, 0)
        actor.set_axes(*axes.values())
        adapter.finish()
        adapter.flush()
        live = source.GetPrimAtPath('/World/WaigaoqiaoEdgeFleet/Quay')
        assert graph(live.GetChild('Cables').GetChild('Geometry')) == cable_material
        time = Usd.TimeCode.Default()
        draws = {name: np.asarray(UsdGeom.PointInstancer(live.GetChild(name)).ComputeInstanceTransformsAtTime(time,time)[0])
                 for name in baked}
        for matrix in draws.values():
            assert np.allclose(matrix[:3,:3], np.eye(3), atol=1e-8)
    finally:
        layers.remove(session.identifier)

    trolley = set(root.GetRelationship('sts:trolleyParts').GetTargets())
    bogie_guards = root.GetChild('BogieGuards')
    spreader = root.GetChild('HongKongSpreader').GetChild('spreader')
    controller = imported_sts.Controller(source, name)
    offsets = {name: (0, 0, 0) for name in baked}
    source_meshes = 0
    try:
        controller.command(**axes)
        controller.tick(100.)
        cache = UsdGeom.XformCache()
        for p in Usd.PrimRange(root, Usd.TraverseInstanceProxies()):
            if p == bogie_guards:
                continue
            if not p.IsA(UsdGeom.Mesh) or UsdGeom.Imageable(p).ComputeVisibility() == 'invisible':
                continue
            name = ('Hoist' if p.GetPath().HasPrefix(spreader.GetPath()) else
                    'Trolley' if any(t in trolley for t in p.GetPath().GetPrefixes()) else 'Gantry')
            m = UsdGeom.Mesh(p)
            target = baked[name]
            point_start, face_start, corner_start = offsets[name]
            points = np.asarray(m.GetPointsAttr().Get())
            counts = np.asarray(m.GetFaceVertexCountsAttr().Get())
            corners = np.asarray(m.GetFaceVertexIndicesAttr().Get())
            vertex = slice(point_start, point_start + len(points))
            face = slice(face_start, face_start + len(counts))
            corner = slice(corner_start, corner_start + len(corners))
            pose = np.asarray(cache.GetLocalToWorldTransform(p))
            a = points @ pose[:3,:3] + pose[3,:3]
            b = target['points'][vertex] @ draws[name][:3,:3] + draws[name][3,:3]
            assert np.max(np.abs(a-b)) < .0002, p.GetPath()
            api = UsdGeom.PrimvarsAPI(p)
            normals = np.asarray(api.GetPrimvar('normals').ComputeFlattened()) @ np.linalg.inv(pose[:3,:3]).T
            lengths = np.linalg.norm(normals, axis=1, keepdims=True)
            assert np.allclose(normals/np.where(lengths == 0, 1., lengths), target['normals'][vertex], atol=2e-6)
            uv = np.asarray(api.GetPrimvar('st').ComputeFlattened())
            if np.linalg.det(pose[:3,:3]) < 0:
                stops = np.cumsum(counts)
                reverse = np.repeat(2*stops-counts-1, counts)-np.arange(len(corners))
                corners, uv = corners[reverse], uv[reverse]
            assert np.array_equal(counts, target['counts'][face])
            assert np.array_equal(point_start + corners, target['corners'][corner])
            assert np.array_equal(uv, target['uv'][corner])
            color = np.asarray(api.GetPrimvar('displayColor').ComputeFlattened())
            assert np.all(color == target['color'][face])
            assert np.array_equal(materials(m), target['material'][face])
            offsets[name] = vertex.stop, face.stop, corner.stop
            source_meshes += 1
    finally:
        controller.close()
    assert source_meshes == 4591
    for name, (vertices, faces, corners) in offsets.items():
        assert (vertices, faces, corners) == tuple(len(baked[name][key]) for key in ('points', 'counts', 'corners'))
