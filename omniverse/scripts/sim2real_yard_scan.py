"""One private, read-only RTX product for the live Waisi yard."""

import logging
import re
import secrets
import time

from sim2real_stream_gateway import StreamCommandError, _session_active, STARTUP_SECONDS, check_new_view


LOGGER = logging.getLogger(__name__)
LEASE_SECONDS = 6
IDLE_SECONDS = 20


class YardStream:
    """Only Kit commands/ticks touch USD. The HTTP stream reads an immutable publication."""

    def __init__(self, view_factory=None, get_stage=None):
        self._factory = view_factory
        self._get_stage = get_stage
        self._view = self._stage = self._session = self._key = None
        self._opened_at = self._last = self._started = 0.
        self._published = (None, None, 0, None)
        self._error = ''

    @staticmethod
    def validate(data):
        if (isinstance(data, dict) and {'device', 'camera'} <= data.keys() <= {'device', 'camera', 'task', 'slot'}
                and isinstance(data['device'], str) and len(data['device']) <= 64):
            task = data.get('task', 'scan')
            if task == 'corners' and data['device'] and data['camera'] == 'follow':
                if 'slot' not in data or (isinstance(data['slot'], str)
                                          and re.fullmatch(r'[1-9][0-9]{0,2}/[1-9][0-9]?', data['slot'])):
                    return data
            elif 'slot' not in data and not data['device'] and task == 'scan' and data['camera'] == 'overview':
                return data
            elif ('slot' not in data and data['device'] and
                  ((task in ('scan', 'height') and data['camera'] in ('follow', 'front', 'rear'))
                   or (task == 'challenge' and data['camera'] == 'follow'))):
                return data
        raise StreamCommandError('请选择有效的 RTG 和堆场视角。')

    def matches(self, token, view_id):
        return bool(view_id) and self._published[:2] == (token, view_id)

    def release_for(self, token):
        if self._view is not None and self._published[0] in (None, token):
            self.close()

    def frame_for(self, token, view_id):
        owner, current, revision, frame = self._published
        if not view_id or (owner, current) != (token, view_id):
            return None, None
        return revision, frame

    def _source(self):
        if self._get_stage:
            return self._get_stage()
        import omni.usd
        return omni.usd.get_context().get_stage()

    def command(self, token, session, payload):
        if not _session_active(session):
            raise StreamCommandError('登录已过期。', 401)
        self.validate(payload)
        now = time.monotonic()
        if (self._session and _session_active(self._session) and now - self._last < LEASE_SECONDS
                and self._published[0] != token):
            raise StreamCommandError('另一会话正在使用堆场视口，请稍后重试。', 409)
        if self._error:
            error, self._error = self._error, ''
            raise StreamCommandError(error, 503)
        source = self._source()
        if source != self._stage:
            self.close()
        if not source:
            raise StreamCommandError('请先在 Omniverse 打开外四码头堆场场景。', 503)
        device, camera = payload['device'], payload['camera']
        task = payload.get('task', 'scan')
        if self._view is None:
            check_new_view()
        try:
            if self._view is None:
                factory = self._factory
                if factory is None:
                    from sim2real_yard_view import YardView
                    factory = YardView
                self._view = factory(source)
                self._opened_at = time.monotonic()
                self._stage = source
            result = self._view.sample(device, camera, task, payload.get('slot'))
            key = token, device, camera, task, result.get('cornerFocus'), result.get('scan', {}).get('area')
        except ValueError as error:
            # An RTG can leave its yard or disappear between two live samples.
            # Stop the former stream before publishing the missing-data state.
            self.close()
            raise StreamCommandError(str(error), 409) from error
        except Exception as error:
            LOGGER.exception('Sampling the Sim2Real yard failed')
            self.close()
            raise StreamCommandError('无法读取堆场，请检查外四场景和 RTX 视口。', 503) from error
        if key != self._key:
            self._key = key
            self._started = now
            self._published = (token, secrets.token_urlsafe(12), 0, None)
        self._last, self._session = time.monotonic(), session
        _, view_id, _, jpeg = self._published
        return dict(result, viewId=view_id, streamReady=bool(jpeg), timestamp=time.time())

    def tick(self):
        if self._view is None:
            return
        now = time.monotonic()
        try:
            if (not self._session or not _session_active(self._session)
                    or now - self._last >= IDLE_SECONDS or self._stage != self._source()):
                self.close()
                return
            if now - self._last >= LEASE_SECONDS:
                self._published = (None, None, 0, None)
                self._key = None
                return
            self._view.tick()
            if self._view.error:
                raise RuntimeError(self._view.error)
            frame = self._view.jpeg_frame
            if frame is not None:
                self._started = now
            elif now - self._started > STARTUP_SECONDS:
                raise RuntimeError('No yard frames')
            self._published = (*self._published[:2], self._view.frames, frame)
        except Exception:
            LOGGER.exception('The Sim2Real yard viewport stopped')
            self.close()
            self._error = '堆场视口暂不可用，正在尝试重连。'

    def close(self):
        view = self._view
        self._view = self._stage = self._session = self._key = None
        self._published = (None, None, 0, None)
        if view:
            try:
                view.close()
            except Exception:
                LOGGER.exception('Could not close the yard viewport')
