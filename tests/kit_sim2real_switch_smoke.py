"""Headless RTX Kit --exec test. Set SMARTPORT_SWITCH_WAISI=1 to also render the port."""

import asyncio
from io import BytesIO
import os
from pathlib import Path
import sys
import time
import traceback

import omni.kit.app
import omni.usd
from PIL import Image
from pxr import UsdUtils


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'omniverse/scripts'))

from sim2real_render_guard import MIN_COMMIT_BYTES, PRESSURE_MESSAGE, available_commit  # noqa: E402
from sim2real_stream_gateway import Sim2RealStream, StreamCommandError, check_new_view  # noqa: E402
from sim2real_stream_view import Sim2RealStreamView  # noqa: E402
from sim2real_view_cleanup import cleanup_pending  # noqa: E402


TOKEN = 'switch-smoke'
PORT_SCENE = ROOT / 'omniverse/scenes/waisi.usda'
CASES = [
    ('grab', {'action': 'open'}),
    ('amls', dict(task='landing', area='yard', operation='pick', feet=40, tier=2,
                  sample='normal', attempts=3, run=1, camera='quad')),
    ('cpgs', dict(lane=2, truck='Y100', slot='40', mode='auto', run=1, camera='overhead')),
    ('grab', {'action': 'open'}),
    ('amls', dict(task='auto', area='yard', operation='pick', feet=40, tier=2,
                  sample='normal', attempts=3, run=2, camera='C3')),
    ('cpgs', dict(lane=2, truck='Y100', slot='40', mode='auto', run=2, camera='driver')),
]


class PortOverview(Sim2RealStreamView):
    """Keep the production overview camera and RTX profile, without WebRTC or HTTP."""

    def _open_scene(self):
        from pxr import UsdGeom

        self.stage = omni.usd.get_context().get_stage()
        self._texture_name = 'omni_kit_widget_viewport_ViewportTexture_0'
        self._lens = UsdGeom.Camera.Get(self.stage, '/World/Port_Overview')
        assert self._lens
        self.quality = None

    def _capture_due(self, now):
        from rtg_viewport_only_livestream import apply_balanced_render_profile, read_stream_render_quality

        if not self.quality:
            path = self._texture.get_render_product_path()
            if not path or not self.stage.GetPrimAtPath(path):
                return False
            if not apply_balanced_render_profile(self.stage, path, dlss_mode='quality'):
                raise RuntimeError('RTX Quality settings unavailable')
            self.quality = read_stream_render_quality(self.stage, path)
            assert self.quality['resolution'] == [1920, 1080]
            assert self.quality['settings']['omni:rtx:post:dlss:execMode'] == 'quality'
            print('SWITCH_PORT_QUALITY', self.quality, flush=True)
            return False
        # Leave the primary render product updating without a live JPEG readback
        # while starting another engine.
        return self.frames < self._capture_until and super()._capture_due(now)

    async def check_picture(self, app):
        start = time.monotonic()
        before = self.frames
        self._capture_until = before + 3
        while time.monotonic() - start < 100:
            await app.next_update_async()
            self.tick()
            if self.error:
                raise RuntimeError(self.error)
            if self.frames >= before + 3 and self.jpeg_frame:
                with Image.open(BytesIO(self.jpeg_frame)) as image:
                    assert image.size == self.resolution
                    image.draft('L', (128, 72))
                    low, high = image.convert('L').getextrema()
                    if high - low > 8:
                        print('SWITCH_PORT_VIDEO', self.resolution, self.frames, flush=True)
                        return
                    self._capture_until = self.frames + 1
        raise TimeoutError('Port picture')

    async def warmup(self, app):
        await self.check_picture(app)
        started = time.monotonic()
        updates = 0
        while time.monotonic() - started < 30.:
            await app.next_update_async()
            updates += 1
        await self.check_picture(app)
        print('SWITCH_PORT_WARM', updates, round(time.monotonic() - started, 3), flush=True)

    async def recover(self, app, gateway):
        # Measure recovery while the main scene remains loaded.
        await self.check_picture(app)
        started = time.monotonic()
        for seconds in range(5, 46, 5):
            while time.monotonic() - started < seconds:
                await app.next_update_async()
                gateway.tick()
            await self.check_picture(app)
            remaining = available_commit()
            if remaining is not None:
                print('SWITCH_RECOVERY_MIB', seconds, remaining >> 20, flush=True)
                if remaining >= MIN_COMMIT_BYTES:
                    break
        print('SWITCH_PORT_RECOVERED', flush=True)


async def open_port(context):
    from pxr import Sdf, UsdGeom

    # Kit can author default stage metadata during adoption. Make the root
    # anonymous so the actual project layer never becomes an editing target.
    source = Sdf.Layer.FindOrOpen(PORT_SCENE.as_posix())
    assert source and not source.dirty
    await context.new_stage_async()
    stage = context.get_stage()
    root = stage.GetRootLayer()
    assert root.anonymous
    stage.SetEditTarget(root)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1.)
    root.defaultPrim = source.defaultPrim
    root.customLayerData = source.customLayerData
    root.subLayerPaths = [source.identifier]
    stage.SetEditTarget(stage.GetSessionLayer())
    if 'rtx' not in context.get_attached_hydra_engine_names():
        omni.usd.create_hydra_engine('rtx', context)
    return source


async def switch(app, gateway, session, generation, name):
    started = time.monotonic()
    payload = dict(module=name, generation=generation)
    while time.monotonic() - started < 20:
        result = gateway.select_module(TOKEN, session, payload)
        if result is not None and result['ready']:
            assert not cleanup_pending(), 'opened new module before GPU cleanup'
            assert not any(s._view for s in (gateway, gateway.cpgs, gateway.amls))
            print('SWITCH_READY', generation, name, round(time.monotonic() - started, 3), flush=True)
            return
        await app.next_update_async()
        gateway.tick()
    raise TimeoutError(('switch', generation, name))


async def render(app, gateway, session, generation, name, payload):
    stream = gateway if name == 'grab' else getattr(gateway, name)
    action = 'sim2real_stream_command' if name == 'grab' else f'sim2real_{name}'
    started = time.monotonic()
    gateway.dispatch(action, TOKEN, session, payload, generation)
    seen = set()
    while time.monotonic() - started < 75:
        await app.next_update_async()
        gateway.tick()
        if stream._view is None:
            reason = stream.state_for(TOKEN)['message'] if name == 'grab' else stream._error
            if reason == PRESSURE_MESSAGE:
                print('SWITCH_PROTECTED', name, 'during render', flush=True)
                return None
            raise AssertionError(('stream closed', name, reason))
        if name == 'grab':
            stream.state_for(TOKEN)
            revision, jpeg = stream.frame_for(TOKEN, renew=False)
            size = stream._view.resolution
        else:
            state = gateway.dispatch(action, TOKEN, session, payload, generation)
            revision, jpeg = stream.frame_for(TOKEN, state['viewId'])
            size = state['width'], state['height']
        if not jpeg or revision in seen:
            continue
        with Image.open(BytesIO(jpeg)) as image:
            assert image.size == size
            image.draft('L', (128, 72))
            low, high = image.convert('L').getextrema()
            assert high - low > 8, ('blank frame', name, revision)
        seen.add(revision)
        if len(seen) == 5:
            # Immediately switch while subsequent readbacks are still possible.
            owner = stream._view._sensor if name == 'amls' else stream._view
            assert owner._cache_id and UsdUtils.StageCache.Get().Find(owner._cache_id)
            print('SWITCH_VIDEO', name, payload.get('camera', 'overview'), size,
                  len(seen), 'frames', round(time.monotonic() - started, 3), 's',
                  'engine', owner._engine, flush=True)
            return owner._cache_id
    raise TimeoutError(('video', name, len(seen)))


async def run():
    app = omni.kit.app.get_app()
    gateway = port = None
    passed = False
    try:
        context = omni.usd.get_context()
        if os.environ.get('SMARTPORT_SWITCH_WAISI') == '1':
            assert not context.get_stage(), 'Use an empty standalone Kit'
            before = PORT_SCENE.read_bytes(), PORT_SCENE.stat().st_mtime_ns
            source = await open_port(context)
            port = PortOverview((1920, 1080), 60, use_port_context=True)
            await port.warmup(app)
        elif not context.get_stage():
            await context.new_stage_async()
        original = context.get_stage()
        session = dict(role='sim2real', expires=time.time() + 900)
        gateway = Sim2RealStream()
        previous = None
        protected = False
        # Select one more module without opening it to verify final retirement.
        for generation, (name, payload) in enumerate([*CASES, ('grab', None)], 1):
            await switch(app, gateway, session, generation, name)
            if previous is not None:
                assert not UsdUtils.StageCache.Get().Find(previous), 'old stage still cached'
            assert context.get_stage() == original
            if payload:
                if port:
                    headroom = available_commit()
                    if headroom is not None:
                        print('SWITCH_COMMIT_MIB', headroom >> 20, flush=True)
                        if headroom < MIN_COMMIT_BYTES:
                            # Exercise the real admission check without constructing
                            # a view even if another process frees memory meanwhile.
                            try:
                                check_new_view()
                            except StreamCommandError as error:
                                assert error.status == 503
                                print('SWITCH_PROTECTED', name, headroom >> 20, 'MiB', flush=True)
                                await port.recover(app, gateway)
                                if (available_commit() or 0) < MIN_COMMIT_BYTES:
                                    protected = True
                                    break
                                print('SWITCH_RETRY', name, flush=True)
                            else:
                                raise MemoryError('Insufficient commit for additional viewport')
                previous = await render(app, gateway, session, generation, name, payload)
                if previous is None:
                    assert port, 'unexpected resource pressure in isolated test'
                    protected = True
                    await switch(app, gateway, session, generation + 1, 'grab')
                    await port.recover(app, gateway)
                    break
        if port:
            await port.check_picture(app)
            assert (PORT_SCENE.read_bytes(), PORT_SCENE.stat().st_mtime_ns) == before
            assert not source.dirty
            print('SWITCH_PORT_FILE_UNCHANGED', flush=True)
        if not protected:
            print('SWITCH_OK', len(CASES), 'stages retired', flush=True)
        passed = True
    except Exception:
        traceback.print_exc()
    finally:
        if gateway:
            gateway.close()
        if port:
            port.close()
        if gateway or port:
            deadline = time.monotonic() + 12
            while cleanup_pending() and time.monotonic() < deadline:
                await app.next_update_async()
        app.post_quit(0 if passed and not cleanup_pending() else 1)


asyncio.ensure_future(run())
