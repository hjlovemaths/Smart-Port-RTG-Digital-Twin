"""Add shared native CAD yard-crane meshes to the existing Waigaoqiao Blender scene."""

import bpy
import numpy as np
from mathutils import Matrix
from pxr import Tf, Usd, UsdGeom, UsdShade


def _read_mesh(source, native_materials):
    mesh = UsdGeom.Mesh(source)
    points = np.asarray(mesh.GetPointsAttr().Get(), dtype=np.float32)
    faces = np.asarray(mesh.GetFaceVertexCountsAttr().Get(), dtype=np.int32)
    corners = np.asarray(mesh.GetFaceVertexIndicesAttr().Get(), dtype=np.int32)
    result = bpy.data.meshes.new(f"RTG CAD {source.GetParent().GetName()} {source.GetName()}")
    result.vertices.add(len(points))
    result.vertices.foreach_set("co", points.ravel())
    result.loops.add(len(corners))
    result.loops.foreach_set("vertex_index", corners)
    result.polygons.add(len(faces))
    result.polygons.foreach_set("loop_start", np.cumsum(faces, dtype=np.int32) - faces)
    result.update(calc_edges=True)

    face_materials = np.full(len(faces), -1, dtype=np.int32)
    for subset in UsdShade.MaterialBindingAPI(source).GetMaterialBindSubsets():
        material = UsdShade.MaterialBindingAPI(subset.GetPrim()).ComputeBoundMaterial()[0]
        # The RTG06 in Waigaoqiao_Port.blend already carries the finished paint, glass,
        # normal maps and rubber used to generate the USD fleet material partitions.
        name = material.GetPrim().GetName()
        native = native_materials.get(name)
        if native is None:
            raise ValueError(f"Base Blender scene lacks RTG06 material {name}")
        faces_in_subset = np.asarray(subset.GetIndicesAttr().Get(), dtype=np.int32)
        face_materials[faces_in_subset] = len(result.materials)
        result.materials.append(native)
    if np.any(face_materials < 0):
        raise ValueError(f"Incomplete CAD face material partition on {source.GetPath()}")
    result.polygons.foreach_set("material_index", face_materials)

    uv = UsdGeom.PrimvarsAPI(source).GetPrimvar("st")
    if uv and uv.GetInterpolation() == UsdGeom.Tokens.faceVarying:
        coords = np.asarray(uv.ComputeFlattened(), dtype=np.float32)
        result.uv_layers.new(name="st").uv.foreach_set("vector", coords.ravel())
    normals = mesh.GetNormalsAttr().Get()
    if normals and mesh.GetNormalsInterpolation() == UsdGeom.Tokens.faceVarying:
        result.polygons.foreach_set("use_smooth", np.ones(len(faces), dtype=bool))
        result.normals_split_custom_set(np.asarray(normals, dtype=np.float32))
    result.update()
    return result


def add_yard_rtgs(blender_scene, fleet_file):
    """Share one structure and tire mesh per gauge, placed at the Kit world transforms."""
    stage = Usd.Stage.Open(str(fleet_file))
    fleet = stage.GetPrimAtPath("/World/SurveyYardRTGs")
    if not fleet or not fleet.GetChildren():
        raise ValueError(f"Missing yard crane inventory in {fleet_file}")
    collection = bpy.data.collections.new("堆场轮胎式龙门吊")
    blender_scene.collection.children.link(collection)
    templates = {}
    transforms = UsdGeom.XformCache()
    native_materials = {Tf.MakeValidIdentifier(material.name): material for material in bpy.data.materials}
    for crane in fleet.GetChildren():
        prototype = crane.GetPrototype()
        key = prototype.GetPath()
        if key not in templates:
            templates[key] = [
                (part.GetName(), _read_mesh(part, native_materials))
                for part in crane.GetFilteredChildren(Usd.TraverseInstanceProxies()) if part.IsA(UsdGeom.Mesh)
            ]
            if not templates[key]:
                raise ValueError(f"Empty RTG prototype {key}")
        for part_name, mesh in templates[key]:
            part = crane.GetChild(part_name)
            obj = bpy.data.objects.new(f"{crane.GetName()} {part_name}", mesh)
            collection.objects.link(obj)
            obj.matrix_world = Matrix(transforms.GetLocalToWorldTransform(part)).transposed()
    print(f"Placed {len(fleet.GetChildren())} yard cranes from {len(templates)} shared CAD gauges.")
    return collection
