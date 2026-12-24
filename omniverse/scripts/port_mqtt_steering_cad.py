"""Shared, session-only articulated parts of the two production truck models."""
from functools import lru_cache
import math
from pathlib import Path

from pxr import Gf, Usd, UsdGeom, UsdShade, Vt
from port_mqtt_steering import HITCH, FRONT, REAR


# Metres in the normalized +X forward, +Z up vehicle frame. Model the
# fifth wheel over the drive axle. The OTK CAD axle is slightly off-centre.
_LATERAL = {'ITK': (1.049, -1.049), 'OTK': (.97907, -.99593)}
_RADIUS = {'ITK': .53, 'OTK': .55}
_TANDEM_HALF = {'ITK': .8, 'OTK': .7}
_FRONT_WHEELS = ('LeftWheel', 'RightWheel')
_AXLES = ('DriveAxle', 'TrailerFrontAxle', 'TrailerRearAxle')
_SECTIONS = ('Deck', 'Cab', *_FRONT_WHEELS)
_PARTS = (*_SECTIONS, *_AXLES)


def _stations(model):
    half = _TANDEM_HALF[model]
    return dict(LeftWheel=FRONT[model], RightWheel=FRONT[model], DriveAxle=HITCH[model],
                TrailerFrontAxle=REAR[model]+half, TrailerRearAxle=REAR[model]-half)


def _geometry(mesh, points, counts, indices):
    mesh.GetPointsAttr().Set(points)
    mesh.GetExtentAttr().Set(UsdGeom.PointBased.ComputeExtent(points))
    mesh.GetFaceVertexCountsAttr().Set(counts)
    mesh.GetFaceVertexIndicesAttr().Set(indices)


def _itk_section(root, part, stations):
    """Partition the normalized ITK's material batches once, preserving every face."""
    section = ('Cab' if part == 'DriveAxle' else 'Deck' if part in _AXLES else part)
    for name in _SECTIONS:
        if name != section:
            root.GetChild(name).SetActive(False)
    if part != 'Deck':
        root.GetChild('Body').SetActive(False)
    if section in _FRONT_WHEELS:
        return

    # Each dual assembly has four tyre casings and two sets of outer hub
    # hardware. The axle housing, springs, guards and steps remain stationary.
    axles = _AXLES[:1] if section == 'Cab' else _AXLES[1:]
    for prim in root.GetChild(section).GetChildren():
        mesh = UsdGeom.Mesh(prim)
        points = mesh.GetPointsAttr().Get()
        owners = []
        for x, y, z in points:
            owner = section
            if prim.GetName() == 'Tire' or abs(y) > 1.22:
                for axle in axles:
                    if math.hypot(x-stations[axle], z-_RADIUS['ITK']) <= .531:
                        owner = axle
                        break
            owners.append(owner)
        selected = [i for i, owner in enumerate(owners) if owner == part]
        if not selected:
            prim.SetActive(False)
        elif len(selected) != len(points):
            lookup = {original:i for i,original in enumerate(selected)}
            counts, indices = [], []
            source = mesh.GetFaceVertexIndicesAttr().Get()
            offset = 0
            for n in mesh.GetFaceVertexCountsAttr().Get():
                face = source[offset:offset+n]
                offset += n
                if any(owners[j] != owners[face[0]] for j in face):
                    raise ValueError('Unexpected ITK wheel boundary in '+str(prim.GetPath()))
                if owners[face[0]] == part:
                    counts.append(n)
                    indices.extend(lookup[j] for j in face)
            _geometry(mesh, Vt.Vec3fArray([points[i] for i in selected]), counts, indices)


def _witness_marks(stage, root, model, part, station):
    """Small radial tyre inspection stripes make the rotation of symmetric rims visible."""
    sides = (1,) if part == 'LeftWheel' else (-1,) if part == 'RightWheel' else (1, -1)
    looks = 'Looks/Yellow' if model == 'ITK' else 'Bodywork/Looks/Yellow'
    paint = UsdShade.Material.Get(stage, root.GetPath().AppendPath(looks))
    for side in sides:
        label = 'Left' if side == 1 else 'Right'
        stripe = UsdGeom.Cube.Define(stage, root.GetPath().AppendChild('Witness'+label))
        stripe.CreateSizeAttr(1.)
        # The original wheels use different tapers on the outer sidewall.
        y = 1.225*side if model == 'ITK' else 1.116*side-.00843
        stripe.AddTranslateOp().Set(Gf.Vec3d(station, y, _RADIUS[model]))
        stripe.AddRotateYOp().Set(37.*_PARTS.index(part))
        stripe.AddTranslateOp(opSuffix='sidewall').Set(Gf.Vec3d(.433, 0., 0.))
        if model == 'ITK':
            stripe.AddRotateZOp().Set(-7.*side)
        stripe.AddScaleOp().Set(Gf.Vec3f(.092, .008, .042))
        UsdShade.MaterialBindingAPI.Apply(stripe.GetPrim()).Bind(paint)


def _otk_frame(prim, part):
    """Cut the continuous MAN frame behind the drive axle, retaining material subsets."""
    mesh = UsdGeom.Mesh(prim)
    points = mesh.GetPointsAttr().Get()
    matrix = UsdGeom.XformCache().GetLocalToWorldTransform(prim)
    sign = 1. if part == 'Cab' else -1.
    # Plane just behind the axle casing. Do not bisect the axle's own mesh.
    distances = [sign*(matrix.Transform(Gf.Vec3d(p))[0]-2.52) for p in points]
    uv = UsdGeom.PrimvarsAPI(prim).GetPrimvar('st')
    normal = UsdGeom.PrimvarsAPI(prim).GetPrimvar('normals')
    color = mesh.GetDisplayColorPrimvar()
    st, normals = uv.ComputeFlattened(), normal.ComputeFlattened()
    colors = color.GetIndices()
    indices = mesh.GetFaceVertexIndicesAttr().Get()
    new_points, new_uv, new_normals, source = [], [], [], []
    for i, n in enumerate(mesh.GetFaceVertexCountsAttr().Get()):
        if n != 3:
            raise ValueError('Expected a triangulated OTK frame')
        polygon = []
        for k in range(3):
            a, b = 3*i+k, 3*i+(k+1)%3
            j, h = indices[a], indices[b]
            dj, dh = distances[j], distances[h]
            if dj >= 0.:
                polygon.append((points[j], st[a], normals[j]))
            if dj*dh < 0.:
                f = dj/(dj-dh)
                polygon.append((Gf.Lerp(f, points[j], points[h]), Gf.Lerp(f, st[a], st[b]),
                                Gf.Lerp(f, normals[j], normals[h]).GetNormalized()))
        for k in range(2,len(polygon)):
            source.append(i)
            for point, tex, norm in (polygon[0], polygon[k-1], polygon[k]):
                new_points.append(point)
                new_uv.append(tex)
                new_normals.append(norm)
    new_indices = Vt.IntArray(list(range(len(new_points))))
    _geometry(mesh, Vt.Vec3fArray(new_points), [3]*len(source), new_indices)
    color.SetIndices(Vt.IntArray([colors[i] for i in source]))
    normal.Set(Vt.Vec3fArray(new_normals))
    normal.SetIndices(new_indices)
    uv.Set(Vt.Vec2fArray(new_uv))
    uv.SetIndices(new_indices)
    for subset in UsdGeom.Subset.GetAllGeomSubsets(mesh):
        old = set(subset.GetIndicesAttr().Get())
        subset.GetIndicesAttr().Set([j for j,i in enumerate(source) if i in old])


def _otk(body, part):
    assembly = body.GetChild('truck').GetChild('tn__aaa0ab9')
    for prim in assembly.GetChildren():
        name = prim.GetName()
        if name == 'tn__MAN_41_d96ipz4ozEtWEqbm4' and part in ('Cab', 'Deck'):
            # The front light cluster and the full-length chassis share a group.
            for child in prim.GetChildren():
                if child.GetName() == 'Mesh_4':
                    _otk_frame(child, part)
                elif part == 'Deck':
                    child.SetActive(False)
            continue
        if name == 'tn__1_41_d64nuq6bZU':
            owner = 'LeftWheel'
        elif name == 'tn__1_42_d64nuq6bZU':
            owner = 'RightWheel'
        elif name.startswith('tn__1_4') and name.endswith('_r74uXu7zVY0'):
            # MAN wheels 415..426: drive, forward tandem, rear tandem.
            owner = _AXLES[(int(name.split('_')[3])-415)//4]
        elif name == 'tn___41_w4ktl2mu5WkSaVr1':
            owner = 'Deck'
        else:
            owner = 'Cab'
        if owner != part:
            prim.SetActive(False)


@lru_cache(maxsize=4)
def _templates(library, model):
    # Author masks and vertex edits once. Every vehicle references the same
    # prototypes, with one rolling pivot per front wheel or rear axle.
    stage = Usd.Stage.CreateInMemory()
    stations = _stations(model)
    for part in _PARTS:
        root = UsdGeom.Xform.Define(stage, '/'+part).GetPrim()
        root.GetReferences().AddReference(library, '/'+model)
        if model == 'ITK':
            _itk_section(root, part, stations)
        else:
            if part!='Deck':
                root.GetChild('DeckLocks').SetActive(False)
            finish = root.GetChild('Bodywork')
            for section in ('Cab','Deck'):
                if section != part:
                    finish.GetChild(section).SetActive(False)
            _otk(root.GetChild('Body'), part)
        if part in stations:
            _witness_marks(stage, root, model, part, stations[part])
    return stage


def _pivot(stage, path, x, y):
    xf = UsdGeom.Xform.Define(stage, path)
    xf.AddTranslateOp(opSuffix='pivot').Set(Gf.Vec3d(x,y,0.))
    angle = xf.AddRotateZOp()
    angle.Set(0.)
    xf.AddTranslateOp(opSuffix='pivot',isInverseOp=True)
    return angle


class _Rig:
    def __init__(self, model, ops, rolls):
        self.model = model
        self.ops = ops
        self.rolls = rolls
        self.phase = [0.]*len(rolls)
        self.angles = (0.,0.,0.)

    def set_angles(self, cab, left, right):
        angles = cab, left, right
        for op, prior, value in zip(self.ops, self.angles, angles):
            if prior != value:
                op.Set(value)
        self.angles = angles

    def roll(self, tractor_metres, trailer_metres):
        """Signed travel at the drive axle and trailer bogie, in the current USD batch."""
        if not tractor_metres and not trailer_metres:
            return
        # In the +X-forward frame a positive Y rotation moves the bottom
        # tread in -X. Convert drive-centre travel to each steered wheel's
        # arc using L / (L*cos(delta) + lateral*sin(delta)).
        radius = _RADIUS[self.model]
        wheelbase = FRONT[self.model]-HITCH[self.model]
        tractor = math.degrees(tractor_metres/radius)
        trailer = math.degrees(trailer_metres/radius)
        for i, op in enumerate(self.rolls):
            delta = tractor if i < 3 else trailer
            if not delta:
                continue
            if i < 2 and self.angles[i+1]:
                steer = math.radians(self.angles[i+1])
                delta /= math.cos(steer) + _LATERAL[self.model][i]*math.sin(steer)/wheelbase
            self.phase[i] = (self.phase[i]+delta) % 360.
            op.Set(self.phase[i])


def mount(stage, root_path, library_path, model):
    """Attach under the vehicle root in the caller's current edit target."""
    if model not in HITCH:
        raise ValueError('Unsupported articulated truck '+model)
    templates = _templates(Path(library_path).resolve().as_posix(), model)
    tractor = str(root_path)+'/Tractor'
    paths = (str(root_path), tractor, tractor+'/LeftWheel', tractor+'/RightWheel',
             tractor+'/DriveAxle', str(root_path)+'/TrailerFrontAxle', str(root_path)+'/TrailerRearAxle')
    ops = [_pivot(stage, tractor, HITCH[model], 0.)]
    for path, y in zip(paths[2:], _LATERAL[model]):
        ops.append(_pivot(stage, path, FRONT[model], y))
    rolls = []
    stations = _stations(model)
    for path, part in zip(paths, _PARTS):
        if part in _AXLES:
            # The pin/dropout pass hides the vehicle's direct imageable children.
            UsdGeom.Xform.Define(stage, path)
        xf = UsdGeom.Xform.Define(stage, path+'/CAD')
        cad = xf.GetPrim()
        cad.GetReferences().AddReference(templates.GetRootLayer().identifier, '/'+part)
        if part in stations:
            # Inside the steering pivot. Keep the instance root writable
            # and every vertex, including paired tyres, in its prototype.
            xf.AddTranslateOp(opSuffix='axle').Set(Gf.Vec3d(stations[part], 0., _RADIUS[model]))
            op = xf.AddRotateYOp(opSuffix='roll')
            op.Set(0.)
            rolls.append(op)
            xf.AddTranslateOp(opSuffix='axle', isInverseOp=True)
        cad.SetInstanceable(True)
    return _Rig(model, ops, rolls)
