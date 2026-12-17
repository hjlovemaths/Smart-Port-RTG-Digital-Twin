"""Studio lighting and a bounded orbit rig for the private product stage."""

from math import cos, radians, sin
import time

from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdShade

from role_viewport import next_capture_deadline
from rtg_product_catalog import DEVICES
from rtg_product_model import build_model, DEVICE_VIEWS, RIG
from sim2real_stream_view import Sim2RealStreamView, restore_idle_rendering, shorten_idle_rendering as _shorten_idle_rendering


# (pivot in metres, azimuth, elevation, distance). The marker can be on the
# surface of an assembly even when its best orbit centre lies inside it.
PRESETS = {
    'overview': ((0, 0, 8.8), -123, 13, 65),
    'trolley': ((1.1, 0, 19.45), -60, -42, 15),
    'spreader': ((1.1, 0, 9.98), 9, 26, 9),
    'electrical': ((-11.5, 0, 5.6), 20, 0, 22),
    'power': ((11.5, 0, 4.6), 162, 0, 18),
    'beam': ((0, 0, 19), -68, 18, 38),
    'wheels': ((0, 0, 2.5), -68, 12, 39),
}
ANCHORS = {
    'beam': (-8.3, -3, 19.9), 'trolley': (1.1, -2.7, 20.8),
    'spreader': (1.1, -3, 10), 'electrical': (-12, -.5, 7.3),
    'power': (12, -.5, 7.3), 'wheels': (-12, -4.4, 1.3),
}
UP = Gf.Vec3d(0, 0, 1)
RESOLUTION = (2560, 1440)
TARGET_FPS = 30
RENDER_SETTINGS = {
    'post:aa:op': 'dlss',
    'post:dlss:execMode': 'performance',
    'post:aa:sharpness': .6,
    'dlss:frameGeneration': False,
    'rt:directLighting:samples': 1,
    'rt:indirectdiffuse:maxBounces': 1,
    'reflections:halfResolution': True,
    'rt:refractions:maxBounces': 1,
    'rt:reflections:roughnessCacheThreshold': .16,
    'rt:refractions:depthCorrection': False,
    'reflections:giInReflections': False,
    'post:motionblur:enabled': False,
    'post:dof:overrideEnabled': True,
    'post:dof:enabled': False,
    'background:source:type': 'color',
    'background:source:color': Gf.Vec3f(.005, .007, .012),
}


def studio(stage):
    # A continuous floor and curved perimeter leave no hard horizon in the
    # reflections. All shading and lighting remain outside the referenced RTG.
    surface = UsdGeom.Mesh.Define(stage, '/Studio/Cove')
    rings = [(85, -.001, 0)] + [(85 + 24*sin(a), 24*(1-cos(a)), a)
                                for a in map(radians, range(5, 91, 5))] + [(109, 140, radians(90))]
    segments = 96
    angles = [radians(i * 360 / segments) for i in range(segments)]
    surface.CreatePointsAttr([(r*cos(a), r*sin(a), z) for r, z, _ in rings for a in angles])
    surface.CreateNormalsAttr([(-cos(a)*sin(s), -sin(a)*sin(s), cos(s)) for _, _, s in rings for a in angles])
    surface.SetNormalsInterpolation('vertex')
    indices = list(range(segments))
    for ring in range(len(rings) - 1):
        for i in range(segments):
            p = ring * segments + i
            q = ring * segments + (i + 1) % segments
            indices.extend((p, p + segments, q + segments, q))
    surface.CreateFaceVertexCountsAttr([segments] + [4] * (segments * (len(rings) - 1)))
    surface.CreateFaceVertexIndicesAttr(indices)
    surface.CreateSubdivisionSchemeAttr('none')
    material = UsdShade.Material.Define(stage, '/Studio/Graphite')
    shader = UsdShade.Shader.Define(stage, '/Studio/Graphite/Surface')
    shader.CreateIdAttr('UsdPreviewSurface')
    shader.CreateInput('diffuseColor', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(.067, .075, .094))
    shader.CreateInput('metallic', Sdf.ValueTypeNames.Float).Set(.34)
    shader.CreateInput('roughness', Sdf.ValueTypeNames.Float).Set(.09)
    material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), 'surface')
    UsdShade.MaterialBindingAPI.Apply(surface.GetPrim()).Bind(material)
    for name, origin, size, color, intensity in (
        ('Key', (-24, -21, 32), (17, 12), (1., .94, .85), 12500),
        ('Rim', (16, 14, 29), (18, 5), (.69, .82, 1.), 23000),
        ('Top', (0, 0, 35), (22, 8), (.94, .97, 1.), 7600),
        ('Fill', (21, -22, 15), (12, 14), (.74, .86, 1.), 4900),
        ('Low', (-8, -15, 6), (18, 3), (.94, .97, 1.), 5500),
    ):
        light = UsdLux.RectLight.Define(stage, '/Studio/' + name)
        light.CreateWidthAttr(size[0])
        light.CreateHeightAttr(size[1])
        light.CreateIntensityAttr(intensity)
        light.CreateSpecularAttr(.28 if name != 'Low' else .12)
        light.CreateColorAttr(Gf.Vec3f(*color))
        axis = UP if name != 'Top' else Gf.Vec3d(0, 1, 0)
        pose = Gf.Matrix4d().SetLookAt(Gf.Vec3d(*origin), Gf.Vec3d(0, 0, 7), axis).GetInverse()
        light.AddTransformOp().Set(pose)
    ambient = UsdLux.DomeLight.Define(stage, '/Studio/Ambient')
    ambient.CreateColorAttr(Gf.Vec3f(.76, .84, 1.))
    ambient.CreateSpecularAttr(.16)
    return ambient.CreateIntensityAttr(410.)


class ProductView(Sim2RealStreamView):
    def __init__(self):
        self._goal = self._current = self._start = None
        self._changed = self._idle_at = 0.
        self._focus = ''
        self._solo = None
        self._soft = self._configured = False
        self._draws = 0
        self._last_capture_draw = 0
        self._subscription = None
        self._idle_override = None
        self.pins = {}
        self._capture_after = 0.
        # Allow the asynchronous renderer some headroom for readback jitter.
        super().__init__(RESOLUTION, TARGET_FPS, overlap_capture=True, render_fps=36)
        self._idle_override = _shorten_idle_rendering()

    def _open_scene(self):
        self.stage = stage = Usd.Stage.CreateInMemory('rtg_product.usda')
        self.targets = build_model(stage)
        self._ambient = studio(stage)
        lamp = UsdLux.SphereLight.Define(stage, '/Studio/Inspection')
        lamp.CreateRadiusAttr(.1)
        self._lamp_position = lamp.AddTranslateOp()
        self._lamp = lamp.CreateIntensityAttr(0.)
        self._lens = UsdGeom.Camera.Define(stage, '/Studio/Orbit')
        self._pose = self._lens.AddTransformOp()
        self._lens.CreateHorizontalApertureAttr(36.)
        self._lens.CreateVerticalApertureAttr(20.25)
        self._lens.CreateClippingRangeAttr(Gf.Vec2f(.015, 350.))
        self._focal = self._lens.CreateFocalLengthAttr(36.)
        self.select({'focus': 'overview'})

    def select(self, data):
        focus = data['focus']
        zoom = data.get('zoom', 1)
        if focus in PRESETS:
            pivot, yaw, pitch, radius = PRESETS[focus]
        else:
            pivot = self.targets[focus]
            yaw, pitch, radius = DEVICE_VIEWS[focus]
            if focus in ('RTK1', 'RTK2'):
                # Frame the full mast initially, then orbit the radome for
                # close inspection. Beam markers stay at the antenna head.
                x, y, z = pivot
                pivot = (x, y, z - .42 * max(0., min(1., 2. - zoom)))
        yaw, pitch = data.get('yaw', yaw), data.get('pitch', pitch)
        # Keep the spreader camera inside the legs, and the overview in the
        # studio. Once at the limit, zoom out optically instead of crossing it.
        distance = radius / zoom
        limit = 9.5 if focus == 'spreader' else 82.
        fit = data.get('fit', 1) * min(1., limit/distance)
        if focus == 'spreader':
            fit *= .43
        goal = (*pivot, yaw, pitch, min(distance, limit), fit)
        soft = data.get('soft', False)
        solo = focus if data.get('solo') else None
        if goal == self._goal and soft == self._soft and self._focus == focus and solo == self._solo:
            return
        if solo != self._solo:
            # Keep the selected device at its real pivot. Its bracket and
            # housing can now be inspected even from the mounting side.
            for path, visible in [(RIG, not solo)] + [
                    ('/World/Devices/' + key, not solo or key == solo) for key in self.targets]:
                imageable = UsdGeom.Imageable(self.stage.GetPrimAtPath(path))
                imageable.GetVisibilityAttr().Set('inherited' if visible else 'invisible')
            self._solo = solo
        if soft != self._soft:
            self._ambient.Set(1000. if soft else 410.)
            self._soft = soft
        self.angles = dict(yaw=yaw, pitch=pitch)
        # Resolve the previous interpolation before replacing it. Orbit
        # commands can arrive on every update of a busy Kit main loop.
        now = time.perf_counter()
        if self._current is not None and self._stable_frame is None:
            self._move(now)
        self._start = self._current
        self._changed = now
        self._duration = .85 if focus != self._focus else .16
        self._focus, self._goal = focus, goal
        self._camera = self._requested_camera = focus
        self._stable_frame = None
        if self._start is None:
            self._move(now)

    @property
    def settled(self):
        # The render graph and the capture callback lag the camera. Show
        # leader lines only after the new pose has reached the browser.
        return (self._stable_frame is not None and self.frames >= self._stable_frame + 5
                and self._draws >= self._stable_draw + 8)

    def _move(self, now):
        previous = self._current
        t = min(1., (now - self._changed) / self._duration)
        if self._start is None or t >= 1.:
            self._current = self._goal
            self._stable_frame = self.frames
            self._stable_draw = self._draws
            self._idle_at = time.monotonic() + 1.
        else:
            # Always orbit by the shorter arc, even across the 0/360 seam.
            delta = [b-a for a, b in zip(self._start, self._goal)]
            delta[3] = (delta[3] + 180) % 360 - 180
            weight = t*t*(3-2*t) if self._duration > .5 else 1 - (1-t)**3
            self._current = tuple(a + weight*d for a, d in zip(self._start, delta))
        x, y, z, yaw, pitch, radius, fit = self._current
        h, v = radians(yaw), radians(pitch)
        eye = Gf.Vec3d(x + radius*cos(v)*cos(h), y + radius*cos(v)*sin(h), max(.12, z + radius*sin(v)))
        view = Gf.Matrix4d().SetLookAt(eye, Gf.Vec3d(x, y, z), UP)
        with Sdf.ChangeBlock():
            self._pose.Set(view.GetInverse())
            if radius < 3.:
                self._lamp_position.Set(eye + Gf.Vec3d(-sin(h)*.24, cos(h)*.24, .16))
            if previous is None or (previous[5] < 3.) != (radius < 3.):
                self._lamp.Set(16500. if radius < 3. else 0.)
            if previous is None or previous[6] != fit:
                self._focal.Set(36. * fit)
        if self._stable_frame is not None:
            self.pins = self._project(view, fit)

    def _project(self, view, fit):
        points = ANCHORS if self._focus == 'overview' else {
            d['id']: self.targets[d['id']] for d in DEVICES if d['region'] == self._focus
        }
        pins = {}
        for name, position in points.items():
            x, y, z = view.Transform(Gf.Vec3d(*position))
            if z < -.015:
                pins[name] = (round(.5 - fit*x/z, 6), round(.5 + fit*y/z * 16/9, 6))
        return pins

    def tick(self):
        if self._stable_frame is None:
            self._move(time.perf_counter())
        super().tick()

    def _drawn(self, _event):
        self._draws += 1

    def stats(self):
        return {'resolution': self.resolution, 'target_fps': self.fps,
                'draws': self._draws, 'frames': self.frames}

    def _capture_due(self, now):
        if self._subscription is None:
            from carb.eventdispatcher import get_eventdispatcher
            from omni.kit.hydra_texture import GLOBAL_EVENT_DRAWABLE_CHANGED

            self._subscription = get_eventdispatcher().observe_event(
                observer_name=self._texture_name, event_name=GLOBAL_EVENT_DRAWABLE_CHANGED,
                filter=self._texture.get_event_key(), on_event=self._drawn)
        if not self._configured:
            product = self.stage.GetPrimAtPath(self._texture.get_render_product_path())
            if product and product.GetAttribute('omni:rtx:post:dlss:execMode'):
                with Usd.EditContext(self.stage, self.stage.GetSessionLayer()), Sdf.ChangeBlock():
                    for key, value in RENDER_SETTINGS.items():
                        attr = product.GetAttribute('omni:rtx:' + key)
                        if attr:
                            attr.Set(value)
                self._configured = True
        if self._draws == self._last_capture_draw:
            return False
        if self.settled and now >= self._idle_at and self._sample and now - self._sample[0] < .45:
            return False
        # Anchor the 30 Hz output clock to the first draw, not the last
        # tick. Never re-encode a stale drawable to fill a missed slot.
        current = time.perf_counter()
        if current < self._capture_after:
            return False
        self._capture_after = next_capture_deadline(self._capture_after, current, self.fps)
        self._last_capture_draw = self._draws
        return True

    def close(self):
        restore_idle_rendering(self._idle_override)
        self._idle_override = None
        self._subscription = self._ambient = self._lamp = self._lamp_position = self._focal = None
        super().close()
