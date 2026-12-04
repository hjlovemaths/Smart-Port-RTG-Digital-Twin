"""Native CAD spreader positions and full-size top corner fittings in the survey scene."""

import math
import os
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom
from rtg_cad_telescope import EXTENSION_TRAVEL_M, LOCK_PITCH, SLIDE_SIDES, author_slide_pair, spreader_side


PROJECT = Path(__file__).resolve().parents[2]
DEFAULT_CAD_SOURCE = PROJECT / "omniverse" / "assets" / "rtg" / "Waigaoqiao_RTG_CAD_mm.usdc"
CONTAINER_LENGTH = {20: 6.058, 40: 12.192}
LOCK_WIDTH = 2.259
SIGNS = ((-1, -1), (1, -1), (-1, 1), (1, 1))
CORNER_NAMES = ("Corner_NX_NY", "Corner_PX_NY", "Corner_NX_PY", "Corner_PX_PY")
ABS_DRAWING = "https://ww2.eagle.org/content/dam/eagle/rules-and-guides/archives/equipment_and_component_certification/45-guide-certification-container-securing-systems2/container-securing-systems-sep-2019.pdf#page=30"
FITTING_DRAWING = "https://lashingequipment.com/wp-content/uploads/2019/12/CR-05.pdf"


def _path(parent):
    return parent.GetPath() if hasattr(parent, "GetPath") else Sdf.Path(parent)


def _attr(prim, name, kind, value):
    prim.CreateAttribute(f"smartPort:{name}", kind, custom=True).Set(value)


def corner_centers(feet, z=0.0):
    """Physical top opening centers. Local X is box width and local Y is box length."""
    return [Gf.Vec3d(sx * LOCK_WIDTH / 2, sy * LOCK_PITCH[feet] / 2, z) for sx, sy in SIGNS]


def _opening_quadrants(width, height, shape):
    """Four arcs, starting at the bottom extreme and traversing counterclockwise."""
    rx, ry = width / 2, height / 2
    arcs = []
    for quadrant in range(4):
        arc = []
        for i in range(7):
            angle = -math.pi / 2 + (quadrant + i / 6) * math.pi / 2
            u, v = math.cos(angle), math.sin(angle)
            # A vertical stadium has two semicircles and straight sidewalls.
            if shape == "slot":
                radius = min(rx, ry)
                x = radius * u
                y = radius * v + math.copysign(ry-radius, -1 if quadrant in (0, 3) else 1)
            else:
                # Upper end fittings have a broad crown and narrower lower throat.
                x, y = rx * u * (1 - 0.35 * max(0, -v)), ry * v
            arc.append((x, y))
        arcs.append(arc)
    return arcs


def _casting(stage, path, center, sx, sy, length):
    """Build the outer and inner surfaces of one hollow three-opening casting."""
    cx, cy, top = center
    x = sorted((sx * 2.438 / 2, sx * (2.438 / 2 - .162)))
    y = sorted((sy * length / 2, sy * (length / 2 - .178)))
    outer = [x, y, (top-.118, top)]
    inner = [(a+.012, b-.012) for a, b in outer]
    points, vertices, counts, indices, colors = [], {}, [], [], []
    steel, interior = (.39, .42, .43), (.10, .12, .13)

    def face(coords, normal, color):
        # Orient every panel into its surrounding air, including the cavity.
        pts = [Gf.Vec3d(*p) for p in coords]
        if Gf.Dot(Gf.Cross(pts[1]-pts[0], pts[2]-pts[0]), normal) < 0:
            pts.reverse()
        keys = [tuple(round(v, 8) for v in p) for p in pts]
        if len(set(keys)) != len(keys):
            return
        for key in keys:
            if key not in vertices:
                vertices[key] = len(points)
                points.append(key)
            indices.append(vertices[key])
        counts.append(len(keys))
        colors.append(color)

    for axis, (u, v) in enumerate(((1, 2), (0, 2), (0, 1))):
        for sign in (-1, 1):
            normal = Gf.Vec3d.Axis(axis) * sign
            opening = sign == (sx, sy, 1)[axis]
            if opening:
                origin = ((cy, top-.059), (cx, top-.059), (cx, cy))[axis]
                if axis == 2:
                    # Long axis of the top slot is the longitudinal box axis.
                    arcs = _opening_quadrants(.0635, .124, "slot")
                elif axis == 0:
                    arcs = _opening_quadrants(.051, .0795, "slot")
                else:
                    arcs = _opening_quadrants(.0635, .073, "shield")
                arcs = [[(a+origin[0], b+origin[1]) for a,b in arc] for arc in arcs]

            def point(uv, depth):
                xyz = [0.0]*3
                xyz[u], xyz[v], xyz[axis] = *uv, depth
                return Gf.Vec3d(*xyz)

            for bounds, direction, paint in ((outer, normal, steel), (inner, -normal, interior)):
                a,b = bounds[u]
                c,d = bounds[v]
                depth = bounds[axis][int(sign > 0)]
                corners = [point(uv, depth) for uv in ((a,c), (b,c), (b,d), (a,d))]
                if not opening:
                    face(corners, direction, paint)
                    continue
                for i, arc in enumerate(arcs):
                    border = [point(q, depth) for q in arc]
                    prev = point(arcs[i-1][-1], depth)
                    # The slot's straight side between adjacent quadrants is
                    # split at its midpoint so each triangle faces the opening.
                    mid = (border[0]+prev)/2
                    face([corners[i], corners[(i+1)%4], mid], direction, paint)
                    face([corners[i], mid, prev], direction, paint)
                    face([corners[(i+1)%4], border[0], mid], direction, paint)
                    for p, q in zip(border, border[1:]):
                        face([corners[(i+1)%4], p, q], direction, paint)

            if opening:
                # Include the straight-side midpoints used by the bearing faces.
                loop = []
                for i, arc in enumerate(arcs):
                    prev, curr = arcs[i-1][-1], arc[0]
                    mid = tuple((a+b)/2 for a,b in zip(prev,curr))
                    loop.extend([mid, *arc])
                outside = outer[axis][int(sign > 0)]
                inside = inner[axis][int(sign > 0)]
                for a,b in zip(loop, loop[1:] + loop[:1]):
                    p,q = point(a,outside), point(b,outside)
                    face([p,q,point(b,inside),point(a,inside)],
                         point(origin,outside)-(p+q)/2, (.18,.20,.21))

    mesh = UsdGeom.Mesh.Define(stage, path)
    mesh.CreatePointsAttr(points)
    mesh.CreateFaceVertexCountsAttr(counts)
    mesh.CreateFaceVertexIndicesAttr(indices)
    mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
    mesh.CreateDoubleSidedAttr(True)
    mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(mesh.GetPointsAttr().Get()))
    mesh.CreateDisplayColorPrimvar(UsdGeom.Tokens.uniform).Set(colors)
    _attr(mesh.GetPrim(), "topOpeningCenter", Sdf.ValueTypeNames.Point3d, center)


def add_top_corner_castings(stage, parent, feet, top_z):
    """Add four open upper ISO corner fittings, local to a bottom-centered box."""
    centers = corner_centers(feet, top_z)
    root = UsdGeom.Xform.Define(stage, _path(parent).AppendChild("TopCornerCastings")).GetPrim()
    for name, center, (sx, sy) in zip(CORNER_NAMES, centers, SIGNS):
        _casting(stage, root.GetPath().AppendChild(name), center, sx, sy, CONTAINER_LENGTH[feet])
    _attr(root, "openingCenters", Sdf.ValueTypeNames.Point3dArray, centers)
    _attr(root, "openingWidthLengthM", Sdf.ValueTypeNames.Double2, Gf.Vec2d(.0635, .124))
    _attr(root, "spacingSource", Sdf.ValueTypeNames.String, ABS_DRAWING)
    _attr(root, "castingDrawing", Sdf.ValueTypeNames.String, FITTING_DRAWING)
    return root


# The source's X/Y/Z axes are gantry travel, height and crane span in mm.
# Origin is halfway between the four original 04 parts, at their lowest steel.
NATIVE_TO_LOCAL = Gf.Matrix4d(0, .001, 0, 0, 0, 0, .001, 0, .001, 0, 0, 0,
                              -1.235, -9.75, -9.898, 1)
# Measured centers of 输入8, 输入7, 输入10, 输入9. Their four single-groove
# sheaves have a measured groove radius of 403.945 mm in the original assembly.
SHEAVE_AXES = ((7764.460083, 11710.164978, 734.999554), (7764.460083, 11710.164978, 1717.290115),
               (11742.730042, 11710.164978, 734.999554), (11742.730042, 11710.164978, 1717.290115))
GROOVE_RADIUS_MM = 403.945007
LOCK_PARTS = ("tn__043_w4jcj2mX3ucZ0", "tn__041_w4jcj2mX3ucZ0", "tn__044_w4jcj2mX3ucZ0", "tn__042_w4jcj2mX3ucZ0")


def _asset_reference(stage, source_asset):
    absolute = Path(source_asset).resolve()
    layer_path = stage.GetEditTarget().GetLayer().realPath
    if layer_path and Path(layer_path).drive == absolute.drive:
        return Path(os.path.relpath(absolute, Path(layer_path).parent)).as_posix()
    return absolute.as_posix()


def _mount_native(stage, spreader, source, source_asset, include_sensors):
    root = source.GetDefaultPrim()
    config = root.GetChild(root.GetName()).GetChild("tn__aaa0ab9")
    assembly = next(p for p in config.GetChildren() if p.GetDisplayName().startswith("外四轮胎吊吊具-"))
    frame = next(p for p in assembly.GetChildren() if p.GetDisplayName().startswith("吊具-"))
    cad = UsdGeom.Xform.Define(stage, spreader.GetPath().AppendChild("NativeCAD"))
    cad.GetPrim().GetReferences().AddReference(_asset_reference(stage, source_asset), root.GetPath())
    cad.MakeMatrixXform().Set(NATIVE_TO_LOCAL)

    def mapped(part):
        return part.GetPath().ReplacePrefix(root.GetPath(), cad.GetPath())

    # Reference the complete source so the selected parts retain CAD materials
    # and instances. Keep sensors on this copy only when their host is the hoist.
    from waigaoqiao_survey_rtg import sensor_mount

    sensor_parts = {}
    for part in config.GetChildren():
        if part == assembly:
            continue
        sensor_id, host = sensor_mount(part.GetDisplayName())
        mounted = stage.OverridePrim(mapped(part))
        if include_sensors and host == "SurveySpreader":
            sensor_parts[part] = mounted
            _attr(mounted, "sensorId", Sdf.ValueTypeNames.String, sensor_id)
            _attr(mounted, "mountHost", Sdf.ValueTypeNames.Token, host)
        else:
            mounted.SetActive(False)
    parts = [assembly.GetChild(name) for name in LOCK_PARTS]
    if any(not p for p in parts):
        raise ValueError("The original CAD assembly is missing a measured 04 lock-shaped part")
    paths = [mapped(p) for p in parts]
    spreader.CreateRelationship("smartPort:nativeLockParts", custom=True).SetTargets(paths)
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_])
    centers = []
    for part in parts:
        extent = bounds.ComputeWorldBound(part).ComputeAlignedRange()
        center = extent.GetMidpoint()
        center[1] = extent.GetMin()[1]
        centers.append(NATIVE_TO_LOCAL.Transform(center))
    cache = UsdGeom.XformCache()
    movable = []
    parts = [p for p in assembly.GetChildren() if p != frame] + list(frame.GetChildren())
    for part in [*parts, *sensor_parts]:
        box = bounds.ComputeWorldBound(part).ComputeAlignedRange()
        if box.IsEmpty() or (part not in sensor_parts and box.GetMin()[1] >= 11100):
            continue
        x = box.GetMidpoint()[0]
        side = (-1 if x < 7950 else 1 if x > 11550 else 0) if part in sensor_parts else spreader_side(part.GetName(), box)
        if part in sensor_parts:
            _attr(sensor_parts[part], "telescopeSide", Sdf.ValueTypeNames.Int, side)
        if side:
            parent_to_source = cache.GetParentToWorldTransform(part)
            # Parent-space outer translation leaves the child geometry and all
            # native local rotations/scales untouched, including instance roots.
            travel_mm = EXTENSION_TRAVEL_M * 1000
            offset = parent_to_source.GetInverse().TransformDir(Gf.Vec3d(side * travel_mm, 0, 0))
            movable.append((mapped(part), offset))
            if part.GetName() in SLIDE_SIDES:
                outer = stage.GetPrimAtPath(mapped(part))
                inner = UsdGeom.Mesh.Define(stage, outer.GetPath().ReplaceName(part.GetName() + "_Inner"))
                rest = inner.MakeMatrixXform()
                rest.Set(UsdGeom.Xformable(part).GetLocalTransformation())
                extension = inner.AddTranslateOp(UsdGeom.XformOp.PrecisionDouble, "survey40Foot")
                inner.SetXformOpOrder([extension, rest])
                author_slide_pair(part, outer, inner.GetPrim())
                movable.append((inner.GetPath(), -offset))
    return movable, centers


def _extend(stage, movable):
    for path, offset in movable:
        xf = UsdGeom.Xformable(stage.GetPrimAtPath(path))
        original = xf.GetOrderedXformOps()
        existing = xf.GetPrim().GetAttribute("xformOp:translate:survey40Foot")
        extension = (UsdGeom.XformOp(existing) if existing else
                     xf.AddTranslateOp(UsdGeom.XformOp.PrecisionDouble, "survey40Foot"))
        extension.Set(offset)
        xf.SetXformOpOrder([extension, *[op for op in original if op.GetOpName() != extension.GetOpName()]],
                           xf.GetResetXformStack())


def author_site_spreader(stage, parent, center, along, feet=20, source_asset=DEFAULT_CAD_SOURCE, include_sensors=False):
    """Mount the original CAD head at its pin-tip center, preserving the native pin spacing."""
    if feet not in LOCK_PITCH:
        raise ValueError("Survey spreader supports 20 and 40 ft configurations")
    along = Gf.Vec3d(along[0], along[1], 0)
    if along.Normalize() < 1e-8:
        raise ValueError("Spreader requires a horizontal box-length direction")
    center = Gf.Vec3d(*center)
    pose = Gf.Matrix4d(along[1], -along[0], 0, 0, *along, 0, 0, 0, 1, 0, *center, 1)
    path = _path(parent).AppendChild("SurveySpreader")
    xf = UsdGeom.Xform.Define(stage, path)
    parent_world = UsdGeom.XformCache().GetParentToWorldTransform(xf.GetPrim())
    xf.MakeMatrixXform().Set(pose * parent_world.GetInverse())
    root = xf.GetPrim()
    source = Usd.Stage.Open(Path(source_asset).resolve().as_posix())
    if not source or UsdGeom.GetStageMetersPerUnit(source) != .001 or UsdGeom.GetStageUpAxis(source) != UsdGeom.Tokens.y:
        raise ValueError("Survey spreader requires the native Y-up millimetre CAD assembly")
    movable, native_centers = _mount_native(stage, root, source, source_asset, include_sensors)

    tangents = [NATIVE_TO_LOCAL.Transform(Gf.Vec3d(x, y, z + side * GROOVE_RADIUS_MM))
                for x, y, z in SHEAVE_AXES for side in (-1, 1)]
    outer = [tangents[i] for i in (0, 3, 4, 7)]
    _attr(root, "ropeAttachmentPoints", Sdf.ValueTypeNames.Point3dArray, outer)
    _attr(root, "ropeAttachmentPointsWorld", Sdf.ValueTypeNames.Point3dArray, [pose.Transform(p) for p in outer])
    _attr(root, "sheaveTangentPointsWorld", Sdf.ValueTypeNames.Point3dArray, [pose.Transform(p) for p in tangents])
    _attr(root, "isoSpacingSource", Sdf.ValueTypeNames.String, ABS_DRAWING)
    _attr(root, "sourcePart", Sdf.ValueTypeNames.String, "外四轮胎吊吊具 / 吊具板04 (four CAD parts)")
    width = native_centers[1][0] - native_centers[0][0]
    closed_pitch = native_centers[2][1] - native_centers[0][1]
    _attr(root, "cadMinusISOAbsolutePerCornerM", Sdf.ValueTypeNames.Double2,
          Gf.Vec2d(abs(width - LOCK_WIDTH) / 2, abs(closed_pitch - LOCK_PITCH[20]) / 2))
    _attr(root, "isLockEngagementValidated", Sdf.ValueTypeNames.Bool, False)
    variants = root.GetVariantSets().AddVariantSet("length")
    for size in (20, 40):
        name = f"{size}ft"
        variants.AddVariant(name)
        variants.SetVariantSelection(name)
        with variants.GetVariantEditContext():
            if size == 40:
                _extend(stage, movable)
            else:
                for member, _ in movable:
                    if member.name.endswith("_Inner"):
                        stage.GetPrimAtPath(member).GetAttribute("xformOp:translate:survey40Foot").Set(Gf.Vec3d(0))
            travel = (LOCK_PITCH[size] - LOCK_PITCH[20]) / 2
            centers = [p + Gf.Vec3d(0, sy * travel, 0) for p, (_, sy) in zip(native_centers, SIGNS)]
            _attr(root, "twistlockCenters", Sdf.ValueTypeNames.Point3dArray, centers)
            _attr(root, "twistlockCentersWorld", Sdf.ValueTypeNames.Point3dArray, [pose.Transform(p) for p in centers])
            _attr(root, "isoBoxHoleCentersLocal", Sdf.ValueTypeNames.Point3dArray, corner_centers(size))
            _attr(root, "nativeLockSpacingWidthLengthM", Sdf.ValueTypeNames.Double2,
                  Gf.Vec2d(width, closed_pitch + 2 * travel))
            _attr(root, "positionBasis", Sdf.ValueTypeNames.Token, "originalClosedCAD" if size == 20 else "inferredRigidEndExtension")
    variants.SetVariantSelection(f"{feet}ft")
    return root


def hide_project_spreader(stage, hoist):
    """Hide former carried visuals in this overlay without changing its source layer or controllers."""
    parent = stage.GetPrimAtPath(_path(hoist))
    for child in parent.GetChildren():
        if child.GetName().startswith(("CadModel", "RTG_SPREAD_REDRAW_", "RTG_SPREADER_TELESCOPE_", "ANIM_CTRL_SPREADER_TELESCOPE_", "YLOAD_")):
            if child.IsA(UsdGeom.Imageable):
                UsdGeom.Imageable(child).CreateVisibilityAttr().Set(UsdGeom.Tokens.invisible)
