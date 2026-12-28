"""No broker, credentials or production gateway required."""
import json
from unittest.mock import Mock, patch

import pytest

from services import port_device_tasks as tasks
from services.port_mqtt_readonly import direct_fix


RTG = dict(kind='rtg', name='H220', model='RTG', info={'taskId': 'A2'})


@pytest.mark.parametrize('field',[dict(soaLocType='PF'),dict(soaLocType='PT'),
                                   dict(soaIsplatform=1),dict(soaTrolleytype='P')])
def test_quay_platform_tasks_excluded_from_truck_contact(field):
    item = tasks._item('QC',dict(soaWorkflow='2',**field),'执行中')
    assert item['platform'] and item['workflow']=='双箱吊'
    assert 'platform' not in tasks._item('QC',dict(soaLocType='MT',soaIsplatform=0),'执行中')


MOVE = dict(machNo='H220', taskStatus='1', soaTaskType='02', containerSize=40,
            oisOpinstridId='A2', oisToloc='2C1863', truckNo='H807',
            containerNo='PRIVATE', empNo='PRIVATE', roadPlanning='PRIVATE')


@pytest.mark.parametrize('fields', [
    dict(oisTaskCntrSpace=2), dict(noisTaskCntrSpace='2'),
    dict(containerWorkType=2), dict(oisWkFlow='2'), dict(containerSize='20 * 2'),
])
def test_itk_twin_configuration_is_not_lost_to_first_box_size(fields):
    row = dict(taskStatus=3, containerSize='20', containerSpace='1', oisCntrNo2='PRIVATE')
    item, = tasks.summarize('ITK',[dict(row,**fields)])['items']
    assert item['size']=='20*2' and 'deckSlot' not in item and 'PRIVATE' not in repr(item)


def test_itk_single_box_is_not_promoted_from_position_or_two_spreaders():
    for extra in (dict(containerSpace=3),dict(containerWorkType=3),dict(oisTargetPosition2='2C5')):
        item, = tasks.summarize('ITK',[dict(taskStatus=3,containerSize='20',**extra)])['items']
        assert item['size']=='20'


@patch.object(tasks,'query_iecs',return_value=[])
def test_background_itk_checks_only_use_spare_query_budget(query):
    feed = tasks.TaskFeed()
    trucks = [dict(kind='vehicle',model='ITK',name=k) for k in ('H417','H420','H421')]
    snapshot = dict(devices=trucks)
    for now,background in [(1000,'H420'),(1250,'H420'),(2000,'H420'),(6000,'H421')]:
        key = 'vehicle/'+background
        feed.update(['vehicle/H417',key],snapshot,('user','secret'),now,cargo_request=key)
    assert [call.kwargs['machNo'] for call in query.call_args_list]==['H417','H420','H417']


def test_only_confirmed_work_and_minimal_fields():
    rows = [dict(MOVE, taskStatus='0'), dict(MOVE, taskStatus=2), dict(MOVE, oisOpstatus='C'),
            dict(MOVE, oisOpinstridId='A1', soaTaskType=64), MOVE]
    result = tasks.summarize('RTG', rows, 'A2')
    assert result['state'] == 'active' and result['count'] == 2
    assert result['items'][0] == dict(type='提箱', stage='执行中', size='40', id='A2',
                                      target='2C1863', truck='H807')
    assert result['items'][1]['type'] == '翻箱'
    assert 'PRIVATE' not in repr(result)
    assert tasks.summarize('RTG', rows[:3])['state'] == 'idle'
    assert tasks.summarize('RTG', [dict(MOVE, taskStatus=None)])['state'] == 'unconfirmed'
    assert tasks.summarize('RTG', [dict(MOVE, oisOpstatus='P')])['state'] == 'unconfirmed'
    assert tasks.summarize('RTG', [])['items'] == []


def test_qc_discharge_and_multiple_working_instructions():
    qc = dict(MOVE, machNo='H101', soaTaskType='DSCH', oisOpstatus='T',
              vslEnname='TEST', scdVoyage='V1', oisWkFlow='2', containerSize='20*2')
    inactive = [dict(qc, oisOpstatus=op) for op in ('H', 'D', 'L', 'RC', 'C')]
    assert tasks.summarize('QC', inactive)['state'] == 'idle'
    assert tasks.summarize('QC', [dict(qc, oisOpstatus='P')])['state'] != 'active'
    result = tasks.summarize('QC', inactive+[dict(qc, oisOpinstridId=n) for n in range(1, 5)])
    assert result['count'] == 4 and len(result['items']) == 3
    job = result['items'][0]
    assert (job['type'], job['ship'], job['voyage'], job['workflow']) == ('卸船', 'TEST', 'V1', '双箱吊')


@pytest.mark.parametrize('model', ['AIV', 'ITK'])
def test_truck_progress_is_not_crane_progress(model):
    row = dict(MOVE, soaTaskType='LOAD', oisFromloc='2C18', oisToloc='H101',
               oisTargetPosition='Q3', oisTargetPosition2='Q4', containerSize2='20')
    for status in (0, 8, 9, 10, 11, 99):
        assert tasks.summarize(model, [dict(row, taskStatus=status)])['state'] == 'idle'
    for status, stage in ((2,'已装车'), (3,'已发车'), (12,'拆装锁钮完成'), (14,'驶入锁钮机')):
        job, = tasks.summarize(model, [dict(row, taskStatus=status)])['items']
        assert job['stage'] == stage and job['from'] == '2C18' and job['to'] == 'H101'
        assert job['target'] == 'Q3' and job['secondTarget'] == 'Q4'


@patch.object(tasks, 'query_iecs')
def test_rtg_status_fallback_and_identity(query):
    partial = dict(MOVE, taskStatus=None)
    other = dict(MOVE, machNo='H221')
    query.side_effect = [[partial], [other, MOVE]]
    data = tasks.fetch_tasks(RTG, ('user','secret'), {})
    assert data['state'] == 'active' and data['count'] == 1
    assert [c.args[0] for c in query.call_args_list] == ['getRTGTask','getAllRTGTask']
    assert all(c.kwargs['machNo']=='H220' for c in query.call_args_list)
    query.side_effect = [[partial], TimeoutError(), [other]]
    assert tasks.fetch_tasks(RTG, ('user','secret'), {})['state'] == 'unconfirmed'
    with pytest.raises(ValueError):
        tasks.fetch_tasks(RTG, ('user','secret'), {})
    with pytest.raises(ValueError):
        tasks.fetch_tasks(dict(RTG, name='H220&extra'), ('user','secret'), {})


@patch.object(tasks, 'query_iecs')
def test_working_rtg_checks_full_list_even_if_primary_appears_idle(query):
    rtg = dict(RTG,info={'sosWorkStatus':'1'})
    done = dict(MOVE,taskStatus=2)
    other = dict(MOVE,machNo='H221')
    query.side_effect = [[], [other,MOVE], [done], [done], [], TimeoutError(), []]
    result = tasks.fetch_tasks(rtg, ('user','secret'), {})
    assert result['state']=='active' and result['count']==1 and 'PRIVATE' not in repr(result)
    assert tasks.fetch_tasks(rtg, ('user','secret'), {})['state']=='idle'
    with pytest.raises(TimeoutError):
        tasks.fetch_tasks(rtg, ('user','secret'), {})
    idle = dict(rtg,info={'sosWorkStatus':'2'})
    assert tasks.fetch_tasks(idle, ('user','secret'), {})['state']=='idle'
    assert [c.args[0] for c in query.call_args_list] == ['getRTGTask','getAllRTGTask']*3+['getRTGTask']
    assert all(c.kwargs['machNo']=='H220' for c in query.call_args_list)


@patch.object(tasks, 'query_iecs')
def test_h220_work_transition_without_task_id_refreshes_idle_result_once(query):
    feed = tasks.TaskFeed()
    key = 'rtg/H220'
    rtg = dict(RTG,info={'sosWorkStatus':'2'})
    query.side_effect = [[], [], [MOVE]]
    def tick(now):
        feed.update([key], dict(devices=[rtg]), ('user','secret'), now)
    tick(1000)
    rtg['info']['sosWorkStatus'] = '1'
    tick(1500)
    assert query.call_count == 1
    tick(2000)
    assert feed.results[key]['state'] == 'active' and feed.results[key]['reported'] is None
    tick(3000)
    assert query.call_count == 3


@patch.object(tasks, 'query_iecs')
def test_only_inspected_devices_polled_with_backoff_and_task_changes(query):
    feed = tasks.TaskFeed()
    truck = dict(kind='vehicle', model='ITK', name='H807')
    snapshot = dict(devices=[dict(RTG), truck, dict(truck, name='B', model='OTK')])
    def tick(now, *keys):
        feed.update(keys, snapshot, ('user','secret'), now)
    key = 'rtg/H220'
    tick(1000, 'vehicle/H220', 'rtg/missing', 'vehicle/B')
    query.assert_not_called()
    query.side_effect = [[MOVE], [], [dict(MOVE, oisOpinstridId='B2')], TimeoutError(), []]
    tick(1200, key)
    tick(1500, key, 'vehicle/H807')
    assert query.call_count == 1 and feed.results[key]['state'] == 'active'
    tick(2200, key, 'vehicle/H807')
    assert query.call_args.args[0] == 'getVTask'
    tick(3200, key)
    assert query.call_count == 2
    snapshot['devices'][0]['info'] = {'taskId':'B2'}
    tick(3400, key)
    assert feed.results[key]['items'][0]['id'] == 'B2'
    tick(8400, key)
    assert feed.results[key]['state'] == 'unavailable' and 'items' not in feed.results[key]
    tick(16000, key)
    assert query.call_count == 4
    tick(19000, key)
    assert feed.results[key]['state'] == 'idle'
    tick(40000)
    assert not feed.results and query.call_count == 5


@patch.object(tasks, 'query_iecs', return_value=[])
def test_held_position_drops_current_task_and_suspends_queries(query):
    feed = tasks.TaskFeed()
    truck = dict(kind='vehicle', name='T1', model='ITK', info={})
    key = 'vehicle/T1'
    def tick(now):
        feed.update([key], dict(devices=[truck]), ('user','secret'), now)
    tick(1000)
    assert key in feed.results
    truck['info']['trackingState'] = 'held'
    tick(7100)
    assert key not in feed.results and query.call_count == 1
    truck['info'].clear()
    tick(7400)
    assert key in feed.results and query.call_count == 2


@patch.object(tasks, 'query_iecs', return_value=[MOVE])
def test_adapter_reads_only_live_heartbeat_and_forgets_closed_card(query, tmp_path):
    source = {'snapshot':dict(devices=[RTG])}
    latest = {}
    stop = Mock()
    def poll(stamp, keys):
        (tmp_path/'kit.json').write_text(json.dumps(dict(updated=stamp, task_requests=keys)))
        stop.wait.side_effect = [False, True]
        with patch.object(tasks.time, 'time', return_value=100):
            tasks.poll_tasks(('user','secret'), tmp_path, source, latest, stop)
    poll(90, ['rtg/H220'])
    query.assert_not_called()
    poll(99, ['rtg/H220'])
    assert latest['deviceTasks']['rtg/H220']['state'] == 'active'
    assert not any(word in repr(latest) for word in ('PRIVATE','secret','access_token'))
    poll(100, [])
    assert latest['deviceTasks'] == {} and query.call_count == 1


def test_direct_ids_preserve_precision_and_do_not_use_history():
    env = dict(ts=1000, pid=215, taskId='T-21', business_data=dict(
        machNo='H220', machType='RTG', curTime=1000, rtgCenterCoordinate='121.6457,31.3348',
        taskId='WRONG', previousCompleteCntrNo='PRIVATE'))
    rtg = direct_fix('device_state/rtg/request', 'H220', json.dumps(env), 1.)
    assert rtg['info']['taskId'] == 'T-21' and 'PRIVATE' not in repr(rtg)
    env.update(pid=610, business_data=dict(machNo='H807', machType='AIV', curTime=1000,
               longitude=121.6457, latitude=31.3348, taskId=1234567890123456789))
    truck = direct_fix('real_data/receipt', 'H807', json.dumps(env), 1.)
    assert truck['info']['taskId'] == '1234567890123456789'
    assert not any(tasks.task_id(v) for v in (None, 'null', 0, -1, 'a'*65, {'id': 123}))
