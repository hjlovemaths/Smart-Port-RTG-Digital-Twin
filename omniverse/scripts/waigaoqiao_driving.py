"""Pavement and container footprints for the surveyed Waigaoqiao stage."""
import math
from collections import defaultdict

from pxr import Gf, Usd, UsdGeom
from build_waigaoqiao_parking import PARKING_PATH
from waigaoqiao_operations import contains

SITE = '/World/PortMapData'
PAVEMENT = {'Landside', 'MainlineQuay', 'Approaches', 'Roads', 'MappedBaySurfaces', 'Parking'}
CELL = 32.
YARD_RTGS = '/World/SurveyYardRTGs'


class SurveyPavement:
    """Use the horizontal deck faces so diagonal bridges end at real edges."""

    def __init__(self, stage, *, targets=None, surfaces=None):
        self.cells = defaultdict(list)
        self.bounds = []
        requested = {(math.floor(x / CELL), math.floor(y / CELL)) for x, y in targets} if targets else None
        route_cells = self._route_cells(requested)
        for surface in surfaces if surfaces is not None else self.surfaces(stage):
            faces = self._route_faces(surface, route_cells) if route_cells else self._faces(surface)
            for face in faces:
                z = face[0][2]
                if z < -.06 or any(abs(p[2] - z) > .0001 for p in face[1:]):
                    continue
                polygon = tuple((x, y) for x, y, _ in face)
                xs, ys = zip(*polygon)
                xmin, ymin, xmax, ymax = min(xs), min(ys), max(xs), max(ys)
                if xmax - xmin < 1e-6 or ymax - ymin < 1e-6:
                    continue
                self.bounds.append((xmin, ymin, xmax, ymax))
                entry = (xmin, ymin, xmax, ymax, polygon, z)
                for x in range(math.floor(xmin/CELL), math.floor(xmax/CELL) + 1):
                    for y in range(math.floor(ymin/CELL), math.floor(ymax/CELL) + 1):
                        if requested is None or (x, y) in requested:
                            self.cells[x, y].append(entry)
        if not self.bounds:
            raise ValueError('外高桥场景缺少已测绘的码头和引桥路面')

        # Most road positions have several overlapping faces. The first
        # containing face in height order is the top surface.
        for entries in self.cells.values():
            entries.sort(key=lambda entry: entry[-1], reverse=True)

    @staticmethod
    def surfaces(stage):
        cache = UsdGeom.XformCache()
        surfaces = list(stage.GetPrimAtPath('/World').GetChildren())
        parking = stage.GetPrimAtPath(f'{PARKING_PATH}/Pavement')
        if parking:
            surfaces.append(parking)
        for prim in surfaces:
            if prim.IsA(UsdGeom.Mesh) and prim.GetAttribute('userProperties:site_role').Get() in PAVEMENT:
                mesh = UsdGeom.Mesh(prim)
                yield (mesh.GetPointsAttr().Get(), mesh.GetFaceVertexIndicesAttr().Get(),
                       mesh.GetFaceVertexCountsAttr().Get(), cache.GetLocalToWorldTransform(prim))

    @staticmethod
    def _faces(surface):
        points, indices, counts, matrix = surface
        vertices = [tuple(matrix.Transform(Gf.Vec3d(p))) for p in points]
        # Slice a Python copy. Slicing Vt arrays repeatedly copies their backing storage.
        indices = list(indices)
        cursor = 0
        for count in counts:
            yield [vertices[i] for i in indices[cursor:cursor + count]]
            cursor += count

    @staticmethod
    def _route_cells(requested):
        if not requested:
            return None
        try:
            import numpy as np
        except ImportError:
            return None
        nx, ny = zip(*requested)
        x0, y0, x1, y1 = min(nx), min(ny), max(nx), max(ny)
        grid = np.zeros((x1 - x0 + 2, y1 - y0 + 2), dtype=np.int32)
        for x, y in requested:
            grid[x - x0 + 1, y - y0 + 1] = 1
        # The prefix sums report whether any sampled cell intersects a face's bounds.
        return np, grid.cumsum(axis=0).cumsum(axis=1), x0, y0, x1, y1

    @staticmethod
    def _route_faces(surface, route_cells):
        points, indices, counts, matrix = surface
        np, grid, x0, y0, x1, y1 = route_cells
        counts = np.asarray(counts)
        counts = counts[counts > 0]
        if not len(counts):
            return
        indices = np.asarray(indices)
        transform = np.asarray(matrix, dtype=np.float64)
        vertices = np.asarray(points, dtype=np.float64) @ transform[:3, :3] + transform[3, :3]
        start = np.r_[0, counts[:-1].cumsum()]
        ordered = vertices[indices]
        lo, hi = np.minimum.reduceat(ordered, start, axis=0), np.maximum.reduceat(ordered, start, axis=0)
        z = ordered[start, 2]
        low_cell = np.floor(lo[:, :2] / CELL).astype(np.int64)
        high_cell = np.floor(hi[:, :2] / CELL).astype(np.int64)
        selected = ((z >= -.06) & (z - lo[:, 2] <= .0001) & (hi[:, 2] - z <= .0001) &
                    (high_cell[:, 0] >= x0) & (low_cell[:, 0] <= x1) &
                    (high_cell[:, 1] >= y0) & (low_cell[:, 1] <= y1))
        candidates = np.flatnonzero(selected)
        low_x, low_y = np.maximum(0, low_cell[candidates] - (x0, y0)).T
        high_x, high_y = np.minimum((x1 - x0 + 1, y1 - y0 + 1), high_cell[candidates] - (x0, y0) + 1).T
        occupied = grid[high_x, high_y] - grid[high_x, low_y] - grid[low_x, high_y] + grid[low_x, low_y]
        for i in candidates[occupied > 0]:
            yield ordered[start[i]:start[i] + counts[i]].tolist()

    def height(self, x, y):
        return next((z for xmin, ymin, xmax, ymax, polygon, z
                    in self.cells.get((math.floor(x/CELL), math.floor(y/CELL)), ())
                    if xmin <= x <= xmax and ymin <= y <= ymax and contains((x, y), polygon)),
                    None)


def yard_boxes(prim):
    """Get the bottom-tier obstacle rectangles and their local heading."""
    instancer = UsdGeom.PointInstancer(prim)
    ids = instancer.GetIdsAttr().Get()
    if not ids:
        return
    positions = instancer.GetPositionsAttr().Get()
    indices = instancer.GetProtoIndicesAttr().Get()
    mask = instancer.ComputeMaskAtTime(Usd.TimeCode.Default())
    matrix = UsdGeom.XformCache().GetLocalToWorldTransform(prim)
    axis = matrix.TransformDir(Gf.Vec3d.YAxis())
    angle = math.atan2(axis[1], axis[0])
    c, s = abs(math.cos(angle)), abs(math.sin(angle))
    prototypes = instancer.GetPrototypesRel().GetTargets()
    lengths = [12.192 if p.name.startswith('C40_') else 6.058 for p in prototypes]
    for i, (position, index, identity) in enumerate(zip(positions, indices, ids)):
        if identity % 10 != 1 or (mask and not mask[i]):
            continue
        width, length = 2.438 / 2, lengths[index] / 2
        x, y, _ = matrix.Transform(Gf.Vec3d(*position))
        dx, dy = length*c + width*s, length*s + width*c
        yield ((x-dx, y-dy, x+dx, y+dy, (x, y, length, width, angle)), f'{prim.GetPath()}#{identity}')


def static_rtg_boxes(prim):
    """Project the shared prototype's low hardware into the truck index."""
    rects = prim.GetAttribute('smartPort:truckObstacleRects').Get()
    if not rects:
        return
    matrix = UsdGeom.XformCache().GetLocalToWorldTransform(prim)
    axis = matrix.TransformDir(Gf.Vec3d.YAxis())
    angle = math.atan2(axis[1], axis[0])
    c, s = abs(axis[0]), abs(axis[1])
    path = prim.GetPath()
    for i, (left, near, right, far) in enumerate(rects):
        x, y, _ = matrix.Transform(Gf.Vec3d((left + right) / 2, (near + far) / 2, 0.))
        width, length = (right - left) / 2, (far - near) / 2
        dx, dy = length*c + width*s, length*s + width*c
        yield (x-dx, y-dy, x+dx, y+dy, (x, y, length, width, angle)), f'{path}#{i}'
