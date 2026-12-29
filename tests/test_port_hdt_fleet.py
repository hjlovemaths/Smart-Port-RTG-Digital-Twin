"""Offline vehicle overview, using the same privacy boundary as the monitor."""
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'omniverse/scripts'))
from port_hdt_fleet import VehicleFleet, _faults, _place, _load


def test_external_trucks_only_include_present_vehicles_and_use_observed_data():
    fleet = VehicleFleet()
    key = 'vehicle/沪GJ2780'
    row = dict(name='沪GJ2780', model='OTK', x=0., y=0., info=dict(reportedRoad='2F堆区通道'))
    fleet.update({key:row},{'vehicle/other':'OTK'},None,'subscribed',1.)
    first, = fleet.snapshot['vehicles']
    assert first['task']==first['load']=='未知' and first['area']=='堆区作业道'
    row.update(x=10.)
    row['info'].update(withContainer='0',taskType='0',locationLose='Y')
    fleet.update({key:row},{},None,'subscribed',2.)
    truck, = fleet.snapshot['vehicles']
    assert truck['speed']==36 and truck['load']==truck['task']=='无' and truck['faults']==['定位错误']
    row['info']['trackingState']='held'
    fleet.update({key:row},{},None,'subscribed',3.)
    assert not fleet.snapshot['vehicles']


def test_inventory_is_distinct_from_pose_and_speed_uses_elapsed_seconds():
    fleet = VehicleFleet()
    roster = {'vehicle/H300':'ITK','vehicle/H415':'ITK','vehicle/H810':'AIV'}
    truck = dict(name='H300',model='ITK',timestamp=1000,x=10.,y=10.,good=False,roadName='经三路',
                 info=dict(aivCommstatus=1,taskType='LOAD',withContainer=1,containerLocation=3,
                           colorMsg='设备工班出勤且无任何异常',vehicleSpeed=123,driver='private'))
    aiv = dict(name='H810',model='AIV',timestamp=1000,x=2.,y=3.,work_lane=dict(block='02',bay=7),
               info=dict(aivCommstatus='1',workingMode='智驾',vehicleDrivingState='0',taskType='DSCH'))
    rows = {'vehicle/H300':truck,'vehicle/H810':aiv}
    fleet.update(rows,roster,None,'subscribed',1.)
    first = fleet.snapshot
    assert len(first['vehicles']) == 3 and 'private' not in repr(first)
    t,a,offline = first['vehicles']
    assert t['online'] and t['task']=='装船' and t['area']=='经路' and t['speed'] is None
    assert t['load']=='未知' and t['faults']==[]
    assert a['speed']==0 and a['mode']=='智驾' and a['place']=='02 堆 07 贝'
    assert not offline['online'] and not offline['available'] and 'speed' not in offline
    truck.update(timestamp=2000,x=20.)
    fleet.update(rows,roster,None,'subscribed',2.)
    assert fleet.snapshot['vehicles'][0]['speed']==36.
    assert first['vehicles'][0]['speed'] is None
    truck['info']['trackingState']='held'
    fleet.update(rows,roster,None,'subscribed',3.)
    assert not fleet.snapshot['vehicles'][0]['available'] and 'speed' not in fleet.snapshot['vehicles'][0]
    fleet.update({},roster,None,'waiting',3.1)
    assert all(r['online'] is None for r in fleet.snapshot['vehicles'])


def test_aiv_charge_is_not_a_speed_or_an_online_placeholder():
    fleet=VehicleFleet()
    for index,(raw,expected) in enumerate([('62',62),('91.5%',91.5),(0,0),(100,100),
            (None,None),(' ',None),('nan',None),(-1,None),('120',None),(True,None)]):
        row=dict(name='H810',model='AIV',info=dict(energyLevel=raw))
        fleet.update({'vehicle/H810':row},{},None,'subscribed',index)
        assert fleet.snapshot['vehicles'][0].get('energyLevel')==expected
    for model,extra in [('ITK',{}),('AIV',dict(trackingState='held')),('AIV',dict(aivCommstatus=0))]:
        row=dict(name='H810',model=model,info=dict(energyLevel=65,**extra))
        fleet.update({'vehicle/H810':row},{},None,'subscribed',fleet.last+1)
        assert 'energyLevel' not in fleet.snapshot['vehicles'][0]


def test_matching_task_only_and_ambiguous_container_location():
    fleet = VehicleFleet()
    row = dict(name='H300',model='ITK',x=0.,y=0.,info=dict(taskId='A',withContainer='Y',containerLocation=3))
    job = dict(id='A',type='卸船',stage='到达锁钮机',size='20*2')
    tasks = {'vehicle/H300':dict(reported='A',state='active',model='ITK',updated=1000,items=[job])}
    fleet.update({'vehicle/H300':row},{},tasks,'subscribed',2)
    actual = fleet.snapshot['vehicles'][0]
    assert (actual['task'],actual['area'],actual['load'])==('卸船','锁钮机作业道','双小箱')
    row['info']['taskId']='B'
    fleet.update({'vehicle/H300':row},{},tasks,'subscribed',3)
    assert fleet.snapshot['vehicles'][0]['load']=='未知'
    assert _load({'withContainer':1,'containerLocation':1},{},{})=='前小箱'
    assert _load({'withContainer':1,'containerLocation':2},{},{})=='后小箱'
    assert _load({'withContainer':1},{'size':40},{})=='单大箱'
    assert _load({'withContainer':1},{'size':40,'estimated_size':True},{})=='未知'
    assert _load({'withContainer':0},{'size':40},{})=='无'
    assert _load({'withContainer':0},{'source':'handoff','size':40},{})=='单大箱'
    assert _load({'withContainer':0},{'source':'route','size':40,'estimated_size':True},{})=='未知'


def test_road_groups_and_faults_use_evidence():
    for road,group in [('径五路','经路'),('纬二路','纬路'),('经四路引桥','引桥路'),('内布路','内部路'),
                       ('路口辅助','路口道路'),('1C-1D作业道','堆区作业道'),('前沿一路','岸区作业道'),
                       ('锁钮作业道','锁钮机作业道')]:
        assert _place(dict(roadName=road),{})==(group,road)
    assert _place(dict(roadName='纬一路',junction=True),{})[0]=='路口道路'
    assert _faults({'colorMsg':'惯导异常，定位错误'})==['惯导错误','定位错误']
    assert _faults({'locationLose':'Y'})==['定位错误']
    assert _faults({'locationStatus':'M','colorMsg':'定位无异常','aivCommstatus':'A'})==[]
