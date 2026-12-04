"""Build a standalone, metre-scale Blender port from the local IECS map.

    blender --background --factory-startup --python-exit-code 1 \
        --python blender/build_waigaoqiao_port.py -- --render
"""

from argparse import ArgumentParser
from collections import Counter, defaultdict
import json
from math import ceil, cos, radians, sin
from pathlib import Path
import sys

import bpy
from mathutils import Quaternion, Vector
from mathutils.geometry import delaunay_2d_cdt

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from waigaoqiao_arrows import build_lane_arrows
from waigaoqiao_bays import build_bays, collection, mesh_object
from waigaoqiao_iecs import LocalENU, geojson_features, shapefile_features


ROOT = SCRIPT_DIR.parent
MAP = ROOT / "doc" / "map" / "iecs"
ORIGIN = (121.6457, 31.3348)
QUAY_ANGLE = radians(-28.3983)
ROAD_Z = 0.045
DIVIDER_Z = 0.062
ROAD_CLASSES = {
    "1": ("Primary roads", "road"),
    "2": ("Cross roads", "road"),
    "3": ("Yard work lanes", "work_road"),
    "4": ("Quayside roads", "quay_road"),
    "5": ("Approach bridge roads", "bridge_road"),
    "9": ("Internal and service roads", "work_road"),
    "12": ("Bridge connector roads", "bridge_road"),
    "16": ("Gangjian Road and gates", "road"),
}

# Site perimeter traced around the mapped road and yard extent in quay axes.
# The source supplies paving and road vectors but no surveyed land edge.
LAND_OUTLINE = [
    (-943, -72), (-942, 480), (-842, 480), (-838, 529), (-610, 522),
    (-594, 486), (-541, 470), (-538, 415), (-513, 414), (-505, 477),
    (-467, 477), (-224, 456), (-217, 392), (128, 368), (145, 371),
    (145, 422), (226, 419), (244, 362), (340, 357), (340, 378),
    (417, 378), (426, 348), (646, 335), (664, 315), (611, -850),
    (-682, -739), (-689, -395), (-742, -394), (-741, -175),
    (-843, -173), (-856, -75),
]


def quay_axes(east_north):
    east, north = east_north
    c, s = cos(QUAY_ANGLE), sin(QUAY_ANGLE)
    return c * east + s * north, -s * east + c * north


def enu(along_across):
    along, across = along_across
    c, s = cos(QUAY_ANGLE), sin(QUAY_ANGLE)
    return c * along - s * across, s * along + c * across


def color(hex_rgb):
    channels = (int(hex_rgb[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return (*(v / 12.92 if v < 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in channels), 1.0)


def make_materials():
    palette = {
        "water": "183448", "land": "485661", "wall": "31414A", "deck": "879BA7",
        "road": "758591", "work_road": "5B6D79", "quay_road": "A3AEB4",
        "bridge_road": "AAB6BF", "yard": "547E89", "yard_focus": "2C909E",
        "bay": "72A8AA", "bay_focus": "55BDC5", "guide": "E3B66B",
        "paint": "E8F4F1", "arrow_paint": "F3F4E9", "white_line": "D4DEE1", "yellow_line": "D4AD62",
        "virtual": "5DABC3", "path": "69D5DA", "crossing": "EAAE70",
        "platform": "959F8D", "footprint": "BBC0B4", "rail": "DC9059",
    }
    materials = {}
    for name, hex_rgb in palette.items():
        mat = bpy.data.materials.new(name.replace("_", " ").title())
        mat.diffuse_color = color(hex_rgb)
        mat.roughness = 0.78
        materials[name] = mat
    return materials


def projected(features, project):
    return [(attrs, [[project(point) for point in part] for part in parts]) for attrs, parts in features]


def clean_ring(part):
    points = []
    for point in part:
        if not points or point != points[-1]:
            points.append(point)
    if points and points[0] == points[-1]:
        points.pop()
    return points


def signed_area(points):
    return sum(x * by - bx * y for (x, y), (bx, by) in zip(points, points[1:] + points[:1])) / 2


def in_ring(point, ring):
    x, y = point
    inside = False
    for (a, b), (c, d) in zip(ring, ring[1:] + ring[:1]):
        if (b > y) != (d > y) and x < (c - a) * (y - b) / (d - b) + a:
            inside = not inside
    return inside


def polygon_geometry(parts):
    rings = [ring for part in parts if len(ring := clean_ring(part)) >= 3]
    if not rings:
        raise ValueError("Expected a polygon with three distinct points")
    if len(rings) == 1:
        ring = rings[0]
        return ring if signed_area(ring) > 0 else ring[::-1], [tuple(range(len(ring)))]

    points, edges = [], []
    for ring in rings:
        start = len(points)
        points.extend(ring)
        edges.extend((start + i, start + (i + 1) % len(ring)) for i in range(len(ring)))
    vertices, _, faces, *_ = delaunay_2d_cdt([Vector(p) for p in points], edges, [], 0, 0.00001)
    points = [tuple(p) for p in vertices]
    retained = []
    for face in faces:
        triangle = [points[i] for i in face]
        x, y = (sum(values) / len(face) for values in zip(*triangle))
        if in_ring((x, y), rings[0]) and not any(in_ring((x, y), hole) for hole in rings[1:]):
            retained.append(face if signed_area(triangle) > 0 else face[::-1])
    return points, retained


def surface(name, layer, parts, elevation, material, attrs=None):
    points, faces = polygon_geometry(parts)
    east, north = points[0]
    obj = mesh_object(name, layer, [(x - east, y - north, 0) for x, y in points], faces, material=material)
    obj.location = (east, north, elevation)
    if attrs:
        for key, value in attrs.items():
            obj[key] = value
    return obj


def slab(name, layer, points, top, bottom, materials, top_material, source):
    ring = points if signed_area(points) > 0 else points[::-1]
    vertices = [(x, y, z) for z in (top, bottom) for x, y in ring]
    count = len(ring)
    faces = [tuple(range(count)), tuple(reversed(range(count, count * 2)))]
    for i in range(count):
        k = (i + 1) % count
        faces.append((k, i, i + count, k + count))
    obj = mesh_object(name, layer, vertices, faces, material=materials[top_material])
    obj.data.materials.append(materials["wall"])
    for face in list(obj.data.polygons)[1:]:
        face.material_index = 1
    obj["geometry_basis"] = source
    return obj


def convex_hull(points):
    ordered = sorted(set(points))

    def half(sequence):
        path = []
        for point in sequence:
            while len(path) > 1:
                ax, ay = path[-2]
                bx, by = path[-1]
                cx, cy = point
                if (bx - ax) * (cy - ay) > (by - ay) * (cx - ax):
                    break
                path.pop()
            path.append(point)
        return path[:-1]

    return half(ordered) + half(reversed(ordered))


def expanded_hull(points, margin):
    return convex_hull([
        (x + dx, y + dy) for x, y in points
        for dx, dy in ((-margin, -margin), (-margin, margin), (margin, -margin), (margin, margin))
    ])


def bridge_outline(rings, shoulder=0.7):
    # Scan perpendicular to the span so the deck follows bends and local flares.
    edges = [edge for ring in rings for edge in zip(ring, ring[1:] + ring[:1])]
    stakes = [v for ring in rings for _, v in ring]
    low, high = min(stakes), max(stakes)
    count = ceil((high - low) / 3)
    cuts = []
    for index in range(count + 1):
        v = low + (high - low) * index / count
        intersections = [a + (c - a) * (v - b) / (d - b)
                         for (a, b), (c, d) in edges if b != d and min(b, d) <= v <= max(b, d)]
        if intersections:
            cuts.append((min(intersections) - shoulder, max(intersections) + shoulder, v))
    return [(left, v) for left, _, v in cuts] + [(right, v) for _, right, v in reversed(cuts)]


def polyline_object(name, layer, records, elevation, width, material, source):
    curve = bpy.data.curves.new(name, "CURVE")
    curve.dimensions = "3D"
    curve.resolution_u = 1
    curve.bevel_depth = width / 2
    curve.bevel_resolution = 0
    curve.materials.append(material)
    index = []
    for attrs, parts in records:
        start = len(curve.splines)
        for part in parts:
            if len(part) < 2:
                continue
            spline = curve.splines.new("POLY")
            spline.points.add(len(part) - 1)
            spline.points.foreach_set("co", [coordinate for x, y in part for coordinate in (x, y, elevation, 1)])
        index.append({"first_spline": start, "spline_count": len(curve.splines) - start, **attrs})
    obj = bpy.data.objects.new(name, curve)
    layer.objects.link(obj)
    obj["source_layer"] = source
    obj["feature_count"] = len(records)
    obj["spline_source_index"] = json.dumps(index, ensure_ascii=False, separators=(",", ":"))
    return obj


def add_paths(name, layer, records, elevation, width, material, source):
    for start in range(0, len(records), 150):
        polyline_object(f"{name} · {start // 150 + 1:02d}", layer, records[start:start + 150],
                        elevation, width, material, source)


def load_layers(project):
    roads = projected(geojson_features(MAP / "webapp" / "tb_road_belt.geojson"), project)
    layers = {}
    for name in ("road_vector", "lane_vector", "lane_divider", "road_jnetwork", "obj_road_connection",
                 "obj_bayposition", "obj_platform", "obj_pillar", "obj_poles"):
        layers[name] = projected(shapefile_features(MAP / (name + ".shp")), project)
    return roads, layers


def build_ground(ground, roads, materials):
    slab("Inferred landside pavement extent", ground, [enu(p) for p in LAND_OUTLINE],
         -0.035, -6.0, materials, "land", "Approximate outline traced around IECS mapped paving")
    quay_points = []
    bridge_rings = defaultdict(list)
    for attrs, parts in roads:
        if attrs["rfc"] == "4":
            quay_points.extend(quay_axes(p) for ring in parts for p in ring)
        if attrs["rfc"] == "5":
            bridge_rings[attrs["rname"]].append([quay_axes(p) for p in clean_ring(parts[0])])
        if attrs["rfc"] == "12":
            slab(f"Connector deck · {attrs['rname']} · {attrs['rvid']}", ground, clean_ring(parts[0]),
                 -0.012, -1.4, materials, "deck", "IECS connector road geometry, estimated depth")
    # Reconstruct the deck edge and uninterrupted concrete behind the road polygons.
    outline = expanded_hull(quay_points + [(-735, 717), (-735, 766), (722, 766), (722, 720)], 6)
    slab("Inferred quayside deck", ground, [enu(p) for p in outline],
         0.005, -5.8, materials, "deck", "Frontage roads and operator's 1,469 m mainline quay length")
    for name, rings in sorted(bridge_rings.items()):
        outline = bridge_outline(rings)
        slab(f"Inferred approach deck · {name}", ground, [enu(p) for p in outline],
             -0.012, -1.7, materials, "deck", "Outline estimated from the named IECS approach-bridge roads")
    sea = [enu(p) for p in [(-3200, -2800), (3100, -2800), (3100, 2700), (-3200, 2700)]]
    water = surface("Water surface", ground, [sea], -5.4, materials["water"])
    water["geometry_basis"] = "Model reference height, source is a 2D plan"


def build_roads(collection_root, roads, vectors, materials):
    by_id = {attrs["rvid"]: attrs for attrs, _ in vectors}
    road_layers = {code: collection(name, collection_root) for code, (name, _) in ROAD_CLASSES.items()}
    for attrs, parts in roads:
        source_id = attrs["rvid"]
        road_class = attrs["rfc"]
        full_attrs = {**by_id[source_id], **attrs, "source_layer": "tb_road_belt.geojson"}
        surface(f"{attrs['rname']} · {source_id}", road_layers[road_class], parts, ROAD_Z,
                materials[ROAD_CLASSES[road_class][1]], full_attrs)


def build_lane_markings(paint_layer, route_layer, layers, materials):
    records = defaultdict(list)
    for feature in layers["lane_divider"]:
        attrs, _ = feature
        material = {"1": "white_line", "2": "yellow_line"}.get(attrs["color"], "white_line")
        records[material if attrs["logical"] == "1" else "virtual"].append(feature)
    for material in ("white_line", "yellow_line"):
        add_paths(material.replace("_", " ").title(), paint_layer, records[material],
                  DIVIDER_Z, 0.15, materials[material], "lane_divider.shp")
    add_paths("Virtual lane dividers", collection("Virtual lane dividers", route_layer), records["virtual"],
              DIVIDER_Z, 0.07, materials["virtual"], "lane_divider.shp")
    networks = (
        ("road_vector", "Road centre lines", "path", 0.22),
        ("lane_vector", "Lane centre lines and connectors", "path", 0.12),
        ("road_jnetwork", "Intersection turn paths", "crossing", 0.16),
        ("obj_road_connection", "Fixtures to lane connections", "virtual", 0.10),
    )
    for key, name, material, width in networks:
        add_paths(name, collection(name, route_layer), layers[key], 0.19,
                  width, materials[material], key + ".shp")


def build_fixtures(layer, features, materials):
    for key, name, material, elevation in (
        ("obj_platform", "Platform footprints", "platform", 0.088),
        ("obj_pillar", "Pillar footprints", "footprint", 0.089),
        ("obj_poles", "Pole footprints", "footprint", 0.090),
    ):
        target = collection(name, layer)
        for attrs, parts in features[key]:
            surface(f"{name} · {attrs['id']}", target, parts, elevation, materials[material],
                    {**attrs, "source_layer": key + ".shp"})


def build_rails(layer, materials):
    rail_elev = 0.105
    gauge = 30.0
    for name, across in (("Waterside", 768.5), ("Landside", 768.5 - gauge)):
        points = [enu((along, across)) for along in (-720, 697)]
        attrs = {"rail_gauge_m": gauge, "rail_alignment": "Estimated from Frontage Road 1",
                 "gauge_source": "SIPG Hudong crane procurement, 2026"}
        obj = polyline_object(f"{name} mainline STS rail · inferred", layer, [(attrs, [points])],
                              rail_elev, 0.32, materials["rail"], "Reconstruction")
        for key, value in attrs.items():
            obj[key] = value


def make_camera(scene, layer, name, along_across, scale, angle):
    camera = bpy.data.cameras.new(name)
    camera.type = "ORTHO"
    camera.ortho_scale = scale
    camera.clip_end = 15000
    obj = bpy.data.objects.new(name, camera)
    layer.objects.link(obj)
    obj.location = (*along_across, 1800)
    obj.rotation_euler.z = angle
    scene.camera = obj
    return obj


def configure_scene(scene):
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.length_unit = "METERS"
    scene.unit_settings.scale_length = 1.0
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.render.resolution_x = 2100
    scene.render.resolution_y = 1840
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.view_settings.view_transform = "Standard"
    display = scene.display.shading
    display.light = "FLAT"
    display.color_type = "MATERIAL"
    display.show_object_outline = False
    display.show_shadows = False
    display.show_cavity = False
    display.background_type = "WORLD"
    scene.world.color = (0.016, 0.028, 0.04)


def configure_viewport(center, distance):
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                view = area.spaces.active
                view.clip_end = 15000
                view.overlay.show_overlays = False
                view.shading.light = "FLAT"
                view.shading.color_type = "MATERIAL"
                view.shading.show_cavity = False
                view.shading.show_object_outline = False
                view.region_3d.view_perspective = "ORTHO"
                view.region_3d.view_location = (*center, 0)
                view.region_3d.view_distance = distance
                view.region_3d.view_rotation = Quaternion((0, 0, 1), QUAY_ANGLE)


def set_exclusions(view_layer, *targets):
    def visit(visible_collection):
        if visible_collection.collection in targets:
            visible_collection.exclude = True
            return
        for child in visible_collection.children:
            visit(child)

    visit(view_layer.layer_collection)


def add_notes(scene, counts):
    scene["source_crs"] = "WGS84; ECEF projected to local ENU, X east, Y north, Z up"
    scene["origin_longitude"] = ORIGIN[0]
    scene["origin_latitude"] = ORIGIN[1]
    scene["source_feature_counts"] = json.dumps(counts, ensure_ascii=False)
    scene["model_limits"] = "Source is 2D. Land outlines, vertical levels and crane rail alignment are estimates."
    notes = bpy.data.texts.new("外四港模型说明")
    notes.write(
        "外高桥港区四期｜上海沪东集装箱码头\n\n"
        "01 实测底图：按 IECS 经纬度投影导入道路面、物理标线和原始堆场。\n"
        "车道方向箭头根据实体车道行进方向和允许转向生成。箭头形状和落点为绘制示意。\n"
        "02 项目尺寸贝位：在原堆场中心附近按原朝向布置项目贝位。奇贝长 2.475 m、宽 20 m、"
        "节距 2.675 m；偶贝跨相邻两个奇贝，长 5.15 m。\n"
        "03 交通路径：显示道路中心线、车道中心线、路口转向及设施接线。曲线对象的自定义属性保存"
        "源记录、首条样条序号和样条数量。\n"
        "02 可复制贝位场景：1C–4C 使用项目 X/Y 坐标。15–45 按截图横排，块间净距取项目 7.4 m。"
        "可在其他 .blend 中通过文件 > 追加，选择所需 Collection。\n\n"
        "地理坐标原点为 121.6457°E、31.3348°N。X 向东、Y 向北、Z 向上，单位米。"
        "道路及贝位源为二维数据，陆域边线、水位、甲板厚度均为建模估算。\n"
        "沿前沿一路重建的双线为主线岸桥轨道参考，只有 30 m 轨距有对应的设备招标依据，"
        "轨道偏移和起止点由路面估算。堆场采用轮胎吊，项目轮迹单独使用。"
        "源文件没有独立铁路、支线岸桥轨道或高程测量图层。\n\n"
        "码头设备与引桥数量 https://www.sect.com.cn/facilities\n"
        "岸桥 30 m 轨距 https://www.ebnew.com/businessShow/709295252-recommendDetail.html\n"
    )


def render_previews(scene, overview, lane_camera, library, library_camera, map_layer, library_layer, output):
    for active_scene, camera, active_layer, filename, resolution in (
        (scene, overview, map_layer, "外四港_总图.png", (2100, 1840)),
        (scene, lane_camera, map_layer, "外四港_车道箭头.png", (1600, 960)),
        (library, library_camera, library_layer, "外四港_15至45贝位.png", (2400, 220)),
    ):
        bpy.context.window.scene = active_scene
        bpy.context.window.view_layer = active_layer
        active_scene.camera = camera
        active_scene.render.resolution_x, active_scene.render.resolution_y = resolution
        active_scene.render.filepath = str(output / filename)
        bpy.ops.render.render(write_still=True, layer=active_layer.name)


def main(args):
    output = (ROOT / args.output).resolve()
    project = LocalENU(*ORIGIN)
    roads, features = load_layers(project)
    scene = bpy.context.scene
    for obj in list(scene.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for child in list(scene.collection.children):
        scene.collection.children.unlink(child)
    scene.name = "01 外四港码头"
    configure_scene(scene)
    materials = make_materials()

    library = bpy.data.scenes.new("02 可复制贝位")
    library.world = scene.world
    configure_scene(library)
    library.render.resolution_x = 2400
    library.render.resolution_y = 220
    copy_root = collection("Copy to other projects", library.collection)
    library_cameras = collection("Copy views", library.collection)
    library_camera = make_camera(library, library_cameras, "15–45 Bay Row", (224, -35), 475, 0)

    ground = collection("01 地面与码头结构 · Ground", scene.collection)
    road_layer = collection("02 道路面 · Roads", scene.collection)
    painted = collection("03 实体标线 · Pavement markings", scene.collection)
    mapped = collection("04 GIS 堆场 · Surveyed yards", scene.collection)
    fitted = collection("05 项目尺寸贝位 · Fitted yards", scene.collection)
    paths = collection("06 车行轨迹 · Traffic paths", scene.collection)
    rails = collection("07 岸桥轨道参考 · Inferred STS rails", scene.collection)
    fixtures = collection("08 设施底图 · Platform and fixture footprints", scene.collection)
    cameras = collection("09 视角 · Cameras", scene.collection)

    build_ground(ground, roads, materials)
    build_roads(road_layer, roads, features["road_vector"], materials)
    build_lane_markings(painted, paths, features, materials)
    arrow_stats = build_lane_arrows(painted, features["lane_vector"], materials["arrow_paint"])
    build_rails(rails, materials)
    build_fixtures(fixtures, features, materials)
    bay_stats = build_bays(features["obj_bayposition"], mapped, fitted, copy_root, materials)
    lane_camera = make_camera(scene, cameras, "Lane arrows close-up · 15/25", enu((-223, 192)), 142, QUAY_ANGLE)
    overview = make_camera(scene, cameras, "Terminal overview", enu((-85, -30)), 2000, QUAY_ANGLE)
    configure_viewport(enu((-85, -30)), 1900)

    map_layer = scene.view_layers[0]
    map_layer.name = "01 实测底图"
    fitted_layer = scene.view_layers.new("02 项目尺寸贝位")
    routes_layer = scene.view_layers.new("03 交通路径")
    set_exclusions(map_layer, fitted, paths)
    set_exclusions(fitted_layer, paths)
    set_exclusions(routes_layer, fitted, painted, paths.children["Virtual lane dividers"])
    fitted_layer.use = False
    routes_layer.use = False
    library_layer = library.view_layers[0]
    set_exclusions(library_layer, copy_root.children["1C–4C · project coordinates"])
    library_layer.name = "15–45 横排"
    project_layer = library.view_layers.new("1C–4C 项目坐标")
    set_exclusions(project_layer, copy_root.children["15–45 · horizontal copy row"])
    project_layer.use = False

    counts = {name: len(records) for name, records in features.items()}
    counts["tb_road_belt"] = len(roads)
    counts["road_classes"] = dict(Counter(attrs["rfc"] for attrs, _ in roads))
    counts["lane_arrows"] = arrow_stats
    counts.update(bay_stats)
    add_notes(scene, counts)

    output.mkdir(parents=True, exist_ok=True)
    bpy.context.window.scene = scene
    bpy.context.window.view_layer = map_layer
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(output / "外四港码头.blend"), compress=True)
    print("WAIGAOQIAO_MODEL " + json.dumps(counts, ensure_ascii=True), flush=True)
    if args.render:
        render_previews(scene, overview, lane_camera, library, library_camera, map_layer, library_layer, output)


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "outputs" / "waigaoqiao")
    parser.add_argument("--render", action="store_true")
    main(parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []))
