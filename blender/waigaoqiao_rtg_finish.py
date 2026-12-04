"""Carry the RTG05 finishes onto the CAD crane and into USD Preview Surface."""

from pathlib import Path
from shutil import copyfile

import bpy
import numpy as np
from pxr import UsdGeom, UsdShade


PATINA = Path(__file__).resolve().parents[1] / "omniverse/materials/textures/port_equipment_patina.png"


def reference_material(prim, cache):
    bound, _ = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()
    if not bound:
        return None
    source = bound.GetPrim()
    role = source.GetAttribute("smartPort:rtgFinish").Get()
    if not role:
        return None
    name = source.GetAttribute("smartPort:rtg05Material").Get()
    if name in cache:
        return cache[name]
    shader, _, _ = bound.ComputeSurfaceSource()
    if not shader:
        raise ValueError(f"Missing RTG05 surface on {bound.GetPath()}")
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    surface = mat.node_tree.nodes.get("Principled BSDF")
    color = tuple(shader.GetInput("diffuseColor").Get())
    mat.diffuse_color = (*color, 1)
    surface.inputs["Base Color"].default_value = mat.diffuse_color
    for usd_input, blender_input in (
        ("roughness", "Roughness"), ("metallic", "Metallic"), ("opacity", "Alpha"), ("ior", "IOR")
    ):
        value = shader.GetInput(usd_input)
        if value and value.Get() is not None:
            surface.inputs[blender_input].default_value = value.Get()
    mat.roughness = surface.inputs["Roughness"].default_value
    mat.metallic = surface.inputs["Metallic"].default_value
    normal_input = shader.GetInput("normal")
    connected = normal_input.GetConnectedSource() if normal_input else None
    if connected:
        sampler = UsdShade.Shader(connected[0].GetPrim())
        asset = sampler.GetInput("file").Get()
        if not asset or not asset.resolvedPath:
            raise ValueError(f"Cannot resolve {bound.GetPath()}'s surface normal texture")
        image = bpy.data.images.load(asset.resolvedPath, check_existing=True)
        image.colorspace_settings.name = "Non-Color"
        node = _image_node(mat.node_tree, image, (-570, -90))
        normal = mat.node_tree.nodes.new("ShaderNodeNormalMap")
        normal.location = (-230, -90)
        mat.node_tree.links.new(node.outputs["Color"], normal.inputs["Color"])
        mat.node_tree.links.new(normal.outputs["Normal"], surface.inputs["Normal"])
    mat["rtg_finish"] = role
    mat["rtg05_material"] = name
    cache[name] = mat
    return mat


def vertex_normals(prim, matrix, point_count):
    # HOOPS writes CAD surface normals as indexed vertex primvars. They carry
    # the curvature of the wheels, joints and railings across CAD triangles.
    data = UsdGeom.PrimvarsAPI(prim).GetPrimvar("normals")
    if data and data.GetInterpolation() == UsdGeom.Tokens.vertex:
        values = np.asarray(data.ComputeFlattened(), dtype=np.float32)
        if values.shape == (point_count, 3):
            normals = values @ np.linalg.inv(matrix[:3, :3]).T
            magnitude = np.linalg.norm(normals, axis=1, keepdims=True)
            return (normals / np.maximum(magnitude, 1.e-12)).astype(np.float32)
    # Zero tells Blender to use the polygon's geometric normal.
    return np.zeros((point_count, 3), dtype=np.float32)


def finish_uv(prim, corner_count, corner_order):
    uv = UsdGeom.PrimvarsAPI(prim).GetPrimvar("rtgFinishUV")
    if not uv or not uv.HasValue():
        return np.zeros((corner_count, 2), dtype=np.float32)
    if uv.GetInterpolation() != UsdGeom.Tokens.faceVarying:
        raise ValueError(f"Unsupported RTG texture interpolation at {prim.GetPath()}")
    coords = np.asarray(uv.ComputeFlattened(), dtype=np.float32)
    if coords.shape != (corner_count, 2):
        raise ValueError(f"RTG texture coordinates do not match faces at {prim.GetPath()}")
    return coords if corner_order is None else coords[corner_order]


def _albedo_tile(path, rgb):
    h, w = rgb.shape[:2]
    image = bpy.data.images.new(path.stem, w, h, alpha=False, float_buffer=True)
    rgba = np.ones((h, w, 4), dtype=np.float32)
    rgba[:, :, :3] = rgb
    image.pixels.foreach_set(rgba.ravel())
    image.file_format = "PNG"
    image.filepath_raw = str(path)
    image.save()
    bpy.data.images.remove(image)
    return bpy.data.images.load(str(path), check_existing=True)


def _image_node(tree, image, location):
    node = tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    node.extension = "REPEAT"
    node.location = location
    return node


def texture_materials(folder):
    folder = Path(folder) / "textures"
    folder.mkdir(parents=True, exist_ok=True)
    materials = [m for m in bpy.data.materials if m.get("rtg_finish") in ("paint", "rubber", "metal")]
    if not materials:
        return
    patina = bpy.data.images.load(str(PATINA), check_existing=False)
    patina.colorspace_settings.name = "Non-Color"
    w, h = patina.size
    mask = np.empty(w * h * 4, np.float32)
    patina.pixels.foreach_get(mask)
    # A 2x2 box filter retains narrow streaks without turning the scan-sized
    # paint grain into aliasing. Preserve the hue and the RTG05 average colour.
    mask = mask.reshape(h // 2, 2, w // 2, 2, 4)[:, :, :, :, 0].mean(axis=(1, 3))
    mask = 1 + .8 * (mask - np.mean(mask))
    bpy.data.images.remove(patina)
    copied = set()
    for mat in materials:
        role = mat["rtg_finish"]
        tree = mat.node_tree
        surface = tree.nodes.get("Principled BSDF")
        for node in tree.nodes:
            if node.type != "TEX_IMAGE" or node.image in copied:
                continue
            source = Path(bpy.path.abspath(node.image.filepath)).resolve()
            target = folder / ("rtg05_" + source.name)
            if source != target:
                copyfile(source, target)
            node.image.filepath = str(target)
            copied.add(node.image)
        if role == "paint":
            color = mask[:, :, None] * np.asarray(mat.diffuse_color[:3])[None, None, :]
            image = _albedo_tile(folder / f"rtg_{mat['rtg05_material']}_albedo.png", color)
            node = _image_node(tree, image, (-570, 240))
            tree.links.new(node.outputs["Color"], surface.inputs["Base Color"])
