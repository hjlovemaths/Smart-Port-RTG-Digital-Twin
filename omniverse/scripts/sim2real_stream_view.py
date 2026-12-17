"""Render the Sim2Real USD in a private Kit context for the authenticated viewer."""

from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
import ctypes
from dataclasses import dataclass
from functools import partial
from io import BytesIO
import logging
import time
from uuid import uuid4

from pxr import Sdf, Usd, UsdGeom, UsdUtils

from role_viewport import next_capture_deadline
from sim2real_stage_motion import ROOT, SCENE
from sim2real_view_cleanup import retire_view


CAMERAS = {
    'overview': f'{ROOT}/Cameras/Overview',
    'sway': f'{ROOT}/Cameras/Sway',
}
DEFAULT_RESOLUTION = (1600, 1000)
DEFAULT_FPS = 24
FRAME_LIFETIME = 2.5
IDLE_DRAWS = 30
LOGGER = logging.getLogger(__name__)


def _set_idle_threshold():
    # Creating a second Hydra engine wakes the static port for another
    # 500 draws. Let RTX detect idle sooner, never suspend an active view.
    import carb.settings

    settings = carb.settings.get_settings()
    if not settings.get('/smartport/webrtc/browserAgentOnly') or settings.get('/app/window/enabled'):
        return None
    from omni.kit.viewport.utility import get_viewport_from_window_name

    viewport = get_viewport_from_window_name('Viewport')
    if not viewport or not viewport.stage or not viewport.render_product_path:
        return None
    stage = viewport.stage
    product = stage.GetPrimAtPath(viewport.render_product_path)
    if not product or not product.GetAttribute('omni:rtx:rt:ecoMode:enabled').Get():
        return None
    attr = product.GetAttribute('omni:rtx:rt:ecoMode:maxFramesWithoutChange')
    if not attr or (attr.Get() or 0) <= IDLE_DRAWS:
        return None
    session = stage.GetSessionLayer()
    original = session.GetAttributeAtPath(attr.GetPath())
    previous = original.default if original and original.HasDefaultValue() else None
    with Usd.EditContext(stage, session):
        if attr.Set(IDLE_DRAWS):
            return attr, previous
    return None


def shorten_idle_rendering():
    try:
        return _set_idle_threshold()
    except Exception:
        LOGGER.warning('Could not shorten idle viewport rendering', exc_info=True)
        return None


def restore_idle_rendering(override):
    if not override:
        return
    attr, previous = override
    try:
        if attr and attr.Get() == IDLE_DRAWS:
            stage = attr.GetPrim().GetStage()
            with Usd.EditContext(stage, stage.GetSessionLayer()):
                if previous is None:
                    attr.Clear()
                else:
                    attr.Set(previous)
    except Exception:
        LOGGER.warning('Could not restore the idle render threshold', exc_info=True)


@dataclass(eq=False)
class _Capture:
    started: float
    encoded: Future | None = None


def unpack_rgb(pixels, width, height, stride, rgba):
    from PIL import Image

    return Image.frombytes('RGB', (width, height), pixels, 'raw', 'RGBX' if rgba else 'BGRX', stride, 1)


def encode_jpeg(pixels, width, height, stride, rgba):
    started = time.perf_counter()
    rgb = unpack_rgb(pixels, width, height, stride, rgba)
    output = BytesIO()
    rgb.save(output, format='JPEG', quality=88, subsampling=2)
    return output.getvalue(), (time.perf_counter() - started) * 1000


class Sim2RealStreamView:
    """Own a native scene, RTX product, named timeline and bounded JPEG pipeline.

    Creation, scene access, camera changes, ticking and teardown are Kit-thread operations.
    Reading the last completed JPEG is safe from the HTTP thread.
    """

    _process_frame = staticmethod(encode_jpeg)
    _clock = staticmethod(time.monotonic)

    def __init__(self, resolution=DEFAULT_RESOLUTION, fps=DEFAULT_FPS, *, use_port_context=False,
                 overlap_capture=False, render_fps=None, shared_view=None):
        import omni.usd

        self.stage = self.timeline = None
        self._context = self._texture = self._engine = self._encoder = None
        self._cache_id = self._sample = None
        # Keep capture order even if GPU callbacks complete out of order.
        # Overlap at most two readbacks and one encode. Camera switches
        # must drain or retire in-flight captures before changing lenses.
        self._captures = deque()
        # A lens change can discard publication tokens while RTX still
        # owns the corresponding readback requests.
        self._readbacks = set()
        self._pause_requested = False
        self._parent = None
        self._children = set()
        self._attaching = False
        self._quiet_updates = 0
        self._post_destroy_updates = 0
        self._capture_limit = 3 if overlap_capture else 1
        self._requested_camera = self._camera = 'overview'
        self._context_name = f'sim2real_view_{uuid4().hex}'
        self._texture_name = f'{self._context_name}_rtx'
        self._owns_context = not use_port_context and shared_view is None
        self._next_frame = 0.
        self._capture_started = self._clock()
        self._capture_count = 0
        self._capture_fps = self._capture_ms = self._encode_ms = 0.
        self.closed = False
        self.error = ''
        self.frames = 0
        self.resolution = tuple(resolution)
        self.fps = fps
        self._render_fps = render_fps or fps

        try:
            self._open_scene()
            if shared_view is not None:
                # A second lens can share the same simulation clock and
                # Hydra scene, but owns its own texture and readback queue.
                if shared_view.closed or shared_view.stage != self.stage:
                    raise ValueError('共享机位必须使用同一个已打开的场景。')
                self._context = shared_view._context
                self._context_name = shared_view._context_name
                self._parent = shared_view
                shared_view._children.add(self)
            elif use_port_context:
                # The live yard already has a populated Hydra scene. Only add
                # a texture, never take ownership of its timeline or engine.
                self._context_name = ''
                self._context = omni.usd.get_context()
                if self._context.get_stage() != self.stage or 'rtx' not in self._context.get_attached_hydra_engine_names():
                    raise ValueError('港区 RTX 视口尚未就绪。')
            else:
                self._context = omni.usd.create_context(self._context_name)
                self._context.set_timeline(self._context_name)
                self.timeline = self._context.get_timeline()
                self._cache_id = UsdUtils.StageCache.Get().Insert(self.stage)
                self._attaching = True
                try:
                    if not self._context.attach_stage_with_callback(self._cache_id.ToLongInt(), self._attached):
                        raise RuntimeError('无法挂载独立的 Sim2Real RTX 场景。')
                except Exception:
                    self._attaching = False
                    raise
            self._encoder = ThreadPoolExecutor(max_workers=1, thread_name_prefix='sim2real-jpeg')
        except Exception:
            self.close()
            raise

    def _open_scene(self):
        root = Sdf.Layer.FindOrOpen(str(SCENE))
        if root is None:
            raise RuntimeError('找不到原生 RTG220 抓放箱场景。')
        session = Sdf.Layer.CreateAnonymous('sim2real_stream_session.usda')
        self.stage = Usd.Stage.Open(root, session)
        if self.stage is None:
            raise RuntimeError('无法打开原生 RTG220 抓放箱场景。')
        self.stage.SetEditTarget(session)
        # Changing camera poses keeps the render product and RTX texture alive.
        self._lens = UsdGeom.Camera.Define(self.stage, f'{ROOT}/Cameras/Stream')
        self._pose = self._lens.AddTransformOp()
        self._apply_camera()

    def _attached(self, ok, detail):
        self._attaching = False
        if not self.closed and not ok:
            self.error = detail or '无法挂载独立的 Sim2Real RTX 场景。'

    def set_time_code(self, frame):
        if not self.closed and self.timeline is not None:
            self.timeline.set_current_time(float(frame) / self.stage.GetTimeCodesPerSecond())
            self.timeline.commit()

    def _apply_camera(self):
        source = UsdGeom.Camera.Get(self.stage, CAMERAS[self._requested_camera])
        self._pose.Set(source.GetLocalTransformation())
        self._lens.CreateFocalLengthAttr().Set(source.GetFocalLengthAttr().Get())
        self._lens.CreateHorizontalApertureAttr().Set(source.GetHorizontalApertureAttr().Get())
        self._lens.CreateVerticalApertureAttr().Set(source.GetVerticalApertureAttr().Get())
        self._lens.CreateClippingRangeAttr().Set(source.GetClippingRangeAttr().Get())
        self._camera = self._requested_camera

    def set_camera(self, name):
        if name not in CAMERAS:
            raise ValueError('无效的 Sim2Real 视角。')
        if self.closed or self._requested_camera == name:
            return
        path = CAMERAS[name]
        if not UsdGeom.Camera.Get(self.stage, path):
            raise ValueError('抓放箱场景缺少该相机。')
        self._requested_camera = name

    def _capture_due(self, now):
        # Drain the old camera's readback before updating the lens.
        if self._requested_camera != self._camera:
            self._apply_camera()
            self._next_frame = now + 2 / self.fps
            return False
        return now + 1e-6 >= self._next_frame

    def set_active(self, active):
        """Pause a shared lens only after RTX returns its last native readback."""
        if not active:
            self._captures.clear()
            self._sample = None
        self._pause_requested = not active and bool(self._readbacks)
        if self._texture is not None and not self._pause_requested:
            self._texture.updates_enabled = active

    def tick(self, *, capture_time=None):
        import omni.usd
        from omni.kit.hydra_texture import create_hydra_texture
        from omni.kit.renderer_capture import acquire_renderer_capture_interface

        if self.closed or self.error:
            return
        try:
            # Unselected lenses no longer get ticked. Their owner still runs
            # on the Kit thread, where it is safe to change texture updates.
            for peer in self._children:
                if peer._pause_requested and not peer._readbacks and not peer.closed:
                    peer.set_active(False)
            pending = self._captures[0].encoded if self._captures else None
            if pending is not None and pending.done():
                self._sample_started = self._captures.popleft().started
                frame, self._encode_ms = pending.result()
                self._sample = self._clock(), frame
                self.frames += 1

            if self._texture is None:
                if self._attaching or (self._parent and self._parent._attaching) or self._context.get_stage() is None:
                    return
                if self._engine is None and self._owns_context:
                    self._engine = omni.usd.create_hydra_engine('rtx', self._context)
                    if self._engine == omni.usd.HydraEngineInvalidUniqueId:
                        raise RuntimeError('无法启动独立的 Sim2Real RTX 引擎。')
                self._texture = create_hydra_texture(
                    self._texture_name, *self.resolution, self._context_name,
                    str(self._lens.GetPath()), 'rtx', is_async=True, is_async_low_latency=False,
                    hydra_tick_rate=self._render_fps,
                )
                if self._texture is None:
                    raise RuntimeError('无法创建独立的 Sim2Real RTX 视口。')

            # Multiple lenses in one mosaic can share the same sampling
            # instant even if submitting an earlier readback takes time.
            now = self._clock() if capture_time is None else capture_time
            if self._captures and now - self._captures[0].started > 10.:
                raise RuntimeError('独立 RTX 视口等待画面超时。')
            if len(self._captures) >= self._capture_limit or len(self._readbacks) >= self._capture_limit:
                return
            if not self._capture_due(now):
                return
            try:
                aovs = self._texture.get_aov_info(aov_name='LdrColor', include_texture=True)
            except RuntimeError:
                return  # Hydra has not published the first drawable yet.
            resource = aovs[0].get('texture', {}).get('rp_resource') if aovs else None
            if resource is None:
                return
            capture = _Capture(now)
            self._captures.append(capture)
            self._next_frame = next_capture_deadline(self._next_frame, now, self.fps)
            self._readbacks.add(capture)
            try:
                acquire_renderer_capture_interface().capture_next_frame_rp_resource_callback(
                    partial(self._readback_complete, capture), resource)
            except Exception:
                self._readbacks.discard(capture)
                raise
        except Exception as error:
            self.error = str(error)

    def _readback_complete(self, capture, *args):
        try:
            self._captured(capture, *args)
        finally:
            self._readbacks.discard(capture)

    def _captured(self, capture, capsule, size, width, height, texture_format):
        if self.closed or self.error or capture.encoded is not None or capture not in self._captures:
            return
        try:
            if texture_format not in (texture_format.RGBA8_UNORM, texture_format.BGRA8_UNORM):
                raise RuntimeError('Sim2Real RTX 视口返回了不受支持的像素格式。')
            get_pointer = ctypes.pythonapi.PyCapsule_GetPointer
            get_pointer.restype = ctypes.c_void_p
            get_pointer.argtypes = [ctypes.py_object, ctypes.c_char_p]
            pointer = get_pointer(capsule, None)
            if not pointer:
                raise RuntimeError('Sim2Real RTX 视口返回了空帧。')
            # Capture memory expires on callback return. Copy once without
            # releasing the GIL on the render thread, preserving row padding.
            if height <= 0 or width <= 0 or size % height or size // height < width * 4:
                raise RuntimeError('Sim2Real RTX 视口返回了无效的行宽。')
            pixels = ctypes.string_at(pointer, size)
            capture.encoded = self._encoder.submit(
                self._process_frame, pixels, width, height, size // height,
                texture_format == texture_format.RGBA8_UNORM)
            now = self._clock()
            self._capture_ms = (now - capture.started) * 1000
            self._capture_count += 1
            elapsed = now - self._capture_started
            if elapsed >= 1.:
                self._capture_fps = self._capture_count / elapsed
                self._capture_count = 0
                self._capture_started = now
        except Exception as error:
            self.error = str(error)

    @property
    def jpeg_frame(self):
        sample = self._sample
        if sample and not self.closed and not self.error and self._clock() - sample[0] <= FRAME_LIFETIME:
            return sample[1]
        return None

    def ready(self):
        return self.jpeg_frame is not None

    def stats(self):
        return {
            'renderer': 'Omniverse RTX', 'transport': 'mjpeg', 'resolution': list(self.resolution),
            'target_fps': self.fps, 'capture_fps': round(self._capture_fps, 1),
            'capture_ms': round(self._capture_ms, 1), 'encode_ms': round(self._encode_ms, 1),
            'frames': self.frames, 'camera': self._camera, 'error': self.error,
        }

    def close(self):
        if self.closed:
            return
        self.closed = True
        self._sample = None
        self._captures.clear()
        if self._encoder is not None:
            self._encoder.shutdown(wait=False, cancel_futures=True)
        for peer in tuple(self._children):
            peer.close()
        retire_view(self)

    def _release_scene(self):
        """Remove any camera or motion edits after the texture is gone."""

    def _retire_texture(self, *, shutdown=False):
        # Readback callbacks may need another drawable. Leave updates on
        # until the last callback returns, including discarded camera tokens.
        if self._readbacks:
            return False
        if self._texture is not None:
            if not self._quiet_updates:
                self._texture.updates_enabled = False
            self._quiet_updates += 1
            # Two update boundaries let the asynchronous renderer finish
            # draws already scheduled when updates were switched off.
            if not shutdown and self._quiet_updates < 3:
                return False
            self._texture = None
            self._quiet_updates = 0
            if not shutdown:
                return False
        return True

    def _retire_step(self, *, shutdown=False):
        if self._post_destroy_updates:
            self._post_destroy_updates -= 1
            return shutdown or not self._post_destroy_updates
        if self._attaching or not self._retire_texture(shutdown=shutdown):
            return False
        if self._children:
            return False
        self._release_scene()
        if self._context is not None and self._owns_context:
            import omni.timeline
            import omni.usd

            if self._context.get_stage() is not None:
                if not self._context.can_close_stage():
                    return False
                if self.timeline is not None:
                    self.timeline.pause()
                    self.timeline.commit()
                if not self._context.close_stage():
                    return False
                if not shutdown:  # Let stage-close notifications run before destroying the context.
                    return False
            if not omni.usd.destroy_context(self._context_name):
                return False
            self._context = None
            omni.timeline.destroy_timeline(self._context_name)
            if not shutdown and self._engine not in (None, omni.usd.HydraEngineInvalidUniqueId):
                # Destroying a context can enqueue RTX work. Keep the next
                # engine out of the same update and let the render loop advance
                # without blocking the main viewport on a device-wide wait.
                self._post_destroy_updates = 3
            self._engine = None  # The private context owns the attached Hydra engine.
        self._context = self.timeline = None
        if self._cache_id is not None:
            UsdUtils.StageCache.Get().Erase(self._cache_id)
            self._cache_id = None
        self._lens = self._pose = self.stage = None
        if self._parent is not None:
            self._parent._children.discard(self)
            self._parent = None
        return not self._post_destroy_updates
