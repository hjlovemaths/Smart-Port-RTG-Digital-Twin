"""Vectorized rain motion: each drop reaches the road before it wraps.

Keep the authored crossed ribbons and fixed topology. Only one packed point
buffer per visible batch changes; there are no per-drop USD prims/collisions.
"""
import numpy as np


def landing_heights(roofs, xy_at_zero, floor, wind=(0., 0.)):
    """Highest hit along a slanted ray, shared by streaks and fine droplets.

    Project the roof centres to Z=0 along the rainfall direction. The resulting
    2D test also works for the angled stack rows at Waigaoqiao.
    """
    if not len(roofs):
        return floor.copy()
    rects = np.asarray(roofs, dtype=np.float32)
    if rects.shape[1] == 5:  # Legacy axis-aligned container bounds.
        x0, y0, x1, y1, z = rects.T
        x, y = (x0 + x1)*.5, (y0 + y1)*.5
        half_x, half_y = (x1 - x0)*.5, (y1 - y0)*.5
        c, s = 1., 0.
    else:
        x, y, half_x, half_y, z, c, s = rects.T
    dx = xy_at_zero[:, 0, None] - (x + z*wind[0])
    dy = xy_at_zero[:, 1, None] - (y + z*wind[1])
    hit = (np.abs(dx*c + dy*s) <= half_x) & (np.abs(dy*c - dx*s) <= half_y)
    return np.maximum(floor, np.where(hit, z, -np.inf).max(axis=1))


class RainPointBatch:
    def __init__(self, points, phase=0.0, surface_z=.13, ceiling_z=28.0):
        self.base = np.asarray(points, dtype=np.float32).reshape(-1, 8, 3).copy()
        self.points = self.base.copy()
        self.surface_z = surface_z
        self.ceiling_z = ceiling_z
        self.floor = np.full(len(self.base), surface_z, dtype=np.float32)
        self.height = ceiling_z - surface_z
        # Each ribbon pair is one drop. Seed its phase from the original
        # emitter height, spreading all drops over the whole rain column.
        top = self.base[:, 0, 2]
        self.fraction = np.remainder((top - 20.0)/8.0 + phase, 1.0)
        self.phase = self.fraction*self.height
        self.local_z = self.base[:, :, 2] - top[:, None]
        self.length = -self.local_z.min(axis=1)
        # Keep the authored ribbon widths, but replace the baked lean with
        # the actual trajectory. A windless drop should be vertical.
        self.origin = (self.base[:, 0, :2] + self.base[:, 1, :2])*.5
        head_xy = (self.base[:, 2, :2] + self.base[:, 3, :2])*.5
        self.base[:, [2, 3, 6, 7], :2] += (self.origin - head_xy)[:, None, :]
        self.landing_z = self.floor.copy()
        self.landing_points = np.zeros((len(top), 3), dtype=np.float32)
        self.previous_cycles = None
        self.contacts = np.empty((0, 3), dtype=np.float32)
        self.surface_key = None
        self.ground_key = None

    def set_surfaces(self, roofs, anchor=(0., 0.), wind_speed=4.5, ground=None):
        """Intersect each slanted trajectory with the highest horizontal roof.

        Only re-sample the static pavement on anchor or wind changes. Moving
        boxes can invalidate a roof without changing any of the roads.
        """
        wind = np.array([.035, .011], dtype=np.float32)*wind_speed
        xy = self.origin + self.ceiling_z*wind + np.asarray(anchor, dtype=np.float32)
        key = ground, tuple(anchor), wind_speed
        if key != self.ground_key:
            self.floor[:] = ground(xy) if ground else self.surface_z
            self.height = self.ceiling_z - self.floor
            self.phase = self.fraction*self.height
            self.ground_key = key
        self.landing_z = landing_heights(roofs, xy, self.floor, wind)
        self.landing_points[:, :2] = self.origin + (self.ceiling_z - self.landing_z[:, None])*wind
        self.landing_points[:, 2] = self.landing_z
        # Changing surfaces must not create a burst of retrospective impacts.
        self.previous_cycles = None

    def update(self, fall_travel, wind_speed):
        tail_z = np.remainder(self.phase - fall_travel, self.height) + self.floor
        # Clip the leading end at the road while the tail finishes falling.
        # A drop only respawns when its *entire* streak has reached the road.
        np.maximum(tail_z[:, None] + self.local_z, self.landing_z[:, None], out=self.points[:, :, 2])
        drift = (self.ceiling_z - self.points[:, :, 2])*wind_speed
        self.points[:, :, 0] = self.base[:, :, 0] + drift*.035
        self.points[:, :, 1] = self.base[:, :, 1] + drift*.011
        consumed = tail_z <= self.landing_z
        self.points[consumed] = self.landing_points[consumed, None, :]
        threshold = self.landing_z - self.floor + self.length
        cycles = np.floor((fall_travel - self.phase + threshold)/self.height)
        hit = (cycles > self.previous_cycles) if self.previous_cycles is not None else np.zeros(len(cycles), dtype=bool)
        self.contacts = self.landing_points[hit].copy()
        self.previous_cycles = cycles
        return self.points.reshape(-1, 3)


class RainSplashPool:
    """Fixed-size pooled ripples and ballistic spray, shared by road and roofs."""
    CAPACITY = 128
    LIFETIME = .28
    VERTICES = 36  # Six ring quads and four three-vertex droplets (16 triangles).

    def __init__(self):
        self.born = np.full(self.CAPACITY, -1e9)
        self.centers = np.zeros((self.CAPACITY, 3), dtype=np.float32)
        self.scales = np.ones(self.CAPACITY, dtype=np.float32)
        self.points = np.zeros((self.CAPACITY, self.VERTICES, 3), dtype=np.float32)
        self.cursor = 0
        self.total_ground = self.total_roof = 0
        # Decorrelate the small rings and the ballistic fans even in a burst.
        # Precompute directions once; the render thread only updates radii.
        rng = np.random.default_rng(1247)
        rotation = rng.uniform(0., 2*np.pi, (self.CAPACITY, 1))
        self.spread = rng.uniform(.68, 1.08, self.CAPACITY).astype(np.float32)
        angles = rotation - (np.repeat(np.arange(6), 4) + np.tile([0, 1, 1, 0], 6))*np.pi/3
        self.ring = np.stack((np.cos(angles), np.sin(angles)), axis=-1).astype(np.float32)
        self.outer = np.tile([0., 0., 1., 1.], 6).astype(np.float32)
        angles = rotation + np.arange(4)*np.pi/2 + rng.uniform(-.5, .5, (self.CAPACITY, 4))
        self.spray = np.stack((np.cos(angles), np.sin(angles)), axis=-1).astype(np.float32)
        self.speed = rng.uniform(.65, 1.3, (self.CAPACITY, 4)).astype(np.float32)

    def spawn(self, positions, now, scale=1.):
        if not len(positions):
            return
        positions = np.asarray(positions, dtype=np.float32)[-self.CAPACITY:]
        slots = (self.cursor + np.arange(len(positions))) % self.CAPACITY
        self.centers[slots] = positions
        self.born[slots] = now
        self.scales[slots] = scale
        self.cursor = (self.cursor + len(positions)) % self.CAPACITY
        self.total_roof += int(np.count_nonzero(positions[:, 2] > .5))
        self.total_ground += int(np.count_nonzero(positions[:, 2] <= .5))

    def update(self, now):
        age = np.clip(now-self.born, 0., self.LIFETIME)
        t = (age/self.LIFETIME).astype(np.float32)
        active = (t < 1).astype(np.float32)
        radius = (.008 + .105*t)*self.spread*active
        width = .006*(1-t)*active
        self.points[:] = self.centers[:, None, :]
        self.points[:, :24, :2] += self.ring*(radius[:, None, None]+self.outer[None, :, None]*width[:, None, None])
        # A shallow crest catches a moving highlight on top of the wet film.
        self.points[:, :24, 2] += .002*active[:, None] + .12*width[:, None]*(1-self.outer)
        spray = self.points[:, 24:, :].reshape(self.CAPACITY, 4, 3, 3)
        spray[:, :, :, :2] += self.spray[:, :, None, :]*(radius[:, None, None, None]*.8)
        h = np.maximum(0., age[:, None]*(self.speed - 4.905*age[:, None]))
        size = width[:, None]*(h > 0.)
        spray[:, :, :, 2] += h[:, :, None]
        spray[:, :, 0, :2] -= self.spray*size[:, :, None]*.6
        spray[:, :, 1, :2] += self.spray*size[:, :, None]*.6
        spray[:, :, 2, 2] += .026*(1-t[:, None])*(h > 0.)
        self.points[:] = self.centers[:, None, :] + (self.points-self.centers[:, None, :])*self.scales[:, None, None]
        return self.points.reshape(-1, 3)

    @classmethod
    def topology(cls):
        counts = [4]*6 + [3]*4
        return counts*cls.CAPACITY, list(range(cls.CAPACITY*cls.VERTICES))
