"""Exercise QC load turnover in Kit USD without RTX, network or a running Kit."""
from pathlib import Path
import statistics
import sys
import time

from pxr import Gf, Sdf, Tf, Usd, UsdGeom, UsdShade

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'omniverse/scripts'))
from port_mqtt_layer import monitor_key
from port_mqtt_stacks import HEIGHT, LOADS, LONG, MODELS, SHORT, YardStacks
from waisi_wear import configure_wear


def verify_visuals(stage, stacks):
    library = next(iter(stacks.yards.values())).names
    seen = {}
    for length in (SHORT, LONG, 13.716, LONG):
        for model in library[:6]:
            color = model[4:]
            box = stacks.fallback(length, color)
            stacks.carry(box, 12., 14., 90., 3., 'qc/H103')
            root = stacks.held[box][0].GetAttr().GetPrim()
            path = str(root.GetPath())
            assert path == seen.setdefault(box.proto,path)
            mesh = root.GetChild('CAD')
            assert not mesh.IsInstance() and mesh.IsA(UsdGeom.Mesh)
            assert UsdGeom.Imageable(mesh).ComputeVisibility() == 'inherited'
            assert monitor_key(stage, path+'/CAD') == 'qc/H103'
            source = stage.GetPrimAtPath(MODELS+library[box.proto])
            for name in ('primvars:displayColor','points','primvars:st'):
                assert mesh.GetAttribute(name).Get() == source.GetAttribute(name).Get()
            for name in ('PaintedRoof','AgedSides'):
                subset = mesh.GetChild(name)
                mat = UsdShade.MaterialBindingAPI(subset).ComputeBoundMaterial()[0]
                assert mat and mat.GetPath().GetParentPath() == subset.GetPath()
            cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(),['default','render'])
            bounds = cache.ComputeWorldBound(root).ComputeAlignedRange()
            assert abs(bounds.GetSize()[1]-length) < .001
            assert abs(bounds.GetMax()[2]-3.-HEIGHT) < .001
            assert Gf.IsClose(bounds.GetMidpoint(),Gf.Vec3d(12,14,3+HEIGHT/2),.001)
            stacks.discard(box)
            assert not monitor_key(stage,path+'/CAD')
            assert UsdGeom.Imageable(mesh).ComputeVisibility() == 'invisible'

    # Same-colour twins and another crane must never share a live transform.
    boxes = [stacks.fallback(SHORT) for _ in range(4)]
    paths = []
    for n,box in enumerate(boxes):
        owner = 'qc/H103' if n<2 else 'qc/H104'
        stacks.carry(box, 8.*n, 15., -28.4, 8., owner)
        prim = stacks.held[box][0].GetAttr().GetPrim()
        paths.append(str(prim.GetPath()))
        assert monitor_key(stage,paths[-1]+'/CAD') == owner
    assert len(set(paths)) == 4
    stacks.discard(boxes[0])
    other = stacks.fallback(SHORT)
    stacks.carry(other, 9., 12., 0., 6., 'qc/H105')
    assert monitor_key(stage,paths[0]+'/CAD') == 'qc/H105'
    assert monitor_key(stage,paths[1]+'/CAD') == 'qc/H103'
    for box in (*boxes,other):
        stacks.discard(box)
    assert not stacks.held and not stacks.poses

    # An unusual simultaneous burst may need extra bodies. Keep only a
    # bounded reserve and hide/retire every body before the next cycle.
    burst = [stacks.fallback(LONG,'oxide_red') for _ in range(7)]
    for n,box in enumerate(burst):
        stacks.carry(box, n*16., 0., 0., 1., 'qc/Q'+str(n))
    assert len({ops[0].GetAttr().GetPath() for ops in stacks.held.values()}) == 7
    for box in burst:
        stacks.discard(box)
    assert len(stacks._quay_free[burst[0].proto]) == 4
    assert not stacks._quay_active
    assert all(UsdGeom.Imageable(p).ComputeVisibility()=='invisible'
               for p in stage.GetPrimAtPath(LOADS).GetChildren())


def turnover(stage, high_rate, cycles=96):
    stacks = YardStacks(stage, high_rate=high_rate)
    resyncs, changed = [], []
    palette = next(iter(stacks.yards.values())).names
    def cycle(i, verify_notices):
        length = (SHORT,LONG,13.716)[i%3]
        box = stacks.fallback(length,palette[(i//3)%6][4:])
        start = time.perf_counter()
        stacks.carry(box, 39., 796., -28.4, 5., 'qc/H103')
        if verify_notices:
            changed.clear()
        stacks.carry(box, 40., 798., -28.4, 8., 'qc/H103')
        if verify_notices:
            assert changed == ['xformOp:translate']
        stacks.discard(box)
        return (time.perf_counter()-start)*1000
    def watch(notice, sender):
        resyncs.extend(p for p in notice.GetResyncedPaths() if p.IsPrimPath())
        changed.extend(p.name for p in notice.GetChangedInfoOnlyPaths())
    watcher = Tf.Notice.Register(Usd.Notice.ObjectsChanged, watch, stage)
    try:
        for i in range(cycles):
            cycle(i,True)
        assert not stacks.held and not stacks.poses
        if high_rate:
            assert not resyncs, resyncs[:10]
        else:
            assert len(resyncs)>=cycles
    finally:
        watcher.Revoke()
    # A Python listener adds more overhead to the version that emits more
    # notices. Time a separate run with no observer attached.
    timings = [cycle(i,False) for i in range(cycles)]
    print(f'high_rate={high_rate}: {cycles} cycles, prim resyncs={len(resyncs)}, '
          f'median={statistics.median(timings):.3f} ms, p95={sorted(timings)[int(.95*cycles)]:.3f} ms')
    if high_rate:
        verify_visuals(stage, stacks)
        # The session may close while one or more cranes are still loaded.
        stacks.carry(stacks.fallback(LONG), 25., 10., 0., 1., 'qc/H105')
    stacks.close()
    assert not stage.GetPrimAtPath(LOADS)


if __name__ == '__main__':
    root = Sdf.Layer.FindOrOpen((ROOT/'omniverse/scenes/waisi.usda').as_posix())
    stage = Usd.Stage.Open(root)
    configure_wear(stage)
    before = stage.GetSessionLayer().ExportToString()
    turnover(stage,False)
    turnover(stage,True)
    assert stage.GetSessionLayer().ExportToString()==before and not root.dirty
    print('Verified QC load scale, paint, twin separation, picking, visibility and teardown')
