"""Offline H220 / 3C02 replay. Check the OTK deck and the actual four RTG pivots."""
import math

from pxr import Gf, Sdf, Usd, UsdGeom

from kit_port_mqtt_rtg_motion import ROOT, Layer, device_path, head_poses
from kit_port_mqtt_rtg_sizes import openings
from port_mqtt_layer import monitor_key
from port_mqtt_vessels import vessel_session


def verify():
    source = Sdf.Layer.FindOrOpen((ROOT/'omniverse/scenes/waisi.usda').as_posix())
    stage = Usd.Stage.Open(source, vessel_session())
    layer = Layer(stage, smooth=True)
    key = ('rtg','H220')
    crane = dict(kind='rtg', model='RTG', name=key[1], good=True, site='Yard_3C',
                 slot='3C2', reportedBay=2, alignedBay=2, x=88.37836972386263,
                 y=-108.57080013104378, yaw=327.91191191599864)
    vehicle = dict(kind='vehicle', model='OTK', name='TEST', good=True,
                   x=83.71377564973221, y=-116.01335794758546, yaw=327.9218103258446,
                   in_yard=True, number='3')
    path = device_path(vehicle)
    heading = math.radians(vehicle['yaw'])
    axis = Gf.Vec3d(math.cos(heading), math.sin(heading), 0.)
    origin = Gf.Vec3d(vehicle['x'], vehicle['y'], .06)
    now = 100.

    def frame(lock=1, height=372, landed=1, trolley=52, speed=0., distance=0.,
              size=2, age=0, reverse=False, neighbour=None, job=None, operation='16',
              running='0',source='monitor_realMsg'):
        nonlocal now
        now += .25
        stamp = round(now*1000)
        plc = dict(received=stamp, values=dict(ADDR_MTROLLEYPOS=trolley, ADDR_MHOISTPOS=height,
                   ADDR_MH_SPR_LOCK_SEA=lock, ADDR_MH_SPR_SIZE_SEA=size, ADDR_MH_SPR_LANDED_SEA=landed))
        row = dict(crane, plc=plc, timestamp=stamp, info=dict(positionReceived=stamp,
                   mgRunning=running, positionSource='monitor_realMsg'))
        truck = dict(vehicle, x=vehicle['x']+distance*axis[0], y=vehicle['y']+distance*axis[1],
                     yaw=(vehicle['yaw']+(180 if reverse else 0))%360, timestamp=stamp-age,
                     info=dict(positionReceived=stamp-age, positionSource=source,
                               vehicleSpeed=speed, taskType=operation))
        fleet = [truck,row]
        if neighbour is not None:
            fleet.append(dict(truck,name='OTHER',x=truck['x']+axis[0]*neighbour,
                              y=truck['y']+axis[1]*neighbour))
        tasks = {'rtg/H220':dict(state='active',model='RTG',updated=stamp,items=[job])} if job else {}
        layer.animate(now)
        layer.apply(fleet,now,tasks)
        assert not layer.failed_rigs and row['motion']['state']=='live'
        return row['motion'],truck

    def matrix(suffix=''):
        return UsdGeom.XformCache().GetLocalToWorldTransform(stage.GetPrimAtPath(path+suffix))

    def no_demo_boxes():
        cad = stage.GetPrimAtPath(path+'/CAD')
        assert cad.IsInstance()
        for number in ('201','202'):
            demo = stage.GetPrimAtPath(path+'/CAD/Body/truck/tn__aaa0ab9/tn__'+number+'_w43Yhf5YgNduS')
            assert not demo or not demo.IsActive(), 'A hidden but active CAD box can leak into Fabric'

    def deck_center():
        plate = stage.GetPrimAtPath(path+'/CAD/Body/truck/tn__aaa0ab9/tn___41_w4ktl2mu5WkSaVr1/Mesh')
        world = UsdGeom.XformCache().GetLocalToWorldTransform(plate)
        inverse = matrix().GetInverse()
        bounds = Gf.Range3d()
        for p in plate.GetAttribute('points').Get():
            bounds.UnionWith(inverse.Transform(world.Transform(Gf.Vec3d(p))))
        midpoint = bounds.GetMidpoint()
        top = Gf.Vec3d(midpoint[0],midpoint[1],bounds.GetMax()[2])
        assert Gf.IsClose(top,Gf.Vec3d(-2.08204,0.,1.181),.001)
        return matrix().Transform(top)

    def check_locks(bottom,feet=40):
        rig = layer.rigs[key]
        pivots = [p for p,_ in head_poses(stage,rig)]
        assert len(pivots)==4 and rig.size_ft==feet
        center = bottom+Gf.Vec3d(0.,0.,2.591)
        assert Gf.IsClose(sum(pivots,Gf.Vec3d(0))/4,center,.001)
        # Measure ISO slot centres in the stock mesh, not from the PLC length.
        for slot in openings(stage,feet):
            target = center+matrix().TransformDir(Gf.Vec3d(slot[1],-slot[0],0.))
            assert any(Gf.IsClose(target,p,.001) for p in pivots), (target,pivots)

    def check_chassis_locks(mode):
        # Compare the raised pins to the four lower corner holes on the
        # actual cargo mesh. The stowed cassettes must stay below the box.
        cad = stage.GetPrimAtPath(path+'/CAD')
        assert cad.IsInstance() and cad.GetVariantSet('deckLocks').GetVariantSelection()==mode
        load = stage.GetPrimAtPath(path+'/DeckLoad/CAD')
        floor,edge = load.GetAttribute('extent').Get()
        hole = Gf.Range3d()
        for p in load.GetAttribute('points').Get():
            if abs(p[2]-floor[2])<.0001 and 1.06<p[0]<1.2 and edge[1]-.176<p[1]<edge[1]-.01:
                hole.UnionWith(Gf.Vec3d(p))
        assert Gf.IsClose(hole.GetSize(),Gf.Vec3d(.0635,.124,0),1e-5)
        a,b,z = hole.GetMidpoint()
        holes = [Gf.Vec3d(i*a,j*b,z) for i in (-1,1) for j in (-1,1)]
        local = matrix('/DeckLoad/CAD').GetInverse()
        for lock in ('Front','Rear'):
            suffix = '/CAD/DeckLocks/'+lock+'/Hardware/Head'
            head = stage.GetPrimAtPath(path+suffix)
            points = head.GetAttribute('points').Get()
            transform = matrix(suffix)*local
            for sign in (-1,1):
                bounds = Gf.Range3d()
                for p in points:
                    if sign*p[0]>0:
                        bounds.UnionWith(transform.Transform(Gf.Vec3d(p)))
                mid = bounds.GetMidpoint()
                mid[2] = z
                match = min(holes,key=lambda h:(mid-h).GetLength())
                assert Gf.IsClose(mid,match,.001)
                holes.remove(match)
                assert bounds.GetSize()[0]<.0635 and bounds.GetSize()[1]<.124
        assert not holes
        stowed = cad.GetChild('DeckLocks').GetChild('Stowed')
        assert len(stowed.GetChildren())==4
        for pair in stowed.GetChildren():
            assert pair.GetChild('Hardware').GetChild('Head').GetAttribute('extent').Get()[1][2]<=0.

    # Replay the coordinates as rounded on the card, including the
    # reported heading, the stale direct channel and a 4.13 s monitor age.
    from port_mqtt_lanes import FleetTracks, LaneMap
    from waigaoqiao_iecs import LocalENU, shapefile_features
    project = LocalENU(121.6457,31.3348)
    lanes = LaneMap(shapefile_features(ROOT/'doc/map/iecs/lane_vector.shp'),project,yard=layer.yard)
    x,y = project((121.6465796,31.3337537))
    raw = dict(kind='vehicle',name='TEST',model='OTK',good=True,x=x,y=y,yaw=338.,
               timestamp=94710,lane_hint=('1000000424021335301','3',94710),
               info=dict(heading=112.,vehicleSpeed=0.,positionSource='monitor_realMsg',
                         positionReceived=95870,taskType='16'))
    FleetTracks().render([raw],lanes,now)
    assert raw['display']['yardHeading']==302.08 and raw['info']['heading']==112.
    observed = layer.survey.register(raw.copy(),now)
    rtg = dict(kind='rtg',name='H220',model='RTG',x=89.926,y=-107.203,yaw=328.02,
               slot='3C2',good=True,info=dict(mgRunning='0',positionSource='device_state',
               positionReceived=99800),timestamp=99700,plc=dict(received=99800,values=dict(
               ADDR_MTROLLEYPOS=52,ADDR_MHOISTPOS=372,ADDR_MH_SPR_LOCK_SEA=1,
               ADDR_MH_SPR_SIZE_SEA=2,ADDR_MH_SPR_LANDED_SEA=1)))
    registered = layer.survey.register(rtg,now,stock=layer.stacks,sample_time=now)
    layer.apply([registered,observed],now)
    assert registered['alignedBay']==2 and observed['number']=='3'
    assert (raw['x'],raw['y'],raw['yaw'])==(x,y,338.)
    # Check the world direction after deck registration against the actual
    # 3C02 lane paint, independently of the heading in the monitor card.
    paint = stage.GetPrimAtPath('/World/PortDirectionalArrows')
    lane = list(paint.GetAttribute('iecs:sourceIds').Get()).index('1030000421451318301')
    face = list(paint.GetAttribute('primvars:iecs:sourceIndex').Get()).index(lane)
    start = sum(paint.GetAttribute('faceVertexCounts').Get()[:face])
    vertices = paint.GetAttribute('faceVertexIndices').Get()[start:start+4]
    points = paint.GetAttribute('points').Get()
    a,b,c,d = (Gf.Vec3d(points[v]) for v in vertices)
    forward = UsdGeom.XformCache().GetLocalToWorldTransform(paint).TransformDir(c+d-a-b).GetNormalized()
    assert Gf.Dot(matrix().TransformDir(Gf.Vec3d(1.,0.,0.)),forward)>.99999
    assert observed['shift']==0 and abs(observed['deck_alignment']['along']-2.08)<.01
    assert observed['deck_load']['source']=='contact'
    check_locks(deck_center())
    check_chassis_locks('ISO40')
    layer.apply([],now+.1)

    # Even with the same task type, a passing or remote truck cannot dock.
    for options in (dict(speed=3.),dict(distance=9.),dict(age=8200),dict(running='1'),
                    dict(neighbour=0.),dict(neighbour=18.),dict(size=0),dict(size=45),
                    dict(job=dict(truck='OTHER',size='40')),
                    dict(job=dict(workflow='双箱吊',size='20*2'))):
        motion,truck = frame(**options)
        assert not motion.get('deck_vehicle') and not truck.get('deck_alignment')
        assert not stage.GetPrimAtPath(path+'/DeckLoad')
        no_demo_boxes()
    layer.apply([],now+.1)

    # The open 40 ft tool has landed on a single observed box.
    for _ in range(3):
        motion,truck = frame(age=4130)
    assert motion.get('deck_vehicle')=='TEST' and not motion['load'],motion
    assert truck['deck_alignment']['crane']=='H220' and not truck.get('pin')
    aligned = matrix().ExtractTranslation()
    delta = aligned-origin
    assert abs(Gf.Dot(delta,axis)-2.08043)<.001,delta
    assert abs(Gf.Dot(delta,Gf.Vec3d(-axis[1],axis[0],0.))-.0243)<.001,delta
    seat = deck_center()
    no_demo_boxes()
    assert not layer.stacks.held
    cargo = stage.GetPrimAtPath(path+'/DeckLoad')
    assert cargo and truck['deck_load']['size']==40
    assert monitor_key(stage,path+'/DeckLoad/CAD')=='vehicle/TEST'
    assert Gf.IsClose(matrix('/DeckLoad').ExtractTranslation(),seat,.02)
    assert truck['deck_load']['source']=='contact'
    assert truck['deck_alignment']['along']==2.08
    assert UsdGeom.Imageable(cargo).ComputeVisibility()=='inherited'
    assert cargo.GetChild('CAD').IsA(UsdGeom.Mesh)
    check_locks(seat)

    # Check that the deck load was taken, not duplicated by the fallback.
    motion,truck = frame(lock=2)
    assert motion['load'] and motion['display_size_ft']==40
    assert not truck.get('deck_load') and not stage.GetPrimAtPath(path+'/DeckLoad')
    assert 'TEST' not in layer.trucks.loads and len(layer.stacks.held)==1
    box = layer.drives[key].load
    assert box in layer.stacks.held and abs(box.length-12.192)<.01
    carried = layer.stacks.held[box][0].GetAttr().GetPrim()
    assert monitor_key(stage,str(carried.GetPath()))=='rtg/H220'
    assert UsdGeom.Imageable(carried).ComputeVisibility()=='inherited'
    check_locks(seat)

    # Once the trolley leaves, telemetry remains at the original stopped fix.
    # A parked OTK must not slide back two metres or respawn its old load.
    for trolley in (52,52,52,52,430,430,430,430):
        motion,truck = frame(lock=2,height=1050,landed=2,trolley=trolley)
        layer.animate(now+.12)
        assert not stage.GetPrimAtPath(path+'/DeckLoad') and not truck.get('deck_load')
        assert len(layer.stacks.held)==1 and layer.drives[key].load is box
        assert Gf.IsClose(matrix().ExtractTranslation(),aligned,.02)
        no_demo_boxes()
    assert not motion.get('deck_vehicle')
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(),['default','render']).ComputeWorldBound(carried)
    assert bounds.ComputeAlignedRange().GetMin()[2]>seat[2]+2.591
    check_locks(bounds.ComputeAlignedRange().GetMidpoint()-Gf.Vec3d(0.,0.,2.591/2))

    # The correction is released along measured travel. There must be no
    # backwards jump at the first movement or a permanent offset downstream.
    previous = matrix().ExtractTranslation()
    for distance in (1.,3.,5.,9.,12.,14.):
        _,truck = frame(lock=2,height=1050,landed=2,trolley=430,speed=3.,distance=distance)
        layer.animate(now+.20)
        point = matrix().ExtractTranslation()
        assert Gf.Dot(point-previous,axis)>=-.001
        previous = point
        if distance<12.:
            assert truck['deck_alignment']['departing']
        else:
            assert not truck.get('deck_alignment')
    layer.animate(now+2.)
    assert Gf.IsClose(matrix().ExtractTranslation(),origin+axis*14.,.001)
    layer.apply([],now+2.2)
    now += 3.

    # A truck facing the other way uses its own cab axis. A pickup job
    # starts on an empty deck and only acquires the released 20 ft box.
    motion,truck = frame(reverse=True,operation='02',size=1,height=850,landed=2)
    assert not truck.get('deck_load') and -.99<truck['deck_alignment']['along']<-.97
    assert .97<Gf.Dot(matrix().ExtractTranslation()-origin,axis)<.99
    motion,truck = frame(lock=2,reverse=True,operation='02',size=1,height=850,landed=2)
    assert motion['load'] and not truck.get('deck_load')
    for _ in range(8):
        frame(lock=2,reverse=True,operation='02',size=1)
    motion,truck = frame(lock=1,reverse=True,operation='02',size=1)
    assert motion['yard_release'].get('truck')=='TEST' and not motion['load']
    assert truck['deck_load']['source']=='handoff' and truck['deck_load']['size']==20
    assert not layer.stacks.held
    assert truck['deck_load']['slot']=='front'
    front = deck_center()+matrix().TransformDir(Gf.Vec3d(3.066,0,0))
    assert Gf.IsClose(matrix('/DeckLoad').ExtractTranslation(),front,.001)
    check_locks(front,20)
    check_chassis_locks('ISO20Front')
    # A corrected truck report can relocate the small box to the rear.
    from port_mqtt_truck_slots import short_seat
    dock = layer.trucks.loads['TEST'].dock
    dock.center,dock.slot,dock.slot_source = short_seat('OTK',('rear','vehicle'))
    frame(reverse=True,operation='02',size=1,height=900,trolley=540,landed=2)
    check_chassis_locks('ISO20Rear')
    layer.close()
    assert not source.dirty
    print('H220 / 3C02: OTK registration, delay, four pivots, 20/40 ft transfers, conflicts and departure passed')


if __name__=='__main__':
    verify()
