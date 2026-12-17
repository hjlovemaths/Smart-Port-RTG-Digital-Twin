"""Retire private RTX views on Kit updates, including outside the HTTP service."""

import logging
import time


LOGGER = logging.getLogger(__name__)
TIMEOUT = 10.
_pending = {}
_reported = set()
_update = _shutdown = None


def cleanup_pending():
    """A new scene should wait until the outgoing render products have gone."""
    return bool(_pending)


def cleanup_stalled():
    return any(time.monotonic() - started >= TIMEOUT for started in _pending.values())


def _advance(_event=None, *, shutdown=False):
    global _update, _shutdown
    for view, started in tuple(_pending.items()):
        try:
            if view._retire_step(shutdown=shutdown):
                del _pending[view]
                _reported.discard(view)
            elif view not in _reported and time.monotonic() - started >= TIMEOUT:
                _reported.add(view)
                LOGGER.error('Still waiting to release %s (attaching=%s, readbacks=%d, peers=%d)',
                             view._texture_name, view._attaching, len(view._readbacks), len(view._children))
        except Exception:
            # Keep the resource alive. Never destroy a possibly in-use
            # context just because an update failed or a timer expired.
            if view not in _reported:
                _reported.add(view)
                LOGGER.exception('Could not release %s', view._texture_name)
    if not _pending:
        _update = _shutdown = None


def _on_shutdown(_event=None):
    # A standalone Kit script may call post_quit immediately after close().
    # No further updates are guaranteed. Only use a blocking fence at exit.
    if any(view._readbacks for view in _pending):
        from omni.kit.renderer_capture import acquire_renderer_capture_interface
        acquire_renderer_capture_interface().wait_async_capture()
    _advance(shutdown=True)


def retire_view(view):
    global _update, _shutdown
    _pending[view] = time.monotonic()
    if _update is not None:
        return
    try:
        import omni.kit.app
        from carb.eventdispatcher import get_eventdispatcher
    except ImportError:
        # Offline USD tests have no renderer or app loop.
        _advance(shutdown=True)
        return
    app = omni.kit.app.get_app()
    if not app.is_running():
        _on_shutdown()
        return
    _shutdown = get_eventdispatcher().observe_event(
        event_name=omni.kit.app.GLOBAL_EVENT_PRE_SHUTDOWN,
        observer_name='Sim2Real viewport shutdown', on_event=_on_shutdown)
    _update = app.get_update_event_stream().create_subscription_to_pop(
        _advance, name='Sim2Real viewport cleanup')
