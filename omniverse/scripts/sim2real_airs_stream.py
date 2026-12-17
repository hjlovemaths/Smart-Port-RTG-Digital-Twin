"""Session-owned AIRS video and frame-indexed recognition on a private Kit stage."""

import logging
import secrets
import time

from sim2real_stream_gateway import STARTUP_SECONDS, StreamCommandError, _session_active, check_new_view


LOGGER = logging.getLogger(__name__)
LEASE_SECONDS = 6
SAMPLES = {
    20: ('dry', 'reefer', 'dangerous', 'tank', 'open_top', 'flat_rack'),
    40: ('dry', 'reefer', 'dangerous', 'open_top', 'flat_rack'),
    45: ('dry',),
}


class AirsStream:
    """Only command/tick/close touch Kit. MJPEG readers only see the latest immutable frame."""

    view_label = '视觉识别视口'

    def __init__(self, view_factory=None):
        self._factory = view_factory
        self._view = self._session = self._selection = None
        self._published = (None, None, 0, None)
        self._opened_at = self._last_poll = self._last_image = 0.
        self._error = ''

    @staticmethod
    def validate(data):
        if isinstance(data, dict) and data.get('task') == 'door':
            if (data.keys() - {'cycle'} == {'task', 'camera', 'feet', 'sample', 'direction', 'angle'}
                    and type(data.get('cycle', True)) is bool
                    and data['camera'] in ('C4', 'C5', 'C6', 'C7')
                    and type(data['feet']) is int and data['feet'] in SAMPLES
                    and data['sample'] == 'dry' and data['direction'] in ('left', 'right')
                    and type(data['angle']) is int and 0 <= data['angle'] <= 60):
                return data
            raise StreamCommandError('请选择 C4 至 C7、普通箱、箱门方向和 0 至 60 度的整数开度。')
        if isinstance(data, dict) and data.keys() in (
            {'task', 'camera', 'feet'}, {'task', 'camera', 'feet', 'sample'}
        ):
            task, camera, feet = data['task'], data['camera'], data['feet']
            if type(feet) is int and data.get('sample', 'dry') in SAMPLES.get(feet, ()):
                if (task == 'truck' and camera in ('C8', 'C9', 'C22')
                        or task == 'number' and camera in ('C22', 'C12' if feet == 20 else 'C13')
                        or task == 'type' and camera in ('C11', 'C12', 'C13')):
                    return data
        raise StreamCommandError('请选择有效的识别功能、相机、箱长和仿真样本。')

    def matches(self, token, view_id):
        return bool(view_id) and self._published[:2] == (token, view_id)

    def release_for(self, token):
        if self._published[0] == token:
            self.close()

    def frame_for(self, token, view_id):
        owner, current, revision, jpeg = self._published
        if not view_id or (owner, current) != (token, view_id):
            return None, None
        return revision, jpeg

    def _expired(self, now):
        return not _session_active(self._session) or now - self._last_poll >= LEASE_SECONDS

    @staticmethod
    def _selection_for(payload):
        selection = payload['task'], payload['camera'], payload['feet'], payload.get('sample', 'dry')
        if payload['task'] == 'door':
            selection += (payload['direction'], payload['angle'])
            if not payload.get('cycle', True):
                selection += (False,)
        return selection

    def _video_revision(self):
        return self._view.frames

    def _video_size(self):
        return self._view.resolution

    def _result_for(self, revision, jpeg):
        result = self._view.recognition if jpeg else None
        if result and self._before_switch < result['frame'] <= revision:
            return result
        return None

    def command(self, token, session, payload):
        if not _session_active(session):
            raise StreamCommandError('登录已过期。', 401)
        self.validate(payload)
        if self._view and self._expired(time.monotonic()):
            self.close()
        if self._view and self._published[0] != token:
            raise StreamCommandError(f'另一会话正在使用{self.view_label}，请稍后重试。', 409)
        if self._error:
            error, self._error = self._error, ''
            raise StreamCommandError(error, 503)

        selection = self._selection_for(payload)
        if selection != self._selection:
            if self._view is None:
                check_new_view()
            # Retire all readers before changing cameras or replacing an asset.
            self._published = (token, secrets.token_urlsafe(12), 0, None)
            try:
                if self._view is None:
                    factory = self._factory
                    if factory is None:
                        from sim2real_airs_view import AirsView
                        factory = AirsView
                    self._view = factory()
                    self._opened_at = time.monotonic()
                self._view.select(*selection)
                self._selection = selection
                self._before_switch = self._video_revision()
                self._last_image = time.monotonic()
            except Exception as error:
                LOGGER.exception('Opening the recognition viewport failed')
                self.close()
                raise StreamCommandError(f'无法打开{self.view_label}，请检查仿真场景和 RTX 渲染器。', 503) from error

        self._last_poll, self._session = time.monotonic(), session
        _, view_id, revision, jpeg = self._published
        width, height = self._video_size()
        result = self._result_for(revision, jpeg)
        return dict(viewId=view_id, streamReady=bool(jpeg), frame=revision, width=width, height=height,
                    fps=self._view.stats()['capture_fps'] if jpeg else 0, recognition=result)

    def tick(self):
        if self._view is None:
            return
        now = time.monotonic()
        if self._expired(now):
            self.close()
            return
        try:
            self._view.tick()
            if self._view.error:
                raise RuntimeError(self._view.error)
            revision = self._video_revision()
            jpeg = self._view.jpeg_frame if revision > self._before_switch else None
            if jpeg:
                self._last_image = now
            elif now - self._last_image > STARTUP_SECONDS:
                raise RuntimeError('No recognition frames')
            self._published = (*self._published[:2], revision if jpeg else 0, jpeg)
        except Exception:
            LOGGER.exception('The recognition viewport stopped')
            self.close()
            self._error = f'{self.view_label}暂不可用，正在尝试重连。'

    def close(self):
        view = self._view
        self._view = self._session = self._selection = None
        self._published = (None, None, 0, None)
        if view is not None:
            try:
                view.close()
            except Exception:
                LOGGER.exception('Could not close the recognition viewport')
