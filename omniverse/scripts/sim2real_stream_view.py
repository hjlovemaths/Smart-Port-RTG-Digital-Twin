"""Render the Sim2Real USD in a private Kit context for the authenticated viewer."""

from concurrent.futures import ThreadPoolExecutor
import ctypes
from io import BytesIO
import time
from uuid import uuid4

from pxr import Sdf, Usd, UsdGeom, UsdUtils

from role_viewport import next_capture_deadline
from sim2real_stage_motion import ROOT, SCENE


CAMERAS = {
    'overview': f'{ROOT}/Cameras/Overview',
    'sway': f'{ROOT}/Cameras/Sway',
}
DEFAULT_RESOLUTION = (1600, 1000)
DEFAULT_FPS = 24
FRAME_LIFETIME = 2.5


def encode_jpeg(pixels, width, height, stride, rgba):
    from PIL import Image

    started = time.monotonic()
    rgb = Image.frombytes('RGB', (width, height), pixels, 'raw', 'RGBX' if rgba else 'BGRX', stride, 1)
    output = BytesIO()
    rgb.save(output, format='JPEG', quality=88, subsampling=2)
    return output.getvalue(), (time.monotonic() - started) * 1000


class Sim2RealStreamView:
    """Own a native scene, RTX product, named timeline and bounded JPEG pipeline.

    Creation, scene access, camera changes, ticking and teardown are Kit-thread operations.
    Reading the last completed JPEG is safe from the HTTP thread.
    """

    def __init__(self, resolution=DEFAULT_RESOLUTION, fps=DEFAULT_FPS, *, use_port_context=False):
        import omni.usd

        self.stage = self.timeline = None
        self._context = self._texture = self._engine = self._encoder = None
        self._cache_id = self._sample = None
        self._encode = None
        self._requested_camera = self._camera = 'overview'
        self._context_name = f'sim2real_view_{uuid4().hex}'
        self._texture_name = f'{self._context_name}_rtx'
        self._use_port_context = use_port_context
        self._pending_since = None
        self._next_frame = 0.
        self._capture_started = time.monotonic()
        self._capture_count = 0
        self._capture_fps = self._capture_ms = self._encode_ms = 0.
        self.closed = False
        self.error = ''
        self.frames = 0
        self.resolution = tuple(resolution)
        self.fps = fps

        try:
            self._open_scene()
            if use_port_context:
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
                if not self._context.attach_stage_with_callback(self._cache_id.ToLongInt(), self._attached):
                    raise RuntimeError('无法挂载独立的 Sim2Real RTX 场景。')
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

    def tick(self):
        import omni.usd
        from omni.kit.hydra_texture import create_hydra_texture
        from omni.kit.renderer_capture import acquire_renderer_capture_interface

        if self.closed or self.error:
            return
        try:
            if self._encode is not None and self._encode.done():
                pending, self._encode = self._encode, None
                frame, self._encode_ms = pending.result()
                self._sample = time.monotonic(), frame
                self.frames += 1

            if self._texture is None:
                if self._context.get_stage() is None:
                    return
                if self._engine is None and not self._use_port_context:
                    self._engine = omni.usd.create_hydra_engine('rtx', self._context)
                    if self._engine == omni.usd.HydraEngineInvalidUniqueId:
                        raise RuntimeError('无法启动独立的 Sim2Real RTX 引擎。')
                self._texture = create_hydra_texture(
                    self._texture_name, *self.resolution, self._context_name,
                    str(self._lens.GetPath()), 'rtx', is_async=True, is_async_low_latency=False,
                    hydra_tick_rate=self.fps,
                )
                if self._texture is None:
                    raise RuntimeError('无法创建独立的 Sim2Real RTX 视口。')

            now = time.monotonic()
            if self._pending_since is not None:
                if now - self._pending_since > 10.:
                    raise RuntimeError('独立 RTX 视口等待画面超时。')
                return
            if self._encode is not None:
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
            self._pending_since = now
            self._next_frame = next_capture_deadline(self._next_frame, now, self.fps)
            acquire_renderer_capture_interface().capture_next_frame_rp_resource_callback(self._captured, resource)
        except Exception as error:
            self.error = str(error)

    def _captured(self, capsule, size, width, height, texture_format):
        pending = self._pending_since
        if self.closed or self.error or pending is None:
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
            self._encode = self._encoder.submit(encode_jpeg, pixels, width, height, size // height,
                                                texture_format == texture_format.RGBA8_UNORM)
            now = time.monotonic()
            self._capture_ms = (now - pending) * 1000
            self._capture_count += 1
            elapsed = now - self._capture_started
            if elapsed >= 1.:
                self._capture_fps = self._capture_count / elapsed
                self._capture_count = 0
                self._capture_started = now
        except Exception as error:
            self.error = str(error)
        finally:
            self._pending_since = None

    @property
    def jpeg_frame(self):
        sample = self._sample
        if sample and not self.closed and not self.error and time.monotonic() - sample[0] <= FRAME_LIFETIME:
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
        import omni.timeline
        import omni.usd

        self.closed = True
        self._sample = None
        if self._encoder is not None:
            self._encoder.shutdown(wait=False, cancel_futures=True)
        self._texture = None
        if self._context is not None and not self._use_port_context:
            if self.timeline is not None:
                self.timeline.pause()
                self.timeline.commit()
            self._context.close_stage()
            omni.usd.destroy_context(self._context_name)
            omni.timeline.destroy_timeline(self._context_name)
            self._engine = None  # The private context owns the attached Hydra engine.
        self._context = self.timeline = None
        if self._cache_id is not None:
            UsdUtils.StageCache.Get().Erase(self._cache_id)
            self._cache_id = None
        self._lens = self._pose = self.stage = None
