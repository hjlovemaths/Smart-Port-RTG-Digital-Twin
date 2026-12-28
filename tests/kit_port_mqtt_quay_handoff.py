"""Offline replay of two Waisi discharge stops with Kit USD and no live connections."""
from pathlib import Path
import sys

from pxr import Gf, Sdf, Usd, UsdGeom

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'omniverse/scripts'), str(ROOT/'services')]
from port_mqtt_bridges import AXIS, QUAY_YAW
from port_mqtt_layer import GROUND, Layer, device_path, monitor_key
from port_mqtt_quay import CENTERS
from port_mqtt_stacks import HEIGHT
from port_mqtt_truck_slots import SEATS, SMALL
from port_mqtt_vessels import vessel_session
from port_mqtt_waisi import mask_demo_fleet


def world(u, v):
    a,b = AXIS
    return a*u-b*v, b*u+a*v


def replay(layer, start, *, aiv=False, landed=True, task='DSCH', height=None, speed=0.,
           repeat=False, other=False, expect=False, queue=0., central=False, platform=False,
           anonymous=False, bad_fix=False, tandem=False):
    if aiv:
        crane,name,model,lane = 'H101','H862','AIV',3
        station,trolley,raw_v,along = -639.57,33.03,754.61,-.16
        if central:
            station,trolley,raw_v,along = -156.62,32.41,754.08,.07
        height = 4200 if height is None else height
    else:
        crane,name,model,lane = 'H104','H451','ITK',6
        station,trolley,raw_v,along = -345.57,20.16,CENTERS[5],0.
        height = 6350 if height is None else height
    # The trolley's surveyed contact axis is 122.8 mm behind the QC root.
    qx,qy = world(station+.1228,754.175)
    center,floor = SEATS[model]
    # Reverse-heading vehicles have their +X axis opposite the quay axis.
    tx,ty = world(station+along+center,CENTERS[lane-1])
    rx,ry = world(station+along+center,raw_v)
    seat = Gf.Vec3d(*world(station+along,CENTERS[lane-1]),GROUND['vehicle']+floor)
    yaw = QUAY_YAW+180.
    if queue or anonymous or tandem:
        # Reconstruct the observed queue offset, without assigning a
        # vehicle from the neighboring stop to the active instruction.
        name,station,trolley,height,yaw = 'H370',-198.87,20.295,6499,QUAY_YAW
        qx,qy = world(station+.1228,754.175)
        tx,ty = world(station+6.46,CENTERS[5])
        rx,ry = world(station+6.46-queue,740.91)
        seat = Gf.Vec3d(*world(station+6.46+center+SMALL['rear'],CENTERS[5]),GROUND['vehicle']+floor)
        if anonymous:
            name,height,trolley = 'H334',6530,20.45
            tx,ty = world(station+5.12,CENTERS[5])
            rx,ry = world(station+5.12,735. if bad_fix else 743.)
            seat = Gf.Vec3d(*world(station+5.12+center+SMALL['rear'],CENTERS[5]),GROUND['vehicle']+floor)
        if tandem:
            name,height,trolley = 'H384',6519,20.08
            tx,ty = world(station-2.20,CENTERS[5])
            rx,ry = world(station-2.20,740.30)
            seat = Gf.Vec3d(*world(station-2.20+center+SMALL['front'],CENTERS[5]),GROUND['vehicle']+floor)
    feet = 20 if queue or anonymous or tandem else 40
    now = start
    key = 'qc/'+crane
    root = device_path(dict(kind='vehicle',name=name))
    def tick(lock, contact, z, plc_stamp=None):
        nonlocal now
        now += .25
        t = int(now*1000)
        qc = dict(kind='qc',model='QC',name=crane,site='quay',x=qx,y=qy,yaw=QUAY_YAW,
                  good=True,info=dict(positionReceived=t),
                  plc=dict(received=plc_stamp or t,values=dict(
                      SOP_MHSPREADERLOCKSEA=lock,SOP_MHSPREADERLANDEDSEA=int(contact),
                      SOP_MHSPREADERSIZESEA=feet,SOP_MTROLLEYPOS=trolley,SOP_MHOISTPOS=z)))
        raw = dict(kind='vehicle',model=model,name=name,good=True,x=rx,y=ry,
                   yaw=yaw,timestamp=t,
                   info=dict(positionReceived=t,containerStamp=t,vehicleSpeed=speed,
                             withContainer='0',taskType=task,targetAreaCode='ANQU',taskId='T'),
                   display=dict(x=tx,y=ty,yaw=yaw,number=str(lane),source='nearest',
                                quay='sea' if lane<=3 else 'land'))
        if queue:
            raw['display']['spacing']=queue
        if anonymous or tandem:
            raw['info'].pop('taskId')
            raw['info']['positionSource']='monitor_realMsg'
        if task is None:
            raw['info'].pop('taskType')
        truck = layer.survey.register(raw,now)
        rows = [qc,truck]
        if other:
            rows.append(layer.survey.register(dict(raw,name='OTHER'),now))
        layer.animate(now)
        items = [dict(truck=name,platform=True)] if platform else []
        layer.apply(rows,now,{key:dict(model='QC',state='active' if platform else 'idle',
                                      updated=t,items=items,count=len(items))})
        assert not layer.failed_rigs and not truck.get('pin'), (crane,truck)
        m = qc['motion']
        assert m['state']=='live' and abs(m['hoist_m']-z/1000.)<.001
        assert abs(m['trolley_m']-(trolley-31.7))<.001
        return m,truck

    def check_deck(truck):
        assert name in layer.trucks.loads and truck['deck_load']['crane']==crane
        assert truck['deck_load']['size']==feet and not layer.stacks.held
        assert not truck['deck_load']['confirmed']  # withContainer still reads zero
        cargo = layer.stage.GetPrimAtPath(root+'/DeckLoad')
        assert cargo and UsdGeom.Imageable(cargo).ComputeVisibility()=='inherited'
        body = cargo.GetChild('CAD')
        assert body.IsA(UsdGeom.Mesh) and UsdGeom.Imageable(body).ComputeVisibility()=='inherited'
        assert monitor_key(layer.stage,str(body.GetPath()))=='vehicle/'+name
        cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(),['default','render'])
        box = cache.ComputeWorldBound(cargo).ComputeAlignedRange()
        assert Gf.IsClose(box.GetMidpoint(),seat+Gf.Vec3d(0.,0.,HEIGHT/2),.001), (seat,box)
        assert abs(box.GetMin()[2]-seat[2])<.001
        if tandem:
            assert truck['deck_load']['slot']=='front'
        elif queue or anonymous:
            assert truck['deck_load']['slot']=='rear'
        elif model=='ITK':
            locks = layer.stage.GetPrimAtPath(root+'/LiveDeckLocks')
            assert Gf.IsClose(UsdGeom.XformCache().GetLocalToWorldTransform(locks).ExtractTranslation(),
                              seat,.001)

    try:
        # One inbound lift, two independent seated samples, transition, unlock.
        tick(1,False,10000)
        tick(1,landed,height)
        stamp = int(now*1000)
        m,_ = tick(1,landed,height,stamp if repeat else None)
        assert len(layer.stacks.held)==1 and not layer.stage.GetPrimAtPath(root+'/DeckLoad')
        m,_ = tick(0,landed,height)
        assert len(layer.stacks.held)==1 and not layer.stage.GetPrimAtPath(root+'/DeckLoad')
        m,truck = tick(2,landed,height)
        event = m['last_release']
        assert event and event['kind']=='land' and not layer.stacks.held
        if not expect:
            assert not event.get('truck') and name not in layer.trucks.loads, (crane,event)
            assert 'OTHER' not in layer.trucks.loads and not truck.get('deck_load')
            assert not layer.stage.GetPrimAtPath(root+'/DeckLoad')
            return
        assert event.get('truck')==name, (crane,event,m)
        rig = layer.rigs['qc',crane]
        cache = UsdGeom.XformCache()
        frame = cache.GetLocalToWorldTransform(rig.points.GetPrim())
        ends = [frame.Transform(Gf.Vec3d(p)) for p in rig.points.Get()]
        for pins in (ends[::2],ends[1::2]):
            center_point = sum(pins,Gf.Vec3d())/4
            assert (center_point[0]-seat[0])**2+(center_point[1]-seat[1])**2 < 1.e-6
        check_deck(truck)
        # The vehicle may continue to broadcast DSCH / ANQU and zero load
        # for many independent reports before the yard leg is published.
        for _ in range(64):
            _,truck = tick(2,False,11000)
            check_deck(truck)
        if tandem:
            # H384 moved forward by 7.02 m before the second discharge.
            # Keep the first 20 ft load on the cab end of this same truck.
            tx,ty = world(station+4.82,CENTERS[5])
            rx,ry = world(station+4.82,739.86)
            trolley = 20.68
            tick(1,False,10000)
            for lock in (1,1,0,2):
                m,truck = tick(lock,True,6420)
            assert m['last_release']['truck']==name and truck['deck_load']['count']==2
            assert truck['deck_load']['slot']=='both' and not layer.stacks.held
            for child,slot in [('DeckLoad','front'),('SecondDeckLoad','rear')]:
                prim = layer.stage.GetPrimAtPath(root+'/'+child)
                assert UsdGeom.Imageable(prim).ComputeVisibility()=='inherited'
                assert abs(prim.GetAttribute('xformOp:translate').Get()[0]-center-SMALL[slot])<.001
    finally:
        # Reset the reused crane and truck between independent scenarios.
        layer.apply([],now+.25)
        layer.apply([],now+20.)


if __name__=='__main__':
    root = Sdf.Layer.FindOrOpen((ROOT/'omniverse/scenes/waisi.usda').as_posix())
    session = vessel_session()
    mask = mask_demo_fleet(session)
    stage = Usd.Stage.Open(root,session)
    layer = Layer(stage,smooth=True,high_rate=True,fleet_mask=mask)
    try:
        for n,options in enumerate((dict(landed=False),dict(task=None),dict(height=9000),
                                    dict(speed=1.),dict(repeat=True),dict(other=True))):
            replay(layer,100.+n*60,**options)
        print('QC: unlanded, missing operation, high, moving, repeated PLC and ambiguous stops rejected')
        replay(layer,500.,expect=True)
        print('H104/H451: lane 6, 6.350 m, 40 ft on visible lock deck after unlock and 64 empty reports')
        replay(layer,600.,aiv=True,expect=True)
        print('H101/H862: AIV lane 3, 4.200 m, GPS and painted lane matched through unlock')
        replay(layer,700.,aiv=True,central=True,expect=True)
        replay(layer,800.,queue=.76,expect=True)
        replay(layer,900.,queue=4.46)
        replay(layer,1000.,platform=True)
        replay(layer,1100.,anonymous=True,expect=True)
        replay(layer,1200.,anonymous=True,bad_fix=True)
        replay(layer,1300.,anonymous=True,repeat=True)
        replay(layer,1400.,anonymous=True,other=True)
        replay(layer,1500.,tandem=True,expect=True)
        print('H104/H334: no ID, 6.530 m, rear lock, conflicting fixes and repeated messages passed')
        print('Median, short rear lock, wire alignment, excessive spacing and platform exclusion passed')
    finally:
        layer.close()
    assert not root.dirty
