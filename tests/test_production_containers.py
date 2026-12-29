"""Local Agent lookups against synthetic inventory and stubbed IECS pages."""
from pathlib import Path
import sys
from types import SimpleNamespace as NS
from unittest.mock import Mock
import time

import pytest

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'omniverse/scripts'),str(ROOT/'omniverse/extensions/smartport.agent_panel')]
from smartport.agent_panel import production_containers as boxes
import port_hdt


ID='TCKU7341695'
SLOT='120733'


@pytest.mark.parametrize('prompt',[
    '你能聚焦到箱号TCKU7341695的箱子吗？','箱号TCKU7341695在哪',
    '帮我找一下 tcku-734169-5', '定位 ＴＣＫＵ ７３４１６９５','TCKU7341695',
    '定位刚才那个箱子','把镜头切到这个箱子','定位它','TCKU7341695在场吗',
])
def test_local_location_intent(prompt):
    assert boxes.command(prompt,ID)==dict(box=ID,focus=True)


@pytest.mark.parametrize('prompt',[
    '查 12 堆 07 贝 03 排 03 层的箱号','120733','场位 12-07-3-3 是什么箱',
    '12堆7贝3排3层','查询场位120733',
])
def test_reverse_slot(prompt):
    assert boxes.command(prompt)==dict(slot=SLOT,focus=True)


@pytest.mark.parametrize('prompt',[
    'H220 在哪','定位H12345','查场桥H220正在吊哪个箱子','给我看 12 堆在场箱统计报表',
    '分析导入表TCKU7341695位置','移动设备到120733','查看集卡沪AB1234的位置',
    '定位到沪AB1234','TCKU7341695 的作业任务','定位船舶RF99','回放箱号TCKU7341695',
    '查看年度生产报表','切换到 12 堆','开始堆场扫描','查工号120733的位置',
])
def test_leave_other_routes_alone(prompt):
    assert boxes.command(prompt,ID) is None


@pytest.mark.parametrize('prompt',[
    '箱号TCKU734169在哪','TCKU73416950 在哪','请定位这个箱子',
    '箱号123456在哪','查询箱号AB1234',
    '查询场位120779','12堆00贝3排3层是哪个箱','定位TCKU7341695和ABCD0000001',
])
def test_bad_input_is_explained_without_network(prompt):
    cmd=boxes.command(prompt)
    assert cmd['error'] and boxes.resolve(None,cmd)==dict(text=cmd['error'],box='',slot='',focus=False)


@pytest.fixture
def monitor(monkeypatch):
    stamp=int(time.time()*1000)
    yard=NS(boxes={733:NS(real=True,number=ID)},hidden=set(),synced=True)
    scene=NS(stacks=NS(yards={'12':yard},held={}),yards={'12':dict(updated=stamp)},
             layouts={'12':dict(updated=stamp)},link='subscribed',report_folder='test',
             replay=NS(active=None))
    monkeypatch.setattr(port_hdt,'fetch_page',Mock(side_effect=AssertionError('unexpected IECS read')))
    return scene


def test_local_box_slot_and_opt_out(monitor):
    for question in (ID+'在哪','查询120733箱号','仅查询'+ID,'查'+ID+'，不要切换视角'):
        result=boxes.resolve(monitor,boxes.command(question))
        assert result['slot']==SLOT and result['box']==ID and '12 堆 07 贝 3 排 3 层' in result['text']
        assert result['focus']==(question in (ID+'在哪','查询120733箱号'))
    monitor.stacks.yards['12'].boxes[741]=NS(real=True,number=ID)
    response=boxes.resolve(monitor,dict(box=ID))
    assert not response['focus'] and '多个场位' in response['text']


def test_no_replay_or_offline_camera_changes(monitor):
    monitor.replay.active='abc'
    assert '回放' in boxes.resolve(monitor,dict(box=ID))['text']
    monitor.replay.active=None
    monitor.link='offline'
    assert not boxes.resolve(monitor,dict(slot=SLOT))['focus']
    monitor.link='subscribed'
    monitor.stacks.held=(NS(number=ID),)
    assert '吊运' in boxes.resolve(monitor,dict(box=ID))['text']


@pytest.mark.parametrize('bad',['old','failed','stale','hidden','demo','mismatch','pending'])
def test_unconfirmed_stock_uses_readonly_ledger_without_focus(monitor,monkeypatch,bad):
    yard=monitor.stacks.yards['12']
    if bad=='old':
        monitor.yards['12']['updated']-=3600000
        monitor.layouts['12']['updated']=monitor.yards['12']['updated']
    elif bad=='hidden':
        yard.hidden.add(733)
    elif bad=='demo':
        yard.boxes[733].real=False
    elif bad=='mismatch':
        yard.boxes[733].number='ABCD1234567'
    elif bad=='pending':
        monitor.layouts['12']['updated']-=1
    else:
        monitor.yards['12'][bad]=True
    gateway=Mock(return_value=([dict(iycCntrno=ID,iycYlocation=SLOT,iycSealno='PRIVATE')],1))
    monkeypatch.setattr(port_hdt,'fetch_page',gateway)
    result=boxes.resolve(monitor,dict(box=ID))
    gateway.assert_called_once_with('box',{'iycCntrno':ID},1)
    assert 'PRIVATE' not in str(result) and 'IECS' in result['text'] and not result['focus']
    assert result['slot']==('' if bad=='mismatch' else SLOT)


def test_slot_uses_latest_record_and_refuses_ambiguous_or_incomplete_results(monitor,monkeypatch):
    monitor.stacks.yards['12'].boxes.clear()
    old=dict(iycYlocation=SLOT,iycCntrno='ABCD0000001',iycLstupddt='2026-12-29 11:10:00')
    new=dict(old,iycCntrno=ID,iycLstupddt='2026-12-29T12:10:00+08:00')
    gateway=Mock(return_value=([old,new],2))
    monkeypatch.setattr(port_hdt,'fetch_page',gateway)
    result=boxes.resolve(monitor,dict(slot=SLOT))
    gateway.assert_called_once_with('box',{'iycYlocation':SLOT},1)
    assert result['box']==ID and not result['focus']
    for batch in (([old,new],3),([old,dict(new,iycLstupddt=old['iycLstupddt'])],2),
                  ([old,dict(new,iycCntrno='')],2),([],0),([dict(new,iycYlocation='340651')],1)):
        gateway.return_value=batch
        result=boxes.resolve(monitor,dict(slot=SLOT))
        assert not result['focus'] and not result['slot'] and not result['box']
    gateway.side_effect=TimeoutError('PRIVATE')
    result=boxes.resolve(monitor,dict(slot=SLOT))
    assert 'PRIVATE' not in result['text'] and not result['focus']
