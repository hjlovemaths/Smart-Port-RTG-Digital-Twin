"""Exercise session isolation and the HTTP-to-Kit handoff without a GPU."""

import asyncio
import json
from pathlib import Path
import sys
import time
from types import SimpleNamespace

import pytest

pytest.importorskip('numpy')
pytest.importorskip('starlette')
from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))
import sim2real_ship_frames as frames


class View:
    def __init__(self, crane):
        self.crane = crane
        self.error = ''
        self.closed = False
        self.jpeg_frame = None

    def show(self, run, index, camera):
        assert run['scene']['crane'] == self.crane
        assert run['frames'][index]['points'].shape == (1, 3)
        self.new = f'{self.crane}:{index}:{camera}'.encode()
        self.jpeg_frame = None

    def tick(self):
        self.jpeg_frame = self.new

    def close(self):
        self.closed = True


def post(store, key, index=0, camera='overview', token='alice', **extra):
    async def receive():
        body = json.dumps(dict(renderId=key, index=index, camera=camera, **extra)).encode()
        return {'type': 'http.request', 'body': body, 'more_body': False}

    return store.handle(Request({
        'type': 'http', 'method': 'POST', 'smartport_session_token': token,
        'smartport_session': {'role': 'sim2real', 'expires': time.time() + 900},
    }, receive))


def register(store, crane='STS_08'):
    return store.remember('alice', {'scene': {'crane': crane}, 'frames': [
        {'points': [[k, 2, 3]]} for k in range(2)
    ]})


@pytest.mark.asyncio
async def test_only_kit_tick_composes_each_scene_once(monkeypatch):
    store = frames.ShipFrames(View)
    calls = []

    def load(crane):
        calls.append(crane)
        return {'crane': crane}

    monkeypatch.setitem(sys.modules, 'sim2real_ship_scene', SimpleNamespace(load_scene=load))
    first, second = [asyncio.create_task(store.snapshot('STS_09')) for _ in range(2)]
    await asyncio.sleep(0)
    assert not calls
    store.tick()
    result = await asyncio.wait_for(asyncio.gather(first, second), 1.)
    assert result == [{'crane': 'STS_09'}] * 2
    assert await store.snapshot('STS_09') == result[0]
    assert calls == ['STS_09']
    assert store._view is None


@pytest.mark.asyncio
async def test_render_only_selected_crane_seeks_switches_and_releases():
    store = frames.ShipFrames(View)
    key = register(store)
    old = None
    for scan, index, camera, crane in [(key, 1, 'follow', 'STS_08'), (key, 0, 'mount', 'STS_08'),
                                        (register(store, 'STS_10'), 1, 'overview', 'STS_10')]:
        task = asyncio.create_task(post(store, scan, index, camera))
        await asyncio.sleep(0)
        assert not task.done()
        store.tick()
        response = await asyncio.wait_for(task, 1)
        assert response.headers['content-type'] == 'image/jpeg'
        assert 'no-store' in response.headers['cache-control']
        assert response.body == f'{crane}:{index}:{camera}'.encode()
        if old:
            assert old.closed == (old.crane != crane)
        old = store._view
        store._idle_since -= 1
        store.tick()
        assert not old.closed
    store._idle_since -= frames.VIEW_IDLE
    store.tick()
    assert old.closed and store._view is None


@pytest.mark.asyncio
async def test_return_uses_only_exact_pose_and_cloud_in_private_bounded_cache(monkeypatch):
    store = frames.ShipFrames(View)
    f = dict(trolley=1, gantry=2, spreader=[0, 0, 0], origin=[0, 0, 10], feet=20,
             points=[[4, 5, 6]], scanning=True)
    run = {'scene': {'crane': 'STS_08'}, 'frames': [
        f, dict(f, phase='return'), dict(f, points=[[4, 5, 7]]), dict(f, trolley=2)]}
    key = store.remember('alice', run)
    assert run['imageIndices'] == [0, 0, 2, 3]

    async def render(index, camera='overview'):
        task = asyncio.create_task(post(store, key, index, camera))
        await asyncio.sleep(0)
        assert not task.done()
        store.tick()
        return (await asyncio.wait_for(task, 1)).body

    initial = await render(0)
    monkeypatch.setattr(frames, 'MAX_JPEG_BYTES', len(initial))
    assert (await asyncio.wait_for(post(store, key, 1), 1)).body == initial
    assert (await post(store, key, 1, token='other')).status_code == 410
    assert await render(2) != initial and await render(3) != initial
    assert len(store._images) == 1
    assert await render(1) == b'STS_08:1:overview'
    assert await render(1, 'follow') == b'STS_08:1:follow'
    store.close()
    assert store._image_bytes == 0 and not store._images


@pytest.mark.asyncio
async def test_parked_frame_never_reuses_the_live_laser_at_that_station():
    store = frames.ShipFrames(View)
    f = dict(trolley=1, gantry=2, spreader=[0, 0, 0], origin=[0, 0, 10], feet=20,
             points=[[4, 5, 6]], scanning=False)
    key = store.remember('alice', {'scene': {'crane': 'STS_08'}, 'frames': [
        f, dict(f, scanning=True), dict(f, phase='complete')]})
    for index in (0, 1):
        task = asyncio.create_task(post(store, key, index))
        await asyncio.sleep(0)
        store.tick()
        assert (await asyncio.wait_for(task, 1)).body == f'STS_08:{index}:overview'.encode()
    assert (await asyncio.wait_for(post(store, key, 2), 1)).body == b'STS_08:0:overview'
    store.close()


@pytest.mark.asyncio
async def test_prefetched_pose_starts_only_after_previous_readback():
    store = frames.ShipFrames(View)
    key = register(store)
    first, second = [asyncio.create_task(post(store, key, i)) for i in (0, 1)]
    await asyncio.sleep(0)
    store.tick()
    assert store._view.new == b'STS_08:1:overview'
    assert store._view.jpeg_frame is None
    assert (await asyncio.wait_for(first, 1)).body == b'STS_08:0:overview'
    assert not second.done()
    store.tick()
    assert (await asyncio.wait_for(second, 1)).body == b'STS_08:1:overview'
    store.close()


@pytest.mark.asyncio
async def test_render_rejects_invalid_inputs_other_sessions_and_evicted_runs():
    store = frames.ShipFrames(View)
    key = register(store)
    assert (await post(store, key, token='other')).status_code == 410
    for invalid in ({'index': False}, {'index': -1}, {'index': 2}, {'camera': '/World/Other'},
                    {'stage': 'other.usd'}, {'points': []}):
        assert (await post(store, key, **invalid)).status_code == 400
    for _ in range(frames.MAX_RUNS):
        register(store)
    assert (await post(store, key)).status_code == 410
    assert store._view is None


@pytest.mark.asyncio
async def test_departure_cancels_only_outgoing_session_and_preserves_replay(monkeypatch):
    store = frames.ShipFrames(View)
    key = register(store)
    second = store.remember('bob', {'scene': {'crane': 'STS_09'}, 'frames': [{'points': [[1, 2, 3]]}]})
    monkeypatch.setattr(frames.render_guard, 'cleanup_pending', lambda: True)
    pending = asyncio.create_task(post(store, key))
    await asyncio.sleep(0)
    store.tick()
    assert store._current and store._view is None
    queued = asyncio.create_task(post(store, key, 1))
    other = asyncio.create_task(post(store, second, token='bob'))
    await asyncio.sleep(0)
    store.release_for('alice')
    assert [reply.status_code for reply in await asyncio.gather(pending, queued)] == [409, 409]
    assert not other.done()
    monkeypatch.setattr(frames.render_guard, 'cleanup_pending', lambda: False)
    store.tick()
    assert (await other).body == b'STS_09:0:overview'
    active = store._view
    store.release_for('alice')
    assert not active.closed
    store.release_for('bob')
    assert active.closed and store._view is None
    assert (await post(store, second, token='bob')).status_code == 200
    assert key in store._runs
    store.close()


@pytest.mark.asyncio
async def test_render_queues_are_bounded_and_shutdown_resolves_waiting_requests():
    store = frames.ShipFrames(View)
    key = register(store)
    pending = [asyncio.create_task(post(store, key)) for _ in range(2)]
    await asyncio.sleep(0)
    assert (await post(store, key)).status_code == 409
    store.close()
    assert [result.status_code for result in await asyncio.gather(*pending)] == [503, 503]
    assert (await post(store, key)).status_code == 410
