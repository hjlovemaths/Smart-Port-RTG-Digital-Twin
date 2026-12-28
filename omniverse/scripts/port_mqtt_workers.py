"""Pickable PPE models and admin-only personnel details for the Waisi monitor."""
from contextlib import closing
import json
import math
from multiprocessing.shared_memory import SharedMemory
import re

from pxr import Gf, Sdf, Usd, UsdGeom
from port_mqtt_surface import DeckSurface


def _prototype(stage, path):
    """One fixed, upright PPE figure. A location fix does not imply a gait or heading."""
    root = UsdGeom.Xform.Define(stage, path)
    navy, lime = (.015, .045, .09), (.45, 1., .015)
    orange, silver = (1., .14, .012), (.87, .91, .92)
    black, blue = (.009, .013, .022), (.026, .085, .16)

    def shape(name, center, radii, color, cls=UsdGeom.Sphere):
        part = cls.Define(stage, path + '/' + name)
        if cls == UsdGeom.Cube:
            part.CreateSizeAttr(2.)
        else:
            part.CreateRadiusAttr(1.)
        if cls == UsdGeom.Cylinder:
            part.CreateHeightAttr(2.)
        part.AddTranslateOp().Set(Gf.Vec3d(*center))
        part.AddScaleOp().Set(Gf.Vec3f(*radii))
        part.CreateDisplayColorAttr([color])

    for sign, side in ((-1, 'Left'), (1, 'Right')):
        x = sign*.11
        shape(side+'Sole', (x, .045, .024), (.09, .157, .024), black, UsdGeom.Cylinder)
        shape(side+'Boot', (x, .04, .083), (.094, .157, .075), black)
        shape(side+'Shin', (x, 0, .307), (.084, .09, .23), navy, UsdGeom.Cylinder)
        shape(side+'LegBand', (x, 0, .235), (.087, .094, .021), silver, UsdGeom.Cylinder)
        shape(side+'Thigh', (x, 0, .69), (.103, .12, .27), navy)
        shape(side+'Knee', (x, .045, .498), (.084, .067, .106), blue)
        shape(side+'Sleeve', (sign*.242, 0, 1.31), (.078, .09, .194), blue)
        shape(side+'Elbow', (sign*.26, .033, 1.065), (.067, .085, .17), blue)
        shape(side+'Cuff', (sign*.26, .043, .975), (.063, .082, .021), silver, UsdGeom.Cylinder)
        shape(side+'Glove', (sign*.26, .06, .877), (.053, .072, .093), black)
        shape(side+'Stripe', (sign*.102, .13, 1.369), (.023, .011, .122), silver, UsdGeom.Cube)
        shape(side+'EarGuard', (sign*.111, -.005, 1.613), (.031, .051, .069), navy)
    shape('Hips', (0, 0, .89), (.208, .14, .145), navy)
    shape('Vest', (0, 0, 1.18), (.214, .15, .267), orange, UsdGeom.Cylinder)
    shape('Shoulders', (0, 0, 1.427), (.246, .154, .095), orange)
    shape('Zip', (0, .151, 1.20), (.007, .006, .265), navy, UsdGeom.Cube)
    shape('Collar', (0, 0, 1.497), (.133, .119, .045), navy, UsdGeom.Cylinder)
    for i, z in enumerate((1.05, 1.23)):
        shape('Band'+str(i), (0, 0, z), (.218, .154, .025), silver, UsdGeom.Cylinder)
    shape('Head', (0, 0, 1.6), (.11, .12, .145), (.54, .3, .17))
    shape('Visor', (0, .077, 1.627), (.114, .061, .038), navy)
    shape('Nose', (0, .114, 1.585), (.019, .019, .024), (.5, .244, .133))
    shape('Helmet', (0, 0, 1.71), (.144, .153, .106), lime)
    shape('Crown', (0, 0, 1.737), (.043, .143, .087), lime)
    shape('Brim', (0, .025, 1.69), (.16, .187, .023), lime)

    ring = UsdGeom.Mesh.Define(stage, path + '/Fix')
    points, indices = [], []
    for i in range(32):
        angle = i * math.tau / 32
        points.extend((r*math.cos(angle), r*math.sin(angle), .04) for r in (.57, .81))
        j, k = 2*i, (2*i+2) % 64
        indices.extend((j, j+1, k+1, k))
    ring.CreatePointsAttr(points)
    ring.CreateFaceVertexCountsAttr([4]*32)
    ring.CreateFaceVertexIndicesAttr(indices)
    ring.CreateSubdivisionSchemeAttr('none')
    # RTX reads the instanced fix ring as uniform, with one colour per quad.
    ring.CreateDisplayColorPrimvar(UsdGeom.Tokens.uniform).Set([lime]*(len(indices)//4))
    root.GetPrim().SetSpecifier(Sdf.SpecifierClass)
    return root.GetPath()


def _profiles(name):
    if not isinstance(name, str) or not re.fullmatch(r'smartport_workers_[0-9a-f]{32}', name):
        return {}
    try:
        with closing(SharedMemory(name=name)) as block:
            # Windows rounds the mapped size up to a whole page.
            data = json.loads(bytes(block.buf).rstrip(b'\0'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _fields(profile):
    if not isinstance(profile, dict):
        return {}
    return {k:profile[k] for k in ('name', 'number', 'company', 'department', 'team', 'role')
            if isinstance(profile.get(k), str)}


class WorkerLayer:
    def __init__(self, stage, root, surface=None):
        self.stage = stage
        self.path = root + '/Workers'
        self.surface = surface
        self.prototype = None
        self.transforms = {}
        self.current = (None, {})
        self.directory_source = None
        self.summary = None

    def camera_row(self, key, now):
        point = self.current[1].get(key)
        if not point or not now < point[2] <= now+11:
            return None
        return dict(kind='worker', model='WORKER', x=point[0], y=point[1], yaw=0.,
                    path=self.path + '/W_' + key.split('/')[1])

    def detail(self, key, now):
        name, points = self.current
        point = points.get(key)
        if not point or not now < point[2] <= now+11:
            return None
        x, y, expires = point
        info = _fields(_profiles(name).get(key.split('/')[1]))
        return dict(key=key, model='WORKER', now=int(now*1000), info=info,
                    timestamp=round((expires-10)*1000), x=x, y=y)

    def records(self, now, *, with_profiles=True):
        """Single snapshot for a local Agent query, with one shared memory read at most."""
        name, points = self.current
        profiles = _profiles(name) if with_profiles else {}
        return [dict(key=key, x=x, y=y, timestamp=expires-10, info=_fields(profiles.get(key.split('/')[1])))
                for key, (x, y, expires) in points.items() if now < expires <= now+11]

    def directory(self, now):
        source = self.directory_source
        if not source or not 0 <= now-source[1] < 10:
            return []
        profiles = _profiles(source[0])
        entries = [_fields(row) for row in profiles.get('directory', [])]
        entries.extend(_fields(profiles[token]) for token in source[2] if token in profiles)
        return entries

    def _sync(self, points):
        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
            if self.prototype is None:
                self.prototype = _prototype(self.stage, self.path + '/PPE')
            for key in self.transforms.keys() - points.keys():
                self.stage.RemovePrim(self.transforms.pop(key).GetPrim().GetPath())
            for key, (x, y, _) in points.items():
                if key not in self.transforms:
                    model = UsdGeom.Xform.Define(self.stage, self.path + '/W_' + key.split('/')[1])
                    prim = model.GetPrim()
                    prim.GetReferences().AddInternalReference(self.prototype)
                    prim.SetInstanceable(True)
                    prim.CreateAttribute('smartPort:monitorKey', Sdf.ValueTypeNames.String).Set(key)
                    self.transforms[key] = model.AddTranslateOp().GetAttr()
                if self.current[1].get(key, ())[:2] != (x, y):
                    self.transforms[key].Set(Gf.Vec3d(x, y, .08))

    def update(self, data, now, fresh):
        points = {}
        outside = []
        summary = None
        if data is not None:
            if not fresh or not isinstance(data, dict):
                summary = dict(state='stale')
            elif data.get('error'):
                summary = dict(state='error')
            elif (type(data.get('updated')) not in (int, float)
                  or not -1 <= now - data['updated'] < 10):
                summary = dict(state='stale')
            elif data.get('pending'):
                summary = dict(state='pending')
            elif not isinstance(data.get('points'), list) or type(data.get('total')) is not int:
                summary = dict(state='invalid')
            else:
                if self.surface is None:
                    self.surface = DeckSurface.from_stage(self.stage)
                for point in data['points']:
                    if (not isinstance(point, (tuple, list)) or len(point) != 4
                            or any(type(v) not in (float, int) for v in point[:3])
                            or not isinstance(point[3], str) or not re.fullmatch('[0-9a-f]{24}', point[3])):
                        continue
                    x, y, expires, token = point
                    if now < expires <= now+11:
                        if self.surface.contains(x, y):
                            points['worker/'+token] = (x, y, expires)
                        else:
                            outside.append(token)
                total = data['total']
                state = 'live' if points else ('invalid' if total else 'empty')
                summary = dict(state=state, count=len(points), total=total)
                rejected = data.get('rejected')
                if state == 'invalid' and isinstance(rejected, dict):
                    for reason in ('time', 'age', 'coordinate', 'offline'):
                        if rejected.get(reason) == total:
                            summary['reason'] = reason
                            break
        if points != self.current[1]:
            self._sync(points)
        self.current = (data.get('cards') if points else None, points)
        self.directory_source = ((data.get('cards'), data['updated'], outside)
                                 if summary and summary.get('state') in ('invalid', 'live') and summary.get('total') else None)
        self.summary = summary
