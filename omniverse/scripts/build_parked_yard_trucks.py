"""Fill the waterfront AIV parking bays with the existing yard truck asset."""
from pathlib import Path
from pxr import Gf, Sdf, Usd, UsdGeom
from waiting_bay_layout import (
    BAY_MARKING_WIDTH_M, BAY_MARKING_Z_M, BAY_ROW_FIRST_CENTERS_Y,
    BAY_WIDTH_M, BAY_X_RANGE, BAYS_PER_ROW, bay_center_y,
)

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / 'omniverse/scenes/parked_yard_trucks.usda'
ASSET = '../assets/resource/truck/RTG_Model_Lane_Truck.usdc'
MODEL = ROOT / 'omniverse/assets/resource/truck/RTG_Model_Lane_Truck.usdc'
TRUCK_SCALE = Gf.Vec3f(1, 1.22, 1)
LEGACY_BAYS_PER_ROW = 10


def add_roof_number(stage, truck, label_index, number):
    """Put the AIV identifier on the cab roof using the truck's local frame."""
    label = UsdGeom.Xform.Define(stage, f'/World/ParkedTruckNumbers/Truck{label_index:02d}')
    label.AddTranslateOp().Set(truck.GetPrim().GetAttribute('xformOp:translate').Get())
    label.AddRotateZOp().Set(-90)
    label.AddScaleOp().Set(TRUCK_SCALE)
    label.GetPrim().CreateAttribute('vehicle:number', Sdf.ValueTypeNames.String).Set(f'AIV {number}')
    add_aiv_label(
        stage, label.GetPath().AppendChild('Digits'), number, (.012, .018, .025),
        max_height=.44, max_width=.90,
        to_position=lambda x, y: Gf.Vec3f(-x, -2.6575 - y, 1.066),
    )


def fleet_number_strokes(number):
    segments = {
        'a': (0, 0, .24, .045), 'g': (0, .22, .24, .265),
        'd': (0, .44, .24, .485), 'f': (0, 0, .045, .265),
        'b': (.195, 0, .24, .265), 'e': (0, .22, .045, .485),
        'c': (.195, .22, .24, .485),
    }
    patterns = dict(zip('0123456789E', ('abcdef', 'bc', 'abged', 'abgcd', 'fgbc', 'afgcd',
                                       'afgecd', 'abc', 'abcdefg', 'abfgcd', 'afged')))
    width = .24+(len(number)-1)*.33
    strokes = []
    for index, digit in enumerate(number):
        for segment in patterns[digit]:
            x1, y1, x2, y2 = segments[segment]
            offset = index*.33
            strokes.append((x1+offset, y1, x2+offset, y2))
    return width, .485, strokes


def add_roof_digits(stage, path, number):
    """Draw the fleet number in the truck asset's local cab-roof coordinates."""
    width, _, strokes = fleet_number_strokes(number)
    scale = min(1., .9/width)
    points = []
    for x1, y1, x2, y2 in strokes:
        # Glyph coordinates run downward; USD roof coordinates run upward.
        for x, y in ((x1,y2),(x2,y2),(x2,y1),(x1,y1)):
            points.append(Gf.Vec3f((x-width/2)*scale, -2.415-y, 1.066))
    mesh = UsdGeom.Mesh.Define(stage, path)
    mesh.GetPrim().CreateAttribute('vehicle:number', Sdf.ValueTypeNames.String).Set(number)
    mesh.CreatePointsAttr(points)
    mesh.CreateFaceVertexCountsAttr([4]*(len(points)//4))
    mesh.CreateFaceVertexIndicesAttr(list(range(len(points))))
    mesh.CreateSubdivisionSchemeAttr('none')
    mesh.CreateDoubleSidedAttr(True)
    mesh.CreateDisplayColorAttr([Gf.Vec3f(.012,.018,.025)])


def label_quad(x1, y1, x2, y2):
    return ((x1, y2), (x2, y2), (x2, y1), (x1, y1))


def aiv_label_quads(number):
    """Draw AIV as block letters followed by the established fleet digits."""
    height = .485
    letters = (
        (((0, height), (.071, height), (.155, 0), (.095, 0)),
         ((.17, height), (.24, height), (.145, 0), (.085, 0)),
         label_quad(.052, .282, .188, .335)),
        (label_quad(.011, 0, .229, .053), label_quad(.09, .053, .15, .432),
         label_quad(.011, .432, .229, height)),
        (((0, 0), (.068, 0), (.153, height), (.092, height)),
         ((.172, 0), (.24, 0), (.148, height), (.087, height))),
    )
    quads = [tuple((x + .31 * index, y) for x, y in quad)
             for index, letter in enumerate(letters) for quad in letter]
    digit_offset = 1.05
    digit_width, _, strokes = fleet_number_strokes(str(number))
    quads.extend(label_quad(x1 + digit_offset, y1, x2 + digit_offset, y2)
                 for x1, y1, x2, y2 in strokes)
    return digit_offset + digit_width, height, quads


def add_aiv_label(stage, path, number, color, *, max_height, max_width, to_position):
    width, height, quads = aiv_label_quads(number)
    scale = min(max_width / width, max_height / height)
    points = [to_position((x - width / 2) * scale, (height / 2 - y) * scale)
              for quad in quads for x, y in quad]
    mesh = UsdGeom.Mesh.Define(stage, path)
    mesh.GetPrim().CreateAttribute('vehicle:number', Sdf.ValueTypeNames.String).Set(f'AIV {number}')
    mesh.CreatePointsAttr(points)
    mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(points))
    mesh.CreateFaceVertexCountsAttr([4] * len(quads))
    mesh.CreateFaceVertexIndicesAttr(list(range(len(points))))
    mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
    mesh.CreateDoubleSidedAttr(True)
    mesh.CreateDisplayColorAttr([Gf.Vec3f(*color)])


def label_index_for_bay(row, index):
    # The truck driver and IECS use the first twenty label paths.
    if index < LEGACY_BAYS_PER_ROW:
        return row * LEGACY_BAYS_PER_ROW + index + 1
    extra_per_row = BAYS_PER_ROW - LEGACY_BAYS_PER_ROW
    return len(BAY_ROW_FIRST_CENTERS_Y) * LEGACY_BAYS_PER_ROW + row * extra_per_row + (
        index - LEGACY_BAYS_PER_ROW
    ) + 1


def build():
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    world = UsdGeom.Xform.Define(stage, '/World')
    stage.SetDefaultPrim(world.GetPrim())
    root = UsdGeom.Xform.Define(stage, '/World/ParkedYardTrucks').GetPrim()
    count = len(BAY_ROW_FIRST_CENTERS_Y) * BAYS_PER_ROW
    root.CreateAttribute('parking:vehicleCount', Sdf.ValueTypeNames.Int).Set(count)
    root.CreateAttribute('parking:role', Sdf.ValueTypeNames.String).Set(
        'AIVs based on the empty yard truck model; cab faces collector road')
    asset_stage = Usd.Stage.Open(str(MODEL))
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default','render']).ComputeWorldBound(
        asset_stage.GetDefaultPrim()).ComputeAlignedRange()
    center_y = bounds.GetMidpoint()[1]
    ground_labels = UsdGeom.Xform.Define(stage, '/World/AIVParkingLabels')
    for row in range(len(BAY_ROW_FIRST_CENTERS_Y)):
        for index in range(BAYS_PER_ROW):
            y = bay_center_y(row, index)
            number = row * BAYS_PER_ROW + index + 1
            truck = UsdGeom.Xform.Define(stage, f'/World/ParkedYardTrucks/Group{row+1}_Bay{index+1:02d}')
            prim = truck.GetPrim()
            prim.GetReferences().AddReference(str(MODEL), '/root')
            prim.SetDisplayName(f'AIV {number}')
            prim.CreateAttribute('vehicle:aivId', Sdf.ValueTypeNames.String).Set(f'AIV {number}')
            # Referenced asset includes a studio light; parking adds geometry only.
            stage.OverridePrim(str(truck.GetPath())+'/env_light').SetActive(False)
            truck.AddTranslateOp().Set(Gf.Vec3d(sum(BAY_X_RANGE) / 2 - center_y * TRUCK_SCALE[1],
                                               y, 0.085 - bounds.GetMin()[2]))
            truck.AddRotateZOp().Set(-90)
            truck.AddScaleOp().Set(TRUCK_SCALE)
            prim.SetInstanceable(True)
            add_roof_number(stage, truck, label_index_for_bay(row, index), number)
            add_aiv_label(
                stage, ground_labels.GetPath().AppendChild(f'AIV_{number:02d}'), number,
                (.9, .91, .86), max_height=1., max_width=3.25,
                to_position=lambda u, v: Gf.Vec3f(BAY_X_RANGE[1] - 1.2 - v, y + u, BAY_MARKING_Z_M),
            )
    # Bounds must stay inside the painted rectangles without crossing neighbours.
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default','render'])
    for truck in root.GetChildren():
        box = cache.ComputeWorldBound(truck).ComputeAlignedRange()
        assert not box.IsEmpty(), truck.GetPath()
        pos = truck.GetAttribute('xformOp:translate').Get()
        line = BAY_MARKING_WIDTH_M
        clear_half_width = BAY_WIDTH_M / 2 - line
        assert box.GetMin()[0] > BAY_X_RANGE[0] + line and box.GetMax()[0] < BAY_X_RANGE[1] - line, box
        assert box.GetMin()[1] > pos[1] - clear_half_width and box.GetMax()[1] < pos[1] + clear_half_width, box
    # Store portable paths only after validating the resolved geometry.
    layer = Sdf.Layer.CreateAnonymous()
    layer.TransferContent(stage.GetRootLayer())
    with Sdf.ChangeBlock():
        for truck in root.GetChildren():
            spec = layer.GetPrimAtPath(truck.GetPath())
            spec.referenceList.prependedItems = [Sdf.Reference(ASSET, '/root')]
    assert layer.Export(str(OUTPUT))
    print(f'Wrote {OUTPUT}; {count} AIVs; all vehicle bounds inside bays')


if __name__ == '__main__':
    build()
