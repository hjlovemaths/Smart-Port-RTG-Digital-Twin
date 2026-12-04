"""Metric solids from the IECS platform, pillar and pole footprint layers."""
import json
from pathlib import Path

import bpy

from waigaoqiao_iecs import LocalENU, shapefile_features


MAP = Path(__file__).resolve().parents[1] / "doc/map/iecs"
ORIGIN = (121.6457, 31.3348)
COLLECTION_NAME = "IECS surveyed site fixtures"
LAYERS = (
    ("platform", "Foundation concrete", (0.34, 0.32, 0.28), 0.88, 0.0),
    ("pillar", "Pale grey protective coating", (0.38, 0.415, 0.42), 0.62, 0.18),
    ("poles", "Weathered galvanised steel", (0.32, 0.36, 0.38), 0.57, 0.48),
)
# Reduce the two 1C46 roadside footprints around their surveyed centres.
FOOTPRINT_SCALES = {
    "platform": {"4323455651942565922": 0.65},
    "pillar": {"4323455651942565738": 0.50},
}


def _material(name, color, roughness, metallic):
    name = "WGQ fixtures - " + name
    mat = bpy.data.materials.get(name)
    if mat:
        return mat
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*color, 1)
    mat.use_nodes = True
    shader = mat.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = mat.diffuse_color
    shader.inputs["Roughness"].default_value = roughness
    shader.inputs["Metallic"].default_value = metallic
    return mat


def _inside(x, y, polygon):
    inside = False
    ax, ay = polygon[-1]
    for bx, by in polygon:
        if (ay > y) != (by > y) and x < ax + (bx-ax)*(y-ay)/(by-ay):
            inside = not inside
        ax, ay = bx, by
    return inside


def _base_height(ring, platforms):
    x = sum(p[0] for p in ring)/len(ring)
    y = sum(p[1] for p in ring)/len(ring)
    return max((height for bounds, outline, height in platforms
                if bounds[0] <= x <= bounds[2] and bounds[1] <= y <= bounds[3]
                and all(_inside(px, py, outline) for px, py in ring)), default=0.0)


def add_site_fixtures(scene):
    """Add the surveyed extents. Heights are interpreted as cm above local grade."""
    coll = scene.collection.children.get(COLLECTION_NAME)
    if coll is None:
        coll = bpy.data.collections.new(COLLECTION_NAME)
        scene.collection.children.link(coll)
    project = LocalENU(scene.get("origin_longitude", ORIGIN[0]), scene.get("origin_latitude", ORIGIN[1]))
    platforms = []
    totals = {}
    for layer, paint, color, roughness, metallic in LAYERS:
        filename = f"obj_{layer}.shp"
        footprint_scales = FOOTPRINT_SCALES.get(layer, {})
        vertices, faces, feature_indices, source_ids, height_values = [], [], [], [], []
        for attrs, parts in shapefile_features(MAP / filename):
            # The current three polygon layers use simple, closed exterior rings.
            # Fail visibly if a future survey introduces lines, holes or multipart geometry.
            if len(parts) != 1 or len(parts[0]) < 4 or parts[0][0] != parts[0][-1]:
                raise ValueError(f"{filename}: unsupported footprint {attrs['id']}")
            ring = [project(p) for p in parts[0][:-1]]
            scale = footprint_scales.get(attrs["id"])
            if scale is not None:
                cx = sum(x for x, _ in ring) / len(ring)
                cy = sum(y for _, y in ring) / len(ring)
                ring = [(cx + scale * (x - cx), cy + scale * (y - cy)) for x, y in ring]
            area2 = sum(ax*by-bx*ay for (ax,ay),(bx,by) in zip(ring,ring[1:]+ring[:1]))
            if area2 < 0:
                ring.reverse()
            if abs(area2) < 1e-8:
                raise ValueError(f"{filename}: degenerate footprint {attrs['id']}")
            top = float(attrs["height"])/100.0
            bottom = 0.0 if layer == "platform" else _base_height(ring,platforms)
            if layer == "platform":
                xs, ys = zip(*ring)
                platforms.append(((min(xs),min(ys),max(xs),max(ys)), ring, top))
            if top <= bottom:
                # A small mapped item entirely below the platform top is buried.
                bottom = 0.0
            start, n = len(vertices), len(ring)
            vertices.extend((x,y,z) for z in (bottom,top) for x,y in ring)
            faces.append(tuple(range(start+n-1,start-1,-1)))
            faces.append(tuple(range(start+n,start+2*n)))
            for i in range(n):
                a, b = start+i, start+(i+1)%n
                faces.append((a,b,b+n,a+n))
            feature_indices.extend([len(source_ids)]*(n+2))
            source_ids.append(attrs["id"])
            height_values.append(int(attrs["height"]))
        mesh = bpy.data.meshes.new("IECS " + layer)
        mesh.from_pydata(vertices, [], faces)
        mesh.update()
        index_attr = mesh.attributes.new("source_feature_index","INT","FACE")
        index_attr.data.foreach_set("value", feature_indices)
        mesh.materials.append(_material(paint, color, roughness, metallic))
        obj = next((o for o in coll.objects if o.get("source_layer")==filename),None)
        if obj is None:
            obj = bpy.data.objects.new("IECS " + layer, mesh)
            coll.objects.link(obj)
        else:
            old_mesh = obj.data
            obj.data = mesh
            if old_mesh.users == 0:
                bpy.data.meshes.remove(old_mesh)
        obj["source_layer"] = filename
        obj["source_ids_json"] = json.dumps(source_ids,separators=(",",":"))
        obj["source_heights_cm_json"] = json.dumps(height_values,separators=(",",":"))
        obj["source_height_basis"] = "IECS height interpreted as centimetres above local grade"
        obj["source_geometry_basis"] = "Mapped footprint extruded to recorded height"
        if footprint_scales:
            obj["footprint_scale_overrides_json"] = json.dumps(footprint_scales)
        obj["feature_count"] = len(source_ids)
        totals[layer] = len(source_ids)
    return totals
