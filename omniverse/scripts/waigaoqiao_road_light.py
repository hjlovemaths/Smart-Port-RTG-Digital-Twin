"""Editable single-arm LED road luminaire in local metres (+X towards the pavement)."""

from math import cos, hypot, pi, sin

from waigaoqiao_reference_landside import DetailBatch


CONCRETE = "#A6A8A1"
GALVANIZED = "#A1A9AA"
JOINT = "#747F81"
HOUSING = "#526267"
GASKET = "#36464A"
OPTICS = "#EEE7D2"


def _rings(batch, color, rings):
    count = len(rings[0])
    top = (len(rings) - 1) * count
    faces = [tuple(reversed(range(count))), tuple(range(top, top + count))]
    for level in range(len(rings) - 1):
        base = level * count
        for i in range(count):
            a = base + i
            b = base + (i + 1) % count
            faces.append((a, b, b + count, a + count))
    batch.faces(color, [point for ring in rings for point in ring], faces)


def _tube(batch, color, sections, sides=12):
    """Sweep circular or octagonal sections along a centreline in the X/Z plane."""
    rings = []
    for i, (x, y, z, radius) in enumerate(sections):
        previous = sections[max(0, i - 1)]
        following = sections[min(len(sections) - 1, i + 1)]
        dx, dz = following[0] - previous[0], following[2] - previous[2]
        magnitude = hypot(dx, dz)
        dx, dz = dx / magnitude, dz / magnitude
        ring = []
        for j in range(sides):
            angle = 2 * pi * j / sides
            radial = radius * sin(angle)
            ring.append((x - dz * radial, y + radius * cos(angle), z + dx * radial))
        rings.append(ring)
    _rings(batch, color, rings)


def _head(batch, reach, height):
    # A neck at the back, a broad optic over the carriageway, and a chamfered nose.
    outline = [
        (-0.49, -0.080), (-0.26, -0.158), (0.26, -0.169), (0.45, -0.118),
        (0.49, -0.068), (0.49, 0.068), (0.45, 0.118), (0.26, 0.169),
        (-0.26, 0.158), (-0.49, 0.080),
    ]

    def profile(scale, z):
        return [(reach + scale * x, scale * y, height + z) for x, y in outline]

    _rings(batch, HOUSING, [profile(0.89, -0.215), profile(1.0, -0.173),
                           profile(1.0, -0.132), profile(0.88, -0.078)])
    _rings(batch, GASKET, [profile(0.88, -0.222), profile(0.92, -0.214)])
    batch.box(GASKET, (reach + 0.11, 0), height - 0.233, 0.63, 0.235, 0.013)
    for column in range(5):
        for y in (-0.055, 0.055):
            batch.box(OPTICS, (reach - 0.132 + 0.12 * column, y), height - 0.240,
                      0.103, 0.092, 0.008)
    # Cast cooling ribs stop before the nose and follow the top of the shallow housing.
    for index in range(8):
        x = reach - 0.30 + index * 0.078
        fin_height = 0.078 - 0.005 * abs(3 - index)
        batch.box(JOINT, (x, 0), height - 0.079, 0.022, 0.22, fin_height)


def road_light_arm(parts, height, reach):
    """Attach the swept arm and LED head to a mast ending at height - 0.88."""
    _tube(parts, GALVANIZED, [
        (0, 0, height - 0.93, 0.056), (0.025, 0, height - 0.65, 0.055),
        (0.11, 0, height - 0.51, 0.053), (0.26, 0, height - 0.409, 0.050),
        (reach - 0.43, 0, height - 0.167, 0.044),
    ])
    _tube(parts, JOINT, [(reach - 0.55, 0, height - 0.19, 0.058),
                         (reach - 0.40, 0, height - 0.163, 0.058)])
    _head(parts, reach, height)


def build_road_light(scene, path, height=10.0, reach=1.8):
    """Build geometry only. Origin is the foot, height is survey grade to tip.

    Reach measures horizontally from the shaft to the optical centre. The full
    base fits inside a 0.30 m radius. Place the template with its +X facing
    the road. Emitters and switching are left to the scene's lighting setup.
    """
    if height < 4.0 or reach < 1.1:
        raise ValueError("The single-arm road light needs at least 4 m height and 1.1 m reach")
    scene.group(path, "道路单臂 LED 灯")
    parts = DetailBatch()
    _tube(parts, CONCRETE, [(0, 0, 0, 0.30), (0, 0, 0.155, 0.30), (0, 0, 0.18, 0.27)])
    parts.box(JOINT, (0, 0), 0.18, 0.375, 0.375, 0.035)
    for x in (-0.139, 0.139):
        for y in (-0.139, 0.139):
            _tube(parts, GALVANIZED, [(x, y, 0.215, 0.029), (x, y, 0.244, 0.029)], sides=6)
    # Tapered galvanized mast with a reinforced foot and a replaceable upper spigot.
    shaft_radius = min(0.141, 0.096 + 0.0026 * height)
    _tube(parts, GALVANIZED, [(0, 0, 0.215, shaft_radius), (0, 0, 0.49, shaft_radius),
                              (0, 0, height - 1.43, 0.071), (0, 0, height - 0.88, 0.063)], sides=10)
    _tube(parts, JOINT, [(0, 0, height - 1.05, 0.073), (0, 0, height - 0.96, 0.073)])
    parts.box(JOINT, (0, -shaft_radius + 0.005), 0.70, 0.122, 0.027, 0.39)
    parts.box(GALVANIZED, (0, -shaft_radius - 0.009), 0.718, 0.096, 0.014, 0.355)
    parts.box(GASKET, (0, -shaft_radius - 0.020), 1.016, 0.022, 0.009, 0.038)
    road_light_arm(parts, height, reach)
    parts.write(scene, path)
