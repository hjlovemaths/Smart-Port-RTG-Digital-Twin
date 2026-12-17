"""HIT PDS cameras, an articulated yard worker, and an RGB-only PPE detector."""

from math import cos, degrees, pi, radians, sin, tan

import numpy as np

from sim2real_airs_camera import CAMERAS, DOOR_ENDS, DOOR_SIDES, LANE


# Local RTG220 coordinates (metres). The two positive-Y legs are on the
# cable chain side. Spreader cameras look into the unoccupied first tier.
_RUNWAYS = {'C18': (-12.08, 1), 'C19': (-12.08, -1), 'C20': (12.08, -1), 'C21': (12.08, 1)}
_SPREADER_X = 1.078


def optics(camera):
    if camera in _RUNWAYS:
        x, end = _RUNWAYS[camera]
        return (x, end * 5.8, 4.65), (x, end * 10.5, .85), (0., 0., 1.), 78.
    if camera == 'C23':
        return (-13.72, 0., 9.8), (-16., 0., .85), (0., 0., 1.), 55.
    if camera in DOOR_ENDS:
        end = -1 if DOOR_ENDS[camera] == 'left' else 1
        eye = (_SPREADER_X + DOOR_SIDES[camera] * 1.12, end * 3.09, 13.95)
        return eye, (-2.208, 0., .85), (-1., 0., 0.), 46.
    return CAMERAS[camera][0], (LANE, 0., .85), (1., 0., 0.), 34. if camera != 'C22' else 57.


def _floor(camera):
    if camera in _RUNWAYS:
        return 0.
    if camera in DOOR_ENDS:
        return -.145
    return -.067


class PeopleScene:
    """Build only session-layer geometry. Coordinates are relative to RTG220."""

    def __init__(self, stage, path, camera, sample, *, center=None):
        from pxr import Gf, UsdGeom, UsdLux

        if center is None:
            from sim2real_stage_motion import ROOT

            stage.GetPrimAtPath(ROOT + '/Truck').GetAttribute('xformOp:translate').Set(Gf.Vec3d(LANE, 16., -.067))
            _, (x, y, _), _, _ = optics(camera)
            center = x, y, _floor(camera)
        self.center = center
        x, y, _ = center
        fill = UsdLux.SphereLight.Define(stage, path + '/Fill')
        fill.AddTranslateOp().Set(Gf.Vec3d(x, y, 5.))
        fill.CreateIntensityAttr(1600.)
        fill.CreateRadiusAttr(.38)
        self.walking = sample == 'walk'
        if not self.walking:
            return

        def shape(name, center, radii, colour, *, cylinder=False):
            cls = UsdGeom.Cylinder if cylinder else UsdGeom.Sphere
            part = cls.Define(stage, name)
            part.CreateRadiusAttr(1.)
            if cylinder:
                part.CreateHeightAttr(2.)
            part.AddTranslateOp().Set(Gf.Vec3d(*center))
            part.AddScaleOp().Set(Gf.Vec3f(*radii))
            part.CreateDisplayColorAttr([Gf.Vec3f(*colour)])

        navy, black = (.014, .04, .08), (.018, .018, .016)
        silver, orange, lime = (.78, .81, .77), (1., .083, .005), (.23, 1., .003)
        body = path + '/Worker'
        worker = UsdGeom.Xform.Define(stage, body)
        self.position = worker.AddTranslateOp()
        self.heading = worker.AddRotateZOp()
        shape(body + '/Hips', (0, 0, .92), (.19, .14, .15), navy)
        shape(body + '/Jacket', (0, 0, 1.22), (.21, .145, .24), orange, cylinder=True)
        shape(body + '/Shoulders', (0, 0, 1.43), (.25, .15, .105), orange)
        for i, z in enumerate((1.10, 1.26)):
            shape(body + '/Reflector' + str(i), (0, 0, z), (.214, .149, .024), silver, cylinder=True)
        shape(body + '/Head', (0, 0, 1.602), (.10, .11, .142), (.5, .23, .11))
        shape(body + '/Visor', (0, .077, 1.619), (.108, .045, .037), black)
        shape(body + '/Helmet', (0, 0, 1.706), (.138, .147, .107), lime)
        shape(body + '/Brim', (0, .026, 1.68), (.153, .18, .02), lime)

        self.joints = []
        for side, label in ((-1, 'Left'), (1, 'Right')):
            arm = body + '/' + label + 'Arm'
            shoulder = UsdGeom.Xform.Define(stage, arm)
            shoulder.AddTranslateOp().Set(Gf.Vec3d(side * .23, 0., 1.43))
            shape(arm + '/Sleeve', (0, 0, -.13), (.075, .08, .20), orange)
            shape(arm + '/Cuff', (0, .054, -.392), (.062, .084, .18), navy)
            shape(arm + '/Glove', (0, .118, -.575), (.052, .065, .092), black)
            leg = body + '/' + label + 'Leg'
            hip = UsdGeom.Xform.Define(stage, leg)
            hip.AddTranslateOp().Set(Gf.Vec3d(side * .099, 0., .92))
            shape(leg + '/Thigh', (0, 0, -.203), (.097, .108, .27), navy)
            knee = UsdGeom.Xform.Define(stage, leg + '/Knee')
            knee.AddTranslateOp().Set(Gf.Vec3d(0., 0., -.415))
            shape(leg + '/Knee/Shin', (0, 0, -.2), (.081, .084, .263), navy)
            shape(leg + '/Knee/Boot', (0, .061, -.44), (.09, .16, .079), black)
            self.joints.append((side, shoulder.AddRotateXOp(), hip.AddRotateXOp(), knee.AddRotateXOp()))
        self.move(0.)

    def move(self, seconds):
        if not self.walking:
            return
        # Walk a rounded circuit at one metre per second, turning at each end.
        radius, length = .41, 3.5
        half = length + pi * radius
        t = (seconds + length / 2) % (2 * half)
        direction = 1 if t < half else -1
        turn = max(0., t % half - length) / radius
        across = direction * radius * cos(turn)
        along = direction * (min(length, t % half) - length / 2 + radius * sin(turn))
        yaw = turn + (pi if direction < 0 else 0.)
        x, y, z = self.center
        phase = 2 * pi * seconds / 1.12
        self.position.Set((x + across, y + along, z + .015 - .032 * cos(2 * phase)))
        self.heading.Set(degrees(yaw))
        for side, shoulder, hip, knee in self.joints:
            swing = side * cos(phase)
            bend = max(0., -side * sin(phase))
            shoulder.Set(-18. * swing)
            hip.Set(19. * swing + 19. * bend)
            knee.Set(-4. - 42. * bend)


def _components(mask):
    """Eight-connected helmet candidates on the decimated RGB frame."""
    pixels = set(zip(*np.nonzero(mask)))
    while pixels:
        cluster = [pixels.pop()]
        for y, x in cluster:
            for yy in range(y - 1, y + 2):
                for xx in range(x - 1, x + 2):
                    if (yy, xx) in pixels:
                        pixels.remove((yy, xx))
                        cluster.append((yy, xx))
        if len(cluster) >= 6:
            yield np.array(cluster)


def _workers(camera, helmet, vest, spec):
    # Back-project a measured helmet to its nominal height, then independently
    # require the projected shoulders/torso to have high-visibility fabric.
    eye, aim, up, fov = spec
    forward = np.subtract(aim, eye)
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, up)
    right /= np.linalg.norm(right)
    basis = np.stack((right, np.cross(forward, right), forward))
    height, width = helmet.shape
    size = np.array([width, height])
    focal = width / (2 * tan(radians(fov / 2)))
    for blob in _components(helmet):
        head = blob.mean(axis=0)[::-1]
        ray = np.r_[(head - size / 2) / focal, 1.] @ basis
        if ray[2] >= -.05:
            continue
        distance = (_floor(camera) + 1.72 - eye[2]) / ray[2]
        scale = focal / distance
        if not .011 < len(blob) / scale ** 2 < .13 or np.ptp(blob, axis=0).max() > .48 * scale:
            continue
        position = eye + distance * ray
        chest, floor = (position - eye - [[0., 0., .39], [0., 0., 1.72]]) @ basis.T
        center, foot = [size / 2 + focal * point[:2] / point[2] for point in (chest, floor)]
        x, y = np.maximum(center - .31 * scale, 0).astype(int)
        u, v = np.ceil(center + .31 * scale).astype(int)
        if vest[y:v, x:u].sum() < .012 * scale ** 2:
            continue
        lo = np.maximum((np.minimum(head, foot) - .34 * scale) / size, 0.)
        hi = np.minimum((np.maximum(head, foot) + .34 * scale) / size, 1.)
        yield np.r_[lo, hi - lo].tolist(), position


def detect_workers(rgb, camera, *, spec=None):
    """Return normalized boxes and helmet positions, or None on unusable video."""
    pixels = rgb[::3, ::3].astype(np.int16)
    red, green, blue = pixels.transpose(2, 0, 1)
    # In RTG shadow the yellow wheel-path stripes pick up a green cast.
    # Keep them separate from a helmet passing in front of the stripe.
    helmet = (green > red + 40) & (green > blue + 48) & (red > blue + 6)
    vest = (red > green + 24) & (red > blue + 37)
    if np.ptp(pixels.sum(axis=2)) < 30 or helmet.mean() > .035:
        return None
    return list(_workers(camera, helmet, vest, spec or optics(camera)))


def read(rgb, camera):
    """Classify only the current JPEG's pixels using fixed camera calibration."""
    found = detect_workers(rgb, camera)
    if found is None:
        return dict(alarm=None, value='画面不可判读', detail='请检查当前相机画面。', boxes=[], metrics=[])
    # In the yard or truck lane the monitored rectangle follows the trolley.
    # The end and outer sensors instead monitor their whole calibrated view.
    center = _SPREADER_X if camera in DOOR_ENDS else LANE
    if camera in _RUNWAYS or camera == 'C23':
        zone = '当前视野'
    else:
        zone = '10 × 18 m'
        found = [(box, p) for box, p in found if abs(p[0] - center) <= 5. and abs(p[1]) <= 9.]
    metrics = [['监测范围', zone], ['区域内人数', f'{len(found)} 人']]
    if found:
        x, y, _ = found[0][1]
        metrics.append(['首人位置 X / Y', f'{x:.1f} / {y:.1f} m'])
    return dict(alarm=bool(found), value='作业区有人' if found else '未检出人员',
                detail='仿真告警，请停止下降。位置按安全帽高度估算，相对 RTG220 原点。' if found
                else '仅检测当前机位视野内佩戴荧光绿安全帽、穿橙色工装的仿真人员。',
                boxes=[box for box, _ in found], metrics=metrics)
