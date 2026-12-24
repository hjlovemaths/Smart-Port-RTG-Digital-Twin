"""Offline Waisi USD checks. Run with Kit Python, no live broker or renderer."""
import math
from pathlib import Path
import sys

from pxr import Gf, Usd, UsdGeom, UsdShade

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'omniverse/scripts'))
from port_mqtt_stacks import HEIGHT, LOADS, LONG, SHORT, YardStacks
from waisi_wear import configure_wear


def row(bay, lane, level, size=40, iso='G1'):
    return dict(bay=f'{bay:02}', row=str(lane), level=str(level), containerSize=str(size),
                isoCd=iso, id=f'{bay}_{lane}_{level}')


def check_lift_appearance(stage):
    configure_wear(stage)
    original = stage.GetSessionLayer().ExportToString()
    stacks = YardStacks(stage)
    time = Usd.TimeCode.Default()

    def instance(inst):
        index, = inst.GetProtoIndicesAttr().Get()
        mesh = stage.GetPrimAtPath(inst.GetPrototypesRel().GetTargets()[index])
        local, = inst.ComputeInstanceTransformsAtTime(time, time)
        return mesh, local * UsdGeom.XformCache().GetLocalToWorldTransform(inst.GetPrim())

    for block, turn, size, iso in [('2C', 0., 40, '45G1'), ('2B', 180., 20, '22G1'),
                                   ('19', 180., 45, 'L5G1')]:
        yard = stacks.yards[block]
        data = [row(17 if size == 20 else 18, 6, 1, size, iso)]
        stacks.sync(block, data)
        source, before = instance(yard.inst)
        box, = yard.boxes.values()
        assert stacks.take(box)
        stacks.carry(box, box.x, box.y, box.yaw + turn, box.bottom)
        load = stacks.held[box][0].GetAttr().GetPrim()
        assert load.IsA(UsdGeom.PointInstancer)
        body, after = instance(UsdGeom.PointInstancer(load))
        assert Gf.IsClose(before, after, 1e-4)
        for attr in ('points', 'faceVertexIndices', 'primvars:displayColor', 'primvars:st'):
            assert source.GetAttribute(attr).Get() == body.GetAttribute(attr).Get()
        for name in ('PaintedRoof', 'AgedSides'):
            for mesh in (source, body):
                subset = mesh.GetChild(name)
                mat = UsdShade.MaterialBindingAPI(subset).ComputeBoundMaterial()[0]
                assert mat and mat.GetPath().GetParentPath() == subset.GetPath()
        stacks.sync(block, data)
        assert list(yard.inst.GetInvisibleIdsAttr().Get()) == [box.slot]
        stacks.carry(box, box.x, box.y, box.yaw + turn, box.bottom+5.)
        same, lifted = instance(UsdGeom.PointInstancer(load))
        assert same == body
        assert Gf.IsClose(lifted, before * Gf.Matrix4d(1).SetTranslate(Gf.Vec3d(0, 0, 5)), 1e-4)
        stacks.restore(box)
        assert not load and not yard.inst.GetInvisibleIdsAttr().Get()
    stacks.close()
    assert stage.GetSessionLayer().ExportToString() == original
    print('Verified stock and lifted 20/40HC/45 boxes share geometry, orientation, paint and weathering')


def check_early_removal(stage):
    stacks = YardStacks(stage)
    rows = [row(18, 6, level) for level in (1, 2)]
    yard = stacks.yards['2C']
    stacks.sync('2C', rows)
    lower, upper = yard.boxes.values()
    assert not stacks.take_recent(upper)
    stacks.sync('2C', rows[:1])
    assert stacks.take_recent(upper) and not stacks.take_recent(upper)
    stacks.carry(upper, upper.x, upper.y, upper.yaw, 10.)
    assert stacks.nearest(upper.x, upper.y, upper.yaw).id == lower.id
    stacks.sync('2C', rows)
    assert list(yard.inst.GetInvisibleIdsAttr().Get()) == [upper.slot]
    stacks.restore(upper)
    assert not yard.inst.GetInvisibleIdsAttr().Get()
    lower, upper = yard.boxes.values()
    stacks.sync('2C', [])
    assert not stacks.take_recent(lower)
    stacks.sync('2C', [])
    assert not stacks.take_recent(upper)
    stacks.sync('2C', rows)
    upper = yard.boxes[1862]
    stacks.sync('2C', [rows[0], dict(rows[1], row='5')])
    assert not stacks.take_recent(upper)
    stacks.close()
    print('Verified early stock removal, single claim, refresh, expiry and relocated IDs')


def check():
    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    original = stage.GetSessionLayer().ExportToString()
    plates = '/World/ContainerMarkings/Yard_24'
    assert stage.GetPrimAtPath(plates).IsActive()
    stacks = YardStacks(stage)
    assert not stage.GetPrimAtPath(plates).IsActive()
    assert stage.GetPrimAtPath(plates + '_Corners').IsActive()
    yard = stacks.yards['24']
    inst = yard.inst
    other = stacks.yards['3C'].inst
    untouched = other.GetPositionsAttr().Get()
    parked = inst.GetPositionsAttr().Get()
    demo = next(iter(yard.boxes.values()))
    assert stacks.roof(demo.x, demo.y, demo.yaw)[0] > 0
    assert not stacks.nearest(demo.x, demo.y, demo.yaw).real
    assert stacks.sync('XX', []) is None
    assert stacks.sync('24', [row(999, 0, 1)]) is None
    assert inst.GetPositionsAttr().Get() == parked

    rows = [row(2, 1, 1), row(2, 1, 2, iso='45G1'), row(6, 1, 1), row(9, 6, 1, 20)]
    assert stacks.sync('24', rows) == len(rows)
    assert other.GetPositionsAttr().Get() == untouched
    assert list(inst.GetIdsAttr().Get()) == [211, 212, 611, 961]
    x, y, floor = yard.at(2, 1)
    yaw = yard.yaw
    top, box = stacks.roof(x, y, yaw)
    assert box.slot == 212 and box.length == LONG and box.real
    assert math.isclose(top, floor+HEIGHT+2.896)
    assert stacks.nearest(x, y, yaw+180) is box
    assert stacks.nearest(x, y, yaw, SHORT) is None
    assert not stacks.take(yard.boxes[211])
    assert stacks.nearest(*yard.at(9, 6)[:2], yaw).length == SHORT
    assert stacks.roof(*yard.at(4, 1)[:2], yaw)[0] == top
    assert stacks.roof(*yard.at(2, 2)[:2], yaw) == (0., None)
    assert stacks.take(box) and not stacks.take(box)
    assert list(inst.GetInvisibleIdsAttr().Get()) == [212]
    assert math.isclose(stacks.roof(x, y, yaw)[0], floor+HEIGHT)
    stacks.carry(box, x, y, yaw, 11.)
    stacks.carry(box, x+2, y-1, yaw, 12.)
    load = stage.GetPrimAtPath(LOADS+'/Load_1')
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render'])
    lifted = bounds.ComputeWorldBound(load).ComputeAlignedRange()
    assert abs(lifted.GetMin()[2]-12.) < 1e-4
    assert abs(lifted.GetMax()[2]-12.-2.896) < 1e-4
    assert abs(lifted.GetMidpoint()[0]-x-2) < .001
    stacks.sync('24', rows)
    assert list(inst.GetInvisibleIdsAttr().Get()) == [212]
    tx, ty, _ = yard.at(6, 1)
    assert stacks.place(box, tx, ty, yaw, floor+HEIGHT)
    assert not load
    assert stacks.nearest(tx, ty, yaw).id == box.id
    assert math.isclose(stacks.roof(x, y, yaw)[0], floor+HEIGHT)

    # Stale inventory must not duplicate an in-flight box without an ID.
    stacks.sync('24', [dict(r, id='') for r in rows])
    box = stacks.nearest(x, y, yaw)
    assert stacks.take(box)
    stacks.sync('24', rows)
    assert list(inst.GetInvisibleIdsAttr().Get()) == [212]
    stacks.restore(box)
    assert not inst.GetInvisibleIdsAttr().Get()
    assert math.isclose(stacks.roof(x, y, yaw)[0], top)
    # The measured row 6 trolley stop is closest to the truck lane.
    for block in ('1C', '2B', '3C', '24'):
        assert stacks.sync(block, [row(2, 1, 1), row(6, 6, 1)]) == 2
        live = stacks.yards[block]
        lane = stage.GetPrimAtPath('/World/PortMapData/Yard_'+block).GetAttribute('iecs:truckLaneCenter').Get()
        local = live.inverse.Transform(lane)
        assert abs(live.lanes[6]-local[0]) < abs(live.lanes[1]-local[0])
        assert stacks.nearest(*live.at(6, 6)[:2], live.yaw).slot == 661
    assert stacks.sync('24', []) == 0
    assert not stage.GetPrimAtPath(plates).IsActive()
    assert not inst.GetPositionsAttr().Get()
    assert stacks.roof(x, y, yaw) == (0., None)
    fallback = stacks.fallback(SHORT)
    stacks.carry(fallback, 0., 0., 0., 4.)
    assert not stacks.place(fallback, 9000., 9000., yaw, 4.)
    assert not stage.GetPrimAtPath(LOADS).GetChildren()
    stacks.close()
    assert stage.GetPrimAtPath(plates).IsActive()
    assert inst.GetPositionsAttr().Get() == parked
    assert stage.GetSessionLayer().ExportToString() == original
    assert not stage.GetRootLayer().dirty
    print('Verified real/demo yard indices, spreader clearance, lift, refresh, release and session cleanup')
    check_early_removal(stage)
    check_lift_appearance(stage)
    assert not stage.GetRootLayer().dirty


if __name__ == '__main__':
    check()
