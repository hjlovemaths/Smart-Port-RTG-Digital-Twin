"""Offline RTG telemetry checks using the original Waisi CAD and Kit USD libs."""
from pathlib import Path
import sys

from pxr import Gf, Tf, Usd, UsdGeom, UsdShade

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'omniverse/scripts'))
from port_mqtt_rtg_motion import RtgMotion
from port_mqtt_layer import LIBRARY, Layer, device_path
from port_mqtt_waisi import Survey


def mount(stage, survey, name, site):
    _, origin, _, _ = next(g for g in survey.guides['RTG'] if g[0] == site)
    pose = survey.register(dict(kind='rtg', model='RTG', slot=site[5:]+'02',
                                x=origin[0], y=origin[1], yaw=0., good=True))
    assert pose['site'] == site and not pose.get('pin')
    path = '/World/TestRigs/' + name
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        root = UsdGeom.Xform.Define(stage, path)
        root.AddTranslateOp().Set(Gf.Vec3d(pose['x'], pose['y'], .112))
        root.AddRotateZOp().Set(pose['yaw'])
        cad = UsdGeom.Xform.Define(stage, path+'/CAD').GetPrim()
        return RtgMotion(cad, LIBRARY.as_posix(), '/'+pose.get('template', 'RTG'))


def check_tool(rig, visible=True):
    root = rig.cad.GetParent()
    meshes = [p for p in Usd.PrimRange(root, Usd.TraverseInstanceProxies())
              if p.IsA(UsdGeom.Mesh) and (p.GetName() in ('Trolley', 'Ropes')
                  or (p.GetName() == 'Body' and p.GetParent().GetName() == 'Spreader'))]
    active = {rig.tool_path.AppendPath('Trolley/Trolley'), rig.tool_path.AppendPath('Ropes/Ropes'),
              rig.body.GetPath().AppendPath('Spreader/Body')}
    assert active <= {p.GetPath() for p in meshes}
    for p in meshes:
        assert (UsdGeom.Imageable(p).ComputeVisibility() == 'inherited') == (visible and p.GetPath() in active)
    for attr in rig.variants.values():
        assert attr.GetPrim().IsInstance()
        assert (attr.Get() == 'inherited') == (attr.GetPrim() in (rig.body, rig.heads))
    return rig.cad.GetPrototype(), rig.body.GetPrototype()


def head_poses(stage, rig):
    carrier = rig.heads
    assert carrier.IsInstance()
    poses = []
    for n in range(1, 5):
        prim = carrier.GetChild('Spreader').GetChild(f'LockHead_{n}')
        assert UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()[0]
        xform = UsdGeom.XformCache().GetLocalToWorldTransform(prim)
        poses.append((xform.ExtractTranslation(), xform.TransformDir(Gf.Vec3d.XAxis())))
    return poses


def check_gantry(survey):
    direct = dict(kind='rtg', model='RTG', name='H244', slot='3450', good=True,
                  x=354.011, y=21.660, info=dict(positionSource='device_state', mgRunning='0'))
    fallback = dict(direct, y=24.764, info=dict(positionSource='monitor_realMsg'))
    start = survey.register(direct, 0.)
    assert start['site'] == 'Yard_34'
    for t, raw in ((.2, fallback), (.5, direct), (.7, fallback), (3., fallback),
                   (7., fallback), (9., direct), (9.2, dict(direct, y=21.74))):
        p = survey.register(raw, t)
        assert (p['x'],p['y']) == (start['x'],start['y'])
    # Repeated monitor packets must not pull the rig into the previous bay.
    moving = dict(direct, x=355.63, y=20.66, slot='3451',
                  info=dict(positionSource='device_state', mgRunning='1'))
    for i in range(5):
        latest = survey.register(moving, 10.+i*.2)
    assert latest['x'] > start['x']+1.
    assert survey.register(fallback, 11.)['x'] == latest['x']
    assert survey.register(dict(fallback, x=356.), 14.)['x'] != latest['x']
    assert survey.register(fallback, 24.)['gantryAdjustment'] == 0.
    # An independent, stopped crane starts on its reported centre immediately.
    fresh = survey.register(dict(direct, name='H245'), 24.)
    assert fresh['alignedBay'] == 50 and abs(fresh['gantryAdjustment']-.252) < .001
    assert (fresh['x'], fresh['y']) == (start['x'], start['y'])
    assert survey.register(dict(moving, name='H246'), 24.)['gantryAdjustment'] == 0.
    assert direct['y'] == 21.660 and fallback['y'] == 24.764

    # H240: the backup position is four seconds older and three bays behind.
    # Re-reading that snapshot must not walk the gantry back along the rail.
    _, origin, axis, _ = next(g for g in survey.guides['RTG'] if g[0] == 'Yard_2G')
    stations = survey.yards['Yard_2G'][2]

    def fix(bay, stamp, offset=0.):
        station = stations[bay] + offset
        return dict(moving, name='H240', slot=f'2G{bay}', timestamp=stamp,
                    x=origin[0]+axis[0]*station, y=origin[1]+axis[1]*station)

    def along(row, now):
        pose = survey.register(row, now)
        assert pose['site'] == 'Yard_2G'
        return (pose['x']-origin[0])*axis[0] + (pose['y']-origin[1])*axis[1]

    start = along(fix(26, 30000), 33.)
    older = dict(fix(23, 26000), info=dict(positionSource='monitor_realMsg', gantryState=1))
    for tick in range(1, 9):
        assert abs(along(older, 33.+tick*.2)-start) < .001
    forward = along(fix(26, 31800, .4), 34.8)
    assert forward > start+.3
    assert abs(along(older, 35.)-forward) < .001
    # A newer direct observation may legitimately reverse the equipment.
    assert along(fix(26, 32200), 35.2) < forward-.3


def verify():
    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    survey = Survey(stage)
    check_gantry(survey)
    a = mount(stage, survey, 'A', 'Yard_3C')
    b = mount(stage, survey, 'B', 'Yard_2C')
    one = mount(stage, survey, 'One', 'Yard_1C')
    opposite = next(name for name, (lane, half, _, _) in survey.yards.items()
                    if lane > 0 and abs(half-12.075) < .001 and name not in ('Yard_2C','Yard_3C','Yard_4C'))
    mirror = mount(stage, survey, 'Mirror', opposite)
    original = stage.GetSessionLayer().ExportToString()
    for rig, site, reading, row in [(a, 'Yard_3C', 15.13, 4), (b, 'Yard_2C', 3.84, 0),
                                    (one, 'Yard_1C', 9.56, 2), (mirror, opposite, 18.02, 5)]:
        sample = dict(site=site, trolley_m=reading, hoist_m=10.)
        prototypes = check_tool(rig)
        assert rig.update(sample) and rig.cad.IsInstance()
        assert check_tool(rig) == prototypes
        assert not rig.cad.GetChild('Operating').GetChild('Trolley').IsActive()
        tool = stage.GetPrimAtPath(rig.tool_path)
        assert tool.GetChild('Trolley').IsInstance() and rig.body.IsInstance()
        spreader = rig.body.GetChild('Spreader')
        yard = stage.GetPrimAtPath('/World/PortMapData/'+site)
        target = yard.GetAttribute('iecs:stackRowCenters').Get()[row]
        cache = UsdGeom.XformCache()
        point = cache.GetLocalToWorldTransform(spreader).Transform(rig.datum)
        assert abs(point[2] - 10.112) < 1e-5
        transform = cache.GetLocalToWorldTransform(rig.cad).GetInverse()
        assert abs(transform.Transform(point)[0] - transform.Transform(target)[0]) < .001
        for mesh in (spreader.GetChild('Body'), tool.GetChild('Trolley').GetChild('Trolley'),
                     rig.mesh.GetPrim(), rig.cad.GetChild('Operating').GetChild('Structure')):
            subsets = [p for p in mesh.GetFilteredChildren(Usd.TraverseInstanceProxies())
                       if p.IsA(UsdGeom.Subset)]
            assert subsets and all(UsdShade.MaterialBindingAPI(s).ComputeBoundMaterial()[0] for s in subsets)
        # All eight cables keep their upper attachment and move the lower one.
        for node in (tool, tool.GetChild('Spreader'), tool.GetChild('Locks')):
            assert node.GetAttribute('xformOp:translate').Get() is not None
            assert not node.GetAttribute('xformOp:translateX')
            assert not node.GetAttribute('xformOp:translateZ')
        moved = rig.mesh.GetPointsAttr().Get()
        assert len(moved) == len(rig.points) == 96
        normals = rig.mesh.GetNormalsAttr().Get()
        assert len(normals) == 192 and all(abs(n.GetLength()-1.) < 1e-5 for n in normals)
        for before, after in zip(rig.points, moved):
            dz = 10. - rig.datum[2] if before[2] < rig.split else 0.
            assert Gf.IsClose(before + Gf.Vec3f(0., 0., dz), after, 1e-5)
        assert rig.mesh.GetExtentAttr().Get() == UsdGeom.PointBased.ComputeExtent(moved)
        changes = []
        notice = Tf.Notice.Register(Usd.Notice.ObjectsChanged, lambda *args: changes.append(1), stage)
        assert rig.update(dict(sample))
        notice.Revoke()
        assert not changes
        # Turn just the four lock heads through 90 degrees about their pins.
        opened = head_poses(stage, rig)
        original_body = tool.GetChild('Spreader').GetPrototype()
        assert rig.update(dict(sample, locked=True))
        assert tool.GetChild('Spreader').GetPrototype() == original_body
        for (p, axis), (q, turned) in zip(opened, head_poses(stage, rig)):
            assert abs(p[2] - point[2]) < .001 and Gf.IsClose(p, q, 1e-5)
            assert abs(Gf.Dot(axis, turned)) < 1e-5
        assert rig.update(dict(sample, locked=False)) and opened == head_poses(stage, rig)

    assert a.cad.GetPrototype() == b.cad.GetPrototype() != one.cad.GetPrototype()
    for name in ('Trolley', 'Spreader', 'Locks'):
        assert (stage.GetPrimAtPath(a.tool_path).GetChild(name).GetPrototype() ==
                stage.GetPrimAtPath(b.tool_path).GetChild(name).GetPrototype())
    fixed = b.mesh.GetPointsAttr().Get()
    assert a.update(dict(site='Yard_3C', trolley_m=.48, hoist_m=15.03))
    assert a.mesh.GetPointsAttr().Get() != fixed and b.mesh.GetPointsAttr().Get() == fixed
    assert abs(a.datum[0] + a.last[0] + abs(survey.yards['Yard_3C'][0])) < .001
    # A per-device override may reverse the trolley axis.
    assert a.update(dict(site='Yard_3C', trolley_m=15., hoist_m=8.,
                         lane_reading_m=18., trolley_direction=-1))
    assert abs(a.datum[0] + a.last[0] + abs(survey.yards['Yard_3C'][0]) - 3.) < .001
    for invalid in (None, {}, dict(trolley_m=True, hoist_m=5.), dict(trolley_m=1., hoist_m=float('nan')),
                    dict(trolley_m=1., hoist_m=a.ceiling), dict(trolley_m=45., hoist_m=5.),
                    dict(trolley_m=1., hoist_m=3., site='Yard_1C')):
        assert not a.update(invalid)
    check_tool(a)
    assert a.update(dict(site='Yard_3C', trolley_m=15.05, hoist_m=15.03))
    for rig in (a, b, one, mirror):
        assert not rig.update(None)
        check_tool(rig)
        assert tuple(rig.mesh.GetPointsAttr().Get()) == rig.points
    assert stage.GetSessionLayer().ExportToString() == original
    survey.close()
    layer = Layer(stage)
    _, origin, _, _ = next(g for g in layer.survey.guides['RTG'] if g[0] == 'Yard_19')
    raw = dict(kind='rtg', model='RTG', name='H203', slot='1902', good=True,
               x=origin[0], y=origin[1], yaw=0., plc=dict(received=1000, values=dict(
                   ADDR_MTROLLEYPOS=1513, ADDR_MHOISTPOS=1200, ADDR_MH_SPR_LOCK_SEA=2)))
    row = layer.survey.register(raw)
    layer.apply([dict(row, plc=None)], now=1.)
    rig = layer.rigs['rtg', 'H203']
    prototypes = check_tool(rig)
    layer.apply([row], now=1.1)
    assert row['motion']['state'] == 'live' and row['motion']['locked']
    assert check_tool(rig) == prototypes
    uncertain = dict(row, pin=True)
    layer.apply([uncertain], now=2.0)
    assert uncertain['motion']['state'] == 'unregistered'
    assert check_tool(rig, visible=False) == prototypes
    layer.apply([row], now=2.1)
    assert check_tool(rig) == prototypes
    layer.apply([row], now=4.)
    assert not row.get('motion') and check_tool(rig) == prototypes
    assert rig.last == (0., 0., False)
    row['plc']['received'] = 4100
    layer.apply([row], now=4.1)
    assert row['motion']['state'] == 'live' and check_tool(rig) == prototypes
    layer.apply([], now=4.2)
    assert not stage.GetPrimAtPath(device_path(row))
    assert not layer.failed_rigs
    layer.close()
    assert not stage.GetRootLayer().dirty
    print('Verified RTG travel, 8 ropes, 4 locks, mirrored lanes, two gauges, shared CAD and expiry reset')


if __name__ == '__main__':
    verify()
