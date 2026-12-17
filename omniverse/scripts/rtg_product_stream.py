"""An authenticated, view-only channel for the RTG product stage."""

import logging
import math
import secrets
import time

from starlette.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.routing import Route

from rtg_product_catalog import DEVICES, REGIONS
from sim2real_stream_gateway import NO_CACHE, STARTUP_SECONDS, StreamCommandError, read_command


LOGGER = logging.getLogger(__name__)
DEVICE_IDS = {item['id'] for item in DEVICES}
FOCI = {'overview', *DEVICE_IDS, *(item['id'] for item in REGIONS)}
LIMITS = {'yaw': (-360, 360), 'pitch': (-78, 82), 'zoom': (.55, 3.5), 'fit': (.25, 1.)}
IDLE = 10.


def active(session):
    return session and session.get('role') in ('product', 'admin') and session.get('expires', 0) > time.time()


def validate(data):
    if not isinstance(data, dict):
        raise StreamCommandError('无效的视图请求。')
    view = data.get('view')
    if view is not None and (not isinstance(view, str) or not 8 <= len(view) <= 48):
        raise StreamCommandError('无效的视口。')
    if view and data.keys() == {'view', 'release'} and data['release'] is True:
        return data
    focus = data.get('focus')
    if (not isinstance(focus, str) or focus not in FOCI
            or data.keys() - {'focus', 'view', 'soft', 'solo', *LIMITS}
            or type(data.get('soft', False)) is not bool or type(data.get('solo', False)) is not bool
            or (data.get('solo') and focus not in DEVICE_IDS)):
        raise StreamCommandError('请选择有效的区域或设备。')
    for key, (low, high) in LIMITS.items():
        if key in data:
            value = data[key]
            if type(value) not in (int, float) or not low <= value <= high or not math.isfinite(value):
                raise StreamCommandError('视角超出范围。')
    return data


class ProductStream:
    """Keep USD and RTX on the Kit thread. Readers share only a completed JPEG."""

    def __init__(self, factory=None):
        self._factory = factory
        self._view = self._session = None
        self._frame = (None, None, 0, None, None)
        self._last_request = self._last_frame = 0.

    def _expired(self, now):
        return not active(self._session) or now - self._last_request >= IDLE

    def frame_for(self, token, view, after=-1):
        owner, current, serial, jpeg, previous = self._frame
        if view and (token, view) == (owner, current) and active(self._session):
            # Cover a one-frame scheduling slip. New or slow clients go
            # straight to the latest image, without accumulating latency.
            if after > 0 and serial == after + 2 and previous is not None:
                return serial - 1, previous
            return serial, jpeg
        return None, None

    def command(self, token, session, payload):
        if not token or not active(session):
            raise StreamCommandError('登录已过期。', 401)
        validate(payload)
        if self._view and self._expired(time.monotonic()):
            self.close()
        owner, current = self._frame[:2]
        if self._view and token != owner:
            raise StreamCommandError('另一会话正在浏览 RTG，请稍后再试。', 409)
        view_id = payload.get('view')
        if view_id and current != view_id:
            raise StreamCommandError('当前视口已释放，请重新连接。', 410)
        if payload.get('release'):
            self.close()
            return {'released': True}
        try:
            if self._view is None:
                factory = self._factory
                if factory is None:
                    from rtg_product_view import ProductView
                    factory = ProductView
                self._view = factory()
                self._last_frame = time.monotonic()
            if not view_id:
                # Refreshing a tab must invalidate the previous tab's input and image URL.
                self._frame = (token, secrets.token_urlsafe(12), 0, None, None)
            view = self._view
            view.select(payload)
            self._session, self._last_request = session, time.monotonic()
            result = dict(view=self._frame[1], ready=bool(self._frame[3]), settled=view.settled,
                          pins=view.pins if view.settled else {}, **view.angles)
            result['stream'] = view.stats()
            if not view_id:
                result.update(regions=REGIONS, devices=DEVICES, admin=session['role'] == 'admin')
            return result
        except Exception as error:
            LOGGER.exception('Opening the product viewport failed')
            self.close()
            raise StreamCommandError('无法打开 RTG 模型，请检查本地 USD 资产和 RTX 渲染器。', 503) from error

    def tick(self):
        if self._view is None:
            return
        now = time.monotonic()
        if self._expired(now):
            self.close()
            return
        try:
            view = self._view
            view.tick()
            if view.error:
                raise RuntimeError(view.error)
            jpeg = view.jpeg_frame
            if jpeg:
                self._last_frame = now
                owner, tab, serial, last, _ = self._frame
                if view.frames != serial:
                    previous = last if serial + 1 == view.frames else None
                    self._frame = (owner, tab, view.frames, jpeg, previous)
            elif now - self._last_frame > STARTUP_SECONDS:
                raise RuntimeError('No product frames')
        except Exception:
            LOGGER.exception('The product viewport stopped')
            self.close()

    def close(self):
        view = self._view
        self._view = self._session = None
        self._frame = (None, None, 0, None, None)
        if view:
            try:
                view.close()
            except Exception:
                LOGGER.exception('Could not close the product viewport')


def install_routes(app, gateway, execute, assets):
    from webrtc_auth import PRODUCT_API, PRODUCT_PATH

    async def page(request):
        if not active(request.scope.get('smartport_session')):
            return JSONResponse({}, 403)
        return FileResponse(assets / 'product.html', media_type='text/html', headers=NO_CACHE)

    async def view(request):
        session = request.scope.get('smartport_session')
        if not active(session):
            return JSONResponse({}, 403)
        try:
            payload = await read_command(request, validate)
        except StreamCommandError as error:
            return JSONResponse({'detail': str(error)}, error.status, headers=NO_CACHE)
        result = await execute('product_view', dict(token=request.scope['smartport_session_token'],
                                                    session=session, payload=payload), timeout=40)
        if 'error' in result:
            return JSONResponse({'detail': result['error']}, result['statusCode'], headers=NO_CACHE)
        return JSONResponse(result, headers=NO_CACHE)

    async def stream(request):
        session = request.scope.get('smartport_session')
        if not active(session):
            return JSONResponse({}, 403)
        token, view_id = request.scope['smartport_session_token'], request.query_params.get('view')
        if gateway.frame_for(token, view_id)[0] is None:
            return JSONResponse({}, 410, headers=NO_CACHE)

        async def frames():
            import omni.kit.app
            kit = omni.kit.app.get_app()
            last = -1
            while active(session):
                revision, jpeg = gateway.frame_for(token, view_id, last)
                if revision is None:
                    return
                if jpeg and last != revision:
                    header = f'--product\r\nContent-Type: image/jpeg\r\nContent-Length: {len(jpeg)}\r\n\r\n'
                    yield header.encode() + jpeg + b'\r\n'
                    last = revision
                    continue
                await kit.next_update_async()
        return StreamingResponse(frames(), media_type='multipart/x-mixed-replace; boundary=product',
                                 headers={**NO_CACHE, 'X-Accel-Buffering': 'no'})

    app.router.routes[:0] = [
        Route(PRODUCT_PATH, page, methods=['GET', 'HEAD']),
        Route(PRODUCT_API + '/view', view, methods=['POST']),
        Route(PRODUCT_API + '/stream', stream, methods=['GET']),
    ]
