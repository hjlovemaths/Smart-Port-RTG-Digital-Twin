"""A private RTG220 bay for camera-guided pick and place exercises."""

from math import atan, cos, degrees, radians, sin

import numpy as np
from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdShade, Vt

from rtg_cad_telescope import LOCK_PITCH
from rtg_product_model import add_product_camera
from sim2real_airs_camera import DOOR_ENDS, DOOR_SIDES, PRODUCT_TO_CROP
from sim2real_airs_scene import _paint
from sim2real_aiss_corners import _cargo
from sim2real_aiss_lane import _block
from sim2real_stage_motion import BASE, RIG, ROOT, get_layout
from waigaoqiao_rtg220_lock_fit import fit_lock_heads
import sim2real_truck_locks


PATH = ROOT + '/Amls'
SLOT_CORNERS = ROOT + '/Yard/SlotCorners'
SLOT_REACH = 3.12  # From the centre of one 20 ft bay to its painted end.
HEIGHT = 2.591
C3_HEIGHT = 17.35  # Under the Waisi trolley, whose underside is at 17.624 m.
STEEL = (.086, .119, .147)
YELLOW = (.97, .49, .018)
RED = (.89, .042, .012)
CASTING_PAINT = (.02, .86, .91)


def _paint_castings(stage, path):
    paint = UsdShade.Material.Define(stage, path + '/CastingFinish')
    shader = UsdShade.Shader.Define(stage, path + '/CastingFinish/Surface')
    shader.CreateIdAttr('UsdPreviewSurface')
    shader.CreateInput('diffuseColor', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*CASTING_PAINT))
    shader.CreateInput('emissiveColor', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*CASTING_PAINT) * .24)
    shader.CreateOutput('surface', Sdf.ValueTypeNames.Token)
    paint.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), 'surface')
    UsdShade.MaterialBindingAPI.Apply(stage.GetPrimAtPath(path + '/CastingPaint')).Bind(paint)


def _rotate(x, y, yaw):
    c, s = cos(radians(yaw)), sin(radians(yaw))
    return c * x - s * y, s * x + c * y


def _lens_position(feet, side, end):
    # SurveySpreader/C4..C7/RTG_dark_glass optical centres relative to
    # contactDatum. The 20 ft setting follows the same sliding end carriages.
    x = side * 1.29 + end * .0025
    y = end * (LOCK_PITCH[feet] / 2 + .199)
    # Calibrated image crop for seeing both the casting and end-beam web.
    # The exterior assembly follows the Product mount on the actual CAD.
    return x - side * .08, y + end * .12, .4521 - .24


def _roof_marks(stage, path, half):
    """Reuse the load's actual stencilled ID on both short rails."""
    number = stage.GetPrimAtPath(path + '/ContainerNumber')
    for prim in number.GetChildren():
        if not prim.IsA(UsdGeom.Mesh):
            continue
        mesh = UsdGeom.Mesh(prim)
        vertices = np.array(mesh.GetPointsAttr().Get())
        roof = vertices[:, 2] > 2.54
        if not roof.any() or set(mesh.GetFaceVertexCountsAttr().Get()) != {4}:
            continue
        # Leave the side and end-wall lettering untouched.
        indices = np.asarray(mesh.GetFaceVertexIndicesAttr().Get()).reshape(-1, 4)
        ink = indices[roof[indices].all(axis=1)]
        if not len(ink):
            continue
        vertices[roof, 1] += .088 - half - vertices[roof, 1].mean()
        vertices[roof, 2] = HEIGHT - .003
        points = Vt.Vec3fArray.FromNumpy(vertices)
        mesh.GetPointsAttr().Set(points)
        mesh.GetExtentAttr().Set(UsdGeom.PointBased.ComputeExtent(points))
        front = vertices[ink] * (-1., -1., 1.)
        _paint(stage, path + '/FrontNumber', front.tolist(), (.96, .96, .9))
        break
    stripes = []
    for end in (-1, 1):
        for side in (-1, 1):
            for i in range(3):
                x = side * .76 + .10 * (i - 1)
                stripes.append([(x + u, end * (half - .088 + v), HEIGHT - .003)
                                for u, v in ((-.05, -.04), (.005, -.04), (.05, .04), (-.005, .04))])
    _paint(stage, path + '/EndStripes', stripes, YELLOW)


class AmlsScene:
    """X is trolley travel, Y is gantry travel. Poses use metres and degrees."""

    marker_z = 1.12

    def __init__(self):
        layer = Sdf.Layer.FindOrOpen(str(BASE))
        if not layer:
            raise ValueError('未找到 RTG220 堆场场景。')
        stage = self.stage = Usd.Stage.Open(layer, Sdf.Layer.CreateAnonymous('amls.usda'))
        stage.SetEditTarget(stage.GetSessionLayer())
        lines = UsdGeom.Mesh.Define(stage, SLOT_CORNERS)
        lines.GetPrim().GetReferences().AddReference(
            BASE.with_name('sim2real_rtg220_markings.usdc').as_posix(), SLOT_CORNERS)
        self.layout = get_layout(stage)
        # Both the private cameras and the visual survey operate in the bay frame.
        stage.GetPrimAtPath(ROOT).GetAttribute('xformOp:transform:surveyPlacement').Set(Gf.Matrix4d(1.))
        stage.GetPrimAtPath(ROOT + '/Load').SetActive(False)
        self.stock = UsdGeom.PointInstancer.Get(stage, ROOT + '/Yard/StackedContainers')
        self.truck = stage.GetPrimAtPath(ROOT + '/Truck')
        self.home = self.truck.GetAttribute('xformOp:translate').Get()
        rig = stage.GetPrimAtPath(RIG)
        spreader = rig.GetChild('Spreader')
        datum = self.contact_datum = spreader.GetAttribute('smartPort:contactDatum').Get()
        self.size = spreader.GetAttribute('smartPort:spreaderSizeFt')
        self.body = UsdGeom.Mesh(spreader.GetChild('Body'))
        # The yard overlay fits the 20 ft endpoint. Its weaker operating CAD
        # reference contains the matching 40 ft endpoint with identical faces.
        attr = self.body.GetPointsAttr()
        original = attr.GetPropertyStack()[-1].default
        short = attr.Get()
        if self.size.Get() != 20 or len(original) != len(short):
            raise ValueError('RTG220 吊具的 20 尺与 40 尺 CAD 端点不匹配。')
        self.endpoints = {20: short, 40: fit_lock_heads(self.body, original, 40, datum)}
        assembly = UsdGeom.Xformable(spreader)
        self.rig = assembly.AddTranslateOp(opSuffix='amls')
        self.rig_yaw = assembly.AddRotateZOp(opSuffix='amls')
        assembly.AddTranslateOp(opSuffix='contact').Set(-datum)
        self.gantry = UsdGeom.Xformable(rig).AddTranslateOp(opSuffix='amls')
        self.trolley = UsdGeom.Xformable(rig.GetChild('Trolley')).AddTranslateOp(opSuffix='amls')
        # Follow the same contact transform and yaw as the actual end beams.
        add_product_camera(stage, RIG + '/Trolley/Optics', 'C3')
        self.cameras = {}
        for camera in DOOR_ENDS:
            devices = add_product_camera(stage, RIG + '/Spreader/Optics' + camera, camera)
            self.cameras[camera] = UsdGeom.Xformable(devices).AddTransformOp()
        self.datum = Gf.Vec3d(datum[0], datum[1], 0.)
        self.ropes = UsdGeom.Mesh(rig.GetChild('Ropes'))
        self.ropes.GetNormalsAttr().Block()
        self.points = np.array(self.ropes.GetPointsAttr().Get()) - np.asarray(self.datum)
        self.lower = self.points[:, 2] < self.points[:, 2].mean()
        self.points[self.lower, 2] -= datum[2]
        self._job = None

    def _prepare_target(self, area, operation, feet, tier):
        yard = area == 'yard'
        self.cx = self.layout['pickup' if yard else 'dropoff']['y']
        self.cy = 0.
        self.pick = operation == 'pick'
        self.half = {20: 3.029, 40: 6.096}[feet]
        # The stock survey locates pickup on tier two of row 3. Rebuild
        # just the working cell.
        ground = self.layout['pickup']['z'] - HEIGHT
        self.base = ground + (tier - 1) * HEIGHT if yard else self.layout['dropoff']['z']
        self.contact = self.base + (HEIGHT if self.pick else 0.)
        self.marker_arm = .70 if feet == 20 else 1.18
        self.floor_lines = yard and tier == 1 and not self.pick
        self.arm = 1.268 if self.floor_lines else 1.138
        self.reach = self.half - .089
        self.target_z = .001 if yard or self.pick else .044
        if yard:
            self._yard_slot(feet)
        self._bay_lighting(yard and feet == 40)
        self.distance = C3_HEIGHT - self.contact
        # The 40 ft footprint has only 16.5 mm of side clearance inside
        # the paint. Keep the whole stack on the surveyed slot axis.
        centered = self.floor_lines or feet == 40
        self.target = {
            'yard': (0., 0., 0.) if centered else (.010 + tier * .005, -.012 - tier * .006, .14 * tier),
            'internal': (-.025, .032, -.38),
            'external': (.036, -.039, .58),
        }[area]
        tx, ty, yaw = self.target
        stock_points = np.array(self.stock.GetPositionsAttr().Get())
        x, y = stock_points[:, 0], stock_points[:, 1]
        clear = (abs(x - self.cx) < 3.5) & (abs(y - self.cy) < self.half + 6.3)
        # Keep the lane-side oblique camera clear of the foreground pile.
        clear |= (abs(x + 5.026) < .1) & (abs(y - self.cy) < 6.3)
        self.stock.GetInvisibleIdsAttr().Set(np.array(self.stock.GetIdsAttr().Get())[clear].tolist())
        if yard:
            for n in range(tier - 1):
                path = PATH + f'/Stack{n}'
                body, rotation = _cargo(self.stage, path, feet, STEEL)
                if not self.pick and n == tier - 2:
                    _paint_castings(self.stage, path)
                ratio = (n + 1) / (tier - 1)
                body.Set(Gf.Vec3d(self.cx + tx * ratio, self.cy + ty * ratio, ground + HEIGHT * n))
                rotation.Set(yaw * ratio)
        self._park_truck(area, feet)

        target = UsdGeom.Xform.Define(self.stage, PATH + '/Target')
        target.AddTranslateOp().Set(Gf.Vec3d(self.cx + tx, self.cy + ty, self.contact))
        target.AddRotateZOp().Set(yaw)
        if not yard and not self.pick:
            # Paint the exposed seats of the four simulated chassis locks.
            for i, side in enumerate((-1, 1)):
                for j, end in enumerate((-1, 1)):
                    _block(self.stage, PATH + f'/Target/SeatPaint{i}{j}',
                           (side * 1.138, end * self.reach, .042),
                           (.145, .145, .004), (.02, .86, .91), reflector=True)

    def _yard_slot(self, feet):
        # 4C / R03 is surveyed relative to bay 015. Bay numbers increase
        # towards -Y. A 40 ft load occupies 015 and 017, centred on 016.
        # Keep both original sets of paint, including their common seam.
        corners = UsdGeom.Mesh.Get(self.stage, SLOT_CORNERS)
        points = np.asarray(corners.GetPointsAttr().Get(), dtype=float).reshape(-1, 64, 3)
        center = points.mean(axis=1)
        row = np.flatnonzero(abs(center[:, 0] - self.cx) < .1)
        first = row[np.argmin(abs(center[row, 1]))]
        last = first
        if feet == 40:
            following = row[center[row, 1] < center[first, 1]]
            last = following[np.argmax(center[following, 1])]
            self.cy = float((center[first, 1] + center[last, 1]) / 2)
        if self.floor_lines:
            # Only the empty ground tier uses the two outer painted ends.
            self.reach = SLOT_REACH + float(center[first, 1] - center[last, 1]) / 2
            self.target_z = float(points[first, :, 2].max() - self.contact)

    def _bay_lighting(self, enabled):
        # At 016 the stacks on both ends shade the ground and the vertical
        # yellow beam faces used to identify the four cameras. Approximate
        # bounced light in this private stage, where the tiles run without GI.
        shader = UsdShade.Shader.Get(self.stage, RIG + '/Materials/rtg_spreader_safety_yellow/Principled_BSDF')
        if enabled:
            fill = UsdLux.DistantLight.Define(self.stage, PATH + '/BayFill')
            fill.CreateIntensityAttr(165.)
            fill.CreateAngleAttr(12.)
            UsdLux.ShadowAPI.Apply(fill.GetPrim()).CreateShadowEnableAttr(False)
            paint = shader.CreateInput('emissiveColor', Sdf.ValueTypeNames.Color3f)
            paint.Set(Gf.Vec3f(.036, .029, .0005))
        else:
            # The fill light is removed with PATH on job changes. Restore
            # the original CAD paint as well when leaving this yard bay.
            shader.GetPrim().RemoveProperty('inputs:emissiveColor')

    def _park_truck(self, area, feet):
        truck = self.truck
        tx, ty, yaw = self.target if area != 'yard' else (0., 0., 0.)
        station = sim2real_truck_locks.FRONT_SLOT + self.half - 3.029
        dx, dy = _rotate(0., station, yaw)
        truck.GetAttribute('xformOp:translate').Set(Gf.Vec3d(self.home[0] + tx + dx, ty + dy, self.home[2]))
        truck.GetAttribute('xformOp:rotateZ').Set(180. + yaw)
        sim2real_truck_locks.configure(self.stage, feet, (station,))
        external = area == 'external'
        # External chassis lack the yard dispatch beacon.
        for name in ('DispatchBeacon', 'VehicleNumber'):
            UsdGeom.Imageable(truck.GetChild(name)).CreateVisibilityAttr().Set(
                'invisible' if external else 'inherited')
        beacon = truck.GetChild('Cyan').GetChild('Surface')
        for name in ('diffuseColor', 'emissiveColor'):
            beacon.GetAttribute('inputs:' + name).Set(Gf.Vec3f(.94, .35, .01))
        if external:
            _block(self.stage, PATH + '/Target/ExternalCab',
                   (0., self.half + 1.68, 2.03 - self.contact), (1.90, 2.2, .05), RED)

    def _equipment(self, feet, sample):
        from sim2real_cinema import spreader_offset

        stage = self.stage
        for camera, transform in self.cameras.items():
            transform.Set(spreader_offset(camera, self.half))
        self.cargo, self.cargo_yaw = _cargo(stage, PATH + '/Cargo', feet, (.48, .56, .60))
        if self.pick:
            _paint_castings(stage, PATH + '/Cargo')
        _roof_marks(stage, PATH + '/Cargo', self.half)
        if feet != self.size.Get():
            points = self.endpoints[feet]
            self.body.GetPointsAttr().Set(points)
            self.body.GetExtentAttr().Set(UsdGeom.PointBased.ComputeExtent(points))
            self.size.Set(feet)
        # Survey targets on top of the CAD crossheads, outside the lens frusta.
        beam = PATH + '/Reflectors'
        pads = UsdGeom.Xform.Define(stage, beam)
        self.pads, self.pads_yaw = pads.AddTranslateOp(), pads.AddRotateZOp()
        for j, end in enumerate((-1, 1)):
            for i, side in enumerate((-1, 1)):
                path = beam + f'/Marker{i}{j}'
                x, y = side * self.marker_arm, end * (self.half - .10)
                _block(stage, path + 'Bracket', (x, y, .946), (.105, .16, .25), STEEL)
                _block(stage, path + 'Mount', (x, y, 1.085), (.24, .26, .034), STEEL)
                _block(stage, path, (x, y, self.marker_z - .009), (.20, .24, .018),
                       (1., .001, .91), reflector=True)
        self.obstacle = None
        if sample in ('jam', 'guide', 'lock'):
            # The first approach meets a raised guide or pin at the same
            # clearance as the simulated contact sensor. It resets on retry.
            fault = PATH + '/Target/Interference'
            group = UsdGeom.Xform.Define(stage, fault)
            self.obstacle = group.CreateVisibilityAttr()
            z = {'jam': .15, 'guide': .075, 'lock': .038}[sample]
            if sample == 'lock':
                _block(stage, fault + '/Head', (1.1295, .103 - self.half, z / 2),
                       (.108, .055, z), RED)
            else:
                _block(stage, fault + '/Bracket', (1.25, .135 - self.half, z / 2 - .12),
                       (.067, .245, z + .24), YELLOW)
                _block(stage, fault + '/Stop', (1.15, .13 - self.half, z - .014),
                       (.25, .228, .028), RED)

    def select(self, area, operation, feet, tier, sample):
        job = area, operation, feet, tier, sample
        if self._job != job:
            if self.stage.GetPrimAtPath(PATH):
                self.stage.RemovePrim(PATH)
            UsdGeom.Xform.Define(self.stage, PATH)
            self._prepare_target(area, operation, feet, tier)
            self._equipment(feet, sample)
            self._job = job
        self._attempt = None
        self.move(0., 0., 0., 1.55, not self.pick, 1)

    def survey(self, enabled):
        # Acquire the unobstructed target before the suspended assembly
        # enters the work envelope. Do not publish this setup to the operator.
        paths = (RIG + '/Spreader', RIG + '/Ropes', PATH + '/Reflectors')
        if not self.pick:
            paths += (PATH + '/Cargo',)
        for path in paths:
            image = UsdGeom.Imageable.Get(self.stage, path)
            image.CreateVisibilityAttr().Set('invisible' if enabled else 'inherited')

    def move(self, x, y, yaw, gap, attached, attempt):
        if self.obstacle and attempt != self._attempt:
            self.obstacle.Set('inherited' if attempt == 1 else 'invisible')
        self._attempt = attempt
        # The controller works in offsets from the selected bay. The
        # spreader and ropes inherit this translation from the gantry.
        y += self.cy
        z = self.contact + gap + (0. if self.pick else HEIGHT)
        self.pose = self.cx + x, y, z, yaw
        self.gantry.Set(Gf.Vec3d(0, y, 0))
        self.trolley.Set(Gf.Vec3d(self.cx + x, 0., 0.) - self.datum)
        # The original spreader already inherits Y from the gantry.
        self.rig.Set(Gf.Vec3d(self.cx + x, 0., z))
        self.rig_yaw.Set(yaw)
        self.pads.Set(Gf.Vec3d(self.cx + x, y, z))
        self.pads_yaw.Set(yaw)
        if attached:
            self.cargo.Set(Gf.Vec3d(self.cx + x, y, z - HEIGHT))
            self.cargo_yaw.Set(yaw)
        else:
            tx, ty, angle = self.target
            self.cargo.Set(Gf.Vec3d(self.cx + tx, self.cy + ty, self.base))
            self.cargo_yaw.Set(angle)

        # Ropes are children of the gantry. Rotate the lower ends about
        # the suspension centre while the upper sheaves follow the trolley.
        points = self.points.copy()
        c, s = cos(radians(yaw)), sin(radians(yaw))
        points[self.lower, :2] = points[self.lower, :2] @ [[c, s], [-s, c]]
        points[self.lower, 2] += z
        points[:, 0] += self.cx + x
        vertices = Vt.Vec3fArray.FromNumpy(points.astype('f'))
        self.ropes.GetPointsAttr().Set(vertices)
        self.ropes.GetExtentAttr().Set(UsdGeom.PointBased.ComputeExtent(vertices))

    def optics(self, camera):
        if camera == 'overview':
            if self._job[0] == 'yard' and self._job[2] == 40:
                # Frame the near ground corners as well as the raised
                # spreader, widening the view as the stack grows.
                tier = self._job[3]
                height = self.layout['pickup']['z'] - HEIGHT + .65 * tier * HEIGHT + 1.4
                return ((self.cx - 9.8, self.cy - 4.2, height + 10.),
                        (self.cx, self.cy, height), (0., 0., 1.), 70. + 6 * tier)
            sign = -1 if self._job[0] == 'yard' else 1
            height = self.contact + (1.95 if not self.pick else .85)
            return ((self.cx + sign * 9.8, -6.4, height + 6.8),
                    (self.cx, 0., height), (0., 0., 1.), 69. if self.half > 4 else 49.)
        if camera == 'C3':
            # Maintain field coverage at the highest approach. Include the
            # box widths in the vertical 9:16 crop on a short box.
            near = self.distance - (0. if self.pick else HEIGHT) - 1.55 - self.marker_z
            extent = max((self.half + .94) / near, 4.97 / (self.distance - self.target_z))
            return ((self.cx, self.cy, C3_HEIGHT), (self.cx, self.cy, self.contact), (1., 0., 0.),
                    2 * degrees(atan(extent)))
        # All four views share the C3 orientation. +Y is the cab (left)
        # and +X is the top row. Keep the mount fixed during descent.
        camera = PRODUCT_TO_CROP[camera]
        end = -1 if DOOR_ENDS[camera] == 'left' else 1
        side = DOOR_SIDES[camera]
        x, y, z, yaw = self.pose
        lx, ly, lz = _lens_position(self._job[2], side, end)
        dx, dy = _rotate(lx, ly, yaw)
        eye = x + dx, y + dy, z + lz
        ax, ay = _rotate(-side * .205, end * .12, yaw)
        return eye, (eye[0]+ax, eye[1]+ay, eye[2]-1.), (*_rotate(1., 0., yaw), 0.), 128.
