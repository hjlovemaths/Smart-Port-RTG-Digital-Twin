"""Build the static, illustrative traffic beyond the Waisi berths (OpenUSD Python)."""

from collections import defaultdict
from math import cos, degrees, exp, sin, tau
from pathlib import Path
from random import Random

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

from build_waigaoqiao_ground import PROJECT_ROOT, QUAY_ANGLE, east_north, rgb


OUTPUT = PROJECT_ROOT / "omniverse/scenes/waisi_river.usdc"
ROOT = "/World/WaisiRiver"
WATER_Z = -5.4
# Each fleck is small enough for the water's reflections to show through.
FOAM_OPACITY = {"Froth": 0.64, "Swirl": 0.39, "Ripple": 0.21}
FINISHES = {
    # sRGB, perceptual roughness, metalness
    "Boot": ("873F30", 0.72, 0.04),
    "Navy": ("193446", 0.56, 0.14),
    "Teal": ("245655", 0.56, 0.14),
    "Oxide": ("8A4932", 0.65, 0.08),
    "Cobalt": ("235680", 0.50, 0.16),
    "Vermilion": ("BC4925", 0.51, 0.13),
    "Cream": ("E4E2CD", 0.48, 0.09),
    "Ochre": ("E3AE3F", 0.55, 0.12),
    "Rubber": ("222626", 0.83, 0.0),
    "Steel": ("53605F", 0.42, 0.58),
    "Deck": ("56695D", 0.78, 0.06),
    "Glass": ("223D49", 0.16, 0.32),
    "Hatch": ("768680", 0.63, 0.14),
    "Bulk": ("6A5A49", 0.94, 0.0),
    "Froth": ("E3ECE3", 0.62, 0.0),
    "Swirl": ("C7DDD7", 0.5, 0.0),
    "Ripple": ("A0BBB9", 0.43, 0.0),
}


def paint(stage, key):
    value, roughness, metalness = FINISHES[key]
    material = UsdShade.Material.Define(stage, f"{ROOT}/Looks/{key}")
    shader = UsdShade.Shader.Define(stage, material.GetPath().AppendChild("Surface"))
    shader.CreateIdAttr("UsdPreviewSurface")
    shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(rgb(value))
    shader.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(roughness)
    shader.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(metalness)
    if key in FOAM_OPACITY:
        shader.CreateInput("opacity", Sdf.ValueTypeNames.Float).Set(FOAM_OPACITY[key])
        shader.CreateInput("ior", Sdf.ValueTypeNames.Float).Set(1.0)
    material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")
    return material


class Boat:
    """The bow points along +X. Batch disconnected parts by finish per vessel."""

    def __init__(self):
        self.parts = defaultdict(lambda: ([], [], []))

    def add(self, key, vertices, faces):
        points, counts, indices = self.parts[key]
        offset = len(points)
        points.extend(vertices)
        for face in faces:
            counts.append(len(face))
            indices.extend(i + offset for i in face)

    def loft(self, key, a, b, caps=False):
        n = len(a)
        faces = [(i, (i + 1) % n, n + (i + 1) % n, n + i) for i in range(n)]
        if caps:
            faces += [range(n - 1, -1, -1), range(n, 2 * n)]
        self.add(key, list(a) + list(b), faces)

    def box(self, key, x, y, z, length, beam, height):
        def rim(h):
            return [(x + i * length / 2, y + j * beam / 2, h) for i, j in ((-1, -1), (1, -1), (1, 1), (-1, 1))]

        self.loft(key, rim(z - height / 2), rim(z + height / 2), True)

    def tube(self, key, a, b, radius, sides=8):
        a, b = Gf.Vec3d(*a), Gf.Vec3d(*b)
        axis = (b - a).GetNormalized()
        u = Gf.Cross(axis, Gf.Vec3d.ZAxis() if abs(axis[2]) < 0.9 else Gf.Vec3d.XAxis()).GetNormalized()
        v = Gf.Cross(axis, u)
        offsets = [radius * (u * cos(i * tau / sides) + v * sin(i * tau / sides)) for i in range(sides)]
        self.loft(key, [tuple(a + d) for d in offsets], [tuple(b + d) for d in offsets], True)

    def ring(self, key, x, y, z, radius, section):
        # Tires and life rings hang vertically from the ship's sides.
        def profile(angle):
            return [
                (
                    x + (radius + section * cos(t)) * cos(angle),
                    y + section * sin(t),
                    z + (radius + section * cos(t)) * sin(angle),
                )
                for t in (i * tau / 6 for i in range(6))
            ]

        for i in range(16):
            band = "Cream" if key == "Vermilion" and i % 4 == 2 else key
            self.loft(band, profile(i * tau / 16), profile((i + 1) * tau / 16))

    def write(self, stage, materials, name, position, heading):
        root = UsdGeom.Xform.Define(stage, f"{ROOT}/{name}")
        root.AddTranslateOp().Set((*east_north(position), WATER_Z))
        root.AddRotateZOp(UsdGeom.XformOp.PrecisionDouble).Set(degrees(QUAY_ANGLE) + heading)
        for key, (points, counts, indices) in self.parts.items():
            mesh = UsdGeom.Mesh.Define(stage, root.GetPath().AppendChild(key))
            data = Vt.Vec3fArray([Gf.Vec3f(*p) for p in points])
            mesh.CreatePointsAttr(data)
            mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(data))
            mesh.CreateFaceVertexCountsAttr(counts)
            mesh.CreateFaceVertexIndicesAttr(indices)
            mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
            mesh.CreateDisplayColorAttr([rgb(FINISHES[key][0])])
            if key in FOAM_OPACITY:
                mesh.CreateDisplayOpacityAttr([FOAM_OPACITY[key]])
                UsdGeom.PrimvarsAPI(mesh).CreatePrimvar("doNotCastShadows", Sdf.ValueTypeNames.Bool).Set(True)
            UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(materials[key])


def hull(boat, stations, deck, color, tug):
    # Stations are longitudinal position, half-beam and rise of the bulwark.
    sections = [(x, -y, r) for x, y, r in stations] + list(reversed(stations))

    def rim(z, width=1, rise=0):
        return [(x * width, y * width, z + rise * r) for x, y, r in sections]

    boat.loft("Boot", rim(-1.6, 0.87), rim(0.22, 0.949), True)
    boat.loft(color, rim(0.22, 0.949), rim(deck))
    boat.add("Deck", rim(deck), [range(len(sections))])
    boat.loft(color, rim(deck), rim(deck + 0.4, rise=1))
    boat.loft("Deck", rim(deck + 0.4, 0.977, 1), rim(deck, 0.977))
    boat.loft("Ochre" if tug else "Oxide", rim(deck + 0.4, rise=1), rim(deck + 0.4, 0.977, 1))
    if tug:
        boat.loft("Cream", rim(deck - 0.24, 1.001, 0.28), rim(deck - 0.08, 1.001, 0.28))
        # Molded rubber rubbing strake around bow, shoulder and stern.
        belt = rim(deck + 0.1, 1.005, 0.81)
        for a, b in zip(belt, belt[1:] + belt[:1]):
            boat.tube("Rubber", a, b, 0.46 if min(a[0], b[0]) > 10 else 0.24)


def bridge(boat, x, floor, color):
    """Flared eight-sided pilothouse with a walkaround, window posts and radar."""

    def rim(z, scale):
        return [
            (x + i * scale, j * scale, floor + z)
            for i, j in (
                (-2.4, -2.5),
                (-1.8, -3.1),
                (1.7, -3.1),
                (2.4, -2.4),
                (2.4, 2.4),
                (1.7, 3.1),
                (-1.8, 3.1),
                (-2.4, 2.5),
            )
        ]

    boat.box("Cream", x, 0, floor - 0.1, 6.6, 8.3, 0.2)
    boat.loft("Cream", rim(0, 0.97), rim(0.88, 1))
    boat.loft("Glass", rim(0.88, 1), rim(2.25, 1.085))
    boat.loft(color, rim(2.25, 1.14), rim(2.58, 1.14), True)
    lower, upper = rim(0.86, 1.001), rim(2.26, 1.087)
    for i in range(8):
        for j in range(1 if i % 2 == 0 else 4):
            a, b = [
                tuple((p[i][k] * (4 - j) + p[(i + 1) % 8][k] * j) / 4 for k in range(3)) for p in (lower, upper)
            ]
            boat.tube("Cream", a, b, 0.065, 6)
    for side in (-1, 1):
        y = 4 * side
        for dx in (-3, -1, 1, 3):
            boat.tube("Cream", (x + dx, y, floor), (x + dx, y, floor + 1), 0.038, 6)
        for h in (0.52, 1):
            boat.tube("Cream", (x - 3, y, floor + h), (x + 3, y, floor + h), 0.04, 6)
        boat.ring("Vermilion", x - 1.8, y, floor + 0.53, 0.35, 0.095)
        boat.tube("Cream", (x - 1, side * 1.65, floor + 2.54), (x - 0.6, 0, floor + 5.3), 0.095)
        boat.tube("Steel", (x + 0.7, side * 2, floor + 2.56), (x + 0.7, side * 2, floor + 4.4), 0.035)
    boat.tube("Cream", (x - 0.6, 0, floor + 2.56), (x - 0.6, 0, floor + 6.8), 0.13)
    for h, span in ((4.9, 3.9), (5.9, 2.2)):
        boat.box("Cream", x - 0.6, 0, floor + h, 0.15, span, 0.13)
    boat.box("Steel", x - 0.6, 0, floor + 6.93, 0.55, 0.55, 0.26)
    boat.box("Cream", x - 0.6, 0, floor + 7.14, 2.6, 0.26, 0.17)
    # Radome, searchlights on yokes and rails across both bridge wings.
    boat.tube("Steel", (x - 1.65, 1.55, floor + 2.53), (x - 1.65, 1.55, floor + 2.89), 0.2)
    boat.tube("Cream", (x - 1.65, 1.55, floor + 2.88), (x - 1.65, 1.55, floor + 3.35), 0.39, 12)
    for side in (-1, 1):
        y = side * 2.15
        boat.box("Steel", x + 1.81, y, floor + 2.73, 0.18, 0.22, 0.33)
        boat.tube("Hatch", (x + 1.6, y, floor + 3), (x + 2.12, y, floor + 3), 0.26)
        boat.tube("Cream", (x + 2.1, y, floor + 3), (x + 2.15, y, floor + 3), 0.19)
        for h in (0.52, 1):
            boat.tube("Cream", (x + side * 3, -4, floor + h), (x + side * 3, 4, floor + h), 0.04, 6)
        for dy in (-2, 0, 2):
            boat.tube("Cream", (x + side * 3, dy, floor), (x + side * 3, dy, floor + 1), 0.038, 6)


def tug_fittings(boat, side):
    # Framed, dogged access doors, grab rails, kick strip and steel window hoods.
    def panel(key, x, y, z, length, depth, height):
        boat.box(key, x, side * y, z, length, depth, height)

    panel("Hatch", 0.6, 3.26, 2.06, 12.38, 0.07, 0.22)
    panel("Steel", 2.95, 3.28, 3.18, 1.17, 0.11, 2.35)
    panel("Cream", 2.95, 3.34, 3.18, 1.05, 0.05, 2.24)
    panel("Glass", 2.95, 3.38, 3.78, 0.64, 0.04, 0.61)
    panel("Steel", 2.63, 3.435, 3.03, 0.27, 0.1, 0.069)
    for z in (2.54, 3.86):
        panel("Steel", 3.49, 3.4, z, 0.13, 0.09, 0.19)
    for x in (2.21, 3.7):
        boat.tube("Steel", (x, side * 3.39, 2.63), (x, side * 3.39, 3.91), 0.041)
        for z in (2.64, 3.9):
            panel("Steel", x, 3.32, z, 0.08, 0.18, 0.07)
    for x in (-3, -1, 1, 5):
        panel("Hatch", x, 3.28, 3.82, 1.08, 0.09, 0.92)
        panel("Glass", x, 3.34, 3.82, 0.94, 0.052, 0.79)
        panel("Cream", x, 3.41, 4.34, 1.22, 0.37, 0.061)
    # Aft boarding ladder, bulwark stanchions and the draught scales.
    for x in (-5.31, -4.72):
        boat.tube("Cream", (x, side * 3.64, 1.95), (x, side * 3.64, 5.81), 0.046)
        panel("Cream", x, 3.53, 5.75, 0.08, 0.28, 0.08)
        panel("Cream", x, 3.42, 2.41, 0.08, 0.46, 0.08)
    for i in range(10):
        panel("Steel", -5.015, 3.65, 2.27 + 0.298 * i, 0.59, 0.069, 0.063)
    for x in (-8, -6, -4, -2, 0, 2, 4, 6):
        boat.tube("Cream", (x, side * 5.27, 2.29), (x, side * 5.27, 3.02), 0.037, 6)
    for h in (2.69, 3.02):
        boat.tube("Cream", (-8, side * 5.27, h), (6, side * 5.27, h), 0.038, 6)
    for x in (-6, 5.4):
        for i in range(7):
            z = 0.32 + i * 0.195
            panel(
                "Cream",
                x,
                5.4 * (0.949 + 0.051 * (z - 0.22) / 1.73) + 0.008,
                z,
                0.19 if i % 2 else 0.32,
                0.022,
                0.055,
            )
    # Spindle hubs, pawls and the rope wound around the two towing drums.
    for x in (-8.5, 10):
        boat.tube("Steel", (x, side * 1.22, 2.96), (x, side * 1.52, 2.96), 0.32, 12)
        boat.tube("Cream", (x, side * 1.49, 2.96), (x, side * 1.54, 2.96), 0.16)
        for j in range(7):
            y = (j + 0.5) * 0.14
            boat.tube("Hatch", (x, side * (y - 0.048), 2.96), (x, side * (y + 0.048), 2.96), 0.758, 12)


def tug(color):
    boat = Boat()
    stations = [
        (-14.8, 2.35, 0.22),
        (-14, 3.94, 0.18),
        (-12, 5, 0.08),
        (-9, 5.4, 0),
        (6, 5.4, 0),
        (9, 5.1, 0.31),
        (12, 4.4, 0.73),
        (14.2, 3.25, 1),
        (15.3, 1.45, 1.05),
    ]
    hull(boat, stations, 1.95, "Navy", True)
    boat.box("Cream", 0.6, 0, 3.46, 12.4, 6.5, 3.02)
    boat.box(color, 0.6, 0, 4.92, 12.85, 6.98, 0.29)
    boat.box("Cream", 2.3, 0, 5.46, 5.4, 5.6, 0.8)
    bridge(boat, 2.3, 5.96, color)
    for x in (-5.6, 6.8):
        for j in range(-2, 3):
            boat.box("Hatch", x, j * 1.18, 3.82, 0.13, 1.04, 0.92)
            boat.box("Glass", x, j * 1.18, 3.82, 0.17, 0.91, 0.78)
    for side in (-1, 1):
        tug_fittings(boat, side)
        y = side * 5.45
        for x in (-8, -4, 0, 4):
            boat.ring("Rubber", x, y, 1.18, 0.58, 0.21)
            boat.tube("Steel", (x, y, 1.64), (x, side * 5.35, 2.4), 0.07)
        # Twin exhaust uptakes, black caps and louvered intake screens.
        for start, end, paint_key in ((4.98, 7.25, color), (7.25, 7.6, "Cream"), (7.6, 8.16, "Rubber")):

            def point(z):
                return (-3.5 - (z - 5) * 0.24, side * 2.45, z)

            boat.tube(paint_key, point(start), point(end), 0.79, 12)
        for j in range(5):
            boat.box("Steel", -4.68, side * 3.27, 2.94 + j * 0.22, 1.2, 0.08, 0.11)
        for x in (-11, 9.7):
            boat.tube("Ochre", (x, side * 3.6, 1.95), (x, side * 3.6, 2.82), 0.22)
            boat.tube("Ochre", (x, side * 3.6, 2.8), (x, side * 3.6, 2.93), 0.34)
        for x in (-8.5, 10):
            boat.box("Steel", x, side * 1.23, 2.55, 1.44, 0.27, 1.24)
            boat.tube(color, (x, side * 1.02, 2.96), (x, side * 1.17, 2.96), 0.97, 12)
    for x in (-8.5, 10):
        boat.tube("Ochre", (x, -1.02, 2.96), (x, 1.02, 2.96), 0.72, 12)
    return boat


def barge(covered):
    boat = Boat()
    length, beam = (89, 15) if covered else (74, 13)
    stations = [
        (length * x, beam * y, r)
        for x, y, r in (
            (-0.5, 0.32, 0.15),
            (-0.47, 0.46, 0.1),
            (-0.42, 0.5, 0),
            (0.34, 0.5, 0),
            (0.42, 0.47, 0.35),
            (0.47, 0.34, 0.82),
            (0.5, 0.09, 1.34),
        )
    ]
    hull(boat, stations, 1.37, "Teal" if covered else "Navy", False)
    house = -0.392 * length
    boat.box("Cream", house, 0, 2.86, 9.2, 10, 2.98)
    boat.box("Teal", house, 0, 4.33, 9.8, 10.6, 0.22)
    boat.box("Cream", house + 1, 0, 5.43, 5.8, 6.2, 2)
    bridge(boat, house + 1, 6.53, "Teal")
    for side in (-1, 1):
        for i in range(5):
            boat.box("Glass", house - 3.4 + i * 1.7, side * 5.02, 3.32, 1.03, 0.09, 0.78)
        boat.tube("Oxide", (house - 3, side * 3.9, 4.4), (house - 3.37, side * 3.9, 7.18), 0.46)
        boat.tube("Rubber", (house - 3.37, side * 3.9, 7.18), (house - 3.5, side * 3.9, 8.16), 0.45)
        for x in (-0.29, -0.08, 0.12, 0.31):
            boat.ring("Rubber", x * length, side * beam * 0.505, 1, 0.48, 0.16)
    # Cargo coaming, ribbed covers or individual heaped bulk holds.
    start, span, width = -0.31 * length, 0.68 * length, beam - 3
    for side in (-1, 1):
        boat.box("Oxide", start + span / 2, side * width / 2, 2.33, span, 0.22, 1.92)
        for i in range(27):
            boat.box("Oxide", start + span * i / 26, side * (width / 2 + 0.16), 2.26, 0.13, 0.15, 1.78)
    for i in range(7):
        x = start + span * i / 6
        boat.box("Oxide", x, 0, 2.33, 0.22, width, 1.92)
        if i == 6:
            break
        pitch = span / 6
        if covered:
            boat.box("Hatch", x + pitch / 2, 0, 3.42, pitch - 0.12, width + 0.41, 0.31)
            for j in range(5):
                boat.box("Steel", x + pitch * (j + 0.5) / 5, 0, 3.62, 0.14, width + 0.24, 0.14)
        else:

            def heap(inset, z):
                return [
                    (x + pitch * f, y * (width / 2 - inset), z)
                    for f, y in (
                        (inset / pitch, -1),
                        (1 - inset / pitch, -1),
                        (1 - inset / pitch, 1),
                        (inset / pitch, 1),
                    )
                ]

            boat.loft("Bulk", heap(0, 2.95), heap(2.5, 4.15 + 0.33 * sin(i * 9)), True)
    for side in (-1, 1):
        boat.tube("Steel", (0.423 * length, side * 2.57, 1.37), (0.423 * length, side * 2.57, 2.56), 0.4)
    boat.tube("Cream", (0.466 * length, 0, 1.37), (0.466 * length, 0, 6.8), 0.1)
    return boat


def wake(boat, length, beam, seed):
    """Dissipating twin propeller wash and diverging bow ripples, in metres."""
    rng = Random(seed)
    tug = length < 40

    def fleck(x, y, slope, strength):
        # Sub-centimetre clearance above the actual flat water mesh. The
        # projected coverage decays with distance, including in opaque viewers.
        size = (0.48 + 0.52 * strength) * rng.uniform(0.48, 1.22)
        half = rng.uniform(0.064, 0.205) * size
        width = rng.uniform(0.014, 0.076) * size
        z = rng.uniform(0.002, 0.006)
        slope += rng.uniform(-0.21, 0.21)
        level = strength * rng.uniform(0.55, 1.4)
        key = "Froth" if level > 0.9 else "Swirl" if level > 0.48 else "Ripple"
        boat.add(
            key,
            [
                (x - half, y - half * slope, z),
                (x, y - width, z),
                (x + half, y + half * slope, z),
                (x, y + width * 0.74, z),
            ],
            [(0, 1, 2, 3)],
        )

    for side in (-1, 1):
        # Many small clusters rather than solid ribbons. Flow fans out and
        # meanders as the two propulsion streams merge astern.
        for i in range(315 if tug else 135):
            f = rng.random() ** 1.7
            d = f * (32 if tug else 51)
            x = -length * 0.462 - d
            width = beam * (0.066 + 0.19 * f)
            y = side * beam * (0.133 + 0.05 * f) + sin(0.48 * d + side) * 0.4 + sin(0.96 * d) * 0.17
            y += rng.gauss(0, width)
            slope = -0.19 * cos(0.48 * d + side) - 0.14 * cos(0.96 * d)
            for _ in range(6):
                dx = rng.gauss(0, 0.54 + f * 0.61)
                fleck(x + dx, y + dx * slope + rng.gauss(0, 0.21 + f * 0.53), slope, 1 - f)
        # The pressure wave starts near the bow's waterline and peels away
        # from the shoulder. Keep the far edge broken and sparse.
        for i in range(190 if tug else 104):
            f = rng.random() ** 1.38
            d = f * (length + 9)
            x = length * 0.409 - d
            y = beam * (0.34 + 0.16 * (1 - exp(-d * 0.32))) + d * 0.112 + 0.1 * sin(d * 1.9)
            y += rng.gauss(0, 0.075 + 0.78 * f)
            slope = -side * (0.112 + 0.051 * beam * exp(-d * 0.32))
            for _ in range(4):
                dx = rng.gauss(0, 0.22)
                fleck(x + dx, side * y + dx * slope + rng.gauss(0, 0.07 + f * 0.19), slope, 1 - f)


def build(output=OUTPUT):
    stage = Usd.Stage.CreateInMemory()
    stage.SetDefaultPrim(UsdGeom.Xform.Define(stage, "/World").GetPrim())
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    river = UsdGeom.Xform.Define(stage, ROOT).GetPrim()
    river.SetDisplayName("江面港作拖轮与内河货驳")
    river.SetDocumentation("Illustrative static river traffic. Positions are not AIS observations.")
    UsdGeom.Scope.Define(stage, ROOT + "/Looks")
    materials = {key: paint(stage, key) for key in FINISHES}
    for seed, (boat, name, position, heading, length, beam) in enumerate(
        (
            (tug("Vermilion"), "HarborTugWest", (-285, 965), -19, 30, 10.8),
            (tug("Cobalt"), "HarborTugEast", (506, 1000), 158, 30, 10.8),
            (barge(True), "HatchBarge", (131, 1090), 178, 89, 15),
            (barge(False), "BulkBarge", (-628, 1250), 3, 74, 13),
        )
    ):
        wake(boat, length, beam, seed)
        boat.write(stage, materials, name, position, heading)
    if not stage.GetRootLayer().Export(str(output)):
        raise OSError(f"Could not export {output}")
    return Path(output)


if __name__ == "__main__":
    print(build())
