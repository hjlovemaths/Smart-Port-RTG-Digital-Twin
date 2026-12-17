"""Session-local MSPS exercise and projected annotations on the Waisi 4C rig."""

import time

from pxr import Gf, Sdf, UsdGeom, Vt

from rtg_product_model import MOUNTS
from sim2real_airs_view import _CameraFeed
from sim2real_msps_bay import BayCamera, VIEW_WIDTH
from sim2real_msps_motion import Exercise, PERIOD
from sim2real_stage_motion import MOTION, RIG
from sim2real_stream_view import Sim2RealStreamView


class PositionRig:
    def __init__(self, stage):
        # The grab take moves the load as well. Leave its container parked
        # and drive the unloaded operating model in this context only.
        stage.MuteLayer(MOTION.as_posix())
        rig = stage.GetPrimAtPath(RIG)
        self.travel = UsdGeom.Xformable(rig).AddTransformOp(opSuffix='msps')
        self.slide = UsdGeom.Xformable(rig.GetChild('Trolley')).AddTranslateOp(opSuffix='msps')
        spreader = rig.GetChild('Spreader')
        self.datum = spreader.GetAttribute('smartPort:contactDatum').Get()
        self.lift = UsdGeom.Xformable(spreader).AddTranslateOp(opSuffix='msps')
        ropes = UsdGeom.Mesh(rig.GetChild('Ropes'))
        self.points = ropes.GetPointsAttr()
        self.extent = ropes.GetExtentAttr()
        self.cables = self.points.Get()
        low, high = self.extent.Get()
        self.split = (low[2] + high[2]) / 2
        ropes.GetNormalsAttr().Block()
        self.previous = None

    def move(self, gantry, trolley, hoist, offset, heading):
        matrix = Gf.Matrix4d().SetRotate(Gf.Rotation(Gf.Vec3d.ZAxis(), heading))
        matrix.SetTranslateOnly(Gf.Vec3d(offset, gantry, 0))
        with Sdf.ChangeBlock():
            self.travel.Set(matrix)
            if self.previous != (trolley, hoist):
                slide = Gf.Vec3d(trolley - self.datum[0], 0, 0)
                lift = slide + Gf.Vec3d(0, 0, hoist - self.datum[2])
                self.slide.Set(slide)
                self.lift.Set(lift)
                top, bottom = Gf.Vec3f(slide), Gf.Vec3f(lift)
                cable = Vt.Vec3fArray([p + (top if p[2] > self.split else bottom) for p in self.cables])
                self.points.Set(cable)
                self.extent.Set(UsdGeom.PointBased.ComputeExtent(cable))
                self.previous = trolley, hoist
        return matrix


def lens(exercise, matrix, camera):
    """All camera/overlay coordinates are in the Sim2Real site's local frame."""
    mode = exercise.task if camera == 'auto' else camera
    up = Gf.Vec3d.ZAxis()
    x, y, z = (exercise.pose[k] for k in ('trolley', 'gantry', 'hoist'))
    if mode == 'antenna':
        target = matrix.Transform(Gf.Vec3d(*MOUNTS['RTK1'].point)) - Gf.Vec3d(0, 0, .42)
        eye, focal = target + Gf.Vec3d(1.41, 2.01, .85), 35.
    elif mode == 'assist':
        lane = exercise.bay_camera
        eye, target = (lane.x, y, 6.1), (lane.x, y, lane.z)
        focal = 36. * (eye[2] - lane.z) / VIEW_WIDTH
        up = Gf.Vec3d.XAxis()
    elif mode == 'trolley':
        eye, target, focal = (3, -14., 34.), (1, 0, 19.8), 26.
    elif mode == 'hoist':
        eye, target, focal = (x + 6.8, -19., 12.), (x, 0, 12.5), 23.
    elif mode == 'gantry':
        eye, target, focal = (-16., y - 34., 33.), (0, y, 11.5), 26.
    else:
        eye, target, focal = (-26., -44., 35.), (0, 0, 9.), 26.
    view = Gf.Matrix4d().SetLookAt(Gf.Vec3d(*eye), Gf.Vec3d(*target), up)
    pins = {}

    def project(key, p):
        u, v, depth = view.Transform(p)
        if depth >= -.05:
            return
        a, b = .5 - focal * u / (36 * depth), .5 + focal * v / (20.25 * depth)
        if .035 < a < .965 and .055 < b < .96:
            pins[key] = [round(a, 5), round(b, 5)]

    if mode == 'assist':
        # The box follows the detected text, not a list of target stations.
        reading = exercise.result
        project(str(reading['bay']), Gf.Vec3d(lane.x, y - reading['bayDelta'], lane.z))
    elif mode != 'antenna':
        if exercise.axis == 'gantry':
            for key in ('RTK1', 'RTK2'):
                project(key, matrix.Transform(Gf.Vec3d(*MOUNTS[key].point)))
        elif exercise.axis == 'trolley':
            project('trolley', matrix.Transform(Gf.Vec3d(x, 0, 21.4)))
        else:
            project('hoist', matrix.Transform(Gf.Vec3d(x, 0, z + .75)))
    return view.GetInverse(), focal, pins


class MspsView(_CameraFeed):
    def _open_scene(self):
        Sim2RealStreamView._open_scene(self)
        self._lens.CreateVerticalApertureAttr(20.25)
        self.rig = PositionRig(self.stage)
        self.exercise = Exercise(BayCamera(self.stage))
        self.position = self._previous_pose = None

    def select(self, task, target, signal, paused, run, camera):
        self.exercise.configure(task, target, signal, paused, run)
        self.camera_mode = camera
        self._previous_pose = None
        self._render()
        self._reset_feed(task + '-' + camera)
        self._last_step = None

    def _render(self):
        pose = self.exercise.pose
        if self._previous_pose != pose:
            matrix = self.rig.move(**pose)
            camera, focal, self._pins = lens(self.exercise, matrix, self.camera_mode)
            self._pose.Set(camera)
            self._lens.GetFocalLengthAttr().Set(focal)
            self._previous_pose = pose.copy()
        self.position = dict(self.exercise.result, pins=self._pins)

    def tick(self):
        now = time.monotonic()
        if self._settling or self.exercise.paused or self._last_step is None:
            self._last_step = now
        elif now - self._last_step >= PERIOD:
            # Keep every 100 ms observation in the plot even when the browser
            # polls more slowly. Avoid fast-forwarding through a renderer stall.
            steps = int((now - self._last_step) / PERIOD)
            self._last_step = now if steps > 5 else self._last_step + steps * PERIOD
            for _ in range(min(steps, 5)):
                self.exercise.advance()
            self._render()
        super().tick()
