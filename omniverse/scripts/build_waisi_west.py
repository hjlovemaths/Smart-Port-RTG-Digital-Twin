"""Fit the northwest visual storage yards to the Waisi survey and CAD wheel paths.

Requires the local Kit export and the surfacing layer from build_waisi_yard_wear.
These illustrative stacks are outside the live inventory and dispatch hierarchy.
"""

from math import atan2, cos, degrees, pi, sin
from pathlib import Path
from random import Random

import numpy as np
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

from build_waigaoqiao_ground import QUAY_ANGLE, rgb
from build_waigaoqiao_parking import paint
from waigaoqiao_pavement_font import lettering
from waigaoqiao_reference_landside import DetailBatch


PROJECT = Path(__file__).resolve().parents[2]
BASE = PROJECT / "outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda"
OUTPUT = PROJECT / "omniverse/scenes/waisi_west.usdc"
ROOT = "/World/WaisiWest"
AREAS = "HA HB HC H5 H6 H7 H8 T5 T6 T7 T8 T4 T3 T2 T1".split()
PAINTS = ("weathered_blue", "oxide_red", "warm_gray", "faded_teal", "sand_yellow", "dark_navy")
STEEL, DARK, WHITE, GOLD = "879796", "3C5057", "E3DFCF", "D6AB50"
FLOOR = -0.030
HEIGHT = 2.591


def mesh(stage, path, points, faces, material):
    obj = UsdGeom.Mesh.Define(stage, path)
    vertices = Vt.Vec3fArray(points)
    obj.CreatePointsAttr(vertices)
    obj.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(vertices))
    obj.CreateFaceVertexCountsAttr([len(face) for face in faces])
    obj.CreateFaceVertexIndicesAttr([i for face in faces for i in face])
    obj.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
    UsdShade.MaterialBindingAPI.Apply(obj.GetPrim()).Bind(material)
    return obj


def rectangle(batch, color, x, y, w, d, z):
    batch.faces(
        color,
        [(x + i * w / 2, y + j * d / 2, z) for i, j in ((-1, -1), (1, -1), (1, 1), (-1, 1))],
        [(0, 1, 2, 3)],
    )


def write_parts(stage, path, batch):
    for color, (points, faces) in batch.geometry.items():
        key = ROOT + "/Looks/C" + color
        mat = UsdShade.Material.Get(stage, key) or paint(stage, key, color)
        obj = mesh(stage, path + "/C" + color, points, faces, mat)
        obj.CreateDisplayColorAttr([rgb(color)])


def sign(batch, x, y, name):
    """Two-sided enamel block marker with concrete shoes and a protective rail."""
    for side in (-1, 1):
        p = x + side * 0.63
        batch.box("979687", (p, y), FLOOR, 0.42, 0.42, 0.23)
        batch.box(STEEL, (p, y), 0.2, 0.092, 0.092, 2.4)
        batch.box(DARK, (p, y - 0.67), FLOOR, 0.15, 0.15, 0.96)
        for z in (0.18, 0.54, 0.84):
            batch.box(GOLD, (p, y - 0.67), z, 0.16, 0.16, 0.115)
    batch.box(WHITE, (x, y), 1.43, 1.94, 0.13, 1.22)
    for side in (-1, 1):
        batch.box("284755", (x, y + 0.07 * side), 1.47, 1.86, 0.018, 1.14)
        for quad in lettering(name, 0.88):
            batch.faces(WHITE, [(x - side * u, y + side * 0.083, 2.04 + v) for u, v in quad], [(0, 1, 2, 3)])


def reefer_walkway(parts, x, y, count):
    """Galvanised two-tier power rack alongside the refrigerated units."""
    width = count * 2.78
    low = x - width / 2
    for i in range(count + 1):
        post = low + i * 2.78
        for rail in (-0.63, 0.63):
            parts.box("A6A599", (post, y + rail), FLOOR, 0.32, 0.32, 0.18)
            parts.box(STEEL, (post, y + rail), 0.15, 0.13, 0.13, 3.57)
            for dz in (0.32, 0.72):
                parts.box(GOLD, (post, y + rail), dz, 0.144, 0.144, 0.19)
        parts.box(DARK, (post, y), 2.35, 0.16, 1.47, 0.19)
    for z in (2.53, 3.09, 3.68):
        parts.box(GOLD, (x, y - 0.63), z, width, 0.064, 0.07)
    parts.box(STEEL, (x, y), 2.54, width, 1.45, 0.10)
    for z in (0.32, 2.96):
        parts.box(DARK, (x, y + 0.58), z, width, 0.18, 0.19)
        for i in range(count):
            cx = low + 1.39 + 2.78 * i
            parts.box("B9BEBA", (cx, y + 0.5), z + 0.12, 0.54, 0.32, 0.69)
            parts.box("B74C32", (cx, y + 0.31), z + 0.36, 0.16, 0.11, 0.21)
            # Compressor grille at the end of each refrigerated box.
            parts.box(STEEL, (cx, y + 1.01), z + 0.04, 1.62, 0.19, 1.51)
            for j in range(8):
                parts.box(DARK, (cx, y + 0.9), z + 0.15 + j * 0.16, 1.44, 0.047, 0.08)
    for side in (-1, 1):
        parts.box(GOLD, (low - 0.21, y + side * 0.26), FLOOR, 0.05, 0.05, 3.4)
    for i in range(9):
        parts.box(STEEL, (low - 0.21, y), 0.26 + i * 0.28, 0.065, 0.56, 0.055)


class WestYard:
    def __init__(self, stage, area):
        self.stage, self.area = stage, area
        self.path = f"{ROOT}/Block_{area}"
        self.parts = DetailBatch()
        self.types, self.positions = [], []
        self.rng = Random("waisi-west-" + area)
        site = stage.GetPrimAtPath("/World/PortMapData/Yard_" + area)
        corners = np.asarray(site.GetAttribute("iecs:bayCornersENU").Get()).reshape((-1, 4, 2))
        bay_ids = np.asarray(site.GetAttribute("iecs:bayNumbers").Get())
        odd = corners[bay_ids % 2 == 1]
        axis = (odd[:, 1] - odd[:, 0]).mean(0)
        axis /= np.linalg.norm(axis)
        basis = np.column_stack((axis, (-axis[1], axis[0])))
        points = odd @ basis
        lo, hi = points.min((0, 1)), points.max((0, 1))
        center = (lo + hi) * 0.5
        self.w, self.h = (hi - lo) * 0.5
        self.bays = (points - center).mean(1)[:, 1]
        self.ids = bay_ids[bay_ids % 2 == 1]
        self.frame = UsdGeom.Xform.Define(stage, self.path)
        self.frame.AddTranslateOp().Set(Gf.Vec3d(*(basis @ center), 0.0))
        self.frame.AddRotateZOp(UsdGeom.XformOp.PrecisionDouble).Set(degrees(atan2(axis[1], axis[0])))
        crane = stage.GetPrimAtPath("/World/SurveyYardRTGs/RTG_" + area)
        pose = np.asarray(UsdGeom.Xformable(crane).GetLocalTransformation())
        self.x, self.y = pose[3, :2] @ basis - center
        self.g = crane.GetAttribute("smartPort:wheelGaugeM").Get() / 2
        # The T8 crane is off-centre. Its wheel centres must not be inferred
        # from the middle of the surveyed pad.
        if abs(pose[3, 2] + 0.035) > 0.001 or not np.allclose(pose[:2, :2] @ basis, -np.eye(2), atol=0.002):
            raise ValueError(f"{area} crane anchor no longer matches the measured apron")
        self.lane = self.x + self.g - 3.05

    def apron(self):
        # The surveyed landside slab is at -35 mm, the adjacent road at +45 mm.
        # Move only the floating markings to the new finish, leaving IECS data intact.
        for name, z in (
            (f"SingleBays_Yard_{self.area}", -0.017),
            (f"Yard_{self.area}_YardCodePanel", -0.011),
            (f"Yard_{self.area}_YardCode", -0.005),
        ):
            original = UsdGeom.Mesh.Get(self.stage, "/World/" + name)
            offset = z - original.GetPointsAttr().Get()[0][2]
            original.AddTranslateOp(opSuffix="westPaint").Set((0.0, 0.0, offset))
        mat = UsdShade.Material.Get(self.stage, "/World/_materials/WaisiSlabs")
        runway = UsdShade.Material.Get(self.stage, "/World/_materials/WaisiRunway")
        if not (mat and runway):
            raise ValueError("Build waisi_yard_wear.usdc first")
        floor, tread = DetailBatch(), DetailBatch()
        rectangle(floor, WHITE, 0, 0, 2 * self.w - 0.23, 2 * self.h - 0.23, FLOOR)
        pts, faces = floor.geometry[WHITE]
        deck = mesh(self.stage, self.path + "/Apron", pts, faces, mat)
        uv = [(y / 52 + self.rng_offset, -x / 17) for x, y, z in pts]
        UsdGeom.PrimvarsAPI(deck).CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray, "vertex").Set(uv)
        uvs = []
        for wheel in (self.x - self.g, self.x + self.g):
            left, right = max(-self.w + 0.14, wheel - 0.58), min(self.w - 0.14, wheel + 0.58)
            rectangle(tread, DARK, (left + right) * 0.5, 0, right - left, 2 * self.h - 0.5, -0.026)
            uvs.extend(
                [
                    (y / 72 + self.rng_offset, 0.5 - (x - wheel) / 1.16)
                    for x, y, _ in tread.geometry[DARK][0][-4:]
                ]
            )
            for d in (-0.57, -0.4, 0.4, 0.57):
                if abs(wheel + d) < self.w - 0.19:
                    rectangle(self.parts, GOLD, wheel + d, 0, 0.09, 2 * self.h - 0.5, -0.019)
        strip = mesh(self.stage, self.path + "/TireRuns", *tread.geometry[DARK], runway)
        UsdGeom.PrimvarsAPI(strip).CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray, "vertex").Set(uvs)
        for side in (-1, 1):
            rectangle(self.parts, WHITE, self.lane + 1.78 * side, 0, 0.12, 2 * self.h - 0.55, -0.021)
        for i, y in enumerate(self.bays):
            if i == 0:
                continue
            for quad in lettering(f"{self.ids[i]:02}", 0.85):
                self.parts.faces(WHITE, [(self.lane - 1 + u, y + v, -0.015) for u, v in quad], [(0, 1, 2, 3)])
        if self.w > self.g + 3:
            setback = 4.6 if self.area == "T5" else 1.42
            sign(self.parts, -self.w + setback, self.h - 1.35, self.area)
        else:
            sign(self.parts, self.x - self.g + 3.1, self.h - 1.35, self.area)

    def stack(self, x, y, feet, paints):
        length = 6.096 if feet == 40 else 3.029
        if abs(x) + 1.219 > self.w - 0.12 or abs(y) + length > self.h - 0.12:
            raise ValueError(f"{self.area} cargo outside surveyed boundary")
        delta = abs(x - self.x)
        if abs(delta - self.g) < 3.1 or abs(x - self.lane) < 3.2:
            raise ValueError(f"{self.area} cargo inside wheel or truck path")
        for tier, color in enumerate(paints):
            self.positions.append((x, y, FLOOR + tier * HEIGHT))
            self.types.append((6 if feet == 40 else 0) + PAINTS.index(color))

    def group(self, shifts, density):
        rng = self.rng
        # The north end holds the surveyed area code. Break long rows at
        # irregular intervals, keeping grouped consignments from the aerial.
        i = 1
        while i < len(self.bays) - 1:
            paired = i + 2 < len(self.bays) and rng.random() < 0.67
            count = 2 if paired else 1
            y = self.bays[i : i + count].mean()
            i += count
            if rng.random() > density:
                continue
            primary = rng.choices(PAINTS, (9, 7, 4, 3, 2, 8))[0]
            tier = rng.choice((1, 2, 2, 3, 3, 4))
            start = rng.randint(0, len(shifts) // 3)
            stop = rng.randint(max(start + 1, len(shifts) * 2 // 3), len(shifts))
            for dx in shifts[start:stop]:
                if rng.random() < 0.09:
                    continue
                levels = max(1, min(4, tier + rng.choice((-1, 0, 0, 0, 1))))
                self.stack(
                    self.x + dx,
                    y,
                    40 if paired else 20,
                    [primary if rng.random() < 0.71 else rng.choice(PAINTS) for _ in range(levels)],
                )

    def cold_storage(self):
        # The western apron has a long clear sorting strip. Retain an
        # uninterrupted aisle between this service rack and the crane.
        # At the south end of T5 the service road crosses 2.1 m into the
        # survey rectangle. Keep the inspection ladder on the apron.
        cx = -self.w + 12.6
        for y in (self.bays[3:5].mean(), self.bays[-5:-3].mean()):
            reefer_walkway(self.parts, cx, y - 7.05, 6)
            for i in range(6):
                self.stack(cx + (i - 2.5) * 2.78, y, 40, ["warm_gray"] * 2)
        for x in (cx - 8.7, cx + 8.7):
            rectangle(self.parts, GOLD, x, 0, 0.13, 2 * self.h - 7, -0.019)
        for y in self.bays[5:-5]:
            for i in range(7):
                rectangle(self.parts, WHITE, cx + (i - 3) * 2.78, y, 0.09, 5.6, -0.018)

    def build(self):
        self.rng_offset = self.rng.randrange(8) / 8
        self.apron()
        rows = (-4.2, -1.56, 1.08) if self.g < 8 else (-8.05, -5.32, -2.59, 0.14, 2.87, 5.6)
        self.group(rows, 0.88)
        if self.area in ("T5", "H5"):
            self.cold_storage()
        for side in (-1, 1):
            if side < 0 and self.area in ("T5", "H5"):
                continue
            lanes = [side * (16.6 + j * 2.78) for j in range(6) if 18.3 + j * 2.78 < self.w]
            if lanes:
                self.group(lanes, 0.73)
        write_parts(self.stage, self.path, self.parts)
        if self.positions:
            instancer = UsdGeom.PointInstancer.Define(self.stage, self.path + "/VisualStacks")
            for feet in (20, 40):
                for tint in PAINTS:
                    name = f"C{feet}_{tint}"
                    proto = UsdGeom.Mesh.Define(self.stage, instancer.GetPath().AppendChild(name))
                    proto.GetPrim().GetReferences().AddInternalReference(
                        "/World/PortPopulation/Models/" + name
                    )
                    instancer.CreatePrototypesRel().AddTarget(proto.GetPath())
            instancer.CreatePositionsAttr(self.positions)
            instancer.CreateProtoIndicesAttr(self.types)
            now = Usd.TimeCode.Default()
            instancer.CreateExtentAttr(instancer.ComputeExtentAtTime(now, now))
        return len(self.positions)


def west_shelterbelt(stage):
    """Thicken the outer tree line while leaving both existing rest areas open."""
    planting = "/World/WaigaoqiaoReferenceFacilities/PublicSpaces/Planting_bark/Planting_bark"
    existing = np.asarray(UsdGeom.Mesh.Get(stage, planting).GetPointsAttr().Get())
    roots = existing[(existing[:, 0] < -830) & (existing[:, 2] < 0.3), :2]
    library = UsdGeom.PointInstancer.Get(stage, "/World/WaisiEnvironment/Shelterbelts")
    belt = UsdGeom.PointInstancer.Define(stage, ROOT + "/WestTrees")
    belt.AddRotateZOp(UsdGeom.XformOp.PrecisionDouble).Set(degrees(QUAY_ANGLE))
    for path in library.GetPrototypesRel().GetTargets():
        tree = UsdGeom.Xform.Define(stage, belt.GetPath().AppendChild(path.name))
        tree.GetPrim().GetReferences().AddInternalReference(path)
        belt.CreatePrototypesRel().AddTarget(tree.GetPath())
    types, points, scales, angles = [], [], [], []
    rng = Random(2298)

    def sapling(x, y, scale):
        if abs(y - 159.7) < 5 and abs(x + 869) < 5:
            return
        if np.any(np.sum((roots - (x, y)) ** 2, axis=1) < (3.1 * scale) ** 2):
            return
        types.append(rng.randrange(len(belt.GetPrototypesRel().GetTargets())))
        points.append((x, y, 0.2))
        scales.append((scale, scale, scale * rng.uniform(0.80, 1.15)))
        angle = rng.random() * pi
        angles.append(Gf.Quath(cos(angle), 0, 0, sin(angle)))

    for y0, y1 in ((4, 62), (105, 257), (321, 394)):
        for row in (-889, -884, -879, -842, -837):
            for y in range(y0, y1, 5):
                # A dense boundary screen and a lower, broken edge along the road.
                if rng.random() < (0.93 if row < -850 else 0.72):
                    sapling(
                        row + rng.uniform(-1.4, 1.4),
                        y + rng.uniform(-1.3, 1.3),
                        rng.uniform(0.8, 1.14) if row < -850 else rng.uniform(0.36, 0.74),
                    )
        for y in range(y0, y1, 7):
            for j in range(6):
                sapling(rng.uniform(-840, -835), y + rng.uniform(-2.3, 2.3), rng.uniform(0.13, 0.33))
    belt.CreatePositionsAttr(points)
    belt.CreateProtoIndicesAttr(types)
    belt.CreateScalesAttr(scales)
    belt.CreateOrientationsAttr(angles)
    now = Usd.TimeCode.Default()
    belt.CreateExtentAttr(belt.ComputeExtentAtTime(now, now))


def build():
    stage = Usd.Stage.Open(str(BASE), Usd.Stage.LoadNone)
    layer = Sdf.Layer.CreateAnonymous(OUTPUT.name)
    stage.GetSessionLayer().subLayerPaths = [
        layer.identifier,
        str(OUTPUT.with_name("waisi_yard_wear.usdc")),
        str(OUTPUT.with_name("waisi_environment.usdc")),
    ]
    with Usd.EditContext(stage, layer):
        zone = UsdGeom.Xform.Define(stage, ROOT)
        zone.GetPrim().SetDocumentation("Illustrative storage only, outside the dispatch inventory.")
        UsdGeom.Scope.Define(stage, ROOT + "/Looks")
        west_shelterbelt(stage)
        counts = {name: WestYard(stage, name).build() for name in AREAS}
    if stage.GetCompositionErrors() or not layer.Export(str(OUTPUT)):
        raise RuntimeError(f"Cannot compose {OUTPUT}")
    print(f"West yards: {counts}, {sum(counts.values())} display boxes")


if __name__ == "__main__":
    build()
