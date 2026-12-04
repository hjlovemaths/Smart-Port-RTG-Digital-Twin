"""Partition the measured port's overlapping horizontal pavement finishes."""

from collections import defaultdict

import bpy
import numpy as np
from mathutils.bvhtree import BVHTree
from mathutils.geometry import delaunay_2d_cdt


def _finish_steps(xy, triangles, owners, objects, levels, sides):
    """Close vertical steps where a thin pavement sheet meets lower pavement."""
    # All arrangement triangles share the same XY vertex indices. Match the
    # unordered edges of adjacent triangles, retaining their original winding
    # to face the riser away from the higher pavement.
    edges = triangles[:, (0, 1, 1, 2, 2, 0)].reshape(-1, 2)
    edge_faces = np.repeat(np.arange(len(triangles)), 3)
    lo = edges.min(axis=1)
    hi = edges.max(axis=1)
    order = np.lexsort((hi, lo))
    first = order[:-1]
    second = order[1:]
    occupied = owners[edge_faces] >= 0
    paired = (lo[first] == lo[second]) & (hi[first] == hi[second]) & occupied[first] & occupied[second]
    first, second = first[paired], second[paired]
    a, b = owners[edge_faces[first]], owners[edge_faces[second]]
    at, bt = levels[a], levels[b]
    upper_edge = np.where(at > bt, first, second)
    upper_obj = np.where(at > bt, a, b)
    sheets = np.array([o.get("site_role") in {"Roads", "MappedBaySurfaces"} for o in objects])
    exposed = (np.abs(at - bt) > 0.0001) & sheets[upper_obj]
    count = 0
    for edge, obj, bottom, top in zip(
        upper_edge[exposed], upper_obj[exposed], np.minimum(at, bt)[exposed], np.maximum(at, bt)[exposed]
    ):
        i, j = edges[edge]
        ax, ay = xy[i]
        bx, by = xy[j]
        sides[obj].append(([(ax, ay, bottom), (bx, by, bottom), (bx, by, top), (ax, ay, top)], 0))
        count += 1
    print(f"Closed {count:,} pavement height transitions", flush=True)


def partition_pavement(scene):
    """Replace stacked pavement with adjoining, editable faces.

    GIS lane movements overlap at junctions, and measured bay finishes sit
    only two millimetres above a port-wide concrete slab. Retain the top
    surface's original object, XYZ and material. Leave paint and typography
    separate so they can be edited or replaced independently.
    """
    surface_roles = {"Landside", "MainlineQuay", "Approaches", "Roads", "MappedBaySurfaces"}
    points, indices, edges = [], {}, []
    objects, sides, coverage = [], [], []
    for obj in scene.objects:
        source = obj.get("source_prim", "")
        role = obj.get("site_role", "")
        if obj.type != "MESH" or not source.startswith("/World/WaigaoqiaoGround/"):
            continue
        if role not in surface_roles and not source.endswith("WheelSurface"):
            continue
        mesh = obj.data
        vertices = [v.co[:] for v in mesh.vertices]
        if not vertices:
            continue
        side_faces, surface_faces = [], set()
        single_sided = role in {"Roads", "MappedBaySurfaces"}
        for polygon in mesh.polygons:
            verts = [vertices[i] for i in polygon.vertices]
            z = verts[0][2]
            if any(abs(p[2] - z) > 0.00001 for p in verts) or (polygon.normal.z < 0.5 and not single_sided):
                # Short runway slabs have their underside buried in the land.
                if polygon.normal.z >= -0.5 or not source.endswith("WheelSurface"):
                    side_faces.append((verts, polygon.material_index))
                continue
            surface_faces.add(polygon.index)
            face = []
            for x, y, _ in verts:
                xy = (x, y)
                point_id = indices.get(xy)
                if point_id is None:
                    point_id = len(points)
                    indices[xy] = point_id
                    points.append(xy)
                if not face or point_id != face[-1]:
                    face.append(point_id)
            edges.extend((a, b) for a, b in zip(face, face[1:] + face[:1]) if a != b)
        if not surface_faces:
            continue
        # The delivered road layer contains self-intersecting and overlapping
        # lane outlines. Their Blender tessellation defines the actual coverage.
        # A winding/flood-fill rule on these outlines would incorrectly fill
        # an entire bounding region at some junctions.
        mesh.calc_loop_triangles()
        triangles = [t for t in mesh.loop_triangles if t.polygon_index in surface_faces]
        tree = BVHTree.FromPolygons(vertices, [t.vertices[:] for t in triangles], all_triangles=True)
        slots = [mesh.polygons[t.polygon_index].material_index for t in triangles]
        bounds = np.array(vertices)
        z = vertices[triangles[0].vertices[0]][2]
        coverage.append((z, len(objects), bounds.min(axis=0)[:2], bounds.max(axis=0)[:2], tree, slots))
        objects.append(obj)
        sides.append(side_faces)

    print(f"Partitioning pavement at {len(points):,} points", flush=True)
    xy, _, tris, _, _, _ = delaunay_2d_cdt(points, edges, [], 0, 0.0001, False)
    tri_array = np.asarray(tris, dtype=np.int32)
    centers = np.asarray(xy)[tri_array].mean(axis=1)
    assigned = np.zeros(len(tris), dtype=bool)
    triangle_owners = np.full(len(tris), -1, dtype=np.int32)
    grouped = defaultdict(list)
    for z, owner, low, high, tree, slots in sorted(coverage, key=lambda c: -c[0]):
        within = np.flatnonzero(~assigned & np.all(centers >= low, axis=1) & np.all(centers <= high, axis=1))
        for i in within:
            x, y = centers[i]
            hit = tree.ray_cast((x, y, z + 1), (0, 0, -1), 2)[2]
            if hit is not None:
                assigned[i] = True
                triangle_owners[i] = owner
                grouped[owner].append((tris[i], z, slots[hit]))
    _finish_steps(xy, tri_array, triangle_owners, objects, np.asarray([c[0] for c in coverage]), sides)
    for owner, obj in enumerate(objects):
        vertex_map, vertices, polygons, slots = {}, [], [], []

        def add_face(verts, material):
            ids = []
            for pos in verts:
                index = vertex_map.get(pos)
                if index is None:
                    index = vertex_map[pos] = len(vertices)
                    vertices.append(pos)
                ids.append(index)
            polygons.append(ids)
            slots.append(material)

        for verts, material in sides[owner]:
            add_face(verts, material)
        for tri, z, material in grouped[owner]:
            add_face([(xy[i].x, xy[i].y, z) for i in tri], material)
        old = obj.data
        mesh = bpy.data.meshes.new(old.name + "_Paving")
        mesh.from_pydata(vertices, [], polygons)
        for material in old.materials:
            mesh.materials.append(material)
        mesh.polygons.foreach_set("material_index", np.array(slots, dtype="i4"))
        mesh.update()
        obj.data = mesh
        if old.users == 0:
            bpy.data.meshes.remove(old)
    print(f"Partitioned pavement with {sum(map(len, grouped.values())):,} visible triangles", flush=True)


def trim_backdrops(scene, inland, estuary, outer_water):
    """Stop land and water backgrounds at solid shores; keep water under bridges."""
    objects = (estuary, outer_water, inland)
    shores = [o for o in scene.objects if o.get("site_role") in {"Landside", "MainlineQuay"}]
    points, faces, owners = [], [], []
    for rank, obj in enumerate((*objects, *shores)):
        for polygon in obj.data.polygons:
            if polygon.normal.z < 0.5:
                continue
            vertices = [obj.data.vertices[i].co for i in polygon.vertices]
            face = list(range(len(points), len(points) + len(vertices)))
            points.extend(v.xy for v in vertices)
            faces.append(face)
            owners.append(rank)
    xy, _, triangles, _, _, sources = delaunay_2d_cdt(points, [], faces, 1, 0.0001, True)
    groups = defaultdict(list)
    for tri, covering in zip(triangles, sources):
        if covering:
            groups[max(owners[i] for i in covering)].append(tri)
    for rank, obj in enumerate(objects):
        old = obj.data
        height = old.vertices[0].co.z
        tris = np.asarray(groups[rank])
        used, mapping = np.unique(tris.ravel(), return_inverse=True)
        mesh = bpy.data.meshes.new(old.name + "_Coast")
        mesh.from_pydata([(xy[i].x, xy[i].y, height) for i in used], [], mapping.reshape(-1, 3).tolist())
        for mat in old.materials:
            mesh.materials.append(mat)
        mesh.update()
        obj.data = mesh
        if old.users == 0:
            bpy.data.meshes.remove(old)
