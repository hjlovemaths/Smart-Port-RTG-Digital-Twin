"""Single-lens camera tours in the private Sim2Real stage, in ROOT-local metres."""

from dataclasses import dataclass
from math import atan, degrees, exp, log, radians, tan

from pxr import Gf, Sdf, Usd, UsdGeom

from rtg_product_model import DROP, MOUNTS, add_product_camera, camera_model
from sim2real_stage_motion import RIG, ROOT
from sim2real_stream_view import Sim2RealStreamView


PATH = ROOT + '/CameraTour'
UP = Gf.Vec3d.ZAxis()
ORBIT_START = .95
ORBIT_END = 3.9
DURATION = 5.0


@dataclass(frozen=True)
class Shot:
    feed: object
    wide: tuple
    target: tuple
    medium: tuple
    subject: tuple
    mount: str
    fov: float = 58.
    half: float = 3.029
    virtual: bool = False
    frame_both: bool = False
    # A native CAD lens can have a different pose from its rectified video.
    optics: tuple | None = None
    installed: bool = False
    medium_min_fov: float = 55.


def _ease(t):
    t = max(0., min(t, 1.))
    return t * t * (3 - 2 * t)


def _orbit(start, end, t):
    # Rotate around the lens, dollying at a steady relative magnification.
    rotation = Gf.Rotation(start, end)
    arc = Gf.Rotation(rotation.GetAxis(), rotation.GetAngle() * t)
    radius = start.GetLength() * exp(log(end.GetLength() / start.GetLength()) * t)
    return arc.TransformDir(start.GetNormalized()) * radius


class CameraPath:
    def __init__(self, shot, pose):
        self.shot = shot
        self.origin = pose.ExtractTranslation()
        self.front = -pose.GetRow3(2)
        camera = shot.feed._camera
        if shot.optics:
            self.origin, self.front = shot.optics
        elif camera in MOUNTS:
            self.origin, self.front = product_optics(shot.feed.stage, camera, shot.half)
        self.wide = Gf.Vec3d(*shot.wide) - self.origin
        self.medium = Gf.Vec3d(*shot.medium) - self.origin
        # Frame both the housing and the first part of the viewing direction.
        a = -self.medium.GetNormalized()
        b = (Gf.Vec3d(*shot.subject) - Gf.Vec3d(*shot.medium)).GetNormalized()
        forward = (a + b if shot.frame_both else a * .65 + b * .35).GetNormalized()
        self.offset = self.medium + forward * self.medium.GetLength()
        up = Gf.Cross(Gf.Cross(forward, UP), forward).GetNormalized()
        right = Gf.Cross(forward, up)
        extent = max(max(abs(Gf.Dot(v, right)), abs(Gf.Dot(v, up)) * 16 / 9)
                     / max(.1, Gf.Dot(v, forward)) for v in (a, b))
        limit, margin = (104., 1.32) if shot.frame_both else (80., 1.18)
        self.fov = min(limit, max(shot.medium_min_fov, degrees(2 * atan(extent * margin))))

    def sample(self, seconds):
        # Hold the medium composition until the calibrated feed is ready.
        t = _ease((seconds - ORBIT_START) / (ORBIT_END - ORBIT_START))
        delta = _orbit(self.wide, self.medium, t)
        wide_offset = (Gf.Vec3d(*self.shot.target) - self.origin) / self.wide.GetLength()
        offset = (wide_offset * (1-t) + self.offset * (t / self.medium.GetLength())) * delta.GetLength()
        fov = self.shot.fov + (self.fov - self.shot.fov) * t
        view = Gf.Matrix4d(1).SetLookAt(self.origin + delta, self.origin + offset, UP)
        focal = 18. / tan(radians(fov / 2))
        x, y, z = view.Transform(self.origin)
        marker = (.5 - x * focal / (36 * z), .5 + y * focal / (20.25 * z))
        return view.GetInverse(), focal, marker


def spreader_offset(camera, half):
    end = 1 if MOUNTS[camera].point[1] > 0 else -1
    return Gf.Matrix4d(1.).SetTranslate(Gf.Vec3d(0., end * (half - 6.096), DROP))


def _placement(stage, camera, half):
    """Transform Product coordinates, undoing the display-only 5 m drop."""
    rig = PATH + '/HoistRig' if stage.GetPrimAtPath(PATH + '/HoistRig') else RIG
    matrix = Gf.Matrix4d(1.)
    if camera in ('C4', 'C5', 'C6', 'C7'):
        matrix = spreader_offset(camera, half)
        matrix *= UsdGeom.Xformable(stage.GetPrimAtPath(rig + '/Spreader')).GetLocalTransformation()
    elif camera in ('C1', 'C2', 'C3'):
        matrix = UsdGeom.Xformable(stage.GetPrimAtPath(rig + '/Trolley')).GetLocalTransformation()
    return matrix * UsdGeom.Xformable(stage.GetPrimAtPath(rig)).GetLocalTransformation()


def product_optics(stage, camera, half=3.029):
    mount = MOUNTS[camera]
    matrix = _placement(stage, camera, half)
    tilt = Gf.Rotation(Gf.Vec3d.YAxis(), mount.tilt)
    direction = Gf.Rotation(UP, mount.yaw).TransformDir(tilt.TransformDir(Gf.Vec3d.XAxis()))
    # The front of the Eye or Glass mesh in Product housing coordinates.
    depth = {'Dome': .0445, 'Wide': .097, 'Zoom': .111}[camera_model(camera)]
    return matrix.Transform(Gf.Vec3d(*mount.point) + depth * direction), matrix.TransformDir(direction)


def beam_medium(camera):
    """Look past the beam edge to frame both the complete camera and the lane below."""
    x, y, z = MOUNTS[camera].point
    return x + .9, y + (2.2 if y > 0 else -2.2), z + .85


class CameraTour:
    """Own only the introductory frames. Never submit an observer frame to a reader."""

    def __init__(self, view):
        self.view = view
        self.stage = stage = view.stage
        self.layer = Sdf.Layer.CreateAnonymous('camera_tour.usda')
        stage.GetSessionLayer().subLayerPaths.insert(0, self.layer.identifier)
        self.feed = None
        self.seconds = 0.
        self.previous = None
        try:
            with Usd.EditContext(stage, self.layer):
                UsdGeom.Xform.Define(stage, PATH)
                self.shot = view.cinema_setup(PATH)
                feed = self.shot.feed
                self.pose = feed._pose.Get()
                self.focal = feed._lens.GetFocalLengthAttr().Get()
                self.path = CameraPath(self.shot, self.pose)
                camera = feed._camera
                if camera in MOUNTS and not self.shot.installed:
                    devices = add_product_camera(stage, PATH, camera)
                    UsdGeom.Xformable(devices).AddTransformOp().Set(_placement(stage, camera, self.shot.half))
            self.feed = feed
            feed._reset_feed(feed._camera)
            self._move()
        except Exception:
            self.restore()
            raise

    def _move(self):
        pose, focal, self.marker = self.path.sample(self.seconds)
        self.feed._pose.Set(pose)
        self.feed._lens.GetFocalLengthAttr().Set(focal)

    def state(self):
        t = self.seconds
        phase = 'handoff' if not self.layer or t >= DURATION - .4 else 'medium' if t >= 3.2 else 'wide'
        return dict(phase=phase, mount=self.shot.mount, progress=min(1., round(t / DURATION, 4)),
                    marker=self.marker, virtual=self.shot.virtual)

    def tick(self, now):
        if self.layer is None:
            # The calibrated feed has its own redraw barrier. Keep the last exterior frame
            # published until a clean frame is available for the browser dissolve.
            self.view.tick()
            return bool(self.view.jpeg_frame)
        feed = self.feed
        if feed.jpeg_frame:
            if self.previous is not None:
                self.seconds += min(.12, max(0., now - self.previous))
            self.previous = now
            if self.seconds >= DURATION:
                self.restore()
                return False
            if ORBIT_START < self.seconds < ORBIT_END + .12:
                self._move()
        # Bypass the exercise clock and its JPEG readers during the camera move.
        # Only the primary feed can create the shared Hydra engine. A driver
        # or spreader corner can be the first camera selected in the session.
        owner = getattr(feed, '_parent', None)
        if owner is not None and owner._engine is None:
            Sim2RealStreamView.tick(owner)
            if owner.error:
                raise RuntimeError(owner.error)
            if owner._engine is None:
                return False
        before = feed.frames
        Sim2RealStreamView.tick(feed, capture_time=feed._clock() if hasattr(feed, '_clock') else now)
        if feed.error:
            raise RuntimeError(feed.error)
        # AMLS publishes its own sequence for single and composite feeds.
        if feed.frames != before and feed.jpeg_frame and hasattr(self.view, 'cinema_frame'):
            self.view.cinema_frame(feed.jpeg_frame)
        return False

    def restore(self):
        if self.layer is None:
            return
        self.stage.GetSessionLayer().subLayerPaths.remove(self.layer.identifier)
        self.layer = None
        if self.feed:
            self.feed._pose.Set(self.pose)
            self.feed._lens.GetFocalLengthAttr().Set(self.focal)
            self.feed._reset_feed(self.feed._camera)
            if hasattr(self.view, 'cinema_finished'):
                self.view.cinema_finished()
