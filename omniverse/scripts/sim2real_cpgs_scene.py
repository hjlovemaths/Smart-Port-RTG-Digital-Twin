"""Private STS_08 truck transfer lanes for the overhead CPGS camera."""

import sys

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

from sim2real_airs_scene import ASSETS, _paint
from sim2real_aiss_lane import _block
from sim2real_cpgs_camera import (CAB_HEIGHT, CAB_Y, CAB_Z, DECK_Z, HALF_PITCH, LANE_X,
                                   MARK_X, MARK_Y, MARK_Z, SLOT_Y)
from sim2real_cpgs_signs import Signs, open_windows
from sim2real_stage_motion import BASE, ROOT, SCENES
from waigaoqiao_pavement_font import lettering

_PANEL = str(SCENES.parent / 'extensions' / 'smartport.agent_panel')
if _PANEL not in sys.path:
    sys.path.append(_PANEL)
from smartport.agent_panel import imported_sts


def _pavement(stage):
    # Use the tiled aggregate and slab maps from Waisi, with UVs aligned to the rails.
    slab = UsdGeom.Mesh.Define(stage, '/World/Concrete')
    corners = [(-115., -260., 0.), (175., -260., 0.), (175., 260., 0.), (-115., 260., 0.)]
    slab.CreatePointsAttr(corners)
    slab.CreateFaceVertexCountsAttr([4])
    slab.CreateFaceVertexIndicesAttr([0, 1, 2, 3])
    slab.CreateSubdivisionSchemeAttr('none')
    uv = UsdGeom.PrimvarsAPI(slab).CreatePrimvar('st', Sdf.ValueTypeNames.TexCoord2fArray,
                                                UsdGeom.Tokens.vertex)
    uv.Set([(y / 24., -x / 9.) for x, y, _ in corners])
    surface = UsdShade.Material.Define(stage, '/World/Surface')
    surface.GetPrim().GetReferences().AddReference(
        (SCENES / 'waisi_yard_wear.usdc').as_posix(), '/World/_materials/WaisiSlabs')
    UsdShade.MaterialBindingAPI.Apply(slab.GetPrim()).Bind(surface)

    # Crane running rails, recessed channels and the continuous lane edge stripes.
    yellow = (.97, .59, .045)
    for name, side in (('Sea', -1), ('Land', 1)):
        path = '/World/' + name
        x = side * 14.325
        _block(stage, path + 'Channel', (x, 0, .01), (.52, 520., .02), (.065, .072, .08))
        _block(stage, path + 'Rail', (x, 0, .06), (.134, 520., .08), (.39, .39, .36))
        for edge, offset in (('In', 1.54), ('Out', 12.04)):
            _block(stage, path + edge, (side * offset, 0, .005), (.12, 520., .01), yellow)

    white, stops = [], []
    for lane, x in {**LANE_X, 3: -3.29, 4: 3.29}.items():
        white.extend([(x - v, -11. + u, .012) for u, v in quad]
                     for quad in lettering(str(lane), 1.34))
        # Pavement direction arrows, and paired survey ticks on work lanes only.
        for quad in (((-.11, -1.2), (.11, -1.2), (.11, .75), (-.11, .75)),
                     ((-.59, .15), (-.59, -.18), (0, .69), (0, 1.1)),
                     ((.59, -.18), (.59, .15), (0, 1.1), (0, .69))):
            white.append([(x + dx, 10.5 + dy, .012) for dx, dy in quad])
        if lane in LANE_X:
            for side in (-1, 1):
                stops.append([(x + side * dx, dy, .012)
                              for dx, dy in ((1.29, -.09), (1.62, -.09), (1.62, .09), (1.29, .09))])
    _paint(stage, '/World/LaneStencils', white, (.76, .76, .71))
    _paint(stage, '/World/LandingTicks', stops, yellow)


def _quay(stage):
    # Survey coordinates of the crane centre are (along -79, across 754.175).
    # Bring both references into one local metric frame without loading the rest of the port.
    waisi = (SCENES / 'waisi.usda').as_posix()
    local = Gf.Matrix4d(1.).SetRotate(Gf.Rotation(Gf.Vec3d(0, 0, 1), 118.3983))
    local.SetTranslateOnly(Gf.Vec3d(754.175, 79., 0.))
    crane = UsdGeom.Xform.Define(stage, imported_sts.CRANE_PATH)
    crane.GetPrim().GetReferences().AddReference(waisi, imported_sts.CRANE_PATH)
    transform = crane.GetLocalTransformation() * local
    crane.MakeMatrixXform().Set(transform)
    lines = UsdGeom.Xform.Define(stage, '/World/Markings')
    lines.GetPrim().GetReferences().AddReference(waisi, '/World/QuayLaneMarkings')
    local.SetTranslateOnly(Gf.Vec3d(754.175, 79., -.058))
    lines.MakeMatrixXform().Set(local)
    _pavement(stage)
    stage.DefinePrim('/World/Daylight').GetReferences().AddReference(BASE.as_posix(), '/World/YardLighting')


def _tractor(stage, deck):
    truck = UsdGeom.Xform.Define(stage, deck + '/Truck').GetPrim()
    truck.GetReferences().AddReference(BASE.as_posix(), ROOT + '/Truck')
    # Keep the authored scale and heading, centre the 40 ft trailer on the deck frame.
    truck.GetAttribute('xformOp:translate').Set(Gf.Vec3d(0, 1.531, 0))
    truck.GetChild('DeckLocks').SetActive(False)
    truck.GetChild('VehicleNumber').SetActive(False)
    beacon = truck.GetChild('Cyan').GetChild('Surface')
    for name in ('diffuseColor', 'emissiveColor'):
        beacon.GetAttribute('inputs:' + name).Set(Gf.Vec3f(1., .31, .01))

    _block(stage, deck + '/Plate', (0, CAB_Y, CAB_Z - .009), (1.84, .56, .01), (.95, .94, .87))
    labels = {}
    for number in ('Y100', 'XK100'):
        path = deck + '/' + number
        # Left-to-right across the cab, with glyph tops pointing forward.
        faces = [[(u, CAB_Y + v, CAB_Z) for u, v in quad] for quad in lettering(number, CAB_HEIGHT)]
        _paint(stage, path, faces, (.004, .006, .009))
        labels[number] = UsdGeom.Imageable.Get(stage, path).GetVisibilityAttr()
    return labels


def _lock_bar(stage, path):
    """Two twist locks on one moving crossmember."""
    bar = UsdGeom.Xform.Define(stage, path)
    pair = UsdGeom.Xform.Define(stage, path + '/Locks')
    pair.GetPrim().GetReferences().AddReference(
        (SCENES / 'waisi_vehicle_fittings.usdc').as_posix(), '/DeckLockAssets/Pair')
    pair.AddTranslateOp().Set(Gf.Vec3d(0, 0, DECK_Z))
    _block(stage, path + '/Beam', (0, 0, 1.217), (2.39, .32, .158), (.15, .095, .069))
    return bar.AddTranslateOp()


def _load(stage, feet):
    # Slot is the work order's load centre. Only the chassis moves relative
    # to it when changing between the front and rear 20 ft positions.
    path = f'/World/Slot/Load{feet}'
    load = UsdGeom.Xform.Define(stage, path)
    body = UsdGeom.Xform.Define(stage, path + '/Container')
    body.GetPrim().GetReferences().AddReference((ASSETS / f'dry_{feet}ft.usdc').as_posix())
    body.AddTranslateOp().Set(Gf.Vec3d(0, 0, DECK_Z))
    pitch = MARK_Y['40' if feet == 40 else 'front']
    for end, y, colour in (('Front', pitch, (.001, .97, 1.)), ('Rear', -pitch, (1., .001, .92))):
        for side, x in (('Left', -MARK_X), ('Right', MARK_X)):
            _block(stage, path + '/' + end + side, (x, y, MARK_Z - .009),
                   (.24, .34, .018), colour, reflector=True)
    return load.CreateVisibilityAttr()


class QuayScene:
    """A private session. Motion is about the load centre selected by the work order."""

    def __init__(self):
        stage = self.stage = Usd.Stage.CreateInMemory('cpgs.usda')
        UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
        UsdGeom.SetStageMetersPerUnit(stage, 1.)
        stage.SetDefaultPrim(UsdGeom.Xform.Define(stage, '/World').GetPrim())
        _quay(stage)
        stage.SetEditTarget(stage.GetSessionLayer())
        self.crane = imported_sts.Controller(stage)
        self.signs = Signs(stage, self.crane.root)
        slot = UsdGeom.Xform.Define(stage, '/World/Slot')
        self.position = slot.AddTranslateOp()
        self.heading = slot.AddRotateZOp()
        deck = '/World/Slot/Deck'
        self.offset = UsdGeom.Xform.Define(stage, deck).AddTranslateOp()
        self.labels = _tractor(stage, deck)
        open_windows(stage, deck)
        self.front = _lock_bar(stage, '/World/Slot/Front')
        self.rear = _lock_bar(stage, '/World/Slot/Rear')
        self.loads = {feet: _load(stage, feet) for feet in (20, 40)}
        self.select(1, 'Y100', '40')

    def select(self, lane, truck, slot):
        if truck not in self.labels:
            raise ValueError(f'Unknown CPGS truck: {truck}')
        self.lane_x = LANE_X[lane]
        # Park the complete CAD trolley over the landing ticks. Keep the
        # spreader at its raised home position, above the survey camera.
        feet = 40 if slot == '40' else 20
        self.crane.set_spreader_size(feet)
        target = Gf.Vec3d(self.lane_x, 0., self.crane.hoist_home)
        self.crane.command(**self.crane.cargo_pose(target))
        duration = max(abs(value - self.crane.state[axis]) / imported_sts.SPEEDS_M_PER_S[axis]
                       for axis, value in self.crane.targets.items())
        self.crane.tick(duration + .001)
        self.offset.Set(Gf.Vec3d(0, -SLOT_Y[slot], 0))
        self.front.Set(Gf.Vec3d(0, HALF_PITCH[slot], 0))
        self.rear.Set(Gf.Vec3d(0, -HALF_PITCH[slot], 0))
        for length, visibility in self.loads.items():
            visibility.Set('inherited' if length == feet else 'invisible')
        for number, visibility in self.labels.items():
            visibility.Set(UsdGeom.Tokens.inherited if number == truck else UsdGeom.Tokens.invisible)
        self.move(0., 0., 0.)

    def move(self, longitudinal, lateral, yaw):
        self.position.Set(Gf.Vec3d(self.lane_x + lateral, longitudinal, 0))
        self.heading.Set(yaw)

    def lane_lens(self):
        """Use the inbound-facing camera on STS_08's existing crossbeam.

        CAD lane numbering and the workbench run in opposite directions.
        Match each installed camera by its position in the local quay frame.
        """
        if not hasattr(self, '_lenses'):
            self._lenses = []
            bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render'])
            for station in Usd.PrimRange(self.crane.root):
                name = station.GetDisplayName()
                if '联系梁' not in name or '车道' not in name or not name.endswith('-2'):
                    continue
                camera = next((p for p in Usd.PrimRange(station)
                               if p.GetDisplayName().startswith('DS-2CD')), None)
                if camera is None:
                    continue
                center = bounds.ComputeWorldBound(camera).ComputeAlignedRange().GetMidpoint()
                axis = UsdGeom.Xformable(camera).ComputeLocalToWorldTransform(0.).GetRow3(2).GetNormalized()
                if center[1] > 0 and axis[1] < 0 and axis[2] < 0:
                    self._lenses.append((center + axis * .092, axis))
        return min(self._lenses, key=lambda p: abs(p[0][0] - self.lane_x))
