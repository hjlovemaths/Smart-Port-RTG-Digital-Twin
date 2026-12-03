"""Import surveyed bay footprints and create a project-sized yard layout."""

from collections import defaultdict
import json
from math import atan2, degrees, hypot, pi, radians
from pathlib import Path
import sys

import bpy

PROJECT_SCRIPTS = Path(__file__).resolve().parents[1] / "omniverse" / "scripts"
if str(PROJECT_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(PROJECT_SCRIPTS))

from yard_coordinate_mapping import (
    BAY_GAP_M,
    BAY_LENGTH_M,
    BAY_WIDTH_M,
    BLOCK_GAP_M,
    RTG_TIRE_TRACK_OFFSETS_X_M,
    YARD_BLOCKS,
    bay_scene_y_m,
)

BAY_PITCH_M = BAY_LENGTH_M + BAY_GAP_M
EVEN_BAY_LENGTH_M = 2 * BAY_LENGTH_M + BAY_GAP_M
MAP_ODD_Z = 0.075
MAP_EVEN_Z = 0.073
MAP_LABEL_Z = 0.095
MAP_LABEL_ANGLE = radians(-28.3983)
FIT_PAD_Z = 0.112
FIT_BAY_Z = 0.120
FIT_MARK_Z = 0.126
RTG_GUIDE_WIDTH_M = 0.12
RTG_GUIDE_GAUGE_M = max(RTG_TIRE_TRACK_OFFSETS_X_M) - min(RTG_TIRE_TRACK_OFFSETS_X_M)
FOCUS_AREAS = {"1C", "2C", "3C", "4C", "15", "25", "35", "45"}

# Each character uses short strokes so all bay numbers in an area can share one mesh.
DIGITS = (
    "abcdef", "bc", "abdeg", "abcdg", "bcfg",
    "acdfg", "acdefg", "abc", "abcdefg", "abcdfg",
)
STROKES = {
    "a": (0.18, 0.54, 0.29, 0.052),
    "b": (0.33, 0.42, 0.052, 0.23),
    "c": (0.33, 0.15, 0.052, 0.23),
    "d": (0.18, 0.03, 0.29, 0.052),
    "e": (0.03, 0.15, 0.052, 0.23),
    "f": (0.03, 0.42, 0.052, 0.23),
    "g": (0.18, 0.28, 0.29, 0.052),
}


def collection(name, parent):
    result = bpy.data.collections.new(name)
    parent.children.link(result)
    return result


def mesh_object(name, layer, vertices, faces=(), edges=(), material=None, parent=None):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, edges, faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    layer.objects.link(obj)
    obj.parent = parent
    if material:
        mesh.materials.append(material)
    return obj


def face_attribute(mesh, name, values):
    attribute = mesh.attributes.new(name, "INT", "FACE")
    attribute.data.foreach_set("value", values)


def quad(vertices, faces, x, y, width, length, z):
    xl, xh = x - width / 2, x + width / 2
    yl, yh = y - length / 2, y + length / 2
    start = len(vertices)
    vertices.extend(((xl, yl, z), (xh, yl, z), (xh, yh, z), (xl, yh, z)))
    faces.append((start, start + 1, start + 2, start + 3))


def outline(vertices, edges, x, y, width, length, z):
    xl, xh = x - width / 2, x + width / 2
    yl, yh = y - length / 2, y + length / 2
    start = len(vertices)
    vertices.extend(((xl, yl, z), (xh, yl, z), (xh, yh, z), (xl, yh, z)))
    edges.extend((start + i, start + (i + 1) % 4) for i in range(4))


def survey_center(parts):
    ring = parts[0]
    return (sum(point[0] for point in ring) / len(ring),
            sum(point[1] for point in ring) / len(ring))


def source_groups(features):
    groups = defaultdict(dict)
    for properties, parts in features:
        area = properties["area"].strip()
        number = int(properties["bayno"])
        rings = []
        for part in parts:
            if len(part) < 3:
                continue
            ring = part[:-1] if part[0] == part[-1] else part
            if len(ring) >= 3:
                rings.append(ring)
        if not rings:
            raise ValueError(f"Missing polygon for {area}/{number:03d}")
        if number in groups[area]:
            raise ValueError(f"Duplicate map bay {area}/{number:03d}")
        groups[area][number] = (properties, rings, survey_center(rings))
    return dict(sorted(groups.items()))


def survey_axis(records):
    centers = [record[2] for number, record in sorted(records.items()) if number % 2]
    if len(centers) < 2:
        centers = [record[2] for _, record in sorted(records.items())]
    first, last = centers[0], centers[-1]
    dx, dy = last[0] - first[0], last[1] - first[1]
    distance = hypot(dx, dy)
    if not distance:
        raise ValueError("Cannot infer a yard axis from coincident bay centers")
    center = ((first[0] + last[0]) / 2, (first[1] + last[1]) / 2)
    return center, (dx / distance, dy / distance)


def source_metadata(records):
    return json.dumps({
        number: {
            "id": properties["id"],
            "lvid": properties["lvid"],
            "projection": properties.get("projpt", ""),
        }
        for number, (properties, _, _) in sorted(records.items())
    }, separators=(",", ":"))


def build_survey_bays(area, records, center, mapped_layer, even_layer, materials):
    for parity, output in ((1, mapped_layer), (0, even_layer)):
        vertices, faces, numbers = [], [], []
        elevation = MAP_ODD_Z if parity else MAP_EVEN_Z
        for number, (_, rings, _) in sorted(records.items()):
            if number % 2 != parity:
                continue
            for ring in rings:
                x0, y0 = center
                start = len(vertices)
                local_ring = [(x - x0, y - y0) for x, y in ring]
                vertices.extend((x, y, elevation) for x, y in local_ring)
                signed_area = sum(
                    x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in
                    zip(local_ring, (*local_ring[1:], local_ring[0]))
                )
                indices = tuple(range(start, start + len(ring)))
                faces.append(indices if signed_area >= 0 else indices[::-1])
                numbers.append(number)
        if not faces:
            continue
        frame = "20ft" if parity else "40ft"
        obj = mesh_object(
            f"Survey {area} · {frame}", output, vertices, faces,
            material=materials["yard_focus" if area in FOCUS_AREAS else "yard"],
        )
        obj.location = (*center, 0)
        obj["yard_block"] = area
        obj["source_layer"] = "obj_bayposition.shp"
        obj["map_frame"] = 1 if parity else 2
        obj["bay_sources"] = source_metadata({
            number: records[number] for number in dict.fromkeys(numbers)
        })
        face_attribute(obj.data, "bay_number", numbers)


def make_root(name, layer, center, axis, area):
    root = bpy.data.objects.new(name, None)
    layer.objects.link(root)
    root.location = (*center, 0)
    angle = atan2(axis[1], axis[0]) - pi / 2
    root.rotation_euler[2] = angle
    root.empty_display_type = "PLAIN_AXES"
    root.empty_display_size = 0.20
    root["yard_block"] = area
    root["odd_bay_length_m"] = BAY_LENGTH_M
    root["even_bay_length_m"] = EVEN_BAY_LENGTH_M
    root["bay_width_m"] = BAY_WIDTH_M
    root["odd_bay_pitch_m"] = BAY_PITCH_M
    return root


def add_area_label(name, layer, material, text, position, *, size=3.6, angle=0, parent=None):
    data = bpy.data.curves.new(name, "FONT")
    data.body = text
    data.align_x = "CENTER"
    data.align_y = "CENTER"
    data.size = size
    data.materials.append(material)
    obj = bpy.data.objects.new(name, data)
    layer.objects.link(obj)
    obj.parent = parent
    obj.location = position
    obj.rotation_euler[2] = angle
    return obj


def add_project_wheel_guides(area, layer, root, bay_centers, material):
    start = min(bay_centers.values()) - BAY_LENGTH_M / 2
    end = max(bay_centers.values()) + BAY_LENGTH_M / 2
    offsets = (-RTG_GUIDE_GAUGE_M / 2, RTG_GUIDE_GAUGE_M / 2)
    vertices, faces = [], []
    for x in offsets:
        quad(vertices, faces, x, (start + end) / 2, RTG_GUIDE_WIDTH_M, end - start, FIT_BAY_Z + 0.004)
    guides = mesh_object(
        f"{area} · RTG wheel guide paint", layer, vertices, faces, material=material, parent=root,
    )
    guides["yard_block"] = area
    guides["rtg_guide_gauge_m"] = RTG_GUIDE_GAUGE_M
    guides["rtg_guide_offsets_from_bay_center_m"] = offsets
    guides["rtg_guide_line_width_m"] = RTG_GUIDE_WIDTH_M
    guides["project_only"] = True
    guides["marking_kind"] = "RTG tire guide paint"


def add_anchor_mesh(area, layer, root, bay_centers, records):
    numbers = sorted(bay_centers)
    obj = mesh_object(
        f"{area} · logical bay centers", layer,
        [(0, bay_centers[number], FIT_BAY_Z) for number in numbers], parent=root,
    )
    for name, kind, values in (
        ("bay_number", "INT", numbers),
        ("bay_length_m", "FLOAT", [
            BAY_LENGTH_M if number % 2 else EVEN_BAY_LENGTH_M for number in numbers
        ]),
        ("bay_width_m", "FLOAT", [BAY_WIDTH_M] * len(numbers)),
    ):
        attribute = obj.data.attributes.new(name, kind, "POINT")
        attribute.data.foreach_set("value", values)
    obj["yard_block"] = area
    obj["bay_sources"] = source_metadata(records)


def add_library_anchors(area, layer, root, bay_centers):
    for number, y in sorted(bay_centers.items()):
        anchor = bpy.data.objects.new(f"Bay {area}/{number:03d}", None)
        layer.objects.link(anchor)
        anchor.parent = root
        anchor.location = (0, y, FIT_BAY_Z)
        anchor.empty_display_type = "PLAIN_AXES"
        anchor.empty_display_size = 0.08
        anchor["yard_block"] = area
        anchor["bay_number"] = number
        anchor["bay_id"] = f"{area}/{number:03d}"
        anchor["bay_length_m"] = BAY_LENGTH_M if number % 2 else EVEN_BAY_LENGTH_M
        anchor["bay_width_m"] = BAY_WIDTH_M


def build_dimensioned_block(
    area, layer, references, center, axis, bay_centers, materials, *, library=False,
    horizontal_label=False,
):
    role = "copyable block" if library else "project-size block"
    name = f"{area} · {role}"
    root = make_root(name, layer, center, axis, area)
    odd = {number: y for number, y in sorted(bay_centers.items()) if number % 2}
    start = min(odd.values()) - BAY_LENGTH_M / 2
    end = max(odd.values()) + BAY_LENGTH_M / 2
    root["logical_bay_count"] = len(bay_centers)
    root["physical_bay_count"] = len(odd)
    root["block_length_m"] = end - start

    vertices, faces = [], []
    quad(vertices, faces, 0, (start + end) / 2, BAY_WIDTH_M, end - start, FIT_PAD_Z)
    mesh_object(
        f"{area} · pavement under the bays", layer, vertices, faces,
        material=materials["yard_focus" if area in FOCUS_AREAS else "yard"], parent=root,
    )

    vertices, faces = [], []
    for y in odd.values():
        quad(vertices, faces, 0, y, BAY_WIDTH_M, BAY_LENGTH_M, FIT_BAY_Z)
    bays = mesh_object(
        f"{area} · 20ft bay faces", layer, vertices, faces,
        material=materials["bay_focus" if area in FOCUS_AREAS else "bay"], parent=root,
    )
    face_attribute(bays.data, "bay_number", list(odd))
    bays["bay_length_m"] = BAY_LENGTH_M
    bays["bay_width_m"] = BAY_WIDTH_M

    vertices, edges = [], []
    for number, y in sorted(bay_centers.items()):
        if not number % 2:
            outline(vertices, edges, 0, y, BAY_WIDTH_M, EVEN_BAY_LENGTH_M, MAP_EVEN_Z)
    even = mesh_object(
        f"{area} · 40ft bay outlines", references, vertices, edges=edges,
        material=materials["guide"], parent=root,
    )
    even["yard_block"] = area
    even["bay_length_m"] = EVEN_BAY_LENGTH_M
    even["bay_width_m"] = BAY_WIDTH_M
    attribute = even.data.attributes.new("bay_number", "INT", "EDGE")
    attribute.data.foreach_set("value", [
        number for number in sorted(bay_centers) if not number % 2 for _ in range(4)
    ])

    vertices, faces = [], []
    for y in odd.values():
        quad(vertices, faces, -8.92, y - BAY_LENGTH_M / 2, 1.97, 0.055, FIT_MARK_Z)
    if not library:
        for x in (-BAY_WIDTH_M / 2 + 0.13, BAY_WIDTH_M / 2 - 0.13):
            quad(vertices, faces, x, (start + end) / 2, 0.11, end - start, FIT_MARK_Z)
    mesh_object(
        f"{area} · pavement striping", layer, vertices, faces,
        material=materials["paint" if library else "guide"], parent=root,
    )

    vertices, faces = [], []
    for number, y in odd.items():
        for digit_index, digit in enumerate(f"{number:02d}"):
            for stroke in DIGITS[int(digit)]:
                x, yy, width, length = STROKES[stroke]
                if horizontal_label:
                    quad(
                        vertices, faces, -8.98 - yy, y - 0.4 + 0.45 * digit_index + x,
                        length, width, FIT_MARK_Z,
                    )
                else:
                    quad(
                        vertices, faces, -9.42 + 0.45 * digit_index + x, y - 0.29 + yy,
                        width, length, FIT_MARK_Z,
                    )
    mesh_object(
        f"{area} · odd bay numbers", layer, vertices, faces,
        material=materials["paint"], parent=root,
    )
    text = f"{area} <" if horizontal_label else area
    add_area_label(f"{area} · area label", layer, materials["paint"], text,
                   (0, (start + end) / 2, FIT_MARK_Z),
                   angle=pi / 2 if horizontal_label else 0, parent=root)
    return root


def fitted_centers(numbers):
    midpoint = (min(numbers) + max(numbers)) / 2
    return {number: (number - midpoint) * BAY_PITCH_M / 2 for number in sorted(numbers)}


def record_sample(stats, key, center, axis, centers):
    examples = sorted({min(centers), min(centers) + 1, max(centers)})
    stats[key] = {
        f"{number:03d}": [
            round(x + direction * centers[number], 6)
            for x, direction in zip(center, axis)
        ]
        for number in examples if number in centers
    }


def build_bays(features, mapped_collection, fitted_collection, library_collection, materials):
    """Build surveyed and fitted bay meshes and reusable block collections."""
    groups = source_groups(features)
    surveyed = collection("Surveyed 20ft bay footprints", mapped_collection)
    surveyed_even = collection("Surveyed 40ft overlap reference", mapped_collection)
    survey_labels = collection("Surveyed yard labels", mapped_collection)
    canonical = collection("1C–4C · project coordinates", library_collection)
    screenshot = collection("15–45 · horizontal copy row", library_collection)
    stats = {
        "yard_areas": len(groups),
        "logical_bays": len(features),
        "odd_ground_bays": sum(number % 2 for records in groups.values() for number in records),
        "odd_bay_length_m": BAY_LENGTH_M,
        "even_bay_length_m": EVEN_BAY_LENGTH_M,
        "bay_width_m": BAY_WIDTH_M,
        "odd_bay_pitch_m": BAY_PITCH_M,
        "survey_yard_labels": len(groups),
        "project_rtg_guide_gauge_m": RTG_GUIDE_GAUGE_M,
        "sample_coordinates": {},
    }
    samples = stats["sample_coordinates"]
    for area, records in groups.items():
        center, axis = survey_axis(records)
        build_survey_bays(area, records, center, surveyed, surveyed_even, materials)
        label = add_area_label(
            f"Survey {area} · area label", survey_labels, materials["paint"], area,
            (*center, MAP_LABEL_Z), size=4.5 if area in FOCUS_AREAS else 4.1, angle=MAP_LABEL_ANGLE,
        )
        label["yard_block"] = area
        label["source_layer"] = "obj_bayposition.shp"
        centers = fitted_centers(records)
        layer = collection(f"Yard {area}", fitted_collection)
        anchors = collection(f"{area} · logical centers and 40ft outlines", layer)
        root = build_dimensioned_block(area, layer, anchors, center, axis, centers, materials)
        root["survey_axis_degrees_from_east"] = degrees(atan2(axis[1], axis[0]))
        add_anchor_mesh(area, anchors, root, centers, records)
        if area in FOCUS_AREAS:
            record_sample(samples, f"map_fit_{area}", center, axis, centers)

    for block in YARD_BLOCKS:
        area = block.name
        numbers = range(1, block.bay_count + 1)
        center_y = (bay_scene_y_m(area, 1) + bay_scene_y_m(area, block.bay_count)) / 2
        centers = {number: bay_scene_y_m(area, number) - center_y for number in numbers}
        center, axis = (0, center_y), (0, 1)
        layer = collection(f"Copy {area}", canonical)
        root = build_dimensioned_block(
            area, layer, layer, center, axis, centers, materials, library=True,
        )
        add_project_wheel_guides(area, layer, root, centers, materials.get("yellow_line", materials["guide"]))
        add_library_anchors(area, layer, root, centers)
        record_sample(samples, f"project_{area}", center, axis, centers)

    row_start = 0
    for area in ("15", "25", "35", "45"):
        centers = fitted_centers(groups[area])
        half_length = max(centers.values()) + BAY_LENGTH_M / 2
        center, axis = (row_start + half_length, -35), (1, 0)
        layer = collection(f"Copy {area}", screenshot)
        root = build_dimensioned_block(
            area, layer, layer, center, axis, centers, materials, library=True,
            horizontal_label=True,
        )
        add_library_anchors(area, layer, root, centers)
        record_sample(samples, f"copy_row_{area}", center, axis, centers)
        row_start += 2 * half_length + BLOCK_GAP_M
    return stats
