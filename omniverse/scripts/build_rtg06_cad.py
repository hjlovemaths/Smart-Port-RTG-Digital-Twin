"""Mount the metre-accurate 外四码头 SolidWorks assembly on RTG06's scene controls.

Convert the supplied assembly to a Y-up USDC with the Omniverse HOOPS CAD
converter at tessellation level 1, keeping metadata and instance references.
Pass that intermediate file to this builder.
"""

import argparse
import math
from pathlib import Path
import re

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

from build_yard_expansion_prep import DIGIT_SEGMENTS
from rtg_lidar_mounts import SIM_MOUNTS
from rtg05_cad_finishes import paint_native_cad
from rtg_cad_telescope import EXTENSION_TRAVEL_M, SLIDE_SIDES, author_slide_pair, spreader_side
from rtg_transfer_motion import GANTRY_PATH, HOIST_PATH, PRIMARY_ROOT, ROPE_SYSTEM_PATH, TROLLEY_PATH, rtg_path


PROJECT = Path(__file__).resolve().parents[2]
SCENE = PROJECT / "omniverse/scenes/smart_port.usda"
OUTPUT = SCENE.with_name("rtg06_cad.usdc")
RTG = Sdf.Path(rtg_path(6))
GANTRY, TROLLEY, HOIST, ROPES = (
    Sdf.Path(str(RTG) + path.removeprefix(PRIMARY_ROOT))
    for path in (GANTRY_PATH, TROLLEY_PATH, HOIST_PATH, ROPE_SYSTEM_PATH)
)
FRONT = HOIST.AppendChild("ANIM_CTRL_SPREADER_TELESCOPE_FRONT")
REAR = HOIST.AppendChild("ANIM_CTRL_SPREADER_TELESCOPE_REAR")
STATIC = RTG.GetParentPath().AppendChild("SMART_PORT_STATIC_RTG_YARD_M30")
STATIC_ROPES = RTG.GetParentPath().AppendPath("SMART_PORT_STATIC_RTG_HOIST_ROPES/SMART_PORT_STATIC_RTG_YARD_M30_HOIST_ROPES")
TROLLEY_CAMERAS = {1, 2, 3, 29}
SPREADER_CAMERAS = {4, 5, 6, 7, 30, 31}
TROLLEY_LIDARS = {1, 2, 3, 4, 5, 23}
NUMBER = re.compile(r"^C(\d+)相机-\d+$")
LIDAR = re.compile(r"^L(\d+)雷达-\d+$")
CAMERA_BODY_PREFIXES = ("DS-2", "iDS-TCM", "F2105-RE")


def world_range(cache, prim):
    return cache.ComputeWorldBound(prim).ComputeAlignedRange()


def cad_to_world(cad_anchor, world_anchor, meters_per_unit):
    """CAD units map from X/Y/Z length/height/span to scene Y/Z/X."""
    cx, cy, cz = cad_anchor
    x, y, z = world_anchor
    return Gf.Matrix4d(
        0, meters_per_unit, 0, 0,
        0, 0, meters_per_unit, 0,
        meters_per_unit, 0, 0, 0,
        x - meters_per_unit * cz, y - meters_per_unit * cx, z - meters_per_unit * cy, 1,
    )


def cad_triangles(prim, xforms):
    """Yield source-assembly triangles, including referenced CAD parts."""
    parts = iter(Usd.PrimRange(prim, Usd.TraverseInstanceProxies()))
    for part in parts:
        # Only the original load-bearing surfaces determine the rope anchors.
        if part.GetAttribute("smartPort:equipmentDetail").Get():
            parts.PruneChildren()
            continue
        if not part.IsA(UsdGeom.Mesh):
            continue
        mesh = UsdGeom.Mesh(part)
        matrix = xforms.GetLocalToWorldTransform(part)
        points = [matrix.Transform(Gf.Vec3d(p)) for p in mesh.GetPointsAttr().Get()]
        indices = mesh.GetFaceVertexIndicesAttr().Get()
        start = 0
        for count in mesh.GetFaceVertexCountsAttr().Get():
            for index in range(start + 1, start + count - 1):
                yield points[indices[start]], points[indices[index]], points[indices[index + 1]]
            start += count


def trolley_support(triangles, anchor):
    """Find the lowest CAD deck face nearest the vertical line above a sheave."""
    x, height, z = anchor
    closest = None
    closest_xy = float("inf")
    for a, b, c in triangles:
        if min(a[1], b[1], c[1]) <= height:
            continue
        ab, ac = b - a, c - a
        area = ab[0] * ac[2] - ab[2] * ac[0]
        if abs(area) < 1e-7:
            continue
        dx, dz = x - a[0], z - a[2]
        u = (dx * ac[2] - dz * ac[0]) / area
        v = (ab[0] * dz - ab[2] * dx) / area
        if min(u, v) >= -1e-9 and u + v <= 1 + 1e-9:
            foot = a + ab * u + ac * v
            distance_sq = 0.
        else:
            # A sheave above a deck opening needs the nearest actual support.
            candidates = []
            for first, last in ((a, b), (b, c), (c, a)):
                edge = last - first
                length_sq = edge[0] ** 2 + edge[2] ** 2
                position = ((x - first[0]) * edge[0] + (z - first[2]) * edge[2]) / length_sq if length_sq else 0.
                point = first + edge * min(1., max(0., position))
                candidates.append(((point[0] - x) ** 2 + (point[2] - z) ** 2, point[1], point))
            distance_sq, _, foot = min(candidates, key=lambda hit: hit[:2])
        if distance_sq < closest_xy - 1e-7 or (
            abs(distance_sq - closest_xy) <= 1e-7 and (closest is None or foot[1] < closest[1])
        ):
            closest, closest_xy = foot, distance_sq
    if closest is None or closest_xy > 500. ** 2:
        raise ValueError("No CAD trolley support above the hoist rope")
    return closest


def cad_rope_points(config, source_bounds, source_xforms, trolley_world, spreader_world, trolley_inverse, width):
    trolley = next(p for p in config.GetChildren() if p.GetDisplayName().startswith("小车架-"))
    assembly = next(p for p in config.GetChildren() if p.GetDisplayName().startswith("外四轮胎吊吊具-"))
    spreader = next(p for p in assembly.GetChildren() if p.GetDisplayName().startswith("吊具-"))
    sheaves = {p.GetDisplayName(): p for p in spreader.GetChildren()}
    deck = list(cad_triangles(trolley, source_xforms))
    world_to_trolley_cad = trolley_world.GetInverse()
    points = []
    # The supplied SolidWorks spreader has four single-groove sheaves.
    for identifier in ("输入7", "输入8", "输入9", "输入10"):
        sheave = sheaves[identifier]
        center = world_range(source_bounds, sheave).GetMidpoint()
        axle, yy, zz = center
        groove_radius = max(
            math.hypot(point[1] - yy, point[2] - zz)
            for triangle in cad_triangles(sheave, source_xforms) for point in triangle
            if abs(point[0] - axle) < .02
        )
        for side in (-1, 1):
            tangent = spreader_world.Transform(Gf.Vec3d(axle, yy, zz + side * groove_radius))
            tangent[0] += side * width / 2
            support = trolley_support(deck, world_to_trolley_cad.Transform(tangent))
            upper = trolley_world.Transform(support)
            points.extend(Gf.Vec3f(trolley_inverse.Transform(p)) for p in (upper, tangent))
    return points


def material(stage, name, color, emissive):
    path = RTG.AppendPath(f"CadMarkerMaterials/{name}")
    surface = UsdShade.Material.Define(stage, path)
    shader = UsdShade.Shader.Define(stage, path.AppendChild("PreviewSurface"))
    shader.CreateIdAttr("UsdPreviewSurface")
    shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*color))
    shader.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*emissive))
    shader.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(.7)
    surface.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")
    return surface


def label_mesh(stage, path, rects, center, right, transform, mat):
    up = Gf.Vec3d(0, 0, 1)
    points = [
        Gf.Vec3f(transform.Transform(center + right * x + up * y))
        for left, bottom, width, height in rects
        for x, y in (
            (left, bottom), (left + width, bottom),
            (left + width, bottom + height), (left, bottom + height),
        )
    ]
    mesh = UsdGeom.Mesh.Define(stage, path)
    mesh.CreatePointsAttr(points)
    mesh.CreateFaceVertexCountsAttr([4] * len(rects))
    mesh.CreateFaceVertexIndicesAttr(list(range(len(points))))
    mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
    UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(mat)


def camera_body(camera):
    # Some stations wrap a reused numbered assembly. Take the first camera
    # model below that wrapper, including its housing and any sun shield.
    for part in Usd.PrimRange(camera, Usd.TraverseInstanceProxies()):
        if part.GetDisplayName().startswith(CAMERA_BODY_PREFIXES):
            return part
    raise ValueError(f"Camera body missing in {camera.GetDisplayName()}")


def camera_label(stage, path, number, bounds, body_to_world, equipment_center, materials):
    center = bounds.GetMidpoint()
    delta = center - equipment_center
    # Spreader end views are along the length of the spreader.
    axis = 0 if number not in SPREADER_CAMERAS and abs(delta[0]) > abs(delta[1]) else 1
    outward = Gf.Vec3d(0)
    outward[axis] = 1 if delta[axis] > 0 else -1
    # Keep the bottom of the compact plate at the housing's upper edge,
    # leaving the lens area below the number visible.
    scale = .65
    half_height = .14 * scale
    label = center + outward * (.5 * bounds.GetSize()[axis] + .012)
    label[2] = bounds.GetMax()[2] + half_height - .008
    body_inverse = body_to_world.GetInverse()
    for face, normal in (("Outside", outward), ("Inside", -outward)):
        right = Gf.Cross(Gf.Vec3d(0, 0, 1), normal)
        text = f"C{number}"
        width = (.17 * len(text) + .08) * scale
        label_mesh(stage, path.AppendChild(f"NumberPlate{face}"),
                   [(-width / 2, -half_height, width, 2 * half_height)], label + normal * .009,
                   right, body_inverse, materials[0])
        segments = {
            "top": (-.05, .075, .10, .02), "middle": (-.05, -.01, .10, .02),
            "bottom": (-.05, -.095, .10, .02), "upper_left": (-.06, .0, .02, .085),
            "lower_left": (-.06, -.085, .02, .085), "upper_right": (.04, .0, .02, .085),
            "lower_right": (.04, -.085, .02, .085),
        }
        strokes = []
        for index, char in enumerate(text):
            offset = .17 * (index - (len(text) - 1) / 2)
            keys = ("top", "upper_left", "lower_left", "bottom") if char == "C" else DIGIT_SEGMENTS[char]
            for key in keys:
                left, bottom, width, height = segments[key]
                strokes.append(((left + offset) * scale, bottom * scale, width * scale, height * scale))
        label_mesh(stage, path.AppendChild(f"Number{face}"), strokes, label + normal * .011,
                   right, body_inverse, materials[1])


def build(cad_path, output=OUTPUT):
    source = paint_native_cad(cad_path, Path(output).parent)
    source_root = source.GetDefaultPrim()
    config = source_root.GetChild(source_root.GetName()).GetChild("tn__aaa0ab9")
    if not config or UsdGeom.GetStageUpAxis(source) != "Y" or UsdGeom.GetStageMetersPerUnit(source) != .001:
        raise ValueError("Expected the HOOPS export of the RTG assembly in CAD millimetres")
    source_layer = source.GetRootLayer()
    source_bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
    source_xforms = UsdGeom.XformCache()

    port = Usd.Stage.Open(str(SCENE))
    if OUTPUT.exists():
        port.MuteLayer(str(OUTPUT))
    world_xforms = UsdGeom.XformCache(Usd.TimeCode(port.GetStartTimeCode()))
    old_bounds = UsdGeom.BBoxCache(world_xforms.GetTime(), ["default", "render"], False, True)
    legs = port.GetPrimAtPath(GANTRY)
    tires = [
        world_range(old_bounds, part).GetMidpoint()
        for part in legs.GetChildren() if "black_tire_axis_X_rolls_Y" in part.GetName()
    ]
    if len(tires) != 8:
        raise ValueError("Expected eight original tires to locate the RTG06 parking position")
    track_center = sum(tires, Gf.Vec3d(0)) / len(tires)
    track_center[2] = 0
    # All parts share a single assembly transformation at the reference pose.
    # USD controller parents differ, so compensate each parent when authoring
    # its local transform. This preserves both CAD distances and mounting points.
    meters_per_unit = UsdGeom.GetStageMetersPerUnit(source)
    cad_world = cad_to_world((9750, 0, 1235), track_center, meters_per_unit)
    placements = {controller: cad_world for controller in (GANTRY, TROLLEY, HOIST, FRONT, REAR)}

    layer = Sdf.Layer.CreateAnonymous("rtg06_cad.usdc")
    layer.documentation = "外四码头 RTG06 SolidWorks assembly in native proportions. Source millimetres converted to metres."
    stage = Usd.Stage.Open(layer)
    UsdGeom.Scope.Define(stage, source_root.GetPath())
    # Preserve the export's internal reference and material paths while moving
    # each assembly group under its corresponding scene motion controller.
    for library in ("Looks", "Prototypes"):
        path = source_root.GetPath().AppendChild(library)
        Sdf.CopySpec(source_layer, path, layer, path)
    for path, matrix in placements.items():
        controller = port.GetPrimAtPath(path)
        for old_visual in controller.GetChildren():
            if old_visual.GetPath() not in (*placements, ROPES) and old_visual.IsA(UsdGeom.Imageable):
                UsdGeom.Imageable(stage.OverridePrim(old_visual.GetPath())).CreateVisibilityAttr("invisible")
        cad = UsdGeom.Xform.Define(stage, path.AppendChild("CadModel"))
        local = matrix * world_xforms.GetLocalToWorldTransform(controller).GetInverse()
        cad.AddTransformOp().Set(local)

    root = stage.OverridePrim(RTG)
    UsdGeom.Imageable(root).CreateVisibilityAttr("inherited")
    root.CreateAttribute("source:assemblyName", Sdf.ValueTypeNames.String, custom=True).Set("外四码头轮胎吊（RTG）.SLDASM")
    root.CreateAttribute("source:metersPerCadUnit", Sdf.ValueTypeNames.Double, custom=True).Set(meters_per_unit)
    root.CreateAttribute("source:spreaderExtensionTravelM", Sdf.ValueTypeNames.Double, custom=True).Set(EXTENSION_TRAVEL_M)
    for path in (STATIC, STATIC_ROPES):
        UsdGeom.Imageable(stage.OverridePrim(path)).CreateVisibilityAttr("invisible")
    # RTG06 references the primary RTG's controls. Its session-mounted
    # synthetic scanners use the old crane dimensions and have no CAD mounts.
    for mount in SIM_MOUNTS:
        parent = Sdf.Path(mount.parent_path).ReplacePrefix(Sdf.Path(PRIMARY_ROOT), RTG)
        stage.OverridePrim(parent.AppendChild(f"SIM_LIDAR_{mount.id.upper()}")).SetActive(False)
    for name in ("SIM_LIDAR_YARD", "SIM_LIDAR_PERIMETER"):
        stage.OverridePrim(TROLLEY.AppendChild(name)).SetActive(False)
    materials = (material(stage, "Backing", (.025, .09, .14), (.01, .035, .05)),
                 material(stage, "Letters", (.94, .98, 1), (.32, .35, .38)))

    def copy(part, controller, name=None, *, transform=None):
        path = controller.AppendChild("CadModel").AppendChild(name or part.GetName())
        Sdf.CopySpec(source_layer, part.GetPath(), layer, path)
        if transform is not None:
            xf = UsdGeom.Xformable(stage.GetPrimAtPath(path))
            op = xf.AddTransformOp(opSuffix="cadAssembly")
            op.Set(transform)
            xf.SetXformOpOrder([op])
        return path

    def spreader_end(part):
        midpoint = world_range(source_bounds, part).GetMidpoint()[0]
        return FRONT if midpoint > 11550 else REAR if midpoint < 7950 else HOIST

    cameras = {}
    for part in config.GetChildren():
        name = part.GetDisplayName()
        bounds = world_range(source_bounds, part)
        if bounds.IsEmpty() or name.startswith(("普通重箱区标线", "集装箱大卡车")):
            continue
        if match := NUMBER.fullmatch(name):
            number = int(match[1])
            if number in cameras:
                raise ValueError(f"Duplicate CAD camera assembly C{number}")
            controller = (TROLLEY if number in TROLLEY_CAMERAS else
                          spreader_end(part) if number in SPREADER_CAMERAS else GANTRY)
            path = copy(part, controller, f"C{number}")
            prim = stage.GetPrimAtPath(path)
            prim.SetDisplayName(f"C{number}")
            prim.CreateAttribute("camera:sequence", Sdf.ValueTypeNames.Int, custom=True).Set(number)
            cad_to_scene = placements[controller]
            body = camera_body(part)
            prim.CreateRelationship("camera:body", custom=True).SetTargets(
                [body.GetPath().ReplacePrefix(part.GetPath(), path)])
            body_bounds = source_bounds.ComputeWorldBound(body)
            body_bounds.Transform(cad_to_scene)
            camera_label(stage, path, number, body_bounds.ComputeAlignedRange(),
                         source_xforms.GetLocalToWorldTransform(part) * cad_to_scene, track_center, materials)
            cameras[number] = path
        elif name.startswith("外四轮胎吊吊具-"):
            for child in part.GetChildren():
                if child.GetDisplayName().startswith("吊具-"):
                    for visual in child.GetChildren():
                        side = spreader_side(visual.GetName(), world_range(source_bounds, visual))
                        parent = {-1: REAR, 0: HOIST, 1: FRONT}[side]
                        pose = source_xforms.GetLocalToWorldTransform(visual)
                        outer = copy(visual, parent, f"Spreader_{visual.GetName()}", transform=pose)
                        if visual.GetName() in SLIDE_SIDES:
                            opposite = FRONT if side < 0 else REAR
                            inner = copy(visual, opposite, f"Spreader_{visual.GetName()}_Inner", transform=pose)
                            author_slide_pair(visual, stage.GetPrimAtPath(outer), stage.GetPrimAtPath(inner))
                else:
                    copy(child, spreader_end(child), transform=source_xforms.GetLocalToWorldTransform(child))
        elif name.startswith("小车架-"):
            copy(part, TROLLEY)
        elif match := LIDAR.fullmatch(name):
            number = int(match[1])
            controller = TROLLEY if number in TROLLEY_LIDARS else spreader_end(part) if number <= 11 else GANTRY
            copy(part, controller)
        else:
            copy(part, GANTRY)
    if set(cameras) != set(range(1, 33)):
        raise ValueError("Expected 32 uniquely numbered camera assemblies in the supplied CAD")
    root.CreateRelationship("rtg:cameraMarkers", custom=True).SetTargets([cameras[i] for i in range(1, 33)])

    # Keep the simulation controller, with ropes seated on real CAD faces.
    rope = UsdGeom.BasisCurves.Define(stage, ROPES)
    trolley_inverse = world_xforms.GetLocalToWorldTransform(port.GetPrimAtPath(TROLLEY)).GetInverse()
    width = .024
    rope_points = cad_rope_points(config, source_bounds, source_xforms, cad_world, cad_world,
                                  trolley_inverse, width)
    rope.CreatePointsAttr(rope_points)
    rope.CreateCurveVertexCountsAttr([2] * (len(rope_points) // 2))
    rope.CreateWidthsAttr([width])
    rope.SetWidthsInterpolation(UsdGeom.Tokens.constant)
    rope.GetExtentAttr().Block()
    if not layer.Export(str(output)):
        raise RuntimeError(f"Could not write {output}")
    print(f"RTG06 assembly: {meters_per_unit} metres per CAD unit, {len(cameras)} cameras. Saved {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cad_usdc", nargs="?", type=Path,
                        default=PROJECT / "omniverse/assets/rtg/Waigaoqiao_RTG_CAD_mm.usdc",
                        help="Original millimetre HOOPS USD export of 外四码头轮胎吊（RTG）.SLDASM")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    build(args.cad_usdc, args.output)
