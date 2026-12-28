"""Offline H103 hold transfers in bay 06, independent panels and a new call."""
from pxr import Gf, Sdf, Usd, UsdGeom

from kit_port_mqtt_vessels import ROOT, ship, slot
from port_mqtt_layer import Layer, device_path
from port_mqtt_vessels import C, S, FRONT, vessel_session


def surface_heights(prim,x,y):
    mesh=UsdGeom.Mesh(prim)
    tf=UsdGeom.XformCache().GetLocalToWorldTransform(prim)
    pts=[tf.Transform(Gf.Vec3d(p)) for p in mesh.GetPointsAttr().Get()]
    ids=mesh.GetFaceVertexIndicesAttr().Get()
    offset=0
    for n in mesh.GetFaceVertexCountsAttr().Get():
        a=pts[ids[offset]]
        for k in range(1,n-1):
            b,c=pts[ids[offset+k]],pts[ids[offset+k+1]]
            e,f=b-a,c-a
            det=e[0]*f[1]-e[1]*f[0]
            if abs(det)<1e-9:
                continue
            u=((x-a[0])*f[1]-(y-a[1])*f[0])/det
            v=((y-a[1])*e[0]-(x-a[0])*e[1])/det
            if u>=-1e-7 and v>=-1e-7 and u+v<=1.0000001:
                yield a[2]+u*e[2]+v*f[2]
        offset+=n


def verify():
    root = Sdf.Layer.FindOrOpen((ROOT/'omniverse/scenes/waisi.usda').as_posix())
    stage = Usd.Stage.Open(root, vessel_session())
    layer = Layer(stage, smooth=True)
    vessel = ship('TEST',-346.,770.78,158.36,22.5)
    vessel['info'].update(scheduleId='1',cranes=['H103'],vslDeckmaxtiers=5,vslDeckmaxrows=9)
    vessel['structure'] = [dict(bayNo=i,vesselRowDTOs=[
        dict(rowNo=r,tierNum=9 if i<33 else 4,vesselHNum=5 if i<33 else 0)
        for r in range(9)]) for i in range(1,36,2)]
    vessel['slots'] = [slot(2,0,82)]
    vessel['plannedSlots'] = [dict(slot(6,r,t),crane='H103') for r in (0,5) for t in (6,82)]
    along = -346.+29.07-158.36*120/248
    qc = dict(kind='qc',model='QC',name='H103',good=True,yaw=331.6,
              x=C*along-S*754.175, y=S*along+C*754.175)
    center = FRONT+2+22.5/2-754.175+31.7
    stamp = 1000000
    path = device_path(vessel)
    water = stage.GetPrimAtPath('/World/Water')
    original_water = water.GetAttribute('points').Get()

    def frame(lock=2, height=15., landed=0, u=0.):
        nonlocal stamp
        stamp += 500
        vessel['info'].update(tasksUpdated=stamp)
        plc = dict(received=stamp,values=dict(
            SOP_MTROLLEYPOS=center-u,SOP_MHOISTPOS=height*1000,SOP_MHSPREADERLOCKSEA=lock,
            SOP_MHSPREADERLANDEDSEA=landed,SOP_MHSPREADERSIZESEA=40))
        row = layer.survey.register(dict(qc,info=dict(positionReceived=stamp),plc=plc))
        layer.animate(stamp/1000)
        layer.apply([row,vessel],stamp/1000)
        assert not layer.failed_rigs and row['motion']['state']=='live'
        return row['motion']

    def panels():
        inst = UsdGeom.PointInstancer.Get(stage,path+'/Vessel/Body/Hatches')
        return set(inst.GetInvisibleIdsAttr().Get() or ())

    def release(u):
        frame(1,12.,0,u)
        frame(1,-2.6,1,u)
        event = frame(2,-2.6,1,u)['last_release']
        assert event['kind']=='hold' and not event['slots']
        frame()
        assert vessel['info']['hatches'][0]['open'] and panels()
        assert vessel['info']['cutawayCount']==0

    frame()
    assert not panels() and not vessel['info']['hatches']
    deck = layer.vessels.cache[path]
    hold = path+'/Vessel/HoldContainers'
    assert not stage.GetPrimAtPath(hold)  # Queued tasks alone must not create stock.
    x = vessel['x']+deck.c*(deck.origin-deck.centers[6])
    y = vessel['y']+deck.s*(deck.origin-deck.centers[6])
    for prim in (water,stage.GetPrimAtPath('/World/WGQ_Distant_Estuary'),
                 stage.GetPrimAtPath(path+'/Vessel/Body/CAD/Hull/ContinuousTopsides')):
        assert not list(surface_heights(prim,x,y))
    floor = next(surface_heights(stage.GetPrimAtPath(path+'/Vessel/HoldLiner'),x,y))
    assert abs(floor-deck.hold_floor)<.001 and floor<-5.4
    assert next(surface_heights(stage.GetPrimAtPath(path+'/Vessel/LowerHull'),x,y))<floor
    assert list(surface_heights(water,x-S*24,y+C*24))
    # Deep encoder readings remain visible but cannot drive CAD below steel.
    for _ in range(18):
        low = frame(2,-19.)
    assert low['hoist_m']==-19. and abs(low['display_z']-floor)<.001,low
    frame()
    assert not panels() and not vessel['info']['hatches']
    release(0.)
    assert vessel['info']['holdEstimated']==1 and vessel['info']['holdRendered']==0
    assert list(UsdGeom.PointInstancer.Get(stage,hold).GetIdsAttr().Get())==[60008]
    mid = panels()
    assert vessel['info']['hatches'][0]['bay']==6
    release(-7.5)
    side = panels()-mid
    assert side and panels()==mid|side

    # A pickup from land, changed plan, same snapshot and a short berth gap
    # must not be mistaken for a close command.
    vessel['plannedSlots'] = vessel['plannedSlots']+[dict(slot(6,3,84),crane='H103')]
    frame()
    layer.apply([],stamp/1000+.2)
    assert water.GetAttribute('points').Get()==original_water and list(surface_heights(water,x,y))
    frame()
    assert panels()==mid|side
    assert vessel['info']['holdEstimated']==2
    frame(1,12.)
    z = vessel['info']['deckZ']+2.591
    frame(1,z,1)
    event = frame(2,z,1)['last_release']
    assert event['kind']=='deck' and event['slots']==['060082'],event
    frame()
    assert panels()==side and vessel['info']['hatches'][0]['open']
    # Existing inbound stock is not a closure event. It does require
    # visible support while there is no active cutaway into that hold.
    vessel['slots'] = vessel['slots']+[slot(6,5,82)]
    frame()
    state = vessel['info']['hatches'][0]
    assert state['open'] and state['supportRetained'] and not panels()
    vessel['slots'] = [vessel['slots'][0],dict(slot(6,5,82),loaded=True)]
    frame()
    state = vessel['info']['hatches'][0]
    assert not panels() and not state['open'] and state['reason']=='confirmed',state
    # A repeated observation from the same old catalogue cannot override
    # a subsequent entry, and a new schedule must start unknown.
    frame(2,-2.6,1,-7.5)
    vessel['layoutVersion']='refresh'
    frame()
    state = vessel['info']['hatches'][0]
    assert state['open'] and state['reason']=='entry' and state['supportRetained']
    assert not panels()
    vessel['info']['scheduleId']='2'
    vessel['slots']=[slot(6,0,2)]
    frame()
    assert not panels() and not vessel['info']['hatches']
    assert vessel['info']['holdRendered']==1 and vessel['info']['holdEstimated']==0
    assert list(UsdGeom.PointInstancer.Get(stage,hold).GetIdsAttr().Get())==[60002]
    for _ in range(18):
        low = frame(2,-19.)
    assert abs(low['display_z']-floor-2.591)<.001
    frame(2,floor+2.591,1)
    live=frame(1,floor+2.591,1)
    assert live['load_slots']==['060002'] and not stage.GetPrimAtPath(hold),live
    frame(2,floor+2.591,1)
    frame()
    assert list(UsdGeom.PointInstancer.Get(stage,hold).GetIdsAttr().Get())==[60002]
    assert vessel['info']['holdRendered']==1 and vessel['info']['holdEstimated']==0
    release(-7.5)
    assert vessel['info']['holdEstimated']==1
    vessel.update(layoutVersion='confirmed',slots=[slot(6,0,2),slot(6,5,8)])
    frame()
    assert vessel['info']['holdRendered']==2 and vessel['info']['holdEstimated']==0
    assert len(UsdGeom.PointInstancer.Get(stage,hold).GetIdsAttr().Get())==2
    assert not stage.GetPrimAtPath(path+'/Vessel/HoldObserved')
    layer.close()
    assert water.GetAttribute('points').Get()==original_water
    assert not root.dirty
    print('H103 bay 06: independent panels, lift-away, reconnect, deck/IECS close and call reset passed')


if __name__ == '__main__':
    verify()
