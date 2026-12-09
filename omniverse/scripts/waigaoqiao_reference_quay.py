"""Satellite-visible service buildings along the main quay, in local metres."""

from math import atan2, degrees, hypot


def _point(ring, u, v):
    """Interpolate across the four traced corners, starting at the quay-side left."""
    a, b, c, d = ring
    return tuple((1 - v) * ((1 - u) * a[i] + u * b[i]) + v * ((1 - u) * d[i] + u * c[i]) for i in (0, 1))


def _quad(ring, u0, u1, v0, v1):
    return [_point(ring, u, v) for u, v in ((u0, v0), (u1, v0), (u1, v1), (u0, v1))]


def _strip(scene, path, a, b, z, width, height, color):
    dx, dy = b[0] - a[0], b[1] - a[1]
    center = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, z)
    scene.box(path, center, (hypot(dx, dy), width, height), degrees(atan2(dy, dx)), color)


def _building(scene, path, ring, floor, height, roof, metal):
    top = floor + height
    scene.prism(path + "/Footing", _quad(ring, -0.009, 1.009, -0.009, 1.009), floor, floor + 0.20, "#8C9292")
    scene.prism(path + "/Walls", ring, floor + 0.20, top, "#D2D3CC")
    rim = _quad(ring, -0.015, 1.015, -0.015, 1.015)
    scene.prism(path + "/Roof", rim, top, top + 0.16, roof)
    for i in range(4):
        _strip(scene, f"{path}/Flashing{i + 1}", rim[i], rim[(i + 1) % 4], top + 0.22, 0.12, 0.12, "#B3B7B7")
    if metal:
        for i in range(1, 12):
            u = i / 12
            _strip(
                scene,
                f"{path}/RoofSeam{i:02}",
                _point(ring, u, 0.015),
                _point(ring, u, 0.985),
                top + 0.18,
                0.055,
                0.05,
                "#ACB4B6",
            )
    # A few bays retain the light/dark facade rhythm visible on the berth side.
    for i, u in enumerate((0.16, 0.32, 0.48, 0.64), start=1):
        a, b = _point(ring, u - 0.045, 0), _point(ring, u + 0.045, 0)
        _strip(scene, f"{path}/Window{i}", a, b, floor + 2.15, 0.09, 1.22, "#526573")
        _strip(scene, f"{path}/WindowSill{i}", a, b, floor + 1.49, 0.19, 0.10, "#BBC2BE")
    # Use the berth-facing edge, where the building already sits on the deck.
    _strip(
        scene,
        path + "/DoorFrame",
        _point(ring, 0.76, 0),
        _point(ring, 0.88, 0),
        floor + 1.2,
        0.15,
        2.40,
        "#616B68",
    )
    _strip(
        scene,
        path + "/DoorGlazing",
        _point(ring, 0.775, -0.006),
        _point(ring, 0.865, -0.006),
        floor + 1.63,
        0.10,
        1.17,
        "#738990",
    )
    _strip(
        scene,
        path + "/Threshold",
        _point(ring, 0.74, -0.016),
        _point(ring, 0.90, -0.016),
        floor + 0.074,
        0.47,
        0.13,
        "#AFB5AE",
    )


def build_quay(scene, data):
    """Add ordinary fixed buildings. Existing quay equipment stays on its own layer."""
    scene.group("Quay", "码头前沿配套建筑")
    bridge = data["桥头配套建筑"]
    path = "Quay/BridgeSide"
    scene.group(path, "桥头配套建筑")
    # Near the second bridge the mapped footprint extends past the simplified deck
    # edge. The narrow projection and its columns carry the water-side half.
    scene.prism(path + "/Apron", _quad(bridge, -0.045, 1.045, -0.035, 1.055), -0.68, 0.08, "#979B99")
    for i, u in enumerate((0.065, 0.50, 0.935), start=1):
        x, y = _point(bridge, u, 0.95)
        scene.cylinder(f"{path}/ApronPile{i}", (x, y, -3.38), 0.40, 5.40, "#747976")
    _building(scene, path, bridge, 0.08, 4.45, "#C2CACC", metal=True)

    east = data["东端码头配套房"]
    path = "Quay/East"
    scene.group(path, "东端码头配套房")
    # The quay deck's top surface is at +0.005 m in both packaged stages.
    _building(scene, path, east, 0.005, 4.20, "#4C4B51", metal=False)
