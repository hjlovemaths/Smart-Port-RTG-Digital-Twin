"""Bake the surveyed STS CAD into three world-aligned, material-subset meshes.

Run this module with an OpenUSD Python containing NumPy after revising the
Waigaoqiao CAD or its appearance. The deployed Kit loads the bundled USDC.
"""
from argparse import ArgumentParser
from hashlib import sha256
import os
from pathlib import Path
import tempfile

import numpy as np
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt


PROJECT = Path(__file__).resolve().parents[2]
DEFAULT = PROJECT / 'omniverse/assets/sts/waigaoqiao_edge_quay.usdc'


def _shader_value(attribute):
    """Use the resolved texture as its identity across differently anchored layers."""
    value = attribute.Get()
    if attribute.GetTypeName() not in (Sdf.ValueTypeNames.Asset, Sdf.ValueTypeNames.AssetArray):
        return value
    shader = UsdShade.Shader(attribute.GetPrim())
    if (not shader or shader.GetIdAttr().Get() != 'UsdUVTexture' or attribute.GetName() != 'inputs:file'
            or not isinstance(value, Sdf.AssetPath)):
        raise ValueError(f'Unsupported shader asset: {attribute.GetPath()}')
    if not value.resolvedPath or not Path(value.resolvedPath).is_file():
        raise ValueError(f'Unresolved texture: {attribute.GetPath()} = {value.path}')
    return Path(value.resolvedPath).resolve()


def material_description(material):
    root = material.GetPath()
    entries = []
    for node in Usd.PrimRange(material.GetPrim(), Usd.TraverseInstanceProxies()):
        for a in node.GetAuthoredAttributes():
            if a.GetName().startswith(('inputs:', 'outputs:', 'info:')):
                entries.append((str(node.GetPath().MakeRelativePath(root)), node.GetTypeName(), a.GetName(),
                                str(a.GetTypeName()), str(_shader_value(a)), a.GetColorSpace(),
                                [str(p.MakeRelativePath(root)) for p in a.GetConnections()]))
    return sha256(repr(entries).encode()).hexdigest()


def copy_material(stage, path, material, output):
    src = material.GetPath()
    for node in Usd.PrimRange(material.GetPrim(), Usd.TraverseInstanceProxies()):
        dst = stage.DefinePrim(node.GetPath().ReplacePrefix(src, path), node.GetTypeName())
        for a in node.GetAuthoredAttributes():
            b = dst.CreateAttribute(a.GetName(), a.GetTypeName(), a.IsCustom(), a.GetVariability())
            value = _shader_value(a)
            if isinstance(value, Path):
                # The destination stage is anonymous until the atomic export.
                relative = Path(os.path.relpath(value, output.parent.resolve())).as_posix()
                value = Sdf.AssetPath(relative if relative.startswith('../') else './' + relative)
            if value is not None:
                b.Set(value)
            if a.HasAuthoredMetadata('colorSpace'):
                b.SetColorSpace(a.GetColorSpace())
            connections = a.GetConnections()
            if connections:
                if not all(p.HasPrefix(src) for p in connections):
                    raise ValueError(f'Shader connection outside the material: {a.GetPath()}')
                b.SetConnections([p.ReplacePrefix(src, path) for p in connections])
    return UsdShade.Material.Get(stage, path)


class MeshBatch:
    def __init__(self, name, frame):
        self.name, self.frame = name, frame
        self.origin = np.asarray(frame.ExtractTranslation())
        self.points, self.normals, self.counts, self.corners = [], [], [], []
        self.uvs, self.uv_indices, self.colors, self.color_indices = [], [], [], []
        self.face_materials = []
        self.vertex_offset = self.uv_offset = self.color_offset = 0

    def append(self, mesh, pose, material_ids):
        if (mesh.GetSubdivisionSchemeAttr().Get() != 'none' or mesh.GetOrientationAttr().Get() != 'rightHanded'
                or mesh.GetDoubleSidedAttr().Get()):
            raise ValueError(f'Unexpected CAD topology: {mesh.GetPath()}')
        linear = pose[:3,:3]
        points = np.asarray(mesh.GetPointsAttr().Get())
        self.points.append((points @ linear + pose[3,:3] - self.origin).astype(np.float32))
        counts = np.asarray(mesh.GetFaceVertexCountsAttr().Get())
        corners = np.asarray(mesh.GetFaceVertexIndicesAttr().Get())
        primvars = UsdGeom.PrimvarsAPI(mesh)
        normal = primvars.GetPrimvar('normals')
        uv = primvars.GetPrimvar('st')
        color = primvars.GetPrimvar('displayColor')
        if (normal.GetInterpolation() != 'vertex' or uv.GetInterpolation() != 'faceVarying'
                or color.GetInterpolation() not in ('uniform', 'constant')):
            raise ValueError(f'Unexpected CAD interpolation: {mesh.GetPath()}')
        values = np.asarray(normal.ComputeFlattened()) @ np.linalg.inv(linear).T
        lengths = np.linalg.norm(values, axis=1, keepdims=True)
        self.normals.append((values/np.where(lengths == 0, 1., lengths)).astype(np.float32))
        self.uvs.append(np.asarray(uv.Get()))
        indices = np.asarray(uv.GetIndices()) if uv.IsIndexed() else np.arange(len(corners), dtype=np.int32)
        if np.linalg.det(linear) < 0:
            stops = np.cumsum(counts)
            reverse = np.repeat(stops+stops-counts-1, counts) - np.arange(len(corners))
            corners, indices = corners[reverse], indices[reverse]
        self.corners.append((corners+self.vertex_offset).astype(np.int32))
        self.uv_indices.append((indices+self.uv_offset).astype(np.int32))
        self.counts.append(counts)
        palette = np.asarray(color.Get())
        self.colors.append(palette)
        indices = np.asarray(color.GetIndices()) if color.IsIndexed() else np.arange(len(palette), dtype=np.int32)
        if color.GetInterpolation() == 'constant':
            indices = np.full(len(counts), indices[0], dtype=np.int32)
        self.color_indices.append((indices+self.color_offset).astype(np.int32))
        self.vertex_offset += len(points)
        self.uv_offset += len(self.uvs[-1])
        self.color_offset += len(palette)
        self.face_materials.append(material_ids)

    def write(self, stage, materials, output):
        root = UsdGeom.Xform.Define(stage, '/' + self.name)
        root.GetPrim().CreateAttribute('iecs:sourceMeshCount', Sdf.ValueTypeNames.Int, custom=True).Set(len(self.points))
        root.GetPrim().CreateAttribute('iecs:bakedBasis', Sdf.ValueTypeNames.Matrix4d, custom=True).Set(
            Gf.Matrix4d(self.frame).SetTranslateOnly(Gf.Vec3d(0.)))
        mesh = UsdGeom.Mesh.Define(stage, root.GetPath().AppendChild('CAD'))
        mesh.CreateSubdivisionSchemeAttr('none')
        data = Vt.Vec3fArray.FromNumpy(np.concatenate(self.points))
        mesh.CreatePointsAttr(data)
        mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(data))
        mesh.CreateFaceVertexCountsAttr(Vt.IntArray.FromNumpy(np.concatenate(self.counts)))
        mesh.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(np.concatenate(self.corners)))
        primvars = UsdGeom.PrimvarsAPI(mesh)
        primvars.CreatePrimvar('normals', Sdf.ValueTypeNames.Normal3fArray, 'vertex').Set(
            Vt.Vec3fArray.FromNumpy(np.concatenate(self.normals)))
        uv = primvars.CreatePrimvar('st', Sdf.ValueTypeNames.TexCoord2fArray, 'faceVarying')
        uv.Set(Vt.Vec2fArray.FromNumpy(np.concatenate(self.uvs)))
        uv.SetIndices(Vt.IntArray.FromNumpy(np.concatenate(self.uv_indices)))
        color = primvars.CreatePrimvar('displayColor', Sdf.ValueTypeNames.Color3fArray, 'uniform')
        color.Set(Vt.Vec3fArray.FromNumpy(np.concatenate(self.colors)))
        color.SetIndices(Vt.IntArray.FromNumpy(np.concatenate(self.color_indices)))
        assigned = np.concatenate(self.face_materials)
        for identity in np.unique(assigned):
            if identity < 0:
                continue
            part = f'Material_{identity:02}'
            target = root.GetPath().AppendPath('Looks/' + part)
            material = copy_material(stage, target, materials[identity], output)
            faces = Vt.IntArray.FromNumpy(np.flatnonzero(assigned == identity).astype(np.int32))
            subset = UsdGeom.Subset.CreateGeomSubset(mesh, part, 'face', faces, 'materialBind', 'nonOverlapping')
            UsdShade.MaterialBindingAPI.Apply(subset.GetPrim()).Bind(material)
        return len(self.points), self.vertex_offset, len(assigned)


def build(source, output):
    stage = Usd.Stage.Open(str(source))
    crane = stage.GetPrimAtPath('/World/ImportedCranes/STS_01')
    bogie_guards = crane.GetChild('BogieGuards')
    rig = crane.GetChild('HongKongSpreader')
    spreader = rig.GetChild('spreader')
    cache = UsdGeom.XformCache()
    trolley = set(crane.GetRelationship('sts:trolleyParts').GetTargets())
    frame = cache.GetLocalToWorldTransform(crane)
    groups = {name: MeshBatch(name, frame) for name in ('Gantry','Trolley')}
    groups['Hoist'] = MeshBatch('Hoist', cache.GetLocalToWorldTransform(spreader))
    paths, graphs, materials = {}, {}, []

    def binding(prim):
        material = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()[0]
        if not material:
            return -1
        path = material.GetPath()
        if path not in paths:
            graph = material_description(material)
            if graph not in graphs:
                graphs[graph] = len(materials)
                materials.append(material)
            paths[path] = graphs[graph]
        return paths[path]

    for prim in Usd.PrimRange(crane, Usd.TraverseInstanceProxies()):
        # The runtime adds these guards directly to the gantry prototype.
        if prim == bogie_guards:
            continue
        if not prim.IsA(UsdGeom.Mesh) or UsdGeom.Imageable(prim).ComputeVisibility() == 'invisible':
            continue
        mesh = UsdGeom.Mesh(prim)
        path = prim.GetPath()
        group = ('Hoist' if path.HasPrefix(spreader.GetPath()) else
                 'Trolley' if any(p in trolley for p in path.GetPrefixes()) else 'Gantry')
        face_ids = np.full(len(mesh.GetFaceVertexCountsAttr().Get()), binding(prim), dtype=np.int32)
        for subset in UsdGeom.Subset.GetGeomSubsets(mesh, 'face', 'materialBind'):
            face_ids[np.asarray(subset.GetIndicesAttr().Get())] = binding(subset.GetPrim())
        groups[group].append(mesh, np.asarray(cache.GetLocalToWorldTransform(prim)), face_ids)
    result = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageUpAxis(result, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(result, 1.)
    # The renderer replaces the source curves with a point-instanced cable mesh
    # and deactivates the crane's Looks along with its original CAD.
    cable_id = binding(rig.GetChild('SuspensionCables'))
    if cable_id >= 0:
        copy_material(result, Sdf.Path('/HoistRope'), materials[cable_id], output)
    result.GetRootLayer().customLayerData = {'iecs:calibratedAxes': 'waisi_world', 'iecs:materialCount': len(materials)}
    for group in groups.values():
        print(group.name, group.write(result, materials, output), flush=True)
    # A failed build must leave the previous deployable model intact.
    with tempfile.NamedTemporaryFile(dir=output.parent, suffix='.usdc', delete=False) as handle:
        temporary = Path(handle.name)
    try:
        if not result.GetRootLayer().Export(str(temporary)):
            raise OSError(f'Could not export {temporary}')
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)


if __name__ == '__main__':
    parser = ArgumentParser()
    parser.add_argument('--source', type=Path, default=PROJECT/'omniverse/scenes/waisi.usda')
    parser.add_argument('--output', type=Path, default=DEFAULT)
    args = parser.parse_args()
    build(args.source, args.output)
