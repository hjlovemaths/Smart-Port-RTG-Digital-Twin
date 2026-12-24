"""Continuous quay-camera render and bounded, frame-indexed CPGS inference."""

from concurrent.futures import ThreadPoolExecutor
import time

from pxr import Gf, UsdGeom

from sim2real_airs_view import _CameraFeed
from sim2real_cpgs import Guidance
from sim2real_cpgs_camera import EYE_Z, FOCAL, LANE_X
from sim2real_cpgs_scene import QuayScene
from sim2real_cpgs_signs import board_center
from sim2real_cpgs_vision import read


class _Driver(_CameraFeed):
    """An eye in the tractor. Look at the fixed panel on this side of STS_08."""

    def __init__(self, owner):
        super().__init__(owner)
        self.fps = self._render_fps = 15

    def _open_scene(self):
        self.stage = self._shared_stage
        self._deck = UsdGeom.Xform.Get(self.stage, '/World/Slot/Deck')
        self._lens = UsdGeom.Camera.Define(self.stage, '/World/DriverCamera')
        self._pose = self._lens.MakeMatrixXform()
        self._lens.CreateHorizontalApertureAttr(36.)
        self._lens.CreateVerticalApertureAttr(20.25)
        self._lens.CreateClippingRangeAttr(Gf.Vec2f(.045, 300.))

    def aim(self, lane, slot):
        side = -1 if LANE_X[lane] < 0 else 1
        self._target = board_center(side)
        # Lean towards the side window. For rear pickup on the right,
        # look over the shoulder from the seat through the quarter window.
        eye_x = -.69 if side == -1 else (-.34 if slot == 'rear' else .19)
        self._eye = Gf.Vec3d(eye_x, 8.10, 1.44)
        self._reset_feed('driver')
        self.follow()

    def follow(self):
        world = self._deck.ComputeLocalToWorldTransform(0.)
        eye = world.Transform(self._eye)
        view = Gf.Matrix4d().SetLookAt(eye, self._target, Gf.Vec3d.ZAxis())
        self._pose.Set(view.GetInverse())
        # Fit the same readable sign at all four lanes; cap the lens
        # during approach so the surrounding structure stays in shot.
        distance = (self._target - eye).GetLength()
        self._lens.CreateFocalLengthAttr().Set(min(69., 36. * distance / 4.35))


class CpgsView(_CameraFeed):
    _settle_draws = 8

    def __init__(self):
        self._worker = self._job = self._quay = self._driver = self._cab = None
        self._settings = self._run = None
        self.recognition = None
        super().__init__()
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='cpgs-vision')

    def _open_scene(self):
        self._quay = QuayScene()
        self.stage = self._quay.stage
        self._lens = UsdGeom.Camera.Define(self.stage, '/World/GuidanceCamera')
        self._pose = self._lens.MakeMatrixXform()
        self._lens.CreateHorizontalApertureAttr(36.)
        self._lens.CreateVerticalApertureAttr(20.25)
        self._lens.CreateFocalLengthAttr(FOCAL)
        self._lens.CreateClippingRangeAttr(Gf.Vec2f(.05, 300.))

    def select(self, lane, truck, slot, mode, run, camera='overhead'):
        settings = lane, truck, slot, mode
        changed = self._settings != settings or run != self._run
        if changed:
            self._settings, self._run = settings, run
            self._select_job(lane, truck, slot)
        if camera == 'driver':
            if not self._cab:
                self._cab = _Driver(self)
            self._driver = self._cab
            self._driver.aim(lane, slot)
            self._driver.set_active(True)
        elif self._driver:
            self._driver.set_active(False)
            self._driver = None

    def _select_job(self, lane, truck, slot):
        self._quay.select(lane, truck, slot)
        eye = Gf.Vec3d(LANE_X[lane], 0., EYE_Z)
        view = Gf.Matrix4d().SetLookAt(eye, eye - Gf.Vec3d(0, 0, 1), Gf.Vec3d(-1, 0, 0))
        self._pose.Set(view.GetInverse())
        self._reset_feed('STS_08')
        self._begin()

    def _begin(self):
        self._guidance = Guidance(*self._settings)
        self._quay.signs.display(None)
        self.recognition = self._origin = None
        self._last_frame = self.frames
        self._next_read = self._next_move = 0.
        self._last_pose = self._guidance.position(0.)
        self._quay.move(*self._last_pose)
        if self._driver:
            self._driver.follow()

    def cinema_setup(self, path):
        from sim2real_cinema import Shot

        self._paused_at = time.monotonic()
        lane = self._settings[0]
        x = LANE_X[lane]
        side = 1 if x > 0 else -1
        if self._driver:
            # The driver's viewpoint has no physical camera. Come up to
            # the open side window from within the lane, never add a mount.
            deck = self._driver._deck.ComputeLocalToWorldTransform(0.)
            window = deck.Transform(Gf.Vec3d(-side * .91, 8.10, 1.44))
            outward = deck.TransformDir(Gf.Vec3d(-side, 0., -.12)).GetNormalized()
            return Shot(self._driver, (x - side * 11., window[1] + 22., 9.),
                        (x, window[1] - 5., 2.), (window[0] - side * 2., window[1] + 4., 2.8),
                        (x, window[1] - 2., 1.6), f'{lane} 车道 · 集卡驾驶室',
                          virtual=True, optics=(window, outward))
        eye, direction = self._quay.lane_lens()
        return Shot(self, (-side * 13., -98., 5.), (-15., 0., 28.),
                    (eye[0] - side * 2.6, eye[1] - .55, eye[2] + .68),
                    (x, 0., 3.9), f'STS_08 联系梁 · {lane} 车道上方', fov=71.,
                    frame_both=True, optics=(eye, direction), medium_min_fov=104.)

    def cinema_finished(self):
        if self._origin is not None:
            self._origin += time.monotonic() - self._paused_at
        self.recognition = None

    def tick(self):
        if self.closed or self.error:
            return
        now = time.monotonic()
        if self._start is not None:
            if self._origin is None:
                self._origin = self._start
            if self._guidance.finished(now - self._origin):
                self._begin()
                self._origin = now
            if now >= self._next_move:
                pose = self._guidance.position(now - self._origin)
                if pose != self._last_pose:
                    self._quay.move(*pose)
                    if self._driver:
                        self._driver.follow()
                    self._last_pose = pose
                self._next_move = now + 1 / 30
        super().tick()
        # The overhead JPEG remains the only measurement input in both views.
        jpeg = super().jpeg_frame
        if self._job and self._job.done():
            job, self._job = self._job, None
            if self._submitted is self._guidance and now - self._submitted_at < .8:
                self.recognition = self._guidance.update(job.result(), self._submitted_at - self._origin)
                self._valid_until = self._submitted_at + .8
        if not jpeg or self._settling or (self.recognition and now >= self._valid_until):
            self.recognition = None
        self._quay.signs.display(self.recognition)
        if self._driver and self.recognition:
            self._driver.tick()
            if self._driver.error:
                self.error = self._driver.error
        if (jpeg and not self._settling and self._origin is not None and self._job is None
                and self.frames != self._last_frame and now >= self._next_read):
            # Only the matching stream JPEG, its frame number and slot type
            # cross to the worker. The Kit thread owns the USD and controller.
            self._submitted, self._submitted_at = self._guidance, now
            self._job = self._worker.submit(read, jpeg, self.frames, self._guidance.slot)
            self._last_frame = self.frames
            self._next_read = now + .07

    @property
    def video_frames(self):
        return self._driver.frames if self._driver else self.frames

    @property
    def video_size(self):
        return self._driver.resolution if self._driver else self.resolution

    @property
    def jpeg_frame(self):
        if self._driver:
            return self._driver.jpeg_frame if not self._driver._settling else None
        return super().jpeg_frame

    def stats(self):
        return self._driver.stats() if self._driver else super().stats()

    def close(self):
        self._driver = self._cab = None
        if self._worker:
            self._worker.shutdown(wait=False, cancel_futures=True)
            self._worker = None
        if self._quay:
            self._quay.crane.close()
            self._quay = None
        super().close()
