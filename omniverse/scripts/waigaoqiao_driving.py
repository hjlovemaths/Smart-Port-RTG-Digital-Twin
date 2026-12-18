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
        self._bounds = []
        requested = {(math.floor(x / CELL), math.floor(y / CELL)) for x, y in targets} if targets else None
        surfaces = surfaces if surfaces is not None else self.surfaces(stage)
        route_cells = self._route_cells(requested)
        self._polygons = None
        if route_cells is not None:
            self._index_routes(surfaces, route_cells)
            return
        self.cells = defaultdict(list)
        for surface in surfaces:
            for face in self._faces(surface):
                z = face[0][2]
                if z < -.06 or any(abs(p[2] - z) > .0001 for p in face[1:]):
                    continue
                polygon = tuple((x, y) for x, y, _ in face)
                xs, ys = zip(*polygon)
                xmin, ymin, xmax, ymax = min(xs), min(ys), max(xs), max(ys)
                if xmax - xmin < 1e-6 or ymax - ymin < 1e-6:
                    continue
                self._bounds.append((xmin, ymin, xmax, ymax))
                entry = (xmin, ymin, xmax, ymax, polygon, z)
                for x in range(math.floor(xmin/CELL), math.floor(xmax/CELL) + 1):
                    for y in range(math.floor(ymin/CELL), math.floor(ymax/CELL) + 1):
                        if requested is None or (x, y) in requested:
                            self.cells[x, y].append(entry)
        if not self._bounds:
            raise ValueError('外高桥场景缺少已测绘的码头和引桥路面')

        # Most road positions have several overlapping faces. The first
        # containing face in height order is the top surface.
        for entries in self.cells.values():
            entries.sort(key=lambda entry: entry[-1], reverse=True)

    @property
    def bounds(self):
        # Only the manual driving surface needs a Python list of all rectangles.
        if self._bounds is None:
            self._bounds = list(map(tuple, self._rectangles.tolist()))
        return self._bounds

    @staticmethod
    def surfaces(stage, roles=PAVEMENT):
        cache = UsdGeom.XformCache()
        surfaces = list(stage.GetPrimAtPath('/World').GetChildren())
        parking = stage.GetPrimAtPath(f'{PARKING_PATH}/Pavement')
        if parking:
            surfaces.append(parking)
        for prim in surfaces:
            if prim.IsA(UsdGeom.Mesh) and prim.GetAttribute('userProperties:site_role').Get() in roles:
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
            if count <= 0:
                continue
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
        grid = np.zeros((x1 - x0 + 1, y1 - y0 + 1), dtype=bool)
        for x, y in requested:
            grid[x - x0, y - y0] = True
        return np, grid, x0, y0

    @staticmethod
    def _route_faces(surface, route_cells):
        points, indices, counts, matrix = surface
        np, grid, x0, y0 = route_cells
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
        low_cell = np.maximum(0, np.floor(lo[:, :2] / CELL).astype(np.int64) - (x0, y0))
        end_cell = np.minimum(grid.shape, np.floor(hi[:, :2] / CELL).astype(np.int64) - (x0, y0) + 1)
        span = end_cell - low_cell
        selected = ((z >= -.06) & (z - lo[:, 2] <= .0001) & (hi[:, 2] - z <= .0001) &
                    (hi[:, 0] - lo[:, 0] >= 1e-6) & (hi[:, 1] - lo[:, 1] >= 1e-6) &
                    (span[:, 0] > 0) & (span[:, 1] > 0))
        # Expand the clipped rectangles into cell/face pairs in native arrays.
        # Creating Python polygons for every surveyed triangle stalls Kit's update thread.
        candidates = np.flatnonzero(selected)
        sizes = span[candidates, 0] * span[candidates, 1]
        faces = np.repeat(candidates, sizes)
        offsets = np.arange(len(faces)) - np.repeat(sizes.cumsum() - sizes, sizes)
        dx, dy = np.divmod(offsets, span[faces, 1])
        x, y = low_cell[faces, 0] + dx, low_cell[faces, 1] + dy
        keep = grid[x, y]
        if not keep.any():
            return
        cells = x[keep] * grid.shape[1] + y[keep]
        ids, local = np.unique(faces[keep], return_inverse=True)
        boxes = np.column_stack((lo[ids, :2], hi[ids, :2]))
        return cells, local, boxes, z[ids], ordered[:, :2], start[ids], counts[ids]

    def _index_routes(self, surfaces, route_cells):
        np, grid, x0, y0 = route_cells
        pieces = []
        face_base = point_base = 0
        for surface in surfaces:
            data = self._route_faces(surface, route_cells)
            if data is None:
                continue
            cells, faces, boxes, z, points, start, counts = data
            pieces.append((cells, faces + face_base, boxes, z, points, start + point_base, counts))
            face_base += len(z)
            point_base += len(points)
        if not pieces:
            raise ValueError('外高桥场景缺少已测绘的码头和引桥路面')
        cells, faces, self._rectangles, self._z, self._points, self._start, counts = (
            np.concatenate(parts) for parts in zip(*pieces))
        self._stop = self._start + counts
        self._polygons = [None] * face_base
        self._bounds = None
        # Keep each tile's bounding boxes contiguous, ordered from the highest
        # pavement down. Only candidates at the query point need exact polygons.
        order = np.lexsort((-self._z[faces], cells))
        cells, faces = cells[order], faces[order]
        boxes = self._rectangles[faces].T.copy()
        splits = np.r_[0, np.flatnonzero(np.diff(cells)) + 1, len(cells)]
        self.cells = {}
        for first, last in zip(splits, splits[1:]):
            x, y = divmod(int(cells[first]), grid.shape[1])
            self.cells[x + x0, y + y0] = (*boxes[:, first:last], faces[first:last])

    def height(self, x, y):
        cell = self.cells.get((math.floor(x/CELL), math.floor(y/CELL)))
        if cell is None:
            return None
        if self._polygons is not None:
            xmin, ymin, xmax, ymax, faces = cell
            hits = (xmin <= x) & (x <= xmax) & (ymin <= y) & (y <= ymax)
            for index in faces[hits]:
                polygon = self._polygons[index]
                if polygon is None:
                    # Nearby wheel samples often test the same few triangles.
                    polygon = self._points[self._start[index]:self._stop[index]].tolist()
                    self._polygons[index] = polygon
                if contains((x, y), polygon):
                    return float(self._z[index])
            return None
        return next((z for xmin, ymin, xmax, ymax, polygon, z
                    in cell
                    if xmin <= x <= xmax and ymin <= y <= ymax and contains((x, y), polygon)),
                    None)

    def heights(self, xy, fallback):
        """Batch equivalent of height(), with an explicit value outside the mapped decks."""
        import numpy as np

        xy = np.asarray(xy, dtype=np.float64).reshape(-1, 2)
        if self._polygons is None:
            return np.array([fallback if (z := self.height(x, y)) is None else z for x, y in xy.tolist()])
        result = np.full(len(xy), fallback, dtype=np.float64)
        cells = np.floor(xy/CELL).astype(int)
        for tile in np.unique(cells, axis=0):
            cell = self.cells.get(tuple(tile))
            if cell is None:
                continue
            keys = np.flatnonzero((cells == tile).all(axis=1))
            x, y = xy[keys].T[:, :, None]
            xmin, ymin, xmax, ymax, faces = cell
            inside = (xmin <= x) & (x <= xmax) & (ymin <= y) & (y <= ymax)
            candidates = inside.any(axis=0)
            if not candidates.any():
                continue
            faces = faces[candidates]
            inside = inside[:, candidates]
            # Same ray parity rule as contains(), over all candidate polygons
            # in this tile. Shorter faces repeat their first point after closing.
            start, stop = self._start[faces], self._stop[faces]
            parity = np.zeros_like(inside)
            a, b = self._points[start].T
            for offset in range(1, (stop-start).max()+1):
                c, d = self._points[np.where(start+offset < stop, start+offset, start)].T
                crossing = a + (c-a)*(y-b)/np.where(d == b, 1., d-b)
                parity ^= ((b > y) != (d > y)) & (x < crossing)
                a, b = c, d
            inside &= parity
            hit = inside.any(axis=1)
            # Tile faces are already ordered from the highest pavement down.
            result[keys[hit]] = self._z[faces[inside[hit].argmax(axis=1)]]
        return result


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
