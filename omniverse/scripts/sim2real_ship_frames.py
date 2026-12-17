"""Bounded, session-scoped STS replay data and Kit-thread RTX frame requests."""

import asyncio
from collections import OrderedDict, deque
from concurrent.futures import Future, InvalidStateError
from dataclasses import dataclass, field
import json
import logging
import secrets
import threading
import time

from starlette.responses import JSONResponse, Response

import sim2real_render_guard as render_guard


LOGGER = logging.getLogger(__name__)
HEADERS = {'Cache-Control': 'private, no-store'}
CAMERAS = ('overview', 'follow', 'mount')
MAX_RUNS = 8
RUN_TTL = 1800
MAX_WAIT = 60
VIEW_IDLE = 30
MAX_JPEG_BYTES = 48 * 1024 * 1024  # Shared limit, including all sessions and cameras.


def _error(code, message):
    return JSONResponse({'detail': message}, status_code=code, headers=HEADERS)


@dataclass
class Request:
    token: str
    run: dict
    index: int
    camera: str
    session: dict
    deadline: float
    cache_key: tuple
    result: Future = field(default_factory=Future)

    def finish(self, response):
        try:
            self.result.set_result(response)
        except InvalidStateError:
            pass  # Client disconnected or timed out while Kit was rendering.


class ShipFrames:
    """The HTTP handler can enqueue work but only tick() touches USD or Hydra."""

    def __init__(self, view_factory=None):
        self._view_factory = view_factory
        self._view = self._current = None
        self._last_token = None
        self._opened_at = self._idle_since = 0.
        self._lock = threading.Lock()
        self._queue = deque()
        self._runs = OrderedDict()
        self._images = OrderedDict()
        self._image_bytes = 0
        self._snapshots = {}
        self._loading = {}

    async def snapshot(self, crane):
        """Request immutable geometry on the Kit thread, before CPU raycasts."""
        with self._lock:
            if crane in self._snapshots:
                return self._snapshots[crane]
            if crane not in self._loading:
                self._loading[crane] = Future()
            future = self._loading[crane]
        return await asyncio.wait_for(asyncio.shield(asyncio.wrap_future(future)), MAX_WAIT)

    def _read_scene(self, crane, future):
        try:
            from sim2real_ship_scene import load_scene

            scene = load_scene(crane)
            with self._lock:
                self._snapshots[crane] = scene
            future.set_result(scene)
        except Exception as exc:
            future.set_exception(exc)
        finally:
            with self._lock:
                self._loading.pop(crane, None)

    def remember(self, token, run):
        import numpy as np

        # A full replay may have hundreds of thousands of returns. Keep just
        # one compact copy of each cloud, without retaining the JSON response.
        frames, stations = [], {}
        for index, f in enumerate(run['frames']):
            cloud = np.asarray(f['points'], dtype=np.float32).reshape(-1, 3)
            source = index
            if 'scanning' in f:
                # Reuse identical poses and hits, never PLC data. In particular
                # the final parked pose already exists before the laser starts.
                pose = (f['scanning'], f['trolley'], f['gantry'], tuple(f['spreader']), tuple(f['origin']), f['feet'])
                other = stations.setdefault(pose, index)
                if other != index and np.array_equal(cloud, frames[other]['points']):
                    source, cloud = other, frames[other]['points']
            frames.append(dict(f, points=cloud, image_index=source))
        # Give the browser the same exact-match decision as the server.
        # These indices are local to this run, and never authorize a fetch.
        run['imageIndices'] = [frame['image_index'] for frame in frames]
        key = secrets.token_urlsafe(18)
        with self._lock:
            self._runs[key] = (token, time.monotonic(), dict(run, frames=frames))
            while len(self._runs) > MAX_RUNS:
                self._evict_run()
        return key

    def _evict_run(self):
        key, _ = self._runs.popitem(last=False)
        for item in list(self._images):
            if item[0] == key:
                self._image_bytes -= len(self._images.pop(item))

    def _save_image(self, key, jpeg):
        with self._lock:
            if key[0] not in self._runs or key in self._images:
                return
            self._images[key] = jpeg
            self._image_bytes += len(jpeg)
            while self._image_bytes > MAX_JPEG_BYTES:
                self._image_bytes -= len(self._images.popitem(last=False)[1])

    async def handle(self, request, *, still_current=None):
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 1024:
                return _error(413, '视口请求过长。')
            body.extend(chunk)
        try:
            data = json.loads(body)
        except (ValueError, RecursionError):
            return _error(400, '视口请求需要 JSON 参数。')
        if (not isinstance(data, dict) or data.keys() != {'renderId', 'index', 'camera'}
                or not isinstance(data['renderId'], str) or type(data['index']) is not int
                or data['camera'] not in CAMERAS):
            return _error(400, '请选择有效的回放帧和视角。')
        key, index = data['renderId'], data['index']
        token = request.scope['smartport_session_token']
        session = request.scope['smartport_session']
        now = time.monotonic()
        with self._lock:
            if still_current and not still_current():
                return JSONResponse({'detail': '页面已切换。'}, 409,
                                    headers={**HEADERS, 'X-Sim2Real-Stale': '1'})
            entry = self._runs.get(key)
            if not entry or token != entry[0] or now - entry[1] >= RUN_TTL:
                return _error(410, '扫描记录已失效，请重新扫描。')
            run = entry[2]
            if not 0 <= index < len(run['frames']):
                return _error(400, '回放帧超出扫描范围。')
            if session.get('expires', 0) <= time.time():
                return _error(401, '登录已失效。')
            self._runs[key] = (token, now, run)
            self._runs.move_to_end(key)
            cache_key = (key, data['camera'], run['frames'][index]['image_index'])
            if cache_key in self._images:
                self._images.move_to_end(cache_key)
                return Response(self._images[cache_key], media_type='image/jpeg', headers=HEADERS)
            if len(self._queue) >= 2:
                return _error(409, 'Omniverse 正在处理其他画面，请稍后重试。')
            job = Request(token, run, index, data['camera'], session, now + MAX_WAIT, cache_key)
            self._queue.append(job)
        try:
            return await asyncio.wait_for(asyncio.wrap_future(job.result), MAX_WAIT)
        except asyncio.TimeoutError:
            return _error(504, 'Omniverse 视口等待超时，请重试。')

    def _start(self, job):
        crane = job.run['scene']['crane']
        if self._view is not None and self._view.crane != crane:
            self._release()
        if self._view is None:
            if render_guard.cleanup_pending() and not render_guard.cleanup_stalled():
                return
            problem = render_guard.opening_problem()
            if problem:
                job.finish(_error(503, problem))
                self._current = None
                return
            if self._view_factory is None:
                from sim2real_ship_view import ShipView

                self._view_factory = ShipView
            self._view = self._view_factory(crane)
            self._opened_at = time.monotonic()
        self._last_token = job.token
        self._view.show(job.run, job.index, job.camera)

    def _next_request(self, crane=None):
        with self._lock:
            while self._queue and self._queue[0].result.done():
                self._queue.popleft()
            if self._queue and (crane is None or self._queue[0].run['scene']['crane'] == crane):
                return self._queue.popleft()

    def tick(self):
        now = time.monotonic()
        try:
            start = self._current is None or self._view is None
            if self._current is None:
                with self._lock:
                    pending = next(iter(self._loading.items()), None)
                if pending:
                    self._read_scene(*pending)
                    return
                with self._lock:
                    while self._runs and now - next(iter(self._runs.values()))[1] >= RUN_TTL:
                        self._evict_run()
                self._current = self._next_request()
                if self._current is None:
                    if self._view and now - self._idle_since >= VIEW_IDLE:
                        self._release()
                    return
            if now > self._current.deadline:
                raise TimeoutError('No new ship drawable')
            if start:
                self._start(self._current)
                if self._view is None:
                    return
            job = self._current
            self._view.tick()
            if self._view.error:
                raise RuntimeError(self._view.error)
            jpeg = self._view.jpeg_frame
            if jpeg is not None:
                if job.session.get('expires', 0) <= time.time():
                    job.finish(_error(401, '登录已失效。'))
                else:
                    self._save_image(job.cache_key, jpeg)
                    job.finish(Response(jpeg, media_type='image/jpeg', headers=HEADERS))
                self._idle_since = now
                # Stage an already requested playback pose in this same update.
                # Readback has finished, so the two frames cannot mix. Keep a
                # full update boundary before changing the underlying stage.
                self._current = self._next_request(self._view.crane)
                if self._current:
                    self._start(self._current)
        except Exception:
            LOGGER.exception('Ship scan RTX frame failed')
            if self._current:
                self._current.finish(_error(503, 'Omniverse 船扫画面生成失败，请重试。'))
                self._current = None
            self._release()

    def release_for(self, token):
        """Drop only this tab's work, preserving replay data and other readers."""
        with self._lock:
            cancelled = [job for job in self._queue if job.token == token]
            self._queue = deque(job for job in self._queue if job.token != token)
        if self._current and self._current.token == token:
            cancelled.append(self._current)
            self._current = None
        if self._last_token == token:
            self._release()
        for job in cancelled:
            job.finish(_error(409, '已离开船扫画面。'))

    def stop_rendering(self, message):
        if self._current:
            self._current.finish(_error(503, message))
            self._current = None
        self._release()

    def _release(self):
        self._last_token = None
        view, self._view = self._view, None
        if view is not None:
            try:
                view.close()
            except Exception:
                LOGGER.exception('Closing the STS viewport failed')

    def close(self):
        self._release()
        with self._lock:
            jobs = list(self._queue)
            self._queue.clear()
            self._runs.clear()
            self._images.clear()
            self._image_bytes = 0
            self._snapshots.clear()
            for future in self._loading.values():
                future.cancel()
            self._loading.clear()
        if self._current:
            jobs.append(self._current)
            self._current = None
        for job in jobs:
            job.finish(_error(503, 'Omniverse 视口已关闭。'))
