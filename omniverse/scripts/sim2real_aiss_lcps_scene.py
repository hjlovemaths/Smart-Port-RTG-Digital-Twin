"""Private Omniverse yard and ship clearance exercises. No plant control."""

from math import cos, pi

from pxr import Gf, UsdGeom

from sim2real_aiss_corners import _spreader
from sim2real_aiss_lane import _block, _container
from sim2real_aiss_lcps import BASELINE, BEAM_Y, BEAM_Z, INSET, SHIP_Z, mounting
from sim2real_stage_motion import ROOT, SCENES


def _mark(stage, path, centre, colour, vertical=False):
    # Two equal retroreflective patches on a dark rail. Same materials,
    # spacing and mounting for every pass, irrespective of the risk.
    x, y, z = centre
    length = BASELINE + .28
    size = (.28, length, .015) if vertical else (length, .28, .015)
    _block(stage, path + 'Backing', (x, y, z-.012), size, (.02, .02, .02))
    for i, offset in enumerate((-BASELINE/2, BASELINE/2)):
        p = (x, y+offset, z-.002) if vertical else (x+offset, y, z-.002)
        _block(stage, path + str(i), p, (.20, .20, .004), colour, reflector=True)


def _stack(stage, path, x, y, bottom, tiers):
    for i in range(tiers):
        pose = _container(stage, path + str(i), 20)
        pose.Set(Gf.Vec3d(x, y, bottom + i * 2.591))
    return bottom + tiers * 2.591


def _ship(stage, path):
    # Keep the actual Waisi hatch covers and deck cargo under the moving
    # 104 camera. Rotate the ship so +X is seaward and the deck is at Z=0.
    vessel = UsdGeom.Xform.Define(stage, path + '/Vessel')
    prim = vessel.GetPrim()
    prim.GetReferences().AddReference((SCENES / 'waisi.usda').as_posix(),
                                      '/World/PortPopulation/Berths/Vessel_02')
    deck = prim.GetAttribute('ship:deckZ').Get()
    transform = Gf.Matrix4d().SetRotate(Gf.Rotation(Gf.Vec3d(0, 0, 1), 180.))
    transform.SetTranslateOnly(Gf.Vec3d(110., 0., -deck))
    vessel.MakeMatrixXform().Set(transform)
    _block(stage, path + '/Water', (110., 0., -8.), (180., 360., .2), (.02, .18, .24))
    # Locate the real 40 ft box spanning bays 17/19. Only this scene builder
    # sees USD. The reader measures the forward obstruction from its pixels.
    top = prim.GetChild('Model').GetChild('Bay18').GetChild('R08_T86')
    centre = transform.Transform(UsdGeom.Xformable(top).GetLocalTransformation().ExtractTranslation())
    half = top.GetAttribute('ship:displayDimensions').Get() / 2
    return centre[0] - half[0] + INSET, centre[2] + half[2]


class ClearanceScene:
    def __init__(self, stage, path, camera, sample):
        self.camera = camera
        self.ship = camera == 'STS-104'
        side, end, self.fov = mounting(camera)
        if self.ship:
            row_x, row_z = _ship(stage, path)
            # Empty slot on row 10, with a neighbouring 20 ft stack on bay 19.
            x, y = 110.-12.75, -67.9
            bay_y = -74.2
            bay_z = _stack(stage, path + '/Bay', x, bay_y, .125, 4)
            self.x = x-.42
            self.y = y + (-.18 if sample == 'bay' else .24)
            self.z = {'low': 6.55, 'bay': 9.26, 'clear': 12.1}[sample]
        else:
            stock = UsdGeom.PointInstancer.Get(stage, ROOT + '/Yard/StackedContainers')
            stock.CreateInvisibleIdsAttr().Set([1221, 1222, 1511, 1512, 1531])
            # Clear the original rig in this session while the empty head
            # passes the two neighbouring stacks at row 2 of bay 015.
            for name in ('Spreader', 'Ropes'):
                UsdGeom.Imageable(stage.GetPrimAtPath(ROOT + '/RTG220/' + name)).MakeInvisible()
            x, y = -2.208114, 0.
            # C1/C2 stay fixed to the trolley while the head is offset.
            self.trolley_eye = (x + side * 1.38, y + end * 2.7, 19.7)
            row_centre, bay_y = x + side * 2.818, end * 6.458
            row_x = row_centre - side * (1.219 - INSET)
            row_z = _stack(stage, path + '/Row', row_centre, y, -.145, 2)
            bay_z = _stack(stage, path + '/Bay', x, bay_y, -.145, 2)
            self.x = x + (side * .315 if sample == 'row' else 0.)
            self.y = y + (end * .335 if sample == 'bay' else 0.)
            self.z = row_z + .86
        self.rig, _ = _spreader(stage, path + '/Head', 20, False)
        _mark(stage, path + '/Head/Beam', (0., end*BEAM_Y, BEAM_Z), (1., .001, .94))
        _mark(stage, path + '/RowEdge', (row_x, y + end*2., row_z+.02), (.001, .97, 1.), True)
        _mark(stage, path + '/BayEdge', (x, bay_y-end*(3.029-INSET), bay_z+.02), (.01, 1., .001))

    def restore(self, stage):
        if not self.ship:
            for name in ('Spreader', 'Ropes'):
                UsdGeom.Imageable(stage.GetPrimAtPath(ROOT + '/RTG220/' + name)).GetVisibilityAttr().Clear()

    def move(self, seconds):
        travel = .5 - .5 * cos(seconds * pi / 2.6)
        x, y, z = self.x, self.y, self.z
        side, end, _ = mounting(self.camera)
        if self.ship:
            x += 1.04 * travel
            # STS_08 CAD camera 104 minus the centre of the four locks.
            eye = (x + 3.865232, y - .002943, SHIP_Z)
        else:
            z -= 1.02 * travel
            if self.camera in ('C1', 'C2'):
                eye = self.trolley_eye
            else:
                eye = (x + side * 1.51, y + end * 3.15, z + 2.55)
        self.rig.Set(Gf.Vec3d(x, y, z))
        self.spec = eye, (eye[0], eye[1], eye[2]-1.), (0., 1., 0.), self.fov
