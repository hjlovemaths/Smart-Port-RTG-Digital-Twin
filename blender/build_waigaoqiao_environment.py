"""Build the editable metric Blender port and its native Blender USD export.

Run with Blender 5 in background mode. The 1C46 survey stage supplies the GIS
coordinates, the working bay, the original CAD crane and the quay crane fleet.
"""

from argparse import ArgumentParser
from math import cos, pi, sin
from pathlib import Path
import sys

import bpy
import numpy as np
from mathutils import Matrix, Vector
from pxr import Gf, Usd, UsdGeom, UsdShade

PROJECT = Path(__file__).resolve().parents[1]
SOURCE = PROJECT / "omniverse/scenes/waigaoqiao_cad_review/waigaoqiao_cad_1c46.usda"
OUTPUT = PROJECT / "outputs/waigaoqiao_blender"
GROUND = "/World/WaigaoqiaoGround"
sys.path.insert(0, str(Path(__file__).parent))
from waigaoqiao_rtg_finish import finish_uv, reference_material, texture_materials, vertex_normals


def collection(name, parent=None):
    result = bpy.data.collections.new(name)
    (parent or bpy.context.scene.collection).children.link(result)
    return result


def visible(prim):
    return UsdGeom.Imageable(prim).ComputeVisibility() != UsdGeom.Tokens.invisible


class Palette:
    def __init__(self):
        self.colors = {}
        self.source_materials = {}
        self.rtg05_materials = {}

    def get(self, color, rough=0.54, metal=0.12):
        key = tuple(round(max(0.0, min(1.0, float(v))), 4) for v in (*color[:3], rough, metal))
        if key not in self.colors:
            mat = bpy.data.materials.new(
                "Kit paint " + "-".join(f"{round(v * 255):02X}" for v in key[:3])
            )
            mat.diffuse_color = (*key[:3], 1)
            mat.use_nodes = True
            shader = mat.node_tree.nodes.get("Principled BSDF")
            shader.inputs["Base Color"].default_value = mat.diffuse_color
            shader.inputs["Roughness"].default_value = key[3]
            shader.inputs["Metallic"].default_value = key[4]
            self.colors[key] = mat
        return self.colors[key]

    def bound(self, prim):
        material, _ = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()
        if not material:
            return self.get((0.32, 0.36, 0.38))
        path = material.GetPath().pathString
        if path not in self.source_materials:
            shader, _, _ = material.ComputeSurfaceSource()

            def read(key, fallback):
                value = shader.GetInput(key).Get() if shader and shader.GetInput(key) else None
                return value if value is not None else fallback

            self.source_materials[path] = self.get(
                read("diffuseColor", (0.34, 0.38, 0.4)), read("roughness", 0.55), read("metallic", 0.13)
            )
        return self.source_materials[path]


def cube(size):
    verts = np.array(
        [
            [-1, -1, -1],
            [1, -1, -1],
            [1, 1, -1],
            [-1, 1, -1],
            [-1, -1, 1],
            [1, -1, 1],
            [1, 1, 1],
            [-1, 1, 1],
        ]
    ) * (size / 2)
    return verts, [4] * 6, [3, 2, 1, 0, 4, 5, 6, 7, 0, 1, 5, 4, 1, 2, 6, 5, 2, 3, 7, 6, 3, 0, 4, 7]


def cylinder(radius, height, axis):
    n = 16
    verts = np.array(
        [
            (radius * cos(i * 2 * pi / n), radius * sin(i * 2 * pi / n), z)
            for z in (-height / 2, height / 2)
            for i in range(n)
        ]
    )
    if axis == "X":
        verts = verts[:, [2, 0, 1]]
    elif axis == "Y":
        verts = verts[:, [1, 2, 0]]
    faces = list(reversed(range(n))) + list(range(n, 2 * n))
    for i in range(n):
        j = (i + 1) % n
        faces.extend((i, j, j + n, i + n))
    return verts, [n, n] + [4] * n, faces


class Batch:
    def __init__(self, palette, *, cad_rtg=False):
        self.palette = palette
        self.cad_rtg = cad_rtg
        self.cad_normals = []
        self.cad_uv = []
        self.points, self.counts, self.indices, self.slots = [], [], [], []
        self.materials = {}
        self.npoints = 0

    def slot(self, material):
        if material not in self.materials:
            self.materials[material] = len(self.materials)
        return self.materials[material]

    def add(self, prim, matrix, zplane=None):
        if prim.IsA(UsdGeom.Mesh):
            mesh = UsdGeom.Mesh(prim)
            points, counts, indices = (
                attr().Get()
                for attr in (
                    mesh.GetPointsAttr,
                    mesh.GetFaceVertexCountsAttr,
                    mesh.GetFaceVertexIndicesAttr,
                )
            )
            if not points or not counts:
                return
        elif prim.IsA(UsdGeom.Cube):
            points, counts, indices = cube(UsdGeom.Cube(prim).GetSizeAttr().Get())
        elif prim.IsA(UsdGeom.Cylinder):
            cyl = UsdGeom.Cylinder(prim)
            points, counts, indices = cylinder(
                cyl.GetRadiusAttr().Get(), cyl.GetHeightAttr().Get(), cyl.GetAxisAttr().Get()
            )
        else:
            raise ValueError(f"Unsupported drawable {prim.GetPath()} ({prim.GetTypeName()})")
        mat = np.asarray(matrix)
        world = np.asarray(points) @ mat[:3, :3] + mat[3, :3]
        if zplane is not None:
            world[:, 2] = zplane
        counts = np.asarray(counts, dtype="i4")
        indices = np.asarray(indices, dtype="i4")
        mirrored = np.linalg.det(mat[:3, :3]) < 0
        left_handed = prim.IsA(UsdGeom.Mesh) and mesh.GetOrientationAttr().Get() == "leftHanded"
        corner_order = None
        if mirrored != left_handed:
            ends = counts.cumsum()
            corner_order = np.repeat(2 * (ends - counts) + counts - 1, counts) - np.arange(len(indices))
            indices = indices[corner_order]
        colors = UsdGeom.Gprim(prim).GetDisplayColorAttr().Get()
        finish = reference_material(prim, self.palette.rtg05_materials) if self.cad_rtg else None
        if finish:
            slot_ids = np.full(len(counts), self.slot(finish), dtype="i4")
        elif colors and len(colors) == len(counts) and len(counts) > 1:
            unique, mapping = np.unique(np.asarray(colors), axis=0, return_inverse=True)
            slot_ids = np.array([self.slot(self.palette.get(c)) for c in unique], dtype="i4")[mapping]
        else:
            material = self.palette.get(colors[0]) if colors else self.palette.bound(prim)
            slot_ids = np.full(len(counts), self.slot(material), dtype="i4")
        if prim.IsA(UsdGeom.Mesh):
            for subset in UsdGeom.Subset.GetAllGeomSubsets(UsdGeom.Imageable(prim)):
                if subset.GetElementTypeAttr().Get() == "face":
                    subset_ids = subset.GetIndicesAttr().Get()
                    if subset_ids:
                        subset_finish = reference_material(
                            subset.GetPrim(), self.palette.rtg05_materials
                        ) if self.cad_rtg else None
                        slot_ids[np.asarray(subset_ids, dtype="i4")] = self.slot(
                            subset_finish or self.palette.bound(subset.GetPrim())
                        )
        if self.cad_rtg:
            self.cad_normals.append(vertex_normals(prim, mat, len(world)))
            self.cad_uv.append(finish_uv(prim, len(indices), corner_order))
        self.points.append(world.astype("f4"))
        self.counts.append(counts)
        self.indices.append(indices + self.npoints)
        self.slots.append(slot_ids)
        self.npoints += len(world)

    def object(self, name, group, path, *, faceted=False):
        if not self.points:
            return None
        mesh = bpy.data.meshes.new(name)
        points = np.concatenate(self.points)
        counts = np.concatenate(self.counts)
        indices = np.concatenate(self.indices)
        mesh.vertices.add(len(points))
        mesh.vertices.foreach_set("co", points.ravel())
        mesh.loops.add(len(indices))
        mesh.loops.foreach_set("vertex_index", indices)
        mesh.polygons.add(len(counts))
        mesh.polygons.foreach_set("loop_start", (counts.cumsum(dtype="i4") - counts))
        for m in self.materials:
            mesh.materials.append(m)
        mesh.polygons.foreach_set("material_index", np.concatenate(self.slots))
        mesh.update(calc_edges=True)
        if self.cad_rtg:
            # The manufactured fittings have sharp sheet and tread edges. Their
            # shared corner vertices must keep the face normals across USD export.
            if faceted:
                mesh.polygons.foreach_set("use_smooth", np.zeros(len(counts), dtype=bool))
                normals = np.empty((len(counts), 3), dtype=np.float32)
                mesh.polygons.foreach_get("normal", normals.ravel())
                mesh.normals_split_custom_set(np.repeat(normals, counts, axis=0))
            else:
                mesh.polygons.foreach_set("use_smooth", np.ones(len(counts), dtype=bool))
                mesh.normals_split_custom_set_from_vertices(np.concatenate(self.cad_normals))
            if any(mat.get("rtg_finish") in ("paint", "rubber", "metal") for mat in mesh.materials):
                layer = mesh.uv_layers.new(name="UVMap")
                layer.uv.foreach_set("vector", np.concatenate(self.cad_uv).ravel())
        obj = bpy.data.objects.new(name, mesh)
        group.objects.link(obj)
        obj["source_prim"] = str(path)
        return obj


def add_curve(prim, group, cache, origin, palette):
    curve = UsdGeom.BasisCurves(prim)
    data = bpy.data.curves.new(prim.GetName(), "CURVE")
    data.dimensions = "3D"
    points = np.asarray(curve.GetPointsAttr().Get(), dtype="f8")
    transform = np.asarray(cache.GetLocalToWorldTransform(prim))
    points = points @ transform[:3, :3] + transform[3, :3] - origin
    widths = curve.GetWidthsAttr().Get()
    data.bevel_depth = float(widths[0] if widths else 0.05) * np.linalg.norm(transform[0, :3]) / 2
    data.bevel_resolution = 1
    i = 0
    for n in curve.GetCurveVertexCountsAttr().Get():
        spline = data.splines.new("POLY")
        spline.points.add(n - 1)
        spline.points.foreach_set(
            "co", np.column_stack((points[i : i + n], np.ones(n))).astype("f4").ravel()
        )
        i += n
    color = curve.GetDisplayColorAttr().Get()
    data.materials.append(palette.get(color[0] if color else (0.12, 0.13, 0.14)))
    obj = bpy.data.objects.new(prim.GetName(), data)
    obj["source_prim"] = str(prim.GetPath())
    group.objects.link(obj)
    return obj


def add_ground(stage, cache, palette):
    root = collection("Port ground • IECS survey")
    children = {}
    ground = stage.GetPrimAtPath(GROUND)
    work_yards = {p.GetName() for p in ground.GetChild("FittedBays").GetChildren()}
    for p in Usd.PrimRange(ground):
        if not p.IsA(UsdGeom.Mesh):
            continue
        path = p.GetPath().pathString
        parts = path.split("/")
        tags = parts[3:]
        is_pad = "/SourcePolygons/" in path and p.GetName() == "Single" and tags[-2] in work_yards
        is_label = "/OtherSingleBayLabels/" in path
        if not (visible(p) or is_pad or is_label):
            continue
        category = "MappedBaySurfaces" if is_pad else tags[0]
        if category not in children:
            children[category] = collection(category, root)
        name = " ".join(tags[1:]) if len(tags) > 1 else tags[0]
        if is_pad:
            name = "MappedBaySurfaces " + tags[-2]
        batch = Batch(palette)
        batch.add(p, cache.GetLocalToWorldTransform(p), zplane=-0.033 if is_pad else None)
        obj = batch.object(name, children[category], path)
        obj["site_role"] = category
        if is_pad:
            obj["modeled_surface"] = "Yard concrete finish using surveyed odd bay footprints"
    add_curve(stage.GetPrimAtPath("/World/WaigaoqiaoProjectRails"), root, cache, np.zeros(3), palette)
    # The source survey supplies the area IDs; the Kit project authors their
    # pavement typography at the measured yard ends after clipping to roads.
    codes = collection("Yard identification", root)
    survey_ground = Usd.Stage.Open(str(PROJECT / "omniverse/scenes/waigaoqiao_ground.usdc"))
    for yard in survey_ground.GetPrimAtPath(GROUND + "/FittedBays").GetChildren():
        for name in ("YardCodePanel", "YardCode"):
            source = yard.GetChild(name)
            if source and source.IsA(UsdGeom.Mesh):
                lettering = Batch(palette)
                lettering.add(source, cache.GetLocalToWorldTransform(source))
                lettering.object(yard.GetName() + " " + name, codes, source.GetPath())
    return root


def bake_cable_tubes():
    # Blender 5.1 can emit a cyclic reference when exporting a beveled curve
    # as an instance. Evaluate the real bevel surface before USD serialization.
    depsgraph = bpy.context.evaluated_depsgraph_get()
    for obj in list(bpy.data.objects):
        if obj.type != "CURVE":
            continue
        geom = bpy.data.meshes.new_from_object(obj.evaluated_get(depsgraph), depsgraph=depsgraph)
        if not len(geom.polygons):
            raise ValueError(f"Empty tube for {obj.name}")
        name = obj.name
        tube = bpy.data.objects.new(name + " Geometry", geom)
        for coll in list(obj.users_collection):
            coll.objects.link(tube)
        for key in obj.keys():
            tube[key] = obj[key]
        tube.parent = obj.parent
        tube.matrix_local = obj.matrix_local.copy()
        bpy.data.objects.remove(obj, do_unlink=True)
        tube.name = name


def group_equipment_parts(stage, group, path, name):
    members = list(group.objects)
    rig = bpy.data.objects.new(name, None)
    group.objects.link(rig)
    rig["source_prim"] = path
    rig["device_id"] = name
    origin = stage.GetPrimAtPath(path).GetAttribute("smartPort:siteAnchor").Get()
    if origin is None:
        extent = (
            UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
            .ComputeWorldBound(stage.GetPrimAtPath(path + "/Row_03"))
            .ComputeAlignedRange()
        )
        origin = Gf.Vec3d(*extent.GetMidpoint()[:2], extent.GetMin()[2])
    rig.location = origin
    groups = {}
    cache = UsdGeom.XformCache()
    for obj in members:
        src = obj["source_prim"]
        assembly = src[len(path) + 1 :].split("/")[0]
        if name == "Box_1C46_Row03" and assembly != "Row_03":
            continue
        if assembly not in groups:
            pivot = bpy.data.objects.new(assembly, None)
            group.objects.link(pivot)
            pivot.parent = rig
            source = path + "/" + assembly
            pivot["source_prim"] = source
            if assembly in ("SurveySpreader", "SurveyTrolley"):
                prim = stage.GetPrimAtPath(source)
                if prim:
                    pivot.location = Vector(cache.GetLocalToWorldTransform(prim).ExtractTranslation()) - Vector(origin)
            groups[assembly] = pivot
        pivot = groups[assembly]
        obj.parent = pivot
        obj.location -= Vector(origin) + pivot.location


def equipment(stage, root, group, cache, palette, origin):
    root_path = root.GetPath().pathString
    batches = {}
    sensors = {}
    slides = {}
    fittings = {}
    cad_rtg = root.GetName() == "RTG_06"
    spreader_basis = None
    for prim in Usd.PrimRange(root, Usd.TraverseInstanceProxies()):
        if not prim.IsA(UsdGeom.Gprim) or not visible(prim):
            continue
        if prim.IsA(UsdGeom.BasisCurves):
            add_curve(prim, group, cache, origin, palette)
            continue
        relative = prim.GetPath().pathString[len(root_path) + 1 :].split("/")
        sensor = None
        slide_role = prim.GetAttribute("smartPort:slideRole").Get() if cad_rtg else None
        detail = prim.GetParent() if cad_rtg and prim.GetParent().GetAttribute("smartPort:equipmentDetail").Get() else None
        if cad_rtg and not slide_role and not detail:
            current = prim
            while current != root:
                if current.GetAttribute("smartPort:sensorId").Get():
                    sensor = current
                    break
                current = current.GetParent()
        mat = np.asarray(cache.GetLocalToWorldTransform(prim)).copy()
        mat[3, :3] -= origin
        if slide_role:
            key = "/".join(relative)
            source = prim.GetAttribute("smartPort:slideSource").Get()
            side = prim.GetAttribute("smartPort:slideSourceSide").Get()
            if spreader_basis is None:
                spreader = root.GetChild("SurveySpreader")
                spreader_basis = np.asarray(cache.GetLocalToWorldTransform(spreader))[:3, :3].copy()
            # Place the pivot on the head-side cap. Local Y follows the hoist's
            # travel axis so a local-axis edit translates along the CAD groove.
            verts = np.asarray(UsdGeom.Mesh(prim).GetPointsAttr().Get()) @ mat[:3, :3] + mat[3, :3]
            oriented = verts @ spreader_basis.T
            along = side * oriented[:, 1]
            cap = oriented[along > along.max() - .001]
            pivot = ((cap.min(axis=0) + cap.max(axis=0)) * .5) @ spreader_basis
            slides[key] = (slide_role, source, side, pivot)
            mat[:3, :3] = mat[:3, :3] @ spreader_basis.T
            mat[3, :3] = (mat[3, :3] - pivot) @ spreader_basis.T
        elif detail:
            key = detail.GetPath().pathString[len(root_path) + 1 :]
            if key not in fittings:
                fittings[key] = np.asarray(cache.GetLocalToWorldTransform(detail).ExtractTranslation()) - origin
            mat[3, :3] -= fittings[key]
        elif sensor:
            key = sensor.GetPath().pathString[len(root_path) + 1 :]
            if key not in sensors:
                sensors[key] = np.asarray(cache.GetLocalToWorldTransform(sensor).ExtractTranslation()) - origin
            mat[3, :3] -= sensors[key]
        else:
            if "tn__aaa0ab9" in relative:
                end = relative.index("tn__aaa0ab9") + 2
            elif relative[0] == "Gantry":
                end = min(2, len(relative) - 1)
            else:
                end = 1
            key = "/".join(relative[:end])
        if key not in batches:
            batches[key] = Batch(palette, cad_rtg=cad_rtg)
        batches[key].add(prim, mat)
    for key, batch in batches.items():
        path = root_path + "/" + key
        prim = stage.GetPrimAtPath(path)
        sensor_id = prim.GetAttribute("smartPort:sensorId").Get() if key in sensors else None
        label = sensor_id or prim.GetDisplayName() or key.rsplit("/", 1)[-1]
        if key in fittings:
            label = prim.GetAttribute("smartPort:equipmentDetail").Get()
        if key in slides:
            role, source, side, pivot = slides[key]
            part = "InnerRail" if role == "innerRail" else "OuterSleeve"
            label = f"{part}_{source}_{'Negative' if side < 0 else 'Positive'}"
        obj = batch.object(label, group, path, faceted=key in fittings)
        if obj:
            obj["device_id"] = root.GetName()
            if key in fittings:
                obj.location = fittings[key]
                obj["equipment_detail"] = label
                obj["detail_label"] = prim.GetDisplayName()
            if key in slides:
                obj.location = pivot
                obj.rotation_euler = Matrix(spreader_basis.T).to_euler()
                obj["slide_role"] = role
                obj["slide_source"] = source
                obj["slide_source_side"] = side
                basis = prim.GetAttribute("smartPort:modelBasis").Get()
                if basis:
                    obj["model_basis"] = basis
            if sensor_id:
                obj.location = sensors[key]
                obj["sensor_id"] = sensor_id
                obj["mount_host"] = prim.GetAttribute("smartPort:mountHost").Get()
                side = prim.GetAttribute("smartPort:telescopeSide").Get()
                if side is not None:
                    obj["telescope_side"] = side
    print(f"Geometry {root_path} ({len(batches)} assemblies)", flush=True)


def add_quay_fleet(stage, cache, palette):
    cranes = collection("Quayside • 16 STS")
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
    for group_name in ("STSControls", "ImportedCranes"):
        src = stage.GetPrimAtPath("/World/" + group_name)
        roots = [p for p in src.GetChildren() if p.GetName().startswith("STS_") and visible(p)]
        if not roots:
            continue
        reference = roots[0]
        base = np.asarray(cache.GetLocalToWorldTransform(reference))
        dimensions = np.asarray(bounds.ComputeWorldBound(reference).ComputeAlignedRange().GetSize())
        prototype = bpy.data.collections.new("Equipment geometry " + reference.GetName())
        equipment(stage, reference, prototype, cache, palette, base[3, :3])
        for p in roots:
            m = np.asarray(cache.GetLocalToWorldTransform(p))
            if not (
                np.allclose(m[:3, :3], base[:3, :3], atol=1e-7)
                and np.allclose(
                    bounds.ComputeWorldBound(p).ComputeAlignedRange().GetSize(), dimensions, atol=0.02
                )
            ):
                raise ValueError(f"Unexpected STS configuration at {p.GetPath()}")
            instance = bpy.data.objects.new(p.GetName(), None)
            instance.instance_type = "COLLECTION"
            instance.instance_collection = prototype
            instance.empty_display_size = 1
            instance.location = m[3, :3]
            instance["source_prim"] = str(p.GetPath())
            instance["device_id"] = p.GetName()
            cranes.objects.link(instance)


def camera(group, name, eye, focus, lens):
    data = bpy.data.cameras.new(name)
    data.lens = lens
    obj = bpy.data.objects.new(name, data)
    group.objects.link(obj)
    obj.location = eye
    obj.rotation_euler = (Vector(focus) - obj.location).to_track_quat("-Z", "Y").to_euler()
    return obj


def configure_port_views(scene):
    overview = scene.objects["Port_Overview"]
    scene.camera = overview
    # Each camera's near plane is clear of the equipment and pavement in its
    # shot. A centimetre-scale near plane wastes depth precision at quay scale.
    for name, near, far in (
        ("Port_Overview", 160, 9000),
        ("Quay_Waterside", 3, 18000),
        ("Yard_1C46", 0.35, 6000),
    ):
        data = scene.objects[name].data
        data.clip_start = near
        data.clip_end = far

    focus = Vector((10, 20, 0))
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type != "VIEW_3D":
                continue
            view = area.spaces.active
            view.clip_start = 1.0
            view.clip_end = 6000
            view.lens = 50
            region = view.region_3d
            region.view_perspective = "ORTHO"
            region.view_rotation = overview.rotation_euler.to_quaternion()
            region.view_location = focus
            region.view_distance = (overview.location - focus).length
            view.overlay.show_overlays = False
            view.shading.type = "MATERIAL"
            view.shading.color_type = "MATERIAL"
            view.shading.use_scene_world = True
            view.shading.use_scene_lights = True


def main():
    cli = ArgumentParser()
    cli.add_argument("--output", type=Path, default=OUTPUT)
    cli.add_argument("--source", type=Path, default=SOURCE)
    stage_mode = cli.add_mutually_exclusive_group()
    stage_mode.add_argument(
        "--geometry-only",
        action="store_true",
        help="Save the source geometry as a reusable Port_geometry.blend.",
    )
    stage_mode.add_argument(
        "--from-blend", type=Path, help="Use a Port_geometry.blend created by --geometry-only."
    )
    args = cli.parse_args(sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else [])
    folder = args.output.resolve()
    folder.mkdir(exist_ok=True, parents=True)
    if args.from_blend:
        bpy.ops.wm.open_mainfile(filepath=str(args.from_blend.resolve()))
    else:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = bpy.context.scene
        scene.unit_settings.system = "METRIC"
        scene.unit_settings.scale_length = 1
        stage = Usd.Stage.Open(str(args.source.resolve()))
        cache = UsdGeom.XformCache()
        palette = Palette()
        add_ground(stage, cache, palette)
        add_quay_fleet(stage, cache, palette)
        for path, name in [
            ("/World/SurveyScaleRTGs/RTG_06", "RTG_06 • original 1:1 CAD"),
            ("/World/SurveyScaleComparison_1C46", "1C46 • 40-foot container"),
        ]:
            items = collection(name)
            equipment(stage, stage.GetPrimAtPath(path), items, cache, palette, np.zeros(3))
            group_equipment_parts(stage, items, path, "RTG_06" if "RTGs" in path else "Box_1C46_Row03")
        bake_cable_tubes()
        cams = collection("Cameras")
        scene.camera = camera(cams, "Port_Overview", (750, 1870, 1000), (10, 20, 0), 29)
        camera(cams, "Quay_Waterside", (680, 710, 31), (463, 640, 22), 32)
        camera(cams, "Yard_1C46", (-368.33, 232.06, 33), (-357.74, 171.99, 8), 28)
        scene["site"] = "Waigaoqiao Phase IV"
        scene["source_stage"] = args.source.name
        scene["origin_longitude"] = 121.6457
        scene["origin_latitude"] = 31.3348
        scene["coordinate_frame"] = "Local east, north, up; metres"
        scene["visible_STS_count"] = 16
        if args.geometry_only:
            configure_port_views(scene)
            bpy.ops.wm.save_as_mainfile(filepath=str(folder / "Port_geometry.blend"), compress=True)
            return

    scene = bpy.context.scene
    from waigaoqiao_site_fixtures import add_site_fixtures

    print("Surveyed fixtures", add_site_fixtures(scene), flush=True)
    from waigaoqiao_environment_look import apply_port_environment

    print("Environment materials", apply_port_environment(scene, folder), flush=True)
    texture_materials(folder)
    configure_port_views(scene)
    scene.render.resolution_x = 1560
    scene.render.resolution_y = 1000
    scene.render.resolution_percentage = 100
    bpy.context.preferences.filepaths.save_version = 0
    # Textures are all bundled under the destination directory. Set their
    # Blender paths explicitly, so moving the entire output folder works.
    for image in bpy.data.images:
        if image.source == "FILE" and image.filepath:
            location = Path(bpy.path.abspath(image.filepath)).resolve()
            if location.is_relative_to(folder):
                image.filepath = "//" + location.relative_to(folder).as_posix()
    bpy.ops.wm.save_as_mainfile(
        filepath=str(folder / "Waigaoqiao_Port.blend"), compress=True, relative_remap=False
    )
    bpy.ops.wm.usd_export(
        filepath=str(folder / "Waigaoqiao_Port.usdc"),
        use_instancing=True,
        root_prim_path="/World",
        export_custom_properties=True,
        export_uvmaps=True,
        export_materials=True,
        generate_preview_surface=True,
        generate_materialx_network=False,
        convert_world_material=True,
        export_lights=True,
        export_cameras=True,
        relative_paths=True,
        export_textures_mode="KEEP",
        export_animation=False,
        export_curves=True,
        merge_parent_xform=True,
    )
    print("Completed Blender and USD outputs", flush=True)


if __name__ == "__main__":
    main()
