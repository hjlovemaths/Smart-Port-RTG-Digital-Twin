"""Exercise Waisi ship publications and observe USD changes without a renderer."""
import math
from pathlib import Path
from statistics import median
import sys
from time import perf_counter

from pxr import Gf, Sdf, Tf, Usd, UsdGeom

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'omniverse/scripts'))
from kit_port_mqtt_vessels import ship, slot
from port_mqtt_layer import device_path
from port_mqtt_vessels import VesselFleet, vessel_session


def verify():
    root = Sdf.Layer.FindOrOpen((ROOT/'omniverse/scenes/waisi.usda').as_posix())
    session = vessel_session()
    stage = Usd.Stage.Open(root,session)
    fleet = VesselFleet(stage)
    row = ship('TEST',length=248.,width=40.6)
    row['info'].update(scheduleId='test',cranes=['H103'])
    # Nine bays, nine rows, two deck tiers and two hold tiers.
    row['slots'] = [slot(b,r,t) for b in range(2,35,4) for r in range(9)
                    for t in (2,4,82,84)]
    row['plannedSlots'] = [slot(6,r,86) for r in range(9)]
    row['layoutVersion'] = 'initial'
    fleet.align([row])
    path = device_path(row)
    with Usd.EditContext(stage,session):
        UsdGeom.Xform.Define(stage,path)
    fleet.sync(path,row)
    deck = fleet.cache[path]
    cargo = deck.path+'/Containers'
    hold = deck.path+'/HoldContainers'
    assert len(deck.boxes)==len(deck.below)==162
    changed, resynced = [], []
    def notice(event, sender):
        resynced.extend(str(p) for p in event.GetResyncedPaths() if p.IsPrimPath())
        changed.extend(str(p) for p in event.GetChangedInfoOnlyPaths() if p.IsPropertyPath())
    listener = Tf.Notice.Register(Usd.Notice.ObjectsChanged,notice,stage)
    times = {}
    def measure(name, operation, *args):
        start = perf_counter()
        result = operation(*args)
        times.setdefault(name,[]).append((perf_counter()-start)*1000.)
        return result

    def visible(path):
        inst = UsdGeom.PointInstancer.Get(stage,path)
        ids = inst.GetIdsAttr().Get()
        assert len(ids)==len(set(ids))
        return set(ids)-set(inst.GetInvisibleIdsAttr().Get() or ())

    for n in range(10):
        hit = dict(deck.hit(deck.below[60004]),inside=True)
        assert measure('hold pickup',deck.take,hit)
        assert not deck.take(hit) and 60004 not in visible(hold)
        assert deck.counts['holdRendered']==161
        assert measure('hold return',deck.put,hit)
        assert 60004 in visible(hold) and deck.counts['holdRendered']==162
        row['layoutVersion'] = str(n)
        measure('catalogue repeat',fleet.sync,path,row)
    hold_changes = set(changed)
    changed.clear()
    deck.opening('H103',deck.boxes[60084][:2]+(40,))
    assert 60084 not in visible(cargo)
    deck.opening('H104',deck.boxes[60284][:2]+(40,))
    deck.opening('H103',None)
    assert 60084 in visible(cargo) and 60284 not in visible(cargo)
    deck.opening('H104',None)
    assert visible(cargo)==set(deck.boxes)
    reserved = deck.hit(deck.boxes[100084])
    assert deck.take(reserved)
    for box in list(deck.plans)[:-1]:
        measure('deck landing',deck.land,box,'oxide_red')
        assert box[4] in visible(cargo) and 100084 not in visible(cargo)
    assert deck.put(reserved)
    assert visible(cargo)==set(deck.boxes)
    assert deck.counts['planRendered']==1 and deck.counts['deckEstimated']==8
    print('USD prim resyncs:',len(resynced))
    for name, samples in times.items():
        print(name,'median ms',round(median(samples),3))
    assert not resynced, resynced[:3]
    assert hold_changes == {hold+'.invisibleIds'}, hold_changes
    for target in (cargo,hold):
        inst = UsdGeom.PointInstancer.Get(stage,target)
        targets = inst.GetPrototypesRel().GetTargets()
        assert len(targets)==12 and all(UsdGeom.Mesh.Get(stage,p) for p in targets)
        assert Gf.IsClose(inst.GetExtentAttr().Get()[0],
                          inst.ComputeExtentAtTime(Usd.TimeCode.Default(),Usd.TimeCode.Default())[0],.001)
        assert Gf.IsClose(inst.GetExtentAttr().Get()[1],
                          inst.ComputeExtentAtTime(Usd.TimeCode.Default(),Usd.TimeCode.Default())[1],.001)
    # A new size and a new colour must not mutate the live prototype list.
    below = dict(deck.hit(deck.below[60004]),inside=True)
    assert deck.take(below)
    row['layoutVersion'] = 'repeat-while-held'
    fleet.sync(path,row)
    assert 60004 not in visible(hold)
    row.update(layoutVersion='short',plannedSlots=[],slots=[slot(1,0,82),dict(slot(6,0,2),size=45)])
    fleet.sync(path,row)
    listener.Revoke()
    assert not deck.put(below) and visible(hold)=={60002}
    assert not any(p.startswith((cargo,hold)) for p in resynced),resynced
    for target,size in ((cargo,20),(hold,40)):
        inst = UsdGeom.PointInstancer.Get(stage,target)
        index, = inst.GetProtoIndicesAttr().Get()
        assert inst.GetPrototypesRel().GetTargets()[index].name.startswith('C%d_'%size)
        assert math.isclose(inst.GetScalesAttr().Get()[0][1],1.125 if target==hold else 1.)
    fleet.close()
    assert not root.dirty and not stage.GetPrimAtPath(deck.path)
    print('Verified stable ship instancers, hatch masks, pickup, restoration and deck landing')


if __name__=='__main__':
    verify()
