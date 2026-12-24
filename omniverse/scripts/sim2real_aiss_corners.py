"""HIT C4–C7 spreader corners and C3 trolley view in a private RTG220 lane."""

from math import cos, pi

import numpy as np

from sim2real_airs_camera import DECK, DOOR_ENDS, DOOR_SIDES, LANE
from sim2real_aiss_corner_reader import read


__all__ = ['CornerScene', 'optics', 'read']


_HALF = {20: 3.029, 40: 6.096, 45: 6.858}
_ROOF = DECK + 2.591
_STEEL = (.045, .066, .085)
_YELLOW = (.98, .45, .012)
_AQUA = (.007, .87, .73)
_GREEN = (.06, .85, .008)


def _height(task, seconds):
    travel = .5 - .5 * cos(seconds * pi / 5)
    # Repeat the last part of the approach, or the post-lift inspection
    # window above 0.5 m. No transfer to a real crane or its interlocks.
    if task == 'pickup':
        return .56 + .62 * travel
    if task == 'adjacent':
        # Even if the two footprints overlap, stop the carried box above
        # the neighbour's roof instead of passing through its solid walls.
        return 3.50 - .60 * travel
    return 1.24 - .96 * travel


def _signs(camera):
    return DOOR_SIDES[camera], -1 if DOOR_ENDS[camera] == 'left' else 1


def optics(task, camera, feet, seconds=0.):
    if camera == 'C3':
        x, y, z = LANE, 0., 18.4
    else:
        side, end = _signs(camera)
        x, y = LANE + side * 1.51, end * (_HALF[feet] + .62)
        z = _ROOF + _height(task, seconds) + 2.04
    return (x, y, z), (x, y, z - 1.), (-1., 0., 0.), 72.


def _block(stage, path, position, size, paint):
    from pxr import Gf, UsdGeom

    shape = UsdGeom.Cube.Define(stage, path)
    shape.CreateSizeAttr(1.)
    shape.AddTranslateOp().Set(Gf.Vec3d(*position))
    shape.AddScaleOp().Set(Gf.Vec3f(*size))
    shape.CreateDisplayColorAttr([Gf.Vec3f(*paint)])


def _cargo(stage, path, feet, colour):
    """Paint only upward steel faces, leaving the original hollow slots open."""
    from pxr import Gf, UsdGeom
    from sim2real_airs_scene import ASSETS

    body = UsdGeom.Xform.Define(stage, path)
    length = min(40, feet)
    body.GetPrim().GetReferences().AddReference((ASSETS / f'dry_{length}ft.usdc').as_posix())
    pose = body.AddTranslateOp()
    yaw = body.AddRotateZOp()
    if feet == 45:
        body.AddScaleOp().Set(Gf.Vec3f(1., 45 / 40, 1.))
    faces = []
    for prim in body.GetPrim().GetChild('UpperFittings').GetChildren():
        mesh = UsdGeom.Mesh(prim)
        vertices = np.asarray(mesh.GetPointsAttr().Get())
        indices = np.asarray(mesh.GetFaceVertexIndicesAttr().Get())
        offset = 0
        for count in mesh.GetFaceVertexCountsAttr().Get():
            face = vertices[indices[offset:offset + count]]
            offset += count
            if np.min(face[:, 2]) > 2.590:
                faces.append(face)
    if not faces:
        raise ValueError('箱角件模型缺少上表面。')
    rim = UsdGeom.Mesh.Define(stage, path + '/CastingPaint')
    vertices = np.vstack(faces)
    vertices[:, 2] += .001
    rim.CreatePointsAttr(vertices.tolist())
    rim.CreateFaceVertexCountsAttr([len(face) for face in faces])
    rim.CreateFaceVertexIndicesAttr(list(range(len(vertices))))
    rim.CreateDoubleSidedAttr(True)
    rim.CreateSubdivisionSchemeAttr('none')
    rim.CreateDisplayColorAttr([Gf.Vec3f(*colour)])
    return pose, yaw


def _spreader(stage, path, feet, jam, *, overhead=False):
    """Build telescopic beams, end carriages and the four locking pins."""
    from pxr import UsdGeom

    rig = UsdGeom.Xform.Define(stage, path)
    half = _HALF[feet]
    if overhead:
        from sim2real_cinema_rig import add_spreader
        add_spreader(stage, path + '/RTG220', half)
        # Paint the original C3 alignment strips on the CAD end carriages.
        for j, end in enumerate((-1, 1)):
            _block(stage, f'{path}/End{j}Stripe', (0, end * (half - .13), 1.044),
                   (1.68, .17, .013), _GREEN)
        return rig.AddTranslateOp(), rig.AddRotateZOp()
    pitch = half - {20: .1025, 40: .1035, 45: .11644}[feet]
    for i, side in enumerate((-1, 1)):
        name = f'{path}/Arm{i}'
        _block(stage, name, (.43 * side, 0, .42), (.29, 2 * pitch, .22), _STEEL)
        _block(stage, name + 'Tube', (.43 * side, 0, .42), (.36, 4.7, .30), _YELLOW)
        _block(stage, name + 'Web', (.43 * side, 0, .58), (.19, 4.55, .022), _STEEL)
    for j, end in enumerate((-1, 1)):
        name = f'{path}/End{j}'
        y = end * (pitch - .23)
        _block(stage, name, (0, y, .32), (1.94, .25, .41), _YELLOW)
        _block(stage, name + 'Stripe', (0, y, .535), (1.68, .17, .013), _GREEN)
        _block(stage, name + 'Brace', (0, end * 1.62, .48), (1.32, .18, .25), _YELLOW)
        for i, side in enumerate((-1, 1)):
            local = name + 'Shoe' + str(i)
            x = side * 1.1295
            _block(stage, local, (side * .925, end * pitch, .22), (.45, .098, .08), _YELLOW)
            _block(stage, local + 'Link', (side * .811, y, .22), (.19, .55, .12), _STEEL)
            _block(stage, local + 'Pin', (x, end * pitch, .085), (.052, .062, .263), _YELLOW)
            _block(stage, local + 'Head', (x, end * pitch, -.053), (.047, .102, .036), _STEEL)
            if jam:
                _block(stage, local + 'Guide', (side * 1.25, y, -.011), (.064, .21, .37), _YELLOW)
                _block(stage, local + 'Hinge', (side * 1.1, y, .21), (.38, .22, .12), _STEEL)
    return rig.AddTranslateOp(), rig.AddRotateZOp()


class CornerScene:
    def __init__(self, stage, path, task, camera, feet, sample):
        from pxr import Gf
        from sim2real_stage_motion import ROOT
        import sim2real_truck_locks

        self.task = task
        self.cargo, self.cargo_yaw = _cargo(stage, path + '/Cargo', feet, _AQUA)
        self.rig, self.rig_yaw = _spreader(stage, path + '/Spreader', feet, sample == 'jam',
                                           overhead=camera == 'C3')
        self.attached = sample not in ('place', 'outside')
        # C3 exercises yaw from a stationary trolley. The corner runs isolate
        # engagement at one end, on a level spreader translating with its lens.
        self.overhead = camera == 'C3'
        self.skewed = sample in ('jam', 'incomplete', 'outside')
        self.cargo_x = LANE + (.14 if sample == 'outside' else 0.)
        truck = stage.GetPrimAtPath(ROOT + '/Truck').GetAttribute('xformOp:translate')
        half = _HALF[feet]
        shift = half - _HALF[20]
        offset = 0.
        if task == 'adjacent':
            # Select the forward/rear slot so the active end always faces the
            # second 20 ft box. The two solids remain vertically separated.
            _, end = _signs(camera)
            gap = .23 if sample == 'clear' else -.082
            other, _ = _cargo(stage, path + '/Neighbour', 20, _GREEN)
            other.Set(Gf.Vec3d(LANE, end * (2 * half + gap), DECK))
            shift = 2 * half + gap if end > 0 else 0.
        elif task == 'clearance':
            offset = .265 if sample == 'offset' else 0.
            gap = .018 if sample == 'tight' else .114
            for j, end in enumerate((-1, 1)):
                for i, side in enumerate((-1, 1)):
                    p = f'{path}/Guide{j}{i}'
                    x, y = LANE + side * 1.138 + offset, end * (half + gap + .06)
                    _block(stage, p, (x, y, DECK + .19), (.36, .12, .38), _YELLOW)
                    _block(stage, p + 'Cap', (x, y, DECK + .39), (.38, .12, .02), _GREEN)
                    _block(stage, p + 'Foot', (x, y, DECK), (.46, .25, .067), _STEEL)
        truck.Set(truck.Get() + Gf.Vec3d(offset, shift, 0.))
        center = truck.Get()[1]
        if task == 'adjacent':
            center -= end * (2 * half + gap)
        sim2real_truck_locks.configure(stage, feet, (center,))
        self.move(0.)

    def move(self, seconds):
        from pxr import Gf

        dz = _height(self.task, seconds)
        yaw = 0.
        if self.overhead:
            yaw = (6.5 + .35 * cos(seconds)) if self.skewed else .35 * cos(seconds)
        self.rig.Set(Gf.Vec3d(LANE, 0., _ROOF + dz))
        self.rig_yaw.Set(yaw)
        self.cargo.Set(Gf.Vec3d(self.cargo_x, 0., DECK + (dz if self.attached else 0.)))
        self.cargo_yaw.Set(yaw if self.attached else 0.)
