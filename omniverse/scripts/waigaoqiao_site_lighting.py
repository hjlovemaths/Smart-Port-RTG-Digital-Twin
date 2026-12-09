"""Replace lamp placeholders at the fixture transforms in the port scene."""

from collections import defaultdict
import json
from math import atan2, degrees, sqrt

from pxr import Gf, Sdf, Usd, UsdGeom

from build_waigaoqiao_ground import MAP_ROOT, PROJECT_ROOT, quay_coordinates
from build_waigaoqiao_stacks import PolygonIndex, bounds, intersects, mesh_faces
from waigaoqiao_iecs import shapefile_features
from waigaoqiao_road_light import build_road_light
from waigaoqiao_yard_lights import build_high_mast_light


def surface_index(stage, roles):
    index = PolygonIndex()
    for prim in stage.GetPrimAtPath("/World").GetChildren():
        if prim.IsA(UsdGeom.Mesh) and prim.GetAttribute("userProperties:site_role").Get() in roles:
            for face in mesh_faces(UsdGeom.Mesh(prim)):
                index.add([quay_coordinates(p[:2]) for p in face])
    return index


def nearby_edges(roads, x, y):
    for ring in roads.near((x - 25, y - 25, x + 25, y + 25)):
        area = sum(a[0]*b[1] - a[1]*b[0] for a, b in zip(ring, ring[1:] + ring[:1]))
        sign = 1 if area > 0 else -1
        for a, b in zip(ring, ring[1:] + ring[:1]):
            dx, dy = b[0] - a[0], b[1] - a[1]
            length_squared = dx*dx + dy*dy
            if length_squared < 1e-9:
                continue
            t = min(1, max(0, ((x-a[0])*dx + (y-a[1])*dy) / length_squared))
            a_x, a_y = a[0] + t*dx, a[1] + t*dy
            length = sqrt(length_squared)
            yield ((a_x-x)**2 + (a_y-y)**2, a_x, a_y, -sign*dy/length, sign*dx/length)


def clear_base(index, x, y, clearance):
    rectangle = (x-clearance, y-clearance, x+clearance, y+clearance)
    return not intersects(rectangle, [(bounds(ring), ring) for ring in index.near(rectangle)])


def road_light_mount(roads, yards, x, y, width_scale):
    edges = sorted(nearby_edges(roads, x, y))
    if not edges:
        return x, y, 0.0
    _, _, _, nx, ny = edges[0]
    radius = .30 * width_scale + .10
    if clear_base(roads, x, y, radius):
        return x, y, degrees(atan2(ny, nx))
    # Survey placeholders can sit on the road polygon's edge. Move only the
    # verge-mounted road lights clear of that edge. Yard platform anchors stay put.
    for distance_sq, edge_x, edge_y, nx, ny in edges:
        if distance_sq > 25:
            break
        edge_offset = radius * 1.5
        cx, cy = edge_x - edge_offset*nx, edge_y - edge_offset*ny
        if clear_base(roads, cx, cy, radius) and clear_base(yards, cx, cy, radius):
            return cx, cy, degrees(atan2(ny, nx))
    _, _, _, nx, ny = edges[0]
    return x, y, degrees(atan2(ny, nx))


def fixture_parts(mesh, indices):
    corners = mesh.GetFaceVertexIndicesAttr().Get()
    counts = mesh.GetFaceVertexCountsAttr().Get()
    parts = defaultdict(set)
    offset = 0
    for index, count in zip(indices, counts):
        parts[index].update(corners[offset:offset+count])
        offset += count
    return parts


def remove_placeholder_faces(stage, mesh, feature_indices, replaced):
    """Override only the retired faces. Keep other furniture and its source IDs."""
    prim = stage.OverridePrim(mesh.GetPath())
    attr = mesh.GetFaceVertexCountsAttr()
    counts = attr.Get()
    keep = [index not in replaced for index in feature_indices]
    kept_loops = []
    offset = 0
    for active, count in zip(keep, counts):
        if active:
            kept_loops.extend(range(offset, offset+count))
        offset += count
    corners = mesh.GetFaceVertexIndicesAttr().Get()
    normals = mesh.GetNormalsAttr().Get()
    prim.CreateAttribute("faceVertexCounts", Sdf.ValueTypeNames.IntArray).Set(
        [count for active, count in zip(keep, counts) if active]
    )
    prim.CreateAttribute("faceVertexIndices", Sdf.ValueTypeNames.IntArray).Set(
        [corners[i] for i in kept_loops]
    )
    prim.CreateAttribute("primvars:source_feature_index", Sdf.ValueTypeNames.IntArray).Set(
        [index for active, index in zip(keep, feature_indices) if active]
    )
    if normals is not None and mesh.GetNormalsInterpolation() == UsdGeom.Tokens.faceVarying:
        prim.CreateAttribute("normals", Sdf.ValueTypeNames.Normal3fArray).Set(
            [normals[i] for i in kept_loops]
        )


def build_site_lighting(scene):
    source = Usd.Stage.Open(str(PROJECT_ROOT / "outputs/waigaoqiao_blender/Waigaoqiao_Port.usdc"))
    roads = surface_index(source, {"Roads"})
    yards = surface_index(source, {"MappedBaySurfaces"})
    root = scene.group("Lighting", "道路灯与堆场高杆灯")
    scene.group("Lighting/Road", "道路灯")
    scene.group("Lighting/Yard", "堆场高杆灯")
    stage = scene.stage
    library = "Lighting/ModelLibrary"
    scene.group(library, "路灯模型组件")
    prototypes = {}
    selected = {}
    totals = defaultdict(int)

    def prototype(kind, height, diameter):
        key = (kind, height, diameter)
        if key not in prototypes:
            path = f"{library}/{kind}_{len(prototypes):03}"
            if kind == "Road":
                build_road_light(scene, path, height=height, reach=max(1.1, min(1.8, height * .20)))
            else:
                build_high_mast_light(scene, path, height=height, pole_diameter=diameter)
            prototypes[key] = scene.prim_path(path)
        return prototypes[key]

    for layer, usage in (("poles", "4"), ("pillar", "1")):
        filename = f"obj_{layer}.shp"
        properties = {a["id"]: a for a, _ in shapefile_features(MAP_ROOT / filename)}
        old = UsdGeom.Mesh.Get(source, f"/World/IECS_{layer}")
        old_ids = json.loads(old.GetPrim().GetAttribute("userProperties:source_ids_json").Get())
        feature_indices = UsdGeom.PrimvarsAPI(old).GetPrimvar("source_feature_index").Get()
        parts = fixture_parts(old, feature_indices)
        verts = old.GetPointsAttr().Get()
        replaced = set()
        for idx, source_id in enumerate(old_ids):
            if properties[source_id]["usage"] != usage:
                continue
            points = [verts[i] for i in parts[idx]]
            xs, ys, zs = zip(*points)
            x, y = quay_coordinates(((min(xs)+max(xs))/2, (min(ys)+max(ys))/2))
            height = max(zs) - min(zs)
            kind = "Yard" if layer == "pillar" or height >= 19 else "Road"
            template_height = max(4.0, round(height * 2) / 2)
            widths = tuple(max(vals)-min(vals) for vals in zip(*(quay_coordinates(p[:2]) for p in points)))
            diameter = .0 if kind == "Road" else max(.26, min(.80, round(min(widths)*.60, 1)))
            path = f"Lighting/{kind}/Light_{source_id}"
            instance = scene.group(path, "道路灯" if kind == "Road" else "堆场高杆灯")
            instance.SetCustomDataByKey("fixtureSourceId", source_id)
            instance.SetCustomDataByKey("fixtureHeight", float(height))
            instance.GetReferences().AddInternalReference(prototype(kind, template_height, diameter))
            instance.SetInstanceable(True)
            transform = UsdGeom.Xformable(instance)
            if kind == "Road":
                width_scale = 1
                x, y, heading = road_light_mount(roads, yards, x, y, width_scale)
            else:
                width_scale = min(1, min(widths) / max(1.1, diameter))
            transform.AddTranslateOp().Set(Gf.Vec3d(x, y, min(zs)))
            if kind == "Road":
                transform.AddRotateZOp().Set(heading)
            transform.AddScaleOp().Set(Gf.Vec3f(width_scale, width_scale, height/template_height))
            totals[kind] += 1
            replaced.add(idx)
        selected[filename] = [old_ids[i] for i in sorted(replaced)]
        remove_placeholder_faces(stage, old, feature_indices, replaced)
    stage.GetPrimAtPath(scene.prim_path(library)).SetSpecifier(Sdf.SpecifierClass)
    root.CreateAttribute("replacedFixtures", Sdf.ValueTypeNames.String, custom=True).Set(json.dumps(selected))
    print("Replaced surveyed light placeholders:", dict(totals))
