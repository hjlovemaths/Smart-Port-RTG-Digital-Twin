"""Exercise front/rear selection from task, monitor, landing and revision in USD."""
from pxr import Sdf, Usd, UsdGeom, Gf
import math
from kit_port_mqtt_vessels import ROOT
from port_mqtt_vessels import vessel_session
from port_mqtt_layer import Layer, device_path
from port_mqtt_truck_slots import SEATS
from truck_deck_layout import SHORT_SLOT_OFFSET


def verify():
    root = Sdf.Layer.FindOrOpen((ROOT/'omniverse/scenes/waisi.usda').as_posix())
    stage = Usd.Stage.Open(root,vessel_session())
    layer = Layer(stage,smooth=True)
    stamp = 100000

    def frame(model='ITK',target='front',signal='0',location=None,angle=147.91,size='20',
              *,second=None,step=400,stage_name='已发车',age=0):
        nonlocal stamp
        stamp+=step
        truck = dict(model=model,name='TEST',kind='vehicle',x=72.44,y=-54.57,yaw=angle,good=True,
                     timestamp=stamp,info=dict(positionReceived=stamp,vehicleSpeed=2.,withContainer=signal,
                                               taskId='T',taskType='LOAD',targetAreaCode='ANQU'))
        if location is not None:
            truck['info'].update(containerLocation=location,containerStamp=stamp)
        item = dict(id='T',size=size,stage=stage_name)
        if second:
            item['secondSize']=second
        if target:
            item['deckSlot'] = target
        task = dict(model=model,state='active',updated=stamp-age,reported='T',items=[item])
        layer.animate(stamp/1000)
        layer.apply([truck],stamp/1000,{'vehicle/TEST':task} if model=='ITK' and size else {})
        return truck

    def check(truck,end,source):
        assert truck['deck_load']['slot']==end and truck['deck_load']['slot_source']==source,truck
        if truck['model']=='ITK':
            cad = stage.GetPrimAtPath(device_path(truck)+'/CAD')
            assert cad.GetVariantSet('deckLocks').GetVariantSelection() == 'ISO20'+end.title()
        deck = stage.GetPrimAtPath(device_path(truck)+'/DeckLoad')
        center,floor = SEATS[truck['model']]
        delta = SHORT_SLOT_OFFSET if end=='front' else -SHORT_SLOT_OFFSET
        p = UsdGeom.Xformable(deck).GetLocalTransformation().ExtractTranslation()
        assert Gf.IsClose(p,Gf.Vec3d(center+delta,0.,floor),1e-5)
        assert truck['deck_load']['size']==20
        assert sum(c.GetName()=='DeckLoad' for c in deck.GetParent().GetChildren())==1

    assert not frame().get('deck_load')
    loaded = frame()
    check(loaded,'front','task')
    # An unchanged load must still populate fresh UI rows without a USD lookup.
    again = dict(loaded)
    del again['deck_load']
    layer.trucks.render(again, None)
    assert again['deck_load'] == loaded['deck_load']
    check(frame(location=2,signal='1'),'rear','vehicle')
    check(frame(location=1,signal='1'),'front','vehicle')
    layer.apply([],stamp/1000+.1)
    layer.apply([],stamp/1000+16.)
    stamp+=17000
    frame(target=None)
    check(frame(target=None),'front','default')
    check(frame(target='rear'),'rear','task')
    layer.apply([],stamp/1000+.1)
    layer.apply([],stamp/1000+16.)
    stamp+=17000
    check(frame('AIV',location=2,signal='1',angle=327.91),'rear','vehicle')
    check(frame('AIV',location=1,signal='1',angle=327.91),'front','vehicle')
    assert not frame('AIV',location=0,signal='0',angle=327.91).get('deck_load')
    layer.apply([],stamp/1000+.1)
    layer.apply([],stamp/1000+16.)
    stamp+=17000
    # An explicit two-box instruction gets a separate mesh on each end.
    pair = frame(target=None,signal='1',location=3,size='20*2')
    assert pair['deck_load']['slot']=='both' and pair['deck_load']['count']==2
    path = device_path(pair)
    assert stage.GetPrimAtPath(path+'/CAD').GetVariantSet('deckLocks').GetVariantSelection()=='ISO20Twin'
    for child,sign in [('DeckLoad',1),('SecondDeckLoad',-1)]:
        body=stage.GetPrimAtPath(path+'/'+child)
        assert abs(body.GetAttribute('xformOp:translate').Get()[0]-SEATS['ITK'][0]-sign*SHORT_SLOT_OFFSET)<.001
    # A later vehicle update confirms just the rear box.
    check(frame(target=None,signal='1',location=2),'rear','vehicle')
    assert not stage.GetPrimAtPath(path+'/SecondDeckLoad')
    # The first report only describes the rear box. A task can arrive
    # before the next position update, including separate size fields.
    first = layer.trucks.loads['TEST'].box
    pair = frame(target=None,signal='1',location=2,second='20',step=0)
    assert pair['deck_load']['count']==2 and layer.trucks.loads['TEST'].box is first
    assert layer.trucks.second['TEST'].dock.slot=='front'
    assert frame(signal='1',location=2,size=None)['deck_load']['count']==2
    for child in ('DeckLoad','SecondDeckLoad'):
        mesh = stage.GetPrimAtPath(path+'/'+child+'/CAD')
        assert UsdGeom.Imageable(mesh).ComputeVisibility()!='invisible'
        assert len(mesh.GetAttribute('points').Get())>100
    dock=layer.trucks.second['TEST'].dock
    lift=layer.trucks.take(dock,dock.floor+2.591,20)
    assert lift
    layer.stacks.discard(lift)
    # The same twin task can remain active throughout two individual pickups.
    remaining=frame(target=None,signal='1',location=1,size='20*2')
    assert remaining['deck_load']['slot']=='rear' and not stage.GetPrimAtPath(path+'/SecondDeckLoad')
    assert layer.trucks.loads['TEST'].box is first
    layer.trucks.forget('TEST')
    assert not frame(size='20*2',stage_name='待装车').get('deck_load')
    assert not frame(size=None).get('deck_load')
    assert frame(size=None)['deck_load']['estimated_size']
    assert layer.trucks.cargo_request([],stamp/1000)=='vehicle/TEST'
    assert layer.trucks.cargo_request(['vehicle/TEST'],stamp/1000) is None
    assert frame(size='20*2',age=13000)['deck_load']['estimated_size']
    assert frame(target=None,size='20*2')['deck_load']['count']==2
    assert layer.trucks.cargo_request([],stamp/1000) is None
    # Consecutive single transfers to opposite slots must not replace the
    # first load, and a pickup can remove either one without duplicating it.
    from port_mqtt_truck_cargo import Dock
    layer.trucks.forget('TEST')
    center,floor=SEATS['ITK']
    floor+=.06
    locks=[]
    for label,sign in [('rear',-1),('front',1)]:
        dock=Dock('TEST',center+sign*SHORT_SLOT_OFFSET,floor,.2,0.,'H242',
                  slot=label,slot_source='crane')
        locks.append(dock)
        box=layer.stacks.fallback(6.058)
        assert layer.trucks.place(dock,box,stamp,floor+2.591)
        if label=='rear':
            # A pending second landing was reported after the first PLC release.
            assert frame(target=None,size='20*2')['deck_load']['count']==2
            assert layer.trucks.loads['TEST'].box is box
            assert layer.trucks.second['TEST'].dock.slot=='front'
        else:
            assert layer.trucks.second['TEST'].box is box
    assert len(layer.stacks.transferred)==2
    assert layer.trucks.at(locks[1]).dock.slot=='front'
    lift=layer.trucks.take(locks[1],floor+2.591,20)
    assert lift and layer.trucks.loads['TEST'].dock.slot=='rear'
    assert len(layer.stacks.transferred)==1 and not layer.trucks.second
    layer.stacks.discard(lift)
    lift=layer.trucks.take(locks[0],floor+2.591,20)
    assert lift and not layer.stacks.transferred and not layer.trucks.loads
    layer.stacks.discard(lift)
    layer.apply([],stamp/1000+.1)
    layer.apply([],stamp/1000+16.)
    stamp+=17000
    # RTG handoff. The truck faces the opposite direction to the crane.
    # Neither tray centre nor cab location is the container centre.
    crane = dict(kind='rtg',model='RTG',name='H242',good=True,x=102.995,y=178.238,
                 yaw=327.91011530636206,site='Yard_24',slot='2462',alignedBay=62)
    a = math.radians(crane['yaw'])
    c,s = math.cos(a),math.sin(a)
    for end,sign in [('rear',-1),('front',1)]:
        name = 'ITK_'+end
        seat = SEATS['ITK'][0]+sign*SHORT_SLOT_OFFSET
        for lock,hoist in ((2,700),(2,394),(1,394)):
            stamp+=500
            rtg = dict(crane,info=dict(positionReceived=stamp,mgRunning='0'),plc=dict(
                received=stamp,values=dict(ADDR_MTROLLEYPOS=46,ADDR_MHOISTPOS=hoist,
                    ADDR_MH_SPR_SIZE_SEA=1,ADDR_MH_SPR_LOCK_SEA=lock,ADDR_MH_SPR_LANDED_SEA=1)))
            truck = dict(kind='vehicle',model='ITK',good=True,name=name,in_yard=True,
                         x=crane['x']+8.75884*s+seat*c,y=crane['y']-8.75884*c+seat*s,
                         yaw=147.91,info=dict(positionReceived=stamp,vehicleSpeed=0.,withContainer='0'))
            job = dict(model='RTG',state='active',updated=stamp,
                       items=[dict(size='20',truck=name,deckSlot=end)])
            layer.animate(stamp/1000)
            layer.apply([truck,rtg],stamp/1000,{'rtg/H242':job})
            assert rtg['motion'].get('deck_vehicle')==name,rtg['motion']
        assert rtg['motion']['yard_release']['truck']==name
        check(truck,end,'crane')
        layer.apply([],stamp/1000+.1)
        layer.apply([],stamp/1000+16.)
        stamp+=17000
    layer.close()
    assert not root.dirty
    print('ITK/AIV 20ft seats: task, fallback, late sensor correction, opposite heading and unload passed')

if __name__=='__main__':
    verify()
