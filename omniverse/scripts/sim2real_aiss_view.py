"""Private RTG/STS stage and bounded JPEG-only perception for the AISS workbench."""

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from math import radians, tan
import time

import numpy as np
from PIL import Image
from pxr import Gf, UsdGeom

from sim2real_airs_view import _CameraFeed
from sim2real_airs_camera import PRODUCT_TO_CROP
import sim2real_truck_locks
from sim2real_stage_motion import ROOT


PATH = ROOT + '/SafetyExercise'
LCPS = ('yard-lcps', 'ship-lcps')


def _rgb(jpeg):
    with Image.open(BytesIO(jpeg)) as image:
        return np.asarray(image.convert('RGB'))


def recognize(jpeg, frame, task, camera, feet, operation=None, opposite=None):
    """Only the displayed encoded stream, lens calibration and pick/place mode cross this boundary."""
    rgb = _rgb(jpeg)
    if task == 'people':
        from sim2real_aiss_people import read
        result = read(rgb, camera)
    elif task in LCPS:
        from sim2real_aiss_lcps import read
        result = read(rgb, camera)
    elif camera in ('C3', 'C4', 'C5', 'C6', 'C7'):
        from sim2real_aiss_corners import read
        result = read(rgb, task, camera, feet, operation)
    else:
        from sim2real_aiss_vision import read
        result = read(rgb, task, camera, feet, _rgb(opposite) if opposite else None)
    return dict(result, frame=frame)


def _point(feed, spec):
    eye, aim, up, fov = spec
    view = Gf.Matrix4d().SetLookAt(Gf.Vec3d(*eye), Gf.Vec3d(*aim), Gf.Vec3d(*up))
    feed._pose.Set(view.GetInverse())
    feed._lens.GetFocalLengthAttr().Set(18 / tan(radians(fov / 2)))


class AissView(_CameraFeed):
    # Replacing the full exercise, including lights, takes more redraws than a lens switch.
    _settle_draws = 9

    def __init__(self):
        self._peer = self._opposite = self._worker = self._job = self._scene = self._lane = None
        self.recognition = None
        super().__init__()
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='aiss-vision')

    def select(self, task, camera, feet, sample):
        if self._scene and self._guarded:
            self._scene.restore(self.stage)
        self._guarded = task in LCPS
        self._travel = 0.
        self._last_step = None
        self._reset_feed(camera)
        camera = PRODUCT_TO_CROP.get(camera, camera)
        self._last_frame = self.frames
        self._next_pose = self._next_read = 0.
        self.recognition = self._follow = self._scene = None
        self._generation = object()
        if self.stage.GetPrimAtPath(PATH):
            self.stage.RemovePrim(PATH)
        UsdGeom.Xform.Define(self.stage, PATH)
        self._lane.truck.Set(self._lane.home)
        sim2real_truck_locks.configure(self.stage)
        UsdGeom.PointInstancer.Get(self.stage, ROOT + '/Yard/StackedContainers').GetInvisibleIdsAttr().Clear()
        truck = self.stage.GetPrimAtPath(ROOT + '/Truck')
        truck.GetAttribute('xformOp:rotateZ').Set(180.)
        self._lane.fill.CreateIntensityAttr().Set(0.)
        operation = None
        if task == 'people':
            from sim2real_aiss_people import PeopleScene, optics
            self._scene = PeopleScene(self.stage, PATH, camera, sample)
            spec = optics(camera)
        elif self._guarded:
            from sim2real_aiss_lcps_scene import ClearanceScene
            self._scene = ClearanceScene(self.stage, PATH, camera, sample)
            self._scene.move(0.)
            spec = self._scene.spec
        elif camera in ('C3', 'C4', 'C5', 'C6', 'C7'):
            from sim2real_aiss_corners import CornerScene, optics
            if task == 'pickup':
                operation = 'pick' if sample in ('pick', 'outside') else 'place'
            self._scene = CornerScene(self.stage, PATH, task, camera, feet, sample)
            self._follow = lambda seconds: optics(task, camera, feet, seconds)
            spec = self._follow(0.)
        else:
            from sim2real_aiss_lane import LaneScene
            from sim2real_aiss_vision import optics
            self._scene = LaneScene(self._lane, PATH, task, camera, feet, sample)
            spec = optics(camera, feet)
        self._inputs = task, camera, feet, operation
        if not self._guarded:
            self._scene.move(0.)
        _point(self, spec)
        if task == 'locks':
            other = {'C14': 'C17', 'C17': 'C14', 'C15': 'C16', 'C16': 'C15'}[camera]
            if not self._opposite:
                self._opposite = _CameraFeed(self, 1)
            self._peer = self._opposite
            self._peer._reset_feed(other)
            _point(self._peer, optics(other, feet))
            self._peer.set_active(True)
        elif self._peer:
            self._peer.set_active(False)
            self._peer = None

    def cinema_setup(self, path):
        from sim2real_aiss_cinema import setup
        return setup(self, path, self._camera, self._scene)

    def tick(self):
        if self.closed or self.error:
            return
        now = time.monotonic()
        if self._start is not None and now >= self._next_pose:
            seconds = now - self._start
            self._next_pose = now + 1 / 30
            if self._guarded:
                # Only advance the private model while a recent, complete
                # frame allows it. Hold through alarms, gaps and lens changes.
                if (self._last_step is not None and self.recognition and now < self._valid_until
                        and self.recognition['alarm'] is False and self.jpeg_frame):
                    self._travel += min(.1, now - self._last_step)
                    self._scene.move(self._travel)
                    _point(self, self._scene.spec)
                self._last_step = now
            else:
                self._scene.move(seconds)
                if self._follow:
                    _point(self, self._follow(seconds))
        super().tick()
        if self._peer:
            self._peer.tick()
            if self._peer.error:
                self.error = self._peer.error
                return
        jpeg = self.jpeg_frame
        if self._job and self._job.done():
            job, self._job = self._job, None
            if self._submitted is self._generation and now - self._submitted_at < 1.:
                self.recognition = job.result()
                self._valid_until = self._submitted_at + 1.
        if self.recognition and now >= self._valid_until:
            self.recognition = None
        if not jpeg or self._settling:
            self.recognition = None
        elif self.frames != self._last_frame and not self._job and now >= self._next_read:
            opposite = None
            if (self._peer and not self._peer._settling and self._peer._sample
                    and abs(self._sample[0] - self._peer._sample[0]) <= .35):
                opposite = self._peer.jpeg_frame
            self._submitted, self._submitted_at = self._generation, now
            self._job = self._worker.submit(recognize, jpeg, self.frames, *self._inputs, opposite)
            self._last_frame = self.frames
            self._next_read = now + .1

    def close(self):
        self._peer = self._opposite = None
        if self._worker:
            self._worker.shutdown(wait=False, cancel_futures=True)
            self._worker = None
        self._scene = self._lane = self.recognition = None
        super().close()
