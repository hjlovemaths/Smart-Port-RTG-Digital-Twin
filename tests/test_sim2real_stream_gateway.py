from types import SimpleNamespace
from pathlib import Path
import json
import sys

import pytest
from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))
import sim2real_stream_gateway as stream
import sim2real_yard_scan as yard


class View:
    def __init__(self):
        self.stage = object()
        self.jpeg_frame = None
        self.error = ''
        self.frames = 0
        self.closed = False
        self.camera = 'overview'

    def set_time_code(self, frame):
        self.frame = frame

    def tick(self):
        self.frames += 1
        self.jpeg_frame = b'first native image'

    def set_camera(self, camera):
        self.camera = camera

    def stats(self):
        return {'resolution': (960, 600), 'target_fps': 12}

    def close(self):
        self.closed = True


class Simulation:
    def __init__(self, stage, set_time_code):
        self.status = 'ready'
        self.set_time_code = set_time_code
        self.closed = False

    def tick(self, dt):
        self.set_time_code(dt)

    def state(self):
        return {'status': self.status, 'message': ''}

    def command(self, payload):
        self.status = 'solving' if payload['action'] == 'run' else 'ready'

    def close(self):
        self.closed = True


class YardView(View):
    def __init__(self, stage):
        super().__init__()
        self.stage = stage
        self.device = ''

    def sample(self, device, camera, task='scan', slot=None):
        if (device, camera) != (self.device, self.camera):
            self.jpeg_frame = None
        self.device, self.camera = device, camera
        if task == 'corners':
            return {'scan': {'id': device}, 'cornerFocus': slot or '17/1'}
        return {'scan': {'id': device}} if device else {'devices': [{'id': 'RTG_220'}]}

    def tick(self):
        self.frames += 1
        self.jpeg_frame = f'{self.device}/{self.camera}'.encode()


def make_workbench():
    gateway = stream.Sim2RealStream(View, Simulation)
    stage = object()
    gateway.yard = yard.YardStream(YardView, lambda: stage)
    return gateway, dict(role='sim2real', expires=stream.time.time() + 120)


def test_switch_drops_previous_grab_and_rejects_late_opens_and_pagehide(monkeypatch):
    gateway, session = make_workbench()

    def select(name, seq):
        return gateway.dispatch('sim2real_select', 'a', session, dict(module=name, generation=seq))

    assert select('grab', 1)['ready']
    gateway.dispatch('sim2real_stream_command', 'a', session, {'action': 'open'}, 1)
    gateway.tick()
    original, simulation = gateway._view, gateway._simulation
    monkeypatch.setattr(stream.render_guard, 'cleanup_pending', lambda: True)
    assert not select('yard-scan', 2)['ready']
    assert original.closed and simulation.closed and not gateway.running()
    yard_request = dict(device='RTG_220', camera='follow')
    with pytest.raises(stream.StreamCommandError) as busy:
        gateway.dispatch('sim2real_yard_scan', 'a', session, yard_request, 2)
    assert busy.value.status == 503 and gateway.yard._view is None
    monkeypatch.setattr(stream.render_guard, 'cleanup_stalled', lambda: True)
    with pytest.raises(stream.StreamCommandError, match='回收超时'):
        select('yard-scan', 2)
    monkeypatch.setattr(stream.render_guard, 'cleanup_pending', lambda: False)
    assert select('yard-scan', 2)['ready']
    state = gateway.dispatch('sim2real_yard_scan', 'a', session, yard_request, 2)
    old = gateway.yard._view
    for name, seq in [('grab', 1), ('', 1), ('grab', 2)]:
        with pytest.raises(stream.StreamCommandError, match=stream.STALE_SELECTION):
            select(name, seq)
    for stale in (1, None, 2):
        with pytest.raises(stream.StreamCommandError, match=stream.STALE_SELECTION):
            gateway.dispatch('sim2real_stream_command', 'a', session, {'action': 'open'}, stale)
    assert not old.closed and not gateway.running()
    assert select('cpgs', 3)['ready']
    assert old.closed and not gateway.yard.matches('a', state['viewId'])
    assert select('', 3)['ready']
    with pytest.raises(stream.StreamCommandError, match=stream.STALE_SELECTION):
        select('cpgs', 3)
    gateway.close()


def test_leaving_grab_respects_other_viewers_and_unrelated_systems():
    gateway, session = make_workbench()
    admin = dict(session, role='admin')
    for token, user in [('a', session), ('b', admin)]:
        gateway.select_module(token, user, dict(module='grab', generation=1))
        gateway.dispatch('sim2real_stream_command', token, user, {'action': 'open'}, 1)
        gateway.tick()
    shared = gateway._view
    gateway.select_module('a', session, dict(module='yard-scan', generation=2))
    assert not shared.closed and gateway.state_for('b')['streamReady']
    assert gateway.dispatch('sim2real_stream_command', 'b', admin, {'action': 'open'}, 1)['controller']
    gateway.dispatch('sim2real_yard_scan', 'a', session, dict(device='', camera='overview'), 2)
    other = gateway.yard._view
    gateway.select_module('b', admin, dict(module='', generation=1))
    assert shared.closed and not other.closed
    gateway.select_module('a', session, dict(module='', generation=2))
    assert other.closed


def test_abandoned_grab_stream_cannot_extend_a_page_lease(monkeypatch):
    clock = SimpleNamespace(now=100.)
    monkeypatch.setattr(stream, 'time', SimpleNamespace(monotonic=lambda: clock.now, time=lambda: clock.now))
    gateway, session = make_workbench()
    gateway.select_module('a', session, dict(module='grab', generation=1))
    gateway.dispatch('sim2real_stream_command', 'a', session, {'action': 'open'}, 1)
    gateway.tick()
    for _ in range(stream.POLL_IDLE_SECONDS + 1):
        clock.now += 1
        gateway.frame_for('a', renew=False)
        gateway.tick()
    assert not gateway.running()


def test_commit_guard_defers_only_new_views(monkeypatch):
    gateway, session = make_workbench()
    gateway.command('a', session, {'action': 'open'})
    gateway.tick()
    monkeypatch.setattr(stream.render_guard, 'available_commit', lambda: 80 * 1024**2)
    assert gateway.command('a', session, {'action': 'open'})['streamReady']
    with pytest.raises(stream.StreamCommandError, match='内存不足'):
        gateway.yard.command('b', session, dict(device='', camera='overview'))
    gateway.select_module('a', session, dict(module='', generation=1))
    with pytest.raises(stream.StreamCommandError, match='内存不足'):
        gateway.command('b', session, {'action': 'open'})
    assert gateway._owner is None and gateway.yard._view is None
    monkeypatch.setattr(stream.render_guard, 'available_commit', lambda: 8 * 1024**3)
    assert gateway.command('b', session, {'action': 'open'})['controller']
    gateway.close()


def test_switch_at_low_commit_retries_without_reopening_old_scene(monkeypatch):
    gateway, session = make_workbench()
    gateway.select_module('a', session, dict(module='grab', generation=1))
    gateway.dispatch('sim2real_stream_command', 'a', session, {'action': 'open'}, 1)
    original = gateway._view
    gateway.select_module('a', session, dict(module='yard-scan', generation=2))
    assert original.closed
    # Measured headroom after retiring a four-camera view on the 1080p port.
    monkeypatch.setattr(stream.render_guard, 'available_commit', lambda: 4604 * 1024**2)
    request = ('sim2real_yard_scan', 'a', session, dict(device='', camera='overview'), 2)
    with pytest.raises(stream.StreamCommandError, match='内存不足') as busy:
        gateway.dispatch(*request)
    assert busy.value.status == 503 and gateway.yard._view is None
    assert '6 GiB' in str(busy.value) and '4604 MiB' in str(busy.value)
    monkeypatch.setattr(stream.render_guard, 'available_commit', lambda: stream.render_guard.MIN_COMMIT_BYTES)
    assert gateway.dispatch(*request)['viewId']
    assert not gateway.running()
    gateway.close()


def test_critical_pressure_revokes_grab_controller_and_stops_mjpeg(monkeypatch):
    gateway, session = make_workbench()
    gateway.command('a', session, {'action': 'open'})
    gateway.tick()
    current = gateway._view
    gateway._next_memory_check = 0
    monkeypatch.setattr(stream.render_guard, 'available_commit', lambda: 2510 * 1024**2)
    gateway.tick()
    state = gateway.state_for('a')
    assert current.closed and not state['controller'] and not gateway.running()
    assert gateway.frame_for('a')[1] is None
    assert state['status'] == 'error' and state['message'] == stream.render_guard.PRESSURE_MESSAGE
    gateway.close()


def test_critical_pressure_retires_newest_view_and_keeps_existing_viewer(monkeypatch):
    gateway, session = make_workbench()
    gateway.command('a', session, {'action': 'open'})
    gateway.yard.command('b', session, dict(device='', camera='overview'))
    gateway.yard._opened_at = gateway._opened_at + 1
    yard_view = gateway.yard._view
    monkeypatch.setattr(stream.render_guard, 'available_commit', lambda: 3 * 1024**3)
    gateway.tick()
    assert not yard_view.closed
    gateway._next_memory_check = 0
    monkeypatch.setattr(stream.render_guard, 'available_commit', lambda: 1024**3)
    gateway.tick()
    assert yard_view.closed and gateway.state_for('a')['streamReady']
    assert gateway.yard._error == stream.render_guard.PRESSURE_MESSAGE
    gateway.tick()
    assert gateway.running()
    gateway.close()


@pytest.mark.asyncio
async def test_select_http_generations_and_stale_stream(monkeypatch):
    from httpx import ASGITransport, AsyncClient
    from starlette.applications import Starlette

    gateway, session = make_workbench()
    app = Starlette()

    async def authenticated(scope, receive, send):
        scope.update(smartport_session_token='a', smartport_session=session)
        await app(scope, receive, send)

    async def execute(action, params):
        try:
            return gateway.dispatch(action, **params)
        except stream.StreamCommandError as error:
            return dict(error=str(error), statusCode=error.status)

    async def switch_away():
        gateway.select_module('a', session, dict(module='amls', generation=20))
        gateway.tick()

    kit = SimpleNamespace(app=SimpleNamespace(get_app=lambda: SimpleNamespace(next_update_async=switch_away)))
    monkeypatch.setitem(sys.modules, 'omni', SimpleNamespace(kit=kit))
    monkeypatch.setitem(sys.modules, 'omni.kit', kit)
    monkeypatch.setitem(sys.modules, 'omni.kit.app', kit.app)
    stream.install_routes(app, gateway, execute)
    async with AsyncClient(transport=ASGITransport(app=authenticated), base_url='http://test/api/sim2real/') as client:
        for bad in [None, {}, {'module': 'other', 'generation': 1}, *(
                dict(module='grab', generation=value) for value in [True, -1, 0, '1', 2**53])]:
            assert (await client.post('select', json=bad)).status_code == 400
        assert (await client.post('select', json=dict(module='grab', generation=10))).json()['ready']
        headers = {'X-Sim2Real-Generation': '10'}
        assert (await client.post('command', json={'action': 'open'}, headers=headers)).status_code == 200
        gateway.tick()
        assert (await client.get('state', headers=headers)).json()['streamReady']
        video = await client.get('stream?attempt=1&generation=10')
        assert video.content.count(b'first native image') == 1
        assert not gateway.running()
        for result in [await client.get('state', headers=headers), await client.get('stream?generation=10'),
                       await client.post('command', json={'action': 'open'}, headers=headers),
                       await client.post('select', json=dict(module='', generation=10))]:
            assert result.status_code == 409 and result.headers['X-Sim2Real-Stale'] == '1'
        assert gateway.current('a', 'amls', 20)
    gateway.close()


@pytest.mark.asyncio
async def test_select_requires_simulation_access_same_origin_and_post():
    from httpx import ASGITransport, AsyncClient
    from starlette.applications import Starlette
    from webrtc_auth import COOKIE, ViewerAuth

    gateway, session = make_workbench()
    app = Starlette()

    async def execute(action, params):
        return gateway.dispatch(action, **params)

    stream.install_routes(app, gateway, execute)
    sessions = {role: dict(session, role=role) for role in ('admin', 'sim2real', 'viewer', 'product')}
    accounts = SimpleNamespace(configured=lambda: True, session=sessions.get)
    auth = ViewerAuth(app, accounts, devices=object())
    async with AsyncClient(transport=ASGITransport(app=auth), base_url='http://test/api/sim2real/',
                           headers={'Origin': 'http://test'}) as client:
        body = dict(module='grab', generation=1)
        assert (await client.post('select', json=body)).status_code == 401
        for role in sessions:
            client.cookies.set(COOKIE, role)
            if role in ('admin', 'sim2real'):
                assert (await client.get('select')).status_code == 405
                assert (await client.post('select', headers={'Origin': 'http://other'}, json=body)).status_code == 403
                assert (await client.post('select', json=body)).json()['ready']
            else:
                assert (await client.post('select', json=body)).status_code == 403
    gateway.close()


@pytest.mark.asyncio
async def test_yard_scan_routes_keep_live_images_bound_to_the_selected_rtg(monkeypatch):
    from httpx import ASGITransport, AsyncClient
    from starlette.applications import Starlette

    stage = object()
    session = {'role': 'sim2real', 'expires': stream.time.time() + 120}
    gateway = stream.Sim2RealStream(View, Simulation)
    gateway.yard = yard.YardStream(YardView, lambda: stage)
    app = Starlette()

    async def authenticated(scope, receive, send):
        scope.update(smartport_session_token='first', smartport_session=session)
        await app(scope, receive, send)

    async def execute(action, params):
        assert action == 'sim2real_yard_scan'
        return gateway.yard.command(**params)

    async def switch_rtg():
        gateway.yard.command('first', session, {'device': 'RTG_23', 'camera': 'follow'})
        gateway.tick()

    # One Kit update after the first JPEG, the operator selects a different RTG.
    kit_app = SimpleNamespace(next_update_async=switch_rtg)
    kit = SimpleNamespace(app=SimpleNamespace(get_app=lambda: kit_app))
    monkeypatch.setitem(sys.modules, 'omni', SimpleNamespace(kit=kit))
    monkeypatch.setitem(sys.modules, 'omni.kit', kit)
    monkeypatch.setitem(sys.modules, 'omni.kit.app', kit.app)
    stream.install_routes(app, gateway, execute)
    async with AsyncClient(transport=ASGITransport(app=authenticated),
                           base_url='http://test/api/sim2real/') as client:
        selected = {'device': 'RTG_220', 'camera': 'follow'}
        for invalid in ([], {'camera': 'follow'}, {**selected, 'device': 220},
                        {**selected, 'device': 'x' * 65}, {**selected, 'device': ''},
                        {**selected, 'camera': 'overview'}, {**selected, 'camera': '/World/Camera'},
                        {**selected, 'action': 'play'}):
            assert (await client.post('yard-scan', json=invalid)).status_code == 400
        assert (await client.post('yard-scan', content=b' ' * 4097)).status_code == 413
        assert (await client.get('yard-stream')).status_code == 503
        assert gateway.yard._view is None
        overview = await client.post('yard-scan', json={'device': '', 'camera': 'overview'})
        assert overview.json()['devices'] == [{'id': 'RTG_220'}]
        gateway.tick()
        response = await client.post('yard-scan', json=selected)
        assert response.status_code == 200 and 'no-store' in response.headers['cache-control']
        view_id = response.json()['viewId']
        assert response.json()['scan']['id'] == 'RTG_220' and not response.json()['streamReady']
        assert not gateway.yard.matches('first', overview.json()['viewId'])
        assert not gateway.running()
        gateway.tick()
        poll = (await client.post('yard-scan', json=selected)).json()
        assert poll['streamReady'] and poll['viewId'] == view_id
        assert gateway.yard.frame_for('second', view_id) == (None, None)
        assert (await client.get('yard-stream?view=invalid')).status_code == 503
        frames = await client.get('yard-stream', params={'view': view_id})
        assert frames.status_code == 200 and 'no-store' in frames.headers['cache-control']
        assert b'RTG_220/follow' in frames.content and b'RTG_23' not in frames.content
        assert (await client.get('yard-stream', params={'view': view_id})).status_code == 503
    gateway.close()


def test_yard_detection_scopes_camera_to_task_and_selected_slot():
    stage = object()
    manager = yard.YardStream(YardView, lambda: stage)
    operator = {'role': 'sim2real', 'expires': stream.time.time() + 120}
    request = {'device': 'RTG_220', 'camera': 'follow'}
    ids = set()
    for extra in ({}, {'task': 'height'}, {'task': 'challenge'}, {'task': 'corners'},
                  {'task': 'corners', 'slot': '17/2'}):
        result = manager.command('first', operator, request | extra)
        assert result['viewId'] not in ids
        ids.add(result['viewId'])
        assert not result['streamReady']
        manager.tick()
        assert manager.command('first', operator, request | extra)['streamReady']
    for extra in ({'task': 'unknown'}, {'task': 'height', 'slot': '17/1'}, {'task': 'challenge', 'camera': 'rear'},
                  {'task': 'corners', 'slot': '../17/1'}, {'task': 'corners', 'slot': 17},
                  {'task': 'corners', 'device': ''}, {'task': 'corners', 'camera': 'front'}, {'slot': '17/3'}):
        with pytest.raises(stream.StreamCommandError):
            manager.validate(request | extra)
    manager.close()


def test_yard_camera_switch_lease_expiry_and_cleanup(monkeypatch):
    clock = SimpleNamespace(now=100.)
    timer = SimpleNamespace(monotonic=lambda: clock.now, time=lambda: clock.now)
    monkeypatch.setattr(stream, 'time', timer)
    monkeypatch.setattr(yard, 'time', timer)
    stage = object()
    manager = yard.YardStream(YardView, lambda: stage)
    operator = {'role': 'sim2real', 'expires': 200.}
    admin = {'role': 'admin', 'expires': 400.}
    request = {'device': 'RTG_220', 'camera': 'front'}
    front = manager.command('first', operator, request)['viewId']
    manager.tick()
    assert manager.frame_for('first', front)[1] == b'RTG_220/front'
    rear = manager.command('first', operator, dict(request, camera='rear'))['viewId']
    assert front != rear and not manager.matches('first', front)
    assert manager.frame_for('first', rear)[1] is None
    manager.tick()
    assert manager.frame_for('first', rear)[1] == b'RTG_220/rear'
    with pytest.raises(stream.StreamCommandError) as failure:
        manager.command('other', admin, request)
    assert failure.value.status == 409
    clock.now += yard.LEASE_SECONDS + 1
    manager.tick()
    assert not manager.matches('first', rear)
    other = manager.command('other', admin, request)['viewId']
    view = manager._view
    clock.now += yard.IDLE_SECONDS + 1
    manager.tick()
    assert view.closed and not manager.matches('other', other)
    for reason in ('scene change', 'logout'):
        current = manager.command('first', operator, request)['viewId']
        manager.tick()
        view = manager._view
        if reason == 'scene change':
            stage = object()
        else:
            operator['expires'] = 0
        manager.tick()
        assert view.closed and not manager.matches('first', current)
    with pytest.raises(stream.StreamCommandError) as failure:
        manager.command('first', operator, request)
    assert failure.value.status == 401


@pytest.mark.asyncio
async def test_ship_scan_does_not_open_the_rtg_stream(monkeypatch):
    from httpx import ASGITransport, AsyncClient
    from starlette.applications import Starlette
    from starlette.responses import JSONResponse

    async def handle(request, renderer):
        assert renderer is gateway.ship_frames
        return JSONResponse(await request.json())

    monkeypatch.setitem(sys.modules, 'sim2real_ship_scan', SimpleNamespace(handle=handle))
    app = Starlette()
    gateway = stream.Sim2RealStream(View, Simulation)
    stream.install_routes(app, gateway, execute=None)
    async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
        response = await client.post('/api/sim2real/ship-scan', json={'bay': 7})
        assert response.status_code == 200
        assert response.json() == {'bay': 7}
        assert not gateway.running()


def test_native_stream_has_single_controller_and_releases_resources_after_idle(monkeypatch):
    elapsed = SimpleNamespace(now=100.)
    monkeypatch.setattr(stream, 'time', SimpleNamespace(monotonic=lambda: elapsed.now, time=lambda: elapsed.now))
    operator = {'role': 'sim2real', 'expires': 200.}
    observer = {'role': 'admin', 'expires': 400.}
    gateway = stream.Sim2RealStream(View, Simulation)

    closed = gateway.state_for('second')
    assert closed['status'] == 'closed'
    assert closed['capabilities']['antiSway'] and not closed['antiSway'] and closed['comparison'] is None
    assert gateway.command('first', operator, {'action': 'open'})['controller']
    assert gateway.running()
    gateway.tick()
    assert gateway.state_for('second')['streamReady']
    revision, jpeg = gateway.frame_for('second')
    assert jpeg == b'first native image'
    gateway.tick()
    assert gateway.frame_for('second') == (revision, jpeg)
    assert not gateway.command('second', observer, {'action': 'open'})['controller']
    for command in ({'action': 'run', 'parameters': {}}, {'action': 'compare', 'parameters': {}},
                    {'action': 'replay', 'antiSway': True, 'fromStop': False}):
        with pytest.raises(stream.StreamCommandError, match='另一个会话'):
            gateway.command('second', observer, command)
    with pytest.raises(stream.StreamCommandError) as failure:
        gateway.command('first', operator, {'action': 'replay', 'antiSway': True, 'fromStop': 0})
    assert failure.value.status == 400

    gateway.command('first', operator, {'action': 'camera', 'camera': 'sway'})
    assert gateway.state_for('second')['camera'] == 'sway'
    assert gateway.command('first', operator, {'action': 'run', 'parameters': {}})['status'] == 'solving'
    # A failed solve leaves the last native scene accessible to all authorized viewers.
    gateway._simulation.status = 'error'
    gateway.tick()
    assert gateway.running() and gateway.state_for('second')['streamReady']

    operator['expires'] = 0
    with pytest.raises(stream.StreamCommandError) as failure:
        gateway.command('first', operator, {'action': 'compare', 'parameters': {}})
    assert failure.value.status == 401
    assert gateway.command('second', observer, {'action': 'open'})['controller']
    view, simulation = gateway._view, gateway._simulation
    elapsed.now += stream.VIEW_IDLE_SECONDS + 1
    gateway.tick()
    assert view.closed and simulation.closed
    assert not gateway.running()
    assert gateway.frame_for('second')[1] is None


@pytest.mark.asyncio
async def test_stream_commands_accept_only_fixed_gantry_parameters_and_bounded_body():
    def request(content):
        async def receive():
            return {'type': 'http.request', 'body': content, 'more_body': False}

        return Request({'type': 'http', 'method': 'POST', 'headers': []}, receive)

    for command in (
        {'action': 'run', 'parameters': {'massKg': 18000, 'ropeLengthM': 10, 'trolleySpeedMps': 1.5}},
        {'action': 'run', 'parameters': {}, 'antiSway': True},
        {'action': 'compare', 'parameters': {'windSpeedMps': 12, 'gustMps': 6, 'sensorDelayMs': 0,
                                             'trolleyAccelMps2': 0.65}},
        {'action': 'replay', 'antiSway': False, 'fromStop': True},
    ):
        assert await stream.read_command(request(json.dumps(command).encode())) == command
    for data in (
        {'action': 'run', 'parameters': {'gantrySpeedMps': 2.3}},
        {'action': 'run', 'layout': {'fixedGantry': False}, 'parameters': {}},
        {'action': 'run', 'parameters': {}, 'antiSway': 1},
        {'action': 'compare', 'parameters': {}, 'antiSway': False},
        {'action': 'compare', 'parameters': {'gantrySpeedMps': 2.3}},
        {'action': 'compare', 'parameters': {'ropeLengthM': float('nan')}},
        {'action': 'compare', 'parameters': {'windDirectionDeg': True}},
        {'action': 'compare', 'parameters': {'windSpeedMps': 30}},
        {'action': 'compare', 'parameters': {'gustMps': -1}},
        {'action': 'compare', 'parameters': {'sensorDelayMs': 301}},
        {'action': 'compare', 'parameters': {'trolleyAccelMps2': 1.21}},
        {'action': 'compare', 'parameters': {'antiSway': True}},
        {'action': 'compare', 'parameters': []},
        {'action': 'compare'},
        {'action': 'replay', 'antiSway': 'true', 'fromStop': False},
        {'action': 'replay', 'antiSway': True},
        {'action': 'replay', 'antiSway': True, 'fromStop': False, 'parameters': {}},
        {'action': 'camera', 'camera': '/World/CustomCamera'},
    ):
        with pytest.raises(stream.StreamCommandError):
            await stream.read_command(request(json.dumps(data).encode()))
    with pytest.raises(stream.StreamCommandError) as failure:
        await stream.read_command(request(b' ' * 4097))
    assert failure.value.status == 413
