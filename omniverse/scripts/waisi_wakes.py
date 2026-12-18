"""Session-only bow waves and propeller wash for the four Waisi river boats."""
from array import array
from dataclasses import dataclass, field
from functools import lru_cache
import math
from pathlib import Path
import sys

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt


RIVER = "/World/WaisiRiver"
LOOK = RIVER + "/Looks/PropellerWash"
FOAM = Path(__file__).resolve().parents[1] / "materials/textures/waisi_prop_wash.png"
# Length, beam and illustrative water-relative speed in m/s. These four
# static models depict traffic already underway in build_waisi_river.py.
BOATS = {
    "HarborTugWest": (30., 10.8, 4.6),
    "HarborTugEast": (30., 10.8, 3.9),
    "HatchBarge": (89., 15., 3.4),
    "BulkBarge": (74., 13., 3.1),
}
STEPS = 36
STRIPS = 9
SPEED_ATTR = "smartPort:speedMps"


def _foam_material(stage):
    t = Sdf.ValueTypeNames
    mat = UsdShade.Material.Define(stage, LOOK)
    asset = Sdf.AssetPath(FOAM.as_posix())
    surface = UsdShade.Shader.Define(stage, LOOK + "/Surface")
    surface.CreateIdAttr("UsdPreviewSurface")
    surface.CreateInput("roughness", t.Float).Set(.54)
    mat.CreateSurfaceOutput().ConnectToSource(surface.CreateOutput("surface", t.Token))
    uv = UsdShade.Shader.Define(stage, LOOK + "/UV")
    uv.CreateIdAttr("UsdPrimvarReader_float2")
    uv.CreateInput("varname", t.String).Set("st")
    tile = UsdShade.Shader.Define(stage, LOOK + "/Froth")
    tile.CreateIdAttr("UsdUVTexture")
    tile.CreateInput("file", t.Asset).Set(asset)
    tile.CreateInput("sourceColorSpace", t.Token).Set("sRGB")
    tile.CreateInput("wrapS", t.Token).Set("repeat")
    tile.CreateInput("st", t.Float2).ConnectToSource(uv.CreateOutput("result", t.Float2))
    surface.CreateInput("diffuseColor", t.Color3f).ConnectToSource(tile.CreateOutput("rgb", t.Float3))
    surface.CreateInput("opacity", t.Float).ConnectToSource(tile.CreateOutput("a", t.Float))
    surface.CreateInput("opacityThreshold", t.Float).Set(.24)

    # Native alpha cutout in RTX, as for the site's container decals. Clear
    # texels must reveal the moving water instead of another glossy sheet.
    mdl = UsdShade.Shader.Define(stage, LOOK + "/OmniPBR")
    mdl.SetSourceAsset(Sdf.AssetPath("OmniPBR.mdl"), "mdl")
    mdl.SetSourceAssetSubIdentifier("OmniPBR", "mdl")
    for channel in ("diffuse_texture", "opacity_texture"):
        mdl.CreateInput(channel, t.Asset).Set(asset)
    mdl.CreateInput("enable_opacity", t.Bool).Set(True)
    mdl.CreateInput("enable_opacity_texture", t.Bool).Set(True)
    mdl.CreateInput("opacity_mode", t.Int).Set(0)
    mdl.CreateInput("opacity_threshold", t.Float).Set(.24)
    mdl.CreateInput("reflection_roughness_constant", t.Float).Set(.54)
    mat.CreateSurfaceOutput("mdl").ConnectToSource(mdl.CreateOutput("out", t.Token))
    return mat


@lru_cache(maxsize=1)
def _template():
    # Build the unchanging topology and shader once, off the active stage.
    template = Sdf.Layer.CreateAnonymous("waisi_foam.usda")
    stage = Usd.Stage.Open(template)
    mat = _foam_material(stage)
    mesh = UsdGeom.Mesh.Define(stage, "/Foam")
    mesh.CreateSubdivisionSchemeAttr("none")
    mesh.CreateDoubleSidedAttr(True)
    _create_fields(mesh)
    UsdGeom.PrimvarsAPI(mesh).CreatePrimvar("doNotCastShadows", Sdf.ValueTypeNames.Bool).Set(True)
    indices = []
    for strip in range(STRIPS):
        for step in range(STEPS):
            for col in (0, 1):
                a = 3 * (strip * (STEPS + 1) + step) + col
                indices.extend((a, a+1, a+4, a+3))
    mesh.CreateFaceVertexCountsAttr([4] * (len(indices) // 4))
    mesh.CreateFaceVertexIndicesAttr(indices)
    UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(mat)
    return template


def _create_fields(mesh):
    mesh.CreatePointsAttr()
    mesh.CreateExtentAttr()
    UsdGeom.PrimvarsAPI(mesh).CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray, UsdGeom.Tokens.vertex)


def _mesh_specs(layer, mesh):
    # A driver stage may inherit its mesh from the main session. Create
    # local overrides for its dynamic fields, leaving the source untouched.
    paths = [mesh.GetPath().AppendProperty(name) for name in ("points", "extent", "primvars:st")]
    specs = tuple(layer.GetAttributeAtPath(path) for path in paths)
    if not all(specs):
        _create_fields(mesh)
        specs = tuple(layer.GetAttributeAtPath(path) for path in paths)
    return specs


def _install(stage, boat):
    source = _template()
    layer = stage.GetSessionLayer()
    dest = boat.GetPath().AppendChild("UnderwayFoam")
    need_material = not stage.GetPrimAtPath(LOOK)
    with Sdf.ChangeBlock():
        if need_material:
            Sdf.CreatePrimInLayer(layer, LOOK)
            Sdf.CopySpec(source, LOOK, layer, LOOK)
        Sdf.CreatePrimInLayer(layer, dest)
        Sdf.CopySpec(source, "/Foam", layer, dest)
    for old in ("Ripple", "Froth", "Swirl"):
        flecks = boat.GetChild(old)
        if flecks:
            UsdGeom.Imageable(flecks).CreateVisibilityAttr().Set("invisible")
    return UsdGeom.Mesh.Get(stage, dest)


@dataclass
class Track:
    speed: float
    phase: float
    center: object = None
    measured: bool = False
    history: list = field(default_factory=list)
    last_draw: tuple = None
    specs: tuple = ()

    def sample(self, speed, pose, dt, length):
        center = pose.ExtractTranslation()
        first = self.center is None
        if self.center is not None and dt > 0:
            delta = center - self.center
            movement = math.hypot(delta[0], delta[1])
            self.measured |= movement > .015
            if movement > dt * 22 + 3 or dt > 4 and self.measured:
                # Clear the trail after a pose reset or a gap in tracking,
                # but leave an untouched illustrative vessel in cruise.
                self.history.clear()
                if speed is None:
                    self.speed = 0.
            elif self.measured and speed is None:
                speed = movement / dt if movement > .015 else 0.
        self.center = center
        travel = dt * self.speed
        if speed is not None and math.isfinite(speed):
            target = min(max(speed, 0.), 15.)
            if first:
                self.speed = target
            else:
                # Prop wash grows under power and lingers after stopping.
                decay = .55 if target > self.speed else 1.8
                change = (target - self.speed) * (1 - math.exp(-dt/decay))
                self.speed += change
                travel = target*dt - decay*change
        # 96 m wraps exactly four 24 m tiles. The bow and divergent waves
        # advect at three quarters and one half of the wheel race speed.
        self.phase = (self.phase + travel) % 96.
        stern = pose.Transform(Gf.Vec3d(-.46 * length, 0., 0.))
        if not self.history or (stern - self.history[0]).GetLength() > .75:
            self.history.insert(0, stern)
            del self.history[150:]

    def trail(self, pose, length, span):
        # Successive past stern samples are fixed in world space. Reproject
        # at the latest heading so the older wash curves through a turn.
        inv = pose.GetInverse()
        path = [(-.46 * length, 0., 0.)]
        for point in self.history:
            x, y, _ = inv.Transform(point)
            px, py, distance = path[-1]
            d = math.hypot(x-px, y-py)
            if d > .01:
                path.append((x, y, distance+d))
            if distance >= span:
                break
        dx, dy = -1., 0.
        if len(path) > 1:
            px, py, p = path[-2]
            x, y, total = path[-1]
            dx, dy = (x-px)/(total-p), (y-py)/(total-p)
        x, y, total = path[-1]
        path.append((x + span*dx, y + span*dy, total+span))
        i = 1
        for j in range(STEPS+1):
            d = span*(j/STEPS)
            while path[i][2] < d:
                i += 1
            px, py, p = path[i-1]
            x, y, total = path[i]
            dx, dy = (x-px)/(total-p), (y-py)/(total-p)
            yield px + dx*(d-p), py + dy*(d-p), dy, -dx


def _geometry(track, pose, length, beam):
    power = min(1., track.speed/4.8)
    span = min(108., track.speed * (13. if length < 40 else 17.))
    trail = list(track.trail(pose, length, span))
    points, uvs = [], []
    for strip in range(STRIPS):
        side = 1 if strip % 2 else -1
        for j, (x, y, nx, ny) in enumerate(trail):
            f = j/STEPS
            d = f * span
            strength = 1.
            if strip < 2 or strip == 8:
                # A pair of aerated wheel races fans out and mixes astern.
                flow = d - track.phase
                roll = math.sin(flow*math.tau*7/96 + side)
                offset = side * beam * (.13 + .04*f) + .53*roll
                width = beam * (.26 + .52*f)
                crest = .14
                strength = 1. - .43*f
                if strip == 8:
                    # The slower, less aerated eddies that bridge the two jets.
                    flow *= .75
                    offset = .37*roll
                    width *= .81
                    strength = .69 - .15*f
                    crest = .05
            elif strip < 4:
                # Shoulder wave starting just inside the bow waterline.
                d = f * length
                x, y, nx, ny = .415*length - d, 0., 0., 1.
                offset = side * (beam*(.49 - .17*math.exp(-d*.36)) + .09*d*power)
                flow = d - track.phase*.75
                width = beam * .14
                crest = .22
            else:
                # Isolated patches break on the divergent waves. Keep them
                # less aerated than the churning water aft of the propellers.
                outer = strip >= 6
                flow = d - .5*track.phase
                scallop = math.sin(flow*math.tau/12 + strip*1.7)
                breaker = math.cos(flow*math.tau*7/48 - strip)
                offset = side * (.41*beam + (.35 if outer else .20)*d + .27*scallop + .13*breaker)
                width = (1.6 if outer else 1.95) * (1 + .26*scallop)
                strength = (.48 if outer else .55) + .095*scallop + .08*breaker
                crest = .09
            width *= math.sqrt(power * (1-f)) + .001
            x, y = x+offset*nx, y+offset*ny
            z = .025 + .003*strip
            points.extend((x - width*nx, y - width*ny, z,
                           x, y, z + crest*power*(1-f),
                           x + width*nx, y + width*ny, z))
            u = flow/24. + strip*.313
            v = .02 + .48*(1-f**1.6)*math.sqrt(power)*strength
            uvs.extend((u-.074, .01, u, v, u+.048, .01))
    # Bulk conversion avoids thousands of Gf vector allocations per update.
    count = len(points)//3
    xyz = memoryview(array("f", points)).cast("B").cast("f", (count, 3))
    st = memoryview(array("f", uvs)).cast("B").cast("f", (count, 2))
    return Vt.Vec3fArray.FromBuffer(xyz), Vt.Vec2fArray.FromBuffer(st)


# For straight, steady runs every coordinate in _geometry is a constant,
# a linear UV drift, or a harmonic with 4 or 7 cycles per 96 m of travel.
# Cache only five basis shapes, never quantize time or interpolate frames.
_PHASES = tuple(i * 96. / 5 for i in range(5))
_DRIFT = Vt.Vec2fArray([
    (-rate/24., 0.) for rate in (1., 1., .75, .75, .5, .5, .5, .5, .75)
    for _ in range((STEPS+1)*3)
])


@lru_cache(maxsize=8)
def _steady_shapes(length, beam, speed):
    shapes = []
    for phase in _PHASES:
        points, st = _geometry(Track(speed, phase), Gf.Matrix4d(1.), length, beam)
        shapes.append((points, st - _DRIFT*phase))
    return shapes


def _steady_geometry(track, length, beam):
    # On the five samples, frequencies 0, ±4, ±7 are distinct modulo 5.
    # The inverse Fourier sum evaluates the same waves at arbitrary phase
    # using bulk Vt vector operations instead of a Python loop per vertex.
    shapes = _steady_shapes(length, beam, track.speed)
    points = st = None
    for phase, (p, uv) in zip(_PHASES, shapes):
        a = (track.phase - phase) * math.tau / 96.
        weight = (1. + 2.*math.cos(4.*a) + 2.*math.cos(7.*a)) / 5.
        points = p*weight if points is None else points + p*weight
        st = uv*weight if st is None else st + uv*weight
    return points, st + _DRIFT*track.phase


def _sample_time(stage):
    # A controller can write current poses, or author samples for playback.
    # For the latter, read the transforms and speed displayed by this viewport.
    if "omni" not in sys.modules:
        return Usd.TimeCode.Default()
    try:
        import omni.timeline
    except ImportError:
        return Usd.TimeCode.Default()
    seconds = omni.timeline.get_timeline_interface().get_current_time()
    return Usd.TimeCode(seconds * stage.GetTimeCodesPerSecond())


def tick_wakes(stage, owner, now, product_path=None):
    """Run alongside water drift. No writes to boat poses or stored scene layers."""
    river = stage.GetPrimAtPath(RIVER)
    if not river:
        return
    product = stage.GetPrimAtPath(product_path) if product_path else None
    if product and product.GetAttribute("omni:rtx:rt:ecoMode:enabled").Get():
        idle = product.GetAttribute("omni:rtx:rt:ecoMode:maxFramesWithoutChange").Get()
        if idle is None or idle <= 30:
            return
    layer = stage.GetSessionLayer()
    if getattr(owner, "_wake_layer", None) != layer.identifier:
        if not FOAM.is_file():
            return
        owner._wake_layer = layer.identifier
        owner._wake_tracks = {}
        owner._wake_time = now
        owner._wake_start = now
    dt = max(0., now - owner._wake_time)
    owner._wake_time = now
    time_code = _sample_time(stage)
    cache = UsdGeom.XformCache(time_code)
    updates = []
    with Usd.EditContext(stage, layer):
        for i, (name, (length, beam, cruise)) in enumerate(BOATS.items()):
            boat = river.GetChild(name)
            if not boat or boat.IsInstance() or boat.IsInstanceProxy():
                continue
            mesh = UsdGeom.Mesh(boat.GetChild("UnderwayFoam"))
            if not mesh:
                mesh = _install(stage, boat)
                owner._wake_tracks.pop(name, None)
            if name not in owner._wake_tracks:
                owner._wake_tracks[name] = Track(cruise, 11.17*i)
            track = owner._wake_tracks[name]
            pose = cache.GetLocalToWorldTransform(boat)
            previous_speed = track.speed
            track.sample(boat.GetAttribute(SPEED_ATTR).Get(time_code), pose, dt, length)
            visible = track.speed > .14
            target = "inherited" if visible else "invisible"
            if mesh.GetVisibilityAttr().Get() != target:
                mesh.CreateVisibilityAttr().Set(target)
            if not visible:
                track.last_draw = None
                continue
            key = (track.speed, track.phase, pose)
            if not track.specs or not all(track.specs):
                track.specs = _mesh_specs(layer, mesh)
            elif key == track.last_draw:
                continue
            # Stagger cache construction over the first half-second. Evaluate
            # full geometry during warmup, after speed changes and on turns.
            if (not track.measured and now - owner._wake_start >= (i+1)*.125
                    and track.speed == previous_speed and len(track.history) == 1
                    and track.history[0] == pose.Transform(Gf.Vec3d(-.46 * length, 0., 0.))):
                points, uvs = _steady_geometry(track, length, beam)
            else:
                points, uvs = _geometry(track, pose, length, beam)
            track.last_draw = key
            updates.extend(zip(track.specs, (points, UsdGeom.PointBased.ComputeExtent(points), uvs)))
    # Do all USD reads before the block. Publish one consistent change
    # notice for the fleet, including each mesh's points, bounds and UVs.
    if updates:
        with Sdf.ChangeBlock():
            for spec, value in updates:
                spec.default = value
