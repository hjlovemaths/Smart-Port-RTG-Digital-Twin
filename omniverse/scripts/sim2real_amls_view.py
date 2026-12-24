"""RTG220 AMLS. One calibrated video sensor and optional shared RTX views."""

from concurrent.futures import ThreadPoolExecutor
from functools import partial
from io import BytesIO
from math import radians, tan
import time

from PIL import Image
from pxr import Gf, Usd, UsdGeom

from role_viewport import next_capture_deadline
from sim2real_airs_view import _CameraFeed
from sim2real_amls import Exercise
from sim2real_amls_scene import AmlsScene
from sim2real_amls_vision import Calibration, read, read_target
from sim2real_stream_view import encode_jpeg, restore_idle_rendering, shorten_idle_rendering, unpack_rgb


# The tractor points left (+Y), so its two cameras form the left column.
CORNERS = ('C7', 'C6', 'C4', 'C5')
TILE_WIDTH, TILE_HEIGHT = 512, 288
VIDEO_FPS = 30
SENSOR_FPS = 15
QUAD_FPS = 30
# Budget for all six persistent products alongside the main 1080p viewport.
# The calibrated C3 frame retains its complete 16:9 field of view.
SENSOR_RESOLUTION = (1152, 648)
SINGLE_RESOLUTION = (960, 540)
SENSOR_SHADING = {
    'rt:indirectdiffuse:enabled': False,
    'rt:ambientocclusion:enabled': False,
    'rt:reflections:enabled': False,
    'rt:refractions:enabled': False,
}
MAX_AGE = .85


def _tile_resolution(corner):
    # Give each asynchronous RTX readback a distinct, verifiable size.
    # The extra columns are overscan, removed without resampling.
    return TILE_WIDTH + 16 * corner, TILE_HEIGHT


def _matches_corner(preview, corner):
    # The yellow spreader beam is rigidly mounted relative to each 128°
    # lens. Check a patch inside it, away from the moving load. A callback
    # can have the expected dimensions but contain another lens's pixels.
    w, h = preview.size
    x0, x1 = round(.15*w), round(.225*w)
    y0, y1 = round(.225*h), round(.325*h)
    if corner % 2 == 0:
        x0, x1 = w-x1, w-x0
    if corner >= 2:
        y0, y1 = h-y1, h-y0
    pixels = preview.load()
    hits = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            r, g, b = pixels[x, y]
            if min(r, g) > 2*b + 12 and 3*g > 2*r and 3*r > 2*g:
                hits += 1
    return hits >= .6 * (x1-x0) * (y1-y0)


def _tile(pixels, width, height, stride, rgba, *, corner=None):
    started = time.perf_counter()
    if corner is not None and (width, height) != _tile_resolution(corner):
        return None, 0.
    image = unpack_rgb(pixels, width, height, stride, rgba)
    if corner is not None and width > TILE_WIDTH:
        margin = (width - TILE_WIDTH) // 2
        image = image.crop((margin, 0, margin + TILE_WIDTH, TILE_HEIGHT))
    # A new render product can emit clear buffers between drawables.
    preview = image.reduce(8)
    low, high = preview.convert('L').getextrema()
    valid = high - low >= 8 and (corner is None or _matches_corner(preview, corner))
    return (image if valid else None), (time.perf_counter() - started) * 1000


def _mosaic(frames):
    width, height = frames[0].size
    result = Image.new('RGB', (width*2, height*2))
    for i, tile in enumerate(frames):
        result.paste(tile, (i % 2 * width, i // 2 * height))
    encoded = BytesIO()
    result.save(encoded, 'JPEG', quality=90)
    return encoded.getvalue()


class _Lens(_CameraFeed):
    # Kit's Windows Python can quantize monotonic() to 15.6 ms.
    _clock = staticmethod(time.perf_counter)
    _rtx_settings = {
        **_CameraFeed._rtx_settings,
        'rt:directLighting:samples': 1,
        'rt:indirectdiffuse:maxBounces': 1,
        'reflections:halfResolution': True,
        'reflections:giInReflections': False,
        'post:dof:overrideEnabled': True,
        'post:dof:enabled': False,
    }

    def __init__(self, scene, owner=None, index=0, tile=False):
        self._stage = scene.stage
        self._corner = index - 1 if tile else None
        self._last_draw = 0
        super().__init__(owner, index, overlap_capture=True)
        if tile:
            self.resolution = _tile_resolution(self._corner)
            self._process_frame = partial(_tile, corner=self._corner)
        else:
            # C3 calibration and live annotations share the same image space
            # even when another camera is displayed. Never resize a live RTX
            # product while its readbacks are in flight.
            self.resolution = SINGLE_RESOLUTION if owner else SENSOR_RESOLUTION
        if tile or owner is None:
            # Fixed lighting for the four tiles and the calibrated C3
            # sensor. Keep the original lighting on the roaming lens.
            self._rtx_settings = {**self._rtx_settings, **SENSOR_SHADING}
        # All lenses share a Hydra clock. At 30 Hz its effective draw rate
        # can fall below the mosaic clock, repeatedly sampling the
        # same drawable during descent. Keep readback rates independent.
        self._render_fps = 2 * VIDEO_FPS
        self.fps = QUAD_FPS if tile else VIDEO_FPS

    def _capture_due(self, now):
        due = super()._capture_due(now)
        if not due:
            return False
        if self._corner is not None:
            # Read each drawable at most once. Spare sampling slots can
            # absorb jitter without re-encoding a stalled GPU texture.
            if self._draws == self._last_draw:
                return False
            self._last_draw = self._draws
        return True

    def _reset_feed(self, camera, *, repeat=False):
        # An automatic repeat reuses the exact same render products. Wait
        # for the pose change, without repeating the cold lighting warmup.
        self._settle_draws = 2 if repeat else (6 if camera == 'C3' else 4)
        self._last_draw = 0
        self._next_frame = 0.
        super()._reset_feed(camera)

    def _open_scene(self):
        self.stage = self._stage
        self._lens = UsdGeom.Camera.Define(self.stage, f'/World/AmlsCamera{self._index}')
        self._pose = self._lens.MakeMatrixXform()
        self._focal = self._lens.CreateFocalLengthAttr()
        self._angle = None
        width = TILE_WIDTH if self._corner is None else _tile_resolution(self._corner)[0]
        self._lens.CreateHorizontalApertureAttr(36. * width / TILE_WIDTH)
        self._lens.CreateVerticalApertureAttr(20.25)
        self._lens.CreateClippingRangeAttr(Gf.Vec2f(.045, 400.))

    def point(self, spec):
        eye, aim, up, angle = spec
        self._pose.Set(Gf.Matrix4d().SetLookAt(Gf.Vec3d(*eye), Gf.Vec3d(*aim), Gf.Vec3d(*up)).GetInverse())
        if self._angle != angle:
            self._focal.Set(18 / tan(radians(angle/2)))
            self._angle = angle

    @staticmethod
    def _process_frame(pixels, width, height, stride, rgba):
        jpeg, elapsed = encode_jpeg(pixels, width, height, stride, rgba)
        if len(jpeg) < .022 * width * height + 1024:
            with Image.open(BytesIO(jpeg)) as image:
                image.draft('L', (64, 36))
                low, high = image.convert('L').getextrema()
            if high - low < 8:
                return None, elapsed
        return jpeg, elapsed

    def picture(self, now):
        # Include GPU and encoder latency in the frame's age.
        if self._sample and not self._settling and now - self._sample_started < MAX_AGE:
            return self._sample[1]
        return None


class AmlsView:
    """Kit owns all USD work. The workers only see completed camera samples."""

    def __init__(self):
        self._scene = AmlsScene()
        self.stage = self._scene.stage
        self._sensor = _Lens(self._scene)
        self._peers = []
        self._single = []
        self._quad = []
        self._workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix='amls-feed')
        self._settings = self._camera = self._read = self._tiles = None
        self.frames = 0
        self.closed, self.error = False, ''
        self.recognition = self._output = None
        self._idle_override = shorten_idle_rendering()

    def _begin(self, *, repeat=False):
        task, area, operation, feet, tier, sample, attempts, _ = self._settings
        scene = self._scene
        scene.select(area, operation, feet, tier, sample)
        self._exercise = Exercise(task, area, operation, feet, tier, sample, attempts, scene.target)
        self._last_motion = self._exercise.motion
        scene.move(*self._last_motion)
        scene.survey(True)
        self._datum = None
        lens = scene.optics('C3')
        self._calibration = Calibration(feet, lens[-1], scene.distance, scene.target_z,
                                        scene.marker_z + (2.591 if operation == 'place' else 0.),
                                        scene.arm, scene.reach, scene.marker_arm, scene.floor_lines)
        self._sensor.point(lens)
        self._sensor._reset_feed('C3', repeat=repeat)
        self._seen = self._sensor.frames
        self._measured = self._last = None
        self._source = self._valid_until = self._next_step = self._next_read = 0

    def select(self, task, area, operation, feet, tier, sample, attempts, run, camera):
        settings = task, area, operation, feet, tier, sample, attempts, run
        if settings != self._settings:
            self._settings = settings
            self._begin()
        self._sensor.fps = VIDEO_FPS if camera == 'C3' else SENSOR_FPS
        self._channels = CORNERS if camera == 'quad' else () if camera == 'C3' else (camera,)
        if len(self._channels) != len(self._peers):
            # Releasing a texture on a camera switch can race the RTX
            # readback thread. Keep at most one single lens and four tiles per
            # session, with distinct USD camera paths and fixed dimensions.
            for peer in self._peers:
                peer.set_active(False)
            if camera == 'quad':
                if not self._quad:
                    for index in range(1, len(CORNERS)+1):
                        self._quad.append(_Lens(self._scene, self._sensor, index, tile=True))
                self._peers = self._quad
            elif self._channels:
                if not self._single:
                    self._single.append(_Lens(self._scene, self._sensor, len(CORNERS)+1))
                self._peers = self._single
            else:
                self._peers = []
            for peer in self._peers:
                peer.set_active(True)
        self._camera = camera
        self._output = None
        self._rate_start = None
        self._fps = 0.
        self.resolution = ((2*TILE_WIDTH, 2*TILE_HEIGHT) if camera == 'quad' else
                           self._peers[0].resolution if self._peers else self._sensor.resolution)
        self._reset_display()

    def _reset_display(self, *, repeat=False):
        for feed, name in zip(self._peers, self._channels):
            feed._reset_feed(name, repeat=repeat)
            feed.point(self._scene.optics(name))
        self.recognition = None
        self._generation = object()
        self._revisions = self._numbers()

    def _numbers(self):
        return tuple(feed.frames for feed in self._peers) if self._peers else (self._sensor.frames,)

    def cinema_setup(self, path):
        from sim2real_amls_cinema import shot

        # The initial target survey hides the suspended load. Show it only
        # for the move, then take a fresh unobstructed measurement.
        feed = self._peers[0] if self._peers else self._sensor
        setup = shot(feed, self._scene, path, yard=self._settings[1] == 'yard')
        # The session overrides the disposable tour sublayer.
        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
            self._scene.survey(False)
        return setup

    def cinema_frame(self, jpeg):
        self.frames += 1
        self._output = time.perf_counter(), jpeg

    def cinema_finished(self):
        self._scene.survey(self._datum is None)
        self._output = self._last = self._measured = None
        self._sensor._reset_feed('C3')
        self._seen = self._sensor.frames
        self._reset_display()

    def _infer(self, now):
        sensor = self._sensor
        if self._read and self._read.done():
            job, self._read = self._read, None
            if self._which is self._exercise:
                result = job.result()
                if self._datum is None:
                    if result is not None and now - self._submitted_at < MAX_AGE:
                        self._datum = result
                        self._scene.survey(False)
                        sensor._reset_feed('C3')
                        self._reset_display()
                    self._seen = sensor.frames
                else:
                    self._measured, self._source = result, self._submitted
                    self._valid_until = self._submitted_at + MAX_AGE
        if sensor._settling or now >= self._valid_until:
            self._measured = None
        jpeg = sensor.picture(now)
        if jpeg and self._read is None and self._seen != sensor.frames and now >= self._next_read:
            self._which, self._submitted_at = self._exercise, sensor._sample_started
            self._submitted = self._seen = sensor.frames
            if self._datum is None:
                self._read = self._workers.submit(read_target, jpeg, self._calibration)
            else:
                self._read = self._workers.submit(read, jpeg, sensor.frames, self._calibration, self._datum)
            self._next_read = next_capture_deadline(self._next_read, now, SENSOR_FPS)

    def _update_rig(self, now):
        if now < self._next_step:
            return
        self._next_step = next_capture_deadline(self._next_step, now, VIDEO_FPS)
        self._exercise.step(0. if self._last is None else now-self._last, self._measured)
        self._last = now
        motion = self._exercise.motion
        if motion != self._last_motion:
            self._scene.move(*motion)
            self._last_motion = motion
            for feed in self._peers:
                if feed._camera in CORNERS:
                    feed.point(self._scene.optics(feed._camera))

    def _publish(self, now, jpeg):
        self.frames += 1
        self._output = now, jpeg
        if self._rate_start is None:
            self._rate_start, self._rate_frame = now, self.frames
        elif now - self._rate_start >= 1.:
            self._fps = (self.frames - self._rate_frame) / (now - self._rate_start)
            self._rate_start, self._rate_frame = now, self.frames
        self.recognition = self._exercise.report(self.frames, self._source, self._measured, self._camera == 'C3')

    def _display(self, now):
        if self._tiles and self._tiles.done():
            job, self._tiles = self._tiles, None
            if self._tiles_for is self._generation and now-self._tiles_at < MAX_AGE:
                self._publish(now, job.result())
        if self._tiles:
            return
        feeds = self._peers or [self._sensor]
        numbers = self._numbers()
        if any(old == new for old, new in zip(self._revisions, numbers)):
            return
        pictures = [feed.picture(now) for feed in feeds]
        if any(frame is None for frame in pictures):
            return
        if len(feeds) == 1:
            self._publish(now, pictures[0])
        else:
            # Never fill a quadrant with a cached frame from a different
            # camera, work order or pass.
            times = [f._sample_started for f in feeds]
            if max(times)-min(times) > .35:
                return
            self._tiles_at, self._tiles_for = min(times), self._generation
            self._tiles = self._workers.submit(_mosaic, pictures)
        self._revisions = numbers

    def tick(self):
        if self.closed or self.error:
            return
        if self._exercise.finished:
            # Keep the last display frame until it expires. Retire all
            # measurements and pending tiles before starting the next pass.
            self._begin(repeat=True)
            self._reset_display(repeat=True)
        now = time.perf_counter()
        self._sensor.tick()
        self._infer(now)
        if self._datum is None:
            self.error = self._sensor.error
            return
        self._update_rig(now)
        for feed in self._peers:
            # Anchor all four deadlines to one clock, including when
            # their first drawables arrive on different Kit updates.
            if not feed._next_frame:
                feed._next_frame = now
            feed.tick(capture_time=now)
        for feed in (self._sensor, *self._peers):
            if feed.error:
                self.error = feed.error
                return
        self._display(now)

    @property
    def jpeg_frame(self):
        if self._output and time.perf_counter() - self._output[0] < 1.25:
            return self._output[1]
        return None

    def stats(self):
        feed = self._peers[0] if self._peers else self._sensor
        return dict(feed.stats(), resolution=list(self.resolution), camera=self._camera, frames=self.frames,
                    capture_fps=round(self._fps, 1))

    def close(self):
        if self.closed:
            return
        self.closed = True
        restore_idle_rendering(self._idle_override)
        self._idle_override = None
        self._workers.shutdown(wait=False, cancel_futures=True)
        for peer in (*self._single, *self._quad):
            peer.close()
        self._single.clear()
        self._quad.clear()
        self._sensor.close()
        self._scene = self.stage = self._output = self.recognition = None
