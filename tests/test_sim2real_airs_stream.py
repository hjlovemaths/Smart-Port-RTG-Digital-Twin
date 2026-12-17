"""Exercise the authenticated AIRS transport without loading Kit or creating a GPU viewport."""

from pathlib import Path
import sys
from types import SimpleNamespace

from httpx import ASGITransport, AsyncClient
import pytest
from starlette.applications import Starlette

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))
import sim2real_airs_stream as airs
import sim2real_stream_gateway as stream


TRUCK = {'task': 'truck', 'camera': 'C22', 'feet': 20}
DOOR = {'task': 'door', 'camera': 'C4', 'feet': 20, 'sample': 'dry', 'direction': 'left', 'angle': 0}


class View:
    def __init__(self):
        self.error = ''
        self.frames = 0
        self.resolution = (1920, 1080)
        self.jpeg_frame = self.recognition = None
        self.selections = []
        self.closed = False

    def select(self, *selection):
        self.selections.append(selection)

    def tick(self):
        self.frames += 1
        self.jpeg_frame = str(self.selections[-1]).encode()

    def stats(self):
        return {'capture_fps': 10}

    def close(self):
        self.closed = True


@pytest.mark.asyncio
async def test_airs_routes_reject_external_input_and_end_old_mjpeg_on_switch(monkeypatch):
    session = {'role': 'sim2real', 'expires': stream.time.time() + 120}
    gateway = stream.Sim2RealStream()
    gateway.airs = airs.AirsStream(View)
    app = Starlette()

    async def authenticated(scope, receive, send):
        scope.update(smartport_session_token='first', smartport_session=session)
        await app(scope, receive, send)

    async def execute(action, params):
        assert action == 'sim2real_airs'
        return gateway.airs.command(**params)

    async def switch_camera():
        assert len(gateway.airs._view.selections) == 1, 'The retired stream should stop on the next Kit tick'
        gateway.airs.command('first', session, dict(TRUCK, camera='C8'))
        gateway.tick()

    kit = SimpleNamespace(app=SimpleNamespace(get_app=lambda: SimpleNamespace(next_update_async=switch_camera)))
    monkeypatch.setitem(sys.modules, 'omni', SimpleNamespace(kit=kit))
    monkeypatch.setitem(sys.modules, 'omni.kit', kit)
    monkeypatch.setitem(sys.modules, 'omni.kit.app', kit.app)
    stream.install_routes(app, gateway, execute)
    async with AsyncClient(transport=ASGITransport(app=authenticated),
                           base_url='http://test/api/sim2real/') as client:
        for invalid in ([], {}, dict(TRUCK, url='https://test'), dict(TRUCK, camera='/World/Camera'),
                        dict(TRUCK, task='type'), dict(TRUCK, feet=20.0), dict(TRUCK, sample='other'),
                        dict(TRUCK, task='number', camera='C13'), dict(TRUCK, camera='C11'),
                        dict(TRUCK, task='number', feet=40, camera='C12'),
                        dict(TRUCK, task='number', feet=45, camera='C12'),
                        dict(TRUCK, task='number', camera='C8'),
                        dict(TRUCK, task='number', feet=40, sample='tank'),
                        dict(TRUCK, task='number', feet=45, sample='reefer'),
                        dict(TRUCK, task='type', camera='C12', feet=40, sample='tank'),
                        dict(TRUCK, task='type', camera='C11', feet=45, sample='reefer'),
                        dict(DOOR, angle=True), dict(DOOR, direction='front'), dict(DOOR, camera='C22')):
            assert (await client.post('airs', json=invalid)).status_code == 400
        assert (await client.post('airs', content=b' ' * 4097)).status_code == 413
        assert (await client.get('airs-stream')).status_code == 503
        assert gateway.airs._view is None
        opened = (await client.post('airs', json=TRUCK)).json()
        assert not opened['streamReady'] and opened['recognition'] is None
        assert not gateway.running() and gateway.yard._view is None
        gateway.tick()
        poll = await client.post('airs', json=dict(TRUCK, sample='dry'))
        assert 'no-store' in poll.headers['cache-control']
        assert poll.json() == dict(opened, streamReady=True, frame=1, fps=10, width=1920, height=1080)
        assert gateway.airs._view.selections == [('truck', 'C22', 20, 'dry')]
        params = {'view': opened['viewId']}
        response = await client.get('airs-stream', params=params)
        assert response.headers['content-type'].startswith('multipart/x-mixed-replace')
        assert 'no-store' in response.headers['cache-control']
        assert b'C22' in response.content and b'C8' not in response.content
        assert (await client.get('airs-stream', params=params)).status_code == 503
        for feet, samples in airs.SAMPLES.items():
            for sample in samples:
                request = dict(TRUCK, task='number', feet=feet, sample=sample)
                response = await client.post('airs', json=request)
                assert response.status_code == 200
                assert gateway.airs._view.selections[-1] == ('number', 'C22', feet, sample)
        assert (await client.post('airs', json=DOOR)).status_code == 200
        assert gateway.airs._view.selections[-1] == ('door', 'C4', 20, 'dry', 'left', 0)
    view = gateway.airs._view
    gateway.close()
    assert view.closed


@pytest.mark.parametrize('camera', ['C4', 'C5', 'C6', 'C7'])
@pytest.mark.parametrize('feet', [20, 40, 45])
def test_door_switches_direction_or_angle_without_reusing_old_frames(camera, feet):
    manager = airs.AirsStream(View)
    session = {'role': 'sim2real', 'expires': stream.time.time() + 120}
    previous = None
    for direction, angle in [('left', 0), ('right', 0), ('right', 13), ('right', 60)]:
        request = dict(DOOR, camera=camera, feet=feet, direction=direction, angle=angle)
        opened = manager.command('first', session, request)
        view = manager._view
        assert view.selections[-1] == ('door', camera, feet, 'dry', direction, angle)
        assert not opened['streamReady'] and opened['recognition'] is None
        if previous:
            assert manager.frame_for('first', previous) == (None, None)
        previous = opened['viewId']
        manager.tick()
        poll = manager.command('first', session, request)
        assert poll['viewId'] == previous and poll['streamReady'] and poll['recognition'] is None
        view.recognition = {'frame': view.frames, 'value': direction}
        assert manager.command('first', session, request)['recognition'] == view.recognition
    manager.command('first', session, TRUCK)
    assert view.selections[-1] == ('truck', 'C22', 20, 'dry')
    manager.close()


def test_door_requires_exact_fields_and_keeps_other_tasks_strict():
    missing = [{k: v for k, v in DOOR.items() if k != key} for key in DOOR]
    invalid = [dict(DOOR, angle=a) for a in (-1, 61, 0.0, 5.5, '3', True, False, None, [])]
    invalid.extend([dict(DOOR, cycle=0), dict(DOOR, cycle='false'),
                    dict(DOOR, sample='tank'), dict(DOOR, feet=20.0), dict(DOOR, feet=30),
                    dict(DOOR, camera='C8'), dict(DOOR, direction='LEFT'), dict(DOOR, extra=1),
                    dict(TRUCK, direction='left'), dict(TRUCK, task='number', angle=0),
                    dict(DOOR, task='type', camera='C12')])
    for request in missing + invalid:
        with pytest.raises(stream.StreamCommandError) as failure:
            airs.AirsStream.validate(request)
        assert failure.value.status == 400


def test_airs_discards_previous_frame_and_result_on_camera_task_or_sample_change():
    manager = airs.AirsStream(View)
    session = {'role': 'sim2real', 'expires': stream.time.time() + 120}
    side = {'task': 'number', 'feet': 20, 'camera': 'C12'}
    long_side = dict(side, feet=45, camera='C13')
    roof = dict(side, camera='C22')
    first_id = manager.command('first', session, side)['viewId']
    manager.tick()
    view = manager._view
    view.recognition = {'frame': view.frames, 'value': 'old'}
    assert manager.command('first', session, side)['recognition'] == view.recognition
    # The same physical C22 can change from roof-number to cab-number OCR.
    for request in (roof, TRUCK, roof, side, dict(side, task='type'),
                    dict(side, task='type', sample='tank'), long_side, dict(roof, feet=45), long_side):
        after = manager.command('first', session, request)
        assert not after['streamReady'] and after['recognition'] is None
        assert not manager.matches('first', first_id)
        assert manager.frame_for('first', after['viewId']) == (0, None)
        first_id = after['viewId']
        manager.tick()
        assert manager.command('first', session, request)['recognition'] is None
        view.recognition = {'frame': view.frames, 'value': 'new'}
        assert manager.command('first', session, request)['recognition'] == view.recognition
    view.jpeg_frame = None
    view.tick = lambda: None
    manager.tick()
    assert manager.command('first', session, request)['recognition'] is None
    manager.close()


def test_airs_waits_for_a_new_frame_and_times_out_if_renderer_stalls(monkeypatch):
    now = 100.
    monkeypatch.setattr(airs, 'time', SimpleNamespace(monotonic=lambda: now))
    session = {'role': 'sim2real', 'expires': stream.time.time() + 120}
    manager = airs.AirsStream(View)
    manager.command('first', session, TRUCK)
    manager.tick()
    view = manager._view
    # A readback delay leaves the outgoing frame in the mock view.
    view.tick = lambda: None
    request = dict(TRUCK, camera='C9')
    new_id = manager.command('first', session, request)['viewId']
    for _ in range(stream.STARTUP_SECONDS + 1):
        now += 1
        assert not manager.command('first', session, request)['streamReady']
        manager.tick()
    assert view.closed and not manager.matches('first', new_id)


def test_airs_lease_expiry_revocation_and_renderer_failure(monkeypatch):
    now = 100.
    monkeypatch.setattr(airs, 'time', SimpleNamespace(monotonic=lambda: now))
    manager = airs.AirsStream(View)
    operator = {'role': 'sim2real', 'expires': stream.time.time() + 120}
    admin = dict(operator, role='admin')
    first = manager.command('first', operator, TRUCK)['viewId']
    manager.tick()
    assert manager.frame_for('second', first) == (None, None)
    with pytest.raises(stream.StreamCommandError) as failure:
        manager.command('second', admin, TRUCK)
    assert failure.value.status == 409
    previous = manager._view
    now += airs.LEASE_SECONDS
    manager.tick()
    assert previous.closed and not manager.matches('first', first)
    second = manager.command('second', admin, TRUCK)['viewId']
    previous = manager._view
    admin['expires'] = 0
    manager.tick()
    assert previous.closed and not manager.matches('second', second)
    with pytest.raises(stream.StreamCommandError) as failure:
        manager.command('second', admin, TRUCK)
    assert failure.value.status == 401
    current = manager.command('first', operator, TRUCK)['viewId']
    previous = manager._view
    previous.error = 'test render failure'
    manager.tick()
    assert previous.closed and not manager.matches('first', current)
    with pytest.raises(stream.StreamCommandError) as failure:
        manager.command('first', operator, TRUCK)
    assert failure.value.status == 503
    assert manager.command('first', operator, TRUCK)['viewId'] != current
    manager.close()
