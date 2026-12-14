"""Lifecycle and authenticated HTTP transport for the private Sim2Real RTX viewport."""

import asyncio
import json
import logging
import threading
import time

from starlette.responses import JSONResponse, Response, StreamingResponse

from sim2real_physx_process import Sim2RealError
from sim2real_physx_worker import read_parameters


LOGGER = logging.getLogger(__name__)
PREFIX = '/api/sim2real'
METHODS = {f'{PREFIX}/{endpoint}': method for endpoint, method in (
    ('state', 'GET'), ('frame', 'GET'), ('stream', 'GET'), ('command', 'POST'),
)}
NO_CACHE = {'Cache-Control': 'private, no-store'}
VIEW_IDLE_SECONDS = 90
CONTROL_IDLE_SECONDS = 30
STARTUP_SECONDS = 75
PARAMETERS = frozenset(read_parameters({})) - {'gantrySpeedMps'}


class StreamCommandError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _session_active(session):
    return session.get('role') in ('admin', 'sim2real') and session.get('expires', 0) > time.time()


def _empty_state(status='closed', message=''):
    return {
        'status': status, 'streamReady': False, 'camera': 'overview', 'time': 0, 'duration': 0,
        'phase': '', 'phaseLabel': '', 'sway': {'x': 0, 'y': 0, 'offset': 0, 'angleDeg': 0},
        'ropeLength': 0, 'velocity': {'gantry': 0, 'trolley': 0, 'hoist': 0}, 'attached': False,
        'parameters': read_parameters({}), 'message': message,
    }


class Sim2RealStream:
    """One RTG take, one controller, and bounded latest-frame fan-out to authorized viewers."""

    def __init__(self, view_factory=None, simulation_factory=None):
        self._view_factory = view_factory
        self._simulation_factory = simulation_factory
        self._view = self._simulation = None
        self._owner = None
        self._last_access = self._owner_seen = self._opened_at = self._last_tick = 0.0
        self._camera = 'overview'
        self._guard = threading.Lock()
        self._state = _empty_state()
        self._stream_open = False
        self._frame = None
        self._revision = 0

    def _controller(self, token, now):
        if self._owner and (now - self._owner_seen >= CONTROL_IDLE_SECONDS or not _session_active(self._owner[1])):
            self._owner = None
        return self._owner is not None and self._owner[0] == token

    def state_for(self, token):
        now = time.monotonic()
        with self._guard:
            self._last_access = now
            controller = self._controller(token, now)
            if controller:
                self._owner_seen = now
            return dict(self._state, controller=controller)

    def frame_for(self, token):
        now = time.monotonic()
        with self._guard:
            self._last_access = now
            if self._controller(token, now):
                self._owner_seen = now
            return self._revision, self._frame

    def running(self):
        with self._guard:
            return self._stream_open

    def _publish(self, state, frame=None):
        with self._guard:
            self._state = state
            if frame is not self._frame:
                self._frame = frame
                self._revision += 1

    def _open(self, now):
        if self._view is not None:
            return
        self._camera = 'overview'
        self._opened_at = self._last_tick = now
        self._publish(_empty_state('opening', '正在打开 Omniverse 场景。'))
        with self._guard:
            self._stream_open = True
        try:
            factory = self._view_factory
            if factory is None:
                from sim2real_stream_view import Sim2RealStreamView

                factory = Sim2RealStreamView
            self._view = factory()
        except Exception as error:
            LOGGER.exception('Opening the private Sim2Real RTX viewport failed')
            self.close()
            self._publish(_empty_state('error', 'Omniverse 视口启动失败。'))
            raise StreamCommandError('Omniverse 视口启动失败。', 503) from error

    def command(self, token, session, payload):
        """Run on the Kit main thread. Every state change advances in a single order."""
        if not _session_active(session):
            raise StreamCommandError('登录已过期。', 401)
        action = payload['action']
        now = time.monotonic()
        with self._guard:
            self._last_access = now
            controller = self._controller(token, now)
            if action == 'open' and self._owner is None:
                self._owner = (token, session)
                controller = True
            if controller:
                self._owner_seen = now
            if action == 'release' and controller:
                self._owner = None
        if action == 'open':
            self._open(now)
        elif action != 'release':
            if not controller:
                raise StreamCommandError('当前由另一个会话控制。', 409)
            if self._simulation is None:
                raise StreamCommandError('Omniverse 场景尚未就绪。', 409)
            if action == 'camera':
                self._view.set_camera(payload['camera'])
                self._camera = payload['camera']
            else:
                try:
                    self._simulation.command(payload)
                except Sim2RealError as error:
                    raise StreamCommandError(str(error), error.status) from error
                except (ValueError, RuntimeError) as error:
                    raise StreamCommandError(str(error)) from error
            self._publish_view()
        return self.state_for(token)

    def _publish_view(self):
        state = self._simulation.state() if self._simulation is not None else _empty_state('opening')
        stats = self._view.stats()
        frame = self._view.jpeg_frame
        resolution = stats.get('resolution', (960, 600))
        state = dict(state, camera=self._camera, streamReady=bool(frame),
                     render={'width': resolution[0], 'height': resolution[1],
                             'fps': stats.get('target_fps', 12), 'renderer': 'Omniverse RTX'})
        if not frame and state['status'] not in ('solving', 'error'):
            state.update(status='opening', message='正在等待 Omniverse RTX 首帧。')
        self._publish(state, frame)

    def tick(self):
        if self._view is None:
            return
        now = time.monotonic()
        with self._guard:
            idle = now - self._last_access >= VIEW_IDLE_SECONDS
        if idle:
            self.close()
            return
        try:
            if self._simulation is None and self._view.stage is not None:
                factory = self._simulation_factory
                if factory is None:
                    from sim2real_stream_simulation import Simulation

                    factory = Simulation
                self._simulation = factory(self._view.stage, self._view.set_time_code)
            if self._simulation is not None:
                self._simulation.tick(min(max(now - self._last_tick, 0.), 0.1))
            self._last_tick = now
            self._view.tick()
            if self._view.error:
                raise RuntimeError(self._view.error)
            if now - self._opened_at > STARTUP_SECONDS and not self._view.frames:
                raise RuntimeError('Omniverse RTX 没有返回画面')
            self._publish_view()
        except Exception:
            LOGGER.exception('The Sim2Real RTX viewport stopped')
            self.close()
            self._publish(_empty_state('error', 'Omniverse 画面暂不可用，可点击重连。'))

    def close(self):
        simulation, view = self._simulation, self._view
        self._simulation = self._view = None
        for resource in (simulation, view):
            if resource is not None:
                try:
                    resource.close()
                except Exception:
                    LOGGER.exception('Could not close a Sim2Real RTX resource')
        with self._guard:
            self._owner = None
            self._stream_open = False
        self._publish(_empty_state())


async def read_command(request):
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 4096:
            raise StreamCommandError('请求内容过长。', 413)
        body.extend(chunk)
    try:
        data = json.loads(body)
    except (ValueError, UnicodeError) as error:
        raise StreamCommandError('请输入有效的仿真命令。') from error
    if not isinstance(data, dict):
        raise StreamCommandError('请输入有效的仿真命令。')
    action = data.get('action')
    if action in ('open', 'release', 'play', 'pause', 'reset') and data.keys() == {'action'}:
        return data
    if action == 'run' and data.keys() == {'action', 'parameters'}:
        parameters = data['parameters']
        if isinstance(parameters, dict) and parameters.keys() <= PARAMETERS:
            return data
    if action == 'camera' and data.keys() == {'action', 'camera'} and data['camera'] in ('overview', 'sway'):
        return data
    raise StreamCommandError('请输入有效的仿真命令。')


def install_routes(app, gateway, execute):
    from starlette.routing import Route

    async def state(request):
        return JSONResponse(gateway.state_for(request.scope['smartport_session_token']), headers=NO_CACHE)

    async def frame(request):
        _, jpeg = gateway.frame_for(request.scope['smartport_session_token'])
        if jpeg is None:
            return JSONResponse({'detail': 'Omniverse 画面尚未就绪。'}, 503, headers=NO_CACHE)
        return Response(jpeg, media_type='image/jpeg', headers=NO_CACHE)

    async def stream(request):
        token = request.scope['smartport_session_token']
        session = request.scope['smartport_session']
        if not gateway.running():
            return JSONResponse({'detail': '请先打开 Omniverse 画面。'}, 503, headers=NO_CACHE)

        async def frames():
            last = -1
            while _session_active(session) and gateway.running():
                revision, jpeg = gateway.frame_for(token)
                if jpeg is not None and revision != last:
                    header = f'--rtg220\r\nContent-Type: image/jpeg\r\nContent-Length: {len(jpeg)}\r\n\r\n'.encode()
                    yield header + jpeg + b'\r\n'
                    last = revision
                await asyncio.sleep(1 / 20)
        return StreamingResponse(frames(), media_type='multipart/x-mixed-replace; boundary=rtg220',
                                 headers={**NO_CACHE, 'X-Accel-Buffering': 'no'})

    async def command(request):
        try:
            payload = await read_command(request)
        except StreamCommandError as error:
            return JSONResponse({'detail': str(error)}, error.status, headers=NO_CACHE)
        result = await execute('sim2real_stream_command', {
            'token': request.scope['smartport_session_token'],
            'session': request.scope['smartport_session'], 'payload': payload,
        })
        if 'error' in result:
            return JSONResponse({'detail': result['error']}, result['statusCode'], headers=NO_CACHE)
        return JSONResponse(result, headers=NO_CACHE)

    for endpoint in (state, frame, stream, command):
        path = f'{PREFIX}/{endpoint.__name__}'
        app.router.routes.insert(0, Route(path, endpoint, methods=[METHODS[path]]))
