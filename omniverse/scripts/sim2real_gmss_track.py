"""HIT runway cameras and a pair of simulated single-point range finders.

The 4C exercise frame is in metres. Positive X is towards the power room,
positive Y towards the cable chain. Positive heading tips +Y towards +X.
"""

from math import atan, atan2, cos, degrees, hypot, radians, sin, tan

import numpy as np


LASER_BASE = 10.8
_ORIGIN_X = 11.76
_LASER_Z = 1.39
_HALF_LENGTH = 56.
_CAMERAS = {'C18': (-1, 1), 'C19': (-1, -1), 'C20': (1, -1), 'C21': (1, 1)}
_HEIGHT, _ARM, _PITCH, _FOV = 4.65, 5.8, radians(39.), 78.
_PAINT_Z, _STRIPE = .008, .1
_TRACK_X = 12.075
# Signed distances from the structural centre to the inner edges of the
# two painted boundaries, in increasing X order on both runways.
_EDGES = {-1: (-1.36, .65), 1: (-1., 1.)}


def read(rgb, camera):
    """Estimate body offset and yaw only from calibrated RGB scanlines."""
    missing = dict(vision=None, heading=None, lines=[])
    side, end = _CAMERAS[camera]
    height, width = rgb.shape[:2]
    f = width / (2 * tan(radians(_FOV / 2)))
    rows = np.linspace(.12 * height, .94 * height, 100).astype(int)
    dy = (rows + .5 - height / 2) / f
    # Ground intersection in the *camera mount's* frame. The fit uses the
    # lever arm as well as the visible distance ahead of the leading wheels.
    depth = (_HEIGHT - _PAINT_Z) / (sin(_PITCH) + dy * cos(_PITCH))
    y = end * (_ARM + depth * (cos(_PITCH) - dy * sin(_PITCH)))
    red, green, blue = rgb[rows].astype(np.int16).transpose(2, 0, 1)
    yellow = (red > 55) & (green > 43) & (red > blue + 41) & (green > blue + 30)
    yellow &= (green > .48 * red) & (red > .68 * green)
    # Measure stripe centres (less sensitive to JPEG chroma bleed than a
    # single edge), then remove half the known paint width.
    transitions = np.diff(np.pad(yellow, ((0, 0), (1, 1))).astype(np.int8))
    rr, start = np.nonzero(transitions == 1)
    _, stop = np.nonzero(transitions == -1)
    x = end * ((start + stop) / 2 - width / 2) * depth[rr] / f
    good = abs((stop - start) * depth[rr] / f - _STRIPE) < .047
    observations = []
    for edge in _EDGES[side]:
        centre = edge + np.sign(edge) * _STRIPE / 2
        delta = centre - x
        use = good & (abs(delta) < .42)
        if np.count_nonzero(use) < 45:
            return missing
        # Ignore broken markings, multiple hits and unrelated yellow objects.
        unique, idx, counts = np.unique(rr[use], return_index=True, return_counts=True)
        valid = counts == 1
        ix = unique[valid]
        if len(ix) < 45 or np.ptp(y[ix]) < 3.:
            return missing
        observations.append((ix, delta[use][idx[valid]]))

    # A straight line in runway coordinates obeys delta = a + y*tan(yaw).
    # Each stripe must independently support the resulting common fit.
    sample = np.concatenate([y[ix] for ix, _ in observations])
    delta = np.concatenate([d for _, d in observations])
    slope, intercept = np.polyfit(sample, delta, 1)
    for _ in range(2):
        inliers = abs(delta - slope * sample - intercept) < .025
        if inliers.sum() < .7 * len(delta):
            return missing
        slope, intercept = np.polyfit(sample[inliers], delta[inliers], 1)
    if any(np.median(abs(d - slope * y[ix] - intercept)) > .013 for ix, d in observations):
        return missing
    yaw = atan(slope)
    # Correct the second-order lateral shift from rotating a camera mounted
    # more than 12 metres away from the gantry's pivot.
    origin = side * _TRACK_X + sum(_EDGES[side]) / 2
    offset = intercept * cos(yaw) + origin * (1 - cos(yaw))
    lines = []
    for edge, (ix, _) in zip(_EDGES[side], observations):
        lines.append([[round(width / 2 + end * (edge - intercept - y[i] * slope) * f / depth[i]),
                       int(rows[i])] for i in (ix[0], ix[-1])])
    return dict(vision=round(float(offset) * 1000, 1), heading=round(degrees(yaw), 3), lines=lines)


def _rail(sample):
    # Simulated instrument datum: the head is recessed on the adapted 4C
    # chassis. The nominal 920 mm reading is NOT the 430 mm drawing gap.
    x = _ORIGIN_X - .92 + {'near': .22, 'far': -.22}.get(sample, 0.)
    if sample == 'skew':
        return [(x, -_HALF_LENGTH), (x, 0.), (x + .2, 5.), (x + .2, _HALF_LENGTH)]
    return [(x, -_HALF_LENGTH), (x, _HALF_LENGTH)]


def _range(rail, x, y, angle):
    """Intersect the sensor's local -X ray with the rendered rail faces."""
    for (x0, y0), (x1, y1) in zip(rail, rail[1:]):
        slope = (x1 - x0) / (y1 - y0)
        denominator = cos(angle) + slope * sin(angle)
        if abs(denominator) < 1e-8:
            continue
        d = (x - x0 - slope * (y - y0)) / denominator
        if 0. < d < 2. and y0 <= y + d * sin(angle) <= y1:
            return d
    return None


def _runways(stage, path):
    from sim2real_airs_scene import _paint
    from sim2real_aiss_lane import _block

    # Lay the HIT test strip above the narrower Waisi twin wheel markings
    # without editing the shared pavement or any of its mirrored instances.
    for side, edges in _EDGES.items():
        x = side * _TRACK_X
        name = path + ('/Electrical' if side < 0 else '/Power')
        _block(stage, name + 'Runway', (x + sum(edges) / 2, 0., -.073),
               (edges[1] - edges[0] + .31, 2 * _HALF_LENGTH, .156), (.096, .115, .132))
        # Pair of worn wheel paths, with metre ticks along the outer edge
        # so longitudinal motion is visible even in the empty straight lane.
        for i, wheel in enumerate((-.24, .24)):
            _block(stage, name + f'Tread{i}', (x + wheel, 0., .005),
                   (.27, 2 * _HALF_LENGTH, .002), (.067, .082, .096))
        outside = x + (edges[0] if side < 0 else edges[1]) - side * .05
        ticks = []
        for y in range(-55, 56):
            inside = outside - side * (.22 if y % 5 == 0 else .10)
            ticks.append([(u, v, _PAINT_Z) for u, v in (
                (outside, y-.02), (inside, y-.02), (inside, y+.02), (outside, y+.02))])
        _paint(stage, name + 'Metres', ticks, (.51, .54, .53))
        for i, edge in enumerate(edges):
            centre = x + edge + (-1 if i == 0 else 1) * _STRIPE / 2
            _block(stage, name + f'Stripe{i}', (centre, 0., _PAINT_Z - .0015),
                   (_STRIPE, 2 * _HALF_LENGTH, .003), (1., .66, .006), reflector=True)


def _conductor(stage, path, rail):
    from pxr import UsdGeom
    from sim2real_aiss_lane import _block

    grey, blue = (.4, .46, .49), (.018, .084, .19)
    for i, ((x0, y0), (x1, y1)) in enumerate(zip(rail, rail[1:])):
        base = path + f'/Rail{i}'
        part = UsdGeom.Xform.Define(stage, base)
        part.AddTranslateOp().Set(((x0 + x1) / 2, (y0 + y1) / 2, 0.))
        part.AddRotateZOp().Set(degrees(atan2(x0 - x1, y1 - y0)))
        length = hypot(x1 - x0, y1 - y0)
        _block(stage, base + '/Plinth', (-.105, 0., .02), (.2, length, .33), (.27, .3, .32))
        _block(stage, base + '/Cap', (-.082, 0., 1.59), (.15, length, .065), grey)
        # X=0 on the return surface, matching the intersection above.
        _block(stage, base + '/Target', (-.019, 0., _LASER_Z), (.038, length, .15), grey)
        for j in range(3):
            z = .56 + j * .26
            _block(stage, base + f'/Insulator{j}', (-.06, 0., z), (.07, length, .12), blue)
            _block(stage, base + f'/Contact{j}', (-.018, 0., z), (.022, length, .047), (.76, .32, .04))
        for k, y in enumerate(np.arange(.35, length, 2.4)):
            _block(stage, base + f'/Post{k}', (-.135, float(y - length / 2), .877),
                   (.075, .102, 1.40), grey)


def _head(stage, path, y, lit):
    from pxr import UsdGeom
    from sim2real_aiss_lane import _block

    x, z = _ORIGIN_X, _LASER_Z
    _block(stage, path + 'Mount', (x + .105, y, 1.595), (.11, .104, .29), (.22, .25, .26))
    _block(stage, path + 'Housing', (x + .112, y, z), (.185, .165, .15), (.91, .35, .008))
    _block(stage, path + 'Glass', (x + .01, y, z), (.02, .138, .103), (.008, .014, .018))
    if not lit:
        return None
    # The luminous line and spot illustrate the sampled range. Neither is
    # used by the RGB reader or the range calculation.
    beam = UsdGeom.Xform.Define(stage, path + 'Beam')
    beam.AddTranslateOp().Set((x, y, z))
    _block(stage, path + 'Beam/Ray', (-.5, 0., 0.), (1., .011, .011), (.01, 4., 2.), reflector=True)
    _block(stage, path + 'Beam/Spot', (-.995, 0., 0.), (.009, .045, .045), (.1, 6., 3.), reflector=True)
    return beam.AddScaleOp()


class TrackScene:
    """Exercise geometry is owned by a single removable session-layer prim."""

    def __init__(self, stage, path, task, camera, sample):
        from pxr import UsdGeom, UsdLux

        self.rail = _rail(sample if task == 'rail' else 'normal')
        _runways(stage, path)
        _conductor(stage, path, self.rail)
        frame = path + '/Gantry'
        self.pose = UsdGeom.Xform.Define(stage, frame).MakeMatrixXform()
        self.beams = [_head(stage, frame + '/Front', LASER_BASE / 2, sample != 'fault'),
                      _head(stage, frame + '/Rear', -LASER_BASE / 2, True)]
        if task == 'steer':
            side, end = _CAMERAS[camera]
            self.eye = (side * _TRACK_X, end * _ARM, _HEIGHT)
            self.aim = (side * _TRACK_X, end * (_ARM + cos(_PITCH)), _HEIGHT - sin(_PITCH))
            self.fov = _FOV
            if side < 0:
                # Keep the parked ITT on the adjacent truck lane. Reference
                # the fitted vehicle without the main scene's visibility edits.
                from sim2real_stage_motion import BASE, ROOT
                truck = UsdGeom.Xform.Define(stage, path + '/ParkedTruck').GetPrim()
                truck.GetReferences().AddReference(BASE.as_posix(), ROOT + '/Truck')
                position = truck.GetAttribute('xformOp:translate')
                x, _, z = position.Get()
                position.Set((x, end * 16.5, z))
                truck.GetAttribute('xformOp:rotateZ').Set(0.)
        else:
            end = 1 if camera == 'front' else -1
            self.eye = (11.28, end * 7.48, 2.16)
            self.aim = (11.36, end * 4.94, 1.30)
            self.fov = 70.
            light = UsdLux.SphereLight.Define(stage, frame + '/Fill')
            light.AddTranslateOp().Set((11.41, end * 7.87, 2.6))
            light.CreateIntensityAttr(250.)
            light.CreateRadiusAttr(.2)

    def move(self, travel, offset, yaw):
        from pxr import Gf

        pose = Gf.Matrix4d().SetRotate(Gf.Rotation(Gf.Vec3d.ZAxis(), -yaw))
        pose.SetTranslateOnly(Gf.Vec3d(offset, travel, 0.))
        self.pose.Set(pose)
        spec = (tuple(pose.Transform(Gf.Vec3d(*self.eye))),
                tuple(pose.Transform(Gf.Vec3d(*self.aim))), (0., 0., 1.), self.fov)
        readings = []
        for end, beam in zip((1, -1), self.beams):
            x, y, _ = pose.Transform(Gf.Vec3d(_ORIGIN_X, end * LASER_BASE / 2, _LASER_Z))
            distance = _range(self.rail, x, y, radians(yaw)) if beam else None
            if beam:
                beam.Set((distance or 0., 1., 1.))
            readings.append(round(distance * 1000, 2) if distance is not None else None)
        return spec, tuple(readings)
