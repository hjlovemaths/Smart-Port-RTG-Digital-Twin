"""Read first-tier targets from the yellow L strokes on the Waisi pavement."""

import math

import numpy as np
from pxr import UsdGeom

from port_container_markings import stock_path


# Rectified orthographic sampling of the marking plane, 4 mm per pixel.
PIXELS_PER_M = 250.
SIGNS = ((-1, 1), (1, 1), (-1, -1), (1, -1))


def _paint(stage, area, basis):
    """Project native paint faces into the yard frame, omitting charcoal outlines."""
    mesh = UsdGeom.Mesh.Get(stage, stock_path(area) + '_Corners')
    if not mesh or mesh.ComputeVisibility() == UsdGeom.Tokens.invisible:
        return None
    points = mesh.GetPointsAttr().Get()
    indices = mesh.GetFaceVertexIndicesAttr().Get()
    counts = mesh.GetFaceVertexCountsAttr().Get()
    colors = mesh.GetDisplayColorPrimvar().ComputeFlattened()
    if not points or not indices or not counts or not colors or len(colors) != len(counts):
        return None
    # Only the two yellow, axis-aligned quads that form each L are measured.
    indices = np.asarray(indices)
    if (len(indices) != 4 * len(counts) or np.any(np.asarray(counts) != 4)
            or indices.min() < 0 or indices.max() >= len(points)):
        return None
    red, green, blue = np.asarray(colors).T
    yellow = (red > .55) & (green > .35) & (blue < .25)
    faces = indices.reshape(-1, 4)[yellow]
    matrix = np.asarray(UsdGeom.XformCache().GetLocalToWorldTransform(mesh.GetPrim()))
    xy = (np.asarray(points) @ matrix[:3, :2] + matrix[3, :2]) @ basis
    # For these aligned rectangles the first/last occupied pixels are obtained
    # directly from the projected edges. No full-yard framebuffer is needed.
    pixels = np.rint(xy[faces] * PIXELS_PER_M) / PIXELS_PER_M
    return np.stack((pixels.min(axis=1), pixels.max(axis=1)), axis=1)


def _junction(faces, signs):
    """Mirror a quadrant and intersect two touching, perpendicular strokes."""
    strokes = faces * signs
    low, high = strokes.min(axis=1), strokes.max(axis=1)
    dx, dy = (high - low).T
    horizontal = np.flatnonzero((dx > .32) & (dx < .56) & (dy > .04) & (dy < .09))
    vertical = np.flatnonzero((dy > .32) & (dy < .56) & (dx > .04) & (dx < .09))
    candidates = []
    for h in horizontal:
        for v in vertical:
            # A neighbouring slot can be just 10 cm away. Its outward-facing
            # arm cannot share this L's seam and must never fill a missing leg.
            if abs(high[h, 0] - high[v, 0]) > .012 or abs(low[h, 1] - high[v, 1]) > .012:
                continue
            x, y = (low[v, 0] + high[v, 0]) / 2, (low[h, 1] + high[h, 1]) / 2
            corner = np.array([[x, y], [low[h, 0], y], [x, low[v, 1]]]) * signs
            point, across, along = corner.round(6).tolist()
            candidates.append(dict(point=point, lines=[across + point, along + point]))
    return candidates[0] if len(candidates) == 1 else None


def _target(bay, row, bounds, basis):
    result = dict(bay=bay, row=row['row'], status='occupied' if row['tier'] else 'missing',
                  center=None, offsetMm=None, errorMm=None, corners=[None] * 4)
    if row['tier'] or bounds is None:
        return result
    east, north, z = row['position']
    origin = np.array([east, north]) @ basis
    local = bounds - origin
    centres = local.mean(axis=1)
    for i, signs in enumerate(SIGNS):
        # Survey position determines the search windows, never a missing corner.
        x, y = (centres * signs).T
        roi = (x > .70) & (x < 1.55) & (y > 2.50) & (y < 3.35)
        result['corners'][i] = _junction(local[roi], signs)
    if all(result['corners']):
        offset = np.mean([corner['point'] for corner in result['corners']], axis=0)
        error = round(math.hypot(*offset) * 1000, 3)
        center = (origin + offset) @ basis.T
        result.update(status='ok' if error < 30 else 'offset', center=[*center.round(6).tolist(), z],
                      offsetMm=(offset * 1000).round(3).tolist(), errorMm=error)
    return result


class CornerDetector:
    """Reuse a view's last result while markings, survey and occupancy agree.

    ENU centre in metres. Local points and line endpoints are metres from the
    survey centre, x across and y along increasing bay numbers. In this frame
    the corner order is top left, top right, bottom left, bottom right.
    """

    def __init__(self):
        self._key = None

    def sample(self, stage, data):
        ax, ay = data['axis']
        basis = np.array([[ay, ax], [-ax, ay]])
        bounds = _paint(stage, data['area'], basis)
        slots = [(b['bay'], row) for b in data['bays'] for row in b['rows']]
        key = (data['area'], ax, ay, None if bounds is None else bounds.tobytes(),
               tuple((bay, r['row'], r['tier'], tuple(r['position'])) for bay, r in slots))
        if self._key != key:
            self._results = [_target(bay, row, bounds, basis) for bay, row in slots]
            self._key = key
        return self._results
