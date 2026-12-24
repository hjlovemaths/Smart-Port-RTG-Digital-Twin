"""USD yard visibility checks shared by the offline camera tour tests."""

import numpy as np
from pxr import Gf, Usd, UsdGeom

from sim2real_cinema import DURATION
from sim2real_stage_motion import ROOT


def stack_bounds(stage, *, visible_only=False):
    """Compute the bounds of every stock instance, including adjacent block proxies."""
    root = stage.GetPrimAtPath(ROOT)
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render'])
    boxes = []
    for prim in Usd.PrimRange(root, Usd.TraverseInstanceProxies()):
        if prim.IsA(UsdGeom.PointInstancer):
            stock = UsdGeom.PointInstancer(prim)
            mask = stock.ComputeMaskAtTime(Usd.TimeCode.Default()) if visible_only else []
            for index in range(len(stock.GetPositionsAttr().Get())):
                if mask and not mask[index]:
                    continue
                box = bounds.ComputePointInstanceRelativeBound(stock, index, root).ComputeAlignedRange()
                boxes.append((tuple(box.GetMin()), tuple(box.GetMax())))
    return np.asarray(boxes).transpose(1, 0, 2)


def _assert_clear_sightlines(low, high, observers, lens, margin=.15):
    """Intersect finite segments from the selected mount to each observer with padded boxes."""
    origin = np.asarray(lens)
    delta = np.asarray(observers)[:, None, :] - origin
    # Avoid a zero divisor for segments parallel to one of the slab planes.
    direction = np.where(np.abs(delta) < 1e-10, 1e-10, delta)
    a = (low - margin - origin) / direction
    b = (high + margin - origin) / direction
    entry = np.maximum(0., np.minimum(a, b).max(axis=2))
    exit_ = np.minimum(1., np.maximum(a, b).min(axis=2))
    blocked = np.argwhere(entry <= exit_)
    assert not len(blocked), f'Blocked camera path (sample, stack) {blocked[0]}'


def assert_tour_visible(path, stacks, marker_margin=0.):
    """Keep the selected mount visible throughout and include the subject at mid-shot."""
    observers = []
    for seconds in np.linspace(0., DURATION, 101):
        pose, _, marker = path.sample(seconds)
        assert all(marker_margin < v < 1 - marker_margin for v in marker), (seconds, marker)
        observers.append(pose.ExtractTranslation())
    _assert_clear_sightlines(*stacks, observers, path.origin)
    medium, focal, _ = path.sample(4.)
    x, y, z = medium.GetInverse().Transform(Gf.Vec3d(*path.shot.subject))
    assert z < 0 and abs(x * focal) < -18 * z and abs(y * focal) < -10.125 * z


def assert_mesh_clear(mesh, rays):
    """Intersect each finite observer-to-lens ray with the USD face triangles."""
    points = np.asarray(mesh.GetPointsAttr().Get())
    if not len(points) or (points.max(0) < rays.min(0)).any() or (points.min(0) > rays.max(0)).any():
        return
    counts = np.asarray(mesh.GetFaceVertexCountsAttr().Get())
    indices = np.asarray(mesh.GetFaceVertexIndicesAttr().Get())
    starts = np.cumsum(counts) - counts
    fans = [starts[counts > k+1, None] + [0, k, k+1] for k in range(1, counts.max()-1)]
    faces = points[indices[np.vstack(fans)]]
    low, high = faces.min(axis=1), faces.max(axis=1)
    origin = rays[0]
    for end in rays[1:]:
        keep = ((low <= np.maximum(end, origin)) & (high >= np.minimum(end, origin))).all(axis=1)
        if not keep.any():
            continue
        a, b, c = faces[keep].transpose(1, 0, 2)
        u, v, s = b - a, c - a, origin - a
        direction = end - origin
        h = np.cross(direction, v)
        q = np.cross(s, u)
        det = np.einsum('ij,ij->i', u, h)
        inv = np.divide(1., det, out=np.zeros_like(det), where=np.abs(det) > 1e-10)
        x = np.einsum('ij,ij->i', s, h) * inv
        y = (q @ direction) * inv
        depth = np.einsum('ij,ij->i', v, q) * inv
        hit = (x >= 0) & (y >= 0) & (x + y <= 1) & (depth > 0) & (depth < 1)
        assert not hit.any(), (mesh.GetPath(), end)
