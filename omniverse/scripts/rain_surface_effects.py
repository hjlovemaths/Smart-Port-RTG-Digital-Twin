"""USD integration for cached pavement, container roofs and one splash mesh."""
import numpy as np
from pxr import Gf, Sdf, Tf, Usd, UsdGeom, UsdShade, Vt
from rain_particle_motion import RainSplashPool, landing_heights

LIVE_ROOT = '/World/LiveContainers'
YARD_ROOTS = ('/World/PortPopulation/Yards', '/World/RTG220TaskVisuals/Bays')
STOCK_PATHS = tuple(map(Sdf.Path, (LIVE_ROOT, *YARD_ROOTS)))
SPLASH_PATH = '/World/SMART_PORT_WEATHER/Rain/AirRain/ContactSplashes'
MOTION_PATH = '/World/SMART_PORT_WEATHER/Rain/AirRain/FallingDrops'


def _survey_ground(stage):
    """Use the existing truck pavement index, including raised RTG wheel lanes."""
    land = stage.GetPrimAtPath('/World/Landside')
    if not land or not land.IsA(UsdGeom.Mesh):
        return None
    from waigaoqiao_driving import CELL, PAVEMENT, SurveyPavement

    # Request all port cells once. Re-indexing 450k triangles as the camera
    # crosses a grid line would stall the renderer.
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render'])
    bounds = cache.ComputeWorldBound(land).ComputeAlignedBox()
    quay = stage.GetPrimAtPath('/World/MainlineQuay')
    if quay:
        bounds.UnionWith(cache.ComputeWorldBound(quay).ComputeAlignedBox())
    if bounds.IsEmpty():
        return None
    lo, hi = bounds.GetMin(), bounds.GetMax()
    targets = [(x, y) for x in np.arange(lo[0], hi[0]+CELL, CELL)
               for y in np.arange(lo[1], hi[1]+CELL, CELL)]
    water = stage.GetPrimAtPath('/World/Water')
    water_bounds = cache.ComputeWorldBound(water).ComputeAlignedBox() if water else None
    sea_z = water_bounds.GetMax()[2] if water_bounds and not water_bounds.IsEmpty() else lo[2]
    roles = PAVEMENT | {'FittedBays', 'Markings', 'MappedBayOutlines'}
    surfaces = (data for data in SurveyPavement.surfaces(stage, roles=roles) if all(data[:3]))
    try:
        pavement = SurveyPavement(stage, targets=targets, surfaces=surfaces)
    except ValueError:  # Empty or partially loaded survey.
        return None
    return lambda xy: pavement.heights(xy, sea_z)


def _yard_roofs(stage, anchor, cache):
    """Read visible 20/40 ft stock in the yawed ENU frame of each stack field."""
    transforms = UsdGeom.XformCache()
    top = {}
    for path in YARD_ROOTS:
        root = stage.GetPrimAtPath(path)
        if not root:
            continue
        for prim in root.GetChildren():
            if not prim.IsA(UsdGeom.PointInstancer) or UsdGeom.Imageable(prim).ComputeVisibility() == 'invisible':
                continue
            bounds = cache.ComputeWorldBound(prim).ComputeAlignedBox()
            lo, hi = bounds.GetMin(), bounds.GetMax()
            if (lo[0] > anchor[0]+55 or hi[0] < anchor[0]-35
                    or lo[1] > anchor[1]+35 or hi[1] < anchor[1]-25):
                continue
            field = UsdGeom.PointInstancer(prim)
            positions = field.GetPositionsAttr().Get()
            kinds = field.GetProtoIndicesAttr().Get()
            scales = field.GetScalesAttr().Get()
            prototypes = field.GetPrototypesRel().GetTargets()
            if (not positions or not kinds or len(kinds) != len(positions)
                    or (scales and len(scales) != len(positions))):
                continue
            matrix = np.asarray(transforms.GetLocalToWorldTransform(prim))
            world = np.asarray(positions) @ matrix[:3, :3] + matrix[3, :3]
            x, y, z = world.T
            nearby = ((x > anchor[0]-35) & (x < anchor[0]+55) & (y > anchor[1]-25) & (y < anchor[1]+35))
            visible = field.ComputeMaskAtTime(Usd.TimeCode.Default())
            if visible:
                nearby &= visible
            c, s = matrix[0, :2]
            for i in np.flatnonzero(nearby).tolist():
                if not 0 <= kinds[i] < len(prototypes):
                    continue
                length = 12.192 if prototypes[kinds[i]].name.startswith('C40_') else 6.058
                sx, sy, sz = scales[i] if scales else (1., 1., 1.)
                height = z[i] + 2.591*sz
                key = x[i], y[i]
                if .5 < height < 27 and (key not in top or height > top[key][4]):
                    top[key] = (*key, 1.219*sx, .5*length*sy, height, c, s)
    return list(top.values())


def _stock_roofs(stage, anchor, cache):
    """Shared rain and snow impact surfaces for surveyed and live stock."""
    roofs = _yard_roofs(stage, anchor, cache)
    root = stage.GetPrimAtPath(LIVE_ROOT)
    if root:
        it = iter(Usd.PrimRange(root))
        for prim in it:
            if not prim.GetName().endswith(('Container', '_ImportedModel', '_WeatheredTop')):
                continue
            if UsdGeom.Imageable(prim).ComputeVisibility() != 'invisible':
                bounds = cache.ComputeWorldBound(prim).ComputeAlignedBox()
                lo, hi = bounds.GetMin(), bounds.GetMax()
                if (lo[0] < anchor[0]+55 and hi[0] > anchor[0]-35
                        and lo[1] < anchor[1]+35 and hi[1] > anchor[1]-25
                        and .5 < hi[2] < 27):
                    center = (lo + hi)*.5
                    half = (hi - lo)*.5
                    roofs.append((center[0], center[1], half[0]-.02, half[1]-.02, hi[2], 1., 0.))
            it.PruneChildren()
    return roofs


class RainSurfaceEffects:
    def __init__(self, stage):
        self.stage = stage
        self.dirty = True
        self.anchor = None
        self.version = 0
        self.last_scan = -1e9
        self.roofs = []
        self.ground = _survey_ground(stage)
        self.bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render'])
        self.pool = RainSplashPool()
        self.last_splash_update = -1e9
        self.micro_points = np.zeros((512, 3), dtype=np.float32)
        self.micro_points[:, :2] = np.random.default_rng(20261019).uniform(-12, 12, (512, 2))
        self.micro_cursor = 0
        self.micro_credit = 0.
        self.last_micro_update = None
        self.notice = Tf.Notice.Register(Usd.Notice.ObjectsChanged, self._changed, stage)
        motion = UsdGeom.Mesh.Define(stage, MOTION_PATH)
        motion.CreateSubdivisionSchemeAttr('none')
        motion.CreateDoubleSidedAttr(True)
        motion.CreateExtentAttr([Gf.Vec3f(-25, -19, -6), Gf.Vec3f(65, 40, 28)])
        motion.CreateVisibilityAttr('inherited')
        UsdShade.MaterialBindingAPI.Apply(motion.GetPrim()).Bind(UsdShade.Material(
            stage.GetPrimAtPath('/World/SMART_PORT_WEATHER/Looks/RainStreakMaterial')))
        self.motion_points = motion.CreatePointsAttr([])
        self.motion_counts = motion.CreateFaceVertexCountsAttr([])
        self.motion_indices = motion.CreateFaceVertexIndicesAttr([])
        self.motion_vertex_count = 0
        mesh = UsdGeom.Mesh.Define(stage, SPLASH_PATH)
        mesh.CreateSubdivisionSchemeAttr('none')
        mesh.CreateDoubleSidedAttr(True)
        counts, indices = self.pool.topology()
        mesh.CreateFaceVertexCountsAttr(counts)
        mesh.CreateFaceVertexIndicesAttr(indices)
        self.points_attr = mesh.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(self.pool.update(0)))
        mesh.CreateExtentAttr([Gf.Vec3f(-35, -25, -6), Gf.Vec3f(55, 35, 28)])
        material = UsdShade.Material.Define(stage, SPLASH_PATH+'/Material')
        shader = UsdShade.Shader.Define(stage, SPLASH_PATH+'/Material/Surface')
        shader.CreateIdAttr('UsdPreviewSurface')
        for name, kind, value in (
            ('diffuseColor', Sdf.ValueTypeNames.Color3f, (.16, .19, .22)),
            ('emissiveColor', Sdf.ValueTypeNames.Color3f, (5., 5.3, 5.5)),
            ('opacity', Sdf.ValueTypeNames.Float, .38),
            ('roughness', Sdf.ValueTypeNames.Float, .14),
            ('ior', Sdf.ValueTypeNames.Float, 1.333),
            ('metallic', Sdf.ValueTypeNames.Float, 0.)):
            shader.CreateInput(name, kind).Set(value)
        material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), 'surface')
        UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(material)
        mesh.CreateVisibilityAttr('inherited')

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

    def refresh(self, anchor, now):
        moved = anchor != self.anchor
        if not moved and (not self.dirty or now-self.last_scan < .5):
            return
        if moved:
            # No old impacts should move along with the emitter, even between
            # two 30 Hz splash updates. Reuse its precomputed fan directions.
            self.pool.born.fill(-1e9)
            self.last_splash_update = -1e9
        if self.dirty:
            self.bounds.Clear()
        self.anchor = anchor
        self.last_scan = now
        self.dirty = False
        self.roofs = _stock_roofs(self.stage, anchor, self.bounds)
        xy = self.micro_points[:, :2] + np.asarray(anchor, dtype=np.float32)
        if moved:
            self.micro_floor = self.ground(xy) if self.ground else np.full(len(xy), .13, dtype=np.float32)
        self.micro_points[:, 2] = landing_heights(self.roofs, xy, self.micro_floor)
        self.version += 1

    def update_splashes(self, contacts, now, visible_layers):
        for points in contacts:
            self.pool.spawn(points, now)
        # Fine droplets need no separately rendered airborne geometry. Their
        # small contact ripples keep a close roof view alive at a fixed budget.
        dt = min(.1, max(0., now-self.last_micro_update)) if self.last_micro_update is not None else 0.
        self.last_micro_update = now
        self.micro_credit += dt*(55, 170, 260, 340)[visible_layers-1]
        count = int(self.micro_credit)
        self.micro_credit -= count
        if count:
            slots = (self.micro_cursor + np.arange(count)) % len(self.micro_points)
            self.pool.spawn(self.micro_points[slots], now, scale=.5)
            self.micro_cursor = (self.micro_cursor + count) % len(self.micro_points)
        if now-self.last_splash_update >= 1/30 or now < self.last_splash_update:
            self.points_attr.Set(Vt.Vec3fArray.FromNumpy(self.pool.update(now)))
            self.last_splash_update = now

    def update_motion(self, points):
        # Individual particles no longer need separate phase meshes. A single
        # packed upload also avoids twelve acceleration-structure updates.
        array = np.concatenate(points)
        if len(array) != self.motion_vertex_count:
            self.motion_counts.Set([4]*(len(array)//4))
            self.motion_indices.Set(list(range(len(array))))
            self.motion_vertex_count = len(array)
        self.motion_points.Set(Vt.Vec3fArray.FromNumpy(array))

    def close(self):
        self.notice.Revoke()
        prim = self.stage.GetPrimAtPath(SPLASH_PATH)
        if prim:
            UsdGeom.Imageable(prim).CreateVisibilityAttr('invisible')
        prim = self.stage.GetPrimAtPath(MOTION_PATH)
        if prim:
            UsdGeom.Imageable(prim).CreateVisibilityAttr('invisible')
