"""Offline H242 / 24-62 handoff. Never connects to production."""
from pathlib import Path
import math
import sys

from pxr import Gf, Usd, UsdGeom

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'omniverse/scripts'))
from port_mqtt_layer import Layer, device_path, monitor_key


def verify():
    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    layer = Layer(stage,smooth=True)
    now = 100.
    key = 'rtg','H242'
    c = dict(kind='rtg',model='RTG',name=key[1],good=True,x=102.995,y=178.238,
             yaw=327.91011530636206,site='Yard_24',slot='2462',alignedBay=62)
    truck = dict(kind='vehicle',model='ITK',name='H393',good=True,x=97.852,y=171.852,
                 yaw=147.89,in_yard=True)
    path = device_path(truck)

    def frame(lock=1,height=405,landed=1,size=2,reading=46,vehicles=None,speed=0.,age=0,signal='0',task='T'):
        nonlocal now
        now += .25
        t = int(now*1000)
        plc = dict(received=t,values=dict(ADDR_MTROLLEYPOS=reading,ADDR_MHOISTPOS=height,
                ADDR_MH_SPR_LOCK_SEA=lock,ADDR_MH_SPR_SIZE_SEA=size,ADDR_MH_SPR_LANDED_SEA=landed))
        row = dict(c,plc=plc,info=dict(positionReceived=t,positionSource='monitor_realMsg'))
        trucks = [dict(v,timestamp=t-4000,info=dict(positionReceived=t-age,vehicleSpeed=speed,
                       taskId=task,withContainer=signal)) for v in ([truck] if vehicles is None else vehicles)]
        layer.animate(now)
        layer.apply(trucks+[row],now)
        assert not layer.failed_rigs
        return row['motion'],trucks

    def matrix(suffix):
        return UsdGeom.XformCache().GetLocalToWorldTransform(stage.GetPrimAtPath(path+suffix))

    def deck():
        return matrix('/CAD/Body/DeckLocks').ExtractTranslation()

    def carried():
        return stage.GetPrimAtPath(path+'/DeckLoad')

    def check_box():
        assert carried() and not layer.stacks.held
        assert monitor_key(stage,path+'/DeckLoad/CAD')=='vehicle/H393'
        assert carried().GetChild('CAD').IsA(UsdGeom.Mesh)
        assert not carried().GetChild('CAD').IsInstance()
        assert Gf.IsClose(matrix('/DeckLoad').ExtractTranslation(),deck(),1.e-5)
        mesh = carried().GetChild('CAD')
        relative = UsdGeom.BBoxCache(Usd.TimeCode.Default(),['default','render']).ComputeRelativeBound(
            mesh,stage.GetPrimAtPath(path)).ComputeAlignedRange()
        assert abs(relative.GetMin()[2]-1.3785)<.001
        assert abs(relative.GetMax()[0]-4.66165)<.002 and relative.GetMax()[0]<4.74

    m,_ = frame(2,900,2)
    assert m['deck_vehicle']=='H393' and m['load']=='estimated'
    m,_ = frame(2,421)
    rig = layer.rigs[key]
    tool = UsdGeom.XformCache().GetLocalToWorldTransform(rig.body.GetChild('Spreader')).Transform(rig.datum)
    assert Gf.IsClose(tool,deck()+Gf.Vec3d(0,0,2.591),.001)
    assert frame(0)[0]['load'] and not carried()
    m,vehicles = frame()
    assert m['yard_release']['truck']=='H393' and not m['load']
    assert vehicles[0]['deck_load']['size']==40 and not vehicles[0]['deck_load']['confirmed']
    check_box()
    # An ITK can stay at 0 when IECS changes from yard to waterside.
    # Reproduce the 13 s gap before departure, then a multi-minute haul.
    now += 13.
    frame(1,780,2,task='T2')
    check_box()
    # The first few empty packets must not erase the handoff. Lift and
    # drive away, including a rendered interpolation step.
    frame(1,620,2)
    moved = dict(truck,x=truck['x']-1.,yaw=149.)
    frame(1,800,2,reading=510,vehicles=[moved],speed=3.)
    layer.animate(now+.20)
    check_box()
    _,vs = frame(1,830,2,reading=510,vehicles=[moved],speed=3.,signal='1')
    assert vs[0]['deck_load']['confirmed']
    check_box()
    frame(1,830,2,reading=510,vehicles=[moved])
    assert not carried() and not layer.stacks.transferred
    # Stop 2.60 m from the centre, as on the H459 unlock. This is still
    # inside the unique long-box capture, with no later position needed.
    angle = math.radians(c['yaw'])
    off = dict(truck,x=c['x']+8.7588*math.sin(angle)+(2.6-1.43435)*math.cos(angle),
               y=c['y']-8.7588*math.cos(angle)+(2.6-1.43435)*math.sin(angle))
    m,_ = frame(2,vehicles=[off])
    assert 2.5 < m['deck_shift'] < 2.7
    assert frame(vehicles=[off])[0]['yard_release']['truck']=='H393'
    check_box()
    frame(vehicles=[off],signal='1')
    frame(vehicles=[off])
    assert not carried()
    # Unknown, stale, adjacent, ambiguous or passing trucks must not
    # inherit a container on a guessed ID.
    for options in (dict(vehicles=[]),dict(age=4000),dict(speed=3.),
                    dict(vehicles=[dict(truck,x=truck['x']+8)]),
                    dict(vehicles=[truck,dict(truck,name='H394')])):
        frame(2,**options)
        m,_ = frame(**options)
        assert 'truck' not in m['yard_release'] and not carried()
    frame(2)
    frame()
    check_box()
    assert frame(2)[0]['load'] and not carried() and len(layer.stacks.held)==1
    frame()
    check_box()
    now += 181.
    frame()
    assert not carried()
    # Vehicle positioning trails the PLC. A later stopped truck at the same
    # landing can be matched briefly, but not after the observation expires.
    frame(2,vehicles=[])
    event = frame(vehicles=[])[0]['yard_release']
    assert event['lane'] and 'truck' not in event
    for _ in range(16):
        frame(vehicles=[])
    m,_ = frame()
    assert m['yard_release']['truck']=='H393'
    check_box()
    paired_lanes(layer,now+1.)
    yard_entry(layer,now+300.)
    traffic(layer,now+350.)
    quay(layer,now+400.)
    quay_lane(layer,now+500.)
    observed_stop(layer,now+600.)
    layer.close()
    assert not stage.GetRootLayer().dirty
    print('H242: truck deck, cab clearance, transition, handoff, travel, pickup and expiry passed')


def paired_lanes(layer,now):
    # 24/25, bay 58. H428's real target was 255852. H328's arrived
    # instruction is simulated for this test; its original card wasn't open.
    def vehicle(name,x,y,task,pin=False):
        return dict(kind='vehicle',model='ITK',name=name,x=x,y=y,yaw=147.916,
                    good=not pin,number='2',in_yard=True,pin=pin,info=dict(
                    vehicleSpeed=0.,taskId=task,withContainer='0',taskType='LOAD',targetAreaCode='XQ2425'))
    right = vehicle('H328',76.755,177.636,'A',True)
    left = vehicle('H428',81.217,174.839,'B')
    def instruction(task,target,age=0.):
        return dict(model='ITK',state='active',reported=task,updated=(now-age)*1000,
                    items=[dict(id=task,stage='到达指定位置',target=target)])
    tasks={'vehicle/H428':instruction('B','255852'),'vehicle/H328':instruction('A','245813')}
    def tick(lock=1, data=None, speed=0., shift=0., task='A', area='XQ2425',reading=54,height=441):
        nonlocal now
        now += .25
        t = int(now*1000)
        trucks = [dict(v,info=dict(v['info'],positionReceived=t),timestamp=t) for v in (right,left)]
        r = trucks[0]
        if abs(shift)>25.:
            r.pop('pin',None)
            r.pop('in_yard',None)
        r['info'].update(taskId=task,targetAreaCode=area,vehicleSpeed=speed)
        r['x'] += math.cos(math.radians(r['yaw']))*shift
        r['y'] += math.sin(math.radians(r['yaw']))*shift
        plc = dict(received=t,values=dict(ADDR_MTROLLEYPOS=reading,ADDR_MHOISTPOS=height,
                ADDR_MH_SPR_LOCK_SEA=lock,ADDR_MH_SPR_SIZE_SEA=2,ADDR_MH_SPR_LANDED_SEA=1))
        crane = dict(kind='rtg',model='RTG',name='H242',good=True,x=91.985,y=185.142,
                     yaw=327.9101,site='Yard_24',slot='2458',alignedBay=58,plc=plc,
                     info=dict(positionReceived=t))
        layer.animate(now)
        layer.apply(trucks+[crane],now,data)
        assert not layer.failed_rigs
        return trucks,crane['motion']
    def deck(truck):
        prim = layer.stage.GetPrimAtPath(device_path(truck)+'/CAD/Body/DeckLocks')
        return UsdGeom.XformCache().GetLocalToWorldTransform(prim).ExtractTranslation()
    rows,_ = tick(data={})
    assert rows[0]['pin'] and not rows[0].get('work_lane')
    assert layer.work_lanes.task_requests(['rtg/H242'])==['rtg/H242','vehicle/H328','vehicle/H428']
    for invalid in (instruction('A','245813',13.),instruction('C','245813'),
                    instruction('A','246813'),instruction('A','105811')):
        rows,_ = tick(data={'vehicle/H328':invalid})
        assert not rows[0].get('work_lane')
    rows,_ = tick(data={'vehicle/H328':instruction('A','255852'), 'vehicle/H428':tasks['vehicle/H428']})
    assert not any(v.get('work_lane') for v in rows)
    rows,_ = tick(data=tasks,speed=2.)
    assert rows[0]['pin'] and rows[1]['work_lane']['block']=='25'
    stock = [dict(bay=58,row=1,level=i,containerSize='40',id='example'+str(i)) for i in (1,2,3)]
    layer.stacks.sync('24',stock)
    rows,m = tick(2,tasks,reading=1802,height=760)
    assert m['load']=='yard' and m['load_origin']['level']==3
    rows,m = tick(2,tasks)
    assert m['deck_vehicle']=='H328' and not rows[0].get('pin')
    assert not layer.stage.GetPrimAtPath(device_path(right)+'/Conflict')
    assert Gf.IsClose(deck(right),Gf.Vec3d(87.332,177.721,1.4385),.01)
    assert Gf.IsClose(deck(left),Gf.Vec3d(81.203,168.124,1.4385),.01)
    rows,m = tick()
    assert m['yard_release']['truck']=='H328'
    assert rows[0]['deck_load']['source']=='handoff' and 'deck_load' not in rows[1]
    before = layer.trucks.loads['H328'].box
    layer.stacks.sync('24',stock)
    assert 5813 in layer.stacks.yards['24'].hidden and before.id=='example3'
    mesh = layer.stage.GetPrimAtPath(device_path(right)+'/DeckLoad/CAD')
    assert UsdGeom.Imageable(mesh).ComputeVisibility()!='invisible'
    assert len(mesh.GetAttribute('points').Get())>100
    for _ in range(44):
        tick()
    rows,_ = tick(task='A2',area='ANQU')
    assert rows[0]['deck_load']['leg']=='outbound'
    rows,_ = tick(task='A2',area='ANQU',speed=1.1,shift=2.)
    layer.animate(now+.15)
    body = layer.stage.GetPrimAtPath(device_path(right)+'/DeckLoad')
    assert UsdGeom.Imageable(body).ComputeVisibility()!='invisible'
    assert Gf.IsClose(UsdGeom.XformCache().GetLocalToWorldTransform(body).ExtractTranslation(),
                      deck(right),1e-5)
    now += 220.
    rows,_ = tick(task='A2',area='ANQU',speed=4.,shift=50.)
    assert layer.trucks.loads['H328'].box is before and not rows[0].get('work_lane')
    rows,_ = tick(task='B2',area='XQ2425',speed=4.,shift=52.)
    assert not rows[0].get('deck_load') and before not in layer.stacks.transferred
    print('24/25: paired stops, rejected conflicts, moving deck, new trip ID and trip end passed')


def yard_entry(layer,now):
    """Replay the 2B entrance and an independent, verified arrival."""
    from port_mqtt_lanes import FleetTracks, LaneMap
    from waigaoqiao_iecs import LocalENU, shapefile_features
    lanes = LaneMap(shapefile_features(ROOT/'doc/map/iecs/lane_vector.shp'),
                    LocalENU(121.6457,31.3348),yard=layer.yard)
    fleet = FleetTracks()
    for i in range(6):
        now += .25
        stamp = round(1000*now)
        info = dict(positionSource='real_data',positionReceived=stamp,vehicleSpeed=9.09,
                    taskType='DSCH',taskId='T',targetAreaCode='XQ2P2Q',withContainer='0')
        raw = dict(name='H321',model='ITK',kind='vehicle',good=True,info=info,
                   timestamp=stamp,x=69.559-.847*i,y=-59.163+.531*i,yaw=147.89,
                   lane_hint=('1000000085351438301','1',stamp))
        fleet.render([raw],lanes,now)
        row = layer.survey.register(raw)
        layer.animate(now)
        layer.apply([row],now,{})
        assert row['number']=='1' and not row.get('pin') and not row.get('work_lane')
        root = layer.stage.GetPrimAtPath(device_path(row))
        if i:
            assert root.GetChild('DeckLoad') and row['deck_load']['source']=='route'
        for frame in range(5):
            layer.animate(now+frame*.04)
            pose = UsdGeom.XformCache().GetLocalToWorldTransform(root).ExtractTranslation()
            assert not layer.yard.overlaps(pose[0],pose[1],row['yaw'],*layer.yard.SIZE['ITK'])
    # Missing evidence at a crossing must suppress both vehicle and cargo.
    row = dict(row,x=69.559,y=-59.163,yaw=57.89)
    layer.apply([row],now+.25,{})
    assert row['pin'] and row['yardGuard']=='blocked'
    assert UsdGeom.Imageable(root.GetChild('CAD')).ComputeVisibility()=='invisible'
    cargo = root.GetChild('DeckLoad')
    assert not cargo or UsdGeom.Imageable(cargo).ComputeVisibility()=='invisible'
    # A recovered vehicle must not be sent to the opposite work lane by
    # the destination alone. It can dock on this side after task arrival.
    x,y,yaw,bays = layer.work_lanes.axes['24']
    a = math.radians(yaw)
    truck = dict(row,info=dict(info,vehicleSpeed=0.,targetAreaCode='XQ2425'),
                 yardGuard='unique',pin=False,yaw=yaw,
                 x=x+math.cos(a)*bays[58],y=y+math.sin(a)*bays[58])
    def arrived(target):
        job = dict(model='ITK',state='active',reported='T',updated=stamp,
                   items=[dict(id='T',stage='到达指定位置',target=target)])
        return layer.work_lanes._match(truck,{'vehicle/H321':job},now,[])
    assert not arrived('255852') and arrived('245813').block=='24'
    layer.apply([],now+.5)
    print('H321: 2B entry, moving CAD and load, unresolved point and verified arrival passed')


def traffic(layer,now):
    def tick(signal='0',operation='LOAD',target='ANQU',model='ITK',dt=.4,task='T',size=None):
        nonlocal now
        now += dt
        t = int(now*1000)
        # Use the actual 2B entrance lane. (120,300) falls inside a stack.
        row = dict(kind='vehicle',model=model,name='V1',good=True,x=72.44,y=-54.57,yaw=147.91,timestamp=t,
                   info=dict(positionReceived=t,vehicleSpeed=4.,withContainer=signal,
                             taskId=task,taskType=operation,targetAreaCode=target))
        tasks = {'vehicle/V1':dict(model=model,state='active',reported=task,updated=t,
                                  items=[dict(id=task,size=size)])} if size else None
        layer.apply([row],now,tasks)
        return row.get('deck_load')
    assert not tick() and not tick(dt=0.)
    load = tick()
    assert load['source']=='route' and load['estimated_size'] and not load['confirmed']
    assert tick(size='20')['size']==20
    assert not tick(target='XQ2425',task='next')
    assert not tick(operation='DSCH') and not tick(operation='DSCH')
    assert not tick(operation='DSCH',target='XQ2425')
    assert tick(operation='DSCH',target='XQ2425')['leg']=='inbound'
    assert tick(signal=None,operation=None,task=None)
    assert not tick(signal=None,operation=None,task=None,dt=13.)
    assert not tick(model='AIV') and not tick(model='AIV')
    load = tick(model='AIV',signal='1')
    assert load['source']=='vehicle' and load['confirmed']
    assert not tick(model='AIV')
    assert not tick(model='OTK',signal='1')
    assert not layer.stacks.held
    print('Fleet: cold start, size update, loaded and empty legs, AIV, dropouts and expiry passed')


def quay(layer,now):
    def tick(lock,truck=False,dx=.88,dy=-.45,speed=0.,age=0,reverse=False,other=False,
             trolley=0.,height=4.03,**flags):
        nonlocal now
        now += .25
        t = int(now*1000)
        # Keep the synthetic rail axes on the Waisi deck, not over the river.
        qc = dict(kind='qc',name='H105',model='QC',good=True,site='quay',x=358.7,y=663.4,yaw=0.,
                  info=dict(positionReceived=t),plc=dict(received=t,values=dict(
                  SOP_MHSPREADERLOCKSEA=lock,SOP_MHSPREADERSIZESEA=40,
                  SOP_MHSPREADERLANDEDSEA=1,SOP_MHOISTPOS=height*1000,SOP_MTROLLEYPOS=31.7+trolley)))
        rows = [qc]
        if truck:
            v = dict(kind='vehicle',model='ITK',name='H459',good=True,
                     x=x+dx+(-1.43435 if reverse else 1.43435),y=y+trolley+dy,yaw=180. if reverse else 0.,
                     quay='land',info=dict(positionReceived=t-age,vehicleSpeed=speed,withContainer='0',
                                           taskId='T',taskType='LOAD',targetAreaCode='ANQU'),**flags)
            rows.append(v)
            if other:
                rows.append(dict(v,name='H314'))
        layer.animate(now)
        layer.apply(rows,now)
        assert not layer.failed_rigs
        m = qc['motion']
        rig = layer.rigs['qc','H105']
        cache = UsdGeom.XformCache()
        tool = cache.GetLocalToWorldTransform(rig.hoist).Transform(Gf.Vec3d(0,0,-.05))
        assert Gf.IsClose(tool,Gf.Vec3d(m['contact_x'],m['contact_y'],m['display_z']),.001)
        if m.get('alignment'):
            assert m['alignment']['truck']==m['deck_vehicle']=='H459'
            assert v['deck_alignment']['tool'] and v['deck_alignment']['crane']=='H105'
            assert abs(v['x']-x-dx-(-1.43435 if reverse else 1.43435))<.001 and v['y']==y+trolley+dy
            prim = layer.stage.GetPrimAtPath(device_path(v)+'/CAD/Body/DeckLocks')
            locks = cache.GetLocalToWorldTransform(prim).ExtractTranslation()
            assert Gf.IsClose(tool,locks+Gf.Vec3d(0,0,2.591),.001),(tool,locks)
            assert abs(tool[0]-x-dx)<.001 and abs(tool[1]-y-trolley-dy)<.001
            assert abs(m['trolley_m']-trolley)<.001 and abs(m['hoist_m']-height)<.001
        return qc['motion']
    m = tick(2)
    x,y = m['contact_x'],m['contact_y']
    for invalid in (dict(dx=14.37,dy=-9.97),dict(speed=1.),dict(age=4000),dict(dy=3.5),
                    dict(changing=True),dict(spacing=True),dict(other=True)):
        assert not tick(2,True,**invalid).get('alignment')
    assert tick(2,True,reverse=True)['alignment']['truck']=='H459'
    assert tick(2,True)['alignment']['truck']=='H459'
    assert 'H459' in layer.trucks.loads
    assert tick(1,True)['alignment']['truck']=='H459'
    assert 'H459' not in layer.trucks.loads and len(layer.stacks.held)==1
    tick(1,True)
    assert 'H459' not in layer.trucks.loads
    m = tick(2,True)
    assert m['last_release']['truck']=='H459' and not layer.stacks.held
    assert layer.trucks.loads['H459'].dock.crane=='H105'
    m=tick(2,True,speed=1.)
    assert not m['alignment'] and abs(m['contact_x']-x)<.001 and abs(m['contact_y']-y)<.001
    # An active instruction with the same slot assigned to another QC
    # must not let a nearby truck become H105's contact.
    t = int(now*1000)
    task = dict(model='ITK',reported='T',state='active',updated=t,items=[dict(id='T',target='100484')])
    ship = dict(kind='ship',model='SHIP',info={},plannedSlots=[dict(crane='H104',bay=10,row=4,tier=84)])
    truck = layer.trucks.trucks['H459']
    truck['info']['vehicleSpeed']=0.
    qc = layer.drives['qc','H105'].row
    layer.trucks.begin([ship,truck],now,{'vehicle/H459':task})
    assert not layer.trucks.quay_dock(qc,x,y,1.,0.,40) and not layer.trucks.claims
    ship['plannedSlots'][0]['crane']='H105'
    layer.trucks.begin([ship,truck],now,{'vehicle/H459':task})
    assert layer.trucks.quay_dock(qc,x,y,1.,0.,40).name=='H459'
    # H105, 17:29:20. Replay the measured offset in the local rail frame.
    contact = dict(dx=.501,dy=.04,trolley=6.75,height=3.964,reverse=True)
    for lock in (1,0,2):
        m = tick(lock,True,**contact)
        assert m['alignment']==dict(truck='H459',along=.501,across=.04)
    assert m['last_release']['truck']=='H459' and not layer.stacks.held
    print('QC: land pickup, delayed signals and truck release passed')


def quay_lane(layer, now):
    """Reconstruct one lane of disagreement on H103's surveyed rail."""
    from port_mqtt_bridges import AXIS,QUAY_YAW
    from port_mqtt_quay import CENTERS
    a,b = AXIS
    def world(u,v):
        return a*u-b*v,b*u+a*v
    x,y = world(-372.28,754.175)
    def tick(lock,truck=None,assigned=None,age=0,ambiguous=False,speed=0.,height=4.03):
        nonlocal now
        now += .25
        stamp = int(now*1000)
        qc = dict(kind='qc',name='H103',model='QC',site='quay',x=x,y=y,yaw=QUAY_YAW,good=True,
                  info=dict(positionReceived=stamp),plc=dict(received=stamp,values=dict(
                  SOP_MHSPREADERLOCKSEA=lock,SOP_MHSPREADERSIZESEA=40,
                  SOP_MHSPREADERLANDEDSEA=int(height<4.2),SOP_MHOISTPOS=height*1000,
                  SOP_MTROLLEYPOS=31.7+CENTERS[1]-754.175)))
        tasks = {}
        if assigned:
            tasks['qc/H103'] = dict(model='QC',state='active',updated=stamp-age,
                count=2 if ambiguous else 1,items=[dict(truck=assigned,truckModel='ITK',size='40')])
        rows = [qc]
        if truck:
            rows.append(dict(truck,info=dict(positionReceived=stamp,vehicleSpeed=speed,
                        withContainer='0',taskType='DSCH',targetAreaCode='ANQU')))
        layer.animate(now)
        layer.apply(rows,now,tasks)
        assert not layer.failed_rigs
        return qc['motion']
    m = tick(2)
    tx,ty = m['contact_x']-1.43435*a-3.5*b,m['contact_y']-1.43435*b+3.5*a
    truck = dict(kind='vehicle',model='ITK',name='H363',good=True,x=tx,y=ty,
                 yaw=QUAY_YAW+180.,quay='sea',number='1')
    for kwargs in ({},dict(assigned='H436'),dict(assigned='H363',age=13000),
                   dict(assigned='H363',ambiguous=True),dict(assigned='H363',speed=1.)):
        assert not tick(2,truck,**kwargs).get('alignment')
    assert not tick(2,truck,height=9.).get('alignment')
    assert 'qc/H103' in layer.inferred.requests
    for lock in (1,1,2):
        m = tick(lock,truck,'H363')
        assert m['deck_vehicle']=='H363' and abs(m['alignment']['across']-3.5)<.001
        cache = UsdGeom.XformCache()
        tool = cache.GetLocalToWorldTransform(layer.rigs['qc','H103'].hoist).Transform(Gf.Vec3d(0,0,-.05))
        suffix = '/LiveDeckLocks' if layer.high_rate else '/CAD/Body/DeckLocks'
        deck = layer.stage.GetPrimAtPath(device_path(truck)+suffix)
        locks = cache.GetLocalToWorldTransform(deck).ExtractTranslation()
        assert Gf.IsClose(tool,locks+Gf.Vec3d(0,0,2.591),.001),(tool,locks)
        assert abs(m['trolley_m']-(CENTERS[1]-754.175))<.001
    assert m['last_release']['truck']=='H363'
    print('H103/H363: one-lane offset, instruction guards, physical deck locks and release passed')


def observed_stop(layer, now):
    """H103 2026-12-25, idle task endpoint, observed transverse fix and painted lane."""
    from port_mqtt_bridges import AXIS,QUAY_YAW,local
    from port_mqtt_quay import CENTERS
    a,b = AXIS
    u = local(34.86585732959906,847.2473141279798)[0]+.1228
    x,y = u*a-754.175*b,u*b+754.175*a
    tx,ty = 35.20140064389432,850.0113663570786
    lane,reading,name = 1,39.399,'H378'
    def tick(lock, operation, height, *, area='ANQU',shift=1.50,other=False,speed=0.,size=40):
        nonlocal now
        now += .25
        t = int(now*1000)
        qc = dict(kind='qc',model='QC',name='H103',site='quay',good=True,x=x,y=y,yaw=QUAY_YAW,
                  info=dict(positionReceived=t),plc=dict(received=t,values=dict(
                  SOP_MHSPREADERLOCKSEA=lock,SOP_MHSPREADERSIZESEA=size,
                  SOP_MHSPREADERLANDEDSEA=int(height<4.5),SOP_MHOISTPOS=height*1000,SOP_MTROLLEYPOS=reading)))
        raw = dict(kind='vehicle',model='ITK',name=name,good=True,x=tx+b*shift,y=ty-a*shift,
                   yaw=151.6017,info=dict(positionReceived=t,vehicleSpeed=speed,taskType=operation,
                   targetAreaCode=area,withContainer='0',taskId='T'),
                   display=dict(x=tx,y=ty,yaw=151.6017,number=str(lane),quay='sea' if lane<=3 else 'land',source='nearest'))
        truck = layer.survey.register(raw,now)
        rows = [qc,truck]
        if other:
            rows.append(dict(truck,name='H379',number='2',x=tx+3.5*b,y=ty-3.5*a))
        layer.animate(now)
        layer.apply(rows,now,{'qc/H103':dict(state='idle',model='QC',updated=t,items=[],count=0)})
        assert not layer.failed_rigs
        m = qc['motion']
        if m.get('alignment'):
            rig = layer.rigs['qc','H103']
            cache = UsdGeom.XformCache()
            mat = cache.GetLocalToWorldTransform(rig.points.GetPrim())
            rope = [mat.Transform(Gf.Vec3d(p)) for p in rig.points.Get()]
            top = sum(rope[1::2],Gf.Vec3d())/4
            bottom = sum(rope[::2],Gf.Vec3d())/4
            tool = cache.GetLocalToWorldTransform(rig.hoist).Transform(Gf.Vec3d(0,0,-.05))
            path = device_path(truck)+('/LiveDeckLocks' if layer.high_rate else '/CAD/Body/DeckLocks')
            locks = cache.GetLocalToWorldTransform(layer.stage.GetPrimAtPath(path)).ExtractTranslation()
            assert abs(local(*top[:2])[1]-CENTERS[lane-1]) < .001
            assert math.dist(tool[:2],bottom[:2]) < .001
            assert math.dist(tool[:2],locks[:2]) < .001 and m['deck_residual_m'] < .001
            assert abs(m['trolley_m']-(reading-31.7))<.0001
            for box,_,_ in layer.drives['qc','H103'].quay.loads:
                assert math.dist(layer.stacks.poses[box][:2],locks[:2]) < .001
        return m
    for options in (dict(shift=0.),dict(area='XQS1SA'),dict(speed=1.)):
        assert not tick(2,'DSCH',6.,**options).get('alignment')
    assert not tick(1,'DSCH',6.,other=True).get('alignment')
    assert tick(1,'DSCH',6.)['deck_basis']=='measured_stop'
    assert tick(1,'DSCH',4.423,size=0)['deck_vehicle']=='H378'
    assert tick(2,'DSCH',4.423,area='XQS1SA')['last_release']['truck']=='H378'
    assert 'H378' in layer.trucks.loads
    tick(2,'LOAD',10.)
    assert tick(2,'LOAD',4.03)['deck_basis']=='measured_stop'
    assert tick(1,'LOAD',4.03)['deck_vehicle']=='H378'
    assert 'H378' not in layer.trucks.loads
    print('H103/H378: discharge and reload, trolley suspension, ropes, hoist and deck within 1 mm')
    # Mirror the observed offset on the other painted lanes, always on
    # the same side of the central reservation. Use separate vehicle IDs.
    station = local(tx,ty)[0]
    for lane in range(2,7):
        name = 'T%02d'%lane
        center = CENTERS[lane-1]
        sign = -1 if lane in (3,4,6) else 1
        tx,ty = station*a-center*b,station*b+center*a
        reading = 31.7+center-754.175-sign*2.591
        shift = sign*1.50
        tick(1,'DSCH',10.,shift=shift)
        assert tick(1,'DSCH',4.423,shift=shift)['deck_vehicle']==name
        assert tick(2,'DSCH',4.423,shift=shift)['last_release']['truck']==name
        tick(2,'LOAD',10.,shift=shift)
        assert tick(2,'LOAD',4.03,shift=shift)['deck_lane']==str(lane)
        assert tick(1,'LOAD',4.03,shift=shift)['deck_vehicle']==name
        assert name not in layer.trucks.loads
    print('QC lanes 1-6: both handoff directions passed')


if __name__=='__main__':
    verify()
