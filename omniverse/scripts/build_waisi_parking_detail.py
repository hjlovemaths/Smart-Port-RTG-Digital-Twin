"""Rebuild the 4J vehicle compound without changing its measured driving surfaces or fleet IDs."""

from math import cos, degrees, pi, sin, tan
from random import Random

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

from build_waigaoqiao_ground import rgb
from build_waigaoqiao_parking import (
    HEADING,
    ORIGIN,
    PARKING_PATH,
    ROAD_Z,
    ROWS,
    STALL_ANGLE,
    STALL_COUNT,
    STALL_PITCH,
    STALL_START,
    paint,
    quad,
    text_faces,
    vehicle_numbers,
)
from build_waisi_quay_detail import BASE, SCENES, Parts, create_looks

ROOT = "/World/WaisiParking"
OUTPUT = SCENES / "waisi_parking_detail.usdc"
PAINT_Z = ROAD_Z + 0.009
LOOKS = {
    "Curb": ("ABADA4", 0.82, 0.0),
    "Soil": ("645A47", 0.89, 0.0),
    "Leaves": ("55683D", 0.94, 0.0),
    "Laurel": ("465C3D", 0.94, 0.0),
    "Hedge": ("627645", 0.95, 0.0),
    "Graphite": ("343C3F", 0.69, 0.18),
    "Zinc": ("879396", 0.48, 0.53),
    "Reflector": ("D8A44B", 0.67, 0.08),
    "Iron": ("505755", 0.64, 0.45),
    "Metal": ("B8BEBA", 0.43, 0.58),
    "Ivory": ("DEDCD1", 0.62, 0.12),
    "Blue": ("315A7C", 0.48, 0.11),
    "Enamel": ("E6E6DC", 0.38, 0.12),
    "Glass": ("294150", 0.19, 0.25),
    "Roof": ("456E7E", 0.56, 0.2),
    "Orange": ("BE5D26", 0.54, 0.15),
    "Black": ("202426", 0.82, 0.0),
    "Tire": ("28292A", 0.86, 0.0),
    "Rim": ("959EA0", 0.4, 0.61),
    "Lamp": ("F5E8CA", 0.31, 0.27),
    "Stop": ("AD3525", 0.4, 0.14),
    "Teal": ("358780", 0.45, 0.13),
}


def bind(stage, prim, material):
    UsdShade.MaterialBindingAPI.Apply(prim).Bind(UsdShade.Material.Get(stage, material))


def patch(stage, path, faces, color):
    """Reuse the original parking markings' prim paths for the device-map exporter."""
    surface = UsdGeom.Mesh.Define(stage, path)
    points = [Gf.Vec3f(*point) for face in faces for point in face]
    surface.CreatePointsAttr(points)
    surface.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(surface.GetPointsAttr().Get()))
    surface.CreateFaceVertexCountsAttr([len(face) for face in faces])
    surface.CreateFaceVertexIndicesAttr(list(range(len(points))))
    surface.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
    surface.CreateDoubleSidedAttr(True)
    surface.CreateDisplayColorAttr([rgb(LOOKS[color][0])])
    bind(stage, surface.GetPrim(), ROOT + "/Looks/" + color)
    return surface


def pavement(stage, name, surface, tile, color_file, normal_file, grain_scale):
    """Apply local metre-based UVs to the horizontal parking faces."""
    types = Sdf.ValueTypeNames
    path = ROOT + "/Looks/" + name
    mat = paint(stage, path, "969891")
    shader = UsdShade.Shader.Get(stage, path + "/PreviewSurface")
    reader = UsdShade.Shader.Define(stage, path + "/UV")
    reader.CreateIdAttr("UsdPrimvarReader_float2")
    reader.CreateInput("varname", types.String).Set("st")
    uv = reader.CreateOutput("result", types.Float2)
    fine = UsdShade.Shader.Define(stage, path + "/Fine")
    fine.CreateIdAttr("UsdTransform2d")
    fine.CreateInput("in", types.Float2).ConnectToSource(uv)
    fine.CreateInput("scale", types.Float2).Set(Gf.Vec2f(grain_scale))
    for field, file in (("diffuseColor", color_file), ("normal", normal_file)):
        texture = UsdShade.Shader.Define(stage, path + "/" + field)
        texture.CreateIdAttr("UsdUVTexture")
        texture.CreateInput("file", types.Asset).Set(Sdf.AssetPath(file))
        for axis in ("S", "T"):
            texture.CreateInput("wrap" + axis, types.Token).Set("repeat")
        detail = field == "normal"
        texture.CreateInput("sourceColorSpace", types.Token).Set("raw" if detail else "sRGB")
        texture.CreateInput("st", types.Float2).ConnectToSource(
            fine.CreateOutput("result", types.Float2) if detail else uv
        )
        if detail:
            texture.CreateInput("scale", types.Float4).Set(Gf.Vec4f(2))
            texture.CreateInput("bias", types.Float4).Set(Gf.Vec4f(-1))
        shader.CreateInput(field, types.Normal3f if detail else types.Color3f).ConnectToSource(
            texture.CreateOutput("rgb", types.Float3)
        )
    coords = [(x / tile, y / tile) for x, y, z in surface.GetPointsAttr().Get()]
    UsdGeom.PrimvarsAPI(surface).CreatePrimvar("st", types.TexCoord2fArray, UsdGeom.Tokens.vertex).Set(coords)
    UsdShade.MaterialBindingAPI.Apply(surface.GetPrim()).Bind(mat)


def compound(stage):
    # The original slab, driveway tabs and road elevation also feed SurveyPavement.
    base = UsdGeom.Mesh.Get(stage, PARKING_PATH + "/Pavement")
    if len(base.GetPointsAttr().Get()) != 12:
        raise ValueError("Recheck the parking verge and the two driveway openings")
    textures = "../materials/textures/port_"
    pavement(
        stage, "Asphalt", base, 6.0, textures + "asphalt_color.png", textures + "asphalt_normal.png", 1.0
    )
    white, amber, paving = [], [], []
    for i, row in enumerate(ROWS):
        y0, y1 = row.bottom, row.top
        center = 0.5 * (y0 + y1)

        def sx(edge, y):
            return edge + (center - y) / tan(STALL_ANGLE)

        lo, hi = STALL_START, STALL_START + STALL_COUNT * STALL_PITCH
        paving.append(
            [
                (sx(x, y), y, ROAD_Z + 0.006)
                for x, y in (
                    (lo - 0.28, y0 - 0.35),
                    (hi + 0.28, y0 - 0.35),
                    (hi + 0.28, y1 + 0.35),
                    (lo - 0.28, y1 + 0.35),
                )
            ]
        )
        signs = []
        rear, front = (y1, y0) if row.faces_south else (y0, y1)
        sign = 1 if row.faces_south else -1
        signs.append(quad(sx(lo, rear), rear - 0.065, sx(hi, rear), rear + 0.065, PAINT_Z))
        for j in range(STALL_COUNT + 1):
            x = lo + j * STALL_PITCH
            signs.append(
                [
                    (sx(x, y) + u, y, PAINT_Z)
                    for u, y in ((-0.065, y0), (0.065, y0), (0.065, y1), (-0.065, y1))
                ]
            )
            if j == STALL_COUNT:
                break
            cx = sx(x + STALL_PITCH / 2, front)
            # White bay codes identify positions, independently of which registered vehicle occupies them.
            number = f"{j + 1 + STALL_COUNT * (i % 2):02d}"
            signs.extend(
                text_faces(
                    number, 0.65, lambda u, v: (cx + sign * (u - 0.29), front + sign * (v + 0.49), PAINT_Z)
                )
            )
            for side in (-1, 1):
                dx = cx + side * 1.79
                signs.append(quad(dx - 0.285, front - 0.06, dx + 0.285, front + 0.06, PAINT_Z))
        white.extend(signs)
        if i in (1, 3):
            patch(stage, PARKING_PATH + "/" + row.group + "Markings", white, "Ivory")
            white = []
    panel = patch(stage, ROOT + "/StandAprons", paving, "Curb")
    pavement(
        stage, "Panels", panel, 16.8, "./waisi_environment/Paving.jpg", textures + "concrete_normal.png", 1.7
    )

    def arrow(x, y, dx, dy):
        # RTX triangulates concave n-gons as fans. Keep the shaft and point convex.
        for shape in (
            ((-2.4, -0.2), (0.52, -0.2), (0.52, 0.2), (-2.4, 0.2)),
            ((0.52, -0.81), (2.4, 0), (0.52, 0.81)),
        ):
            white.append([(x + dx * u - dy * v, y + dy * u + dx * v, PAINT_Z) for u, v in shape])

    for y, direction, xs in (
        (21.4, 1, range(-49, 58, 25)),
        (25.6, 1, range(-49, 58, 25)),
        (-28.0, -1, range(-49, 58, 25)),
    ):
        for x in xs:
            arrow(x, y, direction, 0)
    for x in range(-61, 61, 6):
        white.append(quad(x, 23.42, x + 3, 23.58, PAINT_Z))
    for x in (69.0, 73.0):
        arrow(x, 0, 0, -1)
    for y in (18.0, 29.0, -32.5, -23.5):
        amber.append(quad(-57.0, y - 0.07, 57.0, y + 0.07, PAINT_Z))
    for x in (-65.0, 64.0):
        for y in (-32.0, -30.8, -29.6, -28.4, -27.2, -26.0, -24.8):
            white.append(quad(x - 1.35, y, x + 1.35, y + 0.62, PAINT_Z))
    for x, y in ((-64.0, -11.0), (-64.0, 41.0), (64.0, -5.0), (66.0, 41.0)):
        amber.extend(
            [
                [
                    (x - 2.0, y + j, PAINT_Z),
                    (x + 2.0, y + j + 1.5, PAINT_Z),
                    (x + 2.0, y + j + 1.66, PAINT_Z),
                    (x - 2.0, y + j + 0.16, PAINT_Z),
                ]
                for j in range(-5, 5)
            ]
        )
    patch(stage, PARKING_PATH + "/CirculationMarkings", white, "Ivory")
    patch(stage, ROOT + "/Caution", amber, "Reflector")


def booth(parts):
    """Compact access checkpoint on the inside of the west turn."""
    x, y = -65.0, -0.8
    parts.box("Curb", (x, y, 0.145), (6.2, 9.0, 0.2), 0.46)
    parts.box("Graphite", (x, y, 0.425), (4.36, 5.26, 0.36))
    parts.box("Ivory", (x, y, 1.77), (4.26, 5.18, 2.39))
    parts.box("Glass", (x, y, 2.15), (4.31, 5.21, 1.45), 0.07)
    for sign in (-1, 1):
        for k in range(-2, 3):
            parts.box("Metal", (x + 1.047 * k, y + sign * 2.6, 2.15), (0.069, 0.083, 1.5))
            parts.box("Metal", (x + sign * 2.15, y + 1.29 * k, 2.15), (0.08, 0.072, 1.5))
        parts.box("Blue", (x, y + sign * 2.62, 1.29), (4.29, 0.08, 0.174))
        parts.box("Blue", (x + sign * 2.15, y, 1.29), (0.08, 5.18, 0.174))
    parts.box("Blue", (x + 2.21, y - 1.88, 1.39), (0.09, 1.04, 2.28))
    parts.box("Glass", (x + 2.27, y - 1.88, 1.91), (0.045, 0.87, 1.05))
    parts.box("Graphite", (x, y, 3.04), (5.23, 6.19, 0.24))
    parts.box("Roof", (x, y, 3.23), (5.34, 6.29, 0.2))
    for j in range(-5, 6):
        parts.box("Zinc", (x + j * 0.49, y, 3.356), (0.041, 6.24, 0.053))
    parts.box("Ivory", (x - 1.0, y - 0.83, 3.67), (1.36, 0.83, 0.62))
    parts.turned("Graphite", (x - 1.0, y - 0.83, 0), [(3.98, 0.344), (4.0, 0.344)], 16)
    for xx in (x - 2.5, x + 2.5):
        for yy in (y - 3.64, y + 3.64):
            parts.turned("Reflector", (xx, yy, 0), [(0.24, 0.11), (1.14, 0.11)])
            for z in (0.52, 0.94):
                parts.turned("Graphite", (xx, yy, 0), [(z, 0.113), (z + 0.12, 0.113)])


def access_sign(parts, x, y, sign, legend):
    parts.box("Curb", (x, y, 0.17), (0.76, 2.83, 0.25), 0.1)
    for dy in (-0.93, 0.93):
        parts.turned("Zinc", (x, y + dy, 0), [(0.295, 0.067), (3.64, 0.067)], 10)
    parts.box("Metal", (x, y, 3.26), (0.115, 3.2, 1.6))
    parts.box("Blue", (x + 0.07 * sign, y, 3.26), (0.045, 3.09, 1.48))
    points, faces = parts.batches["Enamel"]
    for face in text_faces(
        legend.replace("O", "0"), 0.78, lambda u, v: (x + 0.1 * sign, y + sign * u, 3.26 + v)
    ):
        faces.append(list(range(len(points), len(points) + 4)))
        points.extend(face)


def island(parts, x, y, length, rng):
    parts.box("Curb", (x, y, 0.152), (length, 1.98, 0.214), 0.31)
    parts.box("Soil", (x, y, 0.265), (length - 0.28, 1.68, 0.042), 0.25)
    for i in range(int(length / 1.15) - 1):
        xx = x - length * 0.5 + 1.1 + 1.15 * i
        radius = rng.uniform(0.57, 0.76)
        top = rng.uniform(0.77, 1.13)
        profile = [(0.27, 0.31), (top * 0.78, radius), (top, radius * 0.5)]
        parts.turned(
            rng.choice(("Leaves", "Hedge", "Laurel")), (xx, y + rng.uniform(-0.09, 0.09), 0), profile, 7
        )


def fixtures(stage):
    parts = Parts()
    booth(parts)
    access_sign(parts, -65.0, 34.0, -1, "IN")
    access_sign(parts, 71.0, -48.0, -1, "OUT")
    access_sign(parts, -65.0, -21.0, 1, "AIV")
    rng = Random(143)
    for y in (52.1, -51.9):
        for x in (-43.0, -15.0, 15.0, 43.0):
            island(parts, x, y, 25.0, rng)
    # Keep the 17 m dual departure aisle, its turn and both road links unobstructed.
    for x in (-57.0, 57.0):
        for y in (52.1, -51.9):
            parts.box("Curb", (x, y, 0.29), (1.34, 1.34, 0.49), 0.13)
            parts.turned("Zinc", (x, y, 0), [(0.52, 0.17), (11.9, 0.096)], 10)
            parts.box("Iron", (x, y, 11.86), (2.42, 0.123, 0.16))
            for side in (-1, 1):
                parts.box("Graphite", (x + side * 0.82, y, 11.93), (0.64, 0.88, 0.195))
                parts.box("Lamp", (x + side * 0.82, y, 11.82), (0.56, 0.75, 0.044))
    # Service spine between the backs of the two reserve rows.
    for x in (-49.0, -28.0, -7.0, 14.0, 35.0, 51.8):
        parts.box("Curb", (x, -5.0, 0.189), (4.62, 2.51, 0.288), 0.2)
        parts.box("Graphite", (x, -5.0, 0.427), (1.74, 1.16, 0.19))
        parts.box("Enamel", (x, -5.0, 1.473), (1.66, 1.14, 1.91), 0.07)
        parts.box("Teal", (x, -5.0, 2.49), (1.72, 1.19, 0.125))
        for xx in (-0.41, 0.41):
            parts.box("Graphite", (x + xx, -5.59, 1.77), (0.56, 0.061, 0.47))
            parts.box("Glass", (x + xx, -5.627, 1.79), (0.45, 0.018, 0.31))
            parts.box("Teal", (x + xx, -5.639, 1.72), (0.34, 0.012, 0.054))
            for j in range(6):
                parts.box("Zinc", (x + xx, -5.58, 0.74 + 0.078 * j), (0.58, 0.04, 0.031))
                parts.box("Zinc", (x + xx, -4.42, 1.61 + 0.078 * j), (0.59, 0.04, 0.031))
            parts.box("Iron", (x + xx, -4.42, 1.13), (0.53, 0.035, 0.21))
        for side in (-1, 1):
            parts.box("Graphite", (x + side * 0.842, -5.0, 1.38), (0.038, 0.48, 0.52))
            parts.turned(
                "Metal", (0.0, -5.0, 1.38), [(x + side * u, 0.134) for u in (0.848, 0.94)[::side]], 12, 0
            )
        for xx in (-1.76, 1.76):
            parts.turned("Reflector", (x + xx, -5.0, 0), [(0.333, 0.1), (1.24, 0.1)], 10)
            parts.turned("Graphite", (x + xx, -5.0, 0), [(0.92, 0.105), (1.08, 0.105)], 10)
    parts.emit(stage, ROOT + "/Facilities", ROOT, LOOKS)


def tractor():
    """A detailed shared tractor and skeletal trailer inside the original 2.6 by 15.2 m bounds."""
    from truck_deck_layout import ROWS as lock_rows
    from waigaoqiao_iecs_routes import PARKING_DECK_OFFSET
    from waigaoqiao_survey_spreader import LOCK_WIDTH

    p = Parts()
    p.box("Graphite", (0, -4.69, 0.67), (1.82, 5.39, 0.38), 0.15)
    p.box("Enamel", (0, -6.1, 1.376), (1.94, 2.72, 1.66), 0.20)
    p.box("Glass", (0, -6.15, 1.651), (1.968, 2.716, 0.742), 0.225)
    p.box("Enamel", (0, -6.1, 2.129), (2.0, 2.71, 0.156), 0.22)
    p.box("Roof", (0, -5.12, 2.264), (1.34, 0.43, 0.114), 0.066)
    p.box("Iron", (0, -7.495, 0.583), (2.18, 0.21, 0.28), 0.1)
    p.box("Black", (0, -7.503, 0.984), (1.39, 0.101, 0.497))
    for z in (0.809, 0.888, 0.97, 1.057, 1.146):
        p.box("Rim", (0, -7.56, z), (1.24, 0.016, 0.027))
    for sign in (-1, 1):
        p.box("Enamel", (sign * 0.946, -7.29, 1.698), (0.1, 0.128, 0.82))
        p.box("Graphite", (sign * 0.987, -5.56, 1.69), (0.046, 0.09, 0.756))
        p.box("Graphite", (sign * 1.103, -7.14, 1.98), (0.32, 0.046, 0.053))
        p.box("Black", (sign * 1.214, -7.14, 1.828), (0.143, 0.09, 0.41), 0.028)
        p.box("Lamp", (sign * 0.828, -7.48, 0.962), (0.266, 0.12, 0.162))
        p.box("Orange", (sign * 0.828, -7.48, 1.106), (0.235, 0.115, 0.1))
        p.box("Blue", (sign * 0.972, -6.06, 1.211), (0.031, 2.16, 0.071))
        p.box("Metal", (sign * 1.0, -4.27, 0.661), (0.4, 1.07, 0.62), 0.128)
        p.box("Iron", (sign * 0.61, 1.49, 0.952), (0.132, 11.94, 0.384))
        p.box("Orange", (sign * 0.967, 1.49, 1.224), (0.19, 12.12, 0.166))
        for j in range(13):
            p.box("Lamp" if j % 2 else "Stop", (sign * 1.067, -4.11 + j * 0.935, 1.25), (0.015, 0.45, 0.07))
        for y in (-6.74, -2.60, 5.11, 6.71):
            p.turned(
                "Tire",
                (0, y, 0.53),
                [
                    (sign * u, r)
                    for u, r in ([(0.848, 0.466), (0.91, 0.53), (1.203, 0.53), (1.25, 0.46)][::sign])
                ],
                20,
                0,
            )
            p.turned(
                "Rim",
                (0, y, 0.53),
                [(sign * u, r) for u, r in ([(1.249, 0.312), (1.273, 0.312), (1.297, 0.18)][::sign])],
                16,
                0,
            )
            p.turned("Iron", (0, y, 0.53), [(sign * u, 0.112) for u in (1.29, 1.299)[::sign]], 12, 0)
            for k in range(8):
                p.turned(
                    "Black",
                    (0, y + 0.19 * cos(k * pi / 4), 0.53 + 0.19 * sin(k * pi / 4)),
                    [(sign * u, 0.021) for u in (1.288, 1.299)[::sign]],
                    6,
                    0,
                )
    for station in lock_rows:
        y = PARKING_DECK_OFFSET + station
        p.box("Orange", (0, y, 1.202), (2.37, 0.2, 0.208))
        for sign in (-1, 1):
            # A pocket between two steel lips keeps the retracted head visible.
            x = sign * LOCK_WIDTH / 2
            p.box("Iron", (x, y, 1.327), (.20, .23, .046), .01)
            for edge in (-1, 1):
                p.box("Iron", (x, y + edge * .109, 1.364), (.20, .012, .029), .004)
    p.box("Graphite", (0, 7.429, 0.655), (2.46, 0.27, 0.29))
    for sign in (-1, 1):
        p.box("Stop", (sign * 0.925, 7.579, 0.654), (0.35, 0.034, 0.13))
    return p


def fleet(stage):
    # RegisteredParking references T001/Body when placing a registry vehicle.
    # Retain its exact original frame for runtime roof labels, license plates and hit testing.
    body = stage.GetPrimAtPath(PARKING_PATH + "/TruckFleet/T001/Body")
    inverse = UsdGeom.Xformable(body).GetLocalTransformation().GetInverse()
    model = ROOT + "/TruckModel"
    parts = tractor()
    for points, faces in parts.batches.values():
        points[:] = [tuple(inverse.Transform(Gf.Vec3d(*point))) for point in points]
    stage.CreateClassPrim(model)
    create_looks(stage, model, {name: LOOKS[name] for name in parts.batches})
    parts.emit(stage, model + "/Components", model, LOOKS, instance_colors=True)
    stage.OverridePrim("/ParkingVehicleAssets/Truck").GetReferences().SetReferences(
        [Sdf.Reference(primPath=Sdf.Path(model))]
    )
    # Both parked and dispatched AIVs instance this paint. Match the cab
    # enamel without changing the CAD materials on the wheels or bumpers.
    color, roughness, metallic = LOOKS["Enamel"]
    body_paint = UsdShade.Shader.Get(stage, "/ParkingVehicleAssets/AGV/BodyPaint/PreviewSurface")
    body_paint.GetInput("diffuseColor").Set(rgb(color))
    body_paint.GetInput("roughness").Set(roughness)
    body_paint.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(metallic)
    # The three door pairs and the louvred covers have their own baked
    # finishes. Keep their normal maps and the separate latch and lamp meshes.
    for panel in ("Slice", "Slice_001", "Cube_002", "Cube_003"):
        path = f"/ParkingVehicleAssets/AGV/Materials/{panel}_Bake1_baked/pbr_shader"
        shader = UsdShade.Shader.Get(stage, path)
        for channel in ("diffuseColor", "roughness", "metallic"):
            paint_input = shader.GetInput(channel)
            paint_input.DisconnectSource()
            paint_input.Set(body_paint.GetInput(channel).Get())
    # The old door stencil sat behind the front tire. Retain the separate
    # NumberPaint prim so that dispatch can hide the original labels as before.
    decals = []
    for truck in stage.GetPrimAtPath(PARKING_PATH + "/TruckFleet").GetChildren():
        label = truck.GetAttribute("vehicle:number").Get()
        pose = UsdGeom.Xformable(truck).GetLocalTransformation()
        for side in (-1, 1):
            decals.extend(
                text_faces(
                    label,
                    0.253,
                    lambda u, v: pose.Transform(Gf.Vec3d(side * 0.976, -5.599 + side * u, 0.929 + v)),
                )
            )
        decals.extend(text_faces(label, 0.456, lambda u, v: pose.Transform(Gf.Vec3d(-u, -6.12 - v, 2.212))))
    patch(stage, PARKING_PATH + "/TruckNumberPaint", decals, "Graphite")
    vehicles = stage.GetPrimAtPath(PARKING_PATH + "/AGVFleet")
    decals = []
    for agv in vehicles.GetChildren():
        pose = UsdGeom.Xformable(agv.GetChild("Body")).GetLocalTransformation() * UsdGeom.Xformable(agv).GetLocalTransformation()
        for face in vehicle_numbers("AGV", agv.GetAttribute("vehicle:number").Get()):
            decals.append([pose.Transform(Gf.Vec3d(*point)) for point in face])
    patch(stage, PARKING_PATH + "/AGVNumberPaint", decals, "Graphite")


def build():
    stage = Usd.Stage.Open(str(BASE), Usd.Stage.LoadNone)
    layer = Sdf.Layer.CreateAnonymous(OUTPUT.name)
    stage.GetSessionLayer().subLayerPaths.insert(0, layer.identifier)
    with Usd.EditContext(stage, layer):
        root = UsdGeom.Xform.Define(stage, ROOT)
        root.AddTranslateOp().Set(Gf.Vec3d(*ORIGIN, 0))
        root.AddRotateZOp().Set(degrees(HEADING))
        root.GetPrim().SetDocumentation(
            "4J south vehicle parking. Fittings are illustrative. Surveyed stalls retained."
        )
        create_looks(stage, ROOT, LOOKS)
        compound(stage)
        fixtures(stage)
        fleet(stage)
    if not layer.Export(str(OUTPUT)):
        raise OSError(OUTPUT)


if __name__ == "__main__":
    build()
