"""Synthetic yard cranes, no IECS or MQTT connection."""
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

sys.path.insert(0,str(Path('omniverse/scripts').resolve()))
from port_hdt import TrackHistory, query_args, read_report
from port_hdt_quay import yard_crane_directory
from port_hdt_rtg import rtg_track, replay_availability, _time


def test_rtg_list_and_faults():
    row = dict(model='RTG',name='H207',slot='1C/05',railStation=147.81,offset=1.2,
               info=dict(onlineState='1',rtgType='传升',sosWorkStatus=1,taskType='DSCH'))
    rows = {'rtg/H207':row,'rtg/H203':dict(model='ECH')}
    roster = ['rtg/H207','rtg/H203','rtg/H201']
    d = yard_crane_directory(rows,roster,None,'subscribed',1000)
    assert len(d)==2 and not d['rtg/H201']['available']
    crane = d['rtg/H207']
    assert crane['online'] and crane['block']=='1C' and crane['bay']==5
    assert crane['task']=='卸船' and crane['station']==147.81 and not crane['faults']
    row['info'].update(sosWorkStatus=4,rtgLocationNormal=False)
    assert yard_crane_directory(rows,roster,None,'subscribed',1000)['rtg/H207']['faults']==['设备故障','定位异常']
    assert all(r['online'] is None for r in yard_crane_directory(rows,roster,None,'waiting',1000).values())


@pytest.mark.asyncio
async def test_anonymous_task_replay_and_gaps(monkeypatch):
    params=dict(hdt='rtg',machine='H207',date='2026-12-28',shift='day')
    stamp='2026-12-28 09:00:07'
    row=dict(macNo='H207',oisOpinstridId='333',oisCompletionTimeStr=stamp,oisGentm='2026-12-28 09:00:00',
             oisYlocation='340652',oisTruckNo='H701',oisFromloc='private',operator='private')
    monkeypatch.setattr('port_hdt.fetch_page',lambda *_:([row],1))
    report=read_report(*query_args(params))
    job,=report['rows']
    assert job['seconds']==7 and job['truck']=='H701' and job['oisYlocation']=='340652'
    assert 'private' not in repr(job)
    history=TrackHistory()
    monitor=SimpleNamespace(history=history,replay=Mock())
    monitor.replay.offer.return_value='ticket'
    reports=SimpleNamespace(query=AsyncMock(return_value=report))
    args=dict(params,id='333',completed=stamp)
    assert not replay_availability(history.rtgs,'H207',report)['rows'][0]['canReplay']
    assert not (await rtg_track(reports,monitor,args))['points']
    for t in (0,1,2,6,7):
        at=_time(stamp)-7000+t*1000
        sample=dict(model='RTG',name='H207',site='Yard_34',reportedBay=6,yaw=0.,x=t,y=0.,
                    plc=dict(received=at),info=dict(taskId='333' if t else 'other'),
                    motion=dict(state='live',hoist_m=12-t,trolley_m=6.,locked=t>1))
        history.sample({'rtg/H207':sample},at/1000)
    flagged = replay_availability(history.rtgs,'H207',report)
    assert flagged['rows'][0]['canReplay'] and 'canReplay' not in job
    assert 'points' not in repr(flagged) and 'ticket' not in repr(flagged)
    monitor.replay.offer.assert_not_called()
    result=await rtg_track(reports,monitor,args)
    assert result['source']=='task' and result['ticket']=='ticket'
    assert [p['hoist'] for p in result['points']]==[11,10,6,5]
    assert result['partial'] and result['points'][2]['gap']
    assert 'task' not in result['points'][0]
    with pytest.raises(ValueError):
        await rtg_track(reports,monitor,dict(args,id='other'))
    assert not history.rtgs.segment('rtg/H208','333',0,at)[0]


def test_replay_availability_excludes_unrelated_and_discontinuous_samples():
    history=TrackHistory()
    stamp='2026-12-28 09:00:10'
    end=_time(stamp)
    data=dict(rows=[dict(macNo='H207',oisCompletionTimeStr=stamp,oisOpinstridId=ident,seconds=10)
                    for ident in ('good','other','missing')])
    for offset,ident in ((-10,'other'),(-6,'other'),(-4,'good'),(-3,'good')):
        sample=dict(model='RTG',site='Yard_34',x=0.,y=0.,info=dict(taskId=ident))
        history.sample({'rtg/H207':sample},end/1000+offset)
    result=replay_availability(history.rtgs,'H207',data)
    assert [r['canReplay'] for r in result['rows']]==[True,False,False]
    history.sample({},end/1000+86401)
    assert not any(r['canReplay'] for r in replay_availability(history.rtgs,'H207',data)['rows'])


def test_rtg_window_does_not_interpolate_across_a_different_task():
    history=TrackHistory()
    for i,ident in enumerate(['A','A','B','A','A']):
        sample=dict(model='RTG',site='Yard_34',x=0.,y=0.,info=dict(taskId=ident))
        history.sample({'rtg/H207':sample},100+i)
    points,exact=history.rtgs.segment('rtg/H207','A',100000,104000)
    assert exact and [p['gap'] for p in points]==[False,False,True,False]
    assert all(p['hoist'] is None for p in points)
