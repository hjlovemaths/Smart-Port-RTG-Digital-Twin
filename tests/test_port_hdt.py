"""Read-only HDT report and sampling regressions, without a live gateway."""
from datetime import datetime
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))
import port_hdt as hdt


def test_shift_boundaries_and_box_filter():
    params = dict(hdt='rtg', machine='h245', date='2026-12-31', shift='night')
    _, args = hdt.query_args(params)
    assert args == dict(machNos='H245', startTime='2026-12-31 20:00:00', endTime='2027-01-01 07:59:59')
    assert hdt.query_args(dict(params, shift='full'))[1]['startTime'] == '2026-12-31 08:00:00'
    assert hdt.query_args(dict(hdt='box', box='340652'))[1] == {'iycYlocation':'340652'}
    assert hdt.query_args(dict(hdt='box', box='test1234567'))[1] == {'iycCntrno':'TEST1234567'}
    for invalid in (dict(params,hdt='update'),dict(params,machine='*'),dict(hdt='box',box='34')):
        with pytest.raises(ValueError):
            hdt.query_args(invalid)


def test_pagination_filters_identity_and_excludes_driver(monkeypatch):
    _, args = hdt.query_args(dict(hdt='rtg', machine='H245', date='2026-12-28', shift='day'))
    row = dict(macNo='H245', driverno='PRIVATE', oisCompletionTimeStr='2026-12-28 08:00:00')
    monkeypatch.setattr(hdt.time,'sleep',lambda _:None)
    monkeypatch.setattr(hdt,'fetch_page',lambda _kind,_args,page: ([dict(row,oisOpinstridId=page)],2))
    data = hdt.read_report('rtg',args)
    assert len(data['rows']) == 2 and not data['partial'] and 'PRIVATE' not in repr(data)
    row['macNo']='H220'
    with pytest.raises(RuntimeError):
        hdt.read_report('rtg',args)


def test_same_slot_can_have_multiple_candidates(monkeypatch):
    rows = [dict(iycYlocation='340652', iycCntrno=f'TEST000000{i}', iycSealno='PRIVATE') for i in range(3)]
    monkeypatch.setattr(hdt,'fetch_page',lambda *_: (rows,3))
    result=hdt.read_report('box',dict(iycYlocation='340652'))
    assert len(result['rows'])==3 and 'PRIVATE' not in repr(result)
    with pytest.raises(RuntimeError):
        hdt.read_report('box',dict(iycYlocation='340651'))


def test_yard_lookup_only_reports_current_matching_stock():
    from types import SimpleNamespace as Obj

    def stock(n, owner='ABC', real=True):
        return Obj(number=f'TEST{n:07}', owner_code=owner, real=real)

    boxes = {bay*100+11: stock(bay) for bay in range(1, 34)}
    boxes.update({3411:stock(34, 'ABC2'), 3511:stock(35, real=False)})
    yard = Obj(boxes=boxes, hidden={111}, synced=True)
    monitor = Obj(stacks=Obj(yards={key:yard for key in ('1C','20','31')}),
                  layouts={'1C':{'updated':3},'20':{'updated':3},'31':{'updated':1}},
                  yards={'1C':{'updated':3},'20':{'updated':3,'failed':True},'31':{'updated':3}})
    hit = hdt.yard_lookup(monitor, {'box':'test0000002'})
    assert hit['rows']==[{'box':'TEST0000002','slot':'1C0211'}]
    assert not hdt.yard_lookup(monitor, {'box':'TEST0000001'})['rows']
    first = hdt.yard_lookup(monitor, {'owner':'abc'})
    second = hdt.yard_lookup(monitor, {'owner':'ABC','page':'2'})
    assert first['total']==second['total']==32 and len(first['rows'])==30
    assert [r['slot'] for r in second['rows']]==['1C3211','1C3311']
    assert hdt.yard_lookup(monitor, {'owner':'ABC2'})['total']==1
    assert not hdt.yard_lookup(monitor, {'owner':'AB'})['rows']
    assert 'ABC' not in str(first)
    for params in ({},{'owner':''},{'owner':'*'},{'owner':'ABC','page':'0'},
                   {'owner':'ABC','box':'TEST0000002'},{'box':'TEST'}):
        with pytest.raises(ValueError):
            hdt.yard_lookup(monitor, params)


def test_sampling_ignores_held_devices_and_splits_shifts():
    history=hdt.TrackHistory()
    now=datetime(2026,12,28,19,59,30,tzinfo=hdt.SHANGHAI).timestamp()
    row=dict(model='RTG',x=12.,y=20.,info={'sosWorkMode':'1'})
    key='rtg/H245'
    for offset in (0,10,20):
        row.update(plc=dict(received=(now+offset)*1000),
                   motion=dict(state='live',locked=offset>0,trolley_m=3.,hoist_m=4.))
        history.sample({key:row},now+offset)
    metrics=history.read(None)['metrics'][key]
    assert metrics['lifts']==1 and metrics['waiting']==20 and metrics['idle']==10
    history.sample({key:row},now+30)
    assert history.read(None)['metrics']=={}
    row['info']['trackingState']='held'
    history.sample({key:row},now+40)
    assert history.read(None)['frames'][0][1]=={}
    assert len(history.read(int((now+20)*1000))['frames'])==3


def test_truck_shift_uses_only_matching_samples_and_tasks():
    history=hdt.TrackHistory()
    now=datetime(2026,12,28,19,59,40,tzinfo=hdt.SHANGHAI).timestamp()
    key='vehicle/H331'
    info=dict(taskId='T1',taskType='DSCH',reportedRoad='R2',workingMode=1,withContainer='Y')
    row=dict(model='ITK',x=10.,y=20.,info=info)
    tasks={key:dict(state='active',updated=now*1000,model='ITK',items=[
        dict(id='T2',target='PRIVATE'),dict(id='T1',target='340652',type='卸船',driver='PRIVATE')])}
    for offset in (0,10,20,30):
        row['x']=10+offset*5
        history.sample({key:row,'vehicle/H332':dict(row,info=dict(taskId='PRIVATE'))}, now+offset, tasks)
    params=dict(vehicle=key,shift='day',date='2026-12-28')
    points=history.truck(params)['samples']
    assert len(points)==2 and 'PRIVATE' not in repr(points)
    assert points[1]==dict(at=int((now+10)*1000),x=60.,y=20.,speed=18.,load=True,task='T1',
                           type='卸船',target='340652',mode=1,road='R2')
    assert history.truck(dict(params,cursor=points[0]['at']))['samples']==points[1:]
    night=history.truck(dict(params,shift='night'))['samples']
    assert len(night)==2 and night[0]['speed'] is None and night[0]['target'] is None
    assert 'T1' not in repr(history.read(0))
    for invalid in (dict(params,vehicle='rtg/H331'),dict(params,shift='full'),dict(params,date='bad')):
        with pytest.raises(ValueError):
            history.truck(invalid)


def test_truck_track_drops_invalid_fixes_and_does_not_bridge_gaps():
    history=hdt.TrackHistory()
    key='vehicle/OTK1'
    now=datetime(2026,12,29,1,tzinfo=hdt.SHANGHAI).timestamp()
    row=dict(model='OTK',x=10.,y=20.,bridge='经三路引桥')
    for i,state in enumerate(('', 'stale', '', 'held', 'pending', '', '')):
        history.sample({key:dict(row,info=dict(trackingState=state))}, now+i*10)
    params=dict(vehicle=key,shift='night',date='2026-12-28')
    points=history.truck(params)['samples']
    assert [p['speed'] for p in points]==[None,None,None,0.]
    assert points[-1]['load'] is None and points[-1]['road']=='经三路引桥'
    history.sample({},now+86500)
    assert history.truck(params)['samples']==[] and history.truck_count==0


def test_vehicle_report_combines_both_sources_and_preserves_legs(monkeypatch):
    external=dict(hdt='truckJobs', machine='沪GJ2780', date='2026-12-31', shift='night')
    assert hdt.query_args(external)[1]['oisTrkNoBatch']=='沪GJ2780'
    for bad in (dict(external,hdt='rtg'), dict(external,machine='沪GJ2780,*')):
        with pytest.raises(ValueError):
            hdt.query_args(bad)
    kind, args = hdt.query_args(dict(hdt='truckJobs', machine='h441', date='2026-12-31', shift='night'))
    assert args == dict(oisTrkNoBatch='H441', oisOpstatus='8', oisCompletionTimeStartTime='2026-12-31 20:00:00',
                        oisCompletionTimeEndTime='2027-01-01 07:59:59')
    first = dict(oisTrkno='H441', oisOpstatus='8', oisOpinstridId=1234567890123456789, oisRelId=1,
                 oisOpmode='LOAD', oisOpinstrSeq=1, oisDepartureTime='2026-12-31T19:57:00',
                 oisCompletionTime='2026-12-31T20:15:00', oisYlocation='7226V3', driver='PRIVATE')
    second = dict(first, oisOpinstridId=2, oisOpinstrSeq=2, oisDepartureTime='2026-12-31T20:07:00')
    extra = dict(first, oisOpinstridId=3, oisRelId=2, oisDispatchTime='2027-01-01T07:10:00',
                 oisDepartureTime='2027-01-01T07:15:00', oisCompletionTime=None)
    archive = dict(first, oisOpinstridId=4, oisRelId=3, oisDepartureTime=None,
                   oisCompletionTime='2027-01-01T07:59:59.500')

    def fetch(source, filters, page):
        if source == 'truckArchive':
            return [dict(first, oisDepartureTime=None), archive], 2
        if 'oisDispatchTimeStartTime' in filters:
            assert filters['oisDispatchTimeEndTime']=='2027-01-01 07:59:59'
            return [extra, dict(extra, oisOpinstridId=5, oisDepartureTime=None)], 2
        return ([first, second] if page==1 else [dict(first, oisOpinstridId=6,
                                                    oisCompletionTime='2027-01-01T08:00:00')]), 3

    monkeypatch.setattr(hdt,'fetch_page',fetch)
    monkeypatch.setattr(hdt.time,'sleep',lambda _:None)
    data = hdt.read_report(kind,args)
    assert [r['id'] for r in data['rows']] == ['1234567890123456789','2','3','4']
    assert data['total']==4 and not data['partial'] and 'PRIVATE' not in repr(data)
    a,b,c,d = data['rows']
    assert a['legEnd']==b['start'] and a['end']==b['end'] and a['target']=='7226V3'
    assert c['end'] is None and d['start'] is None


def test_truck_jobs_fail_closed_per_source(monkeypatch):
    params=dict(hdt='truckJobs',machine='H441',date='2026-12-28',shift='day')
    kind,args=hdt.query_args(params)
    for bad in (dict(params,machine='*'), dict(params,shift='full'), dict(params,hdt='truckArchive')):
        with pytest.raises(ValueError):
            hdt.query_args(bad)
    wrong = dict(oisTrkno='H442',oisOpinstridId=123,oisOpstatus='8',oisCompletionTime='2026-12-28T09:30:00')
    monkeypatch.setattr(hdt,'fetch_page',lambda *_: ([wrong],1))
    with pytest.raises(RuntimeError):
        hdt.read_report(kind,args)
    def fetch(source,filters,page):
        if source=='truckArchive':
            raise TimeoutError()
        return [dict(wrong,oisTrkno='H441')],1
    monkeypatch.setattr(hdt,'fetch_page',fetch)
    data=hdt.read_report(kind,args)
    assert data['partial'] and data['total']==1


def test_analysis_crane_shift_buckets_plc_and_gaps():
    history = hdt.TrackHistory()
    now = datetime(2026,12,28,8,14,55,tzinfo=hdt.SHANGHAI).timestamp()
    key = 'rtg/H245'
    params = dict(mode='bridge',date='2026-12-28',shift='day')
    for second in (0,10,20,30,40,50,90,100):
        row = dict(model='RTG', x=0 if second<50 else 10, y=0, info=dict(rtgType='传升'),
                   plc=dict(received=(now+second)*1000), motion=dict(
                       state='live',hoist_m=1,trolley_m=2,locked=second in (20,30,50)))
        task = dict(model='RTG',state='active',updated=(now+second)*1000,
                    items=[dict(id='PRIVATE',type='卸船',size='40')])
        history.sample({key:row},now+second,{key:task})
    result = hdt.analytics.summarize(history, params, {})
    assert 'PRIVATE' not in repr(result)
    crane, = result['cranes']
    assert crane['group']=='传升' and crane['bins'][:3]==[5,25,None]
    assert (crane['seconds'], crane['idle'], crane['move'], crane['stops']) == (60,30,10,3)
    assert (crane['boxes'], crane['incoming'], crane['best'], crane['lifts']) == (1,[1,2],20,2)
    assert crane['hourly'][0]==1 and crane['teu']==2
    night = dict(params,mode='lift',shift='night')
    assert not hdt.analytics.summarize(history,night,{})['cranes']
    history.sample({key:row},now+43200)
    assert hdt.analytics.summarize(history,night,{})['cranes'][0]['idle']==0
    assert hdt.analytics.summarize(history,params,{})==result


def test_analysis_queues_use_observed_location_and_simultaneous_peak():
    history = hdt.TrackHistory()
    now = datetime(2026,12,28,20,0,tzinfo=hdt.SHANGHAI).timestamp()
    params = dict(mode='queue',date='2026-12-28',shift='night',step='3')
    yards = {'17':dict(flows={'进口箱':4}), '27':dict(flows={'出口箱':5})}
    row = dict(model='ITK',x=10,y=5,work_lane=dict(block='17'))
    for t in range(0,51,10):
        rows = {'vehicle/A':row,'vehicle/B':dict(row,model='OTK',work_lane=dict(block='27'))}
        if t==50:
            rows.pop('vehicle/B')
        history.sample(rows,now+t)
    result = hdt.analytics.summarize(history,params,yards)
    queues = {q['name']:q for q in result['queues']}
    assert queues['全场统计']['bins'][0]==[2,90,2]
    assert queues['7排']['count']==queues['进口箱区']['count']==1
    assert queues['出口箱区']['count']==0 and queues['27堆']['seconds']==40
    assert result['observed']==[0]
    history.sample({'vehicle/A':dict(row,positionReset=True)},now+60)
    assert hdt.analytics.summarize(history,params,yards)['queues'][0]['count']==0
    for invalid in [dict(step=1),dict(shift='full'),dict(mode='write')]:
        with pytest.raises(ValueError):
            hdt.analytics.summarize(history,dict(params,**invalid),yards)


def test_analysis_transport_does_not_expose_ids_or_bridge_gaps():
    history = hdt.TrackHistory()
    now = datetime(2026,12,29,1,0,tzinfo=hdt.SHANGHAI).timestamp()
    params = dict(mode='move',date='2026-12-28',shift='night')
    for t in (0,10,20,30,40,80,90):
        row = dict(model='AIV',x=t*2,y=0,roadName='纬二路' if t<20 else '经四路',
                   info=dict(taskId='PRIVATE' if t<30 else 'NEXT',taskType='DSCH',targetAreaCode='XQ1702'))
        history.sample({'vehicle/SECRET':row},now+t)
    result = hdt.analytics.summarize(history,params,{})
    assert all(k not in repr(result) for k in ('PRIVATE','SECRET','NEXT'))
    first, second = result['jobs']
    assert first['kind']=='卸船' and first['leg']=='场区' and first['aiv']
    assert (first['distance'],first['seconds'],first['end'])==(40,20,300)
    assert (second['distance'],second['seconds'],second['end'])==(40,20,None)
    assert result['roads'][1]['bins'][60]==[2,80,40]
    history.sample({},now+86500)
    assert not hdt.analytics.summarize(history,params,{})['jobs']
