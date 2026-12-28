"""Offline end-to-end Waisi QC pickup test with the live CAD and vessel instancer."""
from pathlib import Path
import sys
import time

from pxr import Gf, Sdf, Usd, UsdGeom

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'omniverse/scripts'))
from port_mqtt_layer import Layer, device_path, monitor_key
from port_mqtt_vessels import C, S, vessel_session
from port_mqtt_view import MonitorView, view_frame
from kit_port_mqtt_vessels import ship, slot


def verify():
    root = Sdf.Layer.FindOrOpen((ROOT/'omniverse/scenes/waisi.usda').as_posix())
    stage = Usd.Stage.Open(root, vessel_session())
    layer = Layer(stage, smooth=True)
    key = ('qc','H105')
    base = ship('TEST')
    base['slots'] = [slot(22,1,82)]
    base['info'].update(scheduleId='1',cranes=['H105'])
    now = time.time()-1.
    layer.apply([base],now)
    path = device_path(base)+'/Vessel/Containers'

    def inst():
        return UsdGeom.PointInstancer.Get(stage,path)

    matrix = UsdGeom.XformCache().GetLocalToWorldTransform(inst().GetPrim())
    x,y,z = matrix.Transform(Gf.Vec3d(inst().GetPositionsAttr().Get()[0]))
    hit = layer.vessels.surface(x,y,40)
    top = hit['top']
    assert abs(z + 2.591 - top) < .001
    u = x*C+y*S
    encoder = y*C-x*S-754.175+31.7
    qc = dict(kind='qc',model='QC',name='H105',good=True,info={},
              yaw=0.,x=u*C-754.175*S,y=u*S+754.175*C)

    def frame(lock,height,landed=0,feet=40,trolley=encoder,hint=None):
        nonlocal now
        now += .25
        p = dict(received=int(now*1000),values=dict(
            SOP_MHSPREADERLOCKSEA=lock,SOP_MHSPREADERSIZESEA=feet,
            SOP_MHSPREADERLANDEDSEA=landed,SOP_MHOISTPOS=height*1000,SOP_MTROLLEYPOS=trolley))
        row = layer.survey.register(dict(qc,plc=p))
        vessel = dict(base,info=dict(base['info'],tasksUpdated=now*1000,
                                    liftHints={'H105':hint} if hint else {}))
        layer.animate(now)
        layer.apply([row,vessel],now)
        assert not layer.failed_rigs and row['motion']['state'] == 'live'
        return row,vessel

    def check_load(row, count=1):
        rig = layer.rigs[key]
        loads = layer.drives[key].quay.loads
        assert len(loads) == len(layer.stacks.held) == count
        assert rig.locked and rig.size_ft == row['motion']['display_size_ft']
        center = UsdGeom.XformCache().GetLocalToWorldTransform(rig.hoist).Transform(Gf.Vec3d(0))
        for box,offset,_ in loads:
            container = layer.stacks.held[box][0].GetAttr().GetPrim()
            body = container.GetChild('CAD')
            assert body.IsA(UsdGeom.Mesh) and not body.IsInstance()
            assert len(body.GetAttribute('faceVertexCounts').Get()) > 100
            assert body.GetChild('PaintedRoof') and not body.GetChild('PaintedRoof').IsInstanceProxy()
            assert monitor_key(stage,str(container.GetPath())+'/CAD') == 'qc/H105'
            cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(),['default','render'])
            bounds = cache.ComputeWorldBound(container).ComputeAlignedRange()
            assert abs(bounds.GetMax()[2] - center[2] + .05) < .001
            assert abs(bounds.GetMidpoint()[0]-center[0]-offset*C) < .005
            assert abs(bounds.GetMidpoint()[1]-center[1]-offset*S) < .005
            assert abs(box.length - (6.058 if count==2 else {20:6.058,40:12.192,45:13.716}[rig.size_ft])) < .001

    row,_ = frame(2,top-.6,1)
    assert row['motion']['constrained'] and not layer.stacks.held
    row,vessel = frame(1,top,1)
    assert row['motion']['load']=='ship' and row['motion']['load_slots']==['220182']
    assert list(inst().GetInvisibleIdsAttr().Get())==[220182]
    check_load(row)
    view = MonitorView(stage,type('Viewport',(),dict(camera_path=''))())
    view.update([row,vessel], 'subscribed')
    assert view.detail('ship/TEST')['spreaders']['H105']['load']=='ship'
    assert view_frame(row,True)[1][2]==row['motion']['display_z']-.5
    view.close()
    base['layoutVersion'] = 'stale-repeat'
    row,_ = frame(0,top+3,feet=0)
    layer.animate(now+.13)
    assert row['motion']['locked'] is None and row['motion']['load']=='ship'
    assert list(inst().GetInvisibleIdsAttr().Get())==[220182]
    check_load(row)
    row,_ = frame(1,top+4,trolley=encoder-3.)
    layer.animate(now+.1)
    check_load(row)
    for height in (top+3,top+2,top+1,top,top):
        frame(1,height)
    frame(2,top,1)
    assert not layer.stacks.held and not inst().GetInvisibleIdsAttr().Get()

    # The ship's deck inventory must survive a lift into the hold underneath.
    deck, footprint = layer.vessels.hatch_at(x,y,40,'H105',{})
    assert deck and footprint
    assert not layer.vessels.hatch_at(x,y,40,'H105',dict(schedule='2'))[0]
    assert not layer.vessels.hatch_at(x,y,40,'H101',dict(ship='TEST'))[0]
    deck.row['info']['stale'] = True
    assert not layer.vessels.hatch_at(x,y,40,'H105',{})[0]
    deck.row['info'].pop('stale')
    covers = UsdGeom.PointInstancer.Get(stage,device_path(base)+'/Vessel/Body/Hatches')
    # H104 arrived at a lower tier before closing the locks. A stale
    # higher stack must clear even while the empty tool is above deck.
    for _ in range(5):
        row,_ = frame(2,top-1.8,1)
    assert row['motion']['hatch_ship']=='TEST' and not row['motion']['constrained']
    assert abs(row['motion']['display_z']-(top-1.8))<.001
    assert not deck.hidden and not deck.placed and not layer.stacks.held
    frame(2,top+8)
    for _ in range(18):
        row,vessel = frame(1,-2.52,1,hint=dict(size=40,type='LOAD',count=1,slot='220104'))
    assert row['motion']['hatch_ship']=='TEST' and row['motion']['display_z']==-2.52
    assert vessel['info']['cutawayCount']==1 and vessel['info']['deckRendered']==1
    assert list(inst().GetInvisibleIdsAttr().Get())==[220182] and covers.GetInvisibleIdsAttr().Get()
    row,_ = frame(2,-2.52,1)
    event = row['motion']['last_release']
    assert event['kind']=='hold' and event['target']=='220104' and event['slots']==[]
    assert not layer.stacks.held and not deck.placed and not deck.hidden
    marker = deck.path+f'/Release_{id(layer.drives[key].quay)}'
    assert event['marker']=='point'
    assert len(UsdGeom.BasisCurves.Get(stage,marker).GetPointsAttr().Get())==4
    row,_ = frame(2,top+4)
    assert not row['motion']['hatch_ship'] and row['motion']['last_release']==event
    assert not stage.GetPrimAtPath(marker) and not covers.GetInvisibleIdsAttr().Get()
    remembered = set(covers.GetInvisibleIdsAttr().Get() or ())
    state = deck.row['info']['hatches']
    assert len(state)==1 and state[0]['bay']==22 and state[0]['open'] and state[0]['reason']=='hold',state
    assert state[0]['supportRetained'] and deck.counts['protectedPanels']==2
    view = MonitorView(stage,type('Viewport',(),dict(camera_path=''))())
    view.update([row,deck.row],'subscribed')
    assert view.detail('qc/H105')['hatches']==[dict(state[0],ship='TEST')]
    assert view.detail('ship/TEST')['info']['hatches']==state
    view.close()
    assert not inst().GetInvisibleIdsAttr().Get()
    for _ in range(44):
        now += 1.75
        row,_ = frame(2,top+4)
    assert row['motion']['last_release']==event
    now += 1.75
    row,_ = frame(2,top+4)
    assert not row['motion']['last_release']
    assert set(covers.GetInvisibleIdsAttr().Get() or ())==remembered
    assert not deck.hidden and not deck.placed and not deck.openings

    # A LOAD is a destination, never a pickup from the vessel. A real
    # truck lift, a late size and twin 20s all keep correct contact.
    row,_ = frame(1,top,1,hint=dict(size=40,type='LOAD',count=1,slot='220182'))
    assert row['motion']['load']=='estimated' and not inst().GetInvisibleIdsAttr().Get()
    frame(2,10.,trolley=25.7)
    for feet in (20,40,45):
        row,_ = frame(1,3.944,1,feet,25.7)
        check_load(row)
        frame(2,3.944,1,feet,25.7)
    row,_ = frame(1,3.944,1,40,25.7,dict(size=20,count=2,type='LOAD'))
    check_load(row,2)
    frame(2,3.944,1,40,25.7)
    row,_ = frame(1,-2.52,feet=40,trolley=79.)
    assert row['motion']['below_deck'] and row['motion']['hoist_m']==-2.52
    check_load(row)
    layer.apply([row,base],now+4)
    assert not layer.stacks.held and not layer.rigs[key].locked
    layer.close()
    assert not root.dirty
    print('QC: vessel pick, mask, refresh, transit, release, size changes, twins and expiry passed')


def verify_h103():
    """H103 release readings with a synthetic, supported destination at 101088."""
    root = Sdf.Layer.FindOrOpen((ROOT/'omniverse/scenes/waisi.usda').as_posix())
    stage = Usd.Stage.Open(root, vessel_session())
    layer = Layer(stage, smooth=True)
    base = ship('TEST', -406.70133, 769.81169, 156.3, 27.3)
    base['info'].update(scheduleId='1',cranes=['H103'],vslDeckmaxtiers=5)
    base['structure'] = [dict(bayNo=i, vesselRowDTOs=[
        dict(rowNo=r,tierNum=9,vesselHNum=5) for r in range(11)]) for i in range(1,36,2)]
    base['slots'] = [slot(bay,r,t) for bay in (10,14) for r in (5,10) for t in (82,84,86)]
    base['plannedSlots'] = [dict(slot(10,10,88),crane='H103')]
    qc = dict(kind='qc',model='QC',name='H103',good=True,info={},
              x=-26.877,y=868.54,yaw=331.66)
    path = device_path(base)+'/Vessel/Containers'
    stamp = 1000

    def frame(lock, encoder, height, landed):
        nonlocal stamp
        stamp += 300
        plc = dict(received=stamp, values=dict(
            SOP_MTROLLEYPOS=encoder,SOP_MHOISTPOS=height*1000,SOP_MHSPREADERLOCKSEA=lock,
            SOP_MHSPREADERLANDEDSEA=landed,SOP_MHSPREADERSIZESEA=40))
        row = layer.survey.register(dict(qc,plc=plc))
        layer.animate(stamp/1000)
        layer.apply([base,row],stamp/1000)
        assert not layer.failed_rigs and row['motion']['state']=='live'
        return row['motion']

    def inventory(n, estimated):
        cargo = UsdGeom.PointInstancer.Get(stage,path)
        ids = list(cargo.GetIdsAttr().Get())
        assert len(ids)==len(set(ids))==base['info']['deckRendered']==n
        assert base['info']['deckEstimated']==estimated
        return dict(zip(ids,cargo.GetPositionsAttr().Get()))

    # A plan on its own never draws a solid load. The sampled release is
    # 6.13 m from the model's bay centre, between two stacks of equal height.
    m = frame(2,52.43,10.802,1)
    initial = inventory(12,0)
    assert base['info']['planRendered']==1
    x,y = m['contact_x'],m['contact_y']
    # This contact is on the outside row. A valid deck destination must
    # not also open a cutaway beyond the edge of the cargo hatch.
    assert layer.vessels.work_deck(x,y,40,'H103',{})[0]
    assert not layer.vessels.hatch_at(x,y,40,'H103',{})[0]
    place = layer.vessels.place
    assert not place(x,y,40,'oxide_red',8.211,crane='H104')
    assert not place(x,y,40,'oxide_red',8.211,crane='H103',schedule='2')
    assert not place(x,y,40,'oxide_red',4.,crane='H103')
    assert not place(x,y,20,'oxide_red',8.211,crane='H103')
    base['plannedSlots'].append(dict(slot(14,10,88),crane='H103'))
    base['layoutVersion']='ambiguous'
    frame(2,52.43,10.802,1)
    assert not place(x,y,40,'oxide_red',8.211,crane='H103')
    base['plannedSlots'].pop()
    base['layoutVersion']='unique'
    assert frame(1,39.309,6.223,1)['load']=='estimated'
    frame(1,52.43,18.,0)
    frame(0,52.43,14.,0)
    inventory(12,0)
    # H103: a 3.5 s break in PLC reception during the lock transition.
    # Losing the load here would make the real unlock a no-op.
    stamp += 3200
    gap = layer.survey.register(qc.copy())
    layer.animate(stamp/1000)
    layer.apply([base,gap],stamp/1000)
    assert gap['motion']['state']=='held' and len(layer.stacks.held)==1
    inventory(12,0)
    # An unlock arrives while the model is still interpolating downwards.
    unlocked = frame(2,52.43,10.802,1)
    assert not unlocked['load'] and unlocked['deck_contact']=='101088'
    deck = next(iter(layer.vessels.cache.values()))
    hit = deck.hit(deck.boxes[101088])
    assert abs(unlocked['contact_x']-hit['x'])<.001 and abs(unlocked['contact_y']-hit['y'])<.001
    assert abs(unlocked['display_z']-hit['top'])<.001
    added = inventory(13,1)
    assert 101088 in added and all(added[k]==v for k,v in initial.items())
    assert not layer.stacks.held and base['info']['planRendered']==0
    frame(2,52.43,10.802,1)
    assert inventory(13,1)==added
    layer.apply([],stamp/1000+.1)
    base['layoutVersion']='stale'
    frame(2,52.43,12.,0)
    assert inventory(13,1)==added
    base.update(layoutVersion='confirmed',slots=base['slots']+[slot(10,10,88)],plannedSlots=[])
    frame(2,52.43,12.,0)
    assert inventory(13,0)==added
    layer.close()
    assert not root.dirty
    print('H103: unique supported crane plan, observed release, no duplicate, refresh and confirmation passed')


def verify_h105():
    """Replay two landed edges between the model's bays 10 and 14."""
    root = Sdf.Layer.FindOrOpen((ROOT/'omniverse/scenes/waisi.usda').as_posix())
    stage = Usd.Stage.Open(root, vessel_session())
    layer = Layer(stage, smooth=True)
    base = ship('TEST', -196.24084, 770.7889, 188.8, 32.2)
    base['info'].update(scheduleId='1',cranes=['H105'],vslDeckmaxtiers=8,vslDeckmaxrows=14)
    base['structure'] = [dict(bayNo=i, vesselRowDTOs=[
        dict(rowNo=r,tierNum=7,vesselHNum=2) for r in range(13)]) for i in range(1,44,2)]
    base['slots'] = [slot(10,9,t) for t in (82,84)] + [
        slot(14,r,t) for r in (7,9) for t in (82,84,86)]
    base['plannedSlots'] = [dict(slot(10,7,t),crane='H105') for t in (82,84)]
    qc = dict(kind='qc',model='QC',name='H105',good=True,info={},x=148.125,y=775.01,yaw=331.63)
    stamp = 1000000

    def frame(lock, encoder, height, landed=0, hint=None):
        nonlocal stamp
        stamp += 500
        base['info'].update(tasksUpdated=stamp,liftHints={'H105':hint} if hint else {})
        plc = dict(received=stamp, values=dict(
            SOP_MTROLLEYPOS=encoder,SOP_MHOISTPOS=height*1000,SOP_MHSPREADERLOCKSEA=lock,
            SOP_MHSPREADERLANDEDSEA=landed,SOP_MHSPREADERSIZESEA=40))
        row = layer.survey.register(dict(qc,plc=plc))
        layer.animate(stamp/1000)
        layer.apply([base,row],stamp/1000)
        assert not layer.failed_rigs and row['motion']['state']=='live'
        return row['motion']

    def lift(encoder, height):
        assert frame(1,39.30,3.866,1)['load_count']==1
        frame(1,encoder,21.)
        for _ in range(8):
            m = frame(1,encoder,height,1)
        assert m['hoist_m']==height
        # Compare the actual CAD and carried mesh, not just the UI metadata.
        rig = layer.rigs['qc','H105']
        cache = UsdGeom.XformCache()
        tool = cache.GetLocalToWorldTransform(rig.hoist).Transform(Gf.Vec3d(0,0,-.05))
        assert Gf.IsClose(tool,Gf.Vec3d(m['contact_x'],m['contact_y'],m['display_z']),.001), (tool,m)
        box = next(iter(layer.stacks.held.values()))[0].GetAttr().GetPrim()
        bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(),['default','render']).ComputeWorldBound(box).ComputeAlignedRange()
        assert Gf.IsClose(tool,bounds.GetMidpoint()+Gf.Vec3d(0,0,1.2955),.005)
        frame(0,encoder,height,1)
        unlocked = frame(2,encoder,height,1)
        if m['deck_contact']:
            assert abs(unlocked['contact_x']-m['contact_x'])<.001
            assert abs(unlocked['contact_y']-m['contact_y'])<.001
        return m, unlocked['last_release']

    frame(2,79.19,8.648,1)
    m = frame(2,79.19,8.648,1)
    deck = next(iter(layer.vessels.cache.values()))
    marker = deck.path+f'/Release_{id(layer.drives[("qc","H105")].quay)}'
    x,y = m['contact_x'],m['contact_y']
    args = (x,y,40,8.648-2.591,None,'H105')
    assert not deck.landing(*args)
    assert deck.landing(*args,landed=True)[4]==100986
    assert not deck.landing(x,y,40,6.057,100784,'H105',landed=True)
    assert not deck.landing(x,y,40,6.057,None,'H104',landed=True)
    assert not deck.landing(x,y,40,5.8,None,'H105',landed=True)
    assert not layer.vessels.hatch_at(x,y,40,'H105',dict(schedule='2'))[0]
    for flag in ('hasShift','stale'):
        deck.row['info'][flag] = True
        assert not deck.landing(*args,landed=True)
        del deck.row['info'][flag]
    deck.assignments[100382] = 'H104'
    assert not deck.landing(*args,landed=True)
    del deck.assignments[100382]
    for n,(encoder,height,code) in enumerate(((79.19,8.648,100986),(79.35,11.735,100988)),1):
        m,event = lift(encoder,height)
        assert event['kind']=='deck' and event['slots']==[str(code)], event
        assert m['deck_contact']==str(code)
        pos = deck.hit(deck.boxes[code])
        assert abs(m['display_z']-pos['top']) < .001
        assert abs(m['contact_x']-pos['x'])<.001 and abs(m['contact_y']-pos['y'])<.001
        assert m['alignment']['slot']==str(code) and 3.2<abs(m['alignment']['along'])<6.57
        assert event['marker']=='slot'
        points = UsdGeom.BasisCurves.Get(stage,marker).GetPointsAttr().Get()
        assert len(points)==24
        for axis,span in enumerate((2.4,12.192)):
            values = [p[axis] for p in points]
            assert abs(sum(values)/len(values)-deck.boxes[code][axis])<.001
            assert abs(max(values)-min(values)-span)<.001
        assert deck.counts['deckEstimated']==n and not layer.stacks.held
        assert code not in (UsdGeom.PointInstancer.Get(stage,deck.path+'/Containers').GetInvisibleIdsAttr().Get() or [])
        frame(2,encoder,21.)
        assert not deck.counts['cutawayCount']
        base['layoutVersion'] = str(n)
        frame(2,encoder,21.)
        assert len(deck.placed)==n

    # Ambiguous or absent evidence must never invent occupancy.
    base.update(layoutVersion='confirmed',slots=base['slots']+[slot(10,9,86),slot(10,9,88)],plannedSlots=[])
    frame(2,79.35,21.)
    assert not deck.placed and len(deck.boxes)==10 and not stage.GetPrimAtPath(marker)
    _,event = lift(79.35,14.3)
    assert event['kind']=='unmatched' and event['marker']=='point' and event['slots']==[] and not deck.placed
    points = UsdGeom.BasisCurves.Get(stage,marker).GetPointsAttr().Get()
    assert len(points)==4 and all(abs((points[i]-points[i+1]).GetLength()-1.1)<.001 for i in (0,2))
    frame(2,79.35,21.)
    assert stage.GetPrimAtPath(marker)
    frame(1,39.30,3.866,1)
    assert not stage.GetPrimAtPath(marker)
    frame(2,39.30,3.866,1)
    lift(79.35,14.3)
    assert stage.GetPrimAtPath(marker)
    for _ in range(46):
        stamp += 1500
        m = frame(2,79.35,21.)
    assert not m['last_release'] and not stage.GetPrimAtPath(marker)
    # Only the current discharge source permits a long correction.
    target = deck.hit(deck.boxes[100988])
    hint = dict(type='DSCH',size=40,count=1,slot='100988')
    assert not frame(2,79.35,target['top'],1,dict(hint,slot='100986'))['alignment']
    approach = frame(2,79.35,target['top'],1,hint)
    assert approach['alignment']['slot']=='100988'
    picked = frame(1,79.35,target['top'],1,hint)
    assert picked['load_slots']==['100988'] and 100988 in deck.hidden
    assert abs(picked['contact_x']-target['x'])<.001 and abs(picked['contact_y']-target['y'])<.001
    assert frame(2,79.35,target['top'],1,hint)['last_release']['kind']=='returned'
    assert not deck.hidden
    layer.close()
    assert not root.dirty
    print('H105: adjacent bay clearance, two supported landings, confirmation and unresolved marker passed')


def mixed_bays(base=None, direction='L'):
    """H103 transverse survey sample and a reconstructed single-box lock cycle."""
    root = Sdf.Layer.FindOrOpen((ROOT/'omniverse/scenes/waisi.usda').as_posix())
    stage = Usd.Stage.Open(root,vessel_session())
    layer = Layer(stage,smooth=True,high_rate=True)
    synthetic = base is None
    if synthetic:
        base = ship('TEST',-372.,771.,124.5,20.8,direction)
        base['info'].update(scheduleId='1',cranes=['H103'],vslDeckmaxrows=8,vslHatchmaxtiers=5)
        base['structure'] = [dict(bayNo=i,vesselRowDTOs=[
            dict(rowNo=n,tierNum=9,vesselHNum=4 if i<25 else 0)
            for n in (range(7) if i<5 else range(1,9))]) for i in range(1,28,2)]
        base['slots'] = [slot(2,0,82),slot(2,1,82),slot(14,1,84),slot(14,1,86),
                         slot(14,2,86),slot(14,7,82),slot(14,8,82),slot(14,1,6)]
        base['plannedSlots'] = [slot(14,8,84)]
    stamp = 1000000
    layer.apply([base],stamp/1000)
    deck = layer.vessels.cache[device_path(base)]
    if synthetic:
        assert deck.boxes[20082][0]==0. and deck.boxes[20182][0]==-2.53
        assert abs(deck.boxes[140782][0]+8.855)<.001 and abs(deck.boxes[140882][0]-8.855)<.001
        assert deck.plans[0][0]==deck.boxes[140882][0]
    assert deck.boxes[140186][0]==deck.below[140106][0]==-1.265
    path = deck.path+'/Containers'
    inst = UsdGeom.PointInstancer.Get(stage,path)
    index = list(inst.GetIdsAttr().Get()).index(140186)
    transform = UsdGeom.XformCache().GetLocalToWorldTransform(inst.GetPrim())
    top = transform.Transform(Gf.Vec3d(inst.GetPositionsAttr().Get()[index]))+Gf.Vec3d(0,0,2.591)
    # Offset from the raw trolley station in the actual case. No task ID
    # was available, so use this geometry only to exercise the matching.
    def frame(lock, hint=None, across=-1.19, along=3.61, height=6.287, landed=1):
        nonlocal stamp
        stamp += 500
        u = deck.origin-deck.boxes[140186][1]-along
        wx = base['x']+deck.c*u-deck.s*across
        wy = base['y']+deck.s*u+deck.c*across
        station = C*wx+S*wy+.1228
        encoder = C*wy-S*wx-754.175+31.7
        qc = dict(kind='qc',model='QC',name='H103',yaw=0.,good=True,
                  x=C*station-S*754.175,y=S*station+C*754.175,info=dict(positionReceived=stamp),
                  plc=dict(received=stamp,values=dict(SOP_MTROLLEYPOS=encoder,SOP_MHOISTPOS=height*1000,
                  SOP_MHSPREADERLOCKSEA=lock,SOP_MHSPREADERLANDEDSEA=landed,SOP_MHSPREADERSIZESEA=40)))
        row = layer.survey.register(qc)
        vessel = dict(base,info=dict(base['info'],tasksUpdated=stamp,liftHints={'H103':hint} if hint else {}))
        layer.animate(stamp/1000)
        layer.apply([vessel,row],stamp/1000)
        assert not layer.failed_rigs and abs(row['motion']['encoder_m']-encoder)<.001
        return row['motion']

    def check(m):
        assert m['alignment']['slot']=='140186' and m['deck_contact']=='140186',m
        rig = layer.rigs['qc','H103']
        cache = UsdGeom.XformCache()
        contact = cache.GetLocalToWorldTransform(rig.hoist).Transform(Gf.Vec3d(0,0,-.05))
        assert Gf.IsClose(top,contact,.001),(top,contact)
        cables = cache.GetLocalToWorldTransform(rig.points.GetPrim())
        top_pins = [cables.Transform(Gf.Vec3d(p)) for p in rig.points.Get()[1::2]]
        suspension = sum(top_pins,Gf.Vec3d())/4
        assert abs((suspension[1]-top[1])*C-(suspension[0]-top[0])*S)<.001
        assert (suspension[0]-top[0])**2+(suspension[1]-top[1])**2 < 1.e-6
        if m['locked']:
            assert m['load_slots']==['140186'] and 140186 in deck.hidden
            box = next(iter(layer.stacks.held.values()))[0].GetAttr().GetPrim()
            bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(),['default','render']).ComputeWorldBound(box).ComputeAlignedRange()
            assert Gf.IsClose(bounds.GetMidpoint()+Gf.Vec3d(0,0,1.2955),top,.001)

    dsch = dict(type='DSCH',size=40,count=1,slot='140186')
    assert not frame(2,dict(dsch,slot='140184'))['alignment']
    assert not frame(2,dict(dsch,type='LOAD'))['alignment']
    assert not frame(2,across=0.)['alignment']
    assert not frame(2,height=top[2]+6.,landed=0)['alignment']
    for hint in (None,dsch):
        approaching = frame(2,hint)
        check(approaching)
        assert approaching['alignment']['pick_basis']==('instruction' if hint else 'geometry')
        assert approaching['alignment']['residual_m']<.001
        assert not deck.hidden
        check(frame(1,hint,landed=0))
        assert frame(2,hint)['last_release']['kind']=='returned'
        assert not deck.hidden
        # Clear the previous release's departure pose before a new lift.
        frame(2,height=top[2]+7.,landed=0)
    layer.close()
    assert not root.dirty
    print('Mixed bays: row 00, outer rows, pre-lock, lock, top pins, load and return passed')


if __name__=='__main__':
    mixed_bays()
    mixed_bays(direction='R')
    verify()
    verify_h103()
    verify_h105()
