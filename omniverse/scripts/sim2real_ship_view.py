"""A single on-demand RTX product for the isolated STS and its assigned ship."""

import math

from pxr import Gf, UsdGeom

from sim2real_ship_stage import ShipStage
from sim2real_stream_view import Sim2RealStreamView


# Only override the private ship product. The main harbor stream and the RTG
# training viewport have their own render settings.
REPLAY_SETTINGS = {
    # Temporal upscaling blends the outgoing cyan fan into the still image
    # after a stop. The replay can also seek backwards by a full ship width.
    'omni:rtx:post:aa:op': 'fxaa',
    'omni:rtx:post:motionblur:enabled': False,
    'omni:rtx:dlss:frameGeneration': False,
    'omni:rtx:rt:directLighting:samples': 1,
    'omni:rtx:rt:indirectdiffuse:maxBounces': 1,
    'omni:rtx:reflections:halfResolution': True,
}


class ShipView(Sim2RealStreamView):
    def __init__(self, crane):
        self.crane = crane
        self._scene = self._subscription = None
        self._draws = self._needed = 0
        self._not_before = 0.
        self._capturing = False
        self._reset_product = False
        self._last_angle = self._last_run = None
        self._last_index = None
        super().__init__(resolution=(1280, 720), fps=60)

    def _open_scene(self):
        self._scene = ShipStage(self.crane)
        self.stage = self._scene.stage
        self.stage.SetEditTarget(self.stage.GetSessionLayer())
        self._lens = UsdGeom.Camera.Define(self.stage, '/World/Sim2Real/Cameras/Stream')
        self._pose = self._lens.AddTransformOp()
        self._lens.CreateHorizontalApertureAttr(36.)
        self._lens.CreateVerticalApertureAttr(36. * self.resolution[1] / self.resolution[0])

    def show(self, run, index, camera):
        """Hold a single pose from the USD edit through the end of GPU readback."""
        self._scene.apply(run, index)
        switch = camera != self._last_angle
        previous = self._last_run['frames'][self._last_index] if self._last_run is not None else None
        frame = run['frames'][index]
        moved = previous is None or frame['spreader'][1] != previous['spreader'][1]
        if switch or camera != 'overview' or moved:
            pose, fov = self._scene.camera(run, index, camera)
            self._pose.Set(pose)
            if switch:
                self._lens.CreateFocalLengthAttr().Set(18. / math.tan(math.radians(fov * .5)))
                self._lens.CreateClippingRangeAttr().Set(Gf.Vec2f(.015 if camera == 'mount' else .2, 2000))
        self._sample = None
        self._capturing = True
        self._draws = 0
        # A capture itself waits for the next rendered resource. Keep extra
        # settling draws only for discontinuities, including laser on/off.
        # A change in trolley direction is continuous in USD. No extra
        # settling draws are needed while the same laser remains active.
        jump = (self._last_run is not run or abs(index - self._last_index) > 4
                or frame['scanning'] != previous['scanning'] or frame['feet'] != previous['feet'])
        laser_off = previous is not None and previous['scanning'] and not frame['scanning']
        if laser_off:
            # The RTX denoiser can carry the previous emissive fan across a
            # stop even with FXAA and no USD drawables. Discard just this
            # texture's history after readback, retaining the rig and engine.
            # Only needed on a cache miss (e.g. an early stop or a seek).
            self._subscription = None
            self._reset_product = True
        self._needed = 6 if switch or laser_off else 3 if jump else 1
        self._last_run = run
        self._last_angle = camera
        self._last_index = index

    def tick(self):
        if self.closed:
            return
        if self._reset_product:
            if not self._retire_texture():
                return
            self._reset_product = False
            self._texture_name = f'{self._context_name}_rtx_{self.frames}'
        super().tick()

    def _drawn(self, _event):
        self._draws += 1

    def _capture_due(self, now):
        if not self._capturing:
            return False
        # Hydra runs asynchronously. Count completed drawables after the pose
        # change, never reuse a JPEG from a previous frame, camera, or crane.
        if self._subscription is None:
            from carb.eventdispatcher import get_eventdispatcher
            from omni.kit.hydra_texture import GLOBAL_EVENT_DRAWABLE_CHANGED

            self._subscription = get_eventdispatcher().observe_event(
                observer_name=self._context_name, event_name=GLOBAL_EVENT_DRAWABLE_CHANGED,
                filter=self._texture.get_event_key(), on_event=self._drawn)
            self._not_before = now + .65
            # Replay permits discontinuous seeks. Motion blur can otherwise
            # smear the previous camera across the new one for several frames.
            product = self.stage.GetPrimAtPath(self._texture.get_render_product_path())
            if product:
                for name, value in REPLAY_SETTINGS.items():
                    attr = product.GetAttribute(name)
                    if attr:
                        attr.Set(value)
        if self._sample is not None:
            self._capturing = False
            return False
        return self._draws >= self._needed and now >= self._not_before

    def close(self):
        self._subscription = None
        self._last_run = None
        super().close()

    def _release_scene(self):
        scene, self._scene = self._scene, None
        if scene is not None:
            scene.close()
