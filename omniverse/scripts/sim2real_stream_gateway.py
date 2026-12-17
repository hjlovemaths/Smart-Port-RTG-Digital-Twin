"""Lifecycle and authenticated HTTP transport for the private Sim2Real RTX viewport."""

import json
import logging
import threading
import time

from starlette.responses import JSONResponse, Response, StreamingResponse

from sim2real_physx_process import Sim2RealError
from sim2real_physx_worker import read_parameters
import sim2real_render_guard as render_guard
from sim2real_ship_frames import ShipFrames


LOGGER = logging.getLogger(__name__)
PREFIX = '/api/sim2real'
METHODS = {f'{PREFIX}/{endpoint}': method for endpoint, method in (
    ('select', 'POST'), ('state', 'GET'), ('frame', 'GET'), ('stream', 'GET'), ('command', 'POST'),
    ('ship-scan', 'POST'), ('ship-frame', 'POST'),
    ('yard-scan', 'POST'), ('yard-stream', 'GET'),
    ('msps', 'POST'), ('msps-stream', 'GET'),
    ('gmss', 'POST'), ('gmss-stream', 'GET'),
    ('airs', 'POST'), ('airs-stream', 'GET'),
    ('aiss', 'POST'), ('aiss-stream', 'GET'),
    ('cpgs', 'POST'), ('cpgs-stream', 'GET'),
    ('amls', 'POST'), ('amls-stream', 'GET'),
)}
NO_CACHE = {'Cache-Control': 'private, no-store'}
VIEW_IDLE_SECONDS = 90
POLL_IDLE_SECONDS = 15
CONTROL_IDLE_SECONDS = 30
STARTUP_SECONDS = 75
PARAMETERS = frozenset(read_parameters({})) - {'gantrySpeedMps'}
LEASED_MODULES = ('yard-scan', 'msps', 'gmss', 'airs', 'aiss', 'cpgs', 'amls')
MODULES = ('grab', 'ship-scan', *LEASED_MODULES)
STALE_SELECTION = '此页面已切换到其他系统，请重新选择。'


class StreamCommandError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _session_active(session):
    return session.get('role') in ('admin', 'sim2real') and session.get('expires', 0) > time.time()


def _validate_selection(data):
    if (not isinstance(data, dict) or data.keys() != {'module', 'generation'}
            or data['module'] not in ('', *MODULES)
            or type(data['generation']) is not int or not 0 < data['generation'] < 2**53):
        raise StreamCommandError('请选择有效的仿真系统和页面序号。')
    return data


def check_new_view():
    problem = render_guard.opening_problem()
    if problem:
        raise StreamCommandError(problem, 503)


def _empty_state(status='closed', message=''):
    return {
        'status': status, 'streamReady': False, 'camera': 'overview', 'time': 0, 'duration': 0,
        'capabilities': {'antiSway': True}, 'antiSway': False, 'comparison': None,
        'phase': '', 'phaseLabel': '', 'sway': {'x': 0, 'y': 0, 'offset': 0, 'angleDeg': 0},
        'ropeLength': 0, 'velocity': {'gantry': 0, 'trolley': 0, 'hoist': 0}, 'attached': False,
        'parameters': read_parameters({}), 'message': message,
    }


class Sim2RealStream:
    """One RTG viewport, one controller, and bounded latest-frame fan-out to authorized viewers."""

    def __init__(self, view_factory=None, simulation_factory=None):
        from sim2real_airs_stream import AirsStream
        from sim2real_aiss_stream import AissStream
        from sim2real_amls_stream import AmlsStream
        from sim2real_cpgs_stream import CpgsStream
        from sim2real_msps_stream import MspsStream
        from sim2real_gmss_stream import GmssStream
        from sim2real_yard_scan import YardStream

        self.ship_frames = ShipFrames()
        self.yard = YardStream()
        self.msps = MspsStream()
        self.gmss = GmssStream()
        self.airs = AirsStream()
        self.aiss = AissStream()
        self.cpgs = CpgsStream()
        self.amls = AmlsStream()
        self._view_factory = view_factory
        self._simulation_factory = simulation_factory
        self._view = self._simulation = None
        self._owner = None
        self._owner_seen = self._opened_at = self._last_tick = 0.0
        self._selections = {}
        self._grab_viewers = {}
        self._next_prune = self._next_memory_check = 0.
        self._camera = 'overview'
        self._guard = threading.Lock()
        self._state = _empty_state()
        self._stream_open = False
        self._frame = None
        self._revision = 0

    def _leased(self, module):
        return self.yard if module == 'yard-scan' else getattr(self, module)

    def current(self, token, module, generation):
        with self._guard:
            selected = self._selections.get(token)
            # Keep clients that predate /select working until they opt in.
            if selected is None:
                return generation is None
            return (module, generation) == selected[:2]

    def select_module(self, token, session, payload):
        """Kit thread only. Invalidate readers before returning native resources."""
        if not token or not _session_active(session):
            raise StreamCommandError('登录已过期。', 401)
        _validate_selection(payload)
        module, generation = payload['module'], payload['generation']
        with self._guard:
            previous = self._selections.get(token)
            if previous:
                old_module, old_generation, _ = previous
                if generation < old_generation or (
                        generation == old_generation and module and module != old_module):
                    raise StreamCommandError(STALE_SELECTION, 409)
            # Keep the generation even on pagehide to reject late requests.
            self._selections[token] = (module, generation, session)
        if not previous or previous[0] != module:
            self._leave_other_modules(token, module)
        if module and render_guard.cleanup_pending():
            if render_guard.cleanup_stalled():
                raise StreamCommandError(render_guard.opening_problem(), 503)
            return None
        return {'ready': True}

    def _leave_other_modules(self, token, module):
        if module != 'grab':
            with self._guard:
                self._grab_viewers.pop(token, None)
                if self._owner and self._owner[0] == token:
                    self._owner = None
                close_grab = self._stream_open and not self._grab_viewers
            if close_grab:
                self._close_grab()
        if module != 'ship-scan':
            self.ship_frames.release_for(token)
        for name in LEASED_MODULES:
            if name != module:
                self._leased(name).release_for(token)

    def dispatch(self, action, token, session, payload, generation=None):
        """Recheck on dequeue. A browser abort cannot retract an enqueued command."""
        if action == 'sim2real_select':
            return self.select_module(token, session, payload) or {'ready': False}
        module = ('grab' if action == 'sim2real_stream_command'
                  else action.removeprefix('sim2real_').replace('_', '-'))
        if not _session_active(session):
            raise StreamCommandError('登录已过期。', 401)
        if module not in ('grab', *LEASED_MODULES) or not self.current(token, module, generation):
            raise StreamCommandError(STALE_SELECTION, 409)
        if generation is None and (module != 'grab' or payload.get('action') == 'open'):
            self._leave_other_modules(token, module)
        target = self if module == 'grab' else self._leased(module)
        return target.command(token, session, payload)

    def _visit(self, token, now):
        selected = self._selections.get(token)
        if selected is None or selected[0] == 'grab':
            self._grab_viewers[token] = now + (POLL_IDLE_SECONDS if selected else VIEW_IDLE_SECONDS)

    def _controller(self, token, now):
        if self._owner and (now - self._owner_seen >= CONTROL_IDLE_SECONDS or not _session_active(self._owner[1])):
            self._owner = None
        return self._owner is not None and self._owner[0] == token

    def state_for(self, token):
        now = time.monotonic()
        with self._guard:
            if self._stream_open:
                self._visit(token, now)
            controller = self._controller(token, now)
            if controller:
                self._owner_seen = now
            return dict(self._state, controller=controller)

    def frame_for(self, token, *, renew=True):
        now = time.monotonic()
        with self._guard:
            if renew and self._stream_open:
                self._visit(token, now)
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
            self._close_grab()
            self._publish(_empty_state('error', 'Omniverse 视口启动失败。'))
            raise StreamCommandError('Omniverse 视口启动失败。', 503) from error

    def command(self, token, session, payload):
        """Run on the Kit main thread. Every state change advances in a single order."""
        if not _session_active(session):
            raise StreamCommandError('登录已过期。', 401)
        _validate_command(payload)
        action = payload['action']
        if action == 'open' and self._view is None:
            check_new_view()
        now = time.monotonic()
        with self._guard:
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
        resolution = stats.get('resolution', (1600, 1000))
        state = dict(state, camera=self._camera, streamReady=bool(frame),
                     render={'width': resolution[0], 'height': resolution[1],
                             'fps': stats.get('target_fps', 24), 'captureFps': stats.get('capture_fps'),
                             'renderer': 'Omniverse RTX'})
        if not frame and state['status'] not in ('solving', 'error'):
            state.update(status='opening', message='正在等待 Omniverse RTX 首帧。')
        self._publish(state, frame)

    def _guard_memory(self, now):
        if now < self._next_memory_check:
            return
        self._next_memory_check = now + .25
        # Never touch the main port stage. Release at most one system, giving
        # native retirement time to finish before assessing another viewer.
        active = [manager for manager in (self, self.ship_frames, *(self._leased(n) for n in LEASED_MODULES))
                  if manager._view is not None]
        if not active or render_guard.cleanup_pending():
            return
        remaining = render_guard.available_commit()
        if remaining is None or remaining >= render_guard.CRITICAL_COMMIT_BYTES:
            return
        latest = max(active, key=lambda manager: manager._opened_at)
        LOGGER.warning('Low commit headroom (%d MiB), stopping %s', remaining >> 20, type(latest).__name__)
        self._next_memory_check = now + 5.
        if latest is self:
            self._close_grab()
            self._publish(_empty_state('error', render_guard.PRESSURE_MESSAGE))
        elif latest is self.ship_frames:
            latest.stop_rendering(render_guard.PRESSURE_MESSAGE)
        else:
            latest.close()
            latest._error = render_guard.PRESSURE_MESSAGE

    def tick(self):
        now = time.monotonic()
        self._guard_memory(now)
        if now >= self._next_prune:
            self._next_prune = now + 5.
            with self._guard:
                expired = [key for key, (_, _, session) in self._selections.items()
                           if not _session_active(session)]
                for token in expired:
                    del self._selections[token]
            for token in expired:
                self._leave_other_modules(token, '')
        self.ship_frames.tick()
        for name in LEASED_MODULES:
            self._leased(name).tick()
        if self._view is None:
            return
        now = time.monotonic()
        with self._guard:
            for token, deadline in tuple(self._grab_viewers.items()):
                if now >= deadline:
                    del self._grab_viewers[token]
            idle = not self._grab_viewers
        if idle:
            self._close_grab()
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
            self._close_grab()
            self._publish(_empty_state('error', 'Omniverse 画面暂不可用，可点击重连。'))

    def close(self):
        self.ship_frames.close()
        for name in LEASED_MODULES:
            self._leased(name).close()
        with self._guard:
            self._selections.clear()
        self._close_grab()

    def _close_grab(self):
        simulation, view = self._simulation, self._view
        self._simulation = self._view = None
        for resource in (simulation, view):
            if resource is not None:
                try:
                    resource.close()
                except Exception:
                    LOGGER.exception('Could not close a Sim2Real RTX resource')
        with self._guard:
            self._grab_viewers.clear()
            self._owner = None
            self._stream_open = False
        self._publish(_empty_state())


async def read_command(request, validate=None):
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 4096:
            raise StreamCommandError('请求内容过长。', 413)
        body.extend(chunk)
    try:
        data = json.loads(body)
    except (ValueError, UnicodeError, RecursionError) as error:
        raise StreamCommandError('请输入有效的仿真命令。') from error
    return (validate or _validate_command)(data)


def _validate_command(data):
    if not isinstance(data, dict):
        raise StreamCommandError('请输入有效的仿真命令。')
    action = data.get('action')
    if action in ('open', 'release', 'play', 'pause', 'reset') and data.keys() == {'action'}:
        return data
    if action in ('run', 'compare'):
        keys = {'action', 'parameters'}
        if action == 'run' and 'antiSway' in data:
            keys.add('antiSway')
        parameters = data.get('parameters')
        if (data.keys() == keys and type(data.get('antiSway', False)) is bool
                and isinstance(parameters, dict) and parameters.keys() <= PARAMETERS):
            try:
                read_parameters(parameters)
            except ValueError as error:
                raise StreamCommandError('仿真参数必须为允许范围内的数值。') from error
            return data
    if (action == 'replay' and data.keys() == {'action', 'antiSway', 'fromStop'}
            and type(data['antiSway']) is bool and type(data['fromStop']) is bool):
        return data
    if action == 'camera' and data.keys() == {'action', 'camera'} and data['camera'] in ('overview', 'sway'):
        return data
    raise StreamCommandError('请输入有效的仿真命令。')


def install_routes(app, gateway, execute):
    from starlette.routing import Route

    def generation(request):
        raw = request.headers.get('x-sim2real-generation', request.query_params.get('generation'))
        if raw is None:
            return None
        return int(raw) if len(raw) <= 16 and raw.isascii() and raw.isdecimal() else -1

    def stale():
        return JSONResponse({'detail': STALE_SELECTION}, 409, headers={**NO_CACHE, 'X-Sim2Real-Stale': '1'})

    async def select(request):
        return await command(request, action='sim2real_select', validate=_validate_selection)

    async def state(request):
        if not gateway.current(request.scope['smartport_session_token'], 'grab', generation(request)):
            return stale()
        return JSONResponse(gateway.state_for(request.scope['smartport_session_token']), headers=NO_CACHE)

    async def frame(request):
        if not gateway.current(request.scope['smartport_session_token'], 'grab', generation(request)):
            return stale()
        _, jpeg = gateway.frame_for(request.scope['smartport_session_token'])
        if jpeg is None:
            return JSONResponse({'detail': 'Omniverse 画面尚未就绪。'}, 503, headers=NO_CACHE)
        return Response(jpeg, media_type='image/jpeg', headers=NO_CACHE)

    async def stream(request, *, leased=None):
        token = request.scope['smartport_session_token']
        session = request.scope['smartport_session']
        view_id = request.query_params.get('view')
        version = generation(request)
        if leased is None and not gateway.current(token, 'grab', version):
            return stale()
        if not (leased.matches(token, view_id) if leased is not None else gateway.running()):
            return JSONResponse({'detail': '请先打开 Omniverse 画面。'}, 503, headers=NO_CACHE)

        async def frames():
            # Kit's HTTP event loop shares the render thread. Waiting for the
            # next update lets it finish a tick even under sustained traffic.
            import omni.kit.app
            app = omni.kit.app.get_app()
            last = -1
            while _session_active(session):
                if leased is not None:
                    revision, jpeg = leased.frame_for(token, view_id)
                    if revision is None:
                        break
                elif gateway.current(token, 'grab', version) and gateway.running():
                    # The current UI polls /state. A lingering MJPEG connection
                    # must not renew the lease after that page has gone away.
                    revision, jpeg = gateway.frame_for(token, renew=version is None)
                else:
                    break
                if jpeg is not None and revision != last:
                    header = f'--rtg220\r\nContent-Type: image/jpeg\r\nContent-Length: {len(jpeg)}\r\n\r\n'.encode()
                    yield header + jpeg + b'\r\n'
                    last = revision
                await app.next_update_async()
        return StreamingResponse(frames(), media_type='multipart/x-mixed-replace; boundary=rtg220',
                                 headers={**NO_CACHE, 'X-Accel-Buffering': 'no'})

    async def yard_stream(request):
        return await stream(request, leased=gateway.yard)

    async def yard_scan(request):
        return await command(request, action='sim2real_yard_scan', validate=gateway.yard.validate)

    async def msps_stream(request):
        return await stream(request, leased=gateway.msps)

    async def msps(request):
        return await command(request, action='sim2real_msps', validate=gateway.msps.validate)

    async def gmss_stream(request):
        return await stream(request, leased=gateway.gmss)

    async def gmss(request):
        return await command(request, action='sim2real_gmss', validate=gateway.gmss.validate)

    async def airs_stream(request):
        return await stream(request, leased=gateway.airs)

    async def airs(request):
        return await command(request, action='sim2real_airs', validate=gateway.airs.validate)

    async def aiss_stream(request):
        return await stream(request, leased=gateway.aiss)

    async def aiss(request):
        return await command(request, action='sim2real_aiss', validate=gateway.aiss.validate)

    async def cpgs_stream(request):
        return await stream(request, leased=gateway.cpgs)

    async def cpgs(request):
        return await command(request, action='sim2real_cpgs', validate=gateway.cpgs.validate)

    async def amls_stream(request):
        return await stream(request, leased=gateway.amls)

    async def amls(request):
        return await command(request, action='sim2real_amls', validate=gateway.amls.validate)

    async def command(request, *, action='sim2real_stream_command', validate=None):
        try:
            payload = await read_command(request, validate)
        except StreamCommandError as error:
            return JSONResponse({'detail': str(error)}, error.status, headers=NO_CACHE)
        params = {
            'token': request.scope['smartport_session_token'],
            'session': request.scope['smartport_session'], 'payload': payload,
        }
        version = generation(request)
        if version is not None and action != 'sim2real_select':
            params['generation'] = version
        result = await execute(action, params)
        if 'error' in result:
            if result['error'] == STALE_SELECTION:
                return stale()
            return JSONResponse({'detail': result['error']}, result['statusCode'], headers=NO_CACHE)
        return JSONResponse(result, headers=NO_CACHE)

    async def ship_scan(request):
        from sim2real_ship_scan import handle

        if not gateway.current(request.scope.get('smartport_session_token'), 'ship-scan', generation(request)):
            return stale()
        return await handle(request, gateway.ship_frames)

    async def ship_frame(request):
        token = request.scope['smartport_session_token']
        version = generation(request)
        return await gateway.ship_frames.handle(
            request, still_current=lambda: gateway.current(token, 'ship-scan', version))

    for endpoint in (select, state, frame, stream, command, ship_scan, ship_frame, yard_scan, yard_stream, msps, msps_stream,
                     gmss, gmss_stream, airs, airs_stream, aiss, aiss_stream, cpgs, cpgs_stream, amls, amls_stream):
        path = f'{PREFIX}/{endpoint.__name__.replace("_", "-")}'
        app.router.routes.insert(0, Route(path, endpoint, methods=[METHODS[path]]))
