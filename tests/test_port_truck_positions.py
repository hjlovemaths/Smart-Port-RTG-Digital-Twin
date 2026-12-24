"""Only documented chassis codes may select a 20 ft lock set."""
import json
import math
import sys

from services.port_mqtt_lanes import FleetTracks, LaneMap
from services.port_device_tasks import summarize
from services.port_mqtt_readonly import PROJECT, ROOT, State

sys.path.insert(0,str(ROOT/'omniverse/scripts'))
from port_mqtt_truck_slots import SEATS, crane_task, position_hint, short_seat


def test_position_is_not_yard_address_or_door_direction():
    for model,field in (('RTG','soaCntrPosition'),('QC','cntrPosInVehicle'),
                        ('ITK','containerSpace'),('AIV','curWorkPosition')):
        raw = dict(taskStatus='1',soaTaskType='LOAD',machNo='H001',containerSize='20',
                   oisOpstatus='T',boxDirection=2,soaTruckPos='3C04')
        def item(**kw):
            return summarize(model,[dict(raw,**kw)])['items'][0]
        assert 'deckSlot' not in item()
        assert item(**{field:1})['deckSlot']=='front'
        assert item(**{field:'2'})['deckSlot']=='rear'
        for code in (0,3,4,'bad',None):
            assert 'deckSlot' not in item(**{field:code})
        assert 'deckSlot' not in item(containerSpace=1,soaCntrPosition=2)
        assert 'deckSlot' not in item(containerSpace=1,containerSize='40')
        assert 'deckSlot' not in item(containerSpace=1,oisWkFlow='2')
        assert 'deckSlot' not in item(containerSpace=1,containerSize2='20')


def test_monitor_location_keeps_its_own_clock_when_fused():
    state = State()
    state.link = 'subscribed'
    xy = dict(longitude=121.6457,latitude=31.3348)
    monitor = dict(xy,vehicleNo='H001',vehicleType='AIV',heading=70,containerLocation=2,withContainer='1')
    state.ingest('monitor_realMsg/vehicle/1',json.dumps(dict(ts=1000,business_data=[monitor])),1.)
    direct = dict(xy,machType='AIV',machNo='H001',vehicleHeading=71,speed=3,curTime=1400)
    state.ingest('real_data/receipt/H001',json.dumps(dict(pid=610,ts=1400,business_data=direct)),1.4)
    truck, = state.snapshot(1.4)['devices']
    assert truck['timestamp']==1400 and truck['info']['containerStamp']==1000
    assert position_hint(truck,{},1.4)==('rear','vehicle')
    assert position_hint(truck,{},9.2)==(None,None)
    truck['info']['withContainer']='0'
    assert position_hint(truck,dict(size='20',deckSlot='front'),1.4)==('front','task')
    assert position_hint(truck,{},1.4)==(None,None)


def test_crane_job_and_measured_slot_order_are_explicit():
    for model,(center,_) in SEATS.items():
        x,end,source = short_seat(model)
        assert (end,source)==('front','default') and abs(x-center-3.066)<.001
        x,end,source = short_seat(model,parallel=center-3.)
        assert (end,source)==('rear','geometry') and abs(x-center+3.066)<.001
        assert short_seat(model,job=dict(deckSlot='front'),parallel=center-3.)[1:]==('front','crane')
    crane = dict(kind='rtg',model='RTG',name='H220',info=dict(taskId='X'))
    item = dict(truck='H001',id='X',size='20',deckSlot='rear')
    tasks = {'rtg/H220':dict(model='RTG',reported='X',updated=1000,state='active',items=[item])}
    assert crane_task(crane,tasks,2.)==item and not crane_task(crane,tasks,13.)
    crane['info']['taskId']='Y'
    assert not crane_task(crane,tasks,2.)


def test_lateral_jitter_reverse_and_turning_on_unmarked_road():
    lanes = LaneMap([],PROJECT)
    fleet = FleetTracks()
    def pose(t,x,y,yaw=0.,speed=5.):
        row = dict(name='H001',model='ITK',kind='vehicle',good=True,timestamp=t,x=x,y=y,yaw=yaw,
                   info=dict(positionSource='real_data',vehicleSpeed=speed))
        fleet.render([row],lanes,t/1000)
        assert (row['x'],row['y'],row['yaw'])==(x,y,yaw)
        return row['display']
    previous = pose(1000,0.,0.)
    for i in range(1,21):
        p = pose(1000+200*i,i,.35*(-1)**i)
        assert abs(p['y']-previous['y'])<.35
        assert abs(p['x']-i)<.25
        previous=p
    for i in range(1,16):
        p=pose(5000+200*i,20-i,0.)
        assert p['x']<previous['x'] and abs((p['yaw']+180)%360-180)<20
        previous=p
    fleet=FleetTracks()
    pose(0,0.,0.)
    for i in range(1,21):
        a = math.radians(i*4.5)
        p=pose(i*200,13*math.sin(a),13*(1-math.cos(a)),i*4.5)
    assert abs(p['yaw']-90.)<3 and abs(p['x']-13.)<.2 and abs(p['y']-13.)<.2
