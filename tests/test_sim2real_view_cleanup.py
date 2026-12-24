"""Exercise real USD stage ownership and delayed RTX callbacks without starting Kit."""

from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))

import sim2real_view_cleanup as cleanup


@pytest.fixture
def kit(monkeypatch):
    pytest.importorskip('pxr')
    from pxr import Usd, UsdGeom, UsdUtils
    from sim2real_stream_view import Sim2RealStreamView

    stage = Usd.Stage.CreateInMemory()
    stage.DefinePrim('/World/PortMapData')
    callbacks = []
    capture = Mock()
    capture.capture_next_frame_rp_resource_callback.side_effect = lambda cb, resource: callbacks.append(cb)
    texture = Mock()
    texture.get_aov_info.return_value = [{'texture': {'rp_resource': object()}}]
    hydra = Mock()
    hydra.create_hydra_texture.side_effect = lambda *a, **kw: Mock(
        get_aov_info=texture.get_aov_info, updates_enabled=True)
    context = Mock()
    context.get_stage.return_value = stage
    context.get_attached_hydra_engine_names.return_value = ['rtx']
    context.can_close_stage.return_value = True

    def close_stage():
        context.get_stage.return_value = None
        return True

    context.close_stage.side_effect = close_stage
    usd = Mock()
    usd.create_context.return_value = usd.get_context.return_value = context
    usd.create_hydra_engine.return_value = 12
    usd.destroy_context.return_value = True
    app = Mock()
    app.is_running.return_value = True
    events = Mock()
    timeline = Mock()
    modules = {
        'omni.kit.app': SimpleNamespace(get_app=lambda: app, GLOBAL_EVENT_PRE_SHUTDOWN='shutdown'),
        'omni.kit.hydra_texture': hydra,
        'omni.kit.renderer_capture': SimpleNamespace(acquire_renderer_capture_interface=lambda: capture),
        'omni.usd': usd, 'omni.timeline': timeline,
        'carb.eventdispatcher': SimpleNamespace(get_eventdispatcher=lambda: events),
    }
    modules['omni.kit'] = SimpleNamespace(app=modules['omni.kit.app'])
    modules['omni'] = SimpleNamespace(usd=usd, timeline=timeline, kit=modules['omni.kit'])
    modules['carb'] = SimpleNamespace(eventdispatcher=modules['carb.eventdispatcher'])
    for key, value in modules.items():
        monkeypatch.setitem(sys.modules, key, value)
    monkeypatch.setattr(cleanup, '_pending', {})
    monkeypatch.setattr(cleanup, '_reported', set())
    monkeypatch.setattr(cleanup, '_update', None)
    monkeypatch.setattr(cleanup, '_shutdown', None)

    class View(Sim2RealStreamView):
        def _open_scene(self):
            self.stage = stage
            self._lens = UsdGeom.Camera.Define(stage, '/World/' + self._texture_name)

    def update(count=1):
        tick = app.get_update_event_stream().create_subscription_to_pop.call_args.args[0]
        for _ in range(count):
            if cleanup.cleanup_pending():
                tick(None)

    def attached():
        context.attach_stage_with_callback.call_args.args[1](True, '')

    return SimpleNamespace(view=View, context=context, usd=usd, stage=stage, hydra=hydra,
                           cache=UsdUtils.StageCache.Get(), callbacks=callbacks, update=update,
                           attached=attached, events=events, capture=capture, timeline=timeline)


def test_dedicated_yard_creates_and_retires_private_stage(kit):
    from sim2real_yard_view import YardView

    kit.stage.GetRootLayer().customLayerData = {'sim2realOnly': True}
    view = YardView(kit.stage)
    kit.attached()
    cache_id = view._cache_id
    try:
        assert view._owns_context and view.stage != kit.stage
        assert view.stage.GetEditTarget().GetLayer() == view.stage.GetSessionLayer()
        assert not kit.stage.GetPrimAtPath(view._lens.GetPath())
        assert view.sample('RTG_220', 'front')['scan']['id'] == 'RTG_220'
    finally:
        view.close()
        kit.update(10)
    assert not cleanup.cleanup_pending() and not kit.cache.Find(cache_id)
    assert view._source is view.stage is None
    kit.usd.destroy_context.assert_called_once_with(view._context_name)


def test_close_holds_shared_context_until_discarded_native_readbacks_return(kit):
    owner = kit.view()
    peer = kit.view(shared_view=owner)
    cache_id = owner._cache_id
    owner.tick()
    peer.tick()
    kit.hydra.create_hydra_texture.assert_not_called()
    kit.attached()
    owner.tick()
    peer.tick()
    assert len(kit.callbacks) == 2
    peer._captures.clear()  # AMLS can discard its old publication queue on a camera switch.
    peer._next_frame = 0
    peer.tick()
    assert len(kit.callbacks) == 2  # A discarded frame still counts against the native readback limit.
    owner.close()
    owner.close()
    assert cleanup.cleanup_pending() and owner.closed and peer.closed
    kit.callbacks[0](None, 0, 0, 0, None)
    kit.update(10)
    assert peer._texture is not None and kit.cache.Find(cache_id) == kit.stage
    kit.context.close_stage.assert_not_called()
    kit.capture.wait_async_capture.assert_not_called()
    kit.callbacks[1](None, 0, 0, 0, None)
    kit.update()
    assert peer._texture is not None and not peer._texture.updates_enabled
    kit.update(10)
    assert not cleanup.cleanup_pending() and not owner.error and not peer.error
    assert owner._texture is peer._texture is None
    assert not kit.cache.Find(cache_id)
    kit.context.close_stage.assert_called_once()
    kit.usd.destroy_context.assert_called_once_with(owner._context_name)
    kit.timeline.destroy_timeline.assert_called_once_with(owner._context_name)


def test_inactive_lens_waits_for_last_native_frame_before_pausing(kit):
    owner = kit.view()
    peer = kit.view(shared_view=owner)
    kit.attached()
    owner._capture_due = lambda now: False
    owner.tick()
    peer.tick()
    peer.set_active(False)
    owner.tick()
    assert peer._texture.updates_enabled and not peer._captures
    kit.callbacks[0](None, 0, 0, 0, None)
    owner.tick()
    assert not peer._texture.updates_enabled and not peer.error
    peer.set_active(True)
    assert peer._texture.updates_enabled
    owner.close()
    kit.update(10)
    assert not cleanup.cleanup_pending()


def test_pending_attach_and_busy_stage_delay_teardown_without_forcing_release(kit, monkeypatch):
    view = kit.view()
    view.close()
    now = cleanup._pending[view] + cleanup.TIMEOUT + 1
    monkeypatch.setattr(cleanup, 'time', SimpleNamespace(monotonic=lambda: now))
    kit.update(2)
    assert cleanup.cleanup_stalled()
    kit.context.close_stage.assert_not_called()
    kit.attached()
    kit.context.can_close_stage.return_value = False
    kit.update()
    kit.context.close_stage.assert_not_called()
    kit.context.can_close_stage.return_value = True
    close = kit.context.close_stage.side_effect
    kit.context.close_stage.side_effect = lambda: False
    kit.update()
    kit.usd.destroy_context.assert_not_called()
    kit.context.close_stage.side_effect = close
    kit.update(4)
    assert not cleanup.cleanup_pending() and not cleanup.cleanup_stalled()
    kit.usd.destroy_context.assert_called_once()


def test_live_port_keeps_its_context_and_camera_until_texture_is_retired(kit):
    from sim2real_yard_view import YardView

    view = YardView(kit.stage)
    path = view._lens.GetPath()
    view._capture_due = lambda now: True
    view.tick()
    view.close()
    kit.update(5)
    assert kit.stage.GetPrimAtPath(path)
    kit.callbacks[0](None, 0, 0, 0, None)
    kit.update(5)
    assert not kit.stage.GetPrimAtPath(path) and not cleanup.cleanup_pending()
    kit.context.close_stage.assert_not_called()
    kit.usd.destroy_context.assert_not_called()


def test_standalone_exit_fences_readbacks_before_releasing_the_stage(kit):
    view = kit.view()
    kit.attached()
    view.tick()
    view.close()
    kit.capture.wait_async_capture.side_effect = lambda: kit.callbacks[0](None, 0, 0, 0, None)
    kit.events.observe_event.call_args.kwargs['on_event'](None)
    kit.capture.wait_async_capture.assert_called_once()
    assert not cleanup.cleanup_pending()
    kit.usd.destroy_context.assert_called_once()


def test_rejected_capture_submission_does_not_leave_a_phantom_readback(kit):
    view = kit.view()
    kit.attached()
    kit.capture.capture_next_frame_rp_resource_callback.side_effect = RuntimeError('rejected')
    view.tick()
    assert view.error == 'rejected'
    view.close()
    kit.update(5)
    kit.usd.destroy_context.assert_called_once()
    assert cleanup.cleanup_pending()
    kit.update(3)
    kit.usd.destroy_context.assert_called_once()
    assert not cleanup.cleanup_pending()
