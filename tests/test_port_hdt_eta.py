"""Current ITK/AIV arrival calculations, without a live gateway."""
import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

root=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root/'omniverse/scripts'),str(root/'blender')]
import port_hdt_eta as eta

NOW=1798440723000
KEY='vehicle/H323'
JOB=dict(id='123',start=NOW-30000,type='DSCH',leg='1')
POINTS=[(0.,0.,0.,None),(100.,0.,100.,'经路'),(100.,100.,200.,'纬路')]


def truck(x,y,heading=0):
    return dict(model='ITK',x=x,y=y,yaw=heading,info=dict(vehicleDrivingState='0'))


def test_progress_follows_bends_queue_excludes_opposite_and_held():
    rows={KEY:truck(50,1),'a':truck(100.,80.,90),'b':truck(101.,78.,270),
          'c':truck(105.,83.,90),'d':dict(truck(100.,70.,90),info=dict(trackingState='held'))}
    result=eta.estimate(JOB,POINTS,KEY,rows,NOW,18.)
    assert result['remaining']==150 and result['length']==200
    assert result['source']=='speed' and result['seconds']==34 and result['queue']==1
    assert result['path'][0]==[50.,0.] and result['path'][-1]==[100.,100.]
    assert [s['meters'] for s in result['sections']]==[50.,100.]
    assert sum(s['seconds'] for s in result['sections'])==34
    assert eta.estimate(JOB,POINTS,KEY,rows,NOW,0)['source']=='nominal'


def test_arrival_clock_and_gaps():
    job=dict(JOB,arrival=NOW+93000)
    assert eta.estimate(job,POINTS,KEY,{KEY:truck(5,0)},NOW)['seconds']==93
    assert eta.estimate(job,None,KEY,{KEY:truck(5,0)},NOW)['source']=='IECS'
    assert eta.estimate(job,POINTS,KEY,{KEY:truck(100,99,90)},NOW)['source']=='near'
    assert 'arrival' not in eta.estimate(job,POINTS,KEY,{},NOW)
    assert 'remaining' not in eta.estimate(JOB,POINTS,KEY,{KEY:truck(5,50)},NOW)
    assert 'arrival' not in eta.estimate(dict(job,arrival=NOW-1),None,KEY,{KEY:truck(5,0)},NOW)


def test_plans_are_not_joined_and_live_ids_are_verified(monkeypatch):
    api=dict(oisTrkno='H323',oisOpstatus='3',oisOpinstridId='123',oisOpinstrSeq=1,
             oisDepartureTime=NOW-30000,oisTaskPreArriveTime1=NOW+93000,
             oisToloc='121.6461,31.3348',oisCntrNo='SECRET')
    read=Mock(return_value=dict(rows=[api],total=1))
    monkeypatch.setattr(eta,'_read',read)
    job,target=eta.current_job('H323',NOW)
    assert job['arrival']==NOW+93000 and 'SECRET' not in repr(job)
    with pytest.raises(ValueError):
        eta.current_job('H324',NOW)
    api.update(oisOpinstrSeq=2)
    assert eta.current_job('H323',NOW)[0]['arrival'] is None
    read.return_value=['0,0 0,1','121.6457,31.3348 121.6480,31.3348','121.6457,31.3348 121.6461,31.3348']
    monkeypatch.setattr(eta,'_road',lambda *_:'经路')
    line=eta.plan_for(job,target,truck(0,0))
    assert 37<line[-1][2]<40
    assert read.call_args.args==('plan',dict(taskId='123'))


def test_cached_plan_resamples_live_positions(monkeypatch):
    async def run():
        plans=eta.LivePlans()
        view=SimpleNamespace(link='subscribed',rows={KEY:truck(5,0)},fleet=SimpleNamespace(snapshot={}))
        lookup=Mock(return_value=(JOB,None))
        monkeypatch.setattr(eta,'current_job',lookup)
        monkeypatch.setattr(eta,'plan_for',lambda *_:POINTS)
        with pytest.raises(ValueError):
            await plans.query(view,'unknown')
        assert not lookup.called
        assert (await plans.query(view,'H323'))['remaining']==195
        view.rows[KEY]['x']=75
        assert (await plans.query(view,'H323'))['remaining']==125
        view.rows[KEY]['info']['taskId']='other'
        assert (await plans.query(view,'H323'))['job'] is None
        assert lookup.call_count==1
    asyncio.run(run())
