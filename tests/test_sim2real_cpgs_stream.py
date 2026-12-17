"""Exercise the STS guidance session lease without Kit or an actual camera."""

from itertools import product
from pathlib import Path
import sys
from types import SimpleNamespace

from httpx import ASGITransport, AsyncClient
import pytest
from starlette.applications import Starlette

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))

from sim2real_cpgs_stream import CpgsStream
import sim2real_stream_gateway as gateway


AUTO = dict(lane=2, truck='Y100', slot='40', mode='auto', run=0)


def test_work_lanes_vehicles_slots_and_led_modes():
    modes = ('auto', 'idle', 'standby', 'guiding', 'aligned', 'complete', 'fault')
    for lane, truck, slot, mode in product((1, 2, 5, 6), ('Y100', 'XK100'), ('front', 'rear', '40'), modes):
        data = dict(mode=mode, run=2**31-1, truck=truck, lane=lane, slot=slot)
        assert CpgsStream.validate(data) == data
        assert CpgsStream._selection_for(data) == (lane, truck, slot, mode, 2**31-1)
        driver = dict(data, camera='driver')
        assert CpgsStream._selection_for(CpgsStream.validate(driver)) == (*CpgsStream._selection_for(data), 'driver')


def test_rejects_through_lanes_injected_readings_and_non_integer_counts():
    invalid = [None, [], *(dict((k, v) for k, v in AUTO.items() if k != field) for field in AUTO)]
    invalid.extend(dict(AUTO, lane=lane) for lane in (0, 3, 4, 7, True, 2., '2'))
    invalid.extend(dict(AUTO, run=run) for run in (-1, 2**31, False, '0', 1., None))
    invalid.extend(dict(AUTO, camera=value) for value in ('front', [], None, 0))
    invalid.extend((dict(AUTO, slot=40), dict(AUTO, truck='Y101'), dict(AUTO, mode=[]), dict(AUTO, mode='green'),
                    dict(AUTO, image='jpeg'), dict(AUTO, offset=0), dict(AUTO, recognition={'mode': 'aligned'})))
    for data in invalid:
        with pytest.raises(gateway.StreamCommandError) as caught:
            CpgsStream.validate(data)
        assert caught.value.status == 400


class View:
    resolution = (1600, 900)
    frames = 0
    jpeg_frame = recognition = error = None
    closed = False

    def __init__(self):
        self.selections = []

    def select(self, *args):
        if not self.selections or self.selections[-1][:5] != args[:5]:
            self.recognition = None
        self.driver = len(args) == 6
        self.driver_frames = 0
        self.selections.append(args)

    @property
    def video_frames(self):
        return self.driver_frames if self.driver else self.frames

    @property
    def video_size(self):
        return (960, 540) if self.driver else self.resolution

    def tick(self):
        self.frames += 1
        if self.driver:
            self.driver_frames += 1
        self.jpeg_frame = b'quay-frame'
        self.recognition = dict(frame=self.frames, mode='guiding')

    def stats(self):
        return {'capture_fps': 15}

    def close(self):
        self.closed = True


def test_view_switch_follows_the_same_overhead_pass_with_a_new_mjpeg_reader():
    stream = CpgsStream(View)
    session = dict(role='sim2real', expires=gateway.time.time() + 120)

    def select(camera):
        return stream.command('owner', session, dict(AUTO, camera=camera))

    start = select('overhead')
    for _ in range(4):
        stream.tick()
    driver = select('driver')
    assert not driver['streamReady'] and driver['recognition']['frame'] == 4
    assert not stream.matches('owner', start['viewId'])
    stream.tick()
    data = select('driver')
    assert data['frame'] == 1 and data['recognition']['frame'] == 5
    assert (data['width'], data['height']) == (960, 540)
    assert not select('overhead')['streamReady']
    assert not stream.matches('owner', driver['viewId'])
    stream.tick()
    assert select('overhead')['frame'] == 6
    stream.close()


@pytest.mark.asyncio
async def test_mjpeg_lease_retires_on_new_run_and_drops_previous_result(monkeypatch):
    app = Starlette()
    g = gateway.Sim2RealStream()
    g.cpgs = CpgsStream(View)
    session = dict(role='sim2real', expires=gateway.time.time() + 120)
    repeat = dict(AUTO, run=1)

    async def authenticated(scope, receive, send):
        scope.update(smartport_session_token='owner', smartport_session=session)
        await app(scope, receive, send)

    async def execute(action, params):
        assert action == 'sim2real_cpgs'
        return g.cpgs.command(**params)

    async def restart():
        assert len(g.cpgs._view.selections) == 1
        g.cpgs.command('owner', session, repeat)

    kit = SimpleNamespace(app=SimpleNamespace(get_app=lambda: SimpleNamespace(next_update_async=restart)))
    monkeypatch.setitem(sys.modules, 'omni', SimpleNamespace(kit=kit))
    monkeypatch.setitem(sys.modules, 'omni.kit', kit)
    monkeypatch.setitem(sys.modules, 'omni.kit.app', kit.app)
    gateway.install_routes(app, g, execute)
    async with AsyncClient(transport=ASGITransport(app=authenticated), base_url='http://test/api/sim2real/') as client:
        assert (await client.post('cpgs', json=dict(AUTO, lane=3))).status_code == 400
        assert (await client.post('cpgs', content=b' ' * 4097)).status_code == 413
        assert g.cpgs._view is None
        initial = (await client.post('cpgs', json=AUTO)).json()
        assert not initial['streamReady'] and initial['recognition'] is None
        old = initial['viewId']
        view = g.cpgs._view
        assert view.selections == [(2, 'Y100', '40', 'auto', 0)]
        g.tick()
        assert g.airs._view is g.aiss._view is None
        assert g.cpgs.frame_for('other', old) == (None, None)
        with pytest.raises(gateway.StreamCommandError) as conflict:
            g.cpgs.command('other', session, AUTO)
        assert conflict.value.status == 409
        poll = (await client.post('cpgs', json=AUTO)).json()
        assert poll == dict(initial, frame=1, streamReady=True, fps=15, recognition=view.recognition)
        mjpeg = await client.get('cpgs-stream', params={'view': old})
        assert mjpeg.headers['content-type'].startswith('multipart/x-mixed-replace')
        assert mjpeg.content.count(b'quay-frame') == 1
        assert (await client.get('cpgs-stream', params={'view': old})).status_code == 503
        updated = (await client.post('cpgs', json=repeat)).json()
        assert updated['viewId'] != old and updated['recognition'] is None
        assert view.selections[-1] == (2, 'Y100', '40', 'auto', 1)
        g.tick()
        assert (await client.post('cpgs', json=repeat)).json()['recognition']['frame'] == 2
        session['expires'] = 0
        g.tick()
        assert view.closed and not g.cpgs.matches('owner', updated['viewId'])
    g.close()
