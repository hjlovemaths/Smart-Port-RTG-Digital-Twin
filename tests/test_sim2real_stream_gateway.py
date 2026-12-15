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

    def sample(self, device, camera):
        if (device, camera) != (self.device, self.camera):
            self.jpeg_frame = None
        self.device, self.camera = device, camera
        return {'scan': {'id': device}} if device else {'devices': [{'id': 'RTG_220'}]}

    def tick(self):
        self.frames += 1
        self.jpeg_frame = f'{self.device}/{self.camera}'.encode()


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
