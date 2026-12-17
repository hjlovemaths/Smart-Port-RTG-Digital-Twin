"""The safety workbench has its own authenticated, frame-bound video lease."""

from pathlib import Path
import sys
from types import SimpleNamespace

from httpx import ASGITransport, AsyncClient
import pytest
from starlette.applications import Starlette

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))
import sim2real_aiss_stream as aiss
import sim2real_stream_gateway as gateway


PDS = dict(task='people', camera='C18', feet=20, sample='walk')
CAMERAS = tuple(f'C{i}' for i in range(1, 24)) + ('STS-104',)


@pytest.mark.parametrize('task, samples, cameras, lengths', [
    ('people', 'walk empty', aiss.PEOPLE, (20,)),
    ('clearance', 'aligned offset tight', aiss.CORNERS, (20, 40, 45)),
    ('adjacent', 'clear overlap', aiss.CORNERS, (20,)),
    ('pickup', 'place jam incomplete pick outside', ('C3', *aiss.CORNERS), (20, 40, 45)),
    ('twin', 'double single', ('C8', 'C9', 'C22', 'C1', 'C2'), (40, 45)),
    ('clearance', 'normal close', None, (20, 40, 45)),
    ('lift', 'normal caught', None, (20, 40, 45)),
    ('locks', 'none one two three four', None, (20, 40, 45)),
    ('yard-lcps', 'row bay clear', ('C1', 'C2', 'C4', 'C5', 'C6', 'C7'), (20,)),
    ('ship-lcps', 'low bay clear', ('STS-104',), (20,)),
])
def test_camera_matrix(task, samples, cameras, lengths):
    for feet in (20, 40, 45):
        allowed = cameras or (('C15', 'C16') if feet == 20 else ('C14', 'C17'))
        for sample in samples.split():
            for camera in CAMERAS:
                request = dict(task=task, sample=sample, camera=camera, feet=feet)
                if feet in lengths and camera in allowed:
                    assert aiss.AissStream.validate(request) == request
                else:
                    with pytest.raises(gateway.StreamCommandError):
                        aiss.AissStream.validate(request)


@pytest.mark.parametrize('task, camera, foreign_sample', [
    ('yard-lcps', 'C1', 'low'),
    ('yard-lcps', 'C4', 'low'),
    ('ship-lcps', 'STS-104', 'row'),
])
def test_lcps_rejects_foreign_samples_and_injected_results(task, camera, foreign_sample):
    selection = dict(task=task, camera=camera, feet=20, sample='bay')
    for override in (dict(sample=foreign_sample), dict(sample='overlap'),
                     dict(spreader=[1., 2., 3.]), dict(profile=[7.9]), dict(clearance=1.),
                     dict(alarm=False), dict(recognition={'alarm': True})):
        with pytest.raises(gateway.StreamCommandError):
            aiss.AissStream.validate(dict(selection, **override))


class View:
    resolution = (1600, 900)
    frames = 0
    jpeg_frame = recognition = error = None
    closed = False

    def select(self, *selection):
        self.selection = selection

    def tick(self):
        self.frames += 1
        self.jpeg_frame = b'camera-frame'
        self.recognition = dict(frame=self.frames, value='read from JPEG')

    def stats(self):
        return {'capture_fps': 15}

    def close(self):
        self.closed = True


@pytest.mark.asyncio
async def test_owned_stream_retires_on_mode_change_and_denies_injected_images(monkeypatch):
    app = Starlette()
    g = gateway.Sim2RealStream()
    g.aiss = aiss.AissStream(View)
    session = dict(role='sim2real', expires=gateway.time.time() + 120)

    async def authenticated(scope, receive, send):
        scope.update(smartport_session_token='owner', smartport_session=session)
        await app(scope, receive, send)

    async def execute(action, params):
        assert action == 'sim2real_aiss'
        return g.aiss.command(**params)

    async def change():
        g.aiss.command('owner', session, dict(PDS, sample='empty'))
        assert not g.aiss._view.closed
        assert g.aiss._view.selection == ('people', 'C18', 20, 'empty')

    kit = SimpleNamespace(app=SimpleNamespace(get_app=lambda: SimpleNamespace(next_update_async=change)))
    monkeypatch.setitem(sys.modules, 'omni', SimpleNamespace(kit=kit))
    monkeypatch.setitem(sys.modules, 'omni.kit', kit)
    monkeypatch.setitem(sys.modules, 'omni.kit.app', kit.app)
    gateway.install_routes(app, g, execute)
    async with AsyncClient(transport=ASGITransport(app=authenticated), base_url='http://test/api/sim2real/') as client:
        for bad in ([], {}, dict(PDS, url='rtsp://camera'), dict(PDS, image='jpeg'), dict(PDS, feet=20.),
                    dict(PDS, camera='/World/Camera'), dict(PDS, task=[]), dict(PDS, sample='unknown')):
            assert (await client.post('aiss', json=bad)).status_code == 400
        assert g.aiss._view is None
        opened = (await client.post('aiss', json=PDS)).json()
        view = opened['viewId']
        assert not opened['streamReady'] and opened['recognition'] is None
        g.tick()
        assert g.airs._view is None
        assert g.aiss.frame_for('guest', view) == (None, None)
        with pytest.raises(gateway.StreamCommandError) as caught:
            g.aiss.command('guest', session, PDS)
        assert caught.value.status == 409
        result = (await client.post('aiss', json=PDS)).json()
        assert result['frame'] == result['recognition']['frame'] == 1
        mjpeg = await client.get('aiss-stream', params={'view': view})
        assert mjpeg.headers['content-type'].startswith('multipart/x-mixed-replace')
        assert mjpeg.content.count(b'camera-frame') == 1
        assert (await client.get('aiss-stream', params={'view': view})).status_code == 503
        current = (await client.post('aiss', json=dict(PDS, sample='empty'))).json()
        assert current['viewId'] != view and current['recognition'] is None
        active = g.aiss._view
        session['expires'] = 0
        g.tick()
        assert active.closed and not g.aiss.matches('owner', current['viewId'])
        g.close()
