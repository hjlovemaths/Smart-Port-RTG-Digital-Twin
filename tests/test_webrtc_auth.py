from pathlib import Path
import sys
sys.path.insert(0,str(Path('omniverse/scripts').resolve()))
from webrtc_auth import Accounts,ViewerAuth,COOKIE,activate_pending_sts_account
from starlette.responses import PlainTextResponse
import httpx,pytest

async def app(scope,receive,send):await PlainTextResponse('protected')(scope,receive,send)
@pytest.fixture
def server(tmp_path):return ViewerAuth(app,Accounts(tmp_path/'accounts.json'))
def initialize(server):server.accounts.initialize('admin','AdminTestPassword!','viewer','ViewerTestPassword!')


@pytest.mark.asyncio
async def test_monitor_startup_precedes_viewport_registration(server, monkeypatch):
    from starlette.applications import Starlette
    from unittest.mock import Mock

    initialize(server)
    host = Starlette()
    host.middleware_stack = server
    monkeypatch.setenv('SMARTPORT_MONITOR_DIR', 'test-session')
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=host), base_url='http://test',
                                 headers={'origin':'http://test'}) as client:
        await client.post('/auth/login', data={'username':'viewer','password':'ViewerTestPassword!'})
        assert 'port_monitor' not in (await client.get('/auth/me')).json()
        assert (await client.get('/api/port-monitor')).status_code == 403
        await client.post('/auth/logout')
        await client.post('/auth/login', data={'username':'admin','password':'AdminTestPassword!'})
        assert (await client.get('/auth/me')).json()['port_monitor']
        assert (await client.get('/api/port-monitor')).status_code == 503
        host.state.port_monitor = Mock()
        host.state.port_monitor.status.return_value = {'devices': []}
        assert (await client.get('/api/port-monitor')).status_code == 200
        host.state.port_monitor = None
        assert 'port_monitor' not in (await client.get('/auth/me')).json()


@pytest.mark.asyncio
async def test_roam_requires_admin_same_origin_and_active_kit(server, monkeypatch):
    from starlette.applications import Starlette
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    initialize(server)
    host = Starlette()
    host.middleware_stack = server
    monkeypatch.setenv('SMARTPORT_MONITOR_DIR', 'test-session')
    monkeypatch.setenv('SMARTPORT_MONITOR_ROAM', '1')
    url = '/api/port-roam'
    data = dict(action='roam', op='enter', mode='walk')
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=host), base_url='http://test',
                                 headers={'origin':'http://test'}) as client:
        assert (await client.post(url, json=data)).status_code == 401
        await client.post('/auth/login', data={'username':'viewer','password':'ViewerTestPassword!'})
        assert 'port_roam' not in (await client.get('/auth/me')).json()
        assert (await client.post(url, json=data)).status_code == 403
        await client.post('/auth/logout')
        await client.post('/auth/login', data={'username':'admin','password':'AdminTestPassword!'})
        assert (await client.get('/auth/me')).json()['port_roam']
        assert (await client.post(url, json=data)).status_code == 503
        host.state.port_monitor = SimpleNamespace()
        assert 'port_roam' not in (await client.get('/auth/me')).json()
        assert (await client.post(url, json=data)).status_code == 404
        submit = AsyncMock(return_value={'active':True,'mode':'walk'})
        host.state.port_monitor.roam = SimpleNamespace(submit=submit)
        assert (await client.get('/auth/me')).json()['port_roam']
        assert (await client.get(url)).status_code == 405
        assert (await client.post(url, json=data, headers={'origin':'http://other'})).status_code == 403
        assert (await client.post(url, data=data)).status_code == 415
        assert (await client.post(url, json={'bad':'x'*2048})).status_code == 413
        assert (await client.post(url, content=b'{',headers={'content-type':'application/json'})).status_code == 400
        submit.assert_not_awaited()
        response = await client.post(url, json=data)
        assert response.json() == submit.return_value and response.headers['cache-control']=='no-store'
        submit.assert_awaited_once_with(data, server.accounts.session(client.cookies[COOKIE]))
        for error, status in [(ValueError('bad'),400), (RuntimeError('busy'),503)]:
            submit.side_effect = error
            response = await client.post(url, json=data)
            assert response.status_code == status and response.json() == {'detail':str(error)}


@pytest.mark.asyncio
async def test_production_monitor_is_admin_only(server):
    from starlette.applications import Starlette
    from unittest.mock import Mock
    from port_hdt import TrackHistory

    initialize(server)
    host = Starlette()
    host.middleware_stack = server
    monitor = Mock()
    monitor.history = TrackHistory()
    monitor.yards = {}
    monitor.status.return_value = {'devices': []}
    monitor.bay_section.return_value = {'block':'34','bay':'06','lanes':{'5':[1,2]}}
    monitor.stacks.yards = {'34':Mock(bays={6:0.}),'35':object()}
    monitor.stacks.stock_number.return_value = 'TEST1234567'
    monitor.replay.active = None
    monitor.streams = {'real_data/receipt/H366': {'count':1234, 'gapMs':415}, 'plc_data/rtg/H220': {'count':41},
                       'real_data/receipt/H999': {'count':1980}}
    objects = {'rtg/H220': {'key':'rtg/H220','model':'RTG'},
               'worker/sample': {'key':'worker/sample','model':'WORKER','info':{'name':'测试甲'}},
               'ship/ST FJ': {'key':'ship/ST FJ','model':'SHIP','info':{'vslCnname':'测试船'}}}
    monitor.detail.side_effect = objects.get
    monitor.rows = {'ship/ST FJ':dict(objects['ship/ST FJ'],layoutVersion='v1',
        slots=[dict(bay=2,row=1,tier=82,size=40,cntrNo='PRIVATE')],
        structure=[dict(bayNo='01',vesselRowDTOs=[dict(rowNo='00',vesselHNum='3',tierNum='8')])])}
    host.state.port_monitor = monitor
    url = '/api/port-monitor'
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=host), base_url='http://test',
                                 headers={'origin': 'http://test'}) as client:
        assert (await client.get(url)).status_code == 401
        for role, password, expected in [('viewer','ViewerTestPassword!',403), ('admin','AdminTestPassword!',200)]:
            await client.post('/auth/login',data={'username':role,'password':password})
            assert (await client.get(url)).status_code == expected
            lookup = await client.get(url,params={'hdt':'yardLookup','owner':'ABC'})
            assert lookup.status_code==expected
            if expected==200:
                assert lookup.json()['total']==0 and lookup.headers['cache-control']=='no-store'
                assert (await client.get(url,params={'hdt':'yardLookup','owner':'*'})).status_code==400
            bays = await client.get(url,params={'shipBays':'ship/ST FJ'})
            assert bays.status_code == expected
            from unittest.mock import AsyncMock
            monitor.replay.submit = AsyncMock(return_value={'ok':True})
            zoom = {'replay':'zoom','ticket':'route','zoom':'1.5'}
            assert (await client.post(url,data=zoom)).status_code == expected
            if role=='admin':
                assert (await client.post(url,data=dict(zoom,rate='0'))).status_code == 400
                monitor.replay.submit.assert_awaited_once_with(zoom,server.accounts.session(client.cookies[COOKIE]))
            else:
                monitor.replay.submit.assert_not_awaited()
            monitor.replay.submit.reset_mock()
            camera = dict(replay='camera',ticket='route',orbit_x='12',orbit_y='-3',pan_x='2',pan_y='0',zoom='2')
            assert (await client.post(url,data=camera)).status_code == expected
            if role=='admin':
                monitor.replay.submit.assert_awaited_once_with(camera,server.accounts.session(client.cookies[COOKIE]))
                reset = dict(replay='camera',ticket='route',reset='1')
                assert (await client.post(url,data=reset)).status_code == 200
                for invalid in (dict(camera,rate='0'),dict(camera,reset='1'),dict(reset,reset='0')):
                    assert (await client.post(url,data=invalid)).status_code == 400
            else:
                monitor.replay.submit.assert_not_awaited()
            monitor.hdt_reports.query = AsyncMock(return_value={'rows':[dict(macNo='H220',oisCompletionTimeStr='2026-12-28 09:20:00')]})
            work = await client.get(url,params={'hdt':'rtg','machine':'h220','date':'2026-12-28','shift':'day'})
            assert work.status_code==expected
            if role=='admin':
                assert work.json()['rows'][0]['canReplay'] is False
                monitor.replay.offer.assert_not_called()
            else:
                monitor.hdt_reports.query.assert_not_awaited()
            plans = monitor.hdt_reports.live_plans
            plans.query = AsyncMock(return_value={'job':{'id':'A'}})
            estimate = await client.get(url,params={'hdt':'truckEta','machine':'H323'})
            assert estimate.status_code == expected
            selection = {'eta':'show','machine':'H323','task':'A'}
            assert (await client.post(url,data=selection)).status_code == expected
            if role=='admin':
                plans.query.assert_awaited_once_with(monitor,'H323')
                assert estimate.headers['cache-control']=='no-store'
                assert monitor.arrival.select.call_args.args[:3] == ('show','vehicle/H323','A')
                assert (await client.post(url,data=dict(selection,path='fake'))).status_code==400
            else:
                plans.query.assert_not_awaited()
                monitor.arrival.select.assert_not_called()
            if role=='admin':
                assert bays.json()['slots']==[[2,1,82,40,'box']]
                assert bays.json()['limits']==[[1,0,3,5]]
                assert 'PRIVATE' not in bays.text and bays.headers['cache-control']=='no-store'
                assert (await client.get(url,params={'shipBays':'rtg/H220'})).status_code == 404
                assert (await client.get(url,params={'shipBays':'ship/missing'})).status_code == 404
            analysis = dict(hdt='analysis',date='2026-12-28',shift='night',mode='bridge')
            response = await client.get(url,params=analysis)
            assert response.status_code == expected
            if role=='admin':
                assert response.json()=={'cranes':[]}
                assert response.headers['cache-control']=='no-store'
                assert (await client.get(url,params=dict(analysis,mode='other'))).status_code == 400
            topics = ['real_data/receipt/H366','plc_data/rtg/H220','missing']
            report = await client.get(url,params={'topic':topics})
            assert report.status_code == expected
            switch = await client.post(url,data={'planMode':'active'})
            assert switch.status_code == expected
            lights = await client.post(url,data={'yardLights':'34,35','yardFocus':'35'})
            assert lights.status_code == expected
            for lane in ('1','6','0'):
                params = dict(yardLights='34,35',yardFocus='35',yardLane=lane)
                assert (await client.post(url,data=params)).status_code == expected
                if role=='admin':
                    assert monitor.yard_lights[4]==int(lane)
            overview = await client.post(url,data={'yardFocus':'all','yardView':'0,.1,.9,.75'})
            assert overview.status_code == expected
            if role=='admin':
                assert monitor.yard_frame == (None,(0.,.1,.9,.75))
            view = await client.post(url,data={'yardFocus':'35','yardView':'0,.1,.9,.4'})
            assert view.status_code == expected
            if role=='admin':
                assert monitor.yard_frame == ('35',(0.,.1,.9,.4))
                assert monitor.yard_lights[1:3] == ({'34','35'},'35')
                for bad in (dict(params,yardLane='7'),dict(params,yardLane='-1'),dict(params,yardLane='1.5'),
                            dict(yardLane='1',yardLights='none'),dict(params,yardFocus='XX')):
                    assert (await client.post(url,data=bad)).status_code == 400
                assert monitor.yard_lights[4]==0
                assert (await client.post(url,data={'yardLights':'35,34','yardTypes':'16,3'})).status_code==200
                assert monitor.yard_lights[5]==(('34',3),('35',16))
                focus=dict(yardView='0,.1,.9,.5',yardFocus='all',yardMode='oblique',yardTargets='35')
                assert (await client.post(url,data=focus)).status_code==200
                assert monitor.yard_frame==(None,(0.,.1,.9,.5),'oblique',{'35'})
                for bad in (dict(focus,yardMode='unsupported'),dict(focus,yardTargets='99'),
                            dict(focus,yardFocus='35'),dict(yardLights='34',yardTypes='2,3'),
                            dict(yardLights='34',yardTypes='256'),dict(yardTypes='16'),dict(yardLights='34',yardTypes='0'),
                            {'yardLights':'XX'}, {'yardView':'0,0,1,1','yardFocus':'XX'},
                            {'yardView':'0,0,1,nan','yardFocus':'35'}):
                    assert (await client.post(url,data=bad)).status_code == 400
                assert (await client.post(url,data={'yardLights':'none'})).status_code == 200
                assert monitor.yard_lights is None
            labels = await client.post(url,data={'labelKinds':'QC,RTG'})
            fences = await client.post(url,data={'showFences':'0'})
            assert fences.status_code == expected
            if role=='admin':
                assert fences.json()=={'enabled':False} and monitor.show_fences is False
                assert (await client.post(url,data={'showFences':'1','key':'overview'})).status_code==400
                assert (await client.post(url,data={'showFences':'other'})).status_code==400
                assert (await client.post(url,data={'showFences':'1'})).json()=={'enabled':True}
            assert labels.status_code == expected
            selected = await client.post(url,data={'highlightSlot':'340652'})
            assert selected.status_code == expected
            if role=='admin':
                assert monitor.highlight[3] is None
                assert selected.json()['baySection']==monitor.bay_section.return_value
                assert selected.json()['stockNumber']=='TEST1234567'
                monitor.bay_section.assert_called_once_with('340652')
                monitor.bay_section.reset_mock()
            section = await client.post(url,data={'highlightSlot':'340652','bayView':'0,0.1,0.6,0.85'})
            assert section.status_code == expected
            if role=='admin':
                assert labels.json()['labelKinds']==['QC','RTG']
                assert monitor.highlight[1]=='340652'
                assert monitor.highlight[3]==(0.,.1,.6,.85)
                assert section.json()['baySection']==monitor.bay_section.return_value
                assert section.json()['stockNumber']=='TEST1234567'
                monitor.bay_section.assert_called_once_with('340652')
                params = {'highlightSlot':'340652','bayView':'0,0.1,0.6,0.85','closeUp':'1'}
                assert (await client.post(url,data=dict(params,closeUp='oblique'))).status_code==200
                assert monitor.highlight[4]=='oblique'
                assert (await client.post(url,data=dict(params,closeUp='obliqueBox'))).status_code==200
                assert monitor.highlight[4]=='obliqueBox'
                assert (await client.post(url,data=params)).status_code==200
                assert monitor.highlight[4] is True
                assert (await client.post(url,data=dict(params,expectedBox='TEST1234567'))).status_code==200
                prior=monitor.highlight
                assert prior[5]=='TEST1234567'
                monitor.replay.active='task-1'
                assert (await client.post(url,data=dict(params,expectedBox='TEST1234567'))).status_code==409
                monitor.replay.active=None
                assert (await client.post(url,data=dict(params,expectedBox='TEST1234568'))).status_code==409
                assert (await client.post(url,data=dict(params,expectedBox='*'))).status_code==400
                assert monitor.highlight is prior
                assert (await client.post(url,data=dict(params,closeUp='invalid'))).status_code==400
                for rect in ('0,0,-1,1','0,0,0.5,NaN','0,0,1','0.8,0,0.3,1'):
                    assert (await client.post(url,data={'highlightSlot':'340651','bayView':rect})).status_code==400
                assert monitor.highlight[1]=='340652'
                assert (await client.post(url,data={'highlightSlot':'invalid'})).status_code==400
                assert (await client.post(url,data={'highlightSlot':'clear'})).status_code==200
                assert monitor.highlight is None
                bay = dict(highlightBay='3406',bayView='0,.1,.9,.4')
                assert (await client.post(url,data=bay)).json()['baySection']==monitor.bay_section.return_value
                assert monitor.highlight[1]=='3406' and monitor.highlight[4] is True
                assert (await client.post(url,data=dict(bay,closeUp='oblique'))).status_code==200
                assert monitor.highlight[4]=='oblique'
                for invalid in ('3400','3499','XX06','340652','34-6'):
                    assert (await client.post(url,data=dict(bay,highlightBay=invalid))).status_code==400
                assert (await client.post(url,data=dict(bay,bayView='0,0,0,0'))).status_code==400
                assert monitor.highlight[1]=='3406'
                assert (await client.post(url,data={'highlightSlot':'clear'})).status_code==200
                assert monitor.highlight is None
                assert (await client.post(url,data={'labelKinds':'other'})).status_code==400
                assert (await client.post(url,data={'labelKinds':'none'})).json()['labelKinds']==[]
                assert monitor.plan_mode == switch.json()['planMode'] == 'active'
                for bad in ({'planMode':'other'},{'planMode':'off','key':'overview'}):
                    assert (await client.post(url,data=bad)).status_code==400
                assert monitor.plan_mode=='active'
                assert report.headers['cache-control']=='no-store'
                assert report.json()['now'] > 0
                assert report.json()['streams'] == {k:monitor.streams[k] for k in topics[:2]}
                assert (await client.get(url,params={'topic':['missing']*9})).status_code == 400
                monitor.status.assert_called_once_with()
            monitor.detail.assert_not_called()
            detail = await client.get(url,params={'key':'rtg/H220'})
            assert detail.status_code == expected
            ship = await client.get(url,params={'key':'ship/ST FJ'})
            assert ship.status_code == expected
            worker = await client.get(url,params={'key':'worker/sample'})
            assert worker.status_code == expected
            if role=='admin':
                assert worker.json()==objects['worker/sample']
                assert worker.headers['cache-control']=='no-store'
                assert detail.json()['key']=='rtg/H220'
                assert ship.json()==objects['ship/ST FJ']
                assert ship.headers['cache-control']=='no-store'
                assert detail.headers['cache-control']=='no-store'
                assert (await client.get(url,params={'key':'rtg/missing'})).status_code==404
            else:
                monitor.detail.assert_not_called()
            assert (await client.post(url,data={'key':'rtg/H220'})).status_code == expected
            assert (await client.post(url,data={'key':'ship/ST FJ'})).status_code == expected
            assert (await client.post(url,data={'key':'ship/ST FJ','shipView':'top'})).status_code == expected
            if role=='admin':
                monitor.select.assert_called_with('ship/ST FJ',ship_top=True)
                for bad in ({'key':'rtg/H220','shipView':'top'},{'key':'ship/ST FJ','shipView':'other'},
                            {'key':'rtg/H220','qcView':'top'},{'key':'qc/H101','qcView':'other'}):
                    assert (await client.post(url,data=bad)).status_code == 400
            assert (await client.post(url,data={'key':'qc/H101','qcView':'top'})).status_code == expected
            if role=='admin':
                monitor.select.assert_called_with('qc/H101',qc_top=True)
            assert (await client.post(url,data={'key':'rtg/H220','rtgView':'top'})).status_code == expected
            if role=='admin':
                monitor.select.assert_called_with('rtg/H220',rtg_top=True)
                assert (await client.post(url,data={'key':'qc/H101','rtgView':'top'})).status_code==400
                assert (await client.post(url,data={'key':'rtg/H220','rtgView':'other'})).status_code==400
            assert (await client.post(url,data={'key':'vehicle/沪GJ2780','truckView':'top'})).status_code==expected
            if role=='admin':
                monitor.select.assert_called_with('vehicle/沪GJ2780',truck_top=True)
                for bad in ({'key':'qc/H101','truckView':'top'},{'key':'vehicle/H1','truckView':'other'},
                            {'key':'vehicle/H1','truckView':'top','rtgView':'top'}):
                    assert (await client.post(url,data=bad)).status_code==400
            for device in ('worker/sample','vehicle/H801','rtg/H220','qc/H101','overview'):
                for mode in ('top','oblique'):
                    assert (await client.post(url,data={'key':device,'deviceView':mode})).status_code==expected
                    if role=='admin':
                        monitor.select.assert_called_with(device,device_view=mode)
            if role=='admin':
                for bad in (dict(key='qc/H101',deviceView='auto'),dict(key='unknown',deviceView='top'),
                            dict(key='qc/H101',deviceView='top',qcView='top')):
                    assert (await client.post(url,data=bad)).status_code==400
            else:
                monitor.select.assert_not_called()
            await client.post('/auth/logout')
        assert [call.args[0] for call in monitor.select.call_args_list[:6]]==['rtg/H220','ship/ST FJ','ship/ST FJ','qc/H101','rtg/H220','vehicle/沪GJ2780']
        assert monitor.select.call_count==16


@pytest.mark.asyncio
async def test_dedicated_sim2real_login_and_home(server):
    from starlette.applications import Starlette

    initialize(server)
    server.accounts.save_account('operator', 'sim2real', '', 'SimTestPassword!', True, True, 'admin')
    host = Starlette()
    host.state.smartport_sim2real_only = True
    host.middleware_stack = server
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=host), base_url='http://test',
                                 headers={'origin': 'http://test'}) as client:
        assert '登录 Sim2Real 工作台' in (await client.get('/login')).text
        assert (await client.get('/api/sim2real/state')).status_code == 401
        denied = await client.post('/auth/login', data={'username': 'viewer', 'password': 'ViewerTestPassword!'})
        assert '需要完整港区服务' in denied.text and not server.accounts.sessions
        for name, password in [('admin', 'AdminTestPassword!'), ('operator', 'SimTestPassword!')]:
            login = await client.post('/auth/login', data={'username': name, 'password': password})
            assert login.status_code == 303 and login.headers['location'] == '/sim2real'
            assert (await client.get('/')).headers['location'] == '/sim2real'
            assert (await client.get('/auth/me')).json()['sim2real_only']
            assert (await client.get('/sim2real')).text == 'protected'
            assert (await client.get('/api/sim2real/state')).text == 'protected'
            await client.post('/auth/logout')


@pytest.mark.asyncio
async def test_iecs_primary_uses_runtime_profile_and_reserves_stream_for_one_session(server, monkeypatch):
    import webrtc_auth

    profile = {'signalPort': 49210, 'targetFps': 72, 'width': 1728, 'height': 972}
    settings = {webrtc_auth.LIVESTREAM_SETTINGS + '/primaryStream/' + key: value for key, value in profile.items()}
    settings['/smartport/webrtc/iecsPrimary'] = True
    read_stream = webrtc_auth.iecs_primary_stream
    monkeypatch.setattr(webrtc_auth, 'iecs_primary_stream', lambda: read_stream(settings))
    initialize(server)
    for role in ('driver', 'iecs', 'sim'):
        server.accounts.set_driver(role, 'TestRolePassword!', role)
    options = dict(transport=httpx.ASGITransport(app=server), base_url='http://test:8011',
                   headers={'origin': 'http://test:8011'})
    async with httpx.AsyncClient(**options) as client, httpx.AsyncClient(**options) as second:
        assert (await client.get('/api/stream-config')).status_code == 401
        for role, password in [('admin','AdminTestPassword!'), ('viewer','ViewerTestPassword!'), ('sim','TestRolePassword!')]:
            await client.post('/auth/login', data={'username': role, 'password': password})
            for path in ('/api/stream-config', '/api/stream-config?spectator=1'):
                response = await client.get(path)
                assert response.status_code == 409
                assert 'streams' not in response.json()
        await client.post('/auth/login', data={'username': 'driver', 'password': 'TestRolePassword!'})
        driver_stream = (await client.get('/api/stream-config')).json()['streams'][0]
        assert driver_stream['port'] == 49050
        assert driver_stream['type'] == 'spectator'
        for user in (client, second):
            await user.post('/auth/login', data={'username': 'iecs', 'password': 'TestRolePassword!'})
        expected = {'type': 'primary', 'streamType': 'webrtc', 'port': 49210, 'targetFps': 72,
                    'width': 1728, 'height': 972, 'name': 'IECS 主画面', 'allowDynamicResize': False}
        for path in ('/api/stream-config', '/api/stream-config?spectator=1'):
            assert (await client.get(path)).json()['streams'] == [expected]
        assert (await client.post('/api/smartport-agent/navigate', json={})).status_code == 403
        assert (await second.get('/api/stream-config')).status_code == 409
        await client.post('/auth/release')
        assert (await second.get('/api/stream-config')).json()['streams'] == [expected]
        settings['/smartport/webrtc/iecsPrimary'] = False
        assert (await client.get('/api/stream-config')).json()['streams'][0]['type'] == 'spectator'


@pytest.mark.asyncio
async def test_itk06_is_bound_to_rtg06_without_replacing_rtg01(server):
 initialize(server)
 server.accounts.set_driver('RTG01','RTGTestPassword!','rtg_driver')
 original=server.accounts.read()['RTG01']
 base='http://test:8011'
 async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server),base_url=base,headers={'origin':base}) as c:
  await c.post('/auth/login',data={'username':'admin','password':'AdminTestPassword!'})
  assert (await c.post('/auth/rtg06-driver-account',data={'username':'ITK06','password':'RTG06TestPassword!'})).status_code==200
  assert server.accounts.read()['RTG01']==original
  login=await c.post('/auth/login',data={'username':'ITK06','password':'RTG06TestPassword!'})
  assert login.headers['location']=='/rtg06-driver'
  assert (await c.get('/auth/me')).json()['role']=='rtg06_driver'
  assert (await c.get('/rtg06-driver')).status_code==200
  assert (await c.get('/rtg-driver')).headers['location']=='/rtg06-driver'
  assert (await c.post('/api/rtg06-driver/input',json={'hoist':1})).status_code==200
  assert (await c.get('/api/stream-config')).json()['streams'][0]['port']==49080
  for path in ('/api/rtg-driver/state','/api/truck-driver/state','/api/iecs/state','/auth/rtg06-driver-account'):
   assert (await c.get(path)).status_code==403
  await c.post('/auth/login',data={'username':'RTG01','password':'RTGTestPassword!'})
  assert (await c.get('/api/rtg06-driver/state')).status_code==403
  assert (await c.get('/api/rtg-driver/state')).status_code==200


@pytest.mark.asyncio
async def test_sim_account_is_limited_to_its_debug_workbench(server):
 initialize(server)
 server.accounts.set_driver('iecs','IecsTestPassword!','iecs')
 async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server),base_url='http://test:8011',headers={'origin':'http://test:8011'}) as c:
  await c.post('/auth/login',data={'username':'iecs','password':'IecsTestPassword!'})
  assert (await c.get('/api/sim/state')).status_code==403
  assert (await c.get('/api/sim/pointcloud/'+'0'*32+'/ply')).status_code==403
  await c.post('/auth/login',data={'username':'admin','password':'AdminTestPassword!'})
  assert (await c.post('/auth/sim-account',data={'username':'sim','password':'SimTestPassword!'})).status_code==200
  login=await c.post('/auth/login',data={'username':'sim','password':'SimTestPassword!'})
  assert login.headers['location']=='/sim?spectator=1'
  assert (await c.get('/sim?spectator=1')).status_code==200
  assert (await c.get('/api/sim/state')).status_code==200
  assert (await c.get('/api/sim/pointcloud/'+'0'*32+'/ply')).status_code==200
  assert (await c.post('/api/sim/command',json={'action':'stop'})).status_code==200
  assert (await c.post('/api/sim/command',json={'action':'stop'},headers={'origin':'http://other'})).status_code==403
  for path in ('/api/iecs/state','/api/smartport-agent/state','/api/rtg-driver/state','/auth/sim-account'):
   assert (await c.get(path)).status_code==403
  assert (await c.get('/api/stream-config')).json()['streams'][0]['type']=='spectator'

@pytest.mark.asyncio
async def test_iecs_account_enters_workbench_with_only_iecs_controls(server):
 initialize(server)
 async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server),base_url='http://test:8011',headers={'origin':'http://test:8011'}) as c:
  await c.post('/auth/login',data={'username':'viewer','password':'ViewerTestPassword!'})
  assert (await c.get('/api/iecs/state')).status_code==403
  assert (await c.get('/api/iecs/order-review?order_id=IECS-00001')).status_code==403
  assert (await c.get('/api/iecs/order-evidence?order_id=IECS-00001')).status_code==403
  assert (await c.get('/api/iecs/agent/state')).status_code==403
  assert (await c.post('/api/iecs/agent/send',json={'text':'目前进度'})).status_code==403
  assert (await c.post('/api/iecs/agent/settings',json={})).status_code==403
  assert (await c.post('/api/iecs/navigate',json={'zoom':1})).status_code==403
  assert (await c.get('/api/iecs/device-map')).status_code==403
  assert (await c.post('/api/iecs/inspect-at',json={'x':.5,'y':.5})).status_code==403
  assert (await c.post('/api/iecs/device-view',json={'id':'/World/STSControls/STS_01'})).status_code==403
  assert (await c.post('/api/smartport-agent/container-at',json={'x':.5,'y':.5})).status_code==403
  assert (await c.get('/api/smartport-agent/device-map')).status_code==403
  assert (await c.post('/auth/iecs-account',data={'username':'iecs','password':'IecsTestPassword!'})).status_code==403
  await c.post('/auth/login',data={'username':'admin','password':'AdminTestPassword!'})
  assert (await c.post('/auth/iecs-account',data={'username':'iecs','password':'IecsTestPassword!'})).status_code==200
  login=await c.post('/auth/login',data={'username':'iecs','password':'IecsTestPassword!'})
  assert login.headers['location']=='/iecs?spectator=1'
  assert (await c.get('/iecs?spectator=1')).status_code==200
  assert (await c.post('/api/smartport-agent/inspect-at',json={'x':.5,'y':.5})).status_code==403
  assert (await c.post('/api/smartport-agent/device-view',json={'id':'/World/STSControls/STS_01'})).status_code==403
  assert (await c.get('/auth/me')).json()['role']=='iecs'
  assert (await c.post('/api/iecs/command',json={'action':'pause'})).status_code==200
  assert (await c.post('/api/iecs/command',json={'action':'pause'},headers={'origin':'http://other'})).status_code==403
  assert (await c.get('/api/iecs/events')).status_code==200
  assert (await c.get('/api/iecs/order-review?order_id=IECS-00001')).status_code==200
  assert (await c.get('/api/iecs/order-evidence?order_id=IECS-00001')).status_code==200
  assert (await c.get('/api/iecs/agent/state')).status_code==200
  assert (await c.post('/api/iecs/agent/send',json={'text':'目前进度'})).status_code==200
  assert (await c.post('/api/iecs/agent/send',json={'text':'目前进度'},headers={'origin':'http://other'})).status_code==403
  assert (await c.post('/api/iecs/agent/settings',json={})).status_code==200
  assert (await c.post('/api/iecs/agent/settings',json={},headers={'origin':'http://other'})).status_code==403
  assert (await c.post('/api/iecs/navigate',json={'zoom':1})).status_code==200
  assert (await c.get('/api/iecs/device-map')).status_code==200
  assert (await c.post('/api/iecs/inspect-at',json={'x':.5,'y':.5})).status_code==200
  assert (await c.post('/api/iecs/device-view',json={'id':'/World/STSControls/STS_01'})).status_code==200
  assert (await c.post('/api/iecs/inspect-at',json={'x':.5,'y':.5},headers={'origin':'http://other'})).status_code==403
  assert (await c.get('/api/stream-config')).json()['streams'][0]['port'] in (49020,49030,49040)
  for path in ('/api/smartport-agent/send','/api/smartport-agent/settings','/api/smartport-agent/navigate','/api/rtg-driver/input','/auth/rtg-driver-account'):
   assert (await c.post(path,json={})).status_code==403

@pytest.mark.asyncio
async def test_setup_only_on_loopback_and_stores_hashes(server):
 async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server,client=('192.168.6.90',123)),base_url='http://host:8011') as c:
  assert (await c.post('/auth/setup',headers={'origin':'http://host:8011'},data={})).status_code==403
 initialize(server)
 assert server.accounts.path.read_bytes().startswith(b'SQLite format 3\0')
 assert b'AdminTestPassword' not in server.accounts.path.read_bytes()
 with pytest.raises(ValueError):initialize(server)
@pytest.mark.asyncio
async def test_login_roles_and_logout(server):
 initialize(server)
 async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server),base_url='http://test:8011',headers={'origin':'http://test:8011'}) as c:
  assert (await c.get('/')).status_code==303
  assert (await c.get('/api/smartport-agent/state')).status_code==401
  assert (await c.post('/auth/login',data={'username':'viewer','password':'wrong'})).status_code==400
  r=await c.post('/auth/login',data={'username':'viewer','password':'ViewerTestPassword!'})
  assert r.status_code==303 and r.headers['location']=='/?spectator=1'
  assert 'HttpOnly' in r.headers['set-cookie']
  assert (await c.get('/')).headers['location']=='/?spectator=1'
  assert (await c.get('/?spectator=1')).status_code==200
  for path in ('navigate','send','settings','view'):
   assert (await c.post('/api/smartport-agent/'+path,json={})).status_code==403
  assert (await c.get('/api/transfer-camera/state')).status_code==200
  assert (await c.post('/api/transfer-camera/state',json={})).status_code==403
  assert (await c.post('/api/smartport-agent/cinema',json={'action':'resume'})).status_code==403
  assert len((await c.get('/api/stream-config')).json()['streams'])==1
  token=c.cookies.get(COOKIE)
  assert (await c.post('/auth/logout')).status_code==303
  assert server.accounts.session(token) is None
  await c.post('/auth/login',data={'username':'admin','password':'AdminTestPassword!'})
  assert (await c.post('/api/smartport-agent/navigate',json={})).status_code==200
@pytest.mark.asyncio
async def test_csrf_expiry_and_throttle(server):
 initialize(server)
 async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server),base_url='http://test:8011') as c:
  assert (await c.post('/auth/login',data={})).status_code==403
 token=server.accounts.login('viewer','ViewerTestPassword!','x')
 server.accounts.sessions[token]['expires']=0
 assert server.accounts.session(token) is None
 for _ in range(8):
  with pytest.raises(ValueError):server.accounts.login('viewer','wrong','x')
 with pytest.raises(ValueError,match='尝试次数'):server.accounts.login('viewer','ViewerTestPassword!','x')

def test_three_viewer_sessions_have_distinct_streams_and_expiry(server):
 initialize(server)
 sessions=[server.accounts.session(server.accounts.login('viewer','ViewerTestPassword!',str(i))) for i in range(4)]
 assert [server.accounts.spectator_port(s) for s in sessions[:3]]==[49020,49030,49040]
 with pytest.raises(ValueError,match='均已占用'):server.accounts.spectator_port(sessions[3])
 sessions[0]['lease_until']=0
 assert server.accounts.spectator_port(sessions[3])==49020


@pytest.mark.asyncio
async def test_admin_creates_driver_account_login_routes_and_driver_cannot_administer(server):
 initialize(server)
 async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server),base_url='http://test:8011',headers={'origin':'http://test:8011'}) as c:
  await c.post('/auth/login',data={'username':'viewer','password':'ViewerTestPassword!'})
  assert (await c.post('/auth/driver-account',data={'username':'driver','password':'DriverTestPassword!'})).status_code==403
  await c.post('/auth/login',data={'username':'admin','password':'AdminTestPassword!'})
  assert (await c.get('/auth/driver-account')).status_code==200
  assert (await c.get('/driver')).headers['location']=='/'
  assert (await c.post('/auth/driver-account',data={'username':'admin','password':'DriverTestPassword!'})).status_code==400
  assert (await c.post('/auth/driver-account',data={'username':'driver','password':'DriverTestPassword!'})).status_code==200
  assert b'DriverTestPassword!' not in server.accounts.path.read_bytes()
  response=await c.post('/auth/login',data={'username':'driver','password':'DriverTestPassword!'})
  assert response.headers['location']=='/driver'
  assert (await c.get('/')).headers['location']=='/driver'
  assert (await c.get('/driver')).status_code==200
  assert (await c.get('/auth/me')).json()['role']=='driver'
  stream=(await c.get('/api/stream-config')).json()['streams']
  assert len(stream)==1 and stream[0]['type']=='spectator' and stream[0]['port']==49050
  assert all(s['port']!=49100 for s in stream)
  assert (await c.post('/api/truck-driver/input',json={'throttle':1})).status_code==200
  for path in ('/api/smartport-agent/state','/api/smartport-agent/view','/api/speech/transcribe','/auth/driver-account'):
   assert (await c.get(path)).status_code==403
  assert (await c.get('/static/smartport-driver.js')).status_code==200
  assert (await c.post('/static/smartport-driver.js')).status_code==403
  token=c.cookies.get(COOKIE);session=server.accounts.session(token)
  await c.post('/auth/logout');assert session['driver_released']


def test_driver_password_rotation_revokes_old_session_and_preserves_other_roles(server):
 initialize(server);before=server.accounts.read()
 server.accounts.set_driver('driver','DriverTestPassword!')
 token=server.accounts.login('driver','DriverTestPassword!','driver-ip')
 session=server.accounts.session(token)
 with pytest.raises(ValueError):server.accounts.set_driver('otherdriver','OtherDriverPassword!')
 server.accounts.set_driver('driver','ReplacementPassword!')
 assert server.accounts.session(token) is None and session['driver_released']
 assert all(server.accounts.read()[name]==record for name,record in before.items())


def test_stream_allocation_skips_unavailable_servers(tmp_path):
 accounts=Accounts(tmp_path/'accounts.json',available_ports=lambda:(49030,49040))
 accounts.initialize('admin','AdminTestPassword!','viewer','ViewerTestPassword!')
 session=accounts.session(accounts.login('viewer','ViewerTestPassword!','x'))
 assert accounts.spectator_port(session)==49030


@pytest.mark.asyncio
async def test_simultaneous_roles_keep_distinct_entrypoints_and_streams(server):
 initialize(server);server.accounts.set_driver('driver','DriverTestPassword!')
 transport=httpx.ASGITransport(app=server)
 clients=[httpx.AsyncClient(transport=transport,base_url='http://test:8011',headers={'origin':'http://test:8011'}) for _ in range(3)]
 try:
  admin,driver,viewer=clients
  for client,name,password in ((admin,'admin','AdminTestPassword!'),(driver,'driver','DriverTestPassword!'),(viewer,'viewer','ViewerTestPassword!')):
   assert (await client.post('/auth/login',data={'username':name,'password':password})).status_code==303
  assert (await admin.get('/auth/me')).json()['initial_view_pending']
  assert not (await driver.get('/auth/me')).json()['initial_view_pending']
  assert (await admin.get('/driver')).headers['location']=='/'
  assert (await driver.get('/')).headers['location']=='/driver'
  assert (await viewer.get('/driver')).headers['location']=='/?spectator=1'
  assert (await driver.get('/api/stream-config')).json()['streams'][0]['port']==49050
  assert (await viewer.get('/api/stream-config')).json()['streams'][0]['port'] in (49020,49030,49040)
  assert (await admin.get('/api/stream-config')).text=='protected'
  for client in (viewer,driver):
   assert (await client.post('/api/session/initial-view')).status_code==403
  assert (await admin.post('/api/truck-driver/acquire',json={})).status_code==403
 finally:
  for client in clients:await client.aclose()


@pytest.mark.asyncio
async def test_rtg_account_controls_only_rtg_and_does_not_revoke_truck(server):
 initialize(server);server.accounts.set_driver('ITK01','DriverTestPassword!')
 transport=httpx.ASGITransport(app=server)
 async with httpx.AsyncClient(transport=transport,base_url='http://test:8011',headers={'origin':'http://test:8011'}) as admin, httpx.AsyncClient(transport=transport,base_url='http://test:8011',headers={'origin':'http://test:8011'}) as truck, httpx.AsyncClient(transport=transport,base_url='http://test:8011',headers={'origin':'http://test:8011'}) as rtg:
  await admin.post('/auth/login',data={'username':'admin','password':'AdminTestPassword!'})
  await truck.post('/auth/login',data={'username':'ITK01','password':'DriverTestPassword!'})
  truck_session=server.accounts.session(truck.cookies.get(COOKIE))
  response=await admin.post('/auth/rtg-driver-account',data={'username':'RTG01','password':'RTGTestPassword!'})
  assert response.status_code==200 and '账号管理' in response.text and '主 RTG' in response.text
  assert (await rtg.post('/auth/login',data={'username':'RTG01','password':'RTGTestPassword!'})).headers['location']=='/rtg-driver'
  assert (await rtg.get('/')).headers['location']=='/rtg-driver'
  assert (await rtg.get('/driver')).headers['location']=='/rtg-driver'
  assert (await rtg.get('/rtg-driver')).status_code==200
  assert (await rtg.get('/api/stream-config')).json()['streams'][0]['port']==49060
  assert (await truck.get('/api/stream-config')).json()['streams'][0]['port']==49050
  assert (await admin.get('/rtg-driver')).headers['location']=='/'
  for actor in (admin,truck):assert (await actor.post('/api/rtg-driver/input',json={})).status_code==403
  for path in ('/api/truck-driver/input','/api/smartport-agent/navigate','/api/session/initial-view','/auth/driver-account'):
   assert (await rtg.post(path,json={})).status_code==403
  assert (await rtg.post('/api/rtg-driver/input',json={'gantry':1})).status_code==200
  assert (await rtg.get('/api/rtg-driver/input')).status_code==405
  await rtg.post('/auth/logout')
  assert server.accounts.session(truck.cookies.get(COOKIE)) is truck_session
  assert not truck_session.get('driver_released')
  assert (await truck.post('/api/truck-driver/input',json={'throttle':1})).status_code==200


def test_rtg_password_update_preserves_truck_and_admin_accounts(server):
 initialize(server);server.accounts.set_driver('ITK01','DriverTestPassword!')
 before=server.accounts.read();server.accounts.set_driver('RTG01','RTGTestPassword!','rtg_driver')
 token=server.accounts.login('RTG01','RTGTestPassword!','rtg-ip')
 with pytest.raises(ValueError):server.accounts.set_driver('ITK01','RTGTestPassword!','rtg_driver')
 with pytest.raises(ValueError):server.accounts.set_driver('RTG02','RTGTestPassword!','rtg_driver')
 server.accounts.set_driver('RTG01','RTGReplacementPassword!','rtg_driver')
 assert server.accounts.session(token) is None
 assert all(server.accounts.read()[name]==record for name,record in before.items())


@pytest.mark.asyncio
async def test_sts_account_is_separate_from_truck_rtg_and_admin(server):
 initialize(server);server.accounts.set_driver('ITK01','DriverTestPassword!');server.accounts.set_driver('RTG01','RTGTestPassword!','rtg_driver')
 transport=httpx.ASGITransport(app=server)
 async with httpx.AsyncClient(transport=transport,base_url='http://test:8011',headers={'origin':'http://test:8011'}) as admin, httpx.AsyncClient(transport=transport,base_url='http://test:8011',headers={'origin':'http://test:8011'}) as sts, httpx.AsyncClient(transport=transport,base_url='http://test:8011',headers={'origin':'http://test:8011'}) as rtg:
  await admin.post('/auth/login',data={'username':'admin','password':'AdminTestPassword!'})
  await rtg.post('/auth/login',data={'username':'RTG01','password':'RTGTestPassword!'})
  assert (await admin.post('/auth/sts-driver-account',data={'username':'STS01','password':'STSTestPassword!'})).status_code==200
  assert (await sts.post('/auth/login',data={'username':'STS01','password':'STSTestPassword!'})).headers['location']=='/sts-driver'
  assert (await sts.get('/auth/me')).json()['role']=='sts_driver'
  assert (await sts.get('/api/stream-config')).json()['streams'][0]['port']==49070
  assert (await rtg.get('/api/stream-config')).json()['streams'][0]['port']==49060
  assert (await sts.post('/api/sts-driver/input',json={})).status_code==200
  assert (await sts.post('/api/rtg-driver/input',json={})).status_code==403
  assert (await sts.post('/api/truck-driver/input',json={})).status_code==403
  assert (await rtg.post('/api/sts-driver/input',json={})).status_code==403
  assert (await admin.post('/api/sts-driver/input',json={})).status_code==403
  assert (await sts.post('/api/smartport-agent/navigate',json={})).status_code==403


def test_pending_sts_role_activates_only_under_new_auth_without_overwriting(server):
 initialize(server);before=server.accounts.read()
 other=Accounts(server.accounts.path.with_name('temporary.json'))
 other.initialize('admin','AdminTestPassword!','viewer','ViewerTestPassword!')
 other.set_driver('STS01','STSTestPassword!','sts_driver')
 import json
 pending=server.accounts.path.with_name('pending-sts-account.json')
 pending.write_text(json.dumps({'username':'STS01','record':other.read()['STS01']}),encoding='utf-8')
 assert 'STS01' not in server.accounts.read()
 activate_pending_sts_account(server.accounts)
 assert not pending.exists()
 assert all(server.accounts.read()[name]==value for name,value in before.items())
 assert server.accounts.session(server.accounts.login('STS01','STSTestPassword!','x'))['role']=='sts_driver'
