"""Build the shared truck and AIV deck fittings. All dimensions below are in metres."""

from math import cos, pi, sin, tau

from pxr import Gf, Sdf, Usd, UsdGeom

from build_waigaoqiao_parking import PARKING_PATH
from build_waisi_quay_detail import BASE, SCENES, Parts, create_looks
from truck_deck_layout import RAISED, ROWS, SHORT_SLOT_OFFSET
from waigaoqiao_survey_spreader import LOCK_WIDTH
from waigaoqiao_iecs_routes import PARKING_DECK_OFFSET


OUTPUT = SCENES / 'waisi_vehicle_fittings.usdc'
DRIVER = '/World/ParkedYardTrucks/Group1_Bay01'
PAIR = '/DeckLockAssets/Pair'
STOWED = '/DeckLockAssets/StowedPair'
LOOKS = {
    'Socket': ('383D42', .49, .46),
    'Seat': ('E59B14', .42, .23),
    'Head': ('FFB80E', .36, .28),
    'Wear': ('C7A361', .34, .57),
    'Bore': ('29251E', .62, .26),
    'Fastener': ('9EA5A8', .32, .74),
}


def _head(parts, x, raised):
    # The shoulder stays below the contact plane. The 48 x 92 mm rounded
    # head fits the 63.5 x 124 mm slot with its long axis along the box.
    parts.box('Socket', (x, 0, -.047), (.186, .203, .076), .018)
    parts.box('Seat', (x, 0, -.011), (.18, .198, .020), .014)
    for dx in (-.065, .065):
        for dy in (-.072, .072):
            parts.turned('Fastener', (x+dx, dy, 0), [(-.003, .010), (0., .010)], 6)
    if not raised:
        # Flush cassette, visible even in the default 40 ft configuration.
        # Everything, including the bolts, is at or below the contact plane.
        parts.box('Bore', (x, 0, -.001), (.087, .143, .001), .028)
        parts.box('Head', (x, 0, -.0005), (.048, .092, .001), .017)
        return
    # Loft the neck around a transverse bore. The two annular end faces
    # and the wall of the hole remain open even in close rear views.
    n = 24
    outer, inner = [], []
    for i in range(n):
        theta = i * tau/n
        u, v = cos(theta), sin(theta)
        outer.append((x + .019*u/max(abs(u),abs(v)), .023 + .023*v/max(abs(u),abs(v))))
        inner.append((x + .0065*u, .023 + .0065*v))
    for ring, inner_wall in ((outer, False), (inner, True)):
        vertices, faces = parts.batches['Bore' if inner_wall else 'Seat']
        start = len(vertices)
        vertices.extend((u, y, v) for y in (-.026, .026) for u, v in ring)
        for i in range(n):
            a, b = start+i, start+(i+1)%n
            quad = [a, a+n, b+n, b]
            faces.append(quad[::-1] if inner_wall else quad)
    for side in (-1, 1):
        vertices, faces = parts.batches['Seat']
        start = len(vertices)
        vertices.extend((u, side*.026, v) for ring in (outer, inner) for u, v in ring)
        for i in range(n):
            a, b = start+i, start+(i+1)%n
            quad = [a, b, b+n, a+n]
            faces.append(quad if side < 0 else quad[::-1])

    def ring(z, width, length):
        r = width / 2
        return [(x+r*cos(t), sign*(length/2-r)+r*sin(t), z)
                for sign, offset in ((1, 0.), (-1, pi))
                for t in (offset+j*pi/10 for j in range(11))]

    parts.loft('Head', [ring(*dims) for dims in (
        (.044, .040, .080), (.048, .048, .092), (.062, .048, .092),
        (.077, .037, .072), (.088, .020, .044), (.090, .012, .030))])
    parts.loft('Wear', [ring(.090, .012, .030), ring(.091, .010, .028)])


def _prototype(stage, path, raised):
    pair = UsdGeom.Xform.Define(stage, path).GetPrim()
    pair.CreateAttribute('vehicle:pinPitchM', Sdf.ValueTypeNames.Double).Set(LOCK_WIDTH)
    pair.CreateAttribute('vehicle:raised', Sdf.ValueTypeNames.Bool).Set(raised)
    parts = Parts()
    for side in (-1, 1):
        _head(parts, side * LOCK_WIDTH/2, raised)
        # Support the outboard socket from the side rail, including the
        # AIV's recessed central slot. Leave the vehicle stencils clear.
        parts.box('Socket', (side*1.083, 0., -.164), (.232, .166, .25), .018)
    create_looks(stage, path, LOOKS)
    parts.emit(stage, path + '/Hardware', path, LOOKS, instance_colors=True)


def _mount(stage, path, frame, center_y, z, *, trailer=True):
    # Inverse of the pre-existing body transform, including the AIV's Y-up
    # axes and the driver's nonuniform CAD scale. Never move the road datum.
    model = stage.OverridePrim(path)
    model.CreateAttribute('vehicle:deckHeightM', Sdf.ValueTypeNames.Double).Set(z)
    model.CreateAttribute('vehicle:shortSlotOffsetM', Sdf.ValueTypeNames.Double).Set(SHORT_SLOT_OFFSET)
    root = UsdGeom.Xform.Define(stage, path + '/DeckLocks')
    datum = Gf.Matrix4d().SetTranslate(Gf.Vec3d(0., center_y, z))
    root.AddTransformOp().Set(datum * frame.GetInverse())
    variants = model.GetVariantSets().AddVariantSet('deckLocks')
    for name, active in RAISED.items():
        if not trailer and len(active) > 2:
            continue
        variants.AddVariant(name)
        variants.SetVariantSelection(name)
        with variants.GetVariantEditContext():
            names = ('Front', 'Rear') if len(active) == 2 else ('Front', 'FrontInner', 'RearInner', 'Rear')
            raised = dict(zip(active, names))
            for index, y in enumerate(ROWS):
                if index not in raised and not trailer:
                    continue
                child = raised.get(index, f'Stowed/Row{index+1}')
                part = UsdGeom.Xform.Define(stage, root.GetPath().AppendPath(child))
                part.GetPrim().GetReferences().AddInternalReference(PAIR if index in raised else STOWED)
                part.AddTranslateOp().Set(Gf.Vec3d(0., y, 0.))
    variants.SetVariantSelection('ISO40')


def build():
    mask = Usd.StagePopulationMask([PARKING_PATH + '/TruckFleet/T001',
                                    PARKING_PATH + '/AGVFleet/AGV001', DRIVER])
    source = Usd.Stage.OpenMasked(str(BASE), mask)
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageMetersPerUnit(stage, 1.)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    stage.CreateClassPrim('/DeckLockAssets')
    _prototype(stage, PAIR, True)
    _prototype(stage, STOWED, False)
    # Defining the lock meshes must not turn the source library into scene geometry.
    stage.CreateClassPrim('/ParkingVehicleAssets')

    def body(suffix):
        return UsdGeom.Xformable(source.GetPrimAtPath(PARKING_PATH + suffix + '/Body')).GetLocalTransformation()

    _mount(stage, '/ParkingVehicleAssets/Truck', body('/TruckFleet/T001'), PARKING_DECK_OFFSET, 1.3785)
    # Highest corners of the original model are at 2.055 m, well above
    # the painted centre panel. Seat the plate on those four raised pads.
    _mount(stage, '/ParkingVehicleAssets/AGV', body('/AGVFleet/AGV001'), 0., 2.076, trailer=False)
    scale = source.GetPrimAtPath(DRIVER).GetAttribute('xformOp:scale').Get()
    _mount(stage, DRIVER, Gf.Matrix4d().SetScale(Gf.Vec3d(scale)), 0., .68*scale[2])
    if not stage.GetRootLayer().Export(str(OUTPUT)):
        raise OSError(OUTPUT)


if __name__ == '__main__':
    build()
