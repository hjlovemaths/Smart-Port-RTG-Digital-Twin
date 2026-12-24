"""Private RTX feeds. All camera readers consume completed JPEGs only."""

from concurrent.futures import ThreadPoolExecutor
import time

from pxr import Gf, UsdGeom

from sim2real_airs_camera import DOOR_ENDS, PRODUCT_TO_CROP, optics
from sim2real_airs_scene import AirsLane, displacement
from sim2real_stage_motion import ROOT
from sim2real_stream_view import Sim2RealStreamView


class _CameraFeed(Sim2RealStreamView):
    _camera_root = ROOT + '/Cameras'
    _settle_draws = 5
    _rtx_settings = {'post:aa:op': 'fxaa', 'post:motionblur:enabled': False}

    def __init__(self, owner=None, index=0, *, overlap_capture=False):
        self._index = index
        self._shared_stage = owner.stage if owner else None
        self._subscription = self._start = None
        self._draws = 0
        self._settling = True
        super().__init__((960, 540) if owner else (1600, 900), 6 if owner else 15,
                         shared_view=owner, overlap_capture=overlap_capture)

    def _open_scene(self):
        if self._shared_stage:
            self.stage = self._shared_stage
        else:
            self._lane = AirsLane()
            self.stage = self._lane.stage
        self._lens = UsdGeom.Camera.Define(self.stage, self._camera_root + '/Airs' + str(self._index))
        self._pose = self._lens.MakeMatrixXform()
        self._lens.CreateHorizontalApertureAttr(36.)
        self._lens.CreateVerticalApertureAttr(36. * 9 / 16)
        self._lens.CreateClippingRangeAttr(Gf.Vec2f(.05, 2000.))

    def _aim(self, camera, half_length):
        view, focal = optics(PRODUCT_TO_CROP.get(camera, camera), half_length)
        self._pose.Set(Gf.Matrix4d(view.tolist()).GetInverse())
        self._lens.CreateFocalLengthAttr().Set(focal)
        self._reset_feed(camera)

    def _reset_feed(self, camera):
        self._captures.clear()
        self._camera = self._requested_camera = camera
        self._draws = 0
        self._settling = True
        self._sample = self._start = None

    def _drawn(self, _event):
        self._draws += 1

    def _capture_due(self, now):
        if self._subscription is None:
            from carb.eventdispatcher import get_eventdispatcher
            from omni.kit.hydra_texture import GLOBAL_EVENT_DRAWABLE_CHANGED

            self._subscription = get_eventdispatcher().observe_event(
                observer_name=self._texture_name, event_name=GLOBAL_EVENT_DRAWABLE_CHANGED,
                filter=self._texture.get_event_key(), on_event=self._drawn)
            product = self.stage.GetPrimAtPath(self._texture.get_render_product_path())
            if product:
                for key, value in self._rtx_settings.items():
                    attr = product.GetAttribute('omni:rtx:' + key)
                    if attr:
                        attr.Set(value)
        if self._settling:
            self._sample = None
            if self._draws < self._settle_draws:
                return False
            self._settling = False
            self._start = now
        return super()._capture_due(now)

    def close(self):
        self._subscription = self._shared_stage = None
        super().close()


class AirsView(_CameraFeed):
    def __init__(self):
        self._lane = self._worker = self._job = None
        self._others = []
        self.recognition = None
        super().__init__()
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='airs-vision')

    def cinema_setup(self, path):
        from sim2real_airs_cinema import shot
        return shot(self, self._lane, self._task, self._camera)

    def select(self, task, camera, feet, sample, direction=None, angle=0, cycle=True):
        self._task = task
        self._door = task == 'door'
        if self._door:
            from sim2real_airs_door import DoorReader, door_motion
            direction = 'right' if direction == 'left' else 'left'
            _, initial, _ = door_motion(0., angle, cycle, False, False)
        else:
            initial = 0
        self._lane.select(task, camera, feet, sample, direction, initial)
        self._aim(camera, self._lane.half_length)
        self._last_frame = self.frames
        self._next_read = self._next_pose = 0.
        self._delta = self.recognition = None
        if self._door:
            self._peak, self._cycle = angle, cycle
            self._halted = self._confirmed = False
            self._pass = None
            self._lane.move(-2.8)
            self._reader = DoorReader(camera, calibration=PRODUCT_TO_CROP)
            corners = [c for c in DOOR_ENDS if c != camera]
            while len(self._others) < len(corners):
                self._others.append(_CameraFeed(self, 1 + len(self._others)))
            for feed, cam in zip(self._others, corners):
                feed._aim(cam, self._lane.half_length)
                feed.set_active(True)
        else:
            from sim2real_airs_ocr import Reader
            for feed in self._others:
                feed.set_active(False)
            self._reader = Reader(task, camera)

    def _door_motion(self, now):
        from sim2real_airs_door import door_motion
        if self._pass is None:
            self._pass = now
        delta, angle, phase = door_motion(now - self._pass, self._peak, self._cycle,
                                          self._halted, self._confirmed)
        if phase == 'next':
            self._pass = now
            self._confirmed = False
        if now >= self._next_pose:
            self._next_pose = now + 1 / 30
            if self._delta != delta:
                self._lane.move(delta)
                self._delta = delta
            self._lane.leaf.set_angle(angle)
        if phase != 'inspect':
            self.recognition = None
            return False
        return True

    def tick(self):
        if self.closed or self.error:
            return
        now = time.monotonic()
        inspect = True
        if self._door:
            inspect = self._start is not None and self._door_motion(now)
        elif self._start is not None:
            delta = displacement(now - self._start + 2.)
            if delta != self._delta:
                self._lane.move(delta)
                self._delta = delta
        super().tick()
        for feed in self._others if self._door else ():
            feed.tick()
            if feed.error:
                self.error = feed.error
                return
        jpeg = self.jpeg_frame
        if self._job and self._job.done():
            job, self._job = self._job, None
            if self._submitted is self._reader and inspect:
                self.recognition = job.result()
                if self._door:
                    self._confirmed = self.recognition['angle'] is not None
                    self._halted |= self.recognition['alarm']
                    self.recognition['stopped'] = self._halted
        if not inspect or not jpeg or self._settling:
            self.recognition = None
        elif not self._job and self.frames != self._last_frame and now >= self._next_read:
            self._submitted = self._reader
            if self._door:
                # Snapshot this update only; late or stale feeds must never
                # supply an angle after the door has moved or a camera changed.
                others = {f._camera: f.jpeg_frame for f in self._others
                          if f._sample and now - f._sample[0] < .45 and not f._settling}
                self._job = self._worker.submit(self._reader.read, jpeg, self.frames, others)
            else:
                self._job = self._worker.submit(self._reader.read, jpeg, self.frames)
            self._last_frame = self.frames
            self._next_read = now + (.07 if self._door else .18)

    def close(self):
        self._others.clear()
        self.recognition = None
        if self._worker:
            self._worker.shutdown(wait=False, cancel_futures=True)
            self._worker = None
        self._lane = None
        super().close()
