"""Model the buildings south of yard 2T and the western service parcels."""

from collections import defaultdict
from math import atan2, ceil, cos, degrees, hypot, pi, sin, sqrt
from random import Random
from waigaoqiao_reference_entrances import pedestrian_entry


PAVING = "#B7B6AD"
CONCRETE = "#ABAAA0"
WALL = "#D8D7C9"
STEEL = "#687477"
GLASS = "#506B79"
BLUE = "#578AB5"
CHARCOAL = "#55565B"
LINE = "#E9E7DA"


class Footprint:
    """Metre-based axes parallel and perpendicular to the longest facade."""

    def __init__(self, ring):
        segments = [(b[0] - a[0], b[1] - a[1]) for a, b in zip(ring, ring[1:] + ring[:1])]
        dx, dy = max(segments, key=lambda v: hypot(*v))
        scale = hypot(dx, dy)
        sign = 1 if (dx if abs(dx) >= abs(dy) else dy) >= 0 else -1
        self.ux, self.uy = sign * dx / scale, sign * dy / scale
        local = [(self.ux * x + self.uy * y, -self.uy * x + self.ux * y) for x, y in ring]
        xs, ys = zip(*local)
        self.length = max(xs) - min(xs)
        self.width = max(ys) - min(ys)
        self.ox = (max(xs) + min(xs)) / 2
        self.oy = (max(ys) + min(ys)) / 2
        self.ring = [(x - self.ox, y - self.oy) for x, y in local]

    def point(self, x, y, z):
        x, y = x + self.ox, y + self.oy
        return self.ux * x - self.uy * y, self.uy * x + self.ux * y, z

    def transverse_span(self, x):
        edges = zip(self.ring, self.ring[1:] + self.ring[:1])
        hits = [
            a[1] + (b[1] - a[1]) * (x - a[0]) / (b[0] - a[0])
            for a, b in edges
            if min(a[0], b[0]) <= x < max(a[0], b[0])
        ]
        return min(hits), max(hits)


class Elevation:
    """Straight wall-edge coordinates. Positive offsets lie outside the facade."""

    def __init__(self, start, end, winding):
        ax, ay = start
        bx, by = end
        self.span = hypot(bx - ax, by - ay)
        self.ux, self.uy = (ax - bx) * winding / self.span, (ay - by) * winding / self.span
        self.center = ((ax + bx) / 2, (ay + by) / 2)
        self.entry_x = -winding * (0.22 if self.span > 17 else 0.05) * self.span

    def point(self, x, y, z):
        return (self.center[0] + self.ux * x - self.uy * y, self.center[1] + self.uy * x + self.ux * y, z)


class Parts:
    """Batch repeated static details into one mesh for each material."""

    def __init__(self):
        self.materials = defaultdict(lambda: ([], []))

    def add(self, color, vertices, faces):
        pts, indices = self.materials[color]
        start = len(pts)
        pts.extend(vertices)
        indices.extend([[start + i for i in face] for face in faces])

    def box(self, frame, color, x, y, z, length, width, height):
        vertices = [
            frame.point(x + a * length / 2, y + b * width / 2, z + c * height)
            for c in (0, 1)
            for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))
        ]
        self.add(
            color,
            vertices,
            [(3, 2, 1, 0), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)],
        )

    def cross_member(self, frame, x, a, b, gauge):
        """A square-section member between two points on a transverse steel frame."""
        dy, dz = b[0] - a[0], b[1] - a[1]
        length = hypot(dy, dz)
        ny, nz = -dz * gauge / (2 * length), dy * gauge / (2 * length)
        vertices = [
            frame.point(x + side * gauge / 2, y + t * ny, z + t * nz)
            for y, z in (a, b)
            for side, t in ((-1, -1), (-1, 1), (1, 1), (1, -1))
        ]
        self.add(
            STEEL,
            vertices,
            [(3, 2, 1, 0), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)],
        )

    def write(self, scene, path):
        for color, (vertices, faces) in self.materials.items():
            scene.mesh(f"{path}/Detail_{color[1:]}", vertices, faces, color)


def runs(start, stop, count):
    """Centres of equally spaced openings, trees or vehicles."""
    return [start + (i + 0.5) * (stop - start) / count for i in range(count)]


def pitched_roof(parts, frame, roof, eave, rise):
    """Fold the actual mapped outline at its ridge, preserving inset loading bays."""

    def top(y):
        return eave + 0.19 + rise * (1 - abs(y) / (frame.width / 2))

    def projected(edge, y):
        (ax, ay), (bx, by) = edge
        return ax + (bx - ax) * (y - ay) / (by - ay)

    ring = frame.ring
    edges = list(zip(ring, ring[1:] + ring[:1]))
    edge_face = (0, 1, 2, 3) if sum(a[0] * b[1] - b[0] * a[1] for a, b in edges) > 0 else (3, 2, 1, 0)
    levels = sorted({0.0, *(y for _, y in ring)})
    for bottom, upper in zip(levels, levels[1:]):
        if upper - bottom < 0.0005:
            continue
        mid = (upper + bottom) / 2
        active = sorted(
            (e for e in edges if min(e[0][1], e[1][1]) < mid < max(e[0][1], e[1][1])),
            key=lambda e: projected(e, mid),
        )
        for left, right in zip(active[::2], active[1::2]):
            strip = [
                (projected(left, bottom), bottom),
                (projected(right, bottom), bottom),
                (projected(right, upper), upper),
                (projected(left, upper), upper),
            ]
            outline = []
            for pt in strip:
                if not outline or hypot(pt[0] - outline[-1][0], pt[1] - outline[-1][1]) > 0.0005:
                    outline.append(pt)
            if (
                len(outline) > 1
                and hypot(outline[0][0] - outline[-1][0], outline[0][1] - outline[-1][1]) < 0.0005
            ):
                outline.pop()
            if len(outline) >= 3:
                vertices = [frame.point(x, y, top(y)) for x, y in outline]
                parts.add(roof, vertices, [tuple(range(len(vertices)))])
    # The eave and gable returns meet the wall heads around the traced perimeter.
    for a, b in edges:
        points = [a, b]
        if a[1] * b[1] < 0:
            f = -a[1] / (b[1] - a[1])
            points.insert(1, (a[0] + f * (b[0] - a[0]), 0))
        for (x0, y0), (x1, y1) in zip(points, points[1:]):
            parts.add(
                roof,
                [
                    frame.point(x0, y0, eave - 0.04),
                    frame.point(x1, y1, eave - 0.04),
                    frame.point(x1, y1, top(y1)),
                    frame.point(x0, y0, top(y0)),
                ],
                [edge_face],
            )
    ridge = sorted(projected(e, 0) for e in edges if min(e[0][1], e[1][1]) < 0 <= max(e[0][1], e[1][1]))
    for a, b in zip(ridge[::2], ridge[1::2]):
        parts.box(frame, STEEL, (a + b) / 2, 0, top(0), b - a, 0.24, 0.09)
    for x in runs(-frame.length * 0.49, frame.length * 0.49, max(2, round(frame.length / 3))):
        lo, hi = frame.transverse_span(x)
        for start, end in ((lo, min(0, hi)), (max(0, lo), hi)):
            if end - start < 0.2:
                continue
            quad = [
                frame.point(x + dx, y, top(y) + 0.012)
                for dx, y in ((-0.045, start), (0.045, start), (0.045, end), (-0.045, end))
            ]
            parts.add(STEEL, quad, [(0, 1, 2, 3)])


def canopy(scene, path, name, ring, eave, roof, deck_height):
    scene.group(path, name)
    scene.prism(path + "/LoadingDeck", ring, 0.04, deck_height, CONCRETE)
    frame, parts = Footprint(ring), Parts()
    positions = runs(-frame.length / 2, frame.length / 2, max(3, ceil(frame.length / 9.5)))
    rise = min(1.65, frame.width * 0.052)
    pairs = list(zip(ring, ring[1:] + ring[:1]))
    winding = 1 if sum(a[0] * b[1] - b[0] * a[1] for a, b in pairs) > 0 else -1
    for a, b in pairs:
        if a == b:
            continue
        edge = Elevation(a, b, winding)
        if abs(edge.ux * frame.ux + edge.uy * frame.uy) > 0.85 and edge.span > 3:
            parts.box(edge, "#A1A6A2", 0, -0.85, eave - 0.48, edge.span, 0.40, 0.48)
    for x in positions:
        chord = eave - 0.88
        left, right = frame.transverse_span(x)
        left, right = left + 0.85, right - 0.85
        parts.box(frame, STEEL, x, (left + right) / 2, chord, 0.24, right - left + 0.38, 0.16)
        for y in (left, right):
            parts.box(frame, "#959B94", x, y, deck_height, 0.66, 0.66, 0.20)
            parts.box(frame, STEEL, x, y, deck_height, 0.32, 0.32, eave - deck_height)
            parts.box(frame, "#C3A664", x, y, deck_height + 0.25, 0.35, 0.35, 0.28)
            parts.cross_member(frame, x, (y, eave - 0.06), (0, eave + rise - 0.08), 0.18)
            parts.cross_member(frame, x, (y * 0.5, eave + rise * 0.52 - 0.13), (0, chord + 0.12), 0.12)
            parts.cross_member(frame, x, (y * 0.5, eave + rise * 0.52 - 0.13), (y, chord + 0.12), 0.12)
            parts.cross_member(frame, x, (y, eave - 1.8), (y * 0.83, chord + 0.11), 0.12)
    pitched_roof(parts, frame, roof, eave, rise)
    parts.write(scene, path)


def flat_roof_plant(parts, frame, ring, roof_level):
    """Low plant enclosures sit inside the roof, including on stepped footprints."""
    for x in runs(-frame.length * 0.34, frame.length * 0.34, max(1, round(frame.length / 30))):
        y = 0
        if not inside_with_margin(*frame.point(x, y, 0)[:2], ring, 1.7):
            continue
        parts.box(frame, "#949995", x, y, roof_level, 2.8, 1.9, 0.20)
        parts.box(frame, "#C3C7BD", x, y, roof_level + 0.2, 2.38, 1.52, 0.78)
        for j in range(5):
            parts.box(frame, STEEL, x - 0.84 + j * 0.42, y, roof_level + 0.98, 0.15, 1.15, 0.035)


def glazed_bay(parts, edge, x, sill, width, height):
    parts.box(edge, "#A8AEAA", x, 0.052, sill - 0.07, width + 0.15, 0.14, height + 0.14)
    parts.box(edge, GLASS, x, 0.127, sill, width, 0.055, height)
    parts.box(edge, "#9EABA9", x, 0.17, sill, 0.075, 0.04, height)
    parts.box(edge, "#B8BCB3", x, 0.13, sill - 0.09, width + 0.25, 0.26, 0.08)


def warehouse_facades(parts, frame, edges, height, personnel_edge):
    # Loading doors open from a long facade. The low blue-roof workshops have
    # smaller openings and eave windows on the side away from the doors.
    loading = max(
        edges, key=lambda e: -(e.uy * frame.uy + e.ux * frame.ux) if e.span > frame.length * 0.70 else -2
    )
    tall = height >= 6
    door_width = 4.3 if tall else 3.1
    door_height = 4.05 if tall else 2.85
    for edge in edges:
        if edge.span < 5:
            continue
        parts.box(edge, "#82918F", 0, 0.025, 0.46, edge.span, 0.09, 0.7)
        parts.box(edge, "#A5AEAA", 0, 0.08, height - 0.24, edge.span, 0.24, 0.24)
        for x in runs(-edge.span / 2, edge.span / 2, max(1, round(edge.span / 3.1))):
            parts.box(edge, "#BEC2B8", x, 0.054, 1.16, 0.075, 0.11, height - 1.4)
        if edge is loading:
            for x in runs(
                -edge.span * 0.46, edge.span * 0.46, max(1, round(edge.span / (12 if tall else 18)))
            ):
                if edge is personnel_edge and abs(x - edge.entry_x) < door_width / 2 + 1.35:
                    continue
                parts.box(edge, "#526568", x, 0.14, 0.46, door_width + 0.36, 0.26, door_height + 0.26)
                parts.box(edge, "#9DA9A8", x, 0.29, 0.50, door_width, 0.055, door_height - 0.07)
                for k in range(1, int(door_height / 0.41)):
                    parts.box(edge, "#737F80", x, 0.327, 0.50 + k * 0.41, door_width, 0.032, 0.036)
                for side in (-1, 1):
                    parts.box(
                        edge, "#BCA46D", x + side * (door_width / 2 + 0.3), 0.26, 0.56, 0.22, 0.27, 0.71
                    )
                parts.box(edge, STEEL, x, 0.28, door_height + 0.75, door_width + 0.63, 0.56, 0.12)
        elif edge.span > 11:
            for x in runs(-edge.span * 0.44, edge.span * 0.44, max(1, round(edge.span / 7))):
                if edge is personnel_edge and abs(x - edge.entry_x) < 3 and not tall:
                    continue
                glazed_bay(parts, edge, x, height - 1.53, min(3.7, edge.span * 0.35), 0.73)


def building(scene, path, name, ring, height, roof, industrial=False):
    scene.group(path, name)
    scene.prism(path + "/Plinth", ring, 0.04, 0.46, CONCRETE)
    scene.prism(path + "/Walls", ring, 0.46, height, WALL)
    frame, parts = Footprint(ring), Parts()
    pairs = list(zip(ring, ring[1:] + ring[:1]))
    winding = 1 if sum(a[0] * b[1] - b[0] * a[1] for a, b in pairs) > 0 else -1
    edges = [Elevation(a, b, winding) for a, b in pairs if a != b]
    entry = max((e for e in edges if e.span > 4), key=lambda e: e.ux)
    if industrial:
        rise = min(1.8, frame.width * 0.055)
        pitched_roof(parts, frame, roof, height, rise)
        warehouse_facades(parts, frame, edges, height, entry)
        if height >= 6:
            for x in runs(-frame.length * 0.39, frame.length * 0.39, max(2, round(frame.length / 31))):
                base = height + 0.19 + rise - 0.10
                parts.box(frame, "#8C9189", x, 0, base, 3.5, 1.6, 0.28)
                parts.box(frame, "#657574", x, 0, base + 0.28, 3.12, 1.25, 0.52)
                parts.box(frame, "#BCC4BC", x, 0, base + 0.8, 3.62, 1.66, 0.13)
    else:
        scene.prism(path + "/Roof", ring, height, height + 0.27, roof)
        flat_roof_plant(parts, frame, ring, height + 0.27)
        for edge in edges:
            parts.box(edge, "#D8D7C9", 0, 0, height + 0.26, edge.span, 0.26, 0.30)
            parts.box(edge, "#AEB5B0", 0, 0, height + 0.56, edge.span, 0.35, 0.07)
            if edge.span < 4.3:
                continue
            count = max(1, int(edge.span / 4.15))
            floors = max(1, round(height / 3.4))
            storey = (height - 0.46) / floors
            for level in range(floors):
                sill = 0.46 + storey * (level + 0.30)
                for x in runs(-edge.span * 0.47, edge.span * 0.47, count):
                    if level == 0 and edge is entry and abs(x - edge.entry_x) < 2.6:
                        continue
                    glazed_bay(
                        parts, edge, x, sill, min(2.7, 0.72 * edge.span / count), min(1.6, storey * 0.45)
                    )
    parts.write(scene, path)
    pedestrian_entry(scene, path + "/PersonnelDoor", ring, 0.46, 1.55 if industrial else 1.85)


def inspection_stalls(scene, path, ring):
    frame, parts = Footprint(ring), Parts()
    scene.prism(path + "/Apron", ring, 0.041, 0.085, PAVING)
    # The supplied plan depicts paired banks of narrow loading positions.
    count = 38
    for i in range(count + 1):
        x = (i / count - 0.5) * (frame.length - 0.40)
        parts.box(frame, LINE, x, 0, 0.09, 0.13, frame.width - 0.35, 0.015)
    parts.write(scene, path)


def inside_with_margin(x, y, ring, margin):
    inside = False
    for (ax, ay), (bx, by) in zip(ring, ring[1:] + ring[:1]):
        vx, vy = bx - ax, by - ay
        squared_length = vx * vx + vy * vy
        if not squared_length:
            continue
        t = max(0, min(1, ((x - ax) * vx + (y - ay) * vy) / squared_length))
        if hypot(x - ax - vx * t, y - ay - vy * t) < margin:
            return False
        if (ay > y) != (by > y) and x < ax + vx * (y - ay) / vy:
            inside = not inside
    return inside


def grove(scene, path, name, ring, seed):
    scene.group(path, name)
    scene.prism(path + "/Soil", ring, -0.28, 0.17, "#738360")
    rng = Random(seed)
    frame, parts = Footprint(ring), Parts()
    rows = max(1, int(frame.width / 7.4))
    for y in runs(-frame.width / 2, frame.width / 2, rows):
        for x in runs(-frame.length / 2, frame.length / 2, max(1, int(frame.length / 7.2))):
            px, py, _ = frame.point(x + rng.uniform(-1, 1), y + rng.uniform(-1, 1), 0)
            r = rng.uniform(1.55, 2.75)
            if not inside_with_margin(px, py, ring, r):
                continue
            height = rng.uniform(4.8, 7.8)
            parts.add(
                "#544E41",
                [
                    (px + cos(i * pi / 3) * 0.18, py + sin(i * pi / 3) * 0.18, z)
                    for z in (0.16, height * 0.6)
                    for i in range(6)
                ],
                [(i, (i + 1) % 6, (i + 1) % 6 + 6, i + 6) for i in range(6)],
            )
            sides = 8
            phase = rng.random() * pi
            levels = [(height * 0.32, 0.38), (height * 0.54, 1.0), (height * 0.78, 0.85), (height, 0.14)]
            verts = [
                (
                    px + r * rad * cos(phase + i * 2 * pi / sides),
                    py + r * rad * sin(phase + i * 2 * pi / sides),
                    z,
                )
                for z, rad in levels
                for i in range(sides)
            ]
            faces = [
                (
                    j * sides + i,
                    j * sides + (i + 1) % sides,
                    (j + 1) * sides + (i + 1) % sides,
                    (j + 1) * sides + i,
                )
                for j in range(3)
                for i in range(sides)
            ]
            faces.extend([tuple(reversed(range(sides))), tuple(range(3 * sides, 4 * sides))])
            parts.add(rng.choice(("#536D43", "#667C53", "#486A51", "#637A49")), verts, faces)
    parts.write(scene, path)


def passenger_car_parts(hatchback):
    """One watertight body shell, formed side glazing and four recessed wheels in metres."""
    parts = Parts()
    local = Footprint([(-1, -1), (1, -1), (1, 1), (-1, 1)])
    wheelbase = 2.58 if hatchback else 2.68
    rear = -2.03 if hatchback else -2.25
    front = 2.08 if hatchback else 2.25
    axle_centres = (-wheelbase / 2, wheelbase / 2)
    # Half width, sill and beltline through the rear bumper, doors, bonnet and nose.
    profile = [
        (rear, 0.72, 0.38, 0.76),
        (rear + 0.19, 0.84, 0.25, 0.87),
        (-1.48, 0.87, 0.22, 0.91),
        (-0.63, 0.90, 0.22, 0.96),
        (0.70, 0.90, 0.22, 0.94),
        (1.41, 0.88, 0.22, 0.87),
        (front - 0.20, 0.83, 0.29, 0.76),
        (front, 0.71, 0.39, 0.65),
    ]
    locations = {y for y, *_ in profile}
    locations.update(y + t for y in axle_centres for t in (-0.395, -0.32, -0.19, 0, 0.19, 0.32, 0.395))
    rings = []
    for y in sorted(locations):
        a, b = next((a, b) for a, b in zip(profile, profile[1:]) if a[0] <= y <= b[0])
        t = (y - a[0]) / (b[0] - a[0])
        width, sill, top = [start + (end - start) * t for start, end in zip(a[1:], b[1:])]
        delta = min(abs(y - axle) for axle in axle_centres)
        arch = sill if delta >= 0.395 else max(sill, 0.31 + sqrt(max(0, 0.395**2 - delta**2)))
        half = [
            (-width * 0.82, sill),
            (-width * 0.94, arch),
            (-width, arch + 0.045),
            (-width, top - 0.10),
            (-width * 0.88, top),
        ]
        profile_xz = half + [(-x, z) for x, z in reversed(half)]
        rings.append([(x, y, z) for x, z in profile_xz])
    cross = len(rings[0])
    faces = [tuple(reversed(range(cross))), tuple(range((len(rings) - 1) * cross, len(rings) * cross))]
    for j in range(len(rings) - 1):
        for i in range(cross):
            n = (i + 1) % cross
            faces.append((j * cross + i, j * cross + n, (j + 1) * cross + n, (j + 1) * cross + i))
    parts.add("Body", [p for ring in rings for p in ring], faces)

    # Fit separate windshields and side lights inside painted perimeter frames and B pillars.
    rear_base, rear_roof = (-1.83, -1.46) if hatchback else (-1.52, -0.90)
    roof_height = 1.54 if hatchback else 1.45
    bottom = [(-0.77, rear_base, 0.89), (0.77, rear_base, 0.89), (0.77, 1.19, 0.90), (-0.77, 1.19, 0.90)]
    roof = [
        (-0.64, rear_roof, roof_height),
        (0.64, rear_roof, roof_height),
        (0.63, 0.44, roof_height),
        (-0.63, 0.44, roof_height),
    ]
    parts.add(
        "Body",
        bottom + roof,
        [(3, 2, 1, 0), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)],
    )
    for idx in range(4):
        n = (idx + 1) % 4
        ox, oy = ((0, -0.008), (0.008, 0), (0, 0.008), (-0.008, 0))[idx]
        bays = ((0.055, 0.47), (0.51, 0.95)) if idx in (1, 3) else ((0.065, 0.935),)
        for left, right in bays:
            points = []
            for u, v in ((left, 0.12), (right, 0.12), (right, 0.89), (left, 0.89)):
                p = [
                    (1 - v) * ((1 - u) * bottom[idx][i] + u * bottom[n][i])
                    + v * ((1 - u) * roof[idx][i] + u * roof[n][i])
                    for i in range(3)
                ]
                points.append((p[0] + ox, p[1] + oy, p[2] + 0.004))
            parts.add("Glass", points, [(0, 1, 2, 3)])
    for side in (-1, 1):
        parts.box(local, "DarkTrim", side * 0.84, 0.67, 0.97, 0.18, 0.10, 0.075)
        parts.box(local, "Body", side * 0.931, 0.67, 1.01, 0.21, 0.16, 0.105)
        parts.box(local, "Headlamps", side * 0.80, -0.01, 0.84, 0.022, 0.17, 0.035)
        parts.box(local, "DarkTrim", side * 0.879, -0.01, 0.30, 0.045, 1.72, 0.07)
        # Front and rear lenses wrap around the bumper corners.
        for end, offset, mat, z in ((front, -1, "Headlamps", 0.64), (rear, 1, "TailLights", 0.72)):
            pts = [
                (side * 0.43, end - offset * 0.014, z - 0.08),
                (side * 0.72, end - offset * 0.014, z - 0.08),
                (side * 0.825, end + offset * 0.15, z - 0.055),
                (side * 0.825, end + offset * 0.15, z + 0.035),
                (side * 0.72, end - offset * 0.014, z + 0.015),
                (side * 0.43, end - offset * 0.014, z + 0.015),
            ]
            parts.add(mat, pts, [(0, 1, 4, 5), (1, 2, 3, 4)])
    parts.box(local, "DarkTrim", 0, front + 0.008, 0.44, 0.75, 0.045, 0.105)
    parts.box(local, "Headlamps", 0, rear - 0.017, 0.49, 0.37, 0.042, 0.075)

    for side in (-1, 1):
        for y in axle_centres:
            # Tyre sidewalls round over at both shoulders; alloy hubs sit inside the tyre.
            for name, sections in (
                ("Tyres", ((0.675, 0.267), (0.70, 0.311), (0.85, 0.311), (0.895, 0.265))),
                ("Alloy", ((0.889, 0.183), (0.903, 0.192), (0.911, 0.163))),
            ):
                segments = 16
                vertices = [
                    (side * x, y + r * cos(2 * pi * i / segments), 0.311 + r * sin(2 * pi * i / segments))
                    for x, r in sections
                    for i in range(segments)
                ]
                faces = [
                    tuple(reversed(range(segments))),
                    tuple(range((len(sections) - 1) * segments, len(vertices))),
                ]
                for j in range(len(sections) - 1):
                    for i in range(segments):
                        n = (i + 1) % segments
                        faces.append(
                            (
                                j * segments + i,
                                j * segments + n,
                                (j + 1) * segments + n,
                                (j + 1) * segments + i,
                            )
                        )
                parts.add(name, vertices, [tuple(reversed(face)) for face in faces] if side < 0 else faces)
            for i in range(5):
                angle = i * 2 * pi / 5
                cut = [
                    (side * 0.913, y + r * cos(angle + a), 0.311 + r * sin(angle + a))
                    for a, r in ((-0.24, 0.078), (-0.17, 0.15), (0.17, 0.15), (0.24, 0.078))
                ]
                parts.add("DarkTrim", cut, [(3, 2, 1, 0) if side < 0 else (0, 1, 2, 3)])
    return parts


def car_models(scene, path, paints):
    """Internal Mesh references keep each parked car a selectable Blender mesh with material slots."""
    from pxr import Sdf, UsdGeom, UsdShade
    from build_waigaoqiao_parking import paint

    scene.stage.CreateClassPrim(scene.prim_path(path))
    surfaces = {
        "Glass": ("354C57", 0.19, 0.12),
        "Tyres": ("272B2C", 0.87, 0),
        "Alloy": ("AAB1B1", 0.31, 0.64),
        "DarkTrim": ("3C4243", 0.68, 0.08),
        "Headlamps": ("E5EBE7", 0.22, 0.18),
        "TailLights": ("AB3637", 0.28, 0.17),
    }
    materials = {}

    def finish(name, color, roughness, metal):
        mat = paint(scene.stage, f"{scene.root.GetPath()}/Looks/Vehicle_{name}", color)
        shader = UsdShade.Shader.Get(scene.stage, mat.GetPath().AppendChild("PreviewSurface"))
        shader.GetInput("roughness").Set(roughness)
        shader.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(metal)
        return mat

    for name, (color, roughness, metal) in surfaces.items():
        materials[name] = finish(name, color, roughness, metal)
    models = {}
    for style in ("Sedan", "Hatchback"):
        parts = passenger_car_parts(style == "Hatchback")
        points, faces, subsets = [], [], {}
        for key, (vertices, indices) in parts.materials.items():
            subsets[key] = list(range(len(faces), len(faces) + len(indices)))
            start = len(points)
            points.extend(vertices)
            faces.extend([[start + i for i in face] for face in indices])
        # Only the two unpainted shells own vertex and topology arrays.
        shell = scene.mesh(f"{path}/{style}", points, faces, paints[0])
        UsdGeom.Subset.CreateGeomSubset(
            UsdGeom.Mesh(shell), "Body", UsdGeom.Tokens.face, subsets["Body"], "materialBind"
        )
        UsdGeom.Subset.SetFamilyType(UsdGeom.Mesh(shell), "materialBind", UsdGeom.Tokens.partition)
        for key in surfaces:
            sub = UsdGeom.Subset.CreateGeomSubset(
                UsdGeom.Mesh(shell), key, UsdGeom.Tokens.face, subsets[key], "materialBind"
            )
            UsdShade.MaterialBindingAPI.Apply(sub.GetPrim()).Bind(materials[key])
        for col in paints:
            name = col[1:]
            if col not in materials:
                materials[col] = finish("Paint_" + name, name, 0.33, 0.28)
            model = UsdGeom.Mesh.Define(scene.stage, scene.prim_path(f"{path}/{style}_{name}"))
            model.GetPrim().GetReferences().AddInternalReference(shell.GetPath())
            UsdShade.MaterialBindingAPI.Apply(model.GetPrim()).Bind(materials[col])
            body = model.GetPrim().GetChild("Body")
            UsdShade.MaterialBindingAPI.Apply(body).Bind(materials[col])
            models[style, col] = model.GetPath()
    return models


def car_storage(scene, ring):
    from pxr import Gf, UsdGeom

    path = "WesternService/VehicleStorage"
    scene.group(path, "车辆集中停放区")
    frame, parts = Footprint(ring), Parts()
    # The survey places S2 on the southern edge of this aerial parking footprint.
    # Keep the northern 74% of the parcel and leave its operating strip free.
    low, high = -frame.width * 0.24, frame.width / 2 - 3.2
    left, right = -frame.length / 2 + 4.2, frame.length / 2 - 4.2
    pad = [frame.point(x, y, 0)[:2] for x, y in ((left, low), (right, low), (right, high), (left, high))]
    scene.prism(path + "/Pavement", pad, 0.04, 0.085, "#AEAAA0")
    rows = max(1, int((high - low) / 17.5))
    rng = Random(213)
    paint = ("#EBECE9", "#D8DCDA", "#A7B2B4", "#636A71", "#E2E2D9", "#A5AFB5")
    models = car_models(scene, path + "/ModelLibrary", paint)
    scene.group(path + "/Cars", "停放车辆")
    heading = degrees(atan2(frame.uy, frame.ux))
    car_count = 0
    for ymid in runs(low + 2, high - 2, rows):
        for y in (ymid - 2.65, ymid + 2.65):
            for start, end in ((left + 3, -4), (4, right - 3)):
                spaces = max(1, int((end - start) / 2.65))
                for i in range(spaces + 1):
                    x = start + (end - start) * i / spaces
                    parts.box(frame, LINE, x, y, 0.089, 0.085, 5.10, 0.012)
                for x in runs(start, end, spaces):
                    if rng.random() < 0.18:
                        continue
                    body = rng.choice(paint)
                    car_count += 1
                    style = "Hatchback" if car_count % 4 == 0 else "Sedan"
                    car = UsdGeom.Mesh.Define(
                        scene.stage, scene.prim_path(f"{path}/Cars/{style}_{car_count:04}")
                    )
                    car.GetPrim().GetReferences().AddInternalReference(models[style, body])
                    car.AddTranslateOp().Set(Gf.Vec3d(*frame.point(x, y, 0.085)))
                    car.AddRotateZOp().Set(heading + (180 if y < ymid else 0))
    parts.write(scene, path)


def build_customs_west(scene, data):
    scene.group("Customs", "2T 南侧海关查验区")
    for key, slug, eave, color, deck in (
        ("1号棚", "Shed01", 5.2, "#98A9AC", 0.18),
        ("2号棚", "Shed02", 5.2, "#98A9AC", 0.18),
        ("海关查验平台", "InspectionHall", 8.0, BLUE, 1.05),
    ):
        canopy(scene, "Customs/" + slug, key, data[key], eave, color, deck)
    building(scene, "Customs/Office", "查验办公楼", data["查验办公楼"], 7.5, CHARCOAL)
    building(scene, "Customs/CFSWarehouse", "CFS仓库", data["CFS仓库"], 6.9, BLUE, industrial=True)
    scene.group("Customs/InspectionDeck", "查验平台")
    scene.prism("Customs/InspectionDeck/Platform", data["查验平台"], 0.04, 1.1, CONCRETE)
    for side, direction in (("北", "North"), ("南", "South")):
        name = "海关查验平台" + side + "侧车位"
        path = "Customs/InspectionHall/" + direction + "Positions"
        scene.group(path, name)
        inspection_stalls(scene, path, data[name])

    scene.group("WesternService", "西侧堆场及陆侧配套")
    for key, slug, height, color, industrial in (
        ("西侧长跨屋顶建筑", "LongSpanHall", 8.2, "#C7BA9E", True),
        ("北侧深色屋顶楼", "NorthBlock", 6.8, CHARCOAL, False),
        ("北组蓝顶建筑", "NorthBlueBuilding", 4.2, BLUE, True),
        ("北组深色屋顶楼", "NorthAnnex", 4.1, CHARCOAL, False),
        ("南组蓝顶建筑", "SouthBlueBuilding", 4.4, BLUE, True),
        ("南组深色小楼", "SouthAnnex", 3.8, CHARCOAL, False),
    ):
        building(scene, "WesternService/" + slug, key, data[key], height, color, industrial)
    for i, (name, slug) in enumerate((("北侧林带", "NorthGrove"), ("南侧林带", "SouthGrove"))):
        grove(scene, "WesternService/" + slug, name, data[name], 376 + i)
    car_storage(scene, data["车辆集中停放区"])
