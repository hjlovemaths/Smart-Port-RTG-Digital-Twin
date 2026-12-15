"""Rebuild the Waisi southern freight blocks and customs apron from the original site.

Run with Kit Python, NumPy, Pillow and Shapely 2.1. The decorative loads have
their own instancer and never enter the IECS stock or device directories.
"""

import json
from math import atan2, cos, degrees, pi, radians, sin
from random import Random

import numpy as np
import shapely as geo
from PIL import Image
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

from build_waigaoqiao_ground import GROUND_ROOT, LAND_OUTLINE, QUAY_ANGLE, quay_coordinates
from build_waigaoqiao_reference_facilities import FOOTPRINTS
from build_waisi_environment import mesh, trees
from build_waisi_quay_detail import BASE, SCENES, Parts, create_looks
from build_waisi_yard_wear import noise
from ship_yard_container_models import PAINTS
from waigaoqiao_pavement_font import lettering
from waigaoqiao_reference_customs_west import Footprint
from waigaoqiao_reference_landside import DetailBatch
from waisi_surfaces import natural_material


ROOT = "/World/WaisiSouth"
SITE = "/World/WaigaoqiaoReferenceFacilities"
PUBLIC = SITE + "/PublicSpaces"
OUTPUT = SCENES / "waisi_south.usdc"
FLOOR = 0.043
LOOKS = {
    "Stripe": ("D2CCAB", 0.88, 0.0),
    "White": ("D0D1C6", 0.85, 0.0),
    "Amber": ("E4AB41", 0.72, 0.10),
    "Rail": ("59676B", 0.48, 0.35),
    "Frame": ("354955", 0.50, 0.28),
    "Steel": ("A6AEAC", 0.46, 0.63),
    "Rubber": ("272B2C", 0.89, 0.02),
    "Lamp": ("BA3728", 0.32, 0.1),
    "Timber": ("A68055", 0.87, 0.0),
    "Crate": ("C49F71", 0.84, 0.0),
    "Wrap": ("BABBB1", 0.58, 0.07),
    "Teal": ("27756F", 0.47, 0.23),
}


def project(obj, mat, width, depth, yaw=0):
    xyz = np.asarray(obj.GetPointsAttr().Get())
    c, s = cos(yaw), sin(yaw)
    uv = xyz[:, :2] @ np.array([[c / width, -s / depth], [s / width, c / depth]])
    st = UsdGeom.PrimvarsAPI(obj).CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray, "vertex")
    st.SetInterpolation("vertex")
    if st.IsIndexed():
        st.BlockIndices()
    st.Set(Vt.Vec2fArray.FromNumpy(uv.astype(np.float32)))
    UsdShade.MaterialBindingAPI.Apply(obj.GetPrim()).Bind(mat)


def turf():
    """Bake fine grass with subtle mowing bands into a repeatable 22 m tile."""
    rng = np.random.default_rng(45)
    size = (1024, 1024)
    straw = noise(rng, size, (8, 11))
    grain = sum(amp * noise(rng, size, (n, n)) for amp, n in ((3, 17), (5, 58), (8, 275)))
    grain += 14 * rng.standard_normal(size, dtype=np.float32)
    grain += 2.3 * np.tanh(6 * np.cos(10 * np.pi * np.arange(size[1]) / size[1]))
    pixels = [95, 114, 75] + grain[..., None] * [1.0, 1.0, 0.8] + straw[..., None] * [7.0, 4.0, 3.0]
    folder = SCENES / "waisi_environment"
    folder.mkdir(exist_ok=True)
    Image.fromarray(np.clip(pixels, 0, 255).astype("uint8")).save(folder / "Turf.jpg", quality=93)


def campus_island(stage, planting):
    path = SITE + "/Landside/TurningCircle"
    lawn = UsdShade.Material.Get(stage, ROOT + "/Looks/Meadow")
    project(UsdGeom.Mesh.Get(stage, path + "/PlantingBed"), lawn, 22.0, 22.0)
    trunks = UsdGeom.Mesh.Get(stage, path + "/Detail_736453")
    centers = np.asarray(trunks.GetPointsAttr().Get()).reshape((-1, 8, 3)).mean(axis=1)
    for item in stage.GetPrimAtPath(path).GetChildren():
        if item.GetName().startswith("Detail_"):
            UsdGeom.Imageable(item).MakeInvisible()
    for i, (x, y, _) in enumerate(centers.tolist()):
        planting.append((x, y, 0.335, 0.65 + 0.074 * i))
    ring = UsdGeom.Mesh.Get(stage, path + "/PlantingBed").GetPointsAttr().Get()
    x, y = np.mean(ring, axis=0).tolist()[:2]
    for radius, count in ((3.5, 33), (9.8, 86)):
        for i in range(count):
            a = 2 * pi * i / count
            planting.append((x + radius * cos(a), y + radius * sin(a), 0.335, 0.143 + 0.02 * cos(4 * a)))
    planting.append((x, y, 0.335, 1.08))


def finish_grounds(stage):
    # All these Blender batches are already in the local quay frame.
    turf()
    for name, tile, period, tint in (
        ("Meadow", "Turf", 22, (1.0, 1.0, 1.0)),
        ("Perimeter_verges", "Turf", 29, (0.79, 0.82, 0.85)),
        ("Bioswale_planting", "Turf", 12, (0.64, 0.76, 0.65)),
        ("Service_aprons", "Paving", 19, (0.90, 0.93, 0.96)),
        ("Port_service_pavement", "Paving", 24, (0.92, 0.96, 1.0)),
        ("Pedestrian_paving", "Paving", 7, (1.02, 1.02, 1.02)),
        ("Gravel_shoulders", "Paving", 35, (0.49, 0.54, 0.49)),
    ):
        mat = natural_material(stage, ROOT + "/Looks/" + name, tile, tint)
        project(UsdGeom.Mesh.Get(stage, f"{PUBLIC}/{name}/{name}"), mat, period, period, -0.064)
    concrete = UsdShade.Material.Get(stage, "/World/_materials/WaisiSlabs")
    for path in (
        "WesternService/VehicleStorage/Pavement",
        "Customs/InspectionHall/NorthPositions/Apron",
        "Customs/InspectionHall/SouthPositions/Apron",
        "Landside/OpenLot/Pavement",
    ):
        project(UsdGeom.Mesh.Get(stage, SITE + "/" + path), concrete, 47, 18, -0.061)

    # The first seven vertices form the original trunk's base ring.
    # A tree has one trunk and six branches of two rings.
    bark = UsdGeom.Mesh.Get(stage, PUBLIC + "/Planting_bark/Planting_bark")
    trunk = np.asarray(bark.GetPointsAttr().Get()).reshape((-1, 7, 2, 7, 3))[:, 0].mean(2)
    if not np.allclose(trunk[:, 0, 2], 0.18, atol=0.01):
        raise ValueError("Recheck the planting centres on the exported site")
    for item in stage.GetPrimAtPath(PUBLIC).GetChildren():
        if item.GetName().startswith(
            ("Planting_foliage", "Planting_bark", "Planting_sage", "Reference_storage_", "Backlot_")
        ):
            UsdGeom.Imageable(item).MakeInvisible()
    rng = Random(2019)
    planting = []
    for (x, y, z), top in trunk.tolist():
        size = float(top[2]) / 4.3
        planting.append((x, y, z, size * rng.uniform(0.71, 0.90)))
        for i in range(rng.randrange(2, 6)):
            a = 2 * pi * i / 5 + rng.uniform(-0.47, 0.47)
            planting.append((x + 1.27 * cos(a), y + 1.27 * sin(a), z, rng.uniform(0.093, 0.182)))
    campus_island(stage, planting)
    # A windbreak follows the outside of the landward boundary. Its grade
    # matches the lower background plain rather than the terminal apron.
    (x0, y0), (x1, y1) = sorted(sorted(LAND_OUTLINE, key=lambda p: p[1])[:2])
    for x in range(x0 + 5, x1 - 5, 5):
        y = y0 + (y1 - y0) * (x - x0) / (x1 - x0)
        for row in (6, 13, 22):
            if rng.random() < 0.73 and abs(x - 260) > 20 and abs(x + 264) > 16:
                planting.append(
                    (
                        x + rng.uniform(-1.0, 1.0),
                        y - row + rng.uniform(-1.0, 1.0),
                        -0.6,
                        rng.uniform(0.57, 1.29),
                    )
                )
    trees(stage, planting, ROOT)


def road_reserve(stage):
    """Keep clear of the actual road polygons, high masts and yard code panels."""
    ground = Usd.Stage.Open(str(SCENES / "waigaoqiao_ground.usdc"))
    cache = UsdGeom.XformCache()
    reserve = []
    for prim in ground.GetPrimAtPath(GROUND_ROOT + "/Roads").GetChildren():
        obj = UsdGeom.Mesh(prim)
        pose = cache.GetLocalToWorldTransform(prim)
        points = np.array([quay_coordinates(pose.Transform(p)[:2]) for p in obj.GetPointsAttr().Get()])
        faces = np.split(
            points[np.asarray(obj.GetFaceVertexIndicesAttr().Get())],
            np.cumsum(obj.GetFaceVertexCountsAttr().Get())[:-1],
        )
        for face in faces:
            if face[:, 1].min() < -350 and face[:, 0].min() < 265 and face[:, 0].max() > -550:
                reserve.append(geo.Polygon(face).buffer(0))
    for group in ("Road", "Yard"):
        for lamp in stage.GetPrimAtPath(SITE + "/Lighting/" + group).GetChildren():
            pos = cache.GetLocalToWorldTransform(lamp).ExtractTranslation()
            x, y = quay_coordinates(pos[:2])
            if y < -350:
                reserve.append(geo.Point(x, y).buffer(1.3))
    return geo.union_all(reserve).buffer(0.52, quad_segs=3)


def orientation(yaw):
    angle = radians(yaw) * 0.5
    return Gf.Quath(cos(angle), 0, 0, sin(angle))


class Cargo:
    def __init__(self, stage):
        self.stage = stage
        self.rng = Random(7341)
        self.positions, self.rotations, self.paints = [], [], []
        self.markings = DetailBatch()
        self.reserve = road_reserve(stage)

    def stack(self, x, y, z, yaw, feet, count):
        # ISO boxes in the source model have their long dimension on Y.
        base = self.rng.choices(range(6), (10, 11, 4, 4, 2, 8))[0]
        for level in range(count):
            self.positions.append((x, y, z + level * 2.591))
            self.rotations.append(orientation(yaw))
            shade = base if self.rng.random() < 0.61 else self.rng.randrange(6)
            self.paints.append(shade + (6 if feet == 40 else 0))

    def write(self):
        inst = UsdGeom.PointInstancer.Define(self.stage, ROOT + "/VisualCargo")
        for feet in (20, 40):
            for tint in PAINTS:
                name = f"C{feet}_{tint}"
                proto = UsdGeom.Mesh.Define(self.stage, inst.GetPath().AppendChild(name))
                proto.GetPrim().GetReferences().AddInternalReference("/World/PortPopulation/Models/" + name)
                inst.CreatePrototypesRel().AddTarget(proto.GetPath())
        inst.CreatePositionsAttr(self.positions)
        inst.CreateOrientationsAttr(self.rotations)
        inst.CreateProtoIndicesAttr(self.paints)
        now = Usd.TimeCode.Default()
        inst.CreateExtentAttr(inst.ComputeExtentAtTime(now, now))
        for key, data in self.markings.geometry.items():
            obj = mesh(self.stage, ROOT + "/Mark_" + key, *data)
            mat = UsdShade.Material.Get(self.stage, ROOT + "/Looks/" + key)
            UsdShade.MaterialBindingAPI.Apply(obj.GetPrim()).Bind(mat)

    def block(self, code, fill, max_height):
        yard = self.stage.GetPrimAtPath("/World/PortMapData/Yard_" + code)
        corners = yard.GetAttribute("iecs:bayCornersENU").Get()
        hull = geo.MultiPoint([quay_coordinates(p) for p in corners]).convex_hull
        frame = Footprint(list(hull.minimum_rotated_rectangle.exterior.coords)[:-1])
        yaw = degrees(atan2(frame.uy, frame.ux))
        edge = hull.buffer(-0.09).difference(self.reserve)
        triangles = geo.get_parts(geo.constrained_delaunay_triangles(edge))
        points = [(x, y, FLOOR) for t in triangles for x, y in list(t.exterior.coords)[:3]]
        obj = mesh(
            self.stage,
            f"{ROOT}/Hardstand_{code}",
            points,
            [(i, i + 2, i + 1) for i in range(0, len(points), 3)],
        )
        obj.CreateDoubleSidedAttr(True)
        slab = UsdShade.Material.Get(self.stage, "/World/_materials/WaisiSlabs")
        project(obj, slab, 51.5, 19.0, radians(yaw))

        # Fit banks along the long axis of the lot, including the broad
        # transverse 72 lot. Leave an access aisle between the banks.
        margin = 3.7 if code == "72" else 1.52
        span = frame.width - 2 * margin
        banks = max(1, round(span / 19))
        gap = 6.7
        rows = min(7, int((span - gap * (banks - 1)) / banks / 2.79))
        pitch = (span + gap) / banks
        xmin, xmax = -frame.length / 2, frame.length / 2
        clear = edge.buffer(-0.55)
        geo.prepare(clear)

        def xy(x, y):
            return frame.point(x, y, 0)[:2]

        def line(x, y, stop, thickness, color):
            self.markings.bar(color, xy(x, y), xy(stop, y), FLOOR + 0.007, thickness, 0.002)

        for bank in range(banks):
            mid = (bank - 0.5 * (banks - 1)) * pitch
            for side in (-1, 1):
                y = mid + side * rows * 1.395
                for i in range(1, int(frame.length / 6.45) - 1):
                    start = xmin + i * 6.45
                    if edge.contains(geo.LineString([xy(start, y), xy(start + 6.28, y)])):
                        line(start, y, start + 6.28, 0.12, "Stripe")
            x = xmin + (7 if code != "72" else 5)
            group = 0
            while x < xmax - 9:
                if group and group % 6 == 0:
                    x += 6.45
                feet = 40 if self.rng.random() < 0.76 else 20
                length = 12.192 if feet == 40 else 6.058
                center = x + length / 2
                if center + length / 2 > xmax - 2:
                    break
                group += 1
                x += 12.9 if feet == 40 else 6.45
                busy = self.rng.random() < fill
                height = self.rng.randint(1, max_height)
                for row in range(rows):
                    y = mid + (row - 0.5 * (rows - 1)) * 2.79
                    ring = [
                        xy(center + i * length / 2, y + j * 1.219)
                        for i, j in ((-1, -1), (1, -1), (1, 1), (-1, 1))
                    ]
                    if not clear.contains(geo.Polygon(ring)):
                        continue
                    for i, p in enumerate(ring):
                        for neighbor in (ring[i - 1], ring[(i + 1) % 4]):
                            end = tuple(
                                a + 0.39 * (b - a) / np.hypot(neighbor[0] - p[0], neighbor[1] - p[1])
                                for a, b in zip(p, neighbor)
                            )
                            self.markings.bar("White", p, end, FLOOR + 0.005, 0.09, 0.002)
                    if busy and self.rng.random() < 0.84:
                        levels = max(1, min(max_height, height + self.rng.choice((-1, 0, 0, 1))))
                        self.stack(
                            *xy(center, y), FLOOR + 0.007, yaw + self.rng.choice((-90, 90)), feet, levels
                        )
            if bank == 0:
                for quad in lettering(code, 1.38):
                    self.markings.faces(
                        "White",
                        [(*xy(xmax - 1.92 + u, mid + v), FLOOR + 0.01) for u, v in quad],
                        [(0, 1, 2, 3)],
                    )


def bogie():
    """Uncoupled skeletal trailer, with rear facing the loading platform."""
    body = Parts()
    body.box("Frame", (0, 0, 0.83), (1.15, 12.13, 0.30))
    for longitudinal in (-0.97, 0.97):
        body.box("Rail", (longitudinal, 0, 0.963), (0.17, 12.15, 0.19))
        body.box("Steel", (longitudinal, 1.85, 0.54), (0.15, 0.15, 0.88))
        body.box("Frame", (longitudinal, 1.85, 0.065), (0.36, 0.36, 0.13))
        for z in (0.45, 0.67):
            body.box("Steel", (longitudinal, -0.18, z), (0.06, 3.22, 0.084))
        for y in (-5.95, 5.95):
            body.box("Amber", (longitudinal, y, 1.035), (0.43, 0.24, 0.07))
    for axle in (-4.44, -3.38, -2.32):
        body.turned("Frame", (0, axle, 0.476), [(-1, 0.096), (1, 0.096)], 8, axis=0)
        for x in (-0.945, 0.945):
            body.turned(
                "Rubber",
                (x, axle, 0.476),
                [(-0.244, 0.43), (-0.21, 0.476), (0.21, 0.476), (0.244, 0.43)],
                18,
                axis=0,
            )
            body.turned("Steel", (x, axle, 0.476), [(-0.25, 0.276), (0.25, 0.276)], 16, axis=0)
            body.turned("Frame", (x, axle, 0.476), [(-0.27, 0.134), (0.27, 0.134)], 12, axis=0)
    for y in (-5.98, -1, 2, 5.98):
        body.box("Teal", (0, y, 0.9), (2.43, 0.20, 0.33))
    body.box("Rail", (0, -5.7, 0.412), (2.31, 0.17, 0.15))
    for x in (-0.8, 0.8):
        body.box("Lamp", (x, -6.089, 0.86), (0.39, 0.04, 0.15))
    return body


def forklift():
    unit = Parts()
    unit.box("Amber", (0, -0.36, 0.58), (1.32, 2.04, 0.78), 0.14)
    unit.box("Frame", (0, -0.56, 1.02), (1.2, 1.45, 0.18))
    unit.box("Rubber", (0, -0.51, 1.37), (0.55, 0.16, 0.57))
    unit.box("Rubber", (0, -0.25, 1.18), (0.52, 0.56, 0.13))
    unit.box("Rail", (0, 0.35, 1.30), (0.62, 0.25, 0.48))
    for x in (-0.55, 0.55):
        for y in (-0.94, 0.56):
            unit.box("Frame", (x, y, 1.56), (0.076, 0.084, 1.53))
            radius = 0.31 if y < 0 else 0.42
            unit.turned("Rubber", (x, y, radius), [(-0.18, radius), (0.18, radius)], 14, axis=0)
            unit.turned("Steel", (x, y, radius), [(-0.19, 0.17), (0.19, 0.17)], 10, axis=0)
        unit.box("Frame", (x * 0.79, 0.96, 1.44), (0.16, 0.15, 2.65))
        unit.box("Rail", (x * 0.68, 1.13, 0.46), (0.12, 0.12, 0.74))
        unit.box("Frame", (x * 0.68, 1.65, 0.11), (0.125, 1.25, 0.068))
    unit.box("Frame", (0, 0.96, 2.71), (1.0, 0.16, 0.135))
    unit.box("Amber", (0, -0.19, 2.35), (1.32, 1.69, 0.14), 0.12)
    unit.box("Amber", (0, -0.79, 2.52), (0.14, 0.14, 0.21), 0.03)
    return unit


def pallets(parts, frame, x, y, z, rng):
    for i in range(3):
        for j in range(rng.randint(1, 3)):
            dx, dy = x + 1.46 * i, y + 1.3 * j
            h = rng.choice((0.75, 1.12, 1.44))
            wood = rng.choice(("Crate", "Wrap"))
            for shift in (-0.42, 0.0, 0.42):
                parts.box(frame, "Timber", dx + shift, dy, z, 0.13, 1.0, 0.12)
            parts.box(frame, "Crate", dx, dy, z + 0.12, 1.2, 1.0, 0.045)
            parts.box(frame, wood, dx, dy, z + 0.165, 1.16, 0.96, h)
            for shift in (-0.32, 0.32):
                parts.box(frame, "Teal", dx + shift, dy, z + 0.162, 0.038, 0.972, h + 0.011)
            parts.box(frame, "White", dx + 0.08, dy - 0.487, z + 0.48, 0.18, 0.014, 0.13)


def equipment(stage, name, model, placements):
    inst = UsdGeom.PointInstancer.Define(stage, ROOT + "/" + name)
    proto = str(inst.GetPath()) + "/Model"
    model.emit(stage, proto, ROOT, LOOKS)
    inst.CreatePrototypesRel().AddTarget(proto)
    inst.CreatePositionsAttr([p[:3] for p in placements])
    inst.CreateProtoIndicesAttr([0] * len(placements))
    inst.CreateOrientationsAttr([orientation(p[3]) for p in placements])
    now = Usd.TimeCode.Default()
    inst.CreateExtentAttr(inst.ComputeExtentAtTime(now, now))


def trailer_lot(cargo, trailers):
    """Two banks of chassis between block 72 and the south gate, with a through aisle."""
    rng = Random(171)
    markings = cargo.markings
    for row, y in enumerate((-698.0, -735.0)):
        for i in range(22):
            x = 95.0 + 4.32 * i
            shift = (x - 135) * -0.064
            near, far = y + shift - 6.9, y + shift + 6.9
            markings.bar("White", (x - 0.44, near), (x + 0.44, far), 0.058, 0.107, 0.005)
            if i == 21:
                break
            yaw = -3.65 + row * 180
            cx, cy = x + 2.16, y + shift - 0.14
            if rng.random() < 0.68:
                trailers.append((cx, cy, 0.052, yaw))
                if rng.random() < 0.47:
                    cargo.stack(cx, cy, 1.122, yaw, 40, 1)
            dy = (2 * row - 1) * 6.68
            markings.box("Rail", (cx + dy * 0.064, cy + dy), 0.052, 2.66, 0.25, 0.17, -3.65)
            for side in (-0.85, 0.85):
                markings.box(
                    "Amber", (cx + dy * 0.064 + side, cy + dy - side * 0.064), 0.223, 0.37, 0.24, 0.008, -3.65
                )
    for x in range(89, 188, 7):
        y = -717.0 - 0.064 * (x - 135)
        markings.bar("Stripe", (x, y), (x + 3, y - 0.192), 0.061, 0.13, 0.002)


def inspections(stage, cargo, footprints):
    from waigaoqiao_reference_customs_west import Parts as Crates

    trailers, forklifts = [], []
    platforms = Crates()
    hall = Footprint(footprints["海关查验平台"])
    for sign, side, stops in (
        (1, "北", (3, 7, 8, 13, 17, 24, 29, 31, 32, 35)),
        (-1, "南", (2, 6, 12, 13, 16, 25, 26, 33, 36)),
    ):
        lane = Footprint(footprints["海关查验平台" + side + "侧车位"])
        yaw = degrees(atan2(lane.uy, lane.ux)) + (180 if sign < 0 else 0)
        for i in stops:
            x = (i - 0.5) * (lane.length - 0.40) / 38 - lane.length / 2
            place = lane.point(x, sign * (6.58 - lane.width / 2), 0.085)
            trailers.append((*place, yaw))
            if i not in (7, 25, 32):
                cargo.stack(place[0], place[1], 1.155, yaw, 40, 1)
    for x in (-79, -68, -53, -42, -26, -17, 3, 14, 18, 31, 43, 60, 73):
        for y in (-13.0, 9.0):
            pallets(platforms, hall, x, y, 1.05, cargo.rng)
    for x, y, turn in ((-73, -5, 33), (-25, 5, 154), (35, -7, -69), (65, 5, 102)):
        forklifts.append((*hall.point(x, y, 1.05), turn))
    for key in ("1号棚", "2号棚", "查验平台"):
        base = Footprint(footprints[key])
        z = 1.1 if key == "查验平台" else 0.18
        for x in (-8, -3, 4):
            pallets(platforms, base, x, -2.0, z, cargo.rng)
        if z < 1:
            forklifts.append((*base.point(3.0, 4.6, z), 82))
    trailer_lot(cargo, trailers)
    equipment(stage, "Chassis", bogie(), trailers)
    equipment(stage, "Forklifts", forklift(), forklifts)
    for name, (points, faces) in platforms.materials.items():
        obj = mesh(stage, ROOT + "/Pallets_" + name, points, faces)
        mat = UsdShade.Material.Get(stage, ROOT + "/Looks/" + name)
        UsdShade.MaterialBindingAPI.Apply(obj.GetPrim()).Bind(mat)


def build():
    stage = Usd.Stage.Open(str(BASE), Usd.Stage.LoadNone)
    layer = Sdf.Layer.CreateAnonymous(OUTPUT.name)
    stage.GetSessionLayer().subLayerPaths = [layer.identifier, str(SCENES / "waisi_yard_wear.usdc")]
    footprints = json.loads(FOOTPRINTS.read_text(encoding="utf8"))["footprints"]
    with Usd.EditContext(stage, layer):
        root = UsdGeom.Xform.Define(stage, ROOT)
        root.AddRotateZOp(UsdGeom.XformOp.PrecisionDouble).Set(degrees(QUAY_ANGLE))
        root.GetPrim().SetDocumentation(
            "Static demonstration cargo and equipment outside dispatch inventory."
        )
        create_looks(stage, ROOT, LOOKS)
        finish_grounds(stage)
        cargo = Cargo(stage)
        for code, fill, height in (
            ("S1", 0.91, 4),
            ("SA", 0.86, 4),
            ("S2", 0.48, 2),
            ("2P", 0.68, 3),
            ("2Q", 0.79, 4),
            ("2R", 0.92, 4),
            ("2S", 0.83, 4),
            ("2T", 0.59, 3),
            ("WL", 0.30, 2),
            ("72", 0.80, 4),
        ):
            cargo.block(code, fill, height)
        inspections(stage, cargo, footprints)
        cargo.write()
    if stage.GetCompositionErrors() or not layer.Export(str(OUTPUT)):
        raise RuntimeError(f"Failed to compose {OUTPUT.name}")
    print(f"{len(cargo.positions)} display boxes in {OUTPUT}")


if __name__ == "__main__":
    build()
