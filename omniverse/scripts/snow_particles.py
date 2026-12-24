"""Wind-driven snowfall in the surveyed, Z-up terminal. All lengths are metres."""
from weakref import WeakKeyDictionary

import numpy as np
from pxr import Gf, Sdf, Tf, Usd, UsdGeom, UsdShade, Vt

from rain_particle_motion import landing_heights
from rain_surface_effects import STOCK_PATHS, _stock_roofs, _survey_ground


FLAKES = "/World/SMART_PORT_SNOW/Flakes"
COUNTS = {"light": 1700, "medium": 4800, "heavy": 10500, "torrential": 18600}
_active = WeakKeyDictionary()


class _Surfaces:
    """Cache the terrain under the moving volume. Revisit box stacks when stock changes."""

    def __init__(self, stage):
        self.ground = _survey_ground(stage)
        self.bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
        self.anchor = None
        self.dirty = True
        self.last_scan = -1e9
        self.notice = Tf.Notice.Register(Usd.Notice.ObjectsChanged, self._changed, stage)

    def _changed(self, notice, sender):
        if self.dirty:
            return
        for path in notice.GetResyncedPaths():
            if any(path.HasPrefix(root) or root.HasPrefix(path) for root in STOCK_PATHS):
                self.dirty = True
                return
        for path in notice.GetChangedInfoOnlyPaths():
            if any(path.HasPrefix(root) for root in STOCK_PATHS):
                self.dirty = True
                return

    def refresh(self, stage, camera, now):
        # The outer field has an 18 m radius, leaving 6 m of travel on each side.
        moved = self.anchor is None or np.max(np.abs(camera[:2] - self.anchor)) > 6.
        if not moved and (not self.dirty or now - self.last_scan < .5):
            return
        if moved:
            self.anchor = camera[:2].copy()
            axis = np.arange(64, dtype=np.float32) * .75 - 23.625
            self.xy = np.stack(np.meshgrid(axis, axis), axis=-1).reshape(-1, 2) + self.anchor
            self.floor = self.ground(self.xy) if self.ground else np.full(len(self.xy), .13)
        if self.dirty:
            self.bounds.Clear()
        # The shared roof search extends farther downwind than upwind.
        roofs = _stock_roofs(stage, self.anchor - (10., 5.), self.bounds)
        self.heights = landing_heights(roofs, self.xy, self.floor).reshape(64, 64)
        self.last_scan = now
        self.dirty = False

    def sample(self, xy):
        x, y = np.clip(((xy - self.anchor + 24.) / .75).astype(int), 0, 63).T
        return self.heights[y, x]


class _Field:
    """Continuous trajectories replicated around the eye, with three density scales."""

    def __init__(self):
        n = max(COUNTS.values())
        rng = np.random.default_rng(1836)
        self.span = rng.choice(np.array([7., 17., 36.], np.float32), n, p=(.10, .26, .64))
        self.origin = rng.random((3, n), dtype=np.float32) * self.span
        self.phase = rng.uniform(0, np.pi * 2, n).astype(np.float32)
        self.frequency = rng.uniform(.7, 2.1, n).astype(np.float32)
        self.radius = rng.uniform(.002, .0085, n).astype(np.float32)
        self.speed = rng.uniform(.34, .85, n).astype(np.float32) + 75. * self.radius
        self.drag = rng.uniform(.28, .48, n).astype(np.float32)
        self.seconds = 0.
        self.travel = 0.
        self.points = np.empty((n, 6, 3), dtype=np.float32)

    def advance(self, dt, wind_speed, camera, count, surfaces):
        self.seconds += dt
        self.travel += dt * wind_speed
        x, y, z = self.origin[:, :count]
        phase = self.phase[:count]
        spin = self.seconds * self.frequency[:count] + phase
        drift = self.drag[:count] * self.travel
        # Slow lateral eddies and faster flutter superimposed on bulk advection.
        dx = x + drift + .19 * np.sin(spin) + .04 * np.sin(3.1 * spin)
        dy = y + .31 * drift + .16 * np.cos(1.24 * spin) + .05 * np.sin(2.4 * spin)
        dz = z - self.seconds * self.speed[:count] + .028 * np.sin(2. * spin)
        span = self.span[:count]
        half = span * .5
        # Wrap world points only at the edge. Moving the camera never translates
        # the visible flakes across ground markings or the face of a container.
        dx = np.remainder(dx - camera[0] + half, span) - half
        dy = np.remainder(dy - camera[1] + half, span) - half
        dz = np.remainder(dz - camera[2] + half, span) - half
        distance = np.sqrt(dx*dx + dy*dy + dz*dz)
        edge = np.maximum(np.maximum(np.abs(dx), np.abs(dy)), np.abs(dz))
        fade = np.clip((half - edge) * 12. / span, 0., 1.) * np.clip((distance - .3) * 2., 0., 1.)
        # Preserve a range of projected sizes after temporal antialiasing.
        # A fixed minimum screen radius made the distant flakes look alike.
        size = self.radius[:count]
        radius = np.minimum(size + (.0009 + .134 * size) * distance, .0038 * distance) * fade
        x, y, z = dx + camera[0], dy + camera[1], dz + camera[2]
        if surfaces is not None:
            floor = surfaces.sample(np.column_stack((x, y)))
            radius = np.minimum(radius, np.maximum(0., z - floor))
            z = np.maximum(z, floor)

        # A slightly asymmetric six-sided plate tumbles around its own two axes.
        # The two-sided snow material catches the sky as well as yard lighting.
        turn = 1.86 * spin + phase
        tilt = .86 + .69 * np.sin(2.22 * spin)
        c, s = np.cos(turn), np.sin(turn)
        u = radius * c
        v = radius * s
        tilt_cos = .81 * np.cos(tilt)
        a, b, h = -v * tilt_cos, u * tilt_cos, .81 * radius * np.sin(tilt)
        points = self.points[:count]
        for i, (along, across) in enumerate(((1., 0.), (.55, .72), (-.35, .96),
                                              (-.94, .09), (-.54, -.72), (.32, -1.))):
            points[:, i, 0] = x + along * u + across * a
            points[:, i, 1] = y + along * v + across * b
            points[:, i, 2] = z + across * h
        return points.reshape(-1, 3)


class _Snowfall:
    def __init__(self, stage):
        self.field = _Field()
        self.surfaces = None
        self.last = None
        self.count = 0
        self.daylight = None
        self.center = None
        mesh = UsdGeom.Mesh.Define(stage, FLAKES)
        mesh.CreateSubdivisionSchemeAttr("none")
        mesh.CreateDoubleSidedAttr(True)
        mesh.CreateVisibilityAttr("inherited")
        self.points = mesh.CreatePointsAttr()
        self.extent = mesh.CreateExtentAttr()
        self.counts = mesh.CreateFaceVertexCountsAttr()
        self.indices = mesh.CreateFaceVertexIndicesAttr()
        material = UsdShade.Material.Define(stage, FLAKES + "/Ice")
        shader = UsdShade.Shader.Define(stage, FLAKES + "/Ice/Surface")
        shader.CreateIdAttr("UsdPreviewSurface")
        shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(.76, .82, .9))
        shader.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(.86)
        self.emission = shader.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f)
        material.CreateSurfaceOutput().ConnectToSource(shader.CreateOutput("surface", Sdf.ValueTypeNames.Token))
        UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(material)

    def update(self, stage, now, count, wind_speed, camera, daylight):
        dt = 0. if self.last is None else now - self.last
        if self.last is not None and 0. <= dt < 1/60 and count == self.count and daylight == self.daylight:
            return
        self.last = now
        # In aerial shots every flake is above the top tier of cargo.
        nearby = camera[2] < 46.
        if nearby:
            if self.surfaces is None:
                self.surfaces = _Surfaces(stage)
            self.surfaces.refresh(stage, camera, now)
        array = self.field.advance(max(0., min(dt, .2)), wind_speed, camera, count,
                                    self.surfaces if nearby else None)
        with Sdf.ChangeBlock():
            if self.center is None or np.max(np.abs(camera - self.center)) > 10.:
                self.center = camera.copy()
                self.extent.Set([Gf.Vec3f(*(camera + offset).tolist()) for offset in (-29., 29.)])
            if count != self.count:
                self.counts.Set(Vt.IntArray.FromNumpy(np.full(count, 6, np.int32)))
                self.indices.Set(Vt.IntArray.FromNumpy(np.arange(count * 6, dtype=np.int32)))
                self.count = count
            if self.daylight != daylight:
                self.daylight = daylight
                self.emission.Set(Gf.Vec3f(.92, .96, 1.) * (1.75 + 23. * daylight))
            self.points.Set(Vt.Vec3fArray.FromNumpy(array))


def update(stage, elapsed_seconds, amount, wind_speed, anchor, daylight):
    """Update the one dynamic mesh in the caller's session edit context."""
    camera = np.asarray((*anchor, 1.6) if len(anchor) == 2 else anchor, dtype=np.float32)
    if stage not in _active:
        _active[stage] = _Snowfall(stage)
    _active[stage].update(stage, elapsed_seconds, COUNTS[amount], wind_speed, camera, daylight)
    return True


def clear(stage):
    snowfall = _active.pop(stage, None)
    if snowfall and snowfall.surfaces:
        snowfall.surfaces.notice.Revoke()
    mesh = UsdGeom.Mesh.Get(stage, FLAKES)
    if mesh:
        mesh.CreateVisibilityAttr("invisible")
