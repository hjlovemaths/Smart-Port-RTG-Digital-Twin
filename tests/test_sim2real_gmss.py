"""HIT travel interventions, feedback and private Sim2Real leases."""

from math import radians, tan
from pathlib import Path
import sys
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))

from sim2real_gmss import Exercise, RUN_LENGTH, collision, rail
from sim2real_gmss_stream import GmssStream
from sim2real_stream_gateway import StreamCommandError


@pytest.mark.parametrize('d,zone,speed', [
    (16.001, 0, 100.), (16, 1, 100.), (10.5, 1, 65.), (5.001, 1, 30.01),
    (5., 2, 30.), (4.5, 2, 15.), (4., 3, 0.), (0., 3, 0.),
])
def test_bumper_zones_do_not_require_object_class(d, zone, speed):
    result = collision(d, 'unknown', 'end', True)
    assert result['zone'] == zone and result['speed'] == speed


def test_side_protection_and_missing_evidence():
    assert collision(1., 'person', 'outer', True)['zone'] == 4
    assert collision(1.01, 'person', 'outer', True)['zone'] == 0
    assert collision(.9, 'person', 'strip', True)['zone'] == 5
    assert collision(3.75, 'person', 'lane', True)['zone'] == 5
    assert collision(.8, 'box', 'outer', True)['speed'] == 100.
    assert not collision(None, None, 'end', False)['speed']
    assert not collision(float('nan'), 'person', 'end', True)['speed']
    assert collision(None, None, 'end', True)['speed'] == 100.


@pytest.mark.parametrize('lasers,speed', [
    ((770., 1070.), 100), ((769.99, 920), 0), ((920, 1070.01), 0),
    ((None, 920), 0), ((920, None), 0), ((float('nan'), 920), 0),
])
def test_rail_requires_both_returns(lasers, speed):
    assert rail(lasers)['speed'] == speed


@pytest.mark.parametrize('offset,expected', [(50., 'ok'), (-50., 'ok'), (51., 'warn'), (-100., 'warn'),
                                               (100.01, 'danger'), (-101., 'danger')])
def test_steering_boundaries(offset, expected):
    e = Exercise('steer', 'C18', 'right')
    report = e.observe(dict(vision=offset, lasers=[920. + offset] * 2, baseline=10.8))
    assert report['level'] == expected
    if expected == 'danger':
        assert report['motors'] == [0.] * 4
        assert not e.advance(.1, report)


@pytest.mark.parametrize('camera', ['C18', 'C19', 'C20', 'C21'])
@pytest.mark.parametrize('sample', ['left', 'right'])
def test_feedback_uses_sensor_samples_and_four_wheel_commands(camera, sample):
    e = Exercise('steer', camera, sample)
    assert not e.advance(1., None)
    for tick in range(120):
        offset = e.offset * 1000
        dy = 5400 * tan(radians(e.yaw))
        row = e.observe(dict(vision=offset, lasers=(920 + offset + dy, 920 + offset - dy), baseline=10.8))
        if not tick:
            assert row['motors'][0] != row['motors'][2]
            assert row['motors'][0] == row['motors'][1] and row['motors'][2] == row['motors'][3]
        assert all(0. <= motor <= 100. for motor in row['motors'])
        if not e.advance(.1, row):
            break
    assert row['speed'] == 0. and e.travel == RUN_LENGTH and abs(e.offset) < .01
    assert e.observe(dict(vision=None, lasers=(920, 920), baseline=10.8))['level'] == 'unknown'
    assert e.observe(dict(vision=120, lasers=(920, 920), baseline=10.8))['level'] == 'unknown'


SELECTION = dict(task='steer', camera='C18', sample='right', run=0)


@pytest.mark.parametrize('change', [dict(task=[]), dict(camera='C23'), dict(camera={}),
                                    dict(run=True), dict(run=-1), dict(speed=100), dict(task='rail'),
                                    dict(task='collision', camera='C8', sample='box'),
                                    dict(view=False), dict(view='stage'), dict(view=[]),
                                    dict(task='rail', camera='front', sample='normal', view='overview')])
def test_rejects_invalid_modes_and_client_supplied_commands(change):
    with pytest.raises(StreamCommandError):
        GmssStream.validate(dict(SELECTION, **change))


class Feed:
    frames, resolution, error = 0, (1600, 900), None
    closed = False

    def select(self, task, camera, sample, run):
        self.camera = camera

    def tick(self):
        self.frames += 1
        self.jpeg_frame = self.camera.encode()
        self.recognition = dict(frame=self.frames, camera=self.camera)

    def stats(self):
        return {'capture_fps': 15}

    def close(self):
        self.closed = True


@pytest.mark.parametrize('case', [SELECTION, dict(task='collision', camera='C20', sample='walk', run=2)])
def test_overview_stream_uses_separate_video_clock_and_no_sensor_overlays(case):
    class DualFeed(Feed):
        def select(self, task, camera, sample, run, view='sensor'):
            self.frames = 0 if view == 'overview' else 100
            self.resolution = (1280, 720) if view == 'overview' else (1600, 900)
            self.camera = 'overview' if view == 'overview' else camera

        def tick(self):
            super().tick()
            self.recognition.update(frame=101, speed=80, boxes=[[2, 3]], lines=[[0, 1]])

    feed = DualFeed()
    stream = GmssStream(lambda: feed)
    login = dict(role='sim2real', expires=time.time() + 30)

    def send(**params):
        return stream.command('a', login, dict(case, **params))

    original = send()['viewId']
    stream.tick()
    assert send(view='sensor')['viewId'] == original
    new = send(view='overview')
    assert not new['streamReady'] and not new['recognition'] and not stream.matches('a', original)
    assert (new['width'], new['height']) == (1280, 720)
    stream.tick()
    live = send(view='overview')
    assert stream.frame_for('a', new['viewId']) == (1, b'overview')
    assert live['recognition'] == dict(feed.recognition, lines=[], boxes=[])
    assert feed.recognition['lines'] and feed.recognition['boxes']
    feed.recognition = None
    assert send(view='overview')['recognition'] is None
    assert not send()['streamReady']
    stream.tick()
    assert send()['recognition'] == feed.recognition
    assert not stream.matches('a', new['viewId'])


def test_change_or_restart_retires_previous_results_and_video():
    view = Feed()
    stream = GmssStream(lambda: view)
    login = dict(role='sim2real', expires=time.time() + 30)
    with pytest.raises(StreamCommandError) as err:
        stream.command('x', dict(login, role='viewer'), SELECTION)
    assert err.value.status == 401
    state = stream.command('a', login, SELECTION)
    stream.tick()
    assert stream.frame_for('a', state['viewId']) == (1, b'C18')
    assert stream.frame_for('x', state['viewId']) == (None, None)
    with pytest.raises(StreamCommandError) as err:
        stream.command('b', login, SELECTION)
    assert err.value.status == 409
    for payload in (dict(SELECTION, run=1), dict(SELECTION, camera='C20')):
        old = state['viewId']
        state = stream.command('a', login, payload)
        assert state['recognition'] is None and not state['streamReady']
        assert state['viewId'] != old and not stream.matches('a', old)
        stream.tick()
        data = stream.command('a', login, payload)
        assert data['recognition'] == dict(camera=payload['camera'], frame=data['frame'])
    login['expires'] = 0
    stream.tick()
    assert view.closed and not stream.matches('a', state['viewId'])


@pytest.mark.asyncio
async def test_sim2real_login_controls_its_own_mjpeg_and_cannot_supply_readings(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import httpx
    from starlette.applications import Starlette
    from sim2real_stream_gateway import Sim2RealStream, install_routes
    from webrtc_auth import Accounts, ViewerAuth

    app = Starlette()
    accounts = Accounts(tmp_path / 'accounts.sqlite3')
    accounts.initialize('admin', 'AdminFixturePass!', 'viewer', 'ViewerFixturePass!')
    accounts.save_account('exercise', 'sim2real', None, 'ExerciseFixture!', True, True, 'admin')
    gateway = Sim2RealStream()
    gateway.gmss = GmssStream(Feed)

    async def execute(action, params):
        assert action == 'sim2real_gmss'
        return gateway.gmss.command(**params)

    async def next_update():
        gateway.gmss.close()

    kit = SimpleNamespace(app=SimpleNamespace(get_app=lambda: SimpleNamespace(next_update_async=next_update)))
    monkeypatch.setitem(sys.modules, 'omni', SimpleNamespace(kit=kit))
    monkeypatch.setitem(sys.modules, 'omni.kit', kit)
    monkeypatch.setitem(sys.modules, 'omni.kit.app', kit.app)
    install_routes(app, gateway, execute)
    transport = httpx.ASGITransport(app=ViewerAuth(app, accounts))
    url = 'http://test:8011'
    async with httpx.AsyncClient(transport=transport, base_url=url, headers={'origin': url}) as client:
        api = '/api/sim2real/gmss'
        assert (await client.post(api, json=SELECTION)).status_code == 401
        login = await client.post('/auth/login', data=dict(username='exercise', password='ExerciseFixture!'))
        assert login.status_code == 303 and login.headers['location'] == '/sim2real'
        assert (await client.post(api, json=dict(SELECTION, lasers=[920, 920]))).status_code == 400
        first = (await client.post(api, json=SELECTION)).json()
        assert first['recognition'] is None
        gateway.tick()
        live = (await client.post(api, json=SELECTION)).json()
        assert live['recognition']['camera'] == 'C18' and live['frame'] == 1
        assert (await client.get(api + '-stream?view=expired')).status_code == 503
        stream = await client.get(api + '-stream', params={'view': first['viewId']})
        assert stream.headers['content-type'].startswith('multipart/x-mixed-replace')
        assert b'Content-Type: image/jpeg' in stream.content and b'C18' in stream.content
        assert 'no-store' in stream.headers['cache-control']
