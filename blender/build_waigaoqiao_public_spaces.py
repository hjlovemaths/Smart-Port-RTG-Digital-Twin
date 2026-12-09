"""Build editable public-space scenery in quay-local metres using Blender.

Run plan_waigaoqiao_landscape.py with Shapely 2.1+ before invoking this script
in background Blender. The exported USD contains all generated geometry.
"""

from math import cos, pi, sin
from pathlib import Path
from collections import defaultdict
import json
from random import Random
import bpy
from mathutils import Vector

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "outputs/waigaoqiao"
import sys

sys.path.insert(0, str(ROOT / "blender"))
from waigaoqiao_ground_finish import CONCRETE, CONCRETE_ROUGHNESS, PAVING_JOINT, linear_rgb

bpy.ops.wm.read_factory_settings(use_empty=True)
plan = json.loads((ROOT / "tmp/waigaoqiao_landscape_meshes.json").read_text("utf8"))
colors = {
    "paving": CONCRETE,
    "trim": "D9D7C9",
    "steel": "45585B",
    "wood": "AD7850",
    "leaves": "548059",
    "sage": "7C995E",
    "bed": "69785C",
    "roof": "50716F",
    "light": "F2E3B8",
}
colors.update(
    glazing="526F77",
    booth="D6DACF",
    signalgreen="419C69",
    signalred="B64439",
    warning="E3B953",
    lawn="849069",
    limestone="C3BFB1",
    joint=PAVING_JOINT,
    gravel=CONCRETE,
    wetland="777D60",
    reed="A5A16C",
    bark="65574A",
    foliage1="536E48",
    foliage2="658455",
    foliage3="738954",
    foliage4="496D51",
    oxide="984F38",
    steelblue="577287",
    ochre="B49864",
    marine="456471",
    boxgray="9D9F95",
)
materials = {}
for key, hexcode in colors.items():
    mat = bpy.data.materials.new(key)
    mat.diffuse_color = (*linear_rgb(hexcode), 1)
    mat.use_nodes = True
    mat.node_tree.nodes.get("Principled BSDF").inputs[
        "Base Color"
    ].default_value = mat.diffuse_color
    materials[key] = mat
materials["paving"].node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value = CONCRETE_ROUGHNESS
for alias in ("asphalt", "walk", "apron", "yardstone"):
    materials[alias] = materials["paving"]


def landscape():
    collection = bpy.data.collections.new("Campus landscape")
    bpy.context.scene.collection.children.link(collection)

    def mesh(name, color, points, faces, smooth=False):
        geometry = bpy.data.meshes.new(name)
        geometry.from_pydata(points, [], faces)
        geometry.validate()
        geometry.update()
        geometry.materials.append(materials[color])
        if smooth:
            geometry.polygons.foreach_set("use_smooth", [True] * len(geometry.polygons))
        collection.objects.link(bpy.data.objects.new(name, geometry))

    for name, color, pts, faces in plan["surfaces"]:
        mesh(name, color, pts, faces)
    groups = defaultdict(lambda: ([], []))

    def shoot(a, b, r1, r2):
        pts, faces = groups["bark"]
        start = len(pts)
        ax = Vector(b) - Vector(a)
        u = ax.cross(Vector((1, 0, 0))).normalized()
        v = ax.normalized().cross(u)
        for center, radius in ((a, r1), (b, r2)):
            for i in range(7):
                angle = i * 2 * pi / 7
                pts.append(
                    tuple(Vector(center) + radius * (cos(angle) * u + sin(angle) * v))
                )
        for i in range(7):
            j = (i + 1) % 7
            faces.append([start + i, start + j, start + 7 + j, start + 7 + i])

    def crown(x, y, z, r, h, color, rng):
        pts, faces = groups[color]
        start = len(pts)
        sides = 11
        for level, (dz, width) in enumerate(
            (
                (-0.94, 0.24),
                (-0.63, 0.76),
                (-0.17, 1),
                (0.34, 0.88),
                (0.75, 0.64),
                (0.96, 0.22),
            )
        ):
            for i in range(sides):
                a = (i + 0.33 * (level % 2)) * 2 * pi / sides
                radius = width * r * rng.uniform(0.82, 1.15)
                pts.append(
                    (
                        x + radius * cos(a),
                        y + radius * sin(a),
                        z + h * (dz + rng.uniform(-0.07, 0.07)),
                    )
                )
        for level in range(5):
            for i in range(sides):
                a = start + level * sides + i
                b = start + level * sides + (i + 1) % sides
                faces.append((a, b, b + sides))
                faces.append((a, b + sides, a + sides))
        faces.append(tuple(start + 5 * sides + i for i in range(sides)))
        faces.append(tuple(start + i for i in reversed(range(sides))))

    for x, y, scale, seed in plan["planting"]:
        rng = Random(seed)
        shoot((x, y, 0.18), (x + 0.13, y, 4.3 * scale), 0.20 * scale, 0.09 * scale)
        for i in range(6):
            a = i * pi / 2.5 + rng.random() * 0.6
            r = (0 if i == 5 else rng.uniform(0.75, 1.35)) * scale
            xx, yy = x + r * cos(a), y + r * sin(a)
            z = (5.1 if i == 5 else rng.uniform(3.4, 4.8)) * scale
            shoot(
                (x, y, scale * (1.6 + 0.15 * i)),
                (xx, yy, z),
                0.11 * scale,
                0.045 * scale,
            )
            crown(
                xx,
                yy,
                z,
                1.58 * scale,
                1.80 * scale,
                "foliage" + str(1 + (seed + i // 3) % 4),
                rng,
            )
        for i in range(4):
            a = rng.random() * 2 * pi
            crown(x + 1.5 * cos(a), y + 1.5 * sin(a), 0.68, 0.75, 0.46, "sage", rng)
    for color, (pts, faces) in groups.items():
        mesh("Planting " + color, color, pts, faces, True)
    pts, faces = [], []
    for x, y, size, seed in plan["grasses"]:
        rng = Random(seed)
        for i in range(11):
            a = rng.uniform(0, 2 * pi)
            dx, dy = cos(a), sin(a)
            r = rng.uniform(0.06, 0.27) * size
            bx, by = x + r * dx, y + r * dy
            start = len(pts)
            pts.extend(
                [
                    (bx - 0.035 * dy, by + 0.035 * dx, 0.224),
                    (bx + 0.035 * dy, by - 0.035 * dx, 0.224),
                    (
                        bx + 0.25 * dx,
                        by + 0.25 * dy,
                        0.224 + rng.uniform(0.42, 0.86) * size,
                    ),
                ]
            )
            faces.append((start, start + 1, start + 2))
    mesh("Sedge drifts", "reed", pts, faces)
    boxes = defaultdict(lambda: ([], []))

    def cuboid(color, x, y, z, dx, dy, dz):
        vertices, indices = boxes[color]
        start = len(vertices)
        vertices.extend(
            [
                (x + a * dx / 2, y + b * dy / 2, z + c * dz)
                for c in (0, 1)
                for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))
            ]
        )
        indices.extend(
            [
                [start + i for i in side]
                for side in (
                    (3, 2, 1, 0),
                    (4, 5, 6, 7),
                    (0, 1, 5, 4),
                    (1, 2, 6, 5),
                    (2, 3, 7, 6),
                    (3, 0, 4, 7),
                )
            ]
        )

    for x, y, levels, seed in plan["freight"]:
        rng = Random(seed)
        for level in range(levels):
            z = 0.075 + level * 2.59
            paint = rng.choice(["oxide", "steelblue", "ochre", "marine", "boxgray"])
            cuboid(paint, x, y, z, 12.15, 2.40, 2.56)
            for end in (-1, 1):
                for i in range(26):
                    cuboid(
                        paint,
                        x - 5.8 + i * 0.46,
                        y + end * 1.204,
                        z + 0.14,
                        0.14,
                        0.052,
                        2.25,
                    )
                for i in (-0.76, -0.25, 0.25, 0.76):
                    cuboid("trim", x + end * 6.09, y + i, z + 0.13, 0.055, 0.052, 2.28)
            for i in range(18):
                cuboid(paint, x - 5.75 + i * 0.67, y, z + 2.55, 0.12, 2.18, 0.045)
    for tint, (pts, faces) in boxes.items():
        mesh("Backlot " + tint, tint, pts, faces)
    boxes.clear()
    for x, y, heading, tiers, seed in plan["storage"]:
        rng = Random(seed)
        for tier in range(tiers):
            tint = rng.choice(["oxide", "steelblue", "ochre", "marine", "boxgray"])
            vertices, _ = boxes[tint]
            first = len(vertices)
            z = 0.13 + 2.59 * tier
            cuboid(tint, 0, 0, z, 12.09, 2.39, 2.55)
            for a in (-1, 1):
                cuboid(tint, 0, a * 1.195, z + 2.45, 12.13, 0.065, 0.11)
                for b in (-1, 1):
                    cuboid(tint, b * 6.02, a * 1.19, z, 0.12, 0.09, 2.56)
            for i in range(first, len(vertices)):
                dx, dy, dz = vertices[i]
                vertices[i] = (
                    x + dx * cos(heading) - dy * sin(heading),
                    y + dx * sin(heading) + dy * cos(heading),
                    dz,
                )
    for tint, (pts, faces) in boxes.items():
        mesh("Reference storage " + tint, tint, pts, faces)


landscape()

shape_meshes = {}

def shape(name, loc, size, color, round_shape=False):
    key = (color, round_shape)
    if key in shape_meshes:
        ob = bpy.data.objects.new(name, shape_meshes[key])
        bpy.context.collection.objects.link(ob)
    else:
        if round_shape:
            bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=2, radius=0.5)
        else:
            bpy.ops.mesh.primitive_cube_add(size=1)
        ob = bpy.context.object
        ob.name = name
        ob.data.materials.append(materials[color])
        shape_meshes[key] = ob.data
    ob.parent = zone
    ob.location = loc
    ob.scale = size
    return ob


def bench(x, y):
    for i in (-0.88, 0.88):
        shape("Bench leg", (x + i, y, 0.36), (0.14, 0.54, 0.44), "steel")
    for i in (-1, 0, 1):
        shape("Seat slat", (x, y + i * 0.17, 0.60), (2.35, 0.15, 0.07), "wood")
    for i in (-0.85, 0.85):
        shape("Back support", (x + i, y + 0.22, 0.78), (0.08, 0.07, 0.56), "steel")
    for z in (0.84, 1.02):
        shape("Back slat", (x, y + 0.22, z), (2.35, 0.08, 0.14), "wood")


def lamp(x, y):
    shape("Lamp base", (x, y, 0.31), (0.38, 0.38, 0.32), "trim")
    shape("Lamp standard", (x, y, 2.18), (0.11, 0.11, 3.7), "steel")
    shape("Downlight", (x + 0.2, y, 4.03), (0.65, 0.30, 0.10), "steel")
    shape("Diffuser", (x + 0.22, y, 3.97), (0.47, 0.23, 0.035), "light")


def planter(x, y, w):
    shape("Raised planter", (x, y, 0.38), (w, 2.1, 0.43), "trim")
    shape("Planting soil", (x, y, 0.60), (w - 0.22, 1.86, 0.08), "bed")
    n = max(1, int(w / 1.4))
    for i in range(n):
        shape(
            "Shrub",
            (x + w * ((i + 0.5) / n - 0.5), y, 0.95),
            (1.35, 1.44, 0.94),
            ("sage", "leaves")[i % 2],
            True,
        )


def pergola(x, y):
    for dx in (-3.5, 3.5):
        for dy in (-1.18, 1.18):
            shape("Pergola column", (x + dx, y + dy, 1.65), (0.14, 0.14, 3.0), "steel")
    for dy in (-1.18, 1.18):
        shape("Roof beam", (x, y + dy, 3.15), (7.65, 0.15, 0.22), "steel")
    for i in range(20):
        shape("Roof louvre", (x - 3.8 + i * 0.4, y, 3.32), (0.26, 3.20, 0.12), "wood")
    for dx in (-1.85, 1.85):
        bench(x + dx, y)


def rack(x, y):
    for dx in (-0.38, 0.38):
        shape("Cycle stand leg", (x + dx, y, 0.62), (0.075, 0.075, 0.94), "steel")
    shape("Stand rail", (x, y, 1.10), (0.82, 0.08, 0.08), "steel")


def visitor_parking(parking_zone):
    global zone

    def assembly(name):
        node = bpy.data.objects.new(name, None)
        bpy.context.collection.objects.link(node)
        node.parent = parking_zone
        return node

    zone = parking_zone
    for i in range(9):
        shape(
            "Parking stall stripe",
            (-10 + i * 2.55, 5, 0.205),
            (0.10, 4.7, 0.025),
            "trim",
        )
    for x in (-12.43, 12.43):
        shape("Pavement curb", (x, 1, 0.28), (0.21, 13, 0.18), "trim")
    # Mark the pedestrian route from the forecourt to the back sidewalk.
    shape("Walk to crossing", (1.48, -6.04, 0.205), (1.46, 6.92, 0.025), "walk")
    for i in range(10):
        shape(
            "Pedestrian crossing",
            (1.48, -2.15 + i * 0.50, 0.204),
            (1.46, 0.27, 0.025),
            "trim",
        )
    shape("Parking pedestrian bay", (1.48, 5.38, 0.205), (1.46, 5.82, 0.03), "walk")
    shape("Rear sidewalk", (0, 8.88, 0.205), (22.40, 1.19, 0.03), "walk")

    def car_shell(name, bottom, top, side_tint, top_tint):
        def ring(section):
            half_width, front, rear, z = section
            return [(sx * half_width * factor, y, z) for sx, factor, y in (
                (-1, 0.76, front), (1, 0.76, front), (1, 1, front + 0.25), (1, 1, rear - 0.25),
                (1, 0.76, rear), (-1, 0.76, rear), (-1, 1, rear - 0.25), (-1, 1, front + 0.25))]

        vertices = ring(bottom) + ring(top)
        faces = [tuple(reversed(range(8))), tuple(range(8, 16))]
        faces.extend((i, (i + 1) % 8, (i + 1) % 8 + 8, i + 8) for i in range(8))
        geo = bpy.data.meshes.new(name)
        geo.from_pydata(vertices, [], faces)
        geo.materials.append(materials[side_tint])
        geo.materials.append(materials[top_tint])
        geo.polygons[1].material_index = 1
        geo.update()
        obj = bpy.data.objects.new(name, geo)
        bpy.context.collection.objects.link(obj)
        obj.parent = zone

    for bay, paint in ((0, "steelblue"), (2, "booth"), (6, "oxide")):
        zone = assembly("Parked passenger car")
        zone.location = (-10 + (bay + 0.5) * 2.55, 5, 0)
        zone.rotation_euler.z = pi if bay == 2 else 0
        car_shell("Painted coachwork", (0.86, -2.12, 2.12, 0.53), (0.91, -2.15, 2.15, 0.99), paint, paint)
        car_shell("Glazed cabin and roof", (0.79, -1.30, 1.35, 0.99), (0.67, -0.62, 0.70, 1.64), "glazing", paint)
        for side in (-1, 1):
            for axle in (-1.32, 1.32):
                bpy.ops.mesh.primitive_cylinder_add(vertices=16, radius=0.30, depth=0.15)
                wheel = bpy.context.object
                wheel.name = "Road wheel"
                wheel.parent = zone
                wheel.location = (side * 0.84, axle, 0.49)
                wheel.rotation_euler.y = pi / 2
                wheel.data.materials.append(materials["steel"])
                shape("Wheel hub", (side * 0.92, axle, 0.49), (0.055, 0.31, 0.31), "trim", True)
            shape("Headlamp", (side * 0.50, -2.15, 0.88), (0.28, 0.05, 0.09), "light")
            shape("Tail lamp", (side * 0.50, 2.15, 0.88), (0.30, 0.05, 0.09), "signalred")
    zone = parking_zone


for name, kind, x, y, w, h in plan["facilities"]:
    zone = bpy.data.objects.new(name, None)
    bpy.context.collection.objects.link(zone)
    zone.location = (x, y, 0)
    shape(
        "Paving",
        (0, 0, 0.13),
        (w, h, 0.12),
        "asphalt" if kind == "parking" else "paving",
    )
    lamp(-w / 2 + 1, -h / 2 - 2.8 if kind == "publichall" else -h / 2 + 0.8)
    if kind == "garden":
        for side in (-1, 1):
            planter(0, side * (h / 2 - 1.5), w - 4)
        for bx in (-w * 0.32, 0, w * 0.32):
            bench(bx, 1.4)
            shape("Tree trunk", (bx, -h / 2 + 1.5, 2), (0.27, 0.29, 3.5), "wood")
            shape(
                "Shade canopy", (bx, -h / 2 + 1.6, 4.1), (4.1, 3.1, 3.4), "leaves", True
            )
    elif kind == "publichall":
        tall = 4.65 if name in ("DriverLounge", "WestCanteen") else 3.8
        shape("Forecourt", (0, -h / 2 - 1.6, 0.12), (w + 2, 3.6, 0.10), "paving")
        shape("Raised base", (0, 0, 0.25), (w, h, 0.33), "trim")
        shape("Public hall", (0, 0, tall / 2 + 0.42), (w, h, tall), "booth")
        shape("Parapet cap", (0, 0, tall + 0.49), (w + 0.48, h + 0.48, 0.19), "roof")
        for side in (-1, 1):
            shape(
                "Roof gutter",
                (0, side * h / 2, tall + 0.36),
                (w + 0.36, 0.20, 0.18),
                "steel",
            )
            shape(
                "Downpipe",
                (side * (w / 2 - 0.55), -h / 2 - 0.08, tall / 2),
                (0.11, 0.13, tall),
                "steel",
            )
            shape(
                "Rear service window",
                (side * 0.28 * w, h / 2 + 0.045, 2.3),
                (2.45, 0.11, 1.05),
                "glazing",
            )
        for i in (-1, 1):
            gx = i * w * 0.18
            shape(
                "Roof ventilation plinth",
                (gx, h / 4, tall + 0.61),
                (1.85, 1.28, 0.18),
                "trim",
            )
            shape(
                "Ventilation cabinet",
                (gx, h / 4, tall + 0.95),
                (1.64, 1.12, 0.55),
                "steel",
            )
            for j in range(5):
                shape(
                    "Ventilation louvre",
                    (gx - 0.58 + j * 0.29, h / 4 - 0.57, tall + 0.94),
                    (0.052, 0.04, 0.36),
                    "trim",
                )
        shape("Verandah roof", (0, -h / 2 - 0.93, 3.20), (w + 1, 2.45, 0.25), "roof")
        for i in range(5):
            px = (i - 2) * w * 0.20
            if i != 2:
                shape(
                    "Verandah post",
                    (px, -h / 2 - 1.93, 1.69),
                    (0.17, 0.17, 3.04),
                    "steel",
                )
                shape(
                    "Window surround",
                    (px, -h / 2 - 0.06, 1.92),
                    (w * 0.16, 0.17, 1.74),
                    "steel",
                )
                shape(
                    "Glazed opening",
                    (px, -h / 2 - 0.16, 1.92),
                    (w * 0.16 - 0.18, 0.07, 1.56),
                    "glazing",
                )
                shape(
                    "Opening divider",
                    (px, -h / 2 - 0.22, 1.92),
                    (0.07, 0.07, 1.56),
                    "trim",
                )
        shape("Entry doors", (0, -h / 2 - 0.12, 1.36), (1.94, 0.24, 2.38), "glazing")
        shape("Door stile", (0, -h / 2 - 0.26, 1.36), (0.08, 0.08, 2.38), "trim")
        for x in (-0.15, 0.15):
            shape("Entrance pull", (x, -h / 2 - 0.28, 1.31), (0.04, 0.08, 0.45), "trim")
        shape(
            "Recessed entrance mat",
            (0, -h / 2 - 0.63, 0.172),
            (1.94, 0.80, 0.009),
            "steel",
        )
        shape(
            "Door canopy light", (0, -h / 2 - 0.86, 3.057), (1.15, 0.14, 0.045), "light"
        )
        bench(-w * 0.33, -h / 2 - 1.0)
        planter(w * 0.31, -h / 2 - 2.75, w * 0.24)
    elif kind == "shelter":
        pergola(-2, 0)
        planter(w / 2 - 3, 1.5, 4)
    elif kind == "bikes":
        for i in range(7):
            rack(-w / 2 + 2.2 + i * 1.55, 0.4)
        planter(0, h / 2 - 1.1, w - 3)
    elif kind == "seats":
        for by in (-6, -2, 2, 6):
            bench(0, by)
    else:
        visitor_parking(zone)
    if kind != "parking":
        bin_y = -h / 2 - 1 if kind == "publichall" else -h / 2 + 0.75
        shape("Bin body", (w / 2 - 0.8, bin_y, 0.67), (0.5, 0.53, 0.96), "steel")
        shape("Bin hood", (w / 2 - 0.8, bin_y, 1.25), (0.57, 0.59, 0.10), "roof")

bpy.context.scene.unit_settings.system = "METRIC"
bpy.context.preferences.filepaths.save_version = 0
bpy.ops.wm.usd_export(
    filepath=str(ROOT / "omniverse/assets/WaigaoqiaoPublicSpaces.usdc"),
    root_prim_path="/PublicSpaces",
    export_animation=False,
)
bpy.ops.wm.save_as_mainfile(filepath=str(OUTPUT / "港区公共空间.blend"))
