"""Compose the project equipment on the Waigaoqiao GIS site in native USD."""

from argparse import ArgumentParser
from collections import defaultdict
from dataclasses import dataclass
from math import atan2, cos, pi, radians, sin
from pathlib import Path
import sys

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt


ROOT = Path(__file__).resolve().parents[2]
SCENES = ROOT / "omniverse" / "scenes"
LEGACY_STAGE = SCENES / "smart_port.usda"
sys.path.insert(0, str(ROOT / "services"))

from iecs_port import FULL_CRANES, crane_prim
from rtg_live_control import GANTRY_PATH
from rtg_transfer_motion import rtg_id, rtg_path
from build_waigaoqiao_ground import FITTED_PAD_Z
from build_waigaoqiao_reference_facilities import FACILITIES_LAYER
from waigaoqiao_operations import CAD_GEAR, STANDARD_GEAR


ORIGIN = (121.6457, 31.3348)
QUAY = radians(-28.3983)
RIG_YARDS = (
    "10", "20", "30", "40", "1C", "15", "25", "35", "45", "1F", "2F", "3F",
    "4F", "1A", "2A", "3A", "4A", "19", "29", "39", "1H", "2H", "3H", "4H",
)
SOURCE_RAIL_CENTER_X = -228.82500034274796
STS_GAUGE = 23.309999772012247
SEA_RAIL_V = 768.5
CRANE_GROUPS = (
    ("STS_01", "STS_02", "STS_03", "STS_12"),
    ("STS_08", "STS_09", "STS_10", "STS_11"),
    ("STS_04", "STS_05", "STS_06", "STS_07"),
    ("STS_13", "STS_14", "STS_15", "STS_16"),
)
ALONG_QUAY = {
    crane: berth + offset
    for group, berth in zip(CRANE_GROUPS, (-533, -185, 163, 511))
    for crane, offset in zip(group, (-52, -17, 17, 52))
}
PLACEMENT_OP = "xformOp:transform:waigaoqiaoPlacement"
SPAN_OP = "xformOp:transform:waigaoqiaoSpan"
SOURCE_RTG_GAUGE_M = 14.749611084214
SITE_RTG_GAUGE_M = STANDARD_GEAR.gauge
BRIDGE_EXTENSION_HALF_WIDTH_M = 3.4
GANTRY_CONTROL = "ANIM_CTRL_RTG_GANTRY_TRAVEL"
TROLLEY_CONTROL = "ANIM_CTRL_RTG_TROLLEY_TRAVEL"
HOIST_CONTROL = "ANIM_CTRL_RTG_HOIST_VERTICAL"
CAD_BRIDGE = "tn__RTG1_g6vki3yY3gZUlrl2ktO"
CAD_TROLLEY = "tn__1_x1fhf1ygBsup0"
SPAN_GROUPS = {"RTG_CAMERA_MARKERS_ROOT", "SMART_PORT_RTG_LED_MODELS", "SMART_PORT_RTG_LED_NIGHT_LIGHTS"}
YARD_ROOT = "/World/WaigaoqiaoGround/FittedBays"
WHEEL_TREAD_EPSILON = 0.0001
PLACEMENT_TOLERANCE = 0.002
FIXED_CLEARANCE_HEIGHT_M = 4.5
# Fixed mesh cross-sections measured from the wheel axes up to the clearance
# height, excluding the trolley, suspended hardware, and camera markers.
STANDARD_INWARD_ENVELOPE_M = 1.5933
CAD_INWARD_ENVELOPE_M = (CAD_GEAR.road_inward, CAD_GEAR.box_inward)
STANDARD_WORK_SIDE_OUTWARD_ENVELOPE_M = 1.496392
CAD_WORK_SIDE_OUTWARD_ENVELOPE_M = CAD_GEAR.road_outward


def enu(along, across, height):
    return Gf.Vec3d(cos(QUAY) * along - sin(QUAY) * across,
                    sin(QUAY) * along + cos(QUAY) * across, height)


@dataclass(frozen=True)
class Tread:
    center: Gf.Vec3d
    width: float


@dataclass(frozen=True)
class Yard:
    along: Gf.Vec3d
    across: Gf.Vec3d
    track_centers: tuple[Gf.Vec3d, ...]
    truck_center: Gf.Vec3d | None
    truck_width: float
    lane_edges: tuple[Gf.Vec3d, ...]
    first_number: Gf.Vec3d
    code_label: Gf.Vec3d
    clearance_height: float
    fixed_gear_envelope: float
    fixed_gear_margin: float
    row_centers: tuple[Gf.Vec3d, ...]
    container_width: float


@dataclass(frozen=True)
class Placement:
    prim: Usd.Prim
    identity: str
    area: str
    source: Gf.Vec3d
    target: Gf.Vec3d
    yaw: float
    treads: tuple[Tread, ...] = ()
    yard: Yard | None = None


def midpoint(points):
    return sum(points, Gf.Vec3d(0)) / len(points)


def read_yard(stage, area):
    path = f"{YARD_ROOT}/Yard_{area}"
    root = stage.GetPrimAtPath(path)
    grid = UsdGeom.Mesh.Get(stage, path + "/OddBays")
    points = grid.GetPointsAttr().Get()
    counts = grid.GetFaceVertexCountsAttr().Get()
    indices = grid.GetFaceVertexIndicesAttr().Get()
    first, last = (midpoint([Gf.Vec3d(points[i][0], points[i][1], FITTED_PAD_Z) for i in face])
                   for face in (indices[:counts[0]], indices[-counts[-1]:]))
    along = (last - first).GetNormalized()
    across = Gf.Vec3d(-along[1], along[0], 0)
    centers = tuple(Gf.Vec3d(point) for point in (root.GetAttribute("iecs:wheelTrackCenters").Get() or ()))
    truck_center = root.GetAttribute("iecs:truckLaneCenter").Get()
    truck_width = root.GetAttribute("iecs:truckLaneWidthM").Get() or 0.0
    grid_center = (first + last) / 2
    lane_limits = root.GetAttribute("iecs:truckLaneBoundsM").Get() or ()
    lane_edges = tuple(grid_center + across * value for value in lane_limits)
    numbers = root.GetChild("BayNumbers")
    first_number = Gf.Vec3d(numbers.GetAttribute("iecs:labelCenters").Get()[0])
    code_label = Gf.Vec3d(root.GetChild("YardCode").GetAttribute("iecs:labelCenters").Get()[0])
    clearance_height = root.GetAttribute("iecs:fixedGearEnvelopeHeightM").Get() or 0.0
    fixed_gear_envelope = root.GetAttribute("iecs:fixedGearEnvelopeM").Get() or 0.0
    fixed_gear_margin = root.GetAttribute("iecs:fixedGearLaneMarginM").Get() or 0.0
    row_centers = tuple(Gf.Vec3d(point) for point in (root.GetAttribute("iecs:stackRowCenters").Get() or ()))
    container_width = root.GetAttribute("iecs:stackContainerWidthM").Get() or 0.0
    if centers and len(centers) != 2:
        raise ValueError(f"{path} must provide exactly two RTG guide axes")
    if centers and abs(Gf.Dot(centers[1] - centers[0], along)) > PLACEMENT_TOLERANCE:
        raise ValueError(f"{path} has RTG guide anchors at different longitudinal stations")
    return Yard(along, across, centers, truck_center, truck_width, lane_edges, first_number, code_label,
                clearance_height, fixed_gear_envelope, fixed_gear_margin, row_centers, container_width)


def world_vertices(cache, prim):
    transform = cache.GetLocalToWorldTransform(prim)
    return [transform.Transform(Gf.Vec3d(point)) for point in UsdGeom.Mesh(prim).GetPointsAttr().Get()]


def tread_from_vertices(vertices):
    low, high = (Gf.Vec3d(*(op(axis) for axis in zip(*vertices))) for op in (min, max))
    return Tread(Gf.Vec3d((low[0] + high[0]) / 2, (low[1] + high[1]) / 2, low[2]), high[0] - low[0])


def wheel_contacts(prim, cache, cad):
    meshes = [part for part in Usd.PrimRange(prim, Usd.TraverseInstanceProxies())
              if part.IsA(UsdGeom.Mesh)]
    old_tires = [part for part in meshes if "black_tire_axis_X_rolls_Y" in part.GetName()]
    if len(old_tires) != 8:
        raise ValueError(f"Expected eight project wheel meshes under {prim.GetPath()}")
    if cad:
        # The four CAD ground-contact meshes each contain two treads fused into
        # a bogie mesh. Other meshes in each assembly sit above the tire floor.
        groups = [world_vertices(cache, part) for part in meshes
                  if part.GetParent().GetDisplayName().startswith("大车行走")]
        floor = min(point[2] for points in groups for point in points)
        pairs = []
        for points in groups:
            lowest = sorted((point for point in points if point[2] - floor <= WHEEL_TREAD_EPSILON),
                            key=lambda point: point[1])
            if not lowest:
                continue
            split = max(range(1, len(lowest)), key=lambda i: lowest[i][1] - lowest[i - 1][1])
            if lowest[split][1] - lowest[split - 1][1] < 0.5:
                raise ValueError(f"Could not distinguish the two CAD treads under {prim.GetPath()}")
            pairs.extend((lowest[:split], lowest[split:]))
    else:
        pairs = []
        for part in old_tires:
            points = world_vertices(cache, part)
            floor = min(point[2] for point in points)
            pairs.append([point for point in points if point[2] - floor <= WHEEL_TREAD_EPSILON])
    if len(pairs) != 8:
        raise ValueError(f"Expected eight tire contacts under {prim.GetPath()}, found {len(pairs)}")
    return tuple(tread_from_vertices(points) for points in pairs)


def span_offset(x, axis_center, extension):
    blend = (x - axis_center + BRIDGE_EXTENSION_HALF_WIDTH_M) / (2 * BRIDGE_EXTENSION_HALF_WIDTH_M)
    return extension * max(0.0, min(1.0, blend))


def extend_bridge_mesh(prim, cache, source, extension):
    mesh = UsdGeom.Mesh(prim)
    world_to_local = cache.GetLocalToWorldTransform(prim).GetInverse()
    vertices = world_vertices(cache, prim)
    points = Vt.Vec3fArray([
        Gf.Vec3f(world_to_local.Transform(vertex + Gf.Vec3d(span_offset(vertex[0], source[0], extension), 0, 0)))
        for vertex in vertices
    ])
    mesh.GetPointsAttr().Set(points)
    mesh.CreateExtentAttr().Set(UsdGeom.PointBased.ComputeExtent(points))
    if mesh.GetNormalsAttr().HasAuthoredValueOpinion():
        # The continuous profiles now have altered face angles. Let the
        # renderer obtain normals from the new points and original topology.
        mesh.GetNormalsAttr().Block()


def extend_fixed_part(prim, cache, bounds, source, extension, bridge=False):
    if UsdGeom.Imageable(prim).ComputeVisibility() == UsdGeom.Tokens.invisible:
        return
    extent = bounds.ComputeWorldBound(prim).ComputeAlignedRange()
    xf = UsdGeom.Xformable(prim)
    if not xf or prim.GetName() in SPAN_GROUPS:
        for child in prim.GetChildren():
            extend_fixed_part(child, cache, bounds, source, extension, bridge)
        return
    if extent.IsEmpty():
        center = cache.GetLocalToWorldTransform(prim).ExtractTranslation()[0]
    else:
        center = extent.GetMidpoint()[0]
        low, high = extent.GetMin(), extent.GetMax()
        across_bridge = (low[0] < source[0] - BRIDGE_EXTENSION_HALF_WIDTH_M
                         and high[0] > source[0] + BRIDGE_EXTENSION_HALF_WIDTH_M)
        if across_bridge and (bridge or low[2] - source[2] > FIXED_CLEARANCE_HEIGHT_M):
            if prim.IsA(UsdGeom.Mesh):
                extend_bridge_mesh(prim, cache, source, extension)
            else:
                if prim.IsInstance():
                    prim.SetInstanceable(False)
                for child in prim.GetChildren():
                    extend_fixed_part(child, cache, bounds, source, extension, bridge=True)
            return
    shift = span_offset(center, source[0], extension)
    if shift <= 0:
        return
    order = list(xf.GetXformOpOrderAttr().Get() or [])
    parent = Gf.Matrix4d(1) if xf.GetResetXformStack() else cache.GetParentToWorldTransform(prim)
    prim.CreateAttribute(SPAN_OP, Sdf.ValueTypeNames.Matrix4d, custom=False).Set(
        parent * translation(Gf.Vec3d(shift, 0, 0)) * parent.GetInverse())
    order.insert(int(bool(order and order[0] == "!resetXformStack!")), SPAN_OP)
    xf.GetXformOpOrderAttr().Set(Vt.TokenArray(order))


def author_rtg_span(stage, rtgs):
    cache = UsdGeom.XformCache()
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_, UsdGeom.Tokens.render])
    before = [wheel_contacts(prim, cache, number == 6) for number, prim in enumerate(rtgs, 1)]
    extension = SITE_RTG_GAUGE_M - SOURCE_RTG_GAUGE_M
    # Ordinary deployments reference the shared primary gantry. CAD06 already
    # uses its original 23.470 m assembly and receives only a rigid site pose.
    gantry = stage.GetPrimAtPath(GANTRY_PATH)
    source = midpoint([tread.center for tread in wheel_contacts(gantry, cache, False)])
    for part in gantry.GetChildren():
        if part.GetName() != TROLLEY_CONTROL:
            extend_fixed_part(part, cache, bounds, source, extension)

    after = UsdGeom.XformCache()
    for number, (prim, old) in enumerate(zip(rtgs, before), 1):
        current = wheel_contacts(prim, after, number == 6)
        center = midpoint([tread.center for tread in old])
        for previous, tread in zip(old, current):
            shift = extension if number != 6 and previous.center[0] > center[0] else 0.0
            expected = previous.center + Gf.Vec3d(shift, 0, 0)
            if ((tread.center - expected).GetLength() > PLACEMENT_TOLERANCE
                    or abs(tread.width - previous.width) > PLACEMENT_TOLERANCE):
                raise ValueError(f"{rtg_id(number)} did not preserve the rigid dimensions of its tire groups")
    return after


def rtg_placement(stage, prim, identity, area, cache, cad):
    yard = read_yard(stage, area)
    gear = CAD_GEAR if cad else STANDARD_GEAR
    if not yard.track_centers or yard.truck_center is None or yard.truck_width <= 0 or len(yard.lane_edges) != 2:
        raise ValueError(f"{identity} / {area} needs ground wheel guides and truck-lane metadata. "
                         "Rebuild the ground layer without --reuse-ground.")
    if (yard.clearance_height != FIXED_CLEARANCE_HEIGHT_M
            or yard.fixed_gear_envelope < max(gear.road_inward, gear.box_inward) or yard.fixed_gear_margin <= 0):
        raise ValueError(f"{identity} / {area} needs the current fixed-gear clearance metadata. "
                         "Rebuild the ground layer without --reuse-ground.")
    if any(abs(center[2] - FITTED_PAD_Z) > PLACEMENT_TOLERANCE for center in yard.track_centers):
        raise ValueError(f"{identity} / {area} guide anchors do not lie at the pavement elevation")
    if (len(yard.row_centers) != 6 or yard.container_width <= 0
            or abs((yard.track_centers[1] - yard.track_centers[0]).GetLength() - gear.gauge) > PLACEMENT_TOLERANCE):
        raise ValueError(f"{identity} / {area} needs six stack rows and {gear.gauge:g} m RTG guides. "
                         "Rebuild the ground layer without --reuse-ground.")
    treads = wheel_contacts(prim, cache, cad)
    wheel_axes = [tread.center[0] for tread in treads]
    if abs(max(wheel_axes) - min(wheel_axes) - gear.gauge) > PLACEMENT_TOLERANCE:
        raise ValueError(f"{identity} source model does not have its required {gear.gauge:g} m guide gauge")
    source = midpoint([tread.center for tread in treads])
    target = midpoint(yard.track_centers)
    # The source truck lane is on the negative-X side of the wheel midpoint.
    # Aim that side toward the mapped lane, independent of glyph orientation.
    truck_across = Gf.Dot(yard.truck_center - target, yard.across)
    yaw = atan2(yard.along[1], yard.along[0]) - pi / 2
    if truck_across < 0:
        yaw += pi
    return Placement(prim, identity, area, source, target, yaw, treads, yard)


def verify_wheel_placement(record, contacts):
    yard, tracks = record.yard, record.yard.track_centers

    def offset(point):
        return Gf.Dot(point - record.target, yard.across)

    shifts = [offset(contact) for contact in contacts]
    gauge = max(shifts) - min(shifts)
    if any(abs(point[2] - record.target[2]) > PLACEMENT_TOLERANCE for point in contacts):
        raise ValueError(f"{record.identity} has treads off the rendered pavement height")
    track_offsets = tuple(offset(track) for track in tracks)
    error = max(min(abs(shift - axis) for axis in track_offsets) for shift in shifts)
    if error > PLACEMENT_TOLERANCE:
        raise ValueError(f"{record.identity} → {record.area} tire/guide alignment error {error:.4f} m")
    lane = offset(yard.truck_center)
    half_width = max(tread.width for tread in record.treads) / 2
    lower, higher = sorted(offset(edge) for edge in yard.lane_edges)
    distances = (lower - min(track_offsets), max(track_offsets) - higher)
    if not lower < lane < higher or min(distances) - half_width < -PLACEMENT_TOLERANCE:
        raise ValueError(f"{record.identity} → {record.area} does not span the full truck lane")
    if lane > 0:
        distances = distances[::-1]
    inward = CAD_INWARD_ENVELOPE_M if record.identity == "RTG_06" else (STANDARD_INWARD_ENVELOPE_M,) * 2
    clearance = min(distance - gear for distance, gear in zip(distances, inward))
    if clearance < yard.fixed_gear_margin - PLACEMENT_TOLERANCE:
        raise ValueError(f"{record.identity} → {record.area} fixed-gear lane clearance {clearance:.3f} m "
                         f"is below the {yard.fixed_gear_margin:.3f} m margin to {yard.clearance_height:g} m height")
    toward_stack = -1 if lane > 0 else 1
    oriented_row_offsets = [offset(row) * toward_stack for row in yard.row_centers]
    if any(left >= right for left, right in zip(oriented_row_offsets, oriented_row_offsets[1:])):
        raise ValueError(f"{record.identity} → {record.area} stack rows are not ordered away from the truck lane")
    wheel_on_stack_side = max(track * toward_stack for track in track_offsets)
    row_clearance = wheel_on_stack_side - oriented_row_offsets[-1] - yard.container_width / 2 - inward[1]
    if row_clearance < yard.fixed_gear_margin - PLACEMENT_TOLERANCE:
        raise ValueError(f"{record.identity} → {record.area} sixth-row clearance {row_clearance:.3f} m "
                         f"is below the {yard.fixed_gear_margin:.3f} m margin for fixed gear")
    return gauge, error, clearance, row_clearance


def verify_trolley_projection(record, cache, stack_side):
    gantry = record.prim.GetChild(GANTRY_CONTROL)
    trolley = gantry.GetChild(TROLLEY_CONTROL)
    hoist = trolley.GetChild(HOIST_CONTROL)

    def transverse(point):
        return Gf.Dot(point - record.target, stack_side)

    def transverse_bounds(parts):
        coords = [transverse(point) for part in parts for mesh in Usd.PrimRange(part, Usd.TraverseInstanceProxies())
                  if mesh.IsA(UsdGeom.Mesh) for point in world_vertices(cache, mesh)]
        return min(coords), max(coords)

    if record.identity == "RTG_06":
        # The CAD portal and trolley frames have merged meshes. Project the
        # upper channel surfaces flanking the trolley and the full trolley
        # body. This does not infer individual CAD running wheel contacts.
        portal = gantry.GetChild("CadModel").GetChild(CAD_BRIDGE).GetChild("Mesh_3")
        channels = [transverse(point) for point in world_vertices(cache, portal)
                    if 20.5 < point[2] - record.target[2] < 21.8
                    and 2.5 < abs(Gf.Dot(point - record.target, record.yard.along)) < 3.85]
        rail_low, rail_high = min(channels), max(channels)
        running = trolley.GetChild("CadModel").GetChild(CAD_TROLLEY).GetChild("Mesh_13")
        running_low, running_high = transverse_bounds([running])
        spreader = transverse_bounds([hoist.GetChild("CadModel")])
        basis = "cad_portal_projection"
    else:
        near, far = [transverse_bounds([gantry.GetChild(f"RTG_TOP_REDRAW_silver_round_rail_head_{side}")])
                     for side in ("near", "far")]
        rail_low, rail_high = max(near[0], far[0]), min(near[1], far[1])
        running_low, running_high = transverse_bounds(
            [part for part in trolley.GetChildren() if "black_flanged_trolley_wheel" in part.GetName()])
        spreader = transverse_bounds([part for part in Usd.PrimRange(hoist) if "red_corner_lock_foot" in part.GetName()])
        basis = "trolley_running_rail_projection"

    pickup_center = sum(spreader) / 2
    min_pickup = rail_low - (running_low - pickup_center)
    max_pickup = rail_high - (running_high - pickup_center)
    rows = [transverse(row) for row in record.yard.row_centers]
    margin = min(rows[0] - min_pickup, max_pickup - rows[-1])
    if margin < 0:
        raise ValueError(f"{record.identity} → {record.area} six row centers exceed its static transverse "
                         f"trolley projection by {-margin:.3f} m")
    return rows, margin, basis


def translation(vector):
    return Gf.Matrix4d(1).SetTranslate(vector)


def set_placement(prim, source, target, yaw, parent, order):
    xf = UsdGeom.Xformable(prim)
    rotation = Gf.Matrix4d(1).SetRotate(Gf.Rotation(Gf.Vec3d(0, 0, 1), yaw * 180 / pi))
    delta = translation(-source) * rotation * translation(target)
    prim.CreateAttribute(PLACEMENT_OP, Sdf.ValueTypeNames.Matrix4d, custom=False).Set(
        parent * delta * parent.GetInverse()
    )
    index = int(bool(order and order[0] == "!resetXformStack!"))
    order.insert(index, PLACEMENT_OP)
    xf.GetXformOpOrderAttr().Set(Vt.TokenArray(order))


def hide_demo(stage, rtgs, cranes):
    world = stage.GetPrimAtPath("/World")
    live_groups = {"Environment", "PortAndRTG", "STSControls", "ImportedCranes", "WaigaoqiaoGround"}
    for prim in world.GetChildren():
        # The demo inventory and vehicle labels are untyped grouping prims.
        if prim.GetName() in {"PortDemoYards", "ParkedTruckNumbers"} or (
            prim.GetName() not in live_groups and prim.IsA(UsdGeom.Xform)
        ):
            prim.SetActive(False)

    by_parent = defaultdict(set)
    prototypes = set()
    for prim in (*rtgs, *cranes):
        by_parent[prim.GetParent().GetPath()].add(prim.GetPath())
        prototypes.update(spec.path for spec in prim.GetPrimStack() if spec.path != prim.GetPath())
    for path, allowed in by_parent.items():
        for prim in stage.GetPrimAtPath(path).GetChildren():
            if prim.GetPath() in allowed or prim.IsA(UsdShade.Material) or prim.IsA(UsdGeom.Scope):
                continue
            if prim.GetPath() in prototypes and prim.IsA(UsdGeom.Imageable):
                UsdGeom.Imageable(prim).CreateVisibilityAttr().Set(UsdGeom.Tokens.invisible)
                # A composition prototype can inherit the primary RTG's device
                # ID through an internal reference, though it is never a device.
                if device_id := prim.GetAttribute("smartPort:deviceId"):
                    device_id.Block()
                continue
            if prim.IsA(UsdGeom.Imageable):
                prim.SetActive(False)


def hide_legacy_wheel_rims(stage):
    # The replaced yellow rims sit on the old wheel axes and intersect the
    # ground when the real black treads are seated. The current blue rims, hubs
    # and drive components remain attached to their existing wheel controls.
    for part in stage.GetPrimAtPath(GANTRY_PATH).GetChildren():
        if part.GetName().startswith("yellow_rim__5_8__2_6__0_"):
            UsdGeom.Imageable(part).MakeInvisible()


def author_camera(stage, name, position, target, focal_length=32):
    camera = UsdGeom.Camera.Define(stage, "/World/WaigaoqiaoViews/" + name)
    device = Gf.Matrix4d(1).SetLookAt(position, target, Gf.Vec3d(0, 0, 1)).GetInverse()
    UsdGeom.Xformable(camera).MakeMatrixXform().Set(device)
    camera.CreateClippingRangeAttr(Gf.Vec2f(0.1, 12000))
    camera.CreateFocalLengthAttr(focal_length)
    prim = camera.GetPrim()
    prim.CreateAttribute("smartport:navigationCenter", Sdf.ValueTypeNames.Vector3d).Set(target)
    prim.CreateAttribute("omni:kit:centerOfInterest", Sdf.ValueTypeNames.Vector3d).Set(target)


def yard_view(target, yard):
    road_side = yard.across if Gf.Dot(yard.truck_center - target, yard.across) > 0 else -yard.across
    eye = target + road_side * 49 - yard.along * 42 + Gf.Vec3d(0, 0, 32)
    focus = target + yard.along * 5 + Gf.Vec3d(0, 0, 2)
    return eye, focus


def bay_number_view(yard):
    road_offset = Gf.Dot(yard.truck_center - yard.first_number, yard.across)
    road_side = yard.across if road_offset > 0 else -yard.across
    # Frame across both the numbered strip and the road, with room for the
    # container area inboard and the outboard marked wheel assembly.
    focus = (yard.first_number + yard.code_label) / 2 + yard.along * 12
    eye = focus + road_side * 18 - yard.along * 1.5 + Gf.Vec3d(0, 0, 43)
    return eye, focus


def author_project_rails(stage):
    rails = UsdGeom.BasisCurves.Define(stage, "/World/WaigaoqiaoProjectRails")
    rails.CreateTypeAttr(UsdGeom.Tokens.linear)
    rails.CreateCurveVertexCountsAttr([2, 2])
    rails.CreatePointsAttr([tuple(enu(along, across, 0.103))
                            for across in (SEA_RAIL_V, SEA_RAIL_V - STS_GAUGE)
                            for along in (-720, 697)])
    rails.CreateWidthsAttr([0.31])
    rails.SetWidthsInterpolation(UsdGeom.Tokens.constant)
    rails.CreateDisplayColorAttr([(0.24, 0.24, 0.22)])
    rails.GetPrim().CreateAttribute("smartPort:trackGaugeM", Sdf.ValueTypeNames.Double).Set(STS_GAUGE)


def author_retrofit(stage):
    rtgs = [stage.GetPrimAtPath(rtg_path(number)) for number in range(1, len(RIG_YARDS) + 1)]
    cranes = [crane_prim(stage, identity) for identity in FULL_CRANES]
    if not all((*rtgs, *cranes)):
        raise ValueError("The original Kit port stage must contain all 24 RTGs and 16 STSs")
    for prim in rtgs:
        UsdGeom.Imageable(prim).CreateVisibilityAttr().Set(UsdGeom.Tokens.inherited)
    hide_legacy_wheel_rims(stage)
    cache = author_rtg_span(stage, rtgs)
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_, UsdGeom.Tokens.render])

    rtg_records = [rtg_placement(stage, prim, rtg_id(number), area, cache, cad=number == 6)
                   for number, (prim, area) in enumerate(zip(rtgs, RIG_YARDS), 1)]
    records = list(rtg_records)

    for identity, prim in zip(FULL_CRANES, cranes):
        extent = bounds.ComputeWorldBound(prim).ComputeAlignedRange()
        origin = cache.GetLocalToWorldTransform(prim).ExtractTranslation()
        source = Gf.Vec3d(SOURCE_RAIL_CENTER_X, origin[1], extent.GetMin()[2])
        target = enu(ALONG_QUAY[identity], SEA_RAIL_V - STS_GAUGE / 2, 0.105)
        records.append(Placement(prim, identity, "Project main quay rail", source, target, QUAY - pi / 2))

    # Capture authored ops before writing to any reference source such as STS_01.
    original = {}
    for record in records:
        prim = record.prim
        xf = UsdGeom.Xformable(prim)
        order = list(xf.GetXformOpOrderAttr().Get() or [])
        parent = Gf.Matrix4d(1) if xf.GetResetXformStack() else cache.GetParentToWorldTransform(prim)
        original[prim.GetPath()] = (parent, order, cache.GetLocalToWorldTransform(prim).GetInverse())

    for record in records:
        prim = record.prim
        parent, order, _ = original[prim.GetPath()]
        set_placement(prim, record.source, record.target, record.yaw, parent, order)
        for field, value in (("deviceId", record.identity), ("siteArea", record.area), ("sitePlacement", "simulated")):
            prim.CreateAttribute(f"smartPort:{field}", Sdf.ValueTypeNames.String).Set(value)
        prim.CreateAttribute("smartPort:siteAnchor", Sdf.ValueTypeNames.Double3).Set(record.target)

    hide_demo(stage, rtgs, cranes)
    placed = UsdGeom.XformCache(Usd.TimeCode.Default())
    for record in records:
        prim = record.prim
        to_world = original[prim.GetPath()][2] * placed.GetLocalToWorldTransform(prim)
        found = to_world.Transform(record.source)
        if (found - record.target).GetLength() > 0.001:
            raise ValueError(f"{record.identity} anchor landed at {found}, expected {record.target}")
        if not prim.IsActive() or UsdGeom.Imageable(prim).ComputeVisibility() != UsdGeom.Tokens.inherited:
            raise ValueError(f"Expected visible device {record.identity} at {prim.GetPath()}")
        if record.yard is not None:
            contacts = [to_world.Transform(tread.center) for tread in record.treads]
            gauge, error, clearance, row_clearance = verify_wheel_placement(record, contacts)
            truck_side = to_world.TransformDir(Gf.Vec3d(-1, 0, 0)).GetNormalized()
            lane = record.yard.truck_center - record.target
            if Gf.Dot(truck_side, lane) <= 0:
                raise ValueError(f"{record.identity} does not face its mapped truck lane")
            row_offsets, row_travel_margin, projection_basis = verify_trolley_projection(record, placed, -truck_side)
            prim.CreateAttribute("smartPort:wheelContacts", Sdf.ValueTypeNames.Point3dArray).Set(Vt.Vec3dArray(contacts))
            prim.CreateAttribute("smartPort:truckSideEastNorth", Sdf.ValueTypeNames.Double2).Set(
                Gf.Vec2d(truck_side[0], truck_side[1]))
            prim.CreateAttribute("smartPort:wheelTreadWidthM", Sdf.ValueTypeNames.Double).Set(
                max(tread.width for tread in record.treads))
            prim.CreateAttribute("smartPort:wheelGaugeM", Sdf.ValueTypeNames.Double).Set(gauge)
            prim.CreateAttribute("smartPort:wheelPlacement", Sdf.ValueTypeNames.Token).Set("painted_guides")
            prim.CreateAttribute("smartPort:wheelGuideErrorM", Sdf.ValueTypeNames.Double).Set(error)
            prim.CreateAttribute("smartPort:fixedGearLaneClearanceM", Sdf.ValueTypeNames.Double).Set(clearance)
            prim.CreateAttribute("smartPort:fixedGearSixthRowClearanceM", Sdf.ValueTypeNames.Double).Set(row_clearance)
            prim.CreateAttribute("smartPort:staticStackRowOffsetsM", Sdf.ValueTypeNames.DoubleArray).Set(row_offsets)
            prim.CreateAttribute("smartPort:staticStackRowTrolleyMarginM", Sdf.ValueTypeNames.Double).Set(row_travel_margin)
            prim.CreateAttribute("smartPort:staticStackRowTrolleyBasis", Sdf.ValueTypeNames.Token).Set(projection_basis)
            prim.CreateAttribute("smartPort:fixedGearEnvelopeHeightM", Sdf.ValueTypeNames.Double).Set(
                record.yard.clearance_height)
            prim.CreateAttribute("smartPort:workSideOutwardEnvelopeM", Sdf.ValueTypeNames.Double).Set(
                CAD_WORK_SIDE_OUTWARD_ENVELOPE_M if record.identity == "RTG_06" else STANDARD_WORK_SIDE_OUTWARD_ENVELOPE_M)

    author_project_rails(stage)
    author_camera(stage, "Overview", enu(-460, -1070, 1350), enu(-85, -10, 0))
    author_camera(stage, "Quay", enu(-480, 460, 190), enu(-130, 758, 25))
    one_c = next(record for record in rtg_records if record.area == "1C")
    eye, focus = yard_view(one_c.target, one_c.yard)
    author_camera(stage, "Yard1C", eye, focus, focal_length=23)
    eye, focus = bay_number_view(one_c.yard)
    author_camera(stage, "Yard1CBayNumbers", eye, focus, focal_length=22)
    yard_28, yard_29 = read_yard(stage, "28"), read_yard(stage, "29")
    pair_focus = (yard_28.first_number + yard_29.first_number) / 2 + yard_29.along * 15
    pair_eye = pair_focus - yard_29.across * 24 - yard_29.along * 3 + Gf.Vec3d(0, 0, 77)
    author_camera(stage, "Yard2829", pair_eye, pair_focus, focal_length=26)
    world = stage.GetDefaultPrim()
    world.CreateAttribute("smartPort:site", Sdf.ValueTypeNames.Token).Set("waigaoqiao_phase4")
    world.CreateAttribute("smartPort:operatingLayout", Sdf.ValueTypeNames.Token).Set("site_visual")
    world.CreateAttribute("smartPort:rtgPlacementBasis", Sdf.ValueTypeNames.String).Set(
        "Ordinary RTGs use 18.35 m wheel guides. RTG_06 uses its original 23.470 m CAD assembly and rigid placement. "
        "The modeled 4.5 m fixed gear envelopes clear the mapped truck lanes and six container rows.")
    world.CreateAttribute("smartPort:wgs84Origin", Sdf.ValueTypeNames.Double2).Set(Gf.Vec2d(*ORIGIN))
    return eye, focus


def build(ground_path, stage_path):
    root = Sdf.Layer.CreateAnonymous("smart_port_waigaoqiao.usda")
    retrofit = Sdf.Layer.CreateAnonymous("waigaoqiao_equipment.usda")
    layers = (ground_path, LEGACY_STAGE)
    root.subLayerPaths = [retrofit.identifier, *(path.as_posix() for path in layers)]
    stage = Usd.Stage.Open(root)
    stage.SetDefaultPrim(stage.GetPrimAtPath("/World"))
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    legacy = Sdf.Layer.FindOrOpen(LEGACY_STAGE.as_posix())
    stage.SetStartTimeCode(legacy.startTimeCode)
    stage.SetEndTimeCode(legacy.endTimeCode)
    stage.SetTimeCodesPerSecond(legacy.timeCodesPerSecond)
    with Usd.EditContext(stage, retrofit):
        eye, focus = author_retrofit(stage)
    root.customLayerData = {
        "cameraSettings": {"boundCamera": "/World/WaigaoqiaoViews/Yard1CBayNumbers", "Perspective": {
            "position": eye, "target": focus,
        }},
        "smartPort": {"layout": "waigaoqiao_phase4", "dispatchCalibrated": False},
    }
    del stage

    equipment_path = stage_path.with_name("waigaoqiao_equipment.usda")
    if not retrofit.Export(str(equipment_path)):
        raise OSError(f"Could not write {equipment_path}")
    root.subLayerPaths = [f"./{path.name}" for path in (FACILITIES_LAYER, equipment_path, *layers)]
    if not root.Export(str(stage_path)):
        raise OSError(f"Could not write {stage_path}")
    return stage_path


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--ground", type=Path, default=SCENES / "waigaoqiao_ground.usdc")
    parser.add_argument("--reuse-ground", action="store_true")
    args = parser.parse_args()
    ground = args.ground.resolve()
    if ground.parent != SCENES:
        parser.error(f"The ground layer must be under {SCENES}")
    if not args.reuse_ground:
        from build_waigaoqiao_ground import build as build_ground
        print(f"Waigaoqiao GIS: {build_ground(ground)}", flush=True)
    if not ground.is_file():
        parser.error(f"Missing Kit ground layer: {ground}")
    print(build(ground, SCENES / "smart_port_waigaoqiao.usda"), flush=True)


if __name__ == "__main__":
    main()
