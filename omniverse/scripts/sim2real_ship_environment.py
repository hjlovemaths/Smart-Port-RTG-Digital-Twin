"""Extract the assigned Waisi vessel and nearby quay in the ship scan frame."""

from functools import lru_cache

import numpy as np
from pxr import Gf, Usd, UsdGeom, UsdShade

from sim2real_ship_stage import WATERFRONT


def _quads(a, b, c, d):
    return np.stack((a, b, c, a, c, d), axis=-2).reshape(-1, 3, 3)


def _box(size):
    x, y, z = np.asarray(size) / 2
    ring = np.array([[-x, -y, -z], [-x, -y, z], [x, -y, z], [x, -y, -z]])
    far = ring + (0, y * 2, 0)
    return np.concatenate((_quads(ring, np.roll(ring, -1, 0), np.roll(far, -1, 0), far),
                           _quads(*ring[::-1]), _quads(*far)))


@lru_cache(maxsize=8)
def _container(size, on_deck):
    """Use a closed box in the hold and a folded shell with end doors above deck."""
    box = _box(size)
    if not on_deck:
        return box, np.ones(len(box))
    x, y, z = np.asarray(size) / 2
    # Three strips of steel follow the same profile along the length of the
    # box. Keep the original outside dimensions, recessing the corrugations.
    count = 8 if y < 4 else 14
    step = (2 * y - .24) / count
    offset = (np.arange(count)[:, None] + [.0, .12, .55, .67]).ravel()
    stations = np.r_[-y, -y + .12 + step * offset, y - .12, y]
    folds = np.r_[0., np.tile([0., .032, .032, 0.], count), 0., 0.]
    rings = np.empty((len(stations), 4, 3))
    rings[:, :, 0] = (x - folds[:, None]) * np.array([-1, -1, 1, 1])
    rings[:, :, 1] = stations[:, None]
    rings[:, :, 2] = np.column_stack((np.full(len(folds), -z), z - folds, z - folds,
                                      np.full(len(folds), -z)))
    shell = _quads(rings[:-1, :-1], rings[:-1, 1:], rings[1:, 1:], rings[1:, :-1])
    # Keep a flat underside and the two end faces. Darken recessed panels.
    pieces = [shell, box[6:]]
    shade = [np.repeat(1. - 3.5 * (folds[1:] + folds[:-1]), 6), np.ones(6)]
    for u in (-.84, -.32, 0., .32, .84):
        pos = u * x
        pieces.append(_quads([pos-.02, y+.005, -z+.08], [pos-.02, y+.005, z-.08],
                             [pos+.02, y+.005, z-.08], [pos+.02, y+.005, -z+.08]))
        shade.append(np.full(2, .24 if u == 0 else 1.35))
    return np.concatenate(pieces), np.concatenate(shade)


def _round_part(prim):
    radius = prim.GetAttribute("radius").Get()
    theta = np.linspace(0., 2*np.pi, 13)
    circle = np.stack((np.cos(theta), np.sin(theta)), axis=1)
    if prim.IsA(UsdGeom.Sphere):
        phi = np.linspace(-np.pi/2, np.pi/2, 7)
        r, heights = radius * np.cos(phi), radius * np.sin(phi)
    else:
        half = prim.GetAttribute("height").Get() / 2
        r, heights = np.array([0., radius, radius, 0.]), [-half, -half, half, half]
    rings = np.empty((len(r), len(circle), 3))
    rings[:, :, :2] = circle * r[:, None, None]
    rings[:, :, 2] = np.asarray(heights)[:, None]
    axis = prim.GetAttribute("axis").Get() or "Z"
    rings = np.roll(rings, {"X": 1, "Y": 2, "Z": 0}[axis], axis=2)
    return _quads(rings[:-1, :-1], rings[:-1, 1:], rings[1:, 1:], rings[1:, :-1])


def _color(prim, fallback):
    material = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()[0]
    if material:
        shader = material.ComputeSurfaceSource()[0]
        if shader:
            diffuse = shader.GetInput("diffuseColor")
            value = diffuse.Get() if diffuse else None
            if value is not None:
                return np.asarray(value)
    colors = prim.GetAttribute("primvars:displayColor").Get()
    return np.asarray(colors[0]) if colors else fallback


def _mesh(prim, color):
    counts = np.asarray(prim.GetAttribute("faceVertexCounts").Get())
    indices = np.asarray(prim.GetAttribute("faceVertexIndices").Get())
    points = np.asarray(prim.GetAttribute("points").Get())
    starts = np.cumsum(counts) - counts
    faces = np.repeat(np.arange(len(counts)), counts - 2)
    corners = np.arange(len(faces)) + 2 * faces + 1
    tris = points[indices[np.column_stack((starts[faces], corners, corners + 1))]]
    subsets = [c for c in prim.GetChildren() if c.IsA(UsdGeom.Subset)]
    if subsets:
        palette = np.tile(color, (len(counts), 1))
        for subset in subsets:
            palette[np.asarray(subset.GetAttribute("indices").Get())] = _color(subset, color)
        color = palette[faces]
    return tris, color


def _clip(tris, colors, axis, lo, hi):
    """Clip long rails, paint strips and triangulated paving at the same stations."""
    for bound, sign in ((lo, 1), (hi, -1)):
        inside = (tris[:, :, axis] - bound) * sign >= 0
        keep = inside.all(axis=1)
        border = np.flatnonzero(~keep & inside.any(axis=1))
        pieces, owners = [], []
        for i in border:
            poly = []
            for j in range(3):
                a, b = tris[i, j-1], tris[i, j]
                if inside[i, j-1] != inside[i, j]:
                    poly.append(a + (b - a) * ((bound - a[axis]) / (b[axis] - a[axis])))
                if inside[i, j]:
                    poly.append(b)
            for j in range(1, len(poly)-1):
                pieces.append((poly[0], poly[j], poly[j+1]))
                owners.append(i)
        tris = np.concatenate((tris[keep], np.asarray(pieces).reshape(-1, 3, 3)))
        if colors.ndim == 2:
            colors = np.concatenate((colors[keep], colors[owners]))
    return tris, colors


def export_environment(scene, emit):
    """Emit linear RGB triangles in metres, X seaward and Z above the main deck."""
    stage = scene.stage
    ship = stage.GetPrimAtPath(scene.scanner.vessel)
    cache = UsdGeom.XformCache()
    world_to_scan = scene.deck_to_world.GetInverse() * Gf.Matrix4d(1).SetScale(Gf.Vec3d(-1, 1, 1))
    length = ship.GetAttribute("ship:lengthMeters").Get()
    asphalt = _color(stage.GetPrimAtPath("/World/QuayWorkLanePavement"), np.array([.055, .06, .065]))

    def publish(group, prim, geometry, color):
        matrix = np.asarray(cache.GetLocalToWorldTransform(prim) * world_to_scan)
        tris = geometry @ matrix[:3, :3] + matrix[3, :3]
        left = prim.GetAttribute("orientation").Get() == "leftHanded"
        if (np.linalg.det(matrix[:3, :3]) < 0) != left:
            tris = tris[:, ::-1]
        if group == "ground":
            tris, color = _clip(tris, color, 0, -115., 0.)
            tris, color = _clip(tris, color, 1, -90., length + 90.)
        elif group == "water":
            tris, color = _clip(tris, color, 0, -550., 550.)
            tris, color = _clip(tris, color, 1, -450., length + 450.)
            # The original water has cutouts under distant terminals. Cover
            # them below the surveyed waterline when the other sites are hidden.
            level = tris[:, :, 2].min() - .1
            horizon = np.array([[-1200, -1200, level], [1200, -1200, level],
                                [1200, 1200, level], [-1200, 1200, level]])
            emit('water', _quads(*horizon), color if color.ndim == 1 else color[0])
        area = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
        valid = np.linalg.norm(area, axis=1) > 1e-8
        if valid.any():
            emit(group, tris[valid], np.clip(color[valid] if color.ndim == 2 else color, 0., 1.))

    def surfaces(root, group):
        for prim in Usd.PrimRange(root, Usd.TraverseInstanceProxies()):
            if not prim.IsA(UsdGeom.Gprim) or UsdGeom.Imageable(prim).ComputeVisibility() == "invisible":
                continue
            color = _color(prim, asphalt)
            if prim.IsA(UsdGeom.Mesh):
                tris, color = _mesh(prim, color)
            elif prim.IsA(UsdGeom.Cube):
                tris = _box([prim.GetAttribute("size").Get()] * 3)
            elif prim.IsA(UsdGeom.Cylinder) or prim.IsA(UsdGeom.Sphere):
                tris = _round_part(prim)
            elif prim.IsA(UsdGeom.BasisCurves):
                width = prim.GetAttribute("widths").Get()[0]
                for a, b in np.asarray(prim.GetAttribute("points").Get()).reshape(-1, 2, 3):
                    delta = b.astype(float) - a
                    along = delta / np.linalg.norm(delta)
                    up = np.array([0., 0., 1.])
                    rail = _box([width, np.linalg.norm(delta), .18])
                    publish(group, prim, rail @ [np.cross(along, up), along, up] + (a + b) / 2, color)
                continue
            else:
                continue
            publish(group, prim, tris, color)

    for name in ("Hull", "Deck", "Hatches", "Bridge", "EndDetails", "MarineDetails"):
        root = ship.GetChild(name)
        if root:
            surfaces(root, "ship")
    cargo = iter(Usd.PrimRange(ship.GetChild("Model"), Usd.TraverseInstanceProxies()))
    for prim in cargo:
        if not prim.HasAttribute("ship:location"):
            continue
        cargo.PruneChildren()
        if UsdGeom.Imageable(prim).ComputeVisibility() == "invisible":
            continue
        mesh = stage.GetPrimAtPath(prim.GetPath().AppendPath(prim.GetAttribute("ship:geometryPath").Get()))
        # The first CAD face is the painted shell, before hardware and lettering.
        color = np.asarray(mesh.GetAttribute("primvars:displayColor").Get()[0])
        size = tuple(prim.GetAttribute("ship:displayDimensions").Get())
        tris, shade = _container(size, prim.GetAttribute("ship:tier").Get() >= 82)
        publish("ship", prim, tris, shade[:, None] * color)
    for path in WATERFRONT:
        prim = stage.GetPrimAtPath(path)
        if prim and not prim.IsA(UsdShade.Material):
            surfaces(prim, "water" if path == "/World/Water" else "ground")
