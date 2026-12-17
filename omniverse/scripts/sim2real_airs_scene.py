"""A private RTG220 lane with moving, physically printed Sim2Real samples."""

import json
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux

from port_container_markings import demo_number
import sim2real_truck_locks
from sim2real_airs_camera import CAMERAS, DECK, LANE, ROOF_PRINT_HEIGHT, ROOF_PRINT_SIZE, ROOF_Z
from sim2real_stage_motion import BASE, ROOT
from waigaoqiao_pavement_font import CHARACTER_ADVANCE, GRID_HEIGHT, lettering


ASSETS = Path(__file__).resolve().parents[1] / 'assets/resource/container/SmartPort_Kit'
SUFFIX = {'dry': 'G1', 'reefer': 'R1', 'dangerous': 'G1', 'tank': 'T1',
          'open_top': 'U1', 'flat_rack': 'P1'}
# Fix the door end at the original closed-box stop, independently of the ink.
C22_DOOR_STOP_Y = 2.191


def _paint(stage, path, faces, colour):
    mesh = UsdGeom.Mesh.Define(stage, path)
    mesh.CreatePointsAttr([point for quad in faces for point in quad])
    mesh.CreateFaceVertexCountsAttr([4] * len(faces))
    mesh.CreateFaceVertexIndicesAttr(list(range(4 * len(faces))))
    mesh.CreateSubdivisionSchemeAttr('none')
    mesh.CreateDoubleSidedAttr(True)
    mesh.CreateDisplayColorAttr([Gf.Vec3f(*colour)])


def _identity_plate(stage, path, number, iso, project, width, height, letter_height, *, ink_scale=1.):
    # Side and roof carry the same physical print, including the ISO code.
    # The ink sits a few millimetres above the backing to avoid z-fighting.
    corners = ((-1, -1), (1, -1), (1, 1), (-1, 1))
    plate = [project(u * width / 2, v * height / 2, 0.) for u, v in corners]
    _paint(stage, path + 'Plate', [plate], (.92, .91, .84))
    step = letter_height * CHARACTER_ADVANCE / GRID_HEIGHT
    strokes = [[project(offset * step + u, v * ink_scale, .004) for u, v in quad]
               for text, offset in ((number, -2.5), (iso, 6))
               for quad in lettering(text, letter_height)]
    _paint(stage, path + 'Ink', strokes, (.008, .012, .018))


def displacement(seconds):
    """Brake into the read zone, hold, then depart. Repeat with the next pass."""
    t = seconds % 20.
    if t < 4:
        return -.45 * (4 - t) ** 2
    if t > 14:
        return .45 * (t - 14) ** 2
    return 0.


class AirsLane:
    def __init__(self):
        root = Sdf.Layer.FindOrOpen(str(BASE))
        if not root:
            raise ValueError('找不到 RTG220 车道场景。')
        self.stage = stage = Usd.Stage.Open(root, Sdf.Layer.CreateAnonymous('airs.usda'))
        stage.SetEditTarget(stage.GetSessionLayer())
        stage.GetPrimAtPath(ROOT + '/Load').SetActive(False)
        self.truck = stage.GetPrimAtPath(ROOT + '/Truck').GetAttribute('xformOp:translate')
        self.home = self.truck.Get()
        self.fill = UsdLux.SphereLight.Define(stage, ROOT + '/AirsFill')
        self.fill.CreateRadiusAttr(.28)
        self.fill_pose = self.fill.AddTranslateOp()
        self.end_lights = []
        for end in ('Left', 'Right'):
            lamp = UsdLux.SphereLight.Define(stage, ROOT + '/Airs' + end)
            lamp.CreateRadiusAttr(.36)
            self.end_lights.append((lamp.AddTranslateOp(), lamp.CreateIntensityAttr(0.)))
        self.catalog = {item['id']: item for item in json.loads((ASSETS / 'catalog.json').read_text(encoding='utf-8'))}
        self.model = None

    def select(self, task, camera, feet, sample, direction=None, angle=0):
        size = min(feet, 40)
        asset = self.catalog[f'{sample}_{size}ft']
        length = asset['dimensions'][1] if feet != 45 else 13.716
        self.half_length = length / 2
        # Match the top face of the door rail (30–146 mm from the end).
        # The 45 ft body stretches the rail too. Other mounts are independent.
        stretch = length / asset['dimensions'][1]
        center, depth = {'flat_rack': (.089, .156), 'tank': (.499, .164),
                         'open_top': (.127, .164)}.get(sample, (.088 * stretch, .116 * stretch))
        roof_y = -length / 2 + center
        for side, (position, power) in zip((-1, 1), self.end_lights):
            position.Set(Gf.Vec3d(LANE, side * (self.half_length + 1.), ROOF_Z + 2.6))
            power.Set(1800. if task == 'door' else 0.)
        if task == 'door':
            self.fill.CreateIntensityAttr().Set(0.)
        else:
            eye = Gf.Vec3d(*CAMERAS[camera][0])
            self.fill_pose.Set(eye + Gf.Vec3d(0, 0, -.4))
            self.fill.CreateIntensityAttr().Set(0. if camera in ('C8', 'C9', 'C22') else 3800.)
        key = sample, feet, direction
        if self.model != key:
            path = ROOT + '/AirsCargo'
            if self.model:
                self.stage.RemovePrim(path)
            cargo = UsdGeom.Xform.Define(self.stage, path)
            self.cargo = cargo.AddTranslateOp()
            if direction == 'right':
                cargo.AddRotateZOp().Set(180.)
            model = UsdGeom.Xform.Define(self.stage, path + '/Body')
            model.GetPrim().GetReferences().AddReference((ASSETS / asset['file']).as_posix())
            original = self.stage.GetPrimAtPath(path + '/Body/ContainerNumber')
            if not original:
                raise ValueError('无法加载集装箱样本。')
            # Replace the stock lettering in this private layer. Otherwise
            # the vertical number is partially occluded by the new panel.
            original.SetActive(False)
            if feet == 45:
                # No 45 ft asset in the Waisi kit. Stretch just the body and
                # suppress its 40 ft door data. Never stretch the new stencils.
                model.AddScaleOp().Set(Gf.Vec3f(1., stretch, 1.))
                self.stage.GetPrimAtPath(path + '/Body/DoorPrint').SetActive(False)
            if task == 'door':
                from sim2real_airs_leaf import DoorLeaf
                self.leaf = DoorLeaf(model.GetPrim(), stretch)
            else:
                self.leaf = None
            iso = {20: '22', 40: '42', 45: 'L2'}[feet] + SUFFIX[sample]
            height = .226 if sample == 'flat_rack' else 2.22
            number = demo_number(870045) if feet == 45 else asset['number']
            _identity_plate(self.stage, path + '/Side', number, iso,
                            lambda u, v, d: (-1.226 - d, -length / 2 + 1.30 - u, height + v),
                            2.04, .29, .16)
            # Only compress the ink vertically, leaving the 1.56 m span intact.
            _identity_plate(self.stage, path + '/Roof', number, iso,
                            lambda u, v, d: (u, roof_y + v, ROOF_Z - DECK - .004 + d),
                            1.56, depth, ROOF_PRINT_SIZE, ink_scale=ROOF_PRINT_HEIGHT / ROOF_PRINT_SIZE)
            self.model = key
        # A gate inspection pass: stop with the rear-side stencil at the
        # selected head. The cab and trailer move together with the cargo.
        if task in ('truck', 'door'):
            self.stop = 0.
        elif camera == 'C22':
            self.stop = C22_DOOR_STOP_Y + length / 2
        else:
            self.stop = CAMERAS[camera][0][1] + length / 2 - 1.30
        self.cab_offset = length / 2 - 3.029
        if task == 'door' and direction == 'right':
            # Leave clearance for the leaf to swing towards the tractor.
            self.cab_offset += 1.1
        sim2real_truck_locks.configure(self.stage, feet, (self.home[1] + self.cab_offset,))
        if task == 'door':
            self.leaf.set_angle(angle)
        self.move(0. if task == 'door' else displacement(2.))

    def move(self, delta):
        along = self.stop + delta
        self.cargo.Set(Gf.Vec3d(LANE, along, DECK))
        self.truck.Set(self.home + Gf.Vec3d(0., along + self.cab_offset, 0.))
