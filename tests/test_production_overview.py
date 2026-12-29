"""Synthetic production snapshots. No Kit, network, credentials or writes."""
import copy
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'omniverse/extensions/smartport.agent_panel'))
from smartport.agent_panel import production_overview as overview


@pytest.fixture
def monitor():
    rows = {
        'ship/S1':dict(model='SHIP',name='S1',info=dict(vslCnname='国强',vesselEnName='KUO CHANG')),
        'ship/S2':dict(model='SHIP',name='S2',info=dict(vslCnname='离港船')),
    }
    state = dict(
        link='subscribed',layers=9,
        yardCranes=[dict(online=True),dict(online=False),dict(online=None)],
        quayCranes=[dict(online=True)],
        fleet=dict(vehicles=[dict(model='ITK',online=True),dict(model='ITK',online=True),
                             dict(model='OTK',online=None),dict(model='AIV',online=False)]),
        ships={'ship/S1':dict(english='KUO CHANG',state='靠泊',berth=3,estimatedBerth=True,start=536,tier='内档'),
               'ship/S2':dict(state='离泊')},
        fences=dict(state='ok',enabled=True,active=7,total=9,updated=10,rejected=1),
        yards={'3C':dict(mapped=11,count=12,teu=21),'12':dict(count=0),'1E':dict(mapped=None)})
    return SimpleNamespace(status=lambda:state,rows=rows,yards=state['yards'])


def ask(monitor, prompt):
    cmd = overview.command(prompt, monitor)
    assert cmd is not None
    before = copy.deepcopy((monitor.rows,monitor.status()))
    result = overview.resolve(monitor,cmd)
    assert before==(monitor.rows,monitor.status())
    return result


@pytest.mark.parametrize('text', ['当前有哪些船','今天几艘船在港','哪些船在港','目前有多少艘船在泊'])
def test_current_ship_count_excludes_departures(monitor,text):
    reply = ask(monitor,text)
    assert 'action' not in reply
    assert '1 艘' in reply['text'] and '国强' in reply['text'] and '离港船' not in reply['text']


def test_ship_info_and_unambiguous_navigation(monitor):
    reply = ask(monitor,'国强在哪个泊位？')
    assert 'action' not in reply and '约在 3 号泊位' in reply['text'] and '内档' in reply['text']
    for text in ['定位国强','请帮我定位 KUO CHANG','打开国强船舶专题']:
        assert ask(monitor,text)['action']==dict(kind='ship',key='ship/S1')
    for text in ['查看国强贝位','打开 KUO CHANG 的贝位详情']:
        assert ask(monitor,text)['action']==dict(kind='shipBays',key='ship/S1')
    assert 'action' not in ask(monitor,'定位离港船')
    monitor.rows['ship/S2']['info']['vslCnname']='国强'
    assert 'action' not in ask(monitor,'定位国强')


@pytest.mark.parametrize(('text','model'), [
    ('打开内集卡列表','ITK'),('进入外集卡清单','OTK'),('打开船舶列表','SHIP'),
    ('调出场桥设备列表','RTG'),('查看岸桥清单','QC'),('打开 AIV 面板','AIV')])
def test_open_fleet(monitor,text,model):
    assert ask(monitor,text)['action']==dict(kind='fleet',model=model)


def test_device_overview_does_not_conflate_unknown_and_offline(monitor):
    report = ask(monitor,'全港总览')['text']
    assert all(label in report for label in ['场桥','岸桥','内集卡','外集卡','无人运输车','在港 1 艘船'])
    for text in ['有多少台场桥在线','当前场桥的在线状态','在线场桥有几台','场桥在线率是多少','场桥状态统计']:
        assert '在线 1，离线 1，状态未知 1' in ask(monitor,text)['text']
    assert '在线 2' in ask(monitor,'内外集卡在线情况')['text']
    assert '在线状态未上报' in ask(monitor,'有几辆外集卡在港')['text']
    assert '确认在线 4 台，2 台状态未知' in ask(monitor,'设备在线率')['text']
    monitor.status()['fleet']=None
    assert '暂无统计' in ask(monitor,'外集卡有几辆')['text']
    monitor.status()['link']='replay'
    assert 'action' not in ask(monitor,'打开岸桥列表')
    monitor.status()['link']='disconnected'
    assert 'action' not in ask(monitor,'定位国强')


def test_yard_query_and_navigation(monitor):
    assert '12 箱' in ask(monitor,'3C堆有多少箱')['text']
    assert '0 箱' in ask(monitor,'12堆库存')['text']
    assert '暂无库存' in ask(monitor,'1E堆场库存情况')['text']
    assert ask(monitor,'定位3C堆')['action']==dict(kind='yard',slot='3C')
    for text in ['查看3C堆07贝','定位 3c 堆第 7 贝位','打开堆区３Ｃ的０７贝']:
        assert ask(monitor,text)['action']==dict(kind='yard',slot='3C07')
    for text in ['定位1E堆','定位99堆','查看3C堆00贝']:
        assert 'action' not in ask(monitor,text)
    monitor.status()['layers']=None
    assert 'action' not in ask(monitor,'定位12堆')


def test_fence_state_does_not_reuse_expired_count(monitor):
    reply = ask(monitor,'当前有多少条电子围栏生效？')
    assert 'action' not in reply and '有效 7 条' in reply['text'] and '1 条无法解析' in reply['text']
    monitor.status()['fences']['state']='stale'
    assert '7' not in ask(monitor,'电子围栏状态')['text']


@pytest.mark.parametrize('text', [
    '电子围栏报表','船舶列表报表','查询3C堆场库存报表','船图统计 KUO CHANG',
    '不要定位国强','别查看国强贝位','打开场桥列表再查看国强贝位','查看国强或国强2贝位',
    '定位国','打开3C0723','查看3C堆07贝2排3层','定位箱子ABCD1234567','定位H220',
    '打开沪GJ2780','打开船舶专题','进入堆场专题','打开全局总览','场桥任务统计','人员在线数量',
    '关闭电子围栏','打开电子围栏','历史设备在线情况','昨天几艘船在港','显示场桥标签','H220在哪个泊位',
])
def test_unrelated_commands_and_ambiguous_requests_are_declined(monitor,text):
    assert overview.command(text,monitor) is None
