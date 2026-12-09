"""Static 1C stock and usable ground supports for the manual CAD RTG."""

from itertools import chain
from math import inf

from pxr import Gf, Usd, UsdGeom

from waigaoqiao_kit_population import HEIGHT, ROOT, WIDTH, inside_bay


BOX_LENGTH = 12.192
STOCK_MARGIN = .025
# Measured around the native expanded CAD spreader's engagement datum. The
# end cameras extend past the frame. The last dimension is below that datum.
SPREADER_ENVELOPE = (6.279, 1.371, .244)
PARKED_TRUCK = '/World/ParkedYardTrucks/Group1_Bay01'
DRIVEN_TRUCK = '/World/TruckDriverDemo/Truck'


def _interval(start, end, low, high):
    delta = end - start
    if abs(delta) < 1e-9:
        return (0., 1.) if low <= start <= high else (inf, -inf)
    return tuple(sorted(((low - start) / delta, (high - start) / delta)))


class YardTravel:
    """Keep the moving rig's load clear of the actual visible stack geometry."""

    def __init__(self, stage, yard, origin, axes, limits, pickup_height, travel_clearance):
        self.stage = stage
        self.origin = origin
        self.axes = axes
        self.travel_clearance = travel_clearance
        cache = UsdGeom.XformCache()
        axis_transform = Gf.Matrix4d(1)
        for i in range(3):
            axis_transform.SetRow(i, Gf.Vec4d(*(axis[i] for axis in self.axes), 0.))
        self.projection = Gf.Matrix4d(1).SetTranslate(-origin) * axis_transform
        self.spreader_size = SPREADER_ENVELOPE
        self.load_size = (max(BOX_LENGTH / 2, self.spreader_size[0]), max(WIDTH / 2, self.spreader_size[1]),
                          max(pickup_height, self.spreader_size[2]))
        stock = UsdGeom.PointInstancer.Get(stage, f'{ROOT}/Yards/Yard_1C')
        self.obstacles = []
        if stock:
            to_local = cache.GetLocalToWorldTransform(stock.GetPrim()) * self.projection
            names = [p.name for p in stock.GetPrototypesRel().GetTargets()]
            mask = stock.ComputeMaskAtTime(Usd.TimeCode.Default())
            for i, (point, prototype) in enumerate(zip(stock.GetPositionsAttr().Get(), stock.GetProtoIndicesAttr().Get())):
                if mask and not mask[i]:
                    continue
                x, y, z = to_local.Transform(Gf.Vec3d(point))
                half_length = BOX_LENGTH / 2 if names[prototype].startswith('C40_') else 6.058 / 2
                self.obstacles.append((x, y, z + HEIGHT, half_length, WIDTH / 2))
        truck = stage.GetPrimAtPath(PARKED_TRUCK)
        self.truck_corners = ()
        if truck:
            # Blender's source meshes store site-aligned points. Project those
            # vertices before bounding them, then retain the corners in truck
            # local coordinates so they also follow a driven truck.
            width_frame = Gf.Range3d()
            for prim in Usd.PrimRange(truck, Usd.TraverseInstanceProxies()):
                mesh = UsdGeom.Mesh(prim)
                if mesh and mesh.GetVisibilityAttr().Get() != UsdGeom.Tokens.invisible:
                    transform = cache.GetLocalToWorldTransform(prim) * self.projection
                    for point in mesh.GetPointsAttr().Get():
                        width_frame.UnionWith(transform.Transform(Gf.Vec3d(point)))
            if not width_frame.IsEmpty():
                local = (cache.GetLocalToWorldTransform(truck) * self.projection).GetInverse()
                self.truck_corners = tuple(local.Transform(width_frame.GetCorner(i)) for i in range(8))
        self.slots = self._slots(yard, limits)

    def project(self, point):
        delta = point - self.origin
        return tuple(Gf.Dot(delta, axis) for axis in self.axes)

    def _slots(self, yard, limits):
        def data(key):
            return yard.GetAttribute(f'iecs:{key}').Get()

        rows = data('stackRowCenters')
        bays = data('bayNumbers') or ()
        centres = data('bayCentersENU') or ()
        corners = data('bayCornersENU') or ()
        along = self.axes[0]

        def across_along(point):
            x, y, _ = self.project(Gf.Vec3d(*point, 0.))
            return y, x

        slots = {}
        for index, (bay, centre) in enumerate(zip(bays, centres)):
            if bay % 2:
                continue
            border = list(map(across_along, corners[index * 4:index * 4 + 4]))
            for row, anchor in enumerate(rows, 1):
                pos = anchor + along * Gf.Dot(Gf.Vec3d(*centre, anchor[2]) - anchor, along)
                x, y, _ = self.project(pos)
                if (all(lo <= p <= hi for p, (lo, hi) in zip((x, y), limits[:2])) and
                        inside_bay(y, x, BOX_LENGTH, border) and
                        self._floor((x, y), self.load_size[:2], STOCK_MARGIN) == -inf):
                    slots[f'1C/{bay:03d}/R{row:02d}'] = pos
        return slots

    def _truck_obstacle(self):
        if not self.truck_corners:
            return ()
        truck = self.stage.GetPrimAtPath(DRIVEN_TRUCK) or self.stage.GetPrimAtPath(PARKED_TRUCK)
        if not truck or UsdGeom.Imageable(truck).ComputeVisibility() == 'invisible':
            return ()
        transform = UsdGeom.XformCache().GetLocalToWorldTransform(truck) * self.projection
        rectangle = Gf.Range3d()
        for point in self.truck_corners:
            rectangle.UnionWith(transform.Transform(point))
        x, y, _ = rectangle.GetMidpoint()
        length, width, _ = rectangle.GetSize()
        return ((x, y, rectangle.GetMax()[2], length / 2, width / 2),)

    def _floor(self, point, half_size, clearance, extra_obstacles=()):
        x, y = point
        width, length = half_size[1] + clearance, half_size[0] + clearance
        return max((z for ox, oy, z, hl, hw in chain(self.obstacles, extra_obstacles)
                    if abs(ox - x) < hl + length and abs(oy - y) < hw + width), default=-inf)

    def _conflict(self, start, target, half_size, clearance, below, extra_obstacles):
        length, width = (h + STOCK_MARGIN for h in half_size)
        for x, y, roof, half_length, half_width in chain(self.obstacles, extra_obstacles):
            lx, hx = _interval(start[0], target[0], x - half_length - length, x + half_length + length)
            ly, hy = _interval(start[1], target[1], y - half_width - width, y + half_width + width)
            enter, leave = max(0., lx, ly), min(1., hx, hy)
            if enter <= leave:
                delta_z = target[2] - start[2]
                contact_z = start[2] + delta_z * (enter if delta_z >= 0 else leave)
                if contact_z - below < roof + clearance - 1e-7:
                    return True
        return False

    def restrict(self, start, target, locked):
        """Check the continuous moving envelope and allow upward recovery."""
        length, width, below = self.load_size if locked else self.spreader_size
        reason = ''
        truck = self._truck_obstacle()
        if target[:2] != start[:2]:
            clearance = self.travel_clearance if locked else STOCK_MARGIN
            if self._conflict(start, target, (length, width), clearance, below, truck):
                target = (*start[:2], target[2])
                reason = '堆箱或车辆净空不足，请先起升再平移'
        if target[2] < start[2]:
            floor = self._floor(target[:2], (length, width), STOCK_MARGIN, truck)
            stop = floor + below + STOCK_MARGIN
            if target[2] < stop:
                target = (*target[:2], max(target[2], min(start[2], stop)))
                reason = reason or '下方有堆箱或车辆，吊具或箱体已到净空限位'
        return target, reason
