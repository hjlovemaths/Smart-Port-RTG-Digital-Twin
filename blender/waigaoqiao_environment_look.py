"""Blender look for the full-scale Waigaoqiao survey. Coordinates and UV periods use metres."""
from math import radians
from pathlib import Path
from shutil import copyfile

import bpy
import numpy as np
from waigaoqiao_pavement import partition_pavement, trim_backdrops


TEXTURES = Path(__file__).resolve().parents[1] / "omniverse/materials/textures"
SKY_FILE = "waigaoqiao_daylight.exr"
SUN_EULER_DEG = (48.0, -22.0, -38.0)


def _asset(folder, filename):
    source, dest = TEXTURES / filename, folder / filename
    if source.resolve() != dest.resolve():
        copyfile(source, dest)
    return dest


def _sky_panorama(folder):
    # The project's panorama covers the visible sky down to its hazy horizon at
    # about 9% image height. A latlong environment needs that horizon at 50%.
    photo = bpy.data.images.load(str(TEXTURES / "day_harbor_sky_360.png"), check_existing=True)
    w, h = photo.size
    original = np.empty(w * h * 4, dtype=np.float32)
    photo.pixels.foreach_get(original)
    original = original.reshape(h, w, 4)
    t = (np.arange(h, dtype=np.float32) + 0.5) / h
    b = np.clip(2 * t - 1, 0, 1)
    row = (.09 + b * .91) * (h - 1)
    i = row.astype(int)
    f = (row - i)[:, None, None]
    sky = original[i] * (1.0-f) + original[np.minimum(i+1,h-1)] * f
    # Very soft hemispherical fill below the horizon keeps unmodeled distant
    # ground from lighting the underside of ships and structures like clouds.
    fill = np.array([.13,.18,.195], dtype=np.float32)
    horizon = np.clip((.5-t) / .13, 0, 1)[:,None,None]
    sky[:,:,:3] = sky[:,:,:3] * (1-horizon) + fill*horizon
    sky[:,:,3] = 1
    dome = bpy.data.images.new("WGQ_Daylight_Latlong", w, h, alpha=False, float_buffer=True)
    dome.pixels.foreach_set(np.asarray(sky, dtype=np.float32).ravel())
    dome.filepath_raw = str(folder / SKY_FILE)
    dome.file_format = "OPEN_EXR"
    dome.save()
    bpy.data.images.remove(dome)
    if photo.users == 0:
        bpy.data.images.remove(photo)
    return bpy.data.images.load(str(folder / SKY_FILE), check_existing=True)


def _tex(tree, file, noncolor, loc):
    im = bpy.data.images.load(str(file), check_existing=True)
    if noncolor:
        im.colorspace_settings.name = "Non-Color"
    node = tree.nodes.new("ShaderNodeTexImage")
    node.image = im
    node.extension = "REPEAT"
    node.location = loc
    return node


def _material(name, color, rough, folder, color_tex=None, normal=None, rough_tex=None, ior=1.5):
    material = bpy.data.materials.new("WGQ_" + name)
    material.diffuse_color = (*color,1)
    material.roughness = rough
    material.use_nodes = True
    tree = material.node_tree
    shader = tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = (*color,1)
    shader.inputs["Roughness"].default_value = rough
    shader.inputs["IOR"].default_value = ior
    if color_tex:
        tree.links.new(_tex(tree,folder/color_tex,False,(-590,250)).outputs["Color"],shader.inputs["Base Color"])
    if rough_tex:
        tree.links.new(_tex(tree,folder/rough_tex,True,(-590,-30)).outputs["Color"],shader.inputs["Roughness"])
    if normal:
        n = tree.nodes.new("ShaderNodeNormalMap")
        n.location = (-260,-290)
        tree.links.new(_tex(tree,folder/normal,True,(-590,-290)).outputs["Color"],n.inputs["Color"])
        tree.links.new(n.outputs["Normal"],shader.inputs["Normal"])
    return material


def _apron_color(folder):
    # Hairline joints in large concrete panels. Derived from the project concrete
    # texture in scene-linear colour. All painted, digit and tire lines stay in
    # their separate survey meshes.
    src = bpy.data.images.load(str(folder/"port_concrete_color.png"),check_existing=True)
    w,h = src.size
    pix = np.empty(w*h*4,np.float32)
    src.pixels.foreach_get(pix)
    pix = pix.reshape(h,w,4)
    y,x = np.mgrid[0:h,0:w]
    def joint(d,n):
        d = (d+n/4) % (n/2)
        return np.exp(-(np.minimum(d,n/2-d)/0.92)**2)
    seams = np.maximum(joint(x,w),joint(y,h))
    pix[:,:,:3] *= (1.18 - .32*seams[:,:,None]).astype(np.float32)
    # Store scene-linear EXR to avoid an unnecessary display transform on albedo.
    dst = bpy.data.images.new("WGQ_Apron_Albedo",w,h,alpha=False,float_buffer=True)
    dst.pixels.foreach_set(pix.ravel())
    dst.filepath_raw = str(folder/"apron_panels.exr")
    dst.file_format = "OPEN_EXR"
    dst.save()
    bpy.data.images.remove(dst)


def _materials(folder):
    for filename in ("port_concrete_color.png","port_concrete_normal.png","port_concrete_roughness.png",
                     "port_asphalt_color.png","port_asphalt_normal.png","port_asphalt_roughness.png",
                     "harbor_water_multiscale_normal.png","harbor_water_multiscale_roughness.png"):
        _asset(folder,filename)
    _apron_color(folder)
    water_src = bpy.data.images.load(str(folder/"harbor_water_multiscale_roughness.png"), check_existing=True)
    water_src.colorspace_settings.name = "Non-Color"
    w, h = water_src.size
    pixels = np.empty(w*h*4, np.float32)
    water_src.pixels.foreach_get(pixels)
    pixels.reshape(-1, 4)[:, :3] *= .65
    pixels.reshape(-1, 4)[:, :3] += .15
    water_rough = bpy.data.images.new("WGQ_Estuary_Roughness", w, h, alpha=False, float_buffer=True)
    water_rough.colorspace_settings.name = "Non-Color"
    water_rough.pixels.foreach_set(pixels)
    water_rough.filepath_raw = str(folder/"estuary_roughness.exr")
    water_rough.file_format = "OPEN_EXR"
    water_rough.save()
    bpy.data.images.remove(water_rough)
    concrete = dict(normal="port_concrete_normal.png",rough_tex="port_concrete_roughness.png")
    return {
        "road":_material("Road_Asphalt",(.058,.061,.064),.82,folder,"port_asphalt_color.png",
                         "port_asphalt_normal.png","port_asphalt_roughness.png"),
        # A scalar roughness keeps the finish matte in Kit's USD Preview Surface.
        "concrete":_material("Cast_Concrete",(.19,.18,.15),.84,folder,"port_concrete_color.png",
                             normal="port_concrete_normal.png"),
        "apron":_material("Apron_Concrete_Panels",(.25,.24,.21),.84,folder,"apron_panels.exr",**concrete),
        "wall":_material("Quay_Wall",(.165,.157,.137),.88,folder,"port_concrete_color.png",**concrete),
        "wheel":_material("Tire_Runway",(.09,.096,.091),.76,folder,normal="port_asphalt_normal.png"),
        "water":_material("Estuary_Water",(.024,.055,.046),.27,folder,
                          normal="harbor_water_multiscale_normal.png",rough_tex="estuary_roughness.exr",ior=1.333),
        "backland":_material("Distant_Land",(.127,.149,.108),.94,folder),
        "white":_material("Off_White_Paint",(.75,.76,.68),.68,folder),
        "yellow":_material("Safety_Yellow_Paint",(.86,.55,.044),.67,folder),
        "steel":_material("Rail_Steel",(.16,.18,.19),.49,folder),
    }


def _category(path):
    last = path.rsplit("/",1)[-1].lower()
    if last == "water" or last == "water surface":
        return "water"
    if last == "mainlinequay":
        return "apron"
    if "/Roads/" in path or last in {"truckworkinglane","trucklanepaintshoulder"}:
        return "road"
    if "WheelSurface" in path or "RTGTreadPaving" in path:
        return "wheel"
    if "/Approaches/" in path or last in {"landside","stackingarea","pad"}:
        return "concrete"
    if last in {"yellowmarkings","rtgtiremarkings"}:
        return "yellow"
    if last in {"directionalarrows","whitemarkings","rtgtrucklaneedge","cornermarkings"}:
        return "white"
    if last == "waigaoqiaoprojectrails":
        return "steel"
    return None


def _uv_metres(obj, period, walls):
    mesh = obj.data
    xyz = np.empty(len(mesh.vertices)*3,np.float32)
    mesh.vertices.foreach_get("co",xyz)
    mat = np.array(obj.matrix_world)
    xyz = xyz.reshape(-1,3) @ mat[:3,:3].T + mat[:3,3]
    idx = np.empty(len(mesh.loops),np.int32)
    mesh.loops.foreach_get("vertex_index",idx)
    corners = xyz[idx]
    # U follows the long axis of the quay and adjacent paving.
    angle = radians(-28.3983)
    c, s = np.cos(angle), np.sin(angle)
    uv = np.column_stack((corners[:,0]*c + corners[:,1]*s,corners[:,1]*c - corners[:,0]*s))
    if walls:
        normals = np.empty(len(mesh.polygons)*3,np.float32)
        mesh.polygons.foreach_get("normal",normals)
        normals = normals.reshape(-1,3) @ np.linalg.inv(mat[:3,:3])
        vertical = np.abs(normals[:,2]) < .4*np.linalg.norm(normals,axis=1)
        mesh.polygons.foreach_set("material_index",vertical.astype(np.int32))
        lengths = np.empty(len(mesh.polygons),np.int32)
        mesh.polygons.foreach_get("loop_total",lengths)
        side = np.repeat(vertical,lengths)
        along_y = np.repeat(np.abs(normals[:,0])>np.abs(normals[:,1]),lengths)
        uv[side,0] = np.where(along_y[side],corners[side,1],corners[side,0])
        uv[side,1] = corners[side,2]
    layer = mesh.uv_layers.active or mesh.uv_layers.new(name="UVMap")
    mesh.uv_layers.active = layer
    layer.active_render = True
    layer.uv.foreach_set("vector",np.ascontiguousarray(uv/period,dtype=np.float32).ravel())


def _extend_water(scene, water):
    """Extend only the background beyond the four sides of the Kit water plane."""
    mesh = water.data
    if len(mesh.vertices) != 4:
        return
    vertices = np.asarray([tuple(water.matrix_world @ v.co) for v in mesh.vertices])
    centre = vertices.mean(axis=0)
    angles = np.arctan2(vertices[:,1]-centre[1], vertices[:,0]-centre[0])
    inner = vertices[np.argsort(angles)]
    outer = centre + (inner-centre)*14
    outer[:,2] = centre[2]
    faces = [(i,i+4,(i+1)%4+4,(i+1)%4) for i in range(4)]
    backdrop = bpy.data.meshes.new("WGQ_Distant_Water_Surface")
    backdrop.from_pydata(np.concatenate((inner,outer)).tolist(),[],faces)
    backdrop.update()
    obj = bpy.data.objects.new("WGQ_Distant_Estuary",backdrop)
    scene.collection.objects.link(obj)
    backdrop.materials.append(mesh.materials[0])
    obj["geometry_basis"] = "Background extension outside the limits of the scene water surface."
    return obj


def _extend_land(scene, material):
    # The measured basin and its bridge openings are all on the positive-v
    # side. Tuck the inland edge below the back of the existing survey mesh.
    shoreline = [(-12500,190),(-6800,260),(-3200,280),(-1750,370),(-1050,410),
                 (-947,415),(-923,350),(-896,-54),(-826,-93),(-788,-159),
                 (-717,-161),(-691,-375),(-656,-390),(-640,-700),(548,-790),
                 (610,-775),(637,-248),(655,178),(664,315),(745,235),(1390,290),
                 (2700,230),(5200,390),(8200,260),(12500,320)]
    ring = [(-12500,-12500), (12500,-12500), *reversed(shoreline)]
    a = radians(-28.3983)
    c, s = np.cos(a), np.sin(a)
    vertices = [(u*c-v*s, u*s+v*c, -.6) for u,v in ring]
    mesh = bpy.data.meshes.new("WGQ_Inland_Background")
    mesh.from_pydata(vertices, [], [list(range(len(vertices)))])
    mesh.update()
    obj = bpy.data.objects.new("WGQ_Inland_Background", mesh)
    scene.collection.objects.link(obj)
    mesh.materials.append(material)
    obj["geometry_basis"] = "Illustrative mainland background outside the measured port. Not surveyed."
    return obj


def apply_port_environment(scene, output_dir):
    """Assign physically scaled surface textures and the project's daylight rig."""
    folder = Path(output_dir).resolve() / "textures"
    folder.mkdir(parents=True,exist_ok=True)
    materials = _materials(folder)
    inland = _extend_land(scene, materials["backland"])
    estuary = next(o for o in scene.objects if o.get("site_role") == "Water")
    outer_water = _extend_water(scene, estuary)
    trim_backdrops(scene, inland, estuary, outer_water)
    partition_pavement(scene)
    materials["steel"].node_tree.nodes.get("Principled BSDF").inputs["Metallic"].default_value = .82
    periods = {"road":5.5,"concrete":10.0,"apron":12.0,"wheel":4.0,"water":22.0}
    counts = dict.fromkeys(materials,0)
    for obj in tuple(scene.objects):
        path = obj.get("source_prim", obj.name)
        kind = "concrete" if obj.get("site_role") == "MappedBaySurfaces" else _category(str(path))
        if obj == outer_water:
            kind = "water"
        if not kind or obj.type not in {"MESH","CURVE"}:
            continue
        if obj.data.users>1:
            obj.data = obj.data.copy()
        obj.data.materials.clear()
        obj.data.materials.append(materials[kind])
        if obj.type == "MESH" and kind in periods:
            walls = kind in {"apron","concrete"}
            if walls:
                obj.data.materials.append(materials["wall"])
            _uv_metres(obj,periods[kind],walls)
        counts[kind] += 1

    world = bpy.data.worlds.new("WGQ_Day_Harbor_Sky")
    scene.world = world
    world.use_nodes = True
    env = world.node_tree.nodes.new("ShaderNodeTexEnvironment")
    env.location = (-390,80)
    env.image = _sky_panorama(folder)
    bg = world.node_tree.nodes.get("Background")
    bg.inputs["Strength"].default_value = .8
    world.node_tree.links.new(env.outputs["Color"],bg.inputs["Color"])
    world.color = (.32,.43,.5)
    sun = bpy.data.lights.new("WGQ_DaySun","SUN")
    sun.energy = 3.4
    sun.angle = radians(.65)
    sun.color = (1.0,.95,.86)
    light = bpy.data.objects.new("WGQ_DaySun",sun)
    scene.collection.objects.link(light)
    light.rotation_euler = tuple(radians(a) for a in SUN_EULER_DEG)
    scene.render.film_transparent = False
    scene.view_settings.view_transform = "AgX"
    scene["harbor_lighting"] = "Kit day preset. Warm sun and a horizon-corrected panorama from the local project."
    return counts
