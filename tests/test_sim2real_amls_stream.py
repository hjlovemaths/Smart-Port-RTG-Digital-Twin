"""AMLS request, session and live-camera boundaries without running Kit."""

from itertools import product
from pathlib import Path
import sys
from types import SimpleNamespace

from httpx import ASGITransport, AsyncClient
import pytest
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))

from sim2real_amls_stream import AmlsStream
import sim2real_stream_gateway as gateway
from webrtc_auth import COOKIE, ViewerAuth


JOB = dict(task='auto', area='yard', operation='place', feet=40, tier=2,
           sample='normal', attempts=3, run=0, camera='overview')


def test_supported_jobs_and_selection_order():
    for task, area, action, feet, sample, camera in product(
            ('plan', 'auto', 'landing'), ('yard', 'internal', 'external'), ('pick', 'place'), (20, 40),
            ('normal', 'jam', 'guide', 'lock', 'skew'), ('overview', 'C3', 'C4', 'C5', 'C6', 'C7', 'quad')):
        data = dict(camera=camera, operation=action, area=area, tier=4, attempts=1, run=2**31-1,
                    task=task, feet=feet, sample=sample)
        assert AmlsStream._selection_for(AmlsStream.validate(data)) == (
            task, area, action, feet, 4, sample, 1, 2**31-1, camera)
    for tier, attempts in product(range(1, 5), range(1, 4)):
        assert AmlsStream.validate(dict(JOB, tier=tier, attempts=attempts))


def test_only_explicit_exercise_inputs_are_accepted():
    invalid = [None, [], dict(JOB, coordinates=[0, 0]), dict(JOB, success=True), dict(JOB, image='frame')]
    for key, value in JOB.items():
        invalid.append({k: v for k, v in JOB.items() if k != key})
        for bad in (None, [], {}, True, '', *([float(value), str(value)] if type(value) is int else [])):
            invalid.append(dict(JOB, **{key: bad}))
    invalid.extend((dict(JOB, task='start'), dict(JOB, area='ship'), dict(JOB, operation='lift'),
                    dict(JOB, camera='C8'), dict(JOB, sample='unknown'), dict(JOB, feet=45),
                    dict(JOB, tier=0), dict(JOB, tier=5), dict(JOB, attempts=0), dict(JOB, attempts=4),
                    dict(JOB, run=-1), dict(JOB, run=2**31)))
    for payload in invalid:
        with pytest.raises(gateway.StreamCommandError) as caught:
            AmlsStream.validate(payload)
        assert caught.value.status == 400


class View:
    frames = 0
    resolution = (1600, 900)
    error = jpeg_frame = recognition = None
    closed = False

    def __init__(self):
        self.calls = []

    def select(self, *args):
        self.calls.append(args)

    def tick(self):
        self.frames += 1
        self.jpeg_frame = f'frame-{self.frames}'.encode()
        self.recognition = dict(frame=self.frames, camera=self.calls[-1][-1])

    def stats(self):
        return {'capture_fps': 15}

    def close(self):
        self.closed = True


@pytest.mark.asyncio
async def test_amls_http_permissions_camera_lease_and_frame_retirement(monkeypatch):
    g = gateway.Sim2RealStream()
    assert isinstance(g.amls, AmlsStream)
    g.amls = AmlsStream(View)
    sessions = {role: dict(role=role, expires=gateway.time.time()+120)
                for role in ('sim2real', 'viewer', 'admin', 'product')}

    async def asset(request):
        return PlainTextResponse('asset')

    async def execute(action, params):
        assert action == 'sim2real_amls'
        try:
            return g.amls.command(**params)
        except gateway.StreamCommandError as exc:
            return dict(error=str(exc), statusCode=exc.status)

    async def camera_switch():
        assert len(g.amls._view.calls) == 1
        g.amls.command('sim2real', sessions['sim2real'], dict(JOB, camera='quad'))

    kit = SimpleNamespace(app=SimpleNamespace(get_app=lambda: SimpleNamespace(next_update_async=camera_switch)))
    monkeypatch.setitem(sys.modules, 'omni', SimpleNamespace(kit=kit))
    monkeypatch.setitem(sys.modules, 'omni.kit', kit)
    monkeypatch.setitem(sys.modules, 'omni.kit.app', kit.app)
    app = Starlette(routes=[Route('/static/{name}', asset)])
    gateway.install_routes(app, g, execute)
    accounts = SimpleNamespace(configured=lambda: True, session=sessions.get)
    auth = ViewerAuth(app, accounts, devices=object())
    async with AsyncClient(transport=ASGITransport(app=auth), base_url='http://test/api/sim2real/',
                           headers={'Origin': 'http://test'}) as client:
        assert (await client.post('amls', json=JOB)).status_code == 401
        assert (await client.get('amls-stream')).status_code == 401
        for role in ('viewer', 'product', 'admin', 'sim2real'):
            client.cookies.set(COOKIE, role)
            for ext in ('css', 'js'):
                response = await client.get(f'http://test/static/smartport-amls.{ext}')
                assert response.status_code == (403 if role in ('viewer', 'product') else 200)
            if role in ('viewer', 'product'):
                assert (await client.post('amls', json=JOB)).status_code == 403
                assert (await client.get('amls-stream')).status_code == 403

        assert (await client.get('amls')).status_code == 405
        assert (await client.post('amls-stream')).status_code == 405
        assert (await client.post('amls', json=dict(JOB, feet=30))).status_code == 400
        assert (await client.post('amls', content=b' ' * 4097)).status_code == 413
        assert g.amls._view is None
        initial = (await client.post('amls', json=JOB)).json()
        assert not initial['streamReady'] and initial['recognition'] is None
        view_id, view = initial['viewId'], g.amls._view
        g.tick()
        assert g.airs._view is g.aiss._view is g.cpgs._view is None
        client.cookies.set(COOKIE, 'admin')
        assert (await client.post('amls', json=JOB)).status_code == 409
        assert (await client.get('amls-stream', params={'view': view_id})).status_code == 503
        client.cookies.set(COOKIE, 'sim2real')
        poll = (await client.post('amls', json=JOB)).json()
        assert poll == dict(initial, frame=1, streamReady=True, fps=15, recognition=view.recognition)
        stream = await client.get('amls-stream', params={'view': view_id})
        assert stream.headers['content-type'].startswith('multipart/x-mixed-replace')
        assert stream.content.count(b'frame-1') == 1
        assert (await client.get('amls-stream', params={'view': view_id})).status_code == 503
        quad = dict(JOB, camera='quad')
        switched = (await client.post('amls', json=quad)).json()
        assert switched['viewId'] != view_id and switched['recognition'] is None
        assert view.calls[-1] == (*view.calls[0][:-1], 'quad')
        g.tick()
        assert (await client.post('amls', json=quad)).json()['recognition'] == dict(frame=2, camera='quad')
        repeat = (await client.post('amls', json=dict(quad, run=1))).json()
        assert repeat['viewId'] != switched['viewId'] and not repeat['streamReady']
        sessions['sim2real']['expires'] = 0
        g.tick()
        assert view.closed and not g.amls.matches('sim2real', repeat['viewId'])
    g.close()
