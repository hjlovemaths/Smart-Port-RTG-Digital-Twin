"""Static surveyed lighting and foundation footprints for the IECS truck routes."""

from collections import defaultdict
from math import atan2, ceil, cos, floor, hypot, remainder, sin, tau

from pxr import Usd, UsdGeom

from waigaoqiao_iecs_traffic import BODY_HALF_LENGTH, BODY_HALF_WIDTH, BODY_REACH, DECK_TO_BODY


FIXTURES = '/World/WaigaoqiaoReferenceFacilities/Lighting'
SURVEY_SOLIDS = ('/World/IECS_platform', '/World/IECS_pillar', '/World/IECS_poles')
CELL_M = 12.
CLEARANCE_M = .12


class RouteObstruction(ValueError):
    def __init__(self, x, y):
        self.position = x, y
        super().__init__(f'集卡车身无法安全绕开灯杆或水泥基座 ({x:.2f}, {y:.2f})')


def _hull(points):
    points = sorted({(p[0], p[1]) for p in points})
    sides = []
    for group in (points, reversed(points)):
        chain = []
        for point in group:
            while len(chain) >= 2:
                a, b = chain[-2:]
                if (b[0] - a[0]) * (point[1] - a[1]) > (b[1] - a[1]) * (point[0] - a[0]):
                    break
                chain.pop()
            chain.append(point)
        sides.extend(chain[:-1])
    return sides or points


class SurveyRoadClearance:
    @staticmethod
    def sources(stage):
        """Capture USD values on the Kit thread before building collision data."""
        transforms = UsdGeom.XformCache()
        for path in SURVEY_SOLIDS:
            prim = stage.GetPrimAtPath(path)
            if not prim or UsdGeom.Imageable(prim).ComputeVisibility() == UsdGeom.Tokens.invisible:
                continue
            mesh = UsdGeom.Mesh(prim)
            yield ('features', path, mesh.GetPointsAttr().Get(), transforms.GetLocalToWorldTransform(prim),
                   mesh.GetFaceVertexIndicesAttr().Get(), mesh.GetFaceVertexCountsAttr().Get(),
                   prim.GetAttribute('primvars:source_feature_index').Get())
        for kind in ('Road', 'Yard'):
            group = stage.GetPrimAtPath(f'{FIXTURES}/{kind}')
            if not group:
                continue
            for pole in group.GetChildren():
                if UsdGeom.Imageable(pole).ComputeVisibility() == UsdGeom.Tokens.invisible:
                    continue
                cap = transforms.GetLocalToWorldTransform(pole).ExtractTranslation()[2] + 4.7
                meshes = [(UsdGeom.Mesh(prim).GetPointsAttr().Get(), transforms.GetLocalToWorldTransform(prim))
                          for prim in Usd.PrimRange(pole, Usd.TraverseInstanceProxies()) if prim.IsA(UsdGeom.Mesh)]
                yield ('pole', str(pole.GetPath()), meshes, cap)

    def __init__(self, stage, pavement, *, sources=None):
        self.cells = defaultdict(list)
        for kind, path, *data in sources if sources is not None else self.sources(stage):
            if kind == 'pole':
                meshes, cap = data
                points = [p for vertices, matrix in meshes for point in vertices
                          if (p := matrix.Transform(point))[2] <= cap]
                self._insert(path, points, pavement)
                continue
            vertices_local, matrix, corners, counts, indices = data
            points = [matrix.Transform(point) for point in vertices_local]
            corners = list(corners)
            vertices = defaultdict(set)
            first = 0
            for index, count in zip(indices, counts):
                vertices[index].update(corners[first:first + count])
                first += count
            for index, ids in vertices.items():
                self._insert(f'{path}:{index}', [points[i] for i in ids], pavement)

    def _insert(self, name, points, pavement):
        if not points:
            return
        x, y, z = zip(*points)
        lo_x, hi_x, lo_y, hi_y = min(x), max(x), min(y), max(y)
        center_x, center_y = (lo_x + hi_x) / 2., (lo_y + hi_y) / 2.
        ground = pavement.height(center_x, center_y)
        if ground is not None and max(z) <= ground + .07:
            return
        half_x, half_y = (hi_x - lo_x) / 2. + CLEARANCE_M, (hi_y - lo_y) / 2. + CLEARANCE_M
        polygon = _hull(points)
        axes = []
        for a, b in zip(polygon, polygon[1:] + polygon[:1]):
            dx, dy = b[0] - a[0], b[1] - a[1]
            length = hypot(dx, dy)
            if length < 1e-8:
                continue
            u, v = -dy / length, dx / length
            projections = [x * u + y * v for x, y in polygon]
            axes.append((u, v, min(projections) - CLEARANCE_M, max(projections) + CLEARANCE_M))
        item = center_x, center_y, half_x, half_y, name, polygon, axes
        for cx in range(floor((lo_x - CLEARANCE_M - BODY_REACH) / CELL_M), floor((hi_x + CLEARANCE_M + BODY_REACH) / CELL_M) + 1):
            for cy in range(floor((lo_y - CLEARANCE_M - BODY_REACH) / CELL_M), floor((hi_y + CLEARANCE_M + BODY_REACH) / CELL_M) + 1):
                self.cells[cx, cy].append(item)

    def first_obstacle(self, x, y, heading):
        u, v = cos(heading), sin(heading)
        x, y = x + DECK_TO_BODY * u, y + DECK_TO_BODY * v
        a, b = abs(u), abs(v)
        span_x, span_y = BODY_HALF_LENGTH * a + BODY_HALF_WIDTH * b, BODY_HALF_LENGTH * b + BODY_HALF_WIDTH * a
        for ox, oy, ox_half, oy_half, name, polygon, axes in self.cells.get((floor(x / CELL_M), floor(y / CELL_M)), ()):
            dx, dy = ox - x, oy - y
            if (abs(dx) < span_x + ox_half and abs(dy) < span_y + oy_half
                    and abs(dx * u + dy * v) < BODY_HALF_LENGTH + ox_half * a + oy_half * b
                    and abs(dy * u - dx * v) < BODY_HALF_WIDTH + ox_half * b + oy_half * a):
                along = [px * u + py * v for px, py in polygon]
                along_center = x * u + y * v
                normal = [py * u - px * v for px, py in polygon]
                normal_center = y * u - x * v
                if (min(along) > along_center + BODY_HALF_LENGTH + CLEARANCE_M
                        or max(along) < along_center - BODY_HALF_LENGTH - CLEARANCE_M
                        or min(normal) > normal_center + BODY_HALF_WIDTH + CLEARANCE_M
                        or max(normal) < normal_center - BODY_HALF_WIDTH - CLEARANCE_M):
                    continue
                for nx, ny, low, high in axes:
                    center = x * nx + y * ny
                    extent = BODY_HALF_LENGTH * abs(u * nx + v * ny) + BODY_HALF_WIDTH * abs(u * ny - v * nx)
                    if center + extent < low or center - extent > high:
                        break
                else:
                    return name
        return ''

    def clear_sweep(self, first, last):
        dx, dy = last[0] - first[0], last[1] - first[1]
        turn = remainder(last[2] - first[2], tau)
        count = max(1, ceil(max(hypot(dx, dy), BODY_REACH * abs(turn)) / .55))
        for i in range(count + 1):
            t = i / count
            x, y = first[0] + dx * t, first[1] + dy * t
            if block := self.first_obstacle(x, y, first[2] + t * turn):
                return block
        return ''

    def _detour(self, samples, pavement, offsets, step):
        # Solve a short, bounded lateral lane-change corridor before reaching the obstacle.
        stops = list(range(0, len(samples) - 1, step)) + [len(samples) - 1]
        states = {0: (0., None, samples[0], None)}
        for i, station in enumerate(stops[1:], 1):
            x, y, heading = samples[station]
            candidates = (0,) if i == len(stops) - 1 else offsets
            previous = states
            states = {}
            for offset in candidates:
                pose = (x - sin(heading) * offset, y + cos(heading) * offset, heading)
                if self.first_obstacle(*pose) or pavement.height(*pose[:2]) is None:
                    continue
                for delta in (0, -1, 1, -2, 2):
                    source = previous.get(offset + delta)
                    if not source:
                        continue
                    old_pose = source[2]
                    travel_yaw = atan2(pose[1] - old_pose[1], pose[0] - old_pose[0])
                    nominal = abs(remainder(heading - old_pose[2], tau))
                    if min(abs(remainder(travel_yaw - angle, tau)) for angle in (heading, old_pose[2])) > .42 + .50 * nominal:
                        continue
                    first, last = (*old_pose[:2], travel_yaw), (*pose[:2], travel_yaw)
                    if self.clear_sweep(first, last):
                        continue
                    prior_yaw = source[3] if source[3] is not None else old_pose[2]
                    if self.clear_sweep((*old_pose[:2], prior_yaw), first):
                        continue
                    mid = ((first[0] + last[0]) / 2, (first[1] + last[1]) / 2, travel_yaw)
                    if pavement.height(*mid[:2]) is None:
                        continue
                    # Leave the mapped line only as needed. Drive a continuous offset through
                    # a row of obstacles instead of weaving back between individual poles.
                    cost = source[0] + .11 * abs(offset) + 2.5 * abs(delta)
                    if offset not in states or cost < states[offset][0]:
                        states[offset] = cost, source, pose, travel_yaw
            if not states:
                return
        state = states[0]
        result = []
        while state:
            result.append(state[2])
            state = state[1]
        result.reverse()
        # Resample the safe path and verify the rigid envelope including steering between legs.
        result = [result[0], *((p[0], p[1], atan2(b[1]-a[1], b[0]-a[0]))
                  for a, p, b in zip(result, result[1:], result[2:])), result[-1]]
        for first, last in zip(result, result[1:]):
            if self.clear_sweep(first, last):
                return
        return result

    def avoid(self, samples, pavement):
        """Replace only sections whose swept truck envelope reaches a surveyed fixture."""
        blocked = [i for i, (first, last) in enumerate(zip(samples, samples[1:]))
                   if self.clear_sweep(first, last)]
        if not blocked:
            return samples
        groups = []
        for i in blocked:
            # The approach and departure must start early enough to merge smoothly.
            low, high = max(0, i - 16), min(len(samples) - 1, i + 17)
            if groups and groups[-1][1] >= low:
                groups[-1][1] = high
            else:
                groups.append([low, high])
        output, cursor = [], 0
        for low, high in groups:
            part = samples[low:high + 1]
            alternative = None
            for step in (2, 1, 3, 4):
                alternative = self._detour(part, pavement, range(-12, 13), step)
                if alternative:
                    break
            if not alternative:
                x, y, _ = samples[next(i for i in blocked if low <= i < high)]
                raise RouteObstruction(x, y)
            output.extend(samples[cursor:low])
            output.extend(alternative)
            cursor = high + 1
        output.extend(samples[cursor:])
        return output
