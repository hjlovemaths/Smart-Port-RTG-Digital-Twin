"""Exercise the product HTTP and session boundaries without loading Kit or RTX."""

from pathlib import Path
import sys
from types import SimpleNamespace

from httpx import ASGITransport, AsyncClient
import pytest
from starlette.applications import Starlette

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))
import rtg_product_stream as product


OVERVIEW = {'focus': 'overview'}


class View:
    def __init__(self):
        self.error = ''
        self.frames = 0
        self.jpeg_frame = None
        self.closed = self.settled = False
        self.pins = {'trolley': [0.5, 0.35]}
        self.angles = {'yaw': 0, 'pitch': 0}
        self.focus = None

    def select(self, payload):
        if self.focus != payload['focus']:
            self.settled = False
        self.focus = payload['focus']
        self.angles.update({key: payload[key] for key in self.angles if key in payload})

    def tick(self):
        self.frames += 1
        self.settled = True
        self.jpeg_frame = self.focus.encode()

    def stats(self):
        return {'resolution': (2560, 1440), 'target_fps': 30, 'draws': self.frames, 'frames': self.frames}

    def close(self):
        self.closed = True


@pytest.fixture
def channel(tmp_path):
    app = Starlette()
    gateway = product.ProductStream(View)
    user = SimpleNamespace(token='first', session={'role': 'product', 'expires': product.time.time() + 120})
    (tmp_path / 'product.html').write_text('<title>RTG</title>', encoding='utf-8')

    async def authenticated(scope, receive, send):
        scope.update(smartport_session_token=user.token, smartport_session=user.session)
        await app(scope, receive, send)

    async def execute(action, params, *, timeout):
        assert action == 'product_view'
        assert params['session'] is user.session and params['token'] == user.token
        try:
            return gateway.command(**params)
        except product.StreamCommandError as error:
            return {'error': str(error), 'statusCode': error.status}

    product.install_routes(app, gateway, execute, tmp_path)
    client = AsyncClient(transport=ASGITransport(app=authenticated), base_url='http://test/api/product/')
    yield gateway, user, client
    gateway.close()


@pytest.mark.asyncio
async def test_product_routes_only_serve_active_product_and_admin_sessions(channel):
    gateway, user, client = channel
    expires = user.session['expires']
    async with client:
        for session in (None, {}, {'role': 'admin', 'expires': 0}, {'role': 'product', 'expires': 0},
                        {'role': 'viewer', 'expires': expires}, {'role': 'sim2real', 'expires': expires},
                        {'role': 'rtg_driver', 'expires': expires}):
            user.session = session
            assert (await client.get('http://test/product')).status_code == 403
            assert (await client.post('view', json=OVERVIEW)).status_code == 403
            assert (await client.get('stream')).status_code == 403
        assert gateway._view is None
        for role in ('product', 'admin'):
            user.session = {'role': role, 'expires': expires}
            page = await client.get('http://test/product')
            assert page.text == '<title>RTG</title>' and 'no-store' in page.headers['cache-control']
            opened = await client.post('view', json=OVERVIEW)
            assert 'no-store' in opened.headers['cache-control']
            data = opened.json()
            assert data['admin'] is (role == 'admin')
            assert data['regions'] == product.REGIONS and data['devices'] == product.DEVICES
            assert not data['ready'] and not data['settled'] and not data['pins']
            view = gateway._view
            gateway.tick()
            poll = (await client.post('view', json=dict(OVERVIEW, view=data['view']))).json()
            assert poll['ready'] and poll['settled'] and poll['pins'] == view.pins
            selection = dict(view=data['view'], focus='RTK1', yaw=360, pitch=-78, zoom=.55, fit=1, soft=True, solo=True)
            poll = (await client.post('view', json=selection)).json()
            assert not poll['settled'] and not poll['pins']
            assert poll['yaw'] == 360 and poll['pitch'] == -78
            assert 'devices' not in poll and 'regions' not in poll
            released = await client.post('view', json={'view': data['view'], 'release': True})
            assert released.json() == {'released': True} and view.closed
            assert (await client.get('stream', params={'view': data['view']})).status_code == 410


@pytest.mark.asyncio
async def test_product_only_accepts_catalog_focus_and_bounded_view_parameters(channel):
    gateway, user, client = channel
    async with client:
        for invalid in (
            [], {}, {'focus': []}, {'focus': '/World/RTG'}, {'focus': 'C24'}, {'focus': 'L12'},
            dict(OVERVIEW, path='other.usda'), dict(OVERVIEW, action='move'), dict(OVERVIEW, soft=1),
            dict(OVERVIEW, solo=True), {'focus': 'C1', 'solo': 1}, {'focus': 'trolley', 'solo': True},
            dict(OVERVIEW, view=42), dict(OVERVIEW, view='short'), dict(OVERVIEW, view='a' * 49),
            dict(OVERVIEW, yaw=361), dict(OVERVIEW, pitch=-79), dict(OVERVIEW, zoom=.54),
            dict(OVERVIEW, fit=1.01), dict(OVERVIEW, zoom=True), dict(OVERVIEW, yaw='90'),
            {'release': True}, {'view': 'abcdefgh', 'release': 1}, dict(OVERVIEW, release=True),
        ):
            assert (await client.post('view', json=invalid)).status_code == 400, invalid
        for body in (b'{', b'{"focus":"overview","yaw":NaN}', b'{"focus":"overview","zoom":1e309}'):
            assert (await client.post('view', content=body)).status_code == 400
        assert (await client.post('view', content=b' ' * 4097)).status_code == 413
        assert (await client.get('view')).status_code == 405
        assert (await client.post('stream')).status_code == 405
        user.token = None
        assert (await client.post('view', json=OVERVIEW)).status_code == 401
        assert gateway._view is None


@pytest.mark.asyncio
async def test_product_view_and_stream_are_bound_to_owner_and_current_tab(channel):
    gateway, user, client = channel
    owner = user.session
    async with client:
        first = (await client.post('view', json=OVERVIEW)).json()['view']
        gateway.tick()
        assert gateway.frame_for('first', first) == (1, b'overview')
        user.token, user.session = 'second', dict(owner, role='admin')
        assert (await client.get('stream', params={'view': first})).status_code == 410
        for payload in (OVERVIEW, {'focus': 'L1', 'view': first}, {'release': True, 'view': first}):
            conflict = await client.post('view', json=payload)
            assert conflict.status_code == 409 and conflict.json()['detail']
        user.token, user.session = 'first', owner
        current = (await client.post('view', json={'focus': 'spreader'})).json()['view']
        assert current != first and gateway.frame_for('first', current) == (0, None)
        assert (await client.get('stream')).status_code == 410
        assert (await client.get('stream', params={'view': first})).status_code == 410
        for payload in ({'focus': 'C4', 'view': first}, {'release': True, 'view': first}):
            assert (await client.post('view', json=payload)).status_code == 410
        gateway.tick()
        assert gateway.frame_for('first', current) == (2, b'spreader')


@pytest.mark.asyncio
async def test_fetch_one_missed_frame_without_delaying_a_slow_or_reconnected_reader(channel):
    gateway, user, client = channel
    async with client:
        opened = (await client.post('view', json=OVERVIEW)).json()
        assert opened['stream']['resolution'] == [2560, 1440]
        tab = opened['view']
        for focus in ('overview', 'wheels', 'C21', 'L21'):
            await client.post('view', json={'view': tab, 'focus': focus})
            gateway.tick()
        assert gateway.frame_for(user.token, tab, 2) == (3, b'C21')
        assert gateway.frame_for(user.token, tab, 3) == (4, b'L21')
        assert gateway.frame_for(user.token, tab, 1) == (4, b'L21')
        assert gateway.frame_for(user.token, tab) == (4, b'L21')
        assert gateway.frame_for('wrong', tab, 2) == (None, None)
        current = (await client.post('view', json=OVERVIEW)).json()['view']
        gateway.tick()
        assert gateway.frame_for(user.token, current, 3) == (5, b'overview')
        assert gateway.frame_for(user.token, tab, 2) == (None, None)


@pytest.mark.asyncio
async def test_product_mjpeg_stops_immediately_on_revocation(channel, monkeypatch):
    gateway, user, client = channel

    async def revoke():
        assert user.session['expires'] > 0, 'A revoked stream must stop before the next Kit update'
        user.session['expires'] = 0

    kit = SimpleNamespace(app=SimpleNamespace(get_app=lambda: SimpleNamespace(next_update_async=revoke)))
    monkeypatch.setitem(sys.modules, 'omni', SimpleNamespace(kit=kit))
    monkeypatch.setitem(sys.modules, 'omni.kit', kit)
    monkeypatch.setitem(sys.modules, 'omni.kit.app', kit.app)
    async with client:
        handle = (await client.post('view', json={'focus': 'C12'})).json()['view']
        view = gateway._view
        gateway.tick()
        stream = await client.get('stream', params={'view': handle})
        assert stream.headers['content-type'].startswith('multipart/x-mixed-replace')
        assert 'no-store' in stream.headers['cache-control']
        assert stream.content == b'--product\r\nContent-Type: image/jpeg\r\nContent-Length: 3\r\n\r\nC12\r\n'
        assert gateway.frame_for(user.token, handle) == (None, None)
        assert (await client.get('stream', params={'view': handle})).status_code == 403
        gateway.tick()
        assert view.closed


def test_product_idle_expiry_and_render_failure_free_the_viewport(monkeypatch):
    now = 100.
    monkeypatch.setattr(product, 'time', SimpleNamespace(monotonic=lambda: now, time=lambda: now))
    gateway = product.ProductStream(View)
    session = {'role': 'product', 'expires': now + 120}
    first = gateway.command('first', session, OVERVIEW)['view']
    previous = gateway._view
    gateway.tick()
    now += product.IDLE
    second = gateway.command('second', dict(session, role='admin'), OVERVIEW)['view']
    assert previous.closed and gateway.frame_for('first', first) == (None, None)
    previous = gateway._view
    previous.error = 'render failure'
    gateway.tick()
    assert previous.closed and gateway.frame_for('second', second) == (None, None)
    session['expires'] = now + 1
    gateway.command('first', session, OVERVIEW)
    previous = gateway._view
    now += 1
    gateway.tick()
    assert previous.closed
    with pytest.raises(product.StreamCommandError) as failure:
        gateway.command('first', session, OVERVIEW)
    assert failure.value.status == 401
