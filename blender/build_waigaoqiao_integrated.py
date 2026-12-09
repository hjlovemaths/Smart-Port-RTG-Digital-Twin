"""Compose the finished port blend with the site facilities and operating RTG layouts."""

import math
import json
import sys
from argparse import ArgumentParser
from pathlib import Path
import bpy
import bmesh
from mathutils import Vector
from pxr import Gf, Usd, UsdGeom

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "blender"))
from waigaoqiao_ground_finish import CONCRETE, CONCRETE_ROUGHNESS, linear_rgb

for name in ("WGQ_Cast_Concrete", "WGQ_Apron_Concrete_Panels"):
    material = bpy.data.materials.get(name)
    if material:
        color = (*linear_rgb(CONCRETE), 1)
        material.diffuse_color = color
        material.roughness = CONCRETE_ROUGHNESS
        shader = material.node_tree.nodes["Principled BSDF"]
        for key in ("Base Color", "Roughness", "Normal"):
            for link in tuple(shader.inputs[key].links):
                material.node_tree.links.remove(link)
        shader.inputs["Base Color"].default_value = color
        shader.inputs["Roughness"].default_value = CONCRETE_ROUGHNESS

out = root / "outputs/waigaoqiao"
parser = ArgumentParser(description=__doc__)
parser.add_argument("--views", nargs="+", help="Render only the listed view keys.")
args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else [])
scene = bpy.context.scene
facilities = root / "omniverse/scenes/waigaoqiao_reference_facilities.usdc"
facility_stage = Usd.Stage.Open(str(facilities))
lighting = facility_stage.GetPrimAtPath("/World/WaigaoqiaoReferenceFacilities/Lighting")
if lighting:
    replaced = json.loads(lighting.GetAttribute("replacedFixtures").Get())
    for obj in tuple(bpy.data.objects):
        removed = set(replaced.get(obj.get("source_layer"), ()))
        if not removed:
            continue
        ids = json.loads(obj["source_ids_json"])
        retire = {i for i, source_id in enumerate(ids) if source_id in removed}
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        feature_index = bm.faces.layers.int["source_feature_index"]
        bmesh.ops.delete(bm, geom=[f for f in bm.faces if f[feature_index] in retire], context="FACES")
        bm.to_mesh(obj.data)
        bm.free()
        obj.data.update()
bpy.ops.wm.usd_import(
    filepath=str(facilities),
    import_materials=True,
    import_usd_preview=True,
)
for ob in bpy.context.selected_objects:
    if ob.type == "MESH" and not ob.name.startswith("Planting_"):
        ob.data.polygons.foreach_set("use_smooth", [False] * len(ob.data.polygons))

# Distant yard boxes in the Blender overview retain the Kit inventory, poses and envelopes.
# Batch their outer shells to keep the full-port view usable on the local GPU.
population = Usd.Stage.Open(
    str(root / "outputs/waigaoqiao_blender/Waigaoqiao_Population.usdc")
)
palette = ["526F84", "A05547", "9E9E92", "638682", "BD9E68", "414D5E"]
paints = []
for tint in palette:
    mat = bpy.data.materials.new("Yard " + tint)
    srgb = [int(tint[i : i + 2], 16) / 255 for i in (0, 2, 4)]
    mat.diffuse_color = [
        ((v + 0.055) / 1.055) ** 2.4 if v > 0.04045 else v / 12.92 for v in srgb
    ] + [1]
    mat.use_nodes = True
    next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED").inputs[
        "Base Color"
    ].default_value = mat.diffuse_color
    paints.append(mat)
cache = UsdGeom.XformCache()
for yard in population.GetPrimAtPath("/World/PortPopulation/Yards").GetChildren():
    inst = UsdGeom.PointInstancer(yard)
    points = []
    faces = []
    indices = []
    bounds = [
        UsdGeom.Mesh.Get(population, p).GetExtentAttr().Get()
        for p in inst.GetPrototypesRel().GetTargets()
    ]
    xf = cache.GetLocalToWorldTransform(yard)
    for p, idx in zip(inst.GetPositionsAttr().Get(), inst.GetProtoIndicesAttr().Get()):
        low, high = bounds[idx]
        base = len(points)
        points.extend(
            tuple(xf.Transform(Gf.Vec3d(p[0] + x, p[1] + y, p[2] + z)))
            for z in (low[2], high[2])
            for x, y in (
                (low[0], low[1]),
                (high[0], low[1]),
                (high[0], high[1]),
                (low[0], high[1]),
            )
        )
        faces.extend(
            tuple(base + j for j in face)
            for face in (
                (3, 2, 1, 0),
                (4, 5, 6, 7),
                (0, 1, 5, 4),
                (1, 2, 6, 5),
                (2, 3, 7, 6),
                (3, 0, 4, 7),
            )
        )
        indices.extend([idx % 6] * 6)
    mesh = bpy.data.meshes.new(yard.GetName())
    mesh.from_pydata(points, [], faces)
    mesh.update()
    for mat in paints:
        mesh.materials.append(mat)
    mesh.polygons.foreach_set("material_index", indices)
    scene.collection.objects.link(
        bpy.data.objects.new("Inventory " + yard.GetName(), mesh)
    )
del population
from waigaoqiao_rtg_fleet import add_yard_rtgs

fleet = add_yard_rtgs(
    scene, root / "outputs/waigaoqiao_blender/Waigaoqiao_YardRTGs.usdc"
)
angle = math.radians(-28.3983)


def enu(p):
    x, y, z = p
    return Vector(
        (
            x * math.cos(angle) - y * math.sin(angle),
            x * math.sin(angle) + y * math.cos(angle),
            z,
        )
    )


def cam(name, eye, focus, width):
    ob = bpy.data.objects.new(name, bpy.data.cameras.new(name))
    scene.collection.objects.link(ob)
    ob.location = enu(eye)
    ob.rotation_euler = (enu(focus) - ob.location).to_track_quat("-Z", "Y").to_euler()
    ob.data.clip_end = 5500
    if width:
        ob.data.type = "ORTHO"
        ob.data.ortho_scale = width
    else:
        ob.data.lens = 32
    return ob


hero = cam("办公区与厂区总览", (442, -1040, 352), (335, -606, 1), 508)
street = cam("办公楼前庭", (393, -657, 2.5), (371, -648, 3.2), 0)
overview = cam("全港环境总览", (25, -1450, 2500), (-120, 35, 0), 2680)
district = cam("南侧公共街区", (-85, -903, 146), (-109, -690, 1), 338)
visitor = cam("港建路保安亭与前后道闸", (247, -869, 161), (267, -722, 1), 128)
west = cam("西侧公共配套", (-1044, -279, 334), (-765, -73, 4), 550)
rtg_center = next(
    obj for obj in fleet.objects if obj.name.startswith("RTG_10 ")
).matrix_world.translation
rtg_local = (
    rtg_center.x * math.cos(angle) + rtg_center.y * math.sin(angle),
    -rtg_center.x * math.sin(angle) + rtg_center.y * math.cos(angle),
    11,
)
rx, ry, _ = rtg_local
rtg = cam("堆场 RTG 近景", (rx - 25, ry - 55, 31), rtg_local, 57)
solar = cam("光伏楼沿街配套", (328, -333, 174), (196, -453, 2), 222)
car_lot = cam("车辆集中停放区", (-470, -622, 246), (-409, -453, 0), 290)
car_detail = cam("集中停放区汽车模型", (-424, -470, 12), (-403, -452, 1), 29)
light_cache = UsdGeom.XformCache()


def lamp_camera(key, target, name, offset, width):
    def site_point(prim):
        p = light_cache.GetLocalToWorldTransform(prim).ExtractTranslation()
        return (p[0] * math.cos(angle) + p[1] * math.sin(angle),
                -p[0] * math.sin(angle) + p[1] * math.cos(angle), p[2])

    lamp = min(lighting.GetChild(key).GetChildren(),
               key=lambda prim: math.dist(site_point(prim)[:2], target))
    x, y, base = site_point(lamp)
    height = lamp.GetCustomDataByKey("fixtureHeight")
    focus = (x, y, base + height * .57)
    eye = tuple(a + b for a, b in zip(focus, offset))
    return cam(name, eye, focus, width)


road_lamp = lamp_camera("Road", (278, -780), "道路灯近景", (-17, -26, 3), 20)
yard_lamp = lamp_camera("Yard", (rx, ry), "堆场高杆灯", (-22, -49, 9), 79)
scene.camera = hero
scene.render.engine = "CYCLES"
scene.cycles.samples = 32
scene.cycles.use_denoising = True
scene.cycles.max_bounces = 4
scene.render.resolution_x = 1560
scene.render.resolution_y = 940
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
scene.render.film_transparent = False
scene.view_settings.view_transform = "AgX"
scene.view_settings.exposure = 0.1
scene.render.use_simplify = False
try:
    prefs = bpy.context.preferences.addons["cycles"].preferences
    prefs.compute_device_type = "OPTIX"
    prefs.refresh_devices()
    gpu = [d for d in prefs.devices if d.type == "OPTIX"]
    if gpu:
        for d in prefs.devices:
            d.use = d.type == "OPTIX"
        scene.cycles.device = "GPU"
except Exception as err:
    print("Using available Cycles device", err)
bpy.ops.object.select_all(action="DESELECT")
for screen in bpy.data.screens:
    for area in screen.areas:
        if area.type == "VIEW_3D":
            area.spaces.active.region_3d.view_perspective = "CAMERA"
            area.spaces.active.shading.color_type = "MATERIAL"
scene.render.filepath = "//../waigaoqiao/办公区整体重绘.png"
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.save_as_mainfile(
    filepath=str(root / "outputs/waigaoqiao_blender/外四港_环境整合.blend")
)
views = {
    "south": (district, "南侧公共街区.png"),
    "overview": (overview, "外四港全港环境总览.png"),
    "roadlamp": (road_lamp, "港区道路灯.png"),
    "yardlamp": (yard_lamp, "堆场高杆投光灯.png"),
    "west": (west, "西侧公共配套.png"),
    "office": (hero, "办公区整体重绘.png"),
    "visitor": (visitor, "港建路保安亭与前后道闸.png"),
    "rtg": (rtg, "RTG堆场近景.png"),
    "solar": (solar, "光伏楼沿街配套.png"),
    "lot": (car_lot, "车辆集中停放区.png"),
    "cars": (car_detail, "集中停放区汽车模型.png"),
}
for view in args.views or views:
    ob, filename = views[view]
    scene.camera = ob
    scene.render.filepath = str(out / filename)
    bpy.ops.render.render(write_still=True)
