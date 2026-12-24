"""Private Waisi RTG220 display model and HIT sensor mounting layout.

The CAD works in metres, +X from the electrical to the power room, +Y
towards the cable chain, +Z up. HIT drawings specify mounting *regions* and
some heights. The positions below adapt them to the shorter Waisi chassis.
The RTK mounts are shared with the Waisi and Sim2Real visuals. These are
illustrative coordinates, not surveyed positions or simulated measurements.
"""

from math import cos, pi, sin
from pathlib import Path
from typing import NamedTuple

from rtg_lidar_mounts import HAP_DIMENSIONS_M


OMNI = Path(__file__).resolve().parents[1]
CAD = OMNI.parent / 'outputs/waigaoqiao_blender/Waigaoqiao_YardRTG_Operating.usdc'
FINISHES = OMNI / 'scenes/waisi_crane_finishes.usdc'
RTK_ASSET = OMNI / 'scenes/rtg220_hit_rtk.usdc'
RIG = '/World/RTG220'
DROP = 5.0


class Mount(NamedTuple):
    point: tuple[float, float, float]  # centre of housing
    anchor: str                       # axis normal to the mounting surface
    surface: float                    # contact coordinate on this axis
    yaw: float                        # optical axis, from +X towards +Y
    tilt: float                       # down, degrees
    view: tuple[float, float, float]  # inspection azimuth, elevation, distance


# These positions fit the actual underside of the trolley, both end plates
# of the 40 ft spreader and the corner wheel supports in the local CAD.
MOUNTS = {
    'L1': Mount((4.25, 0., 17.40), 'z', 17.624, 0, 66, (16, -39, .64)),
    'L2': Mount((-1.4, 1.6, 19.48), 'z', 19.70, 180, 66, (157, -42, .64)),
    'L3': Mount((-1.4, -2.26, 19.48), 'z', 19.70, -90, 72, (-128, -43, .64)),
    'C1': Mount((-1.4, -2., 19.48), 'z', 19.70, -90, 76, (-57, -51, .76)),
    'L4': Mount((3.95, 1.52, 17.40), 'z', 17.624, 90, 72, (127, -43, .64)),
    'C2': Mount((3.95, 1.78, 17.40), 'z', 17.624, 90, 76, (54, -51, .76)),
    'L5': Mount((1.08, 0., 20.78), 'z', 21.02, -90, 90, (-118, -55, .65)),
    'C3': Mount((.78, 0., 20.78), 'z', 21.02, -90, 90, (-48, -55, .76)),

    'C4': Mount((-.35, 6.04, 9.60), 'x', -.17, 165, 62, (145, -26, .50)),
    'C5': Mount((-.35, -6.04, 9.60), 'x', -.17, -165, 62, (-145, -26, .50)),
    'C6': Mount((2.51, -6.04, 9.60), 'x', 2.33, -15, 62, (-35, -26, .50)),
    'C7': Mount((2.51, 6.04, 9.60), 'x', 2.33, 15, 62, (35, -26, .50)),
    'L6': Mount((1.08, 6., 10.28), 'z', 9.94, 90, 0, (57, 19, .51)),
    'L7': Mount((-.1, 6.07, 10.04), 'z', 9.81, 180, 0, (144, 19, .51)),
    'L8': Mount((-.1, -6.07, 10.04), 'z', 9.81, 180, 0, (-144, 19, .51)),
    'L9': Mount((1.08, -6., 10.28), 'z', 9.94, -90, 0, (-57, 19, .51)),
    'L10': Mount((2.25, -6.07, 10.04), 'z', 9.81, 0, 0, (-36, 19, .51)),
    'L11': Mount((2.25, 6.07, 10.04), 'z', 9.81, 0, 0, (36, 19, .51)),
    'IMU1': Mount((1.59, -.38, 10.90), 'z', 10.73, 0, 0, (134, 44, .62)),

    # The trolley reaches |Y| = 3.40 m. Keep the entire 200 mm dome
    # outside its swept volume, on the flat top of the two girders.
    'RTK1': Mount((-11.85, -3.65, 21.72), 'z', 20.72, 0, 0, (55, 19, 2.60)),
    'RTK2': Mount((11.85, 3.65, 21.72), 'z', 20.72, 0, 0, (-125, 19, 2.60)),
    'C8': Mount((-6.39, 3.32, 18.94), 'z', 19.17, -5, 80, (38, -46, .76)),
    'C9': Mount((-10.6, -3.32, 18.94), 'z', 19.17, 15, 74, (-24, -44, .76)),

    'C22': Mount((-11.24, 0., 9.8), 'x', -11.53, 0, 70, (33, -38, .76)),
    'C23': Mount((-12.58, 0., 9.8), 'x', -12.29, 180, 70, (-147, -38, .76)),
    'C10': Mount((-11.48, 3.87, 4.35), 'x', -11.77, 0, 16, (34, -7, .76)),
    'C11': Mount((-10.57, 1.30, 4.35), 'x', -10.86, 0, 16, (34, -7, .76)),
    'C12': Mount((-10.57, -1.30, 4.35), 'x', -10.86, 0, 16, (-34, -7, .76)),
    'C13': Mount((-11.48, -3.87, 4.35), 'x', -11.77, 0, 16, (-34, -7, .76)),
    'C25': Mount((-11.48, 0., 2.25), 'x', -11.78, 0, 66, (34, -37, .76)),
    'S1': Mount((-10.69, 0., 4.35), 'x', -10.86, 0, 0, (37, 12, .43)),
    'C26': Mount((11.48, 2., 3.9), 'x', 11.78, 180, 66, (148, -37, .76)),
}

for _side in (1, -1):
    _outer, _inner = (14, 15) if _side == 1 else (17, 16)
    for _n, _cam_y, _lidar_y, _dz in [(_outer, 4.60, 4.32, 0.), (_inner, 2., 2., .13)]:
        MOUNTS[f'C{_n}'] = Mount((-11.32, _side * _cam_y, 1.6 + _dz), 'x', -11.57,
                                 0, 14, (_side * 32, 6, .72))
        MOUNTS[f'L{_n}'] = Mount((-11.32, _side * _lidar_y, 1.6 - _dz), 'x', -11.57,
                                 0, 14, (-_side * 32, -8, .53))

for _n, _x, _side, _edge, _guard in [(18, -12., 1, 5.2, 5.818), (19, -12., -1, 4.1, 6.038),
                                      (20, 12., -1, 5.2, 5.818), (21, 12., 1, 4.1, 6.038)]:
    MOUNTS[f'C{_n}'] = Mount((_x, _side * (_edge + .29), 4.65), 'y', _side * _edge,
                             _side * 90, 30, (_side * 57, -8, .76))
    # The four guard rails are staggered. Support the low scanners from
    # their underside to clear both the tyres and the diagonal brace.
    MOUNTS[f'L{_n}'] = Mount((_x, _side * _guard, 1.3), 'z', 1.72,
                             _side * 90, 8, (_side * 57, 8, .53))

TARGETS = {key: mount.point for key, mount in MOUNTS.items()}
DEVICE_VIEWS = {key: mount.view for key, mount in MOUNTS.items()}


def _place_crane(stage):
    from pxr import Gf, UsdGeom, Vt

    if not CAD.is_file() or not FINISHES.is_file():
        raise FileNotFoundError('找不到外四 RTG220 本地 CAD 模型或材质。')
    rig = UsdGeom.Xform.Define(stage, RIG).GetPrim()
    rig.GetReferences().AddReference(CAD.as_posix(), '/SurveyYardOperatingRTGModel')
    rig.GetChild('Materials').GetReferences().AddReference(
        FINISHES.as_posix(), '/SurveyYardRTGModel/Materials')
    # Give the viewer enough room to orbit under the trolley. The cable
    # endpoints move with the spreader, while the upper drums stay fixed.
    UsdGeom.Xformable(rig.GetChild('Spreader')).AddTranslateOp().Set(Gf.Vec3d(0, 0, -DROP))
    ropes = UsdGeom.Mesh(rig.GetChild('Ropes'))
    points = ropes.GetPointsAttr().Get()
    mid = (min(p[2] for p in points) + max(p[2] for p in points)) / 2
    moved = Vt.Vec3fArray([p - Gf.Vec3f(0, 0, DROP) if p[2] < mid else p for p in points])
    ropes.GetPointsAttr().Set(moved)
    ropes.GetExtentAttr().Set(UsdGeom.PointBased.ComputeExtent(moved))
    ropes.GetNormalsAttr().Block()


# The operating CAD merges parts into large meshes. Give the HIT devices
# separate selectable housings, one instanced prototype per design.
# Linear colours include the local SIM bracket, HAP housing and glass.
_PALETTE = {
    'steel': ((.28, .34, .40), .62, .31),
    'white': ((.85, .90, .92), .06, .32),
    'graphite': ((.06, .09, .13), .36, .35),
    'black': ((.012, .018, .023), .10, .29),
    'glass': ((.018, .055, .085), .57, .12),
    'optics': ((.08, .31, .39), .45, .09),
    'aqua': ((.15, .65, .78), .23, .27),
    'gold': ((.91, .57, .12), .63, .26),
}


class _Parts:
    """Primitive parts in metres with reusable UsdPreviewSurface finishes."""

    def __init__(self, stage, root):
        self.stage = stage
        self.root = root
        self.materials = {}

    def _finish(self, geom, center, paint):
        from pxr import Gf, Sdf, UsdShade

        color, metal, roughness = _PALETTE[paint]
        geom.AddTranslateOp().Set(Gf.Vec3d(*center))
        geom.CreateDisplayColorAttr([Gf.Vec3f(*color)])
        if paint not in self.materials:
            path = f'{self.root}/Looks/{paint}'
            material = UsdShade.Material.Define(self.stage, path)
            shader = UsdShade.Shader.Define(self.stage, path + '/Surface')
            shader.CreateIdAttr('UsdPreviewSurface')
            shader.CreateInput('diffuseColor', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*color))
            shader.CreateInput('metallic', Sdf.ValueTypeNames.Float).Set(metal)
            shader.CreateInput('roughness', Sdf.ValueTypeNames.Float).Set(roughness)
            material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), 'surface')
            self.materials[paint] = material
        UsdShade.MaterialBindingAPI.Apply(geom.GetPrim()).Bind(self.materials[paint])

    def box(self, name, center, size, paint):
        from pxr import Gf, UsdGeom

        part = UsdGeom.Cube.Define(self.stage, f'{self.root}/{name}')
        part.CreateSizeAttr(1.)
        self._finish(part, center, paint)
        part.AddScaleOp().Set(Gf.Vec3f(*size))

    def _lathe(self, name, center, profile, paint, axis):
        # Kit tessellates a stock cylinder into a visible decagon. The camera
        # can orbit a few centimetres from these lenses and bevels.
        from pxr import UsdGeom

        part = UsdGeom.Mesh.Define(self.stage, f'{self.root}/{name}')
        n = 48
        circle = [(cos(2*pi*i/n), sin(2*pi*i/n)) for i in range(n)]
        points = [(r*c, r*s, z) for r, z, _, _ in profile for c, s in circle]
        normals = [(u*c, u*s, v) for _, _, u, v in profile for c, s in circle]
        last = (len(profile) - 1) * n
        indices = list(reversed(range(n)))
        for i in range(last):
            j = i + 1 if (i + 1) % n else i + 1 - n
            indices.extend((i, j, j+n, i+n))
        indices.extend(range(last, last+n))
        part.CreatePointsAttr(points)
        part.CreateFaceVertexCountsAttr([n] + [4] * last + [n])
        part.CreateFaceVertexIndicesAttr(indices)
        part.CreateNormalsAttr(normals)
        part.SetNormalsInterpolation('vertex')
        part.CreateSubdivisionSchemeAttr('none')
        self._finish(part, center, paint)
        if axis == 'X':
            part.AddRotateYOp().Set(90.)
        elif axis == 'Y':
            part.AddRotateXOp().Set(-90.)
        return part

    def round(self, name, center, radius, length, paint, axis='X'):
        h = length / 2
        bevel = min(.0015, h * .34, radius * .1)
        self._lathe(name, center, [
            (radius-bevel, -h, 0, -1), (radius, -h+bevel, 1, 0),
            (radius, h-bevel, 1, 0), (radius-bevel, h, 0, 1),
        ], paint, axis)

    def dome(self, name, center, size, paint):
        from pxr import Gf

        profile = [(cos(a), sin(a), cos(a), sin(a)) for a in
                   (pi * i / 32 for i in range(-15, 16))]
        part = self._lathe(name, center, profile, paint, 'Z')
        part.AddScaleOp().Set(Gf.Vec3f(*size))


def _housing(p, model):
    """The local optical axis is +X. The mounting arm stays fixed when tilted."""
    if model in ('Wide', 'Zoom'):
        front = .094 if model == 'Zoom' else .080
        p.round('Body', (0, 0, 0), .046, 2 * front, 'white')
        p.round('Seal', (-front + .014, 0, 0), .047, .005, 'black')
        p.round('Collar', (front - .006, 0, 0), .048, .014, 'steel')
        p.round('Face', (front, 0, 0), .043, .008, 'black')
        p.box('Visor', (.022, 0, .045), (2 * front, .083, .008), 'white')
        p.round('Focus', (front + .005, 0, 0), .024, .008, 'graphite')
        p.round('Lens', (front + .010, 0, 0), .020, .004, 'optics')
        p.dome('Glass', (front + .012, 0, 0), (.005, .016, .016), 'glass')
        for side in (-1, 1):
            p.round(f'Light{side+1}', (front + .005, side * .033, 0), .0065, .004, 'white')
    elif model == 'Dome':
        p.round('Base', (-.012, 0, 0), .052, .025, 'white')
        p.round('Seal', (.002, 0, 0), .045, .006, 'steel')
        p.dome('Bubble', (0, 0, 0), (.042, .040, .040), 'glass')
        p.round('Ring', (.04, 0, 0), .014, .006, 'optics')
        p.round('Eye', (.043, 0, 0), .011, .003, 'black')
    elif model in ('HAP', 'Avia', 'Mid'):
        depth, width, height = {'HAP': HAP_DIMENSIONS_M, 'Avia': (.13, .095, .066),
                                'Mid': (.088, .096, .078)}[model]
        front = depth / 2
        p.box('Housing', (0, 0, 0), (depth, width, height), 'graphite')
        p.box('Bezel', (front, 0, 0), (.006, width * .95, height * .94), 'black')
        if model == 'Mid':
            p.round('Aperture', (front + .004, 0, 0), .031, .006, 'optics')
            p.dome('Lens', (front + .007, 0, 0), (.009, .027, .027), 'glass')
        else:
            p.box('Aperture', (front + .004, 0, 0), (.004, width * .82, height * .64), 'optics')
            p.box('Window', (front + .006, 0, 0), (.002, width * .78, height * .56), 'glass')
        for i in range(7):
            p.box(f'Fin{i}', (-front + .008 * i, 0, height / 2), (.003, width * .90, .008), 'steel')
        for i, (y, z) in enumerate([(1, 1), (1, -1), (-1, 1), (-1, -1)]):
            p.round(f'Screw{i}', (front + .003, .433 * y * width, .39 * z * height), .002, .002, 'steel')
    elif model == 'Pavo':
        p.box('Base', (-.018, 0, 0), (.060, .060, .079), 'aqua')
        p.round('Scanner', (.018, 0, 0), .034, .051, 'glass', 'Y')
        for i in (-1, 1):
            p.round(f'Cap{i+1}', (.018, .031 * i, 0), .037, .014, 'graphite', 'Y')
            p.round(f'Hub{i+1}', (.018, .038 * i, 0), .022, .003, 'steel', 'Y')
    elif model == 'IMU':
        # Cutaway of the additional cabinet, with the top open for inspection.
        p.box('Tray', (0, 0, -.032), (.185, .135, .012), 'steel')
        for i in (-1, 1):
            p.box(f'Wall{i+1}', (0, i * .064, -.007), (.185, .006, .05), 'steel')
        p.box('Instrument', (0, 0, -.004), (.108, .074, .044), 'graphite')
        p.box('Cap', (0, 0, .019), (.092, .062, .004), 'gold')
        p.round('Connector', (.066, 0, 0), .013, .028, 'steel')
        for i, (x, y) in enumerate([(1, 1), (1, -1), (-1, 1), (-1, -1)]):
            p.round(f'Bolt{i}', (.04 * x, .025 * y, .021), .003, .003, 'black', 'Z')
    elif model == 'Audio':
        p.round('Body', (0, 0, 0), .042, .047, 'white')
        p.round('Grille', (.024, 0, 0), .035, .004, 'black')
        for i in range(-4, 5):
            p.box(f'Slat{i+4}', (.027, 0, i * .006), (.002, .069 - .0015 * i**2, .002), 'steel')


def camera_model(key):
    from rtg_product_catalog import DEVICES
    device = next(d for d in DEVICES if d['id'] == key and d['kind'] == 'camera')
    if device['region'] == 'spreader':
        return 'Dome'
    return 'Zoom' if '7A87' in device['model'] else 'Wide'


def _add_devices(stage, *, root='/World/Devices', library='/SensorLibrary', camera=None):
    from pxr import Gf, UsdGeom
    from rtg_product_catalog import DEVICES

    stage.CreateClassPrim(library)
    devices = UsdGeom.Xform.Define(stage, root).GetPrim()
    if not camera:
        devices.GetReferences().AddReference(RTK_ASSET.as_posix())
    parts = _Parts(stage, root)
    # A single mounting flange prototype fits all six surface orientations.
    UsdGeom.Xform.Define(stage, library + '/Flange')
    flange = _Parts(stage, library + '/Flange')
    flange.round('Plate', (0, 0, 0), .051, .018, 'steel', 'Z')
    flange.round('Collar', (0, 0, .016), .024, .015, 'graphite', 'Z')
    for i, (x, y) in enumerate([(1, 1), (1, -1), (-1, 1), (-1, -1)]):
        flange.round(f'Bolt{i}', (.026*x, .026*y, .011), .0055, .005, 'black', 'Z')
    for device in DEVICES:
        key = device['id']
        if camera and key != camera:
            continue
        m = MOUNTS[key]
        if device['kind'] == 'rtk':
            if not devices.GetChild(key):
                raise ValueError(f'外四 RTG220 天线模型缺少 {key}')
            continue
        if device['kind'] == 'camera':
            model = camera_model(key)
        elif device['kind'] == 'lidar3d':
            model = 'Mid' if int(key[1:]) >= 14 else 'Avia' if key == 'L5' else 'HAP'
        else:
            model = {'lidar2d': 'Pavo', 'imu': 'IMU', 'microphone': 'Audio'}[device['kind']]
        prototype = library + '/' + model
        if not stage.GetPrimAtPath(prototype):
            UsdGeom.Xform.Define(stage, prototype)
            _housing(_Parts(stage, prototype), model)
        path = root + '/' + key
        base = UsdGeom.Xform.Define(stage, path)
        base.AddTranslateOp().Set(Gf.Vec3d(*m.point))
        body = UsdGeom.Xform.Define(stage, path + '/Body')
        body.GetPrim().GetReferences().AddInternalReference(prototype)
        body.GetPrim().SetInstanceable(True)
        body.AddRotateZOp().Set(m.yaw)
        body.AddRotateYOp().Set(m.tilt)
        axis = 'xyz'.index(m.anchor)
        socket = Gf.Vec3d(0)
        socket[axis] = m.surface - m.point[axis]
        mount = UsdGeom.Xform.Define(stage, path + '/Mount')
        mount.GetPrim().GetReferences().AddInternalReference(library + '/Flange')
        mount.GetPrim().SetInstanceable(True)
        mount.AddTranslateOp().Set(socket)
        normal = Gf.Rotation(Gf.Vec3d.ZAxis(), -socket.GetNormalized())
        mount.AddOrientOp(UsdGeom.XformOp.PrecisionDouble).Set(normal.GetQuat())
        parts.round(key + '/Arm', socket / 2., .016, abs(socket[axis]), 'steel', m.anchor.upper())


def add_product_camera(stage, path, camera):
    """Reuse the selected Product assembly verbatim in an isolated tour."""
    _add_devices(stage, root=path + '/Devices', library=path + '/Library', camera=camera)
    return stage.GetPrimAtPath(path + '/Devices')


def build_model(stage):
    """Populate an isolated, empty USD stage. The calling view owns lighting and camera."""
    from pxr import UsdGeom

    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1.)
    UsdGeom.Xform.Define(stage, '/World')
    _place_crane(stage)
    _add_devices(stage)
    return TARGETS.copy()
