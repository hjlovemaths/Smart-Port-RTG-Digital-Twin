"""Task ownership, track sources, and gaps without contacting IECS."""
import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'omniverse/scripts'),str(ROOT/'blender')]
import port_hdt as hdt
import port_hdt_tracks as tracks

START=1798440723000
JOB=dict(id='59025989',start=START,end=START+30000,legEnd=START+10000)
LINE='121.6457,31.3348 121.6461,31.3348'


def test_timed_track_ownership_clock_and_clipping(monkeypatch):
    def fix(i):
        return dict(timestamp=START+i*1000,longitude=121.6457+i*.00004,latitude=31.3348,
                    vehicleNo='H421',taskId=JOB['id'],driver='PRIVATE')
    read=Mock(return_value=[fix(11),fix(9),fix(2),fix(2),fix(0),dict(fix(4),taskId=22),fix(-1)])
    monkeypatch.setattr(tracks,'_read',read)
    result=tracks.fetch_track('H421','ITK',JOB,[])
    assert result['source']=='timed'
    assert [p['at']-START for p in result['points']]==[0,2000,9000]
    assert 'PRIVATE' not in repr(result) and 'latitude' not in repr(result)
    assert 12<result['points'][1]['speed']<15
    assert read.call_args.args[1]['endTime']==JOB['legEnd']
    with pytest.raises(ValueError):
        tracks.timed_points([dict(fix(1),vehicleNo='H422')],'H421',JOB,START,START+20000)


def test_track_and_plan_are_distinct(monkeypatch):
    read=Mock(side_effect=[[],LINE])
    monkeypatch.setattr(tracks,'_read',read)
    result=tracks.fetch_track('H421','ITK',JOB,[])
    assert result['source']=='track'
    assert read.call_args.args[1]==dict(taskId=JOB['id'],trkTrkno='H421',trkType='ITK')
    read.side_effect=[TimeoutError(),'', [LINE]]
    result=tracks.fetch_track('H421','ITK',JOB,[])
    assert result['source']=='plan'
    assert result['points'][0]['at']==START and result['points'][-1]['at']==START+10000
    assert all(89<p['heading']<91 for p in result['points'])
    read.side_effect=[[], '', ['0,0 0,2']]
    assert tracks.fetch_track('H421','ITK',JOB,[])['source']=='none'


@pytest.mark.parametrize('operation,leg', [('DSCH','2'),('LOAD','1')])
def test_yard_plan_uses_one_valid_line_reaching_the_bay(monkeypatch,operation,leg):
    # The supplied 1C/46 survey places the truck lane near this endpoint.
    yard='121.6457,31.3348 121.64189,31.33628'
    job=dict(JOB,type=operation,leg=leg,target='1C4623',legEnd=None)
    read=Mock(side_effect=[[], '', [LINE,'broken line',yard]])
    monkeypatch.setattr(tracks,'_read',read)
    result=tracks.fetch_track('H801','AIV',job,[])
    assert result['source']=='plan' and not result.get('partialPlan')
    assert [p['x'] for p in result['points']]==[p['x'] for p in tracks.line_points(yard,START,job['end'])]
    assert read.call_args.args==('plan',{'taskId':job['id']})
    # A partial route remains a usable demonstration, never a fabricated join.
    read.side_effect=[[], '', [LINE,'121.6461,31.3348 121.6471,31.3348']]
    partial=tracks.fetch_track('H801','AIV',job,[])
    assert partial['partialPlan'] is True
    assert partial['points'][-1]['x']==tracks._point(121.6461,31.3348)[0]


@pytest.mark.parametrize('operation,leg,target', [('LOAD','2','1C4623'),('DSCH','1','1C4623'),
                                                   ('DSCH','2',''),('DSCH','2','ZZ4623')])
def test_plan_without_confirmed_destination_keeps_first_valid_line(monkeypatch,operation,leg,target):
    job=dict(JOB,type=operation,leg=leg,target=target,legEnd=None)
    monkeypatch.setattr(tracks,'_read',Mock(side_effect=[[], '', [
        None,'bad line','0,0 0,2',LINE,'121.6457,31.3348 121.64189,31.33628']]))
    result=tracks.fetch_track('H801','AIV',job,[])
    assert result['source']=='plan' and 'partialPlan' not in result
    assert result['points'][-1]['x']==tracks._point(121.6461,31.3348)[0]


def test_session_replay_only_uses_recorded_vehicle_positions(monkeypatch):
    monkeypatch.setattr(tracks,'_road',lambda *_:'测试路')
    monitor=SimpleNamespace(rows={'vehicle/H421':{'model':'ITK'}},history=Mock(),replay=Mock())
    params=dict(machine='H421',task='A',date='2026-12-28',shift='day')
    monitor.history.truck.return_value={'samples':[
        dict(at=START+i*1000,x=2*i,y=0,speed=7.2,task=task) for i,task in enumerate(['A','A','B','A'])]}
    monitor.replay.offer.return_value='local'
    result=tracks.session_track(monitor,params)
    assert result['ticket']=='local' and all(p['task']=='A' for p in result['points'])
    assert result['points'][-1]['speed'] is None
    assert not tracks.session_track(monitor,dict(params,task='B'))['points']
    with pytest.raises(ValueError):
        tracks.session_track(monitor,dict(params,machine='H422'))


def test_session_rejects_other_tasks_and_discontinuous_fixes(monkeypatch):
    read=Mock(return_value=[])
    monkeypatch.setattr(tracks,'_read',read)
    local=[dict(at=START+i*1000,x=2*i,y=2,speed=7.2,task=None) for i in [0,3,5,11]]
    local[1]['task']='another'
    result=tracks.fetch_track('H421','ITK',JOB,local)
    assert result['source']=='session' and len(result['points'])==2
    assert local[0]['speed']==7.2
    local[2]['speed']=None
    assert tracks.fetch_track('H421','ITK',JOB,local)['source']=='none'


def test_query_authorizes_task_against_shift_and_reuses_offer(monkeypatch):
    async def query():
        monitor=SimpleNamespace(rows={'vehicle/H421':{'model':'ITK'}},history=hdt.TrackHistory(),replay=Mock())
        reports=hdt.Reports()
        monkeypatch.setattr(hdt,'read_report',lambda kind,args:dict(rows=[JOB]))
        fetch=Mock(return_value=dict(source='plan',points=[{'at':START},{'at':START+1000}]))
        monkeypatch.setattr(tracks,'fetch_track',fetch)
        params=dict(machine='H421',date='2026-12-28',shift='day',task=JOB['id'])
        for invalid in (dict(params,task='other'),dict(params,machine='H422'),dict(params,shift='full')):
            with pytest.raises(ValueError):
                await tracks.query_track(reports,monitor,invalid)
        assert not fetch.called
        monitor.replay.offer.return_value='ticket'
        for i in range(2):
            assert (await tracks.query_track(reports,monitor,params))['ticket']=='ticket'
        assert fetch.call_count==monitor.replay.offer.call_count==1
        # IECS may provide the destination in a later report for the same leg.
        reports.cache.clear()
        monkeypatch.setattr(hdt,'read_report',lambda kind,args:dict(rows=[
            dict(JOB,type='DSCH',leg='2',target='1C4623')]))
        await tracks.query_track(reports,monitor,params)
        assert fetch.call_count==monitor.replay.offer.call_count==2
    asyncio.run(query())
