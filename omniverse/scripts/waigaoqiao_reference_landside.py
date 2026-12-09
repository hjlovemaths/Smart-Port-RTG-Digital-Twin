"""Port buildings and passenger-vehicle facilities from the registered A/C reference views.

The input boundaries are in quay-axis metres. Heights and architectural details
are visual estimates.
"""

from collections import defaultdict
from math import atan2, ceil, cos, degrees, floor, hypot, pi, radians, sin
from waigaoqiao_reference_entrances import pedestrian_entry


WALL = "#D0CDC2"
CONCRETE = "#A8A99D"
ROOF = "#55545D"
STEEL = "#758893"
GLASS = "#4F6D77"
ASPHALT = "#707274"
PAINT = "#E3E0CA"
BASE = 0.085


def lerp(a, b, amount):
    return tuple(x + amount * (y - x) for x, y in zip(a, b))


def length(a, b):
    return hypot(b[0] - a[0], b[1] - a[1])


def midpoint(ring):
    return tuple(sum(column) / len(ring) for column in zip(*ring))


def heading(a, b):
    return degrees(atan2(b[1] - a[1], b[0] - a[0]))


def scaled(ring, factor):
    center = midpoint(ring)
    return [lerp(center, point, factor) for point in ring]


class Quad:
    """Bilinear coordinates on a traced four-corner roof or parking surface."""

    def __init__(self, ring, long_edge=False):
        a, b, c, d = ring
        if long_edge and length(a, b) + length(c, d) < length(b, c) + length(d, a):
            a, b, c, d = b, c, d, a
        self.a, self.b, self.c, self.d = a, b, c, d
        self.width = (length(a, b) + length(c, d)) / 2
        self.depth = (length(a, d) + length(b, c)) / 2
        self.yaw = heading(self.at(0, 0.5), self.at(1, 0.5))

    def at(self, u, v):
        return lerp(lerp(self.a, self.b, u), lerp(self.d, self.c, u), v)


class DetailBatch:
    """Combine small repeated parts into a single mesh per color and facility."""

    def __init__(self):
        self.geometry = defaultdict(lambda: ([], []))

    def faces(self, color, vertices, faces):
        points, indices = self.geometry[color]
        start = len(points)
        points.extend(vertices)
        indices.extend(tuple(start + i for i in face) for face in faces)

    def box(self, color, p, base, width, depth, height, yaw=0):
        xx, yy = p
        a, b = cos(radians(yaw)), sin(radians(yaw))
        half_w, half_d = width / 2, depth / 2
        corners = [(-half_w, -half_d), (half_w, -half_d), (half_w, half_d), (-half_w, half_d)]
        vertices = [
            (xx + x * a - y * b, yy + x * b + y * a, z) for z in (base, base + height) for x, y in corners
        ]
        self.faces(
            color,
            vertices,
            [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)],
        )

    def bar(self, color, start, end, base, width, height):
        span = length(start, end)
        if span > 0.001:
            self.box(color, lerp(start, end, 0.5), base, span, width, height, heading(start, end))

    def write(self, scene, path):
        for color, (vertices, faces) in self.geometry.items():
            scene.mesh(f"{path}/Detail_{color[1:]}", vertices, faces, color)


def envelope(scene, name, ring, height, floors, roof=ROOF, base=BASE):
    """Use the traced ring for each wall, glazing band, and roof edge."""
    scene.prism(f"{name}/Facade", ring, base, height, WALL)
    scene.prism(f"{name}/RoofEdge", ring, height, height + 0.27, CONCRETE)
    scene.prism(f"{name}/Roof", ring, height + 0.27, height + 0.36, roof)
    batch = DetailBatch()
    area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1]))
    direction = 1 if area > 0 else -1
    for a, b in zip(ring, ring[1:] + ring[:1]):
        distance = length(a, b)
        outward = (direction * (b[1] - a[1]) / distance, direction * (a[0] - b[0]) / distance)
        count = max(1, floor((distance - 1.0) / 3.4))
        yaw = heading(a, b)
        glazing_width = min(2.75, (distance - 0.35) / count)
        if glazing_width < 0.5:
            continue
        for level in range(floors):
            sill = base + (height - base) * (level + 0.28) / floors
            for i in range(count):
                x, y = lerp(a, b, (i + 0.5) / count)
                glass_height = min(1.65, (height - base) / floors * 0.44)
                frame_center = (x + outward[0] * 0.12, y + outward[1] * 0.12)
                batch.box(
                    GLASS,
                    (x + outward[0] * 0.055, y + outward[1] * 0.055),
                    sill,
                    glazing_width,
                    0.085,
                    glass_height,
                    yaw,
                )
                batch.box("#788582", frame_center, sill - 0.085, glazing_width + 0.17, 0.24, 0.095, yaw)
                batch.box(
                    "#AAB4B0", frame_center, sill + glass_height, glazing_width + 0.12, 0.15, 0.075, yaw
                )
                batch.box("#839290", frame_center, sill, 0.065, 0.095, glass_height, yaw)
        # At full-port scale this fine parapet also preserves the outline of the E-shaped roof.
        batch.bar("#D4D3CB", a, b, height + 0.35, 0.20, 0.28)
    batch.write(scene, f"{name}/FacadeDetails")
    return height + 0.36


def solar_array(scene, name, ring, rooftop):
    frame = Quad(ring, long_edge=True)
    columns = max(1, floor((frame.width - 3.0) / 4.1))
    rows = max(1, floor((frame.depth - 2.0) / 2.15))
    cell_w, cell_d = (frame.width - 3.0) / columns, (frame.depth - 2.0) / rows
    batch = DetailBatch()
    for row in range(rows):
        v = (1.0 + (row + 0.5) * cell_d) / frame.depth
        for column in range(columns):
            u = (1.5 + (column + 0.5) * cell_w) / frame.width
            color = "#354761" if (row + 2 * column) % 5 else "#3E506D"
            batch.box(color, frame.at(u, v), rooftop + 0.035, cell_w - 0.12, cell_d - 0.12, 0.14, frame.yaw)
    batch.write(scene, f"{name}/SolarModules")


def roof_equipment(scene, name, ring, rooftop):
    frame = Quad(ring, long_edge=True)
    batch = DetailBatch()
    for u in (0.25, 0.35, 0.68):
        batch.box(STEEL, frame.at(u, 0.64), rooftop, 2.8, 1.6, 0.72, frame.yaw)
        for shift in (-0.65, 0.65):
            batch.box(
                "#535F63",
                frame.at(u + shift / frame.width, 0.64),
                rooftop + 0.72,
                0.92,
                1.16,
                0.06,
                frame.yaw,
            )
    batch.write(scene, f"{name}/RoofPlant")


def architectural_edges(scene, path, ring, height, industrial):
    """Carry each long elevation into a covered threshold and a modeled roof edge."""
    batch = DetailBatch()
    sides = list(zip(ring, ring[1:] + ring[:1]))
    winding = 1 if sum(a[0] * b[1] - a[1] * b[0] for a, b in sides) > 0 else -1
    for a, b in sides:
        span = length(a, b)
        if span < 4:
            continue
        ux, uy = (b[0] - a[0]) / span, (b[1] - a[1]) / span
        nx, ny = winding * uy, -winding * ux
        yaw = heading(a, b)

        def on(distance, projection):
            return (a[0] + distance * ux + projection * nx, a[1] + distance * uy + projection * ny)

        batch.bar("#888B83", on(0.05, 0.08), on(span - 0.05, 0.08), BASE, 0.22, 0.54)
        if span < 17:
            continue
        batch.bar("#777E7C", on(0.1, 0.15), on(span - 0.1, 0.15), height - 0.24, 0.34, 0.20)
        for i in range(1, max(2, round(span / (8.4 if industrial else 10.5)))):
            distance = i * span / max(2, round(span / (8.4 if industrial else 10.5)))
            batch.box("#AAAFA9", on(distance, 0.12), 0.63, 0.32, 0.32, height - 0.86, yaw)
        if not industrial:
            for floor_z in (3.55, 7.1):
                if floor_z < height - 1:
                    batch.bar("#D9D8CD", on(0.15, 0.30), on(span - 0.15, 0.30), floor_z, 0.72, 0.15)
        # Use a single outward-facing long elevation. Canopies stay within the forecourt.
        if span < 30 or ny > -0.72:
            continue
        if industrial:
            for i in range(1, 1 + max(1, int(span / 18))):
                distance = i * span / (max(1, int(span / 18)) + 1)
                batch.box("#596666", on(distance, 0.22), BASE, 4.6, 0.36, 4.1, yaw)
                for j in range(14):
                    batch.box("#A3ABA6", on(distance, 0.43), 0.15 + j * 0.27, 4.10, 0.085, 0.22, yaw)
                batch.box("#607877", on(distance, 1.23), 4.42, 5.7, 2.6, 0.22, yaw)
                for off in (-2.48, 2.48):
                    batch.box("#ACA16B", on(distance + off, 0.89), 0.12, 0.18, 0.19, 1.02, yaw)
        else:
            distance = 0.50 * span
            batch.box("#4F6768", on(distance, 0.18), BASE, 5.3, 0.40, 3.27, yaw)
            for off in (-1.75, 0, 1.75):
                batch.box("#ABB7B0", on(distance + off, 0.42), BASE, 0.09, 0.1, 3.26, yaw)
            batch.box("#E1DED0", on(distance, 1.55), 3.45, 10.2, 3.25, 0.46, yaw)
            batch.box("#707E79", on(distance, 1.55), 3.90, 10.4, 3.37, 0.12, yaw)
            for off in (-4.4, 4.4):
                batch.box("#686F6B", on(distance + off, 2.85), 0.18, 0.22, 0.22, 3.28, yaw)
            batch.box("#B5B2A8", on(distance, 1.45), 0.17, 10.6, 2.9, 0.12, yaw)
    batch.write(scene, f"{path}/ArchitecturalEdges")


CAR_COLORS = ("#D8D9D4", "#737C83", "#9DABA9", "#E5E2DA", "#4D6273", "#815659")


def parked_car(batch, p, yaw, seed):
    """Passenger cars as paint, glazed cabins, and dark wheel silhouettes."""
    a, b = cos(radians(yaw)), sin(radians(yaw))

    def local(x, y):
        return p[0] + a * x - b * y, p[1] + b * x + a * y

    paint = CAR_COLORS[seed % len(CAR_COLORS)]
    batch.box("#33383B", p, BASE + 0.19, 4.12, 1.65, 0.40, yaw)
    batch.box(paint, p, BASE + 0.50, 4.34, 1.78, 0.44, yaw)
    batch.box("#51656F", local(0.03, 0), BASE + 0.94, 2.37, 1.48, 0.51, yaw)
    batch.box(paint, local(0.10, 0), BASE + 1.45, 1.52, 1.38, 0.055, yaw)
    for side in (-0.86, 0.86):
        for axle in (-1.27, 1.27):
            batch.box("#33383B", local(axle, side), BASE + 0.14, 0.59, 0.18, 0.51, yaw)


def parking_rows(batch, frame, rows, seed, cross_aisle=False):
    count = max(1, floor((frame.width - 2.0) / 2.85))
    pitch = (frame.width - 2.0) / count
    half_depth = 2.35 / frame.depth
    for row, v in enumerate(rows):
        previous = None
        for i in range(count):
            # Reserve a continuous transverse aisle through every row at the driveway.
            left = (1.0 + i * pitch) / frame.width
            right = left + pitch / frame.width
            if cross_aisle and left < 0.5 + 5 / frame.width and right > 0.5 - 5 / frame.width:
                continue
            for u in ((right,) if previous == i - 1 else (left, right)):
                batch.bar(PAINT, frame.at(u, v - half_depth), frame.at(u, v + half_depth),
                          BASE + 0.038, 0.10, 0.015)
            batch.bar(PAINT, frame.at(left, v - half_depth), frame.at(right, v - half_depth),
                      BASE + 0.038, 0.10, 0.015)
            previous = i
            if (3 * i + row + seed) % 7 > 1:
                u = (1.0 + (i + 0.5) * pitch) / frame.width
                yaw = heading(frame.at(u, 0), frame.at(u, 1))
                parked_car(batch, frame.at(u, v), yaw, seed + row * 11 + i)


def parking_layout(frame):
    # Use the narrow end of the traced parcel to size rows and manoeuvring aisles.
    depth = min(length(frame.a, frame.d), length(frame.b, frame.c))
    modules = int(depth // 17)
    if not modules:
        return [2.95 / depth], [(1 + 5.4 / depth) / 2]
    ends = [i / modules for i in range(modules + 1)]
    return ([v for a, b in zip(ends, ends[1:]) for v in (a + 2.95/depth, b - 2.95/depth)],
            [(a + b) / 2 for a, b in zip(ends, ends[1:])])


def make_parking(scene, name, ring, covered=False):
    frame = Quad(ring, long_edge=True)
    scene.prism(f"{name}/Pavement", ring, BASE - 0.045, BASE + 0.035, ASPHALT)
    batch = DetailBatch()
    if covered:
        scene.prism(f"{name}/Canopy", ring, 3.83, 4.08, "#B3C0BA")
        columns = max(2, ceil(frame.width / 8.0))
        for v in (0.015, 0.985):
            batch.bar(STEEL, frame.at(0.012, v), frame.at(0.988, v), 3.59, 0.25, 0.24)
            for i in range(columns + 1):
                if abs(0.02 + 0.96 * i / columns - 0.5) * frame.width < 5:
                    continue
                batch.box(STEEL, frame.at(0.02 + 0.96 * i / columns, v), BASE, 0.22, 0.22, 3.62, frame.yaw)
        for i in range(columns + 1):
            u = 0.02 + 0.96 * i / columns
            batch.bar("#CFD4CF", frame.at(u, 0), frame.at(u, 1), 4.08, 0.09, 0.07)
    rows, _ = parking_layout(frame)
    parking_rows(batch, frame, rows, seed=3 if covered else 1, cross_aisle=True)
    batch.write(scene, f"{name}/ParkingDetails")


def curbside(scene, name, ring):
    scene.prism(f"{name}/Pavement", ring, BASE - 0.045, BASE + 0.035, ASPHALT)
    upper, lower = ring[: len(ring) // 2], list(reversed(ring[len(ring) // 2 :]))
    # The lane in the reference image follows the landward curve of the two long wings.
    drive_edge = [lerp(b, a, 1.0 + 5.8 / length(a, b)) for a, b in zip(upper, lower)]
    scene.prism(
        f"{name}/AccessLane", list(upper) + list(reversed(drive_edge)), BASE - 0.046, BASE + 0.03, ASPHALT
    )
    batch = DetailBatch()
    for i in range(len(upper) - 1):
        section = Quad((upper[i], upper[i + 1], lower[i + 1], lower[i]))
        parking_rows(batch, section, (0.50,), seed=2 * i)
    batch.write(scene, f"{name}/Spaces")


def court(scene, name, ring):
    frame = Quad(ring)
    scene.prism(f"{name}/Surface", ring, BASE - 0.04, BASE + 0.055, "#6DA69A")
    batch = DetailBatch()
    z = BASE + 0.055
    for mid in (0.25, 0.75):
        half_width = min(7.45 / frame.width, 0.23)
        half_len = min(13.95 / frame.depth, 0.475)
        u0, u1, v0, v1 = mid - half_width, mid + half_width, 0.5 - half_len, 0.5 + half_len
        for v in (v0, 0.5, v1):
            batch.bar(PAINT, frame.at(u0, v), frame.at(u1, v), z, 0.10, 0.012)
        for u in (u0, u1):
            batch.bar(PAINT, frame.at(u, v0), frame.at(u, v1), z, 0.10, 0.012)
        for v, sign in ((v0, 1), (v1, -1)):
            key = [
                frame.at(mid + du / frame.width, v + sign * dv / frame.depth)
                for du, dv in ((-2.45, 0), (2.45, 0), (2.45, 5.8), (-2.45, 5.8))
            ]
            scene.prism(
                f"{name}/PaintedKey_{int(mid * 100)}_{sign + 1}", key, z + 0.013, z + 0.023, "#AD8070"
            )
            post = frame.at(mid, v - sign * 0.65 / frame.depth)
            batch.box(STEEL, post, z, 0.12, 0.12, 3.22, frame.yaw)
            batch.box(
                "#E8E5D8", frame.at(mid, v + sign * 0.35 / frame.depth), z + 2.88, 1.8, 0.10, 1.02, frame.yaw
            )
            batch.bar(STEEL, post, frame.at(mid, v + sign * 0.35 / frame.depth), z + 3.10, 0.11, 0.12)
            hoop = frame.at(mid, v + sign * 0.65 / frame.depth)
            rim = [(hoop[0] + 0.225 * cos(i * pi / 6), hoop[1] + 0.225 * sin(i * pi / 6)) for i in range(12)]
            for a, b in zip(rim, rim[1:] + rim[:1]):
                batch.bar("#CD7648", a, b, z + 3.05, 0.038, 0.035)
        center = frame.at(mid, 0.5)
        circle = [(center[0] + 1.8 * cos(i * pi / 12), center[1] + 1.8 * sin(i * pi / 12)) for i in range(24)]
        for a, b in zip(circle, circle[1:] + circle[:1]):
            batch.bar(PAINT, a, b, z, 0.10, 0.012)
    batch.write(scene, f"{name}/CourtEquipment")


def tree(batch, point, size, seed):
    x, y = point
    batch.box("#736453", point, BASE, 0.28, 0.28, 2.4 * size)
    n = 9
    vertices = []
    for z, r in ((1.65, 0.85), (2.65, 1.55), (3.55, 1.16), (4.08, 0.39)):
        for i in range(n):
            angle = (i + 0.11 * seed) * 2 * pi / n
            radius = (1.0 + 0.09 * sin(i * 2 + seed)) * r * size
            vertices.append((x + radius * cos(angle), y + radius * sin(angle), BASE + size * z))
    faces = [tuple(reversed(range(n))), tuple(range(3 * n, 4 * n))]
    for level in range(3):
        for i in range(n):
            a = level * n + i
            b = level * n + (i + 1) % n
            faces.append((a, b, b + n, a + n))
    batch.faces(("#608267", "#536F5A", "#74906A")[seed % 3], vertices, faces)


def campus_planting(scene, data, path):
    # Row endpoints use the same four rooftop/court corners traced in the enlarged
    # satellite view. Negative and >1 values place the strips outside those footprints.
    rows = (
        # Footprint, first and last crowns (u, v), tree count, continuous planted bed.
        ("独栋小楼", (-0.282, -0.548), (-0.222, 1.231), 5, True),
        ("独栋小楼", (1.260, -0.546), (1.270, 1.034), 5, True),
        ("独栋小楼", (-0.196, 2.369), (1.234, 2.282), 9, True),
        ("光伏屋顶建筑", (0.367, 1.698), (0.909, 1.633), 7, False),
        ("光伏屋顶建筑", (-0.095, 2.466), (0.360, 2.333), 7, True),
        ("西翼长楼", (-0.123, 1.742), (0.282, 1.765), 6, True),
        ("西翼长楼", (0.444, 1.810), (0.949, 1.713), 7, True),
        ("东翼长楼", (0.365, 1.425), (0.709, 1.280), 4, True),
        ("室外球场", (1.194, -0.109), (1.179, 0.960), 6, True),
    )
    scene.group(path, "办公区树列与绿带")
    planting = DetailBatch()
    for row, (label, first, last, count, continuous) in enumerate(rows):
        frame = Quad(data[label])
        start, end = frame.at(*first), frame.at(*last)
        if continuous:
            planting.bar("#7A896E", start, end, BASE, 2.5, 0.16)
        for index in range(count):
            center = lerp(start, end, index / (count - 1))
            if not continuous:
                planting.box("#7A896E", center, BASE, 1.85, 1.85, 0.16, frame.yaw)
            seed = row * 11 + index
            tree(planting, center, 1.45 + (seed % 5) * 0.10, seed)
    planting.write(scene, path)


def build_landside(scene, data):
    site = "Landside"
    scene.group(site, "港建路沿线建筑及配套")

    def feature(key, label):
        path = f"{site}/{key}"
        scene.group(path, label)
        return path, data[label]

    for key, label, height, stories in (
        ("StreetOffice", "沿街办公楼", 12.4, 3),
        ("DetachedBuilding", "独栋小楼", 6.8, 2),
        ("WestWing", "西翼长楼", 10.8, 3),
        ("EastWing", "东翼长楼", 11.5, 3),
        ("SolarBuilding", "光伏屋顶建筑", 7.6, 2),
        ("SolarHall", "大跨光伏屋顶建筑", 10.5, 1),
        ("BlueRoofHall", "东侧蓝顶建筑", 7.3, 1),
    ):
        path, ring = feature(key, label)
        solar = key in ("SolarBuilding", "SolarHall")
        rooftop = envelope(scene, path, ring, height, stories, "#7295B9" if key == "BlueRoofHall" else ROOF)
        architectural_edges(scene, path, ring, height, key in ("SolarHall", "BlueRoofHall"))
        if key in ("DetachedBuilding", "SolarHall", "BlueRoofHall", "StreetOffice"):
            pedestrian_entry(scene, path + "/PersonnelDoor", ring, BASE + 0.14)
        if solar:
            solar_array(scene, path, ring, rooftop)
        elif key in ("WestWing", "EastWing", "DetachedBuilding"):
            roof_equipment(scene, path, ring, rooftop)

    path, ring = feature("CentralLink", "中部连廊")
    # The middle link is raised on columns. Its circular stair drum is visible in the overhead photo.
    link = Quad(ring)
    for i, (u, v) in enumerate(((0.10, 0.18), (0.90, 0.18), (0.10, 0.82), (0.90, 0.82))):
        scene.cylinder(f"{path}/Column_{i}", (*link.at(u, v), 1.85), 0.50, 3.7, CONCRETE)
    roof = envelope(scene, path, ring, 7.1, 1, base=3.65)
    center = link.at(0.70, 0.47)
    scene.cylinder(f"{path}/StairDrum", (*center, (roof + 2.4) / 2), 4.05, roof + 2.4, WALL, sides=24)
    scene.cylinder(f"{path}/DrumCap", (*center, roof + 2.52), 4.14, 0.24, ROOF, sides=24)

    for key, label, covered in (
        ("CoveredParking", "汽车停车场（带顶棚）", True),
        ("OpenLot", "露天停车场", False),
        # The eastern photo footprint lies within the mapped road surface.
    ):
        path, ring = feature(key, label)
        make_parking(scene, path, ring, covered)
    path, ring = feature("RoadsideParking", "沿路停车带")
    curbside(scene, path, ring)
    path, ring = feature("RecreationCourt", "室外球场")
    court(scene, path, ring)
    path, ring = feature("TurningCircle", "环形景观岛")
    scene.prism(f"{path}/Circulation", scaled(ring, 1.48), BASE - 0.048, BASE + 0.03, ASPHALT)
    scene.prism(f"{path}/Kerb", ring, BASE + 0.03, BASE + 0.22, CONCRETE)
    scene.prism(f"{path}/PlantingBed", scaled(ring, 0.974), BASE + 0.22, BASE + 0.25, "#849573")
    grove = DetailBatch()
    center = midpoint(ring)
    for i, p in enumerate(ring[::2]):
        tree(grove, lerp(center, p, 0.63), 0.80 + i * 0.025, i)
    grove.write(scene, path)
