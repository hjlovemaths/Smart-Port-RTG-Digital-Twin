"""Cross-topic routing for local Waisi queries, separate from the remote model."""
from pathlib import Path
import asyncio
import sys
import time
from types import SimpleNamespace

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'omniverse/extensions/smartport.agent_panel'))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'omniverse/scripts'))
from smartport.agent_panel import production_assistant as assistant


@pytest.fixture
def monitor():
    rows={'ship/S1':dict(model='SHIP',name='S1',info=dict(vslCnname='国强')),
          'rtg/H220':dict(model='RTG',name='H220')}
    return SimpleNamespace(rows=rows,link='subscribed',replay=SimpleNamespace(active=False),status=lambda:dict(
        link='subscribed',layers=9,ships={'ship/S1':dict(state='靠泊',berth=3)},
        yardCranes=[dict(name='H220',online=True,task='卸船',block='12',bay=7,faults=['定位异常'])],
        yards={'12':dict(count=258,updated=1800000000000)}))


@pytest.mark.parametrize('text,expected',[
    ('打开堆场专题',dict(kind='tab',tab='yard')),
    ('帮我打开实时分析',dict(kind='tab',tab='analysis')),
    ('打开历史回溯',dict(kind='tool',tool='history')),
    ('打开电子报表',dict(kind='tab',tab='reports')),
    ('全景复位',dict(kind='tool',tool='home')),
    ('显示所有设备标签',dict(kind='label',model='all',enabled=True)),
    ('打开设备地图',dict(kind='map',enabled=True)),
    ('切到俯视',dict(kind='view',top=True)),
    ('显示电子围栏',dict(kind='fences',enabled=True)),
    ('关闭电子围栏',dict(kind='fences',enabled=False)),
    ('开启场桥标签',dict(kind='label',model='RTG',enabled=True)),
    ('隐藏外集卡的设备标签',dict(kind='label',model='OTK',enabled=False)),
    ('把箱层调整到三层',dict(kind='layers',limit=3)),
    ('显示全部箱层',dict(kind='layers',limit=9)),
    ('打开外集卡清单',dict(kind='fleet',model='OTK')),
    ('跟随 H220',dict(kind='device',key='rtg/H220')),
    ('定位国强',dict(kind='ship',key='ship/S1')),
    ('查看国强贝位',dict(kind='shipBays',key='ship/S1')),
    ('定位12堆07贝',dict(kind='yard',slot='1207')),
])
def test_browser_actions_only_return_descriptors(monitor,text,expected):
    cmd=assistant.command(text,monitor,browser=True)
    assert assistant.resolve(monitor,cmd)['action']==expected
    monitor.replay.active='task-1'
    assert 'action' not in assistant.resolve(monitor,cmd)


@pytest.mark.parametrize('text',[
    '关闭现场电子围栏并让车辆通行','不要打开场桥标签','把场桥移到 12 堆',
    '查看生产报表目录','场桥任务汇总','电子围栏报表','切换到雨天','查工号 W001 在哪里',
    '分析刚上传的表格','移动 H220 到 10 贝','回放场桥任务'
])
def test_other_intents_do_not_trigger_viewer_actions(monitor,text):
    assert not assistant.command(text,monitor,browser=True)


def test_device_status_and_read_only_model(monitor):
    assert '卸船' in assistant.read(monitor,dict(question='H220 现在在做什么'))['summary']
    assert 'H220' in assistant.read(monitor,dict(question='哪些场桥有故障'))['summary']
    assert '258' in assistant.read(monitor,dict(question='12堆有多少箱'))['summary']
    assert 'action' not in assistant.read(monitor,dict(question='定位国强'))
    with pytest.raises(ValueError):
        assistant.read(monitor,dict(question='隐藏电子围栏'))
    assert not assistant.command('定位国强',None)


def test_full_browser_send_private_result_and_session_change(monitor):
    from smartport.agent_panel.web_bridge import AgentWebBridge
    from starlette.exceptions import HTTPException
    bridge=AgentWebBridge()
    bridge._app_state=SimpleNamespace(port_monitor=monitor)
    session=dict(role='admin')
    number='TCKU7341695'
    stamp=int(time.time()*1000)
    monitor.yards=monitor.layouts={'12':dict(updated=stamp)}
    yard=SimpleNamespace(synced=True,hidden=set(),boxes={733:SimpleNamespace(real=True,number=number)})
    monitor.stacks=SimpleNamespace(yards={'12':yard},held={})
    payload=dict(text='你能聚焦到箱号TCKU7341695的箱子吗')
    calls=[]

    async def execute(action,data):
        calls.append((action,data))

    for invalid in ({'role':'iecs'},{'role':'admin','expires':0}):
        with pytest.raises(HTTPException) as error:
            asyncio.run(bridge._send_agent(invalid,payload,execute))
        assert error.value.status_code==403
    assert not calls
    response=asyncio.run(bridge._send_agent(session,payload,execute))
    target=dict(kind='box',box=number,slot='120733')
    assert response['accepted'] and response['port']['action']==target
    assert calls==[('port-query',{})]
    followup=dict(text='聚焦刚才那个箱子',previousBox=response['port']['box'])
    assert asyncio.run(bridge._send_agent(session,followup,execute))['port']['action']==target
    asyncio.run(bridge._send_agent(session,dict(text='场桥任务汇总'),execute))
    assert calls[-1]==('send',dict(text='场桥任务汇总'))

    async def swap(*args):
        bridge._app_state.port_monitor=None
    with pytest.raises(HTTPException) as error:
        asyncio.run(bridge._send_agent(session,payload,swap))
    assert error.value.status_code==409
