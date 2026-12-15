"""Populate the surveyed parking parcel south of 4J with trucks and AIVs."""

from dataclasses import dataclass
from math import cos, degrees, pi, radians, sin, tan
from os.path import relpath
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

from build_waigaoqiao_ground import PROJECT_ROOT, QUAY_ANGLE, ROAD_Z, east_north, rgb
from waigaoqiao_pavement_font import lettering


LAYER_NAME = "Waigaoqiao_Parking.usdc"
PARKING_PATH = "/World/SoutheastParking"
PARKING_ID = "southeast-parking"
PARKING_BOUNDS = (-70., -54., 78., 54.)
# Preserve the authored USD prim paths used by driving collision geometry.
FLEET_LABELS = {"Truck": "内集卡", "AGV": "AIV"}
PARKING_MARKINGS = ("TruckMarkings", "AGVMarkings", "CirculationMarkings")
# The 4J road edges run 3.6 degrees clockwise from the quay axes. Local
# distances are measured from the parcel center in these road-aligned axes.
ANGLE = radians(-3.6)
ORIGIN = east_north((505., -343.))
HEADING = QUAY_ANGLE + ANGLE
MARK_Z = ROAD_Z + .008
ASSETS = PROJECT_ROOT / "omniverse/assets/resource"
STALL_ANGLE = radians(60.)
STALL_PITCH = 4.2
STALL_COUNT = 26
STALL_START = -54.6


@dataclass(frozen=True)
class ParkingRow:
    group: str
    bottom: float
    top: float
    faces_south: bool
    occupied: tuple


ROWS = (
    ParkingRow("Truck", 32., 50., True, tuple(range(0, 24, 2))),
    ParkingRow("Truck", -3., 15., False, ()),
    ParkingRow("AGV", -22., -7., True, (8, 15)),
    ParkingRow("AGV", -49., -34., False, (7, 18)),
)


def extra_truck_stalls(count):
    """Same painted stalls, in dispatch order, for startup and return routes."""
    for row in ROWS:
        if row.group != 'Truck' or count <= 0:
            continue
        free = [i for i in range(STALL_COUNT) if i not in row.occupied]
        needed = min(count, len(free))
        for n in range(needed):
            index = free[n * len(free) // needed]
            yield (STALL_START + (index + .5) * STALL_PITCH, (row.bottom + row.top) / 2,
                   -STALL_ANGLE if row.faces_south else pi - STALL_ANGLE)
        count -= needed


def world_point(x, y):
    return Gf.Vec2d(ORIGIN[0] + x * cos(HEADING) - y * sin(HEADING),
                    ORIGIN[1] + x * sin(HEADING) + y * cos(HEADING))


def quad(x0, y0, x1, y1, z):
    return [(x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z)]


def mesh(stage, path, faces, color):
    surface = UsdGeom.Mesh.Define(stage, path)
    points = [Gf.Vec3f(*point) for face in faces for point in face]
    surface.CreatePointsAttr(points)
    surface.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(points))
    surface.CreateFaceVertexCountsAttr([len(face) for face in faces])
    surface.CreateFaceVertexIndicesAttr(list(range(len(points))))
    surface.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
    surface.CreateDoubleSidedAttr(True)
    surface.CreateDisplayColorAttr([rgb(color)])
    UsdShade.MaterialBindingAPI.Apply(surface.GetPrim()).Bind(paint(stage, f"{path}/Paint", color))
    return surface.GetPrim()


def paint(stage, path, color):
    material = UsdShade.Material.Define(stage, path)
    shader = UsdShade.Shader.Define(stage, f"{path}/PreviewSurface")
    shader.CreateIdAttr("UsdPreviewSurface")
    shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(rgb(color))
    shader.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(.84)
    material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")
    return material


def text_faces(text, height, to_position):
    return [[to_position(x, y) for x, y in face] for face in lettering(text, height)]


def vehicle_frames():
    """Measure the geometry after mapping the asset axes to a -Y forward frame."""
    truck_scale = Gf.Vec3d(1.94, 15.2 / 5.2975, 2.4)
    truck_basis = Gf.Matrix4d(1).SetScale(truck_scale)
    # Normalize the Y-up AGV to a 13.7 m overall length and 3.06 m width.
    scale = .00685
    agv_basis = Gf.Matrix4d(0, -scale, 0, 0, 0, 0, scale, 0, -scale, 0, 0, 0, 0, 0, 0, 1)
    frames = {}
    for group, filename, basis in (
        ("Truck", "truck/RTG_Model_Lane_Truck.usdc", truck_basis),
        ("AGV", "agv/AGV.usdz", agv_basis),
    ):
        source = ASSETS / filename
        asset_stage = Usd.Stage.Open(str(source))
        prim = asset_stage.GetDefaultPrim()
        cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
        bbox = cache.ComputeWorldBound(prim)
        bbox.Transform(basis)
        extent = bbox.ComputeAlignedRange()
        center = extent.GetMidpoint()
        offset = Gf.Vec3d(-center[0], -center[1], -extent.GetMin()[2])
        bindings = [part.GetPath().MakeRelativePath(prim.GetPath()) for part in asset_stage.Traverse()
                    if part.HasRelationship("material:binding") and not part.HasAPI(UsdShade.MaterialBindingAPI)]
        panels = [part.GetPath().MakeRelativePath(prim.GetPath()) for part in asset_stage.Traverse()
                  if group == "AGV" and part.IsA(UsdGeom.Mesh) and part.GetName().startswith("Body_")]
        frames[group] = (source, prim.GetPath(), basis * Gf.Matrix4d(1).SetTranslate(offset),
                         extent.GetSize(), bindings, panels)
    return frames


def vehicle_numbers(group, number):
    """Stencil coordinates measured on the original meshes, before scaling."""
    if group == "Truck":
        faces = text_faces(number, .24, lambda u, v: (-u, -2.65 - v, 1.0615))
        for side in (-1, 1):
            faces.extend(text_faces(number, .11, lambda u, v: (side * .5015, -2.66 + side * u, .52 + v)))
        return faces
    # The AGV's nose is +X and its upper surface is Y-up.
    faces = text_faces(number, 36., lambda u, v: (-849. + v, 243.2, u))
    for side in (-1, 1):
        faces.extend(text_faces(number, 68., lambda u, v: (side * u, 243. + v, side * 222.)))
    return faces


def build(output):
    output = Path(output)
    stage = Usd.Stage.CreateInMemory()
    stage.SetDefaultPrim(UsdGeom.Xform.Define(stage, "/World").GetPrim())
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    lot = UsdGeom.Xform.Define(stage, PARKING_PATH)
    lot.AddTranslateOp().Set(Gf.Vec3d(*ORIGIN, 0))
    lot.AddRotateZOp().Set(degrees(HEADING))
    root = lot.GetPrim()
    root.SetDisplayName("内集卡与 AIV 停车场")
    x0, y0, x1, y1 = PARKING_BOUNDS
    corners = [world_point(x, y) for x, y, _ in quad(x0, y0, x1, y1, 0)]
    root.CreateAttribute("parking:cornersENU", Sdf.ValueTypeNames.Double2Array, custom=True).Set(corners)
    pavement = mesh(stage, root.GetPath().AppendChild("Pavement"), [
        quad(x0, y0, x1, y1, ROAD_Z),
        quad(x0 - 2.5, 18, x0, 29, ROAD_Z),
        quad(x1, -33, x1 + 3., -23, ROAD_Z),
    ], "565D60")
    pavement.CreateAttribute("userProperties:site_role", Sdf.ValueTypeNames.String, custom=True).Set("Parking")
    frames = vehicle_frames()
    counts = dict.fromkeys(FLEET_LABELS, 0)
    paints = {group: [] for group in counts}
    decals = {group: [] for group in counts}
    vehicle_roots = {}
    for group, label in FLEET_LABELS.items():
        fleet = UsdGeom.Scope.Define(stage, f"{PARKING_PATH}/{group}Fleet")
        fleet.GetPrim().SetDisplayName(f"{label}车队")
        vehicle_roots[group] = fleet.GetPath()
    prototypes = stage.CreateClassPrim("/ParkingVehicleAssets")
    for group, (path, source_prim, _, _, bindings, panels) in frames.items():
        model_path = prototypes.GetPath().AppendChild(group)
        model = stage.DefinePrim(model_path, "Xform")
        model.GetReferences().AddReference(path.as_posix(), source_prim)
        if group == "Truck":
            stage.OverridePrim(model_path.AppendChild("env_light")).SetActive(False)
        for relative_path in bindings:
            UsdShade.MaterialBindingAPI.Apply(stage.OverridePrim(model_path.AppendPath(relative_path)))
        if panels:
            teal = paint(stage, f"{model_path}/BodyPaint", "287C87")
            for part in panels:
                panel = stage.OverridePrim(model_path.AppendPath(part))
                UsdShade.MaterialBindingAPI.Apply(panel).Bind(teal)

    for row in ROWS:
        _, _, frame, size, _, _ = frames[row.group]
        depth = row.top - row.bottom
        width = STALL_PITCH * sin(STALL_ANGLE)
        length_across = size[1] * sin(STALL_ANGLE) + size[0] * cos(STALL_ANGLE)
        if size[0] > width - .45 or length_across > depth - 1.:
            raise ValueError(f"{row.group} asset {size} does not fit its parking row")
        stripe = paints[row.group]
        y = (row.bottom + row.top) / 2

        def stripe_x(edge, across):
            return edge + (y - across) / tan(STALL_ANGLE)

        half_stripe = .055 / sin(STALL_ANGLE)
        for index in range(STALL_COUNT + 1):
            edge = STALL_START + index * STALL_PITCH
            start, finish = stripe_x(edge, row.bottom), stripe_x(edge, row.top)
            stripe.append([(start - half_stripe, row.bottom, MARK_Z),
                           (start + half_stripe, row.bottom, MARK_Z),
                           (finish + half_stripe, row.top, MARK_Z),
                           (finish - half_stripe, row.top, MARK_Z)])
        rear = row.top if row.faces_south else row.bottom
        stripe.append(quad(stripe_x(STALL_START, rear), rear - .055,
                           stripe_x(STALL_START + STALL_COUNT * STALL_PITCH, rear), rear + .055, MARK_Z))
        # Both vehicle assets have -Y forward after applying their frame basis.
        rotation_degrees = 90. - degrees(STALL_ANGLE) + (0. if row.faces_south else 180.)
        rotation = Gf.Matrix4d(1).SetRotate(Gf.Rotation(Gf.Vec3d.ZAxis(), rotation_degrees))
        for index in row.occupied:
            counts[row.group] += 1
            slot = counts[row.group]
            is_truck = row.group == "Truck"
            prim_name = f"T{slot:03d}" if is_truck else f"AGV{slot:03d}"
            number = prim_name if is_truck else f"AIV{slot:03d}"
            device_id = f"WQ-ITT-{slot:02d}" if is_truck else number
            vehicle_type = "internal_truck" if is_truck else "aiv"
            x = STALL_START + (index + .5) * STALL_PITCH
            vehicle = UsdGeom.Xform.Define(stage, vehicle_roots[row.group].AppendChild(prim_name))
            vehicle.AddTranslateOp().Set(Gf.Vec3d(x, y, ROAD_Z))
            vehicle.AddRotateZOp().Set(rotation_degrees)
            prim = vehicle.GetPrim()
            prim.SetDisplayName(number)
            prim.CreateAttribute("vehicle:number", Sdf.ValueTypeNames.String, custom=True).Set(number)
            prim.CreateAttribute("vehicle:type", Sdf.ValueTypeNames.String, custom=True).Set(vehicle_type)
            prim.CreateAttribute("smartPort:deviceId", Sdf.ValueTypeNames.String, custom=True).Set(device_id)
            prim.CreateAttribute("parking:vehicleSize", Sdf.ValueTypeNames.Double2, custom=True).Set(
                Gf.Vec2d(size[0], size[1]))
            body = UsdGeom.Xform.Define(stage, vehicle.GetPath().AppendChild("Body"))
            body.AddTransformOp().Set(frame)
            body.GetPrim().GetReferences().AddInternalReference(prototypes.GetPath().AppendChild(row.group))
            body.GetPrim().SetInstanceable(True)
            transform = frame * rotation * Gf.Matrix4d(1).SetTranslate(Gf.Vec3d(x, y, ROAD_Z))
            decals[row.group].extend([transform.Transform(Gf.Vec3d(*p)) for p in face]
                                     for face in vehicle_numbers(row.group, number))
            label_y = row.bottom + .38 if row.faces_south else row.top - .85
            stripe.extend(text_faces(number, .47, lambda u, v: (stripe_x(x, label_y) + u, label_y + v, MARK_Z)))

    for group, label in FLEET_LABELS.items():
        striping = mesh(stage, f"{PARKING_PATH}/{group}Markings", paints[group], "EEEDE4")
        striping.SetDisplayName(f"{label}停车标线")
        numbers = mesh(stage, f"{PARKING_PATH}/{group}NumberPaint", decals[group], "17252C" if group == "Truck" else "F1F3E5")
        numbers.SetDisplayName(f"{label}车身编号")
        root.CreateAttribute(f"parking:{group.lower()}Count", Sdf.ValueTypeNames.Int, custom=True).Set(counts[group])
    traffic = []
    for y, direction in ((23.5, 1), (-28., -1)):
        for x in (-45, -21, 4, 29, 53):
            traffic.append([(x + direction * a, y + b, MARK_Z) for a, b in
                            ((-1.9, -.16), (.65, -.16), (.65, -.68), (2., 0),
                             (.65, .68), (.65, .16), (-1.9, .16))])
    traffic.extend(text_faces("TRUCK", 2.2, lambda u, v: (4 + u, 54 - 1.6 + v, MARK_Z)))
    traffic.extend(text_faces("AIV", 2.2, lambda u, v: (4 + u, -54 + 2.5 + v, MARK_Z)))
    mesh(stage, f"{PARKING_PATH}/CirculationMarkings", traffic, "DDDCCF")

    portable = Sdf.Layer.CreateAnonymous(output.name)
    portable.TransferContent(stage.GetRootLayer())
    for group, (path, source_prim, _, _, _, _) in frames.items():
        prim = prototypes.GetPath().AppendChild(group)
        portable.GetPrimAtPath(prim).referenceList.prependedItems = [
            Sdf.Reference(Path(relpath(path, output.parent)).as_posix(), source_prim)]
    if not portable.Export(str(output)):
        raise OSError(output)
    return counts


if __name__ == "__main__":
    print(build(PROJECT_ROOT / "outputs/waigaoqiao_blender" / LAYER_NAME))
