"""Offline checks against the Waisi USD source and the live QC template."""
import math
from pathlib import Path
import sys

from pxr import Gf, Tf, Usd, UsdGeom, UsdShade

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'omniverse/scripts'))
from port_mqtt_layer import Layer, device_path
from port_mqtt_qc_motion import QCMotion, ROPE_RADIUS, ROPE_SIDES


def check_wires(cad):
    source = cad.GetChild('Cables')
    assert UsdGeom.Imageable(source).ComputeVisibility()=='invisible'
    mesh = UsdGeom.Mesh(cad.GetChild('HoistWires'))
    assert mesh.ComputeVisibility()!='invisible'
    ends = source.GetAttribute('points').Get()
    vertices = mesh.GetPointsAttr().Get()
    assert len(vertices)==len(ends)*ROPE_SIDES
    assert mesh.GetExtentAttr().Get()==UsdGeom.PointBased.ComputeExtent(vertices)
    assert list(mesh.GetFaceVertexCountsAttr().Get())==[4]*(4*ROPE_SIDES)
    faces = mesh.GetFaceVertexIndicesAttr().Get()
    for i,end in enumerate(ends):
        ring = vertices[i*ROPE_SIDES:(i+1)*ROPE_SIDES]
        center = sum((Gf.Vec3d(p) for p in ring),Gf.Vec3d(0))/ROPE_SIDES
        assert Gf.IsClose(center,Gf.Vec3d(end),1e-5)
        axis = (ends[i^1]-end).GetNormalized()
        assert all(abs((p-end).GetLength()-ROPE_RADIUS)<1e-5 and abs(Gf.Dot(p-end,axis))<1e-5 for p in ring)
    for side in range(4*ROPE_SIDES):
        a,b,c,d = faces[4*side:4*side+4]
        assert d-a==c-b==ROPE_SIDES
        assert a//ROPE_SIDES==b//ROPE_SIDES==2*(side//ROPE_SIDES)
        assert b%ROPE_SIDES==(a+1)%ROPE_SIDES


def pose(cad):
    """World-space points at the mounted trolley, ISO contact plane and all wire ends."""
    cache = UsdGeom.XformCache()
    cart, hoist, ropes = (cad.GetChild(s) for s in ('Trolley', 'Hoist', 'Cables'))
    trolley = cache.GetLocalToWorldTransform(cart).ExtractTranslation()
    plane = cache.GetLocalToWorldTransform(hoist).Transform(Gf.Vec3d(0, 0, -.05))
    frame = cache.GetLocalToWorldTransform(ropes)
    ends = [frame.Transform(Gf.Vec3d(p)) for p in ropes.GetAttribute('points').Get()]
    return trolley, plane, ends


def source_parts(spreader):
    """Independent part boundaries from the source CAD, before the fleet mask."""
    cache = UsdGeom.XformCache()
    offset, locks, ends, sleeves = 0, {}, {}, []
    for prim in Usd.PrimRange(spreader, Usd.TraverseInstanceProxies()):
        if not prim.IsA(UsdGeom.Mesh) or UsdGeom.Imageable(prim).ComputeVisibility() == 'invisible':
            continue
        points = prim.GetAttribute('points').Get()
        parent = prim.GetParent()
        transform = cache.ComputeRelativeTransform(prim, spreader)[0]
        vertices = [transform.Transform(Gf.Vec3d(p)) for p in points]
        low, high = UsdGeom.PointBased.ComputeExtent([Gf.Vec3f(p) for p in vertices])
        mid = (low+high)*.5
        if abs(mid[2]) > 2600.:
            ends.update((i,1 if mid[2] > 0 else -1) for i in range(offset,offset+len(points)))
        if prim.GetName() in ('Mesh_41','Mesh_51','Mesh_52','Mesh_53'):
            sleeves.append(mid)
        if parent.GetDisplayName().startswith('吊具板04'):
            center = cache.ComputeRelativeTransform(parent, spreader)[0].ExtractTranslation()
            locks[offset] = center, vertices
        offset += len(points)
    assert len(locks) == len(sleeves) == 4
    return locks, ends, sleeves


def check_locks(live, other, locks):
    hoist = live.cad.GetChild('Hoist')
    neighbor = other.cad.GetChild('Hoist')
    inv = hoist.GetAttribute('iecs:bakedBasis').Get().GetInverse()

    def geometry():
        mesh = hoist.GetChild('CAD')
        return mesh.GetAttribute('points').Get(), mesh.GetAttribute('primvars:normals').Get()

    home = pose(live.cad)
    sample = dict(trolley_m=0., hoist_m=23., land_locked=True, locked=False)
    points, normals = geometry()
    assert live.update(sample)
    assert geometry() == (points, normals)
    assert live.update(dict(sample, locked=True))
    assert pose(live.cad) == home
    assert hoist.GetPrototype() != neighbor.GetPrototype()
    rotated, rotated_normals = geometry()
    turn = Gf.Rotation(Gf.Vec3d.YAxis(), 90.)
    expected = set()
    for first, (center, original) in locks.items():
        for n, vertex in enumerate(original):
            i = first+n
            expected.add(i)
            assert Gf.IsClose(inv.Transform(Gf.Vec3d(points[i])), vertex, .001)
            target = center + turn.TransformDir(vertex - center)
            assert Gf.IsClose(inv.Transform(Gf.Vec3d(rotated[i])), target, .001)
    changed = {i for i in range(len(points))
               if rotated[i] != points[i] or rotated_normals[i] != normals[i]}
    assert changed == expected
    assert other.update(dict(sample, locked=True))
    assert hoist.GetPrototype() == neighbor.GetPrototype()
    assert live.update(dict(sample, locked=None)) and geometry() == (points, normals)
    assert live.update(dict(sample, locked=True))
    assert not live.update(None)
    assert geometry() == (points, normals)
    assert live.update(sample)


def check_telescope(live, other, locks, ends, sleeves):
    """No change in trolley, hoist, cable anchors or unaffected body vertices."""
    sample = dict(trolley_m=0.,hoist_m=23.,locked=False)
    assert live.update(sample) and other.update(sample)
    hoist = live.cad.GetChild('Hoist')
    neighbor = other.cad.GetChild('Hoist')
    inv = hoist.GetAttribute('iecs:bakedBasis').Get().GetInverse()
    def geometry():
        return hoist.GetChild('CAD').GetAttribute('points').Get()
    home, points = pose(live.cad), geometry()
    turn = Gf.Rotation(Gf.Vec3d.YAxis(), 90.)
    for size,pitch in ((40,11985.),(45,13509.),(40,11985.)):
        sample['size_ft'] = size
        writes = []
        assert live.update(sample,writes) and not writes
        assert live.size_ft == size and pose(live.cad) == home
        assert hoist.GetPrototype() != neighbor.GetPrototype()
        spread = geometry()
        assert hoist.GetChild('CAD').GetAttribute('extent').Get() == UsdGeom.PointBased.ComputeExtent(spread)
        travel = pitch*.5-2926.
        for i,p in enumerate(spread):
            if i in ends:
                delta = inv.TransformDir(Gf.Vec3d(p)-Gf.Vec3d(points[i]))
                assert Gf.IsClose(delta, Gf.Vec3d(0,0,ends[i]*travel), .001)
            else:
                assert p == points[i]
        slides = hoist.GetChild('ExtensionRails')
        mat = UsdShade.MaterialBindingAPI(slides).ComputeBoundMaterial()[0]
        assert mat and mat.GetPrim().GetName() == 'Material_27'
        vertices = [inv.Transform(Gf.Vec3d(p)) for p in slides.GetAttribute('points').Get()]
        assert len(vertices) == 8*16
        for j in range(8):
            rail = vertices[j*16:(j+1)*16]
            axis = sum(rail,Gf.Vec3d(0))/len(rail)
            assert any(math.hypot(axis[0]-v[0],axis[1]-v[1]) < 1. for v in sleeves)
            assert min(abs(p[2]) for p in rail) < 2650.
            assert abs(max(abs(p[2]) for p in rail)-pitch/2) < .001
        for invalid in (0, None, 27):
            assert live.update(dict(sample,size_ft=invalid))
            assert geometry() == spread
        assert live.update(dict(sample,locked=True))
        locked = geometry()
        for first,(center,vertices) in locks.items():
            for n,vertex in enumerate(vertices):
                new = center + turn.TransformDir(vertex-center)
                new[2] += ends[first]*travel
                assert Gf.IsClose(inv.Transform(Gf.Vec3d(locked[first+n])),new,.001)
        assert other.update(dict(sample,locked=True))
        assert hoist.GetPrototype() == neighbor.GetPrototype()
        assert live.update(sample) and geometry() == spread
    assert live.update(dict(sample,size_ft=20))
    assert geometry() == points and not hoist.GetChild('ExtensionRails')
    assert live.update(dict(sample,size_ft=45,locked=True))
    assert not live.update(None)
    assert geometry() == points and not hoist.GetChild('ExtensionRails')
    assert live.update(dict(sample,size_ft=20))


def verify():
    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    source = stage.GetPrimAtPath('/World/ImportedCranes/STS_01')
    cache = UsdGeom.XformCache()
    matrix = cache.GetLocalToWorldTransform(source)
    origin = matrix.ExtractTranslation()
    sea = matrix.TransformDir(-Gf.Vec3d.XAxis()).GetNormalized()
    rail = matrix.TransformDir(-Gf.Vec3d.ZAxis()).GetNormalized()
    rig = source.GetChild('HongKongSpreader')
    locks, ends, sleeves = source_parts(rig.GetChild('spreader'))
    plane = cache.GetLocalToWorldTransform(rig.GetChild('spreader')).Transform(Gf.Vec3d(0, -50, 0))
    home_y = Gf.Dot(plane - origin, sea)
    home_z = source.GetAttribute('sts:hoistHome').Get()
    assert abs(home_z - plane[2]) < 1e-6
    layer = Layer(stage)
    row = dict(kind='qc', model='QC', name='H100', x=origin[0], y=origin[1],
               yaw=math.degrees(math.atan2(rail[1], rail[0])), length=32, good=True)
    second = dict(row, name='H101', x=origin[0]+100., yaw=63.)
    rows = [row, second, dict(row, name='H102', x=origin[0]+200.)]
    layer.apply(rows)
    cad, other, static = [stage.GetPrimAtPath(device_path(r)+'/CAD') for r in rows]
    parked = pose(cad)
    check_wires(cad)
    check_wires(static)
    assert cad.GetPrototype()==static.GetPrototype()
    assert Gf.IsClose(parked[1], plane, 1e-5)
    assert len(parked[2]) == 8

    live = QCMotion(cad)
    other_live = QCMotion(other)
    assert not live.update(None) and cad.IsInstance()
    assert other_live.update(dict(trolley_m=-6., hoist_m=5.))
    other_pose = pose(other)
    other_origin = UsdGeom.XformCache().GetLocalToWorldTransform(other.GetParent())
    assert abs(other_origin.GetInverse().Transform(other_pose[1])[1] + 6.) < 1e-5
    assert abs(other_pose[1][2]-5.) < 1e-5
    assert cad.IsInstance() and static.IsInstance()
    for y, z in [(7.43, 6.03), (7.43, 10.), (-25.462, 1.), (69.417, 34.39), (0., 23.)]:
        assert live.update(dict(trolley_m=y, hoist_m=z))
        check_wires(cad)
        cart, spreader, ropes = pose(cad)
        shift = sea * (y - home_y)
        lift = Gf.Vec3d(0, 0, z-home_z)
        assert Gf.IsClose(cart-parked[0], shift, 2e-5)
        assert Gf.IsClose(spreader-plane, shift+lift, 2e-5)
        for i, p in enumerate(ropes):
            target = shift if i % 2 else shift + lift
            assert Gf.IsClose(p-parked[2][i], target, 2e-5)
        assert pose(other) == other_pose
    # A station correction travels along the rails with the gantry.
    # The trolley stays on the boom; the suspension retains its CAD splay.
    fixed = dict(trolley_m=0.,hoist_m=23.)
    root_pose = cad.GetParent().GetAttribute('xformOp:translate').Get()
    gantry = cad.GetChild('Gantry')
    initial = UsdGeom.XformCache().GetLocalToWorldTransform(gantry).ExtractTranslation()
    assert live.update(dict(fixed,contact_shift=(-4.73,.48)))
    check_wires(cad)
    assert live.suspension_error_mm()<.1
    moved = pose(cad)
    for i,p in enumerate(moved[2]):
        delta = sea*.48-rail*4.73
        assert Gf.IsClose(p-ropes[i],delta,2e-5)
    assert Gf.IsClose(moved[0]-cart,sea*.48-rail*4.73,2e-5)
    current = UsdGeom.XformCache().GetLocalToWorldTransform(gantry).ExtractTranslation()
    assert Gf.IsClose(current-initial,-rail*4.73,2e-5)
    assert cad.GetParent().GetAttribute('xformOp:translate').Get()==root_pose
    assert Gf.IsClose(moved[1]-spreader,sea*.48-rail*4.73,2e-5)
    assert live.update(fixed) and pose(cad)==(cart,spreader,ropes)
    assert static.IsInstance()
    for group in ('Gantry', 'Trolley', 'Hoist'):
        part = cad.GetChild(group)
        assert part.IsInstance() and part.GetPrototype() == other.GetChild(group).GetPrototype()
    check_locks(live, other_live, locks)
    check_telescope(live, other_live, locks, ends, sleeves)
    changes = []

    def changed(notice, sender):
        changes.append(notice.GetChangedInfoOnlyPaths())

    listener = Tf.Notice.Register(Usd.Notice.ObjectsChanged, changed, stage)
    assert live.update(dict(trolley_m=0., hoist_m=23.))
    assert not changes
    assert not live.update(None) and changes
    listener.Revoke()
    check_wires(cad)
    assert pose(cad) == parked
    for bad in (dict(trolley_m=70., hoist_m=12.), dict(trolley_m=0., hoist_m=35.),
                dict(trolley_m=True, hoist_m=10.), dict(trolley_m=float('nan'), hoist_m=1.),
                dict(trolley_m=1., hoist_m=float('inf')), dict(hoist_m=5.), {}):
        assert live.update(dict(trolley_m=1., hoist_m=3.))
        assert not live.update(bad)
        assert pose(cad) == parked
    # Exercise the production adapter and timeout with a synthetic PID 12
    # sample on the third crane. This never opens a connection.
    assert not stage.GetRootLayer().dirty
    sample = rows[2]
    baseline = pose(static)
    sample.update(site='quay', plc=dict(received=1000, values=dict(
        SOP_MTROLLEYPOS=39.13, SOP_MTROLLEYPOSMm=39130, SOP_MHOISTPOS=6030,
        SOP_MHSPREADERLOCKSEA=1, SOP_MHSPREADERLOCKLAND=2)))
    layer.apply([sample], now=1.1)
    assert sample['motion']['state'] == 'live'
    assert sample['motion']['locked'] and not sample['motion']['land_locked']
    assert abs(pose(static)[1][2] - 6.03) < 1e-5
    assert abs(Gf.Dot(pose(static)[1] - baseline[1], sea) - (7.43 - home_y)) < 1e-5
    layer.apply([sample], now=4.1)
    assert not sample.get('motion') and pose(static) == baseline
    layer.apply([])
    layer.close()
    assert not cad and stage.GetPrimAtPath('/World/ImportedCranes/STS_01').IsActive()
    assert not stage.GetRootLayer().dirty
    print('Verified QC axes, 20/40/45 ft end frames and slides, wire anchors, 4 twistlocks, sharing, stale reset and cleanup')


if __name__ == '__main__':
    verify()
