"""Offline IECS worker checks. All coordinates and identifiers are synthetic."""
import json
from contextlib import closing
from pathlib import Path
import sys
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from services import port_mqtt_readonly as monitor, port_workers as workers


ROOT = Path(__file__).resolve().parents[1]
NOW = 1735689600
FIX = dict(longitude=121.6457, latitude=31.3348, timestamp=NOW, workerNo='PRIVATE-ID',
           name='PRIVATE-NAME', phone='PRIVATE-PHONE')


@pytest.mark.parametrize('stamp', [NOW, NOW*1000, NOW*1000000, NOW*1000000000, str(NOW*1000),
                                   '2025-01-01 08:00:00', '20250101080000', '20250101080000000', '2025/01/01 08:00:00',
                                   '2025-01-01T00:00:00Z', '2025-01-01T08:00:00+08:00'])
def test_worker_projection_and_privacy(stamp):
    result = workers.normalize({'rows': [dict(FIX, timestamp=stamp)]}, NOW, monitor.xy)
    assert result['points'] == [(0., 0., NOW+10)]
    assert 'PRIVATE' not in json.dumps(result)
    assert 'longitude' not in json.dumps(result)


def test_repeat_and_bad_fixes_do_not_create_ghosts():
    rows = [
        dict(FIX, timestamp=NOW-1), dict(FIX, onlineState=0),
        dict(FIX, timestamp=NOW-10), dict(FIX, timestamp=NOW+60),
        dict(FIX, timestamp=float('nan')), dict(FIX, timestamp=None),
        dict(x=1, y=1, timestamp=NOW), dict(lng='nan', lat=31.34, timestamp=NOW),
        dict(coordinate='121.6457,31.3348', locationTime=NOW-2),
        dict(lon=123, lat=31.33, timestamp=NOW), None,
    ]
    result = workers.normalize(rows, NOW, monitor.xy)
    assert result['points'] == [(0., 0., NOW+8)]
    assert result['rejected'] == dict(duplicate=1, offline=1, age=2, time=2, coordinate=3, format=1)
    assert workers.normalize(list(reversed(rows)), NOW, monitor.xy) == result


def test_same_worker_same_report_time_keeps_located_row_in_either_order():
    valid = dict(personnelNo='W009', personnelName='样例', curTime=str(NOW*1000),
                 longitude='121.6457', latitude='31.3348')
    empty = dict(valid, longitude='', latitude='')
    for rows in ([valid, empty], [empty, valid]):
        data = workers.normalize(rows, NOW, monitor.xy)
        assert data['points'] == [(0., 0., NOW+10)] and data['rejected'] == {'duplicate':1}
    assert not workers.normalize([valid, dict(empty, curTime=str((NOW+1)*1000))], NOW+1, monitor.xy)['points']


@pytest.mark.parametrize('data,code', [([FIX], 0), ([], 2), ([{'name':'PRIVATE'}], 2),
                                      ({'other':'PRIVATE'}, 1), (TimeoutError('PRIVATE'), 1)])
def test_check_workers_never_starts_mqtt_or_prints_raw_data(monkeypatch, capsys, data, code):
    monkeypatch.setattr(sys, 'argv', ['monitor', '--check-workers'])
    monkeypatch.setattr(workers.time, 'time', lambda: NOW)
    with patch.object(monitor.iecs, 'credentials', return_value=('id','PRIVATE-SECRET')), \
            patch.object(monitor.iecs, 'query_iecs', side_effect=[data]) as query, \
            patch.object(monitor, 'client_for') as connect:
        assert monitor.main() == code
        query.assert_called_once_with('getWorker', 'id', 'PRIVATE-SECRET', _token_cache={})
        connect.assert_not_called()
    out = capsys.readouterr().out
    assert 'getWorker' in out and 'PRIVATE' not in out and '121.6457' not in out
    if code == 0:
        assert '姓名 1' in out and '工号 1' in out and '岗位 0' in out
        assert 'timestamp(int ##########)' in out and str(NOW) not in out


def test_poll_failure_clears_previous_result_and_backs_off():
    stop, latest = Mock(), {}
    stop.is_set.side_effect = [False, False, True]
    with patch.object(workers.time, 'time', return_value=NOW), \
            patch.object(workers.iecs, 'query_iecs', side_effect=[[FIX], TimeoutError('PRIVATE')]) as q:
        workers.poll_workers(('id', 'secret'), monitor.xy, latest, stop)
    assert q.call_args_list[0].kwargs['_token_cache'] is q.call_args_list[1].kwargs['_token_cache']
    assert latest['workers']['points'] == [] and '超时' in latest['workers']['error']
    assert 'PRIVATE' not in json.dumps(latest)
    assert [call.args[0] for call in stop.wait.call_args_list] == [3, 15]


@pytest.fixture
def cards():
    with closing(workers.WorkerCards()) as feed:
        yield feed


@pytest.mark.parametrize('scene', ['waisi', 'waisi_monitor'])
def test_ground_markers_follow_fixes_and_expire_in_session_only(scene, monkeypatch, cards):
    usd = pytest.importorskip('pxr.Usd')
    monkeypatch.syspath_prepend(str(ROOT/'omniverse/scripts'))
    from port_mqtt_layer import ROOT as path, monitor_key
    from port_mqtt_workers import WorkerLayer
    from port_mqtt_view import MonitorView
    stage = usd.Stage.Open(str(ROOT/'omniverse/scenes'/f'{scene}.usda'))
    layer = WorkerLayer(stage, path)
    view = MonitorView(stage, SimpleNamespace())
    data = json.loads(json.dumps(workers.normalize([FIX], NOW, monitor.xy, cards)))
    assert 'PRIVATE' not in json.dumps(data)
    data['points'].extend([[0, 700, NOW+10, 'a'*24], [-300, 620, NOW+4, 'b'*24]])
    data['total'] = 3
    layer.update(data, NOW, True)
    assert layer.summary == dict(state='live', total=3, count=2)
    view.workers = layer.summary
    view.worker_layer = layer
    status = view.status()
    assert status['workers'] == layer.summary and status['devices'] == []
    assert 'points' not in json.dumps(status)
    assert not stage.GetRootLayer().dirty
    assert not monitor_key(stage, layer.path+'/PPE/Helmet')
    assert stage.GetPrimAtPath(layer.path+'/PPE/Helmet')
    assert len(layer.transforms) == 2
    key = 'worker/' + data['points'][0][3]
    if scene == 'waisi':
        monkeypatch.syspath_prepend(str(ROOT/'omniverse/extensions/smartport.agent_panel'))
        from smartport.agent_panel.device_locations import device_map_state
        def map_workers():
            snapshot = device_map_state(stage, usd.TimeCode.Default())
            assert snapshot['map']['production']
            assert 'PRIVATE' not in json.dumps(snapshot)
            return {d['monitorKey']:d for d in snapshot['devices'] if d['kind']=='worker'}
        markers = map_workers()
        assert set(markers) == set(layer.transforms)
        assert markers[key]['position']['longitude'] == pytest.approx(FIX['longitude'], abs=1e-6)
    model = layer.transforms[key].GetPrim()
    assert model.IsInstance()
    from pxr import UsdGeom
    ring = UsdGeom.Mesh(model.GetPrototype().GetChild('Fix'))
    color = ring.GetDisplayColorPrimvar()
    assert color.GetInterpolation() == UsdGeom.Tokens.uniform
    assert len(color.Get()) == len(ring.GetFaceVertexCountsAttr().Get()) == 32
    for part in ('', '/Helmet', '/Vest', '/Fix'):
        assert monitor_key(stage, str(model.GetPath())+part) == key
    with patch('port_mqtt_view.time.time', return_value=NOW):
        assert view.detail(key)['info'] == dict(number='PRIVATE-ID', name='PRIVATE-NAME')
        assert not view.detail('worker/'+'a'*24)
        assert view.select(key) and not view.task_requests(NOW)
        view.tick()
        assert view.focus == key and view.viewport.camera_path == '/World/ProductionMonitorCamera'
        assert view.target.Get() == str(model.GetPath())
        assert tuple(view.center.Get()) == pytest.approx((0, 0, 1.46))
        lens = view.transform.Get().GetInverse()
        from pxr import Gf
        projected = []
        for height in (.08, 1.91):
            point = lens.Transform(Gf.Vec3d(0, 0, height))
            assert point[2] < 0 and abs(point[1]/point[2]) < .28125
            projected.append(.5 + point[1]/point[2]*36/20.25)
        assert projected == pytest.approx([480/767, 352/767], abs=.01)
    assert 'PRIVATE' not in stage.GetSessionLayer().ExportToString()
    moved = workers.normalize([dict(FIX, longitude=121.6458)], NOW+4, monitor.xy, cards)
    layer.update(moved, NOW+4, True)
    with patch('port_mqtt_view.time.time', return_value=NOW+4):
        view.tick(new_snapshot=True)
        assert view.center.Get()[0] == pytest.approx(layer.transforms[key].Get()[0])
    with patch('port_mqtt_view.time.time', return_value=NOW+10):
        view.tick()
        assert not view.focus and not view.select(key)
        assert view.select('overview')
        view.tick()
        assert view.viewport.camera_path == '/World/Port_Overview'
    assert layer.summary['count'] == 1 and layer.transforms[key].Get()[0] > 9
    if scene == 'waisi':
        assert map_workers()[key]['position']['longitude'] == pytest.approx(121.6458, abs=1e-6)
    assert not layer.detail(key, NOW+10)
    for payload, now, fresh, state in [(moved, NOW+10, True, 'invalid'), (moved, NOW+5, False, 'stale'),
                                        (dict(error='failed'), NOW+5, True, 'error'),
                                        (dict(points=[None, ['x', 2, 3]], updated=NOW, total=2), NOW+5, True, 'invalid'),
                                        (dict(points=[], updated=NOW, total=0), NOW+5, True, 'empty')]:
        layer.update(moved, NOW+4, True)
        layer.update(payload, now, fresh)
        assert layer.summary['state'] == state
        assert not layer.transforms and not layer.detail(key, NOW+5)
    layer.update(None, NOW+5, True)
    assert layer.summary is None and not stage.GetRootLayer().dirty
    if scene == 'waisi':
        assert not map_workers()
    layer.update(workers.normalize([{'workerNo':'X'}], NOW+5, monitor.xy, cards), NOW+5, True)
    assert layer.summary == dict(state='invalid', total=1, count=0, reason='time')

    # Yard, quay and separate bridges, with no selected yard or equipment.
    sites = [(-109, -84), (347, 651), (-194, 754), (101, 586), (683, 244)]
    all_port = [[x, y, NOW+10, f'{i:024x}'] for i, (x, y) in enumerate(sites)]
    layer.update(dict(points=all_port, updated=NOW, total=len(sites)), NOW+1, True)
    assert layer.summary['count'] == len(sites)
    assert {tuple(op.Get())[:2] for op in layer.transforms.values()} == set(sites)


def test_click_path_and_identity_survive_crossing_and_reordering(monkeypatch, cards):
    usd = pytest.importorskip('pxr.Usd')
    monkeypatch.syspath_prepend(str(ROOT/'omniverse/scripts'))
    monkeypatch.syspath_prepend(str(ROOT/'omniverse/extensions/smartport.agent_panel'))
    from port_mqtt_workers import WorkerLayer
    from port_mqtt_layer import ROOT as path
    from smartport.agent_panel.web_bridge import AgentWebBridge

    stage = usd.Stage.CreateInMemory()
    layer = WorkerLayer(stage, path, SimpleNamespace(contains=lambda x, y: True))
    a = dict(FIX, workerName='测试甲', departmentName='理货部', teamName='甲班',
             postName='理货员', companyName='测试单位')
    b = dict(FIX, workerName='测试乙', workerNo='TEST-2', longitude=121.6458)
    layer.update(workers.normalize([a,b], NOW, monitor.xy, cards), NOW, True)
    ka, kb = layer.transforms
    hit = str(layer.transforms[ka].GetPrim().GetPath()) + '/Helmet'
    viewport = SimpleNamespace(stage=stage, resolution=(100, 100),
                               request_query=lambda pixel, done: done(hit))
    bridge = AgentWebBridge()
    bridge.navigation._context = lambda: (stage, viewport)
    command = dict(action='inspect-at', cancelled=False, done=Event(),
                   payload=dict(x=.5, y=.5, live_monitor=True))
    bridge._query_scene(None, command)
    assert command['done'].is_set() and command['result']['monitorKey'] == ka
    assert '测试甲' not in json.dumps(command['result'], ensure_ascii=False)
    layer.update(workers.normalize([dict(b, longitude=121.6457), dict(a, longitude=121.6458)],
                                   NOW+2, monitor.xy, cards), NOW+2, True)
    selected = layer.detail(ka, NOW+2)
    assert selected['x'] > 9 and selected['info'] == dict(name='测试甲', number='PRIVATE-ID',
        company='测试单位', role='理货员', department='理货部', team='甲班')
    assert layer.detail(kb, NOW+2)['info']['name'] == '测试乙'
    assert {r['info']['name'] for r in layer.records(NOW+2)} == {'测试甲', '测试乙'}
    assert all(not r['info'] for r in layer.records(NOW+2, with_profiles=False))
    assert not layer.records(NOW+10)
    layer.update(workers.normalize([dict(a, workerName='测试丙')], NOW+4, monitor.xy, cards), NOW+4, True)
    assert not layer.detail(ka, NOW+4) and not layer.detail(kb, NOW+4)
    assert not stage.GetPrimAtPath(hit)
    anonymous = dict(longitude=121.6457, latitude=31.3348, timestamp=NOW)
    first, second = [workers.normalize([anonymous], NOW+5, monitor.xy, cards) for _ in range(2)]
    assert first['points'][0][3] != second['points'][0][3]


def test_production_getworker_schema_from_collection_to_agent(monkeypatch, cards):
    usd = pytest.importorskip('pxr.Usd')
    monkeypatch.syspath_prepend(str(ROOT/'omniverse/scripts'))
    monkeypatch.syspath_prepend(str(ROOT/'omniverse/extensions/smartport.agent_panel'))
    from port_mqtt_workers import WorkerLayer
    from port_mqtt_layer import ROOT as path, monitor_key
    from smartport.agent_panel import production_workers as agent

    stage = usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi_monitor.usda'))
    layer = WorkerLayer(stage, path)
    monitor_view = SimpleNamespace(worker_layer=layer)
    rows = [dict(curTime=str(NOW*1000), personnelName='测试员工'+str(i), personnelNo=f'W{i:03}',
                 personnelMachNo='TEST', staffId=f'STAFF-{i}', speed=None,
                 latitude='31.3348', longitude=str(121.6457+i*.00001)) for i in range(180)]
    payload = workers.normalize(rows, NOW, monitor.xy, cards)
    assert not payload['rejected'] and len(payload['points']) == 180
    assert all(value not in json.dumps(payload,ensure_ascii=False) for value in ['W011','测试员工','STAFF-','TEST'])
    layer.update(json.loads(json.dumps(payload)), NOW, True)
    assert layer.summary['count'] == 180

    def ask(text):
        with patch.object(agent.time, 'time', return_value=NOW+1):
            return agent.query(monitor_view, *agent.command(text))

    assert '180 个' in ask('全港有多少人')['text']
    result = ask('工号 W011 在哪里')
    assert result['key'] == ask('查询工人 测试员工11')['key']
    prim = layer.transforms[result['key']].GetPrim()
    hit = monitor_key(stage, str(prim.GetPath())+'/Vest')
    assert layer.detail(hit, NOW+1)['info'] == dict(name='测试员工11', number='W011')
    assert 'W010' in ask('人员列表第2页')['text']

    mixed = rows[:19] + rows[:8] + [dict(row, longitude='0') for row in rows[27:]]
    payload = workers.normalize(mixed, NOW, monitor.xy, cards)
    assert payload['rejected'] == dict(duplicate=8, coordinate=153)
    layer.update(payload, NOW, True)
    assert len(layer.transforms) == 19 and '19 个' in ask('全港有多少人')['text']
    assert ask('工号 W011 在哪里')['key'] == hit
    assert '位置未核实' in ask('工号 W100 在哪里')['text']
    payload['points'][0] = (0., 700., *payload['points'][0][2:])
    layer.update(payload, NOW, True)
    assert len(layer.transforms) == 18
    assert '位置未核实' in ask('工号 W000 在哪里')['text']

    for stamp, reason in [(None, '定位时间'), (str((NOW-30)*1000), '过期')]:
        layer.update(workers.normalize([dict(row, curTime=stamp) for row in rows], NOW, monitor.xy, cards),
                     NOW, True)
        assert not layer.transforms and not layer.detail(hit, NOW+1)
        assert reason in ask('全港有多少人')['text']
        entry = ask('工号 W011 在哪里')
        assert '位置未核实' in entry['text'] and '测试员工11' in entry['text'] and 'key' not in entry
        assert not layer.directory(NOW+11)
