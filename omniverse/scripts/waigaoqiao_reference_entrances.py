"""Model pedestrian doors and thresholds against actual outline edges."""

from math import atan2, degrees, hypot


def pedestrian_entry(scene, path, ring, floor, width=1.55, depth=1.65):
    scene.group(path, "人行门与门前平台")
    edges = list(zip(ring, ring[1:] + ring[:1]))
    winding = 1 if sum(a[0] * b[1] - b[0] * a[1] for a, b in edges) > 0 else -1
    a, b = max(
        edges,
        key=lambda edge: (
            winding * (edge[0][0] - edge[1][0]) / hypot(edge[1][0] - edge[0][0], edge[1][1] - edge[0][1])
            if hypot(edge[1][0] - edge[0][0], edge[1][1] - edge[0][1]) > width + 2
            else -2
        ),
    )
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = hypot(dx, dy)
    ux, uy = dx / length, dy / length
    nx, ny = winding * uy, -winding * ux
    yaw = degrees(atan2(dy, dx))
    fraction = 0.72 if length > 17 else 0.55
    cx, cy = a[0] + fraction * dx, a[1] + fraction * dy

    def piece(name, along, offset, base, size, color):
        scene.box(
            f"{path}/{name}",
            (cx + along * ux + offset * nx, cy + along * uy + offset * ny, base + size[2] / 2),
            size,
            yaw,
            color,
        )

    piece("ConcreteLanding", 0, depth / 2, 0.04, (width + 0.9, depth, max(0.14, floor - 0.04)), "#B5B5A9")
    if floor > 0.30:
        piece("LowerTread", 0, depth + 0.21, 0.06, (width + 0.9, 0.42, 0.16), "#A4A59C")
    piece("DoorFrame", 0, 0.09, floor, (width, 0.20, 2.31), "#6C7572")
    piece("DoorLeaf", 0, 0.21, floor + 0.06, (width - 0.17, 0.055, 2.15), "#495D5F")
    piece("Glazing", 0, 0.25, floor + 0.97, (width - 0.39, 0.030, 1.05), "#6F8990")
    piece("DoorPull", width * 0.27, 0.30, floor + 0.96, (0.065, 0.095, 0.30), "#CBD1C6")
    piece("DripEdge", 0, 0.45, floor + 2.37, (width + 0.57, 0.96, 0.15), "#AEB5AD")
    piece("WallLight", 0, 0.29, floor + 2.45, (0.25, 0.17, 0.12), "#EEE5BF")
