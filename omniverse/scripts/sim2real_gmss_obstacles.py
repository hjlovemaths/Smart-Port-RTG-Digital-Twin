"""HIT gantry collision exercise: calibrated RGB and simulated end laser returns."""

from math import radians, tan

import numpy as np

from sim2real_aiss_people import PeopleScene, detect_workers, optics as people_optics


# RTG220 local coordinates. The two sides of the wheel frame are the
# reference surfaces for HIT's 1 m outer and 1 + 2.75 m inner zones.
ENDS = {'C18': (-12.08, 1), 'C19': (-12.08, -1), 'C20': (12.08, -1), 'C21': (12.08, 1)}
INNER, OUTER = -11.585, -12.715
BUMPER = 6.40
INSET = .50
SIZE = np.array([1600., 900.])


def optics(camera):
    if camera in ENDS:
        x, sign = ENDS[camera]
        return (x, sign * 5.8, 4.65), (x, sign * 12., .85), (0., 0., 1.), 86.
    # Shift the lens clear of the Waisi room's overhang and see the full
    # 18 m strip at ground level. Keep the camera on its assigned side.
    if camera == 'C23':
        return (-14.2, 0., 9.8), (OUTER - .5, 0., 0.), (-1., 0., 0.), 100.
    x, y, z = people_optics(camera)[0]
    x = {'C9': -9.35, 'C22': -10.10}.get(camera, x)
    return (x, y, z), (INNER + 1.875, 0., 0.), (1., 0., 0.), 100. if camera == 'C22' else 67.


def _toolbox(stage, path, center):
    from pxr import Gf, UsdGeom

    root = UsdGeom.Xform.Define(stage, path)
    root.AddTranslateOp().Set(Gf.Vec3d(*center))

    def part(name, xyz, size, colour):
        shape = UsdGeom.Cube.Define(stage, path + '/' + name)
        shape.CreateSizeAttr(2.)
        shape.AddTranslateOp().Set(Gf.Vec3d(*xyz))
        shape.AddScaleOp().Set(Gf.Vec3f(*size) * .5)
        shape.CreateDisplayColorAttr([Gf.Vec3f(*colour)])

    red, charcoal, silver = (.92, .012, .006), (.017, .020, .024), (.65, .69, .70)
    part('Foot', (0, 0, .024), (.66, .346, .048), charcoal)
    part('Chest', (0, 0, .152), (.66, .34, .208), red)
    part('Rim', (0, 0, .262), (.68, .36, .012), charcoal)
    part('Lid', (0, 0, .302), (.68, .36, .068), red)
    part('Grip', (0, 0, .415), (.23, .035, .032), charcoal)
    for side, label in ((-1, 'L'), (1, 'R')):
        part('Post' + label, (side * .10, 0, .372), (.028, .032, .072), charcoal)
        for face, suffix in ((-1, 'A'), (1, 'B')):
            part('Latch' + label + suffix, (side * .215, face * .18, .25), (.07, .02, .094), silver)


def _intersect(kind, origin, rays):
    """First intersection with a unit USD primitive in its own coordinates."""
    if kind == 'Cube':
        near = (-1 - origin) / rays
        far = (1 - origin) / rays
        entry = np.minimum(near, far).max(axis=1)
        exit_ = np.maximum(near, far).min(axis=1)
    else:
        dims = 2 if kind == 'Cylinder' else 3
        v, p = rays[:, :dims], origin[:dims]
        a = np.einsum('ij,ij->i', v, v)
        b = v @ p
        delta = b * b - a * (p @ p - 1.)
        root = np.sqrt(np.maximum(0., delta))
        entry = np.where(delta >= 0, (-b - root) / a, np.inf)
        exit_ = (-b + root) / a
        if kind == 'Cylinder':
            z0, z1 = (-1 - origin[2]) / rays[:, 2], (1 - origin[2]) / rays[:, 2]
            entry = np.maximum(entry, np.minimum(z0, z1))
            exit_ = np.minimum(exit_, np.maximum(z0, z1))
    return np.where((entry > 0.) & (entry <= exit_), entry, np.inf)


class _EndScanner:
    """CPU rays against the exercise solids, independent of their semantic names.

    This is a geometric proxy for L18–L21, not the RTX LiDAR plug-in.
    Cache stationary USD shapes once. The scanner moves with the wheel frame.
    """

    def __init__(self, stage, path, camera):
        from pxr import Usd, UsdGeom

        self.x, self.sign = ENDS[camera]
        root = stage.GetPrimAtPath(path)
        cache = UsdGeom.XformCache()
        self.shapes = []
        bounds = []
        for prim in Usd.PrimRange(root):
            kind = prim.GetTypeName()
            if kind not in ('Sphere', 'Cylinder', 'Cube'):
                continue
            matrix = np.asarray(cache.ComputeRelativeTransform(prim, root)[0])
            self.shapes.append((kind, np.linalg.inv(matrix)))
            extent = np.abs(matrix[:3, :3]).sum(axis=0)
            bounds.extend((matrix[3, :3] - extent, matrix[3, :3] + extent))
        if self.shapes:
            self.low, self.high = np.min(bounds, axis=0), np.max(bounds, axis=0)
        dx, dz = np.meshgrid(np.linspace(-.35, .35, 113), np.linspace(-.45, .2, 105))
        self.rays = np.column_stack((dx.ravel(), np.full(dx.size, self.sign), dz.ravel()))
        self.rays[self.rays == 0] = 1e-10

    def scan(self, travel):
        """Return lateral, bumper-relative longitudinal and height coordinates in m."""
        if not self.shapes:
            return np.empty((0, 3))
        source = np.array([self.x, travel + self.sign * (BUMPER - INSET), 1.30])
        # Broad phase only culls rays, never supplies the reported range.
        near, far = (self.low - source) / self.rays, (self.high - source) / self.rays
        visible = np.minimum(near, far).max(axis=1) <= np.maximum(near, far).min(axis=1)
        rays = self.rays[visible]
        depth = np.full(len(rays), np.inf)
        for kind, transform in self.shapes:
            axes = transform[:3, :3]
            d = _intersect(kind, source @ axes + transform[3, :3], rays @ axes)
            np.minimum(d, depth, out=depth)
        hit = np.isfinite(depth)
        points = rays[hit] * depth[hit, None]
        points[:, 1] = self.sign * points[:, 1] - INSET
        points[:, 2] += source[2]
        return points


class ObstacleScene:
    def __init__(self, stage, path, camera, sample):
        from pxr import UsdGeom
        from sim2real_gmss_track import _runways

        actors = path + '/Obstacles'
        UsdGeom.Xform.Define(stage, actors)
        self.spec = optics(camera)
        self.scanner = None
        if camera in ENDS:
            x, sign = ENDS[camera]
            if sample == 'box':
                _toolbox(stage, actors + '/Toolbox', (x, sign * (BUMPER + 4.89), .006))
            if sample in ('walk', 'sudden'):
                y = sign * (BUMPER + (13.22 if sample == 'walk' else 3.22))
                self._worker(stage, actors, camera, (x, y, .006), 180. if sign > 0 else 0.)
            self.scanner = _EndScanner(stage, actors, camera)
        elif sample != 'clear':
            x = OUTER - .675 if camera == 'C23' else INNER + (.71 if sample == 'strip' else 2.375)
            y = 2.5 if camera in ('C9', 'C23') else -2.5
            floor = .006 if camera == 'C23' else -.067
            self._worker(stage, actors, camera, (x, y, floor), 180. if y > 0 else 0.)
        _runways(stage, path)

    @staticmethod
    def _worker(stage, path, camera, center, heading):
        actor = PeopleScene(stage, path, camera, 'walk', center=center)
        actor.position.Set(center)
        actor.heading.Set(heading)
        for _, shoulder, hip, knee in actor.joints:
            shoulder.Set(-6.)
            hip.Set(0.)
            knee.Set(0.)

    def move(self, travel):
        eye, aim, up, fov = self.spec
        delta = (0., travel, 0.)
        spec = tuple(np.add(eye, delta)), tuple(np.add(aim, delta)), up, fov
        return spec, self.scanner.scan(travel) if self.scanner else None


def _project(camera, points):
    eye, aim, up, fov = optics(camera)
    forward = np.subtract(aim, eye)
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, up)
    right /= np.linalg.norm(right)
    local = (np.asarray(points) - eye) @ np.stack((right, np.cross(forward, right), forward)).T
    focal = SIZE[0] / (2 * tan(radians(fov / 2)))
    return np.clip(SIZE / 2 + focal * local[:, :2] / local[:, 2:], 0., SIZE)


def _boundaries(camera):
    if camera in ENDS:
        x, sign = ENDS[camera]
        points = [(x + side, sign * (BUMPER + d), 0.) for d in (2.4, 4., 5., 16.) for side in (-1, 1)]
        edges = [(0, 6), (1, 7), (2, 3), (4, 5), (6, 7)]
    else:
        outer = camera == 'C23'
        xs = [OUTER - 1., OUTER] if outer else [INNER, INNER + 1., INNER + 3.75]
        points = [(x, y, -.067) for x in xs for y in (-9., 9.)]
        edges = [(0, 1), (2, 3), (0, len(points) - 2), (1, len(points) - 1)]
        if not outer:
            edges.append((4, 5))
    return _project(camera, points)[np.array(edges)].round(1).tolist()


def _pixel_box(box):
    return (np.asarray(box) * np.tile(SIZE, 2)).round(1).tolist()


def _side(camera, workers, result):
    outer = camera == 'C23'
    hits = []
    for box, (x, y, _) in workers:
        distance = OUTER - x if outer else x - INNER
        if abs(y) <= 9 and 0 <= distance <= (1. if outer else 3.75):
            hits.append(distance)
            result['boxes'].append(_pixel_box(box))
    if hits:
        distance = min(hits)
        result.update(distance=round(float(distance), 3), kind='person',
                      area='outer' if outer else 'strip' if distance <= 1. else 'lane')
    return result


def _red_case(rgb, lo, hi):
    h, w = rgb.shape[:2]
    x, y = (lo * (w, h) / SIZE).astype(int)
    u, v = (hi * (w, h) / SIZE).astype(int)
    crop = rgb[y:v, x:u]
    if not crop.size:
        return False
    r, g, b = crop.astype(np.int16).transpose(2, 0, 1)
    return ((r > g + 40) & (r > b + 40)).mean() >= .12


def read(rgb, camera, scan):
    """Fuse current JPEG pixels with the end cloud. No scenario or pose input."""
    area = 'end' if camera in ENDS else 'outer' if camera == 'C23' else 'lane'
    result = dict(valid=False, distance=None, kind=None, area=area, points=None,
                  boxes=[], lines=_boundaries(camera))
    workers = detect_workers(rgb, camera, spec=optics(camera))
    if workers is None:
        return result
    if camera not in ENDS:
        result['valid'] = True
        return _side(camera, workers, result)
    if not isinstance(scan, np.ndarray) or scan.ndim != 2 or scan.shape[1] != 3 or not np.isfinite(scan).all():
        return result
    x, sign = ENDS[camera]
    people = [(box, sign * y - BUMPER) for box, (u, y, _) in workers
              if abs(u - x) <= 1 and 0 <= sign * y - BUMPER <= 20.]
    mask = (np.abs(scan[:, 0]) <= 1.) & (scan[:, 1] >= 0.) & (scan[:, 1] <= 20.) & (scan[:, 2] > .04)
    points = scan[mask]
    result['points'] = len(points)
    if len(points) == 0:
        # A visual hit without its expected laser echo must not clear the lane.
        result['valid'] = not people
        return result
    if len(points) < 3:
        return result
    distance = float(points[:, 1].min())
    nearest = points[points[:, 1] <= distance + .8]
    projected = _project(camera, nearest * (1, sign, 1) + (x, sign * BUMPER, 0.))
    lo, hi = np.maximum(0., projected.min(axis=0) - 9), np.minimum(SIZE, projected.max(axis=0) + 9)
    box = np.r_[lo, hi - lo].round(1).tolist()
    kind = 'unknown'
    if any(abs(y - distance) < 1. for _, y in people):
        kind = 'person'
    elif nearest[:, 2].max() < .6 and _red_case(rgb, lo, hi):
        kind = 'box'
    result.update(valid=True, kind=kind, distance=round(distance, 3), boxes=[box])
    return result
