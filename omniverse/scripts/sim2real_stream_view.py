"""Render the Sim2Real USD in a private Kit context for the authenticated viewer."""

from concurrent.futures import ThreadPoolExecutor
import ctypes
from io import BytesIO
import time
from uuid import uuid4

from pxr import Sdf, Usd, UsdGeom, UsdUtils

from role_viewport import copy_bgra_frame, next_capture_deadline
from sim2real_stage_motion import ROOT, SCENE


CAMERAS = {
    'overview': f'{ROOT}/Cameras/Overview',
    'sway': f'{ROOT}/Cameras/Sway',
}
DEFAULT_RESOLUTION = (960, 600)
DEFAULT_FPS = 12
FRAME_LIFETIME = 2.5


def encode_jpeg(pixels, rgba):
    from PIL import Image

    started = time.monotonic()
    rgb = pixels[:, :, :3]
    if not rgba:
        rgb = rgb[:, :, ::-1]
    output = BytesIO()
    Image.fromarray(rgb).save(output, format='JPEG', quality=82, subsampling=2)
    return output.getvalue(), (time.monotonic() - started) * 1000


class Sim2RealStreamView:
    """Own a native scene, RTX product, named timeline and one bounded JPEG slot.

    Creation, scene access, camera changes, ticking and teardown are Kit-thread operations.
    Reading the last completed JPEG is safe from the HTTP thread.
    """

    def __init__(self, resolution=DEFAULT_RESOLUTION, fps=DEFAULT_FPS):
        import omni.usd

        self.stage = self.timeline = None
        self._context = self._texture = self._engine = self._encoder = None
        self._cache_id = self._encode = self._sample = None
        self._context_name = f'sim2real_view_{uuid4().hex}'
        self._camera = 'overview'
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
            root = Sdf.Layer.FindOrOpen(str(SCENE))
            if root is None:
                raise RuntimeError('找不到原生 RTG220 抓放箱场景。')
            session = Sdf.Layer.CreateAnonymous('sim2real_stream_session.usda')
            self.stage = Usd.Stage.Open(root, session)
            if self.stage is None:
                raise RuntimeError('无法打开原生 RTG220 抓放箱场景。')
            self.stage.SetEditTarget(session)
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

    def _attached(self, ok, detail):
        if not self.closed and not ok:
            self.error = detail or '无法挂载独立的 Sim2Real RTX 场景。'

    def set_time_code(self, frame):
        if not self.closed and self.timeline is not None:
            self.timeline.set_current_time(float(frame) / self.stage.GetTimeCodesPerSecond())
            self.timeline.commit()

    def set_camera(self, name):
        if name not in CAMERAS:
            raise ValueError('无效的 Sim2Real 视角。')
        if self.closed or self._camera == name:
            return
        path = CAMERAS[name]
        if not UsdGeom.Camera.Get(self.stage, path):
            raise ValueError('抓放箱场景缺少该相机。')
        if self._texture is not None:
            self._texture.set_camera_path(path)
        self._camera = name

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
                self._engine = omni.usd.create_hydra_engine('rtx', self._context)
                if self._engine == omni.usd.HydraEngineInvalidUniqueId:
                    raise RuntimeError('无法启动独立的 Sim2Real RTX 引擎。')
                self._texture = create_hydra_texture(
                    f'{self._context_name}_rtx', *self.resolution, self._context_name,
                    CAMERAS[self._camera], 'rtx', is_async=True, is_async_low_latency=False,
                    hydra_tick_rate=self.fps,
                )
                if self._texture is None:
                    raise RuntimeError('无法创建独立的 Sim2Real RTX 视口。')

            now = time.monotonic()
            if self._pending_since is not None:
                if now - self._pending_since > 10.:
                    raise RuntimeError('独立 RTX 视口等待画面超时。')
                return
            if self._encode is not None or now + 1e-6 < self._next_frame:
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
            import numpy as np

            if texture_format not in (texture_format.RGBA8_UNORM, texture_format.BGRA8_UNORM):
                raise RuntimeError('Sim2Real RTX 视口返回了不受支持的像素格式。')
            get_pointer = ctypes.pythonapi.PyCapsule_GetPointer
            get_pointer.restype = ctypes.c_void_p
            get_pointer.argtypes = [ctypes.py_object, ctypes.c_char_p]
            pointer = get_pointer(capsule, None)
            if not pointer:
                raise RuntimeError('Sim2Real RTX 视口返回了空帧。')
            data = np.ctypeslib.as_array(ctypes.cast(pointer, ctypes.POINTER(ctypes.c_uint8)), shape=(size,))
            pixels = copy_bgra_frame(data, width, height)
            self._encode = self._encoder.submit(encode_jpeg, pixels, texture_format == texture_format.RGBA8_UNORM)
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
        if self._context is not None:
            if self.timeline is not None:
                self.timeline.pause()
                self.timeline.commit()
            self._context.close_stage()
            omni.usd.destroy_context(self._context_name)
            omni.timeline.destroy_timeline(self._context_name)
            self._context = self.timeline = None
            self._engine = None  # The private context owns the attached Hydra engine.
        if self._cache_id is not None:
            UsdUtils.StageCache.Get().Erase(self._cache_id)
            self._cache_id = None
        self.stage = None
