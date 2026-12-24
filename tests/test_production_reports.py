"""No live credentials, broker or production writes are needed."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import threading
import time

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'omniverse/extensions/smartport.agent_panel'))
from smartport.agent_panel import agent_api, production_reports as client
from smartport.agent_panel.web_bridge import IECS_AGENT_TOOLS
from services import port_reports as reports


def xy(value):
    return (100.,200.)


def sample(method,target):
    if method in reports.TASKS:
        return [dict(machNo=target or 'H220',taskStatus=1,soaTaskType='LOAD',containerSize='20',
                     oisWkFlow='2',oisOpstatus='T',containerNo='PRIVATE',roadPlanning='PRIVATE')]
    return {
        'getCNTR':[dict(block='3C',bay='02',row='1',level='3',containerSize='20',efFg=2,containerNo='PRIVATE')],
        'getWorker':[dict(staffId='PRIVATE',name='PRIVATE',curTime=int(time.time()*1000),longitude=121,latitude=31)],
        'getEFence':[dict(EfenceNo='F01',wkt='PRIVATE',startTime='2020-01-01 00:00:00',endTime='2099-01-01 00:00:00')],
        'getTaskID':dict(TID='A123'),
        'getTaskStatus':dict(completeTip=0),
        'getVESSEL':[dict(vslCnname='船名',vslEnname='ST FJ',shipLength=198,bayNum=7)],
        'getVESSELStructure':[dict(vslEnname='ST FJ',vesselBayDTOS=[dict(bayNo='01',vesselRowDTOs=[dict(tierNum=6)])])],
        reports.vessels.PICTURE:[dict(vpcLocation='010282',vpcSize=20,onDeckFlag='Y',cntrNo='PRIVATE')],
        reports.PLAN:dict(year=2026,yearPlan=100,actual=85,completionRate='85%',token='PRIVATE'),
        reports.SHIFT:dict(rows=[dict(shift=k,efficiency=n,unit='箱/小时') for k,n in [('昼',32),('夜',30)]]),
    }[method]


@pytest.mark.parametrize('method',client.CATALOG)
def test_all_menu_prompts_match_a_read_only_route(method):
    assert set(client.CATALOG)==set(reports.iecs.ROUTES)==reports.METHODS
    assert client.TOOL not in IECS_AGENT_TOOLS
    parsed=client.command(client.CATALOG[method][1],object())
    args=agent_api.validate_tool_arguments(client.TOOL,parsed)
    assert args['method']==method
    params=reports.parameters(**args)
    if method=='getTaskID':
        assert params==dict(machNo='H220',timestamp='1798070400000')
    if method==reports.vessels.PICTURE:
        assert params==dict(vslCnName='ST FJ')
    if method==reports.vessels.STRUCTURE:
        assert params==dict(vslEnname='ST FJ')
    out=reports.build(method,args['target'],sample(method,args['target']),xy)
    assert 'PRIVATE' not in json.dumps(out)
    report=out['report']
    assert report and report['production'] and report['revision']==report['reports'][0]['revision']
    for page in report['reports']:
        assert all(len(r)==len(page['columns']) for r in page['rows'])
        assert page['view']=='dataset' and page['format'] in ('table','pie','chart')
        if page['format']=='pie':
            assert sum(s['share'] for s in page['series'])==pytest.approx(1.)
    if method==reports.SHIFT:
        assert report['reports'][1]['rows']==[('昼',32.),('夜',30.)]
    if method=='getWorker':
        assert '有效定位 1' in out['summary']


def test_reject_writes_and_ambiguous_or_private_data():
    for op in ('updateLockLogoAllDigital','../getWorker','https://invalid',''):
        with pytest.raises(ValueError):
            client.validate(dict(method=op))
        with pytest.raises(ValueError):
            reports.parameters(op)
    with pytest.raises(ValueError):
        reports.parameters('getTaskStatus','../../foo')
    with pytest.raises(ValueError):
        client.validate({'method':'getTaskID','target':'H220'})
    with pytest.raises(ValueError):
        reports.build('getRTGTask','H228',[dict(machNo='H229')],xy)
    assert client.command('分析导入表的年度计划',object()) is None
    assert client.command('工号 W001 在哪里',object()) is None
    assert client.command('跟随H220',object()) is None
    assert client.command('场桥任务统计',None) is None
    assert reports.build('getAllRTGTask','',[],xy)['report'] is None


def test_summary_covers_more_than_display_limit():
    rows=[dict(machNo='H220',taskStatus=1,containerSize='20*2') for i in range(351)]
    result=reports.build('getAllRTGTask','',rows,xy)
    assert '351' in result['summary']
    detail=result['report']['reports'][-1]
    assert detail['truncated'] and len(detail['rows'])==200


def test_collector_session_uses_only_typed_requests(tmp_path,monkeypatch):
    calls=[]
    def query(name,*auth,**params):
        calls.append((name,params.get('Block')))
        if name=='getWorker':
            raise RuntimeError('PRIVATE')
        return sample(name,'3C')
    monkeypatch.setattr(reports.iecs,'query_iecs',query)
    monitor=SimpleNamespace(report_folder=tmp_path)
    stop=threading.Event()
    thread=threading.Thread(target=reports.poll_reports,args=(('a','b'),tmp_path,xy,stop))
    thread.start()
    try:
        result=client.request(monitor,{'method':'getCNTR','target':'3c'})
        assert '3C' in result['summary']
        with pytest.raises(ValueError,match='IECS 查询失败'):
            client.request(monitor,{'method':'getWorker'})
        assert calls==[('getCNTR','3C'),('getWorker',None)]
        assert not list(tmp_path.iterdir())
    finally:
        stop.set()
        thread.join(1)
