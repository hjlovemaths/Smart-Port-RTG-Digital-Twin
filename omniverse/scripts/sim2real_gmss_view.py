"""One RTG220 exercise with a calibrated sensor and an optional spectator camera."""

from concurrent.futures import ThreadPoolExecutor
import time

from pxr import Gf, UsdGeom

from sim2real_airs_view import _CameraFeed
from sim2real_aiss_view import _point, _rgb
from sim2real_gmss import Exercise
from sim2real_gmss_overview import optics
from sim2real_stage_motion import RIG, ROOT


PATH = ROOT + '/GantryExercise'
VALID_SECONDS = .55


def measure(jpeg, task, camera, scan):
    # No USD, sample id, motion state or target coordinates enter the JPEG readers.
    if task == 'collision':
        from sim2real_gmss_obstacles import read
        return read(_rgb(jpeg), camera, scan)
    if task == 'steer':
        from sim2real_gmss_track import LASER_BASE, read
        result = read(_rgb(jpeg), camera)
        return dict(vision=result['vision'], visionHeading=result['heading'], lines=result['lines'],
                    lasers=scan, baseline=LASER_BASE)
    # HIT provides third-party rangefinders here, not a vision sensor.
    return dict(lasers=scan)


class _GantrySensor(_CameraFeed):
    _settle_draws = 9

    def __init__(self):
        self._worker = self._job = self._scene = self.recognition = None
        super().__init__()
        self.stage.GetPrimAtPath(ROOT + '/Truck').SetActive(False)
        self._lane.fill.CreateIntensityAttr(0.)
        self._rig = UsdGeom.Xformable(self.stage.GetPrimAtPath(RIG)).AddTransformOp(opSuffix='gmss')
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='gmss-reader')

    def select(self, task, camera, sample):
        self._reset_feed(camera)
        self._last_frame = self.frames
        self._last_step = self._next_read = self._valid_until = 0.
        self.recognition = self._captured_scan = None
        self.exercise = Exercise(task, camera, sample)
        if self.stage.GetPrimAtPath(PATH):
            self.stage.RemovePrim(PATH)
        UsdGeom.Xform.Define(self.stage, PATH)
        if task == 'collision':
            from sim2real_gmss_obstacles import ObstacleScene
            self._scene = ObstacleScene(self.stage, PATH, camera, sample)
        else:
            from sim2real_gmss_track import TrackScene
            self._scene = TrackScene(self.stage, PATH, task, camera, sample)
        self._render()

    def _render(self):
        e = self.exercise
        y = e.direction * e.travel
        pose = Gf.Matrix4d().SetRotate(Gf.Rotation(Gf.Vec3d.ZAxis(), -e.yaw))
        pose.SetTranslateOnly(Gf.Vec3d(e.offset, y, 0.))
        self._rig.Set(pose)
        if e.task == 'collision':
            spec, self._scan = self._scene.move(y)
        else:
            spec, self._scan = self._scene.move(y, e.offset, e.yaw)
        _point(self, spec)

    def tick(self):
        if self.closed or self.error:
            return
        now = time.monotonic()
        if now >= self._valid_until or not self.jpeg_frame or self._settling:
            self.recognition = None
        if self._job and self._job.done():
            job, self._job = self._job, None
            exercise, submitted, frame = self._reading
            if (exercise is self.exercise and now - submitted < VALID_SECONDS
                    and self.jpeg_frame and not self._settling):
                self.recognition = dict(exercise.observe(job.result()), frame=frame)
                self._valid_until = submitted + VALID_SECONDS

        if now - self._last_step >= 1 / 30:
            if self.exercise.advance(now - self._last_step, self.recognition):
                self._render()
            self._last_step = now

        # _CameraFeed has one pending readback. Save the range sample at
        # submission, not at the (possibly several ticks later) JPEG callback.
        previous_scan = self._captured_scan
        super().tick(capture_time=now)
        if self._captures and self._captures[-1].started == now:
            self._captured_scan = self._scan
        if self.frames == self._last_frame:
            return
        self._last_frame = self.frames
        if (self.jpeg_frame and not self._settling and self._job is None and now >= self._next_read
                and now - self._sample_started < VALID_SECONDS):
            self._reading = self.exercise, self._sample_started, self.frames
            self._job = self._worker.submit(measure, self.jpeg_frame, self.exercise.task,
                                            self._camera, previous_scan)
            self._next_read = now + .085

    def close(self):
        if self._worker:
            self._worker.shutdown(wait=False, cancel_futures=True)
            self._worker = None
        self._lane = self._scene = self._rig = self._job = self.recognition = None
        super().close()


class _Overview(_CameraFeed):
    # Mount the observer on the moving rig. USD applies the exact same
    # lateral displacement, travel and steering yaw as the wheel frame.
    _camera_root = RIG + '/Cameras'

    def __init__(self, sensor):
        super().__init__(sensor, 1)
        self.resolution = (1280, 720)
        self.fps = self._render_fps = 15

    def select(self, camera):
        self._reset_feed('overview')
        if camera:
            _point(self, optics(camera))
        self.set_active(bool(camera))


class GmssView:
    """Switch the output lens while keeping the sensor and feedback loop running."""

    def __init__(self):
        self.sensor = self._video = _GantrySensor()
        self.stage = self.sensor.stage
        self._overview = self._exercise = None

    def select(self, task, camera, sample, run, view='sensor'):
        exercise = task, camera, sample, run
        if self._exercise != exercise:
            self.sensor.select(task, camera, sample)
            self._exercise = exercise
        overview = view == 'overview'
        if overview and self._overview is None:
            self._overview = _Overview(self.sensor)
        if self._overview:
            self._overview.select(camera if overview else None)
        self._video = self._overview if overview else self.sensor

    def cinema_setup(self, path):
        """Frame the selected station in RTG coordinates, including steering and travel."""
        from rtg_product_catalog import DEVICES
        from sim2real_cinema import Shot, beam_medium, product_optics

        task, camera, _, _ = self._exercise
        rig = self.sensor._rig.Get()

        def world(x, y, z):
            return tuple(rig.Transform(Gf.Vec3d(x, y, z)))

        if task == 'rail':
            # The two laser heads already exist in the exercise. The selected
            # camera is an observer looking back at the beam, not a detector.
            from sim2real_gmss_track import LASER_BASE, _LASER_Z, _ORIGIN_X

            end = 1 if camera == 'front' else -1
            # Stay in the gap between the conductor and the adjacent stacks.
            wide = world(10, 52 * end, 20)
            medium = world(11, 13 * end, 5.5)
            mount = ('拖链侧' if end > 0 else '非拖链侧') + '滑触线 · 仿真观察机位'
            subject = world(_ORIGIN_X, LASER_BASE / 2 * end, _LASER_Z)
        elif camera in ('C8', 'C9'):
            end = 1 if camera == 'C8' else -1
            wide = world(6, 52 * end, 15)
            medium = world(*beam_medium(camera))
        elif camera in ('C22', 'C23'):
            # Approach from the clear side of the electrical-room leg.
            outer = camera == 'C23'
            wide = world(-40, -40, 17) if outer else world(20, -50, 14)
            medium = world(-15.1 if outer else -8.8, -1.6, 10.15)
        else:
            side = 1 if camera in ('C20', 'C21') else -1
            end = self.sensor.exercise.direction
            # Stacks beside C19 and C21 block a symmetric outboard approach.
            if camera == 'C19':
                wide = world(-6, -51, 28)
                medium = world(-10.2, -6.35, 5.2)
            elif camera == 'C21':
                wide = world(2, 53, 18)
                medium = world(10.2, 6.35, 5.2)
            else:
                wide = world(34 * side, 44 * end, 19)
                medium = world(14.45 * side, 6.55 * end, 5.2)

        if task != 'rail':
            mount = next(device['location'] for device in DEVICES if device['id'] == camera)
            if camera in ('C8', 'C9'):
                from sim2real_gmss_obstacles import optics
                subject = world(*optics(camera)[1])
            else:
                origin, front = product_optics(self.stage, camera)
                subject = tuple(origin + front * 1.66)
        return Shot(feed=self.sensor, wide=wide, target=world(0, 0, 10.2), medium=medium,
                    subject=subject, mount=mount, fov=58., virtual=task == 'rail',
                    frame_both=camera in ('C8', 'C9'))

    def tick(self):
        self.sensor.tick()
        if self._video is self._overview:
            self._overview.tick()

    @property
    def error(self):
        return self.sensor.error or self._video.error

    @property
    def recognition(self):
        return self.sensor.recognition

    @property
    def frames(self):
        return self._video.frames

    @property
    def jpeg_frame(self):
        return self._video.jpeg_frame

    @property
    def resolution(self):
        return self._video.resolution

    def stats(self):
        return self._video.stats()

    def close(self):
        if self._overview:
            self._overview.close()
        self.sensor.close()
        self.stage = None
