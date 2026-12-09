"""Bake two lightweight display gauges from the finished operating CAD RTG."""

from collections import defaultdict
from os.path import relpath
from pathlib import Path
import re

import numpy as np
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

BRIDGE_HALF_SPAN_M = 9.
PARKED_SPREADER_FLOOR_M = 14.
OPTICAL_SENSOR = re.compile(r"[CL]\d+(?:_\d+)?")


class Geometry:
    def __init__(self):
        self.points, self.counts, self.indices, self.normals, self.uvs = [], [], [], [], []
        self.face_groups = defaultdict(list)
        self.point_count = self.face_count = 0

    def add(self, mesh, points, counts, indices, normals, winding):
        self.points.append(points)
        self.counts.append(counts)
        self.indices.append(indices[winding] + self.point_count)
        self.normals.append(normals[winding])
        uv = UsdGeom.PrimvarsAPI(mesh).GetPrimvar("st")
        if uv and uv.GetInterpolation() != UsdGeom.Tokens.faceVarying:
            raise ValueError(f"Unexpected CAD UV interpolation on {mesh.GetPath()}")
        uvs = np.asarray(uv.ComputeFlattened()) if uv else np.zeros((len(indices), 2))
        self.uvs.append(uvs[winding])
        bound = UsdShade.MaterialBindingAPI(mesh).ComputeBoundMaterial()[0]
        materials = np.full(len(counts), str(bound.GetPath()), dtype=object)
        for subset in UsdShade.MaterialBindingAPI(mesh).GetMaterialBindSubsets():
            material = UsdShade.MaterialBindingAPI(subset).ComputeBoundMaterial()[0]
            materials[np.asarray(subset.GetIndicesAttr().Get())] = str(material.GetPath())
        for path in set(materials):
            self.face_groups[path].append(np.flatnonzero(materials == path) + self.face_count)
        self.point_count += len(points)
        self.face_count += len(counts)

    def author(self, stage, path, materials):
        mesh = UsdGeom.Mesh.Define(stage, path)
        points = Vt.Vec3fArray.FromNumpy(np.concatenate(self.points).astype(np.float32))
        mesh.CreatePointsAttr(points)
        mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(points))
        mesh.CreateFaceVertexCountsAttr(Vt.IntArray.FromNumpy(np.concatenate(self.counts).astype(np.int32)))
        mesh.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(np.concatenate(self.indices).astype(np.int32)))
        mesh.CreateNormalsAttr(Vt.Vec3fArray.FromNumpy(np.concatenate(self.normals).astype(np.float32)))
        mesh.SetNormalsInterpolation(UsdGeom.Tokens.faceVarying)
        mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
        uv = UsdGeom.PrimvarsAPI(mesh).CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray,
                                                   UsdGeom.Tokens.faceVarying)
        uv.Set(Vt.Vec2fArray.FromNumpy(np.concatenate(self.uvs).astype(np.float32)))
        binding = UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim())
        for source, faces in sorted(self.face_groups.items()):
            material = materials[source]
            face_indices = Vt.IntArray.FromNumpy(np.concatenate(faces).astype(np.int32))
            subset = binding.CreateMaterialBindSubset(material.GetPrim().GetName(), face_indices)
            UsdShade.MaterialBindingAPI.Apply(subset.GetPrim()).Bind(material)
        binding.SetMaterialBindSubsetsFamilyType(UsdGeom.Tokens.partition)


def copy_materials(stage, template, site, output, paths):
    materials_root = template.AppendChild("Materials")
    UsdGeom.Scope.Define(stage, materials_root)
    materials = {}
    for path in sorted(paths):
        prim = site.GetPrimAtPath(path)
        spec = prim.GetPrimStack()[0]
        target = materials_root.AppendChild(prim.GetName())
        Sdf.CopySpec(spec.layer, spec.path, stage.GetRootLayer(), target)
        for child in Usd.PrimRange(prim):
            copied = stage.GetPrimAtPath(child.GetPath().ReplacePrefix(prim.GetPath(), target))
            for attr in child.GetAttributes():
                if attr.GetTypeName() == Sdf.ValueTypeNames.Asset and (value := attr.Get()).resolvedPath:
                    asset = Path(relpath(value.resolvedPath, output.parent)).as_posix()
                    copied.GetAttribute(attr.GetName()).Set(Sdf.AssetPath(asset))
        materials[path] = UsdShade.Material.Get(stage, target)
    return materials


def joined_parts(points, counts, indices):
    """Separate disconnected portal parts so rails stretch and bogies stay rigid."""
    parents = list(range(len(points)))

    def root(i):
        while parents[i] != i:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i

    first = 0
    corners = indices.tolist()
    for size in counts:
        joint = root(corners[first])
        for vertex in corners[first + 1:first + size]:
            parents[root(vertex)] = joint
        first += size
    parts = defaultdict(list)
    for index in range(len(points)):
        parts[root(index)].append(index)
    return parts.values()


def mesh_clearance(points, indices, starts):
    """Bound low gear per portal side, independently of the bridge above it."""
    corners = points[indices]
    low = np.minimum.reduceat(corners, starts, axis=0)
    high = np.maximum.reduceat(corners, starts, axis=0)
    assembly_low, assembly_high = points.min(axis=0), points.max(axis=0)
    left = low[:, 0] + high[:, 0] < 0
    layers = [assembly_low[2], 1.2, 4.5, 8., 12., 16., assembly_high[2]]
    layers = sorted(set(np.clip(layers, assembly_low[2], assembly_high[2])))
    parts, truck = [], []
    for side in (left, ~left):
        for z_min, z_max in zip(layers, layers[1:]):
            active = side & (low[:, 2] <= z_max) & (high[:, 2] >= z_min)
            if active.any():
                lower, upper = low[active].min(axis=0), high[active].max(axis=0)
                lower[2], upper[2] = z_min, z_max
                parts.append((lower, upper))
        band = side & (low[:, 2] <= 1.2) & (high[:, 2] >= .125)
        if band.any():
            truck.append(tuple(np.r_[low[band, :2].min(axis=0) - .01, high[band, :2].max(axis=0) + .01]))
    return parts or [(assembly_low, assembly_high)], truck


def bake_cad_model(site, stage, template, wheel_gauge, output, asset, tracks, *, operating=False):
    origin = np.asarray((tracks[0] + tracks[1]) / 2)
    across = (tracks[1] - tracks[0]).GetNormalized()
    along = Gf.Cross(Gf.Vec3d.ZAxis(), across)
    basis = np.asarray([tuple(across), tuple(along), (0., 0., 1.)]).T
    extension = wheel_gauge - (tracks[1] - tracks[0]).GetLength()
    source_cache = UsdGeom.XformCache()
    prototype = stage.CreateClassPrim(template)
    prototype.CreateAttribute("smartPort:modelSource", Sdf.ValueTypeNames.String, custom=True).Set(str(asset.GetPath()))
    groups = {name: Geometry() for name in ('Structure', 'Tires')}
    if operating:
        groups.update({name: Geometry() for name in ('Trolley', 'Spreader/Body', 'Ropes')})
    model_parts, truck_obstacles = [], set()
    spreader = asset.GetChild("SurveySpreader")
    bbox = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
    spreader_bottom = bbox.ComputeWorldBound(spreader).ComputeAlignedRange().GetMin()[2]
    hoist_shift = PARKED_SPREADER_FLOOR_M - (spreader_bottom - origin[2])
    asset_depth = asset.GetPath().pathElementCount
    for prim in Usd.PrimRange(asset, Usd.TraverseInstanceProxies()):
        mesh = UsdGeom.Mesh(prim)
        if not mesh or mesh.ComputeVisibility() == UsdGeom.Tokens.invisible or OPTICAL_SENSOR.fullmatch(prim.GetName()):
            continue
        matrix = np.asarray(source_cache.GetLocalToWorldTransform(prim))
        linear = matrix[:3, :3] @ basis
        vertices = np.asarray(mesh.GetPointsAttr().Get()) @ linear + (matrix[3, :3] - origin) @ basis
        if np.ptp(vertices, axis=0).max() < .09:
            continue
        counts = np.asarray(mesh.GetFaceVertexCountsAttr().Get())
        indices = np.asarray(mesh.GetFaceVertexIndicesAttr().Get())
        starts = np.r_[0, np.cumsum(counts)[:-1]]
        normals = np.asarray(mesh.GetNormalsAttr().Get()) @ np.linalg.inv(linear).T
        host = prim.GetPath().GetPrefixes()[asset_depth].name
        if host == "CADAssembly":
            slope = np.ones(len(vertices))
            for part in joined_parts(vertices, counts, indices):
                x = vertices[part, 0]
                if x.min() < -BRIDGE_HALF_SPAN_M and x.max() > BRIDGE_HALF_SPAN_M:
                    span = np.clip(x / BRIDGE_HALF_SPAN_M, -1., 1.)
                    slope[part] += (np.abs(span) < 1.) * extension / (2 * BRIDGE_HALF_SPAN_M)
                else:
                    span = np.clip((x.min() + x.max()) / (2 * BRIDGE_HALF_SPAN_M), -1., 1.)
                vertices[part, 0] += span * extension / 2
            normals[:, 0] /= slope[indices]
        elif host == "SurveySpreader":
            vertices[:, 2] += hoist_shift
        elif host.startswith("SurveyHoistRopes"):
            lower = vertices[:, 2] < (vertices[:, 2].min() + vertices[:, 2].max()) / 2
            vertices[lower, 2] += hoist_shift
        lengths = np.linalg.norm(normals, axis=1)
        empty = lengths == 0.
        normals[empty] = (0., 0., 1.)
        lengths[empty] = 1.
        normals /= lengths[:, None]
        flipped = (np.linalg.det(linear) < 0) != (mesh.GetOrientationAttr().Get() == UsdGeom.Tokens.leftHanded)
        winding = np.arange(len(indices))
        if flipped:
            winding = np.repeat(2*starts + counts - 1, counts) - winding
        name = "Tires" if prim.GetName().startswith("大车行走") else "Structure"
        if operating:
            if host == "SurveyTrolley":
                name = "Trolley"
            elif host == "SurveySpreader":
                name = "Spreader/Body"
            elif host.startswith("SurveyHoistRopes"):
                name = "Ropes"
        groups[name].add(mesh, vertices, counts, indices, normals, winding)
        parts, obstacles = mesh_clearance(vertices, indices, starts)
        model_parts.extend(parts)
        truck_obstacles.update(obstacles)
    materials = copy_materials(stage, template, site, output,
                               {path for group in groups.values() for path in group.face_groups})
    for name, group in groups.items():
        if group.points:
            group.author(stage, template.AppendPath(name), materials)
    if operating:
        source_cache = UsdGeom.XformCache()
        basis_xform = Gf.Matrix4d(1)
        for i in range(3):
            basis_xform.SetRow(i, Gf.Vec4d(*basis[i], 0.))
        to_model = (Gf.Matrix4d(1).SetTranslate(-Gf.Vec3d(*origin)) * basis_xform *
                    Gf.Matrix4d(1).SetTranslate(Gf.Vec3d(0., 0., hoist_shift)))
        model_spreader = UsdGeom.Xform.Define(stage, template.AppendChild("Spreader")).GetPrim()
        contact = to_model.Transform(source_cache.GetLocalToWorldTransform(spreader).ExtractTranslation())
        model_spreader.CreateAttribute("smartPort:contactDatum", Sdf.ValueTypeNames.Double3).Set(contact)
        fitting = site.GetPrimAtPath("/World/Box_1C46_Row03/UpperFittings/TopCornerCastings")
        calibration = UsdGeom.Xform.Define(stage, template.AppendChild("LockCalibration"))
        calibration.MakeMatrixXform().Set(source_cache.GetLocalToWorldTransform(fitting) * to_model)
        calibration.GetPrim().CreateAttribute("smartPort:openingCenters", Sdf.ValueTypeNames.Point3dArray).Set(
            fitting.GetAttribute("smartPort:openingCenters").Get())
    prototype.CreateAttribute("smartPort:truckObstacleRects", Sdf.ValueTypeNames.Float4Array, custom=True).Set(
        Vt.Vec4fArray(sorted(truck_obstacles)))
    return np.asarray(model_parts)
