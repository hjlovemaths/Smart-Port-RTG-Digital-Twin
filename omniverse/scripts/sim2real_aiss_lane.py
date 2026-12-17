"""Movable cargo and trailer fittings authored only on the isolated RTG220 session layer."""

from math import cos, pi

from pxr import Gf, Sdf, UsdGeom, UsdLux, UsdShade

from sim2real_airs_camera import DECK, LANE
from sim2real_airs_scene import ASSETS
from sim2real_aiss_vision import HALF, YARD_X, end_of
import sim2real_truck_locks
from sim2real_stage_motion import ROOT


def _block(stage, path, xyz, dimensions, color, *, reflector=False):
    body = UsdGeom.Cube.Define(stage, path)
    body.CreateSizeAttr(1.)
    body.AddTranslateOp().Set(Gf.Vec3d(*xyz))
    body.AddScaleOp().Set(Gf.Vec3f(*dimensions))
    body.CreateDisplayColorAttr([Gf.Vec3f(*color)])
    if reflector:
        # Low self illumination approximates the reflective paint in the
        # simulated inspection lamps, including the far side under the box.
        paint = UsdShade.Material.Define(stage, path + '/Paint')
        shader = UsdShade.Shader.Define(stage, path + '/Paint/Surface')
        shader.CreateIdAttr('UsdPreviewSurface')
        shader.CreateInput('diffuseColor', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*color))
        shader.CreateInput('emissiveColor', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*color) * .32)
        shader.CreateOutput('surface', Sdf.ValueTypeNames.Token)
        paint.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), 'surface')
        UsdShade.MaterialBindingAPI.Apply(body.GetPrim()).Bind(paint)


def _container(stage, path, feet):
    cargo = UsdGeom.Xform.Define(stage, path)
    body = UsdGeom.Xform.Define(stage, path + '/Body')
    body.GetPrim().GetReferences().AddReference((ASSETS / f'dry_{min(40, feet)}ft.usdc').as_posix())
    if feet == 45:
        body.AddScaleOp().Set(Gf.Vec3f(1., HALF[45] / HALF[40], 1.))
        for piece in ('DoorPrint', 'ContainerNumber'):
            stage.GetPrimAtPath(path + '/Body/' + piece).SetActive(False)
    return cargo.AddTranslateOp()


def _stroke(seconds):
    # Two seconds at inspection height, with zero velocity at each reversal.
    t = seconds % 6.
    return .5 - .5 * cos(pi * min(1., t / 2., (6. - t) / 2.))


class LaneScene:
    def __init__(self, lane, path, task, camera, feet, sample):
        self.lane, self.task, self.sample = lane, task, sample
        stage = lane.stage
        self.half = HALF[feet]
        self.yard = camera in ('C1', 'C2')
        self.sign = end_of(camera) if task == 'clearance' else 1
        if self.sign < 0:
            stage.GetPrimAtPath(ROOT + '/Truck').GetAttribute('xformOp:rotateZ').Set(0.)
        if task == 'twin':
            if self.yard:
                # Clear just the two existing 20 ft tiers in row 1 of bay 015.
                stock = UsdGeom.PointInstancer.Get(stage, ROOT + '/Yard/StackedContainers')
                stock.CreateInvisibleIdsAttr().Set([1511, 1512])
            self.bodies = []
            for i, center in enumerate((0.,) if sample == 'single' else (-3.11, 3.11)):
                size = feet if sample == 'single' else 20
                body = path + '/Cargo' + str(i)
                self.bodies.append((_container(stage, body, size), center))
                # Same end rails and corner castings on every box, including singles.
                for j, side in enumerate((-1, 1)):
                    _block(stage, body + '/TopRail' + str(j), (0, side * (HALF[size] - .084), 2.59),
                           (2.12, .124, .022), (.72, .76, .75))
            if not self.yard:
                seat = lane.home[1] + self.half - 3.029 + .42
                sim2real_truck_locks.configure(stage, size, [seat-y for _, y in self.bodies])
            return

        self.cargo = _container(stage, path + '/Cargo', feet)
        self.cab_gap = (.22 if sample == 'close' else .68) if task == 'clearance' else .18
        sim2real_truck_locks.configure(stage, feet, (self.half + self.cab_gap - 4.74,))
        self.chassis = UsdGeom.Xform.Define(stage, path + '/Fittings').AddTranslateOp()
        if feet == 45:
            for i, side in enumerate((-1, 1)):
                _block(stage, path + f'/Fittings/Extension{i}', (side * .74, self.sign * (.94 - self.half), DECK - .25),
                       (.16, 2.14, .24), (.09, .11, .13))
        for i, direction in enumerate((-1, 1)):
            # Side reflector on each lower casting and a painted trailer crossmember.
            y = direction * (self.half - .105)
            _block(stage, path + f'/Cargo/Corner{i}', (-1.227, y, .091),
                   (.022, .194, .146), (1., .62, .008), reflector=True)
            _block(stage, path + f'/Fittings/Bolster{i}', (0, y, DECK - .114),
                   (2.46, .26, .22), (.035, .049, .06))
            _block(stage, path + f'/Fittings/Reflector{i}', (-1.235, y, DECK - .114),
                   (.01, .236, .18), (.015, .55, .64), reflector=True)
            lamp = UsdLux.SphereLight.Define(stage, path + f'/Fill{i}')
            lamp.AddTranslateOp().Set(Gf.Vec3d(LANE - 2.4, direction * self.half, 2.24))
            lamp.CreateIntensityAttr(620.)
            lamp.CreateRadiusAttr(.25)

        if task == 'clearance':
            # The cab rear pillar moves with the truck. Only the mounted reflector is coloured.
            _block(stage, path + '/Fittings/Pillar', (-.975, self.sign * (self.half + .072), 1.59),
                   (.06, .144, .70), (.91, .035, .012), reflector=True)
        if task == 'locks':
            count = ('none', 'one', 'two', 'three', 'four').index(sample)
            for i, (side, end) in enumerate(((-1, -1), (-1, 1), (1, -1), (1, 1))[:count]):
                x, y = side * 1.13, end * (self.half - .105)
                lock = path + f'/Cargo/Twistlock{i}'
                _block(stage, lock + 'Flange', (x, y, -.032), (.158, .18, .064), (.16, .17, .18))
                _block(stage, lock + 'Shank', (x, y, -.097), (.087, .083, .092), (.82, .044, .012), reflector=True)
                _block(stage, lock + 'Head', (x, y, -.163), (.145, .117, .065), (.97, .058, .013), reflector=True)

    def move(self, seconds):
        rise = _stroke(seconds)
        box_z = deck_z = gap = 0.
        if self.task == 'twin':
            along = 0. if self.yard else -.48 * (1 - rise)
            for body, y in self.bodies:
                body.Set(Gf.Vec3d(YARD_X if self.yard else LANE, y + along, -.145 if self.yard else DECK))
            self.lane.truck.Set(self.lane.home + Gf.Vec3d(0., along + self.half - 3.029 + .42, 0.))
            return
        if self.task == 'clearance':
            box_z = .36 * (1. - rise)
            gap = self.cab_gap
        elif self.task == 'lift':
            box_z = .20 * rise
            if self.sample == 'caught':
                deck_z = box_z
        else:
            box_z = .50 * rise
        self.cargo.Set(Gf.Vec3d(LANE, 0., DECK + box_z))
        self.chassis.Set(Gf.Vec3d(LANE, self.sign * gap, deck_z))
        cab_edge = self.half + self.cab_gap
        self.lane.truck.Set(Gf.Vec3d(LANE, self.sign * (cab_edge - 4.74), self.lane.home[2] + deck_z))
