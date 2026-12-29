"""Bounded, Z-up model viewing for the web client; edits only a session camera."""
import math
import time

CAMERA_PATH = "/World/SmartPortWebCamera"
RTG_PATH = "/World/PortAndRTG/RTG_PRIMARY_DYNAMIC/ANIM_CTRL_RTG_GANTRY_TRAVEL"
MIN_DISTANCE, MAX_DISTANCE = 14.0, 160.0
MIN_PITCH, MAX_PITCH = 12.0, 78.0
MAX_PAN = 35.0
ZOOM_OUT_MARGIN = 1.3
STATIC_RTG_NAMES = ("M60", "M30", "P30", "P60", "P90")


def _port_zoom_limit(stage, lens):
    """Allow map views to reach the port-wide scale using their own lens."""
    from pxr import UsdGeom
    from rtg_viewport_only_livestream import authored_start_camera
    from waigaoqiao_runtime import is_waigaoqiao_kit

    path = authored_start_camera(stage) if is_waigaoqiao_kit(stage) else None
    if path is None:
        return 0.0
    camera = UsdGeom.Camera.Get(stage, path)
    center = camera.GetPrim().GetAttribute("smartport:navigationCenter").Get()
    if center is None or camera.GetProjectionAttr().Get() != UsdGeom.Tokens.perspective:
        return 0.0
    eye = UsdGeom.XformCache().GetLocalToWorldTransform(camera.GetPrim()).ExtractTranslation()
    distance = (eye - center).GetLength()
    port_width = camera.GetHorizontalApertureAttr().Get()
    port_focal = camera.GetFocalLengthAttr().Get()
    width, _, focal = lens
    if not all(math.isfinite(value) and value > 0 for value in (distance, port_width, port_focal, width, focal)):
        return 0.0
    return ZOOM_OUT_MARGIN * distance * (port_width / port_focal) / (width / focal)


def map_camera_state(stage, viewport):
    """Read the active USD camera for the map's ground-plane view."""
    path = str(getattr(viewport, "camera_path", "") or "")
    if not path:
        return {}
    from pxr import Gf, Usd, UsdGeom
    from waigaoqiao_runtime import is_waigaoqiao_kit
    from .device_locations import _survey_coordinates, map_coordinates

    prim = stage.GetPrimAtPath(path)
    if not prim or not prim.IsA(UsdGeom.Camera):
        return {}
    sample = getattr(viewport, "time", Usd.TimeCode.Default())
    matrix = UsdGeom.XformCache(sample).GetLocalToWorldTransform(prim)
    camera = UsdGeom.Camera(prim).GetCamera(sample)
    survey = is_waigaoqiao_kit(stage)
    right = matrix.TransformDir(Gf.Vec3d.XAxis())
    east, north = (right[0], right[1]) if survey else (right[1], -right[0])
    heading = math.degrees(math.atan2(north, east))
    # Adjacent frames can share a Windows tick. Order map updates at sub-frame resolution.
    result = {"map_heading_deg": heading, "map_heading_time": time.perf_counter()}

    eye = matrix.ExtractTranslation()
    forward = -matrix.TransformDir(Gf.Vec3d.ZAxis()).GetNormalized()
    down = -forward[2]
    # Pan is stored in the center of interest, while the navigation center
    # remains the unpanned anchor around which the camera was opened.
    focus = prim.GetAttribute("omni:kit:centerOfInterest").Get(sample)
    if focus is None:
        focus = prim.GetAttribute("smartport:navigationCenter").Get(sample)
    focus_z = focus[2] if focus is not None else 0.
    depth = (eye[2] - focus_z) / down if down > 1e-6 else 0.
    if 0. < depth < camera.clippingRange.max:
        center = eye + depth * forward
    else:
        # Cab and waterside views can point along the horizon. The authored
        # focus (if any) identifies the area even without a plane intersection.
        center = Gf.Vec3d(focus) if focus is not None else eye
        depth = Gf.Dot(center - eye, forward)
        if depth <= 0.:
            depth = camera.focusDistance if camera.focusDistance > 0. else 60.

    # A perspective frustum window is measured at unit depth. An orthographic
    # window is already measured in world units and independent of eye height.
    width, height = camera.frustum.GetWindow().GetSize()
    if camera.projection == Gf.Camera.Perspective:
        width *= depth
        height *= depth
    resolution = getattr(viewport, "get_texture_resolution", None)
    if callable(resolution):
        try:
            pixels_w, pixels_h = resolution()
            if pixels_w > 0 and pixels_h > 0:
                height = width * pixels_h / pixels_w
        except (TypeError, ValueError, RuntimeError):
            pass
    if width > 0 and height > 0 and all(math.isfinite(value) for value in (*center, width, height, down)):
        to_geo = _survey_coordinates(stage) if survey else map_coordinates
        result["map_camera"] = {
            "center": to_geo(*center[:2]),
            "span_m": [width, height],
            "pitch_deg": math.degrees(math.asin(max(0., min(1., down)))),
        }
    return result


def ensure_complete_rtg_instances(stage):
    """Avoid incomplete RTX drawing of the static cranes' shared prototypes."""
    from pxr import Usd
    changed = []
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        for name in STATIC_RTG_NAMES:
            prim = stage.GetPrimAtPath(f"/World/PortAndRTG/SMART_PORT_STATIC_RTG_YARD_{name}")
            if prim and prim.IsInstanceable():
                prim.SetInstanceable(False)
                changed.append(str(prim.GetPath()))
    return changed


def finite_number(payload, name, default=0.0, limit=10000):
    value = payload.get(name, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"Invalid navigation {name}")
    return max(-limit, min(limit, float(value)))


def rtg_visibility(stage, restore=False):
    """Inspect/clear temporary hiding of RTGs, retaining authored hidden parts."""
    from pxr import Sdf, Usd, UsdGeom
    parent = stage.GetPrimAtPath("/World/PortAndRTG")
    roots = [prim for prim in parent.GetChildren()
             if prim.GetName() == "RTG_PRIMARY_DYNAMIC" or prim.GetName().startswith("SMART_PORT_STATIC_RTG_YARD_")] if parent else []
    hidden = []
    layer = stage.GetSessionLayer()
    def inspect(path):
        if not path.IsPropertyPath() or path.name != "visibility":
            return
        if not any(path.GetPrimPath().HasPrefix(prim.GetPath()) for prim in roots):
            return
        spec = layer.GetAttributeAtPath(path)
        if spec and spec.default == UsdGeom.Tokens.invisible:
            hidden.append(path)
    layer.Traverse(Sdf.Path.absoluteRootPath, inspect)
    # Restore whole cranes only; hidden lamps/ropes/parts can be intentional.
    restore_paths = [path for path in hidden if any(path.GetPrimPath() == prim.GetPath() for prim in roots)]
    if restore:
        with Usd.EditContext(stage, layer):
            for path in restore_paths:
                stage.GetAttributeAtPath(path).Clear()
    components = []
    model_parts = []
    for root in roots:
        if root.GetName() == "RTG_PRIMARY_DYNAMIC":
            continue
        meshes = []
        iterator = iter(Usd.PrimRange(root, Usd.TraverseInstanceProxies()))
        for prim in iterator:
            if prim.IsA(UsdGeom.Mesh):
                meshes.append({"path": str(prim.GetPath()).replace(str(root.GetPath()), "", 1),
                               "visible": str(UsdGeom.Imageable(prim).ComputeVisibility()),
                               "purpose": str(UsdGeom.Imageable(prim).ComputePurpose())})
            attr = prim.GetAttribute("visibility")
            if attr and attr.Get() == UsdGeom.Tokens.invisible:
                components.append({"path": str(prim.GetPath()), "type": prim.GetTypeName(),
                    "opinions": [{"layer": spec.layer.identifier, "path": str(spec.path),
                                  "value": str(spec.default)} for spec in attr.GetPropertyStack()[:3]]})
                iterator.PruneChildren()
                if len(components) >= 60:
                    break
        model_parts.append({"path": str(root.GetPath()), "mesh_count": len(meshes),
                            "visible_mesh_count": sum(mesh["visible"] == "inherited" for mesh in meshes)})
    return {"ok": True, "rtgs": [{"path": str(prim.GetPath()),
            "visibility": str(UsdGeom.Imageable(prim).ComputeVisibility())} for prim in roots],
            "temporary_hidden_paths": [str(path) for path in hidden], "restored": len(restore_paths) if restore else 0,
            "hidden_components": components, "model_parts": model_parts}


class ViewportNavigation:
    def __init__(self):
        self.stage = self.viewport = None
        self.yaw, self.pitch, self.distance = 60.0, 20.0, 60.0
        self.pan = [0.0, 0.0]
        self.last_pose = self.last_anchor = None
        self.focus_path, self.focus_local = RTG_PATH, (0.0, 5.0, 4.8)
        self.focus_world = None
        self.focus_radius = 0.0
        self.min_distance, self.max_distance = MIN_DISTANCE, MAX_DISTANCE
        self.min_pitch, self.max_pitch = MIN_PITCH, MAX_PITCH
        self.max_pan, self.max_height = MAX_PAN, 180.0
        self.site_pan_radius = 0.0
        self.plan = False
        self.gate_offset = (0.,0.)
        self.home = (60.0, 20.0, 60.0)
        self.lens = (36.0, 20.25, 36 / (2 * math.tan(math.radians(55 / 2))))

    def _context(self):
        import omni.usd
        from omni.kit.viewport.utility import get_active_viewport, get_viewport_from_window_name
        stage = omni.usd.get_context().get_stage()
        viewport = get_viewport_from_window_name("Viewport") or get_active_viewport()
        if stage is None or viewport is None:
            raise ValueError("港区视图尚未就绪")
        return stage, viewport

    def _anchor(self, stage):
        from pxr import Gf, Usd, UsdGeom
        prim = stage.GetPrimAtPath(self.focus_path) if self.focus_path else None
        if prim:
            point = UsdGeom.XformCache(Usd.TimeCode.Default()).GetLocalToWorldTransform(prim).Transform(Gf.Vec3d(*self.focus_local))
            return Gf.Vec3d(point[0], point[1], max(2.0, point[2]))
        if self.focus_world is not None:
            return Gf.Vec3d(*self.focus_world)
        return Gf.Vec3d(0, 0, 4.8)

    def _attach(self, stage, viewport, reset=False):
        from pxr import Gf, UsdGeom
        if self.stage is not stage or str(viewport.camera_path) != CAMERA_PATH:
            self.site_pan_radius = 0.0
            self.plan = False
            self.gate_offset = (0.,0.)
            if self.stage is not stage:
                # A new stage can reuse the same camera paths at different places.
                self.focus_path, self.focus_local = RTG_PATH, (0.0, 5.0, 4.8)
                self.focus_world, self.focus_radius = None, 0.0
                self.min_distance, self.max_distance = MIN_DISTANCE, MAX_DISTANCE
                self.min_pitch, self.max_pitch = MIN_PITCH, MAX_PITCH
                self.max_pan, self.max_height = MAX_PAN, 180.0
                self.lens = (36.0, 20.25, 36 / (2 * math.tan(math.radians(55 / 2))))
            self.yaw, self.pitch, self.distance = 60.0, 20.0, 60.0
            self.pan = [0.0, 0.0]
            adopted = False
            prim = stage.GetPrimAtPath(str(viewport.camera_path))
            if prim:
                transforms = UsdGeom.XformCache()
                eye = transforms.GetLocalToWorldTransform(prim).ExtractTranslation()
                center_attr = prim.GetAttribute("smartport:navigationCenter")
                center = center_attr.Get() if center_attr else None
                adopted = center is not None and all(math.isfinite(v) for v in center)
                if adopted:
                    self.focus_world = tuple(center)
                    target_attr = prim.GetAttribute("smartport:navigationTarget")
                    self.focus_path = (target_attr.Get() or "") if target_attr else ""
                    target = stage.GetPrimAtPath(self.focus_path) if self.focus_path else None
                    if target:
                        inverse = transforms.GetLocalToWorldTransform(target).GetInverse()
                        self.focus_local = tuple(inverse.Transform(Gf.Vec3d(center)))
                    else:
                        # A monitor device may already have expired on first drag.
                        local_attr = prim.GetAttribute("smartport:navigationLocal")
                        local = local_attr.Get() if local_attr else None
                        self.focus_local = tuple(local) if local is not None else (0, 0, 0)
                    radius_attr = prim.GetAttribute("smartport:navigationRadius")
                    self.focus_radius = float(radius_attr.Get() or 0) if radius_attr else 0.0
                    look_attr = prim.GetAttribute("omni:kit:centerOfInterest")
                    look = look_attr.Get() if look_attr else center
                    look = center if look is None else look
                    self.pan = [float(look[0]-center[0]), float(look[1]-center[1])]
                    delta = eye-Gf.Vec3d(look)
                    self.min_distance = min(MIN_DISTANCE, max(.5, delta.GetLength()*.5))
                    self.max_distance = max(MAX_DISTANCE, self.focus_radius*5, delta.GetLength()*ZOOM_OUT_MARGIN)
                    self.max_pan = max(MAX_PAN, min(150, self.focus_radius*.65))
                    site_radius = prim.GetAttribute("smartport:navigationPanRadius")
                    self.site_pan_radius = float(site_radius.Get() or 0) if site_radius else 0.0
                    camera = UsdGeom.Camera(prim)
                    self.lens = (camera.GetHorizontalApertureAttr().Get(), camera.GetVerticalApertureAttr().Get(), camera.GetFocalLengthAttr().Get())
                    width, height, focal = self.lens
                    self.gate_offset = (camera.GetHorizontalApertureOffsetAttr().Get()/width,
                                        camera.GetVerticalApertureOffsetAttr().Get()/height)
                    if camera.GetProjectionAttr().Get()==UsdGeom.Tokens.orthographic:
                        # Preserve the map's exact world span, not the eye
                        # altitude (which includes clearance above the stacks).
                        self.plan=True
                        self.lens=(36.,36.*height/width,36.)
                        delta=Gf.Vec3d(0,0,width*.1)
                    if prim.GetAttribute("smartport:navigationMapOverview").Get():
                        self.max_distance = max(self.max_distance, _port_zoom_limit(stage, self.lens))
                    self.max_height = max(180, center[2]+self.max_distance)
                else:
                    delta = eye - self._anchor(stage)
                distance = delta.GetLength()
                if eye[2] >= 2 and distance > 1e-6 and (adopted or MIN_DISTANCE <= distance <= MAX_DISTANCE):
                    self.distance = distance
                    self.pitch = math.degrees(math.asin(max(-1, min(1, delta[2] / distance))))
                    self.yaw = math.degrees(math.atan2(delta[0], -delta[1]))
                    if adopted:
                        self.min_pitch = min(MIN_PITCH, self.pitch)
                        self.max_pitch = max(MAX_PITCH, min(89.999, self.pitch))
                        if math.hypot(delta[0], delta[1]) < 1e-6:
                            right = transforms.GetLocalToWorldTransform(prim).TransformDir(Gf.Vec3d(1, 0, 0))
                            self.yaw = math.degrees(math.atan2(right[1], right[0]))
                            if str(viewport.camera_path)=='/World/ProductionMonitorCamera':
                                self.plan=True
            self.home = (self.yaw, self.pitch, self.distance) if adopted else (60.0, 20.0, 60.0)
            self.last_pose = None
        if reset:
            self.yaw, self.pitch, self.distance = self.home
            self.pan = [0, 0]
            self.last_pose = None
        self.stage, self.viewport = stage, viewport

    def _constrain(self):
        self.distance = max(self.min_distance, min(self.max_distance, self.distance))
        self.pitch = 90. if self.plan else max(self.min_pitch, min(self.max_pitch, self.pitch))
        self.yaw %= 360
        radius = math.hypot(*self.pan)
        # Tighten panning when zoomed in so the model cannot leave the frame.
        pan_limit = self.site_pan_radius or min(self.max_pan, self.distance * .25)
        if radius > pan_limit:
            self.pan = [v * pan_limit / radius for v in self.pan]

    def _write(self, anchor=None):
        from pxr import Gf, Sdf, Usd, UsdGeom
        self._constrain()
        if anchor is None:
            anchor = self._anchor(self.stage)
        center = anchor + Gf.Vec3d(*self.pan, 0)
        yaw, pitch = math.radians(self.yaw), math.radians(self.pitch)
        horizontal = self.distance * math.cos(pitch)
        eye = center + Gf.Vec3d(horizontal * math.sin(yaw), -horizontal * math.cos(yaw), self.distance * math.sin(pitch))
        # At nadir, world Z cannot define screen up. Preserve the adopted
        # row direction when panning an orthographic yard or equipment view.
        up=Gf.Vec3d.ZAxis()
        width,height,focal=self.lens
        if self.plan:
            up=Gf.Vec3d(-math.sin(yaw),math.cos(yaw),0.)
            eye=center+Gf.Vec3d.ZAxis()*(self.distance+85.)
            width*=10.*self.distance/focal
            height*=10.*self.distance/focal
        else:
            eye[2] = max(2.0, min(self.max_height, eye[2]))
        pose = Gf.Matrix4d(1).SetLookAt(eye, center, up).GetInverse()
        prim = self.stage.GetPrimAtPath(CAMERA_PATH)
        if pose != self.last_pose or not prim:
            layer = self.stage.GetSessionLayer()
            with Usd.EditContext(self.stage, layer):
                changes = []
                if self.last_pose is None or not prim:
                    camera = UsdGeom.Camera.Define(self.stage, CAMERA_PATH)
                    camera.CreateProjectionAttr().Set(UsdGeom.Tokens.orthographic if self.plan else UsdGeom.Tokens.perspective)
                    far_clip = max(2500, self.max_distance * 10)
                    camera.CreateClippingRangeAttr(Gf.Vec2f(0.1, far_clip))
                    prim = camera.GetPrim()
                    prim.CreateAttribute("omni:kit:cameraLock", Sdf.ValueTypeNames.Bool).Set(True)
                    prim.CreateAttribute("smartport:navigationTarget", Sdf.ValueTypeNames.String).Set(self.focus_path)
                    prim.CreateAttribute("smartport:navigationLocal", Sdf.ValueTypeNames.Vector3d).Set(Gf.Vec3d(*self.focus_local))
                    prim.CreateAttribute("smartport:navigationRadius", Sdf.ValueTypeNames.Double).Set(self.focus_radius)
                    prim.CreateAttribute("smartport:navigationPanRadius", Sdf.ValueTypeNames.Double).Set(self.site_pan_radius)
                    prim.CreateAttribute("omni:kit:centerOfInterest", Sdf.ValueTypeNames.Vector3d, custom=True)
                    prim.CreateAttribute("smartport:navigationCenter", Sdf.ValueTypeNames.Vector3d, custom=True)
                    if not prim.GetAttribute("xformOp:transform"):
                        UsdGeom.Xformable(prim).AddTransformOp()
                    prim.CreateAttribute("xformOpOrder", Sdf.ValueTypeNames.TokenArray).Set(["xformOp:transform"])
                    changes.extend(zip((camera.GetHorizontalApertureAttr(), camera.GetVerticalApertureAttr(),
                                        camera.GetFocalLengthAttr(), camera.GetHorizontalApertureOffsetAttr(),
                                        camera.GetVerticalApertureOffsetAttr()),
                                       (width,height,focal,width*self.gate_offset[0],height*self.gate_offset[1])))
                changes.append((prim.GetAttribute("xformOp:transform"), pose))
                for name, point in (("omni:kit:centerOfInterest", center), ("smartport:navigationCenter", anchor)):
                    attr = prim.GetAttribute(name)
                    if attr.Get() != point:
                        changes.append((attr, point))
                # Author the matrix and focus together when panning or
                # following equipment so Kit sees a single camera change.
                specs = [layer.GetAttributeAtPath(attr.GetPath()) for attr, _ in changes] if len(changes) > 1 else []
                if specs and all(specs):
                    with Sdf.ChangeBlock():
                        for spec, (_, value) in zip(specs, changes):
                            spec.default = value
                else:
                    for attr, value in changes:
                        attr.Set(value)
            self.last_pose = pose
        self.last_anchor = anchor
        if self.focus_path and self.focus_world is not None:
            # Hold the most recent pivot if a moving target disappears.
            self.focus_world = tuple(anchor)
        if str(self.viewport.camera_path) != CAMERA_PATH:
            self.viewport.camera_path = CAMERA_PATH
        return {"ok": True, "distance_m": self.distance, "pitch_deg": self.pitch,
                "height_m": float(eye[2]), "pan_m": list(self.pan),
                "camera_path": CAMERA_PATH, "eye_m": list(eye), "target_m": list(center), "focus_path": self.focus_path}

    def track_aiv(self, stage, viewport, path, deck):
        """Adopt the exact deck anchor. The usual orbit/zoom still tracks it."""
        from pxr import Gf, UsdGeom
        prim = stage.GetPrimAtPath(path)
        if not prim:
            raise ValueError('当前场景中没有这辆 AIV')
        pose = UsdGeom.XformCache().GetLocalToWorldTransform(prim)
        self._attach(stage, viewport)
        self.focus_local = tuple(pose.GetInverse().Transform(Gf.Vec3d(*deck)))
        self.focus_path, self.focus_world, self.focus_radius = path, tuple(deck), 8.
        self.distance, self.pitch, self.pan = 37., 38., [0., 0.]
        self.plan, self.gate_offset = False, (0.,0.)
        self.lens = (36., 20.25, 33.)
        self.min_distance, self.max_distance = 8., max(self.max_distance, 160.)
        self.max_pitch = max(self.max_pitch, 82.)
        self.home = self.yaw, self.pitch, self.distance
        self.last_pose = None
        return self._write()

    def release_aiv(self, path):
        if self.focus_path == path:
            self.focus_world = tuple(self.last_anchor or self._anchor(self.stage))
            self.focus_path = ''
            self.last_pose = None
            if str(self.viewport.camera_path) == CAMERA_PATH:
                self._write()

    def execute(self, payload):
        action = payload.get("action", "move")
        if action not in ("move", "reset", "state", "inspect_visibility", "restore_visibility", "snapshot"):
            raise ValueError("Invalid navigation action")
        # Validate the complete request before changing the current view.
        dx, dy = (finite_number(payload, key, limit=180) for key in ("orbit_x", "orbit_y"))
        px, py = (finite_number(payload, key, limit=100) for key in ("pan_x", "pan_y"))
        zoom = finite_number(payload, "zoom", limit=3)
        stage, viewport = self._context()
        if action == "snapshot":
            import asyncio
            import time
            from pathlib import Path
            from omni.kit.viewport.utility import capture_viewport_to_file
            output = Path(__file__).resolve().parents[5] / "outputs" / f"rtg-visibility-{time.time_ns()}.png"
            output.parent.mkdir(parents=True, exist_ok=True)
            model = payload.get("model")
            if model is not None and model not in ("M60", "M30", "P30", "P60", "P90", "large_vessel", "large_vessel_side", "large_vessel_bow", "large_vessel_stern"):
                raise ValueError("Invalid RTG preview")
            async def capture():
                # Allow a cancelled prior preview to restore its camera first.
                await asyncio.sleep(0)
                previous_camera = str(viewport.camera_path)
                try:
                    if model:
                        from pxr import Gf, Usd, UsdGeom
                        from omni.kit.app import get_app
                        if model.startswith("large_vessel"):
                            import importlib
                            import large_vessel_layout
                            importlib.reload(large_vessel_layout).ensure_live_layout(stage)
                        preview_path = ("/World/PortAndRTG/SMART_PORT_LARGE_CONTAINER_SHIP" if model.startswith("large_vessel")
                                        else f"/World/PortAndRTG/SMART_PORT_STATIC_RTG_YARD_{model}")
                        root = stage.GetPrimAtPath(preview_path)
                        bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"]).ComputeWorldBound(root).ComputeAlignedRange()
                        center = bounds.GetMidpoint()
                        distance = max(25.0, bounds.GetSize().GetLength() * 1.15)
                        eye = center + Gf.Vec3d(.7, -.7, .4) * distance
                        if model == "large_vessel_side":
                            eye = center + Gf.Vec3d(-.85, .1, .32) * distance
                        if model in ("large_vessel_bow", "large_vessel_stern"):
                            bow = model.endswith("bow")
                            deck_z = root.GetAttribute("ship:deckZ").Get()
                            center = UsdGeom.XformCache().GetLocalToWorldTransform(root).Transform(
                                Gf.Vec3d(0, 9 if bow else 238, deck_z + 2))
                            eye = center + Gf.Vec3d(-.9, -.75 if bow else .75, .6) * 47
                        with Usd.EditContext(stage, stage.GetSessionLayer()):
                            camera = UsdGeom.Camera.Define(stage, "/World/RTGVisibilityPreviewCamera")
                            camera.CreateFocalLengthAttr(28)
                            camera.CreateHorizontalApertureAttr(36)
                            camera.CreateVerticalApertureAttr(20.25)
                            camera.MakeInvisible()
                            xform = UsdGeom.Xformable(camera)
                            ops = xform.GetOrderedXformOps()
                            op = ops[0] if ops else xform.AddTransformOp()
                            op.Set(Gf.Matrix4d(1).SetLookAt(eye, center, Gf.Vec3d(0, 0, 1)).GetInverse())
                        viewport.camera_path = camera.GetPath()
                        # A headless viewport may render on demand. Waiting for
                        # dozens of app updates can leave an offline preview
                        # suspended, so allow a bounded wall-clock warmup.
                        await asyncio.sleep(.8)
                    await asyncio.wait_for(
                        capture_viewport_to_file(viewport, str(output)).wait_for_result(completion_frames=4),
                        timeout=10)
                finally:
                    if model:
                        viewport.camera_path = previous_camera
            # Repeated diagnostic requests must not compete for the camera.
            for pending in asyncio.all_tasks(asyncio.get_event_loop()):
                coroutine = pending.get_coro()
                code = getattr(coroutine, 'cr_code', None)
                if code is not None and code.co_name == 'capture' and code.co_filename == __file__:
                    pending.cancel()
            asyncio.ensure_future(capture())
            return {"ok": True, "path": str(output)}
        if action in ("inspect_visibility", "restore_visibility"):
            import carb.settings
            settings = carb.settings.get_settings()
            result = rtg_visibility(stage, restore=action == "restore_visibility")
            result["camera_helpers_visible"] = settings.get("/app/viewport/createCameraModelRep")
            return result
        if action == "state":
            from pxr import UsdGeom
            prim = stage.GetPrimAtPath(str(viewport.camera_path))
            eye = UsdGeom.XformCache().GetLocalToWorldTransform(prim).ExtractTranslation() if prim else None
            return {"ok": True, "active": str(viewport.camera_path) == CAMERA_PATH,
                    "camera_path": str(viewport.camera_path), "eye_m": list(eye) if eye is not None else None,
                    "distance_m": self.distance, "pitch_deg": self.pitch, "pan_m": list(self.pan),
                    **map_camera_state(stage, viewport)}
        self._attach(stage, viewport, reset=action == "reset")
        if action == "move" and "view_mode" in payload:
            mode = payload["view_mode"]
            if mode == "locate":
                from pxr import Gf, UsdGeom
                x, y = (finite_number(payload, k, -1) for k in ("x", "y"))
                if not (0 <= x <= 1 and 0 <= y <= 1):
                    raise ValueError("请在视口内选择位置")
                camera = UsdGeom.Camera.Get(stage, str(viewport.camera_path)).GetCamera(viewport.time)
                ray = camera.frustum.ComputePickRay(Gf.Vec2d(2*x-1, 1-2*y))
                origin, direction = ray.startPoint, ray.direction
                if direction[2] >= -1e-5:
                    raise ValueError("请选择地面")
                point = origin - direction * (origin[2] / direction[2])
                if max(abs(point[0]), abs(point[1])) > 1800:
                    raise ValueError("请在港区内定位")
                self.focus_path, self.focus_world = "", tuple(point)
                self.last_pose, self.pan = None, [0.,0.]
                self.min_distance, self.distance = 14., 90.
                self.pitch = max(45., self.pitch)
            elif mode in ("top", "perspective"):
                self.max_pitch = 89.99
                self.plan = mode == "top"
                self.pitch = 90. if self.plan else 36.
                self.last_pose = None
            else:
                raise ValueError("未知视角")
        if self.plan:
            px += dx
            py += dy
            if zoom or payload.get("view_mode")=="locate":
                self.last_pose=None
        else:
            self.yaw -= dx * .22
            self.pitch += dy * .18
        yaw = math.radians(self.yaw)
        scale = self.distance * (.001*self.lens[0]/self.lens[2] if self.plan else .0015)
        self.pan[0] += (-px * math.cos(yaw) - py * math.sin(yaw)) * scale
        self.pan[1] += (-px * math.sin(yaw) + py * math.cos(yaw)) * scale
        self.distance *= math.exp(-zoom * .10)
        result = self._write()
        result.update(map_camera_state(stage, viewport))
        return result

    def tick(self):
        # Continue following RTG translation, without overriding an Agent camera.
        if self.stage is None or self.viewport is None:
            return
        import omni.usd
        if omni.usd.get_context().get_stage() is not self.stage:
            self.stage = self.viewport = None
            return
        if str(self.viewport.camera_path) == CAMERA_PATH:
            # Reapply the bounded pose if another input source changed it.
            prim = self.stage.GetPrimAtPath(CAMERA_PATH)
            if not prim or prim.GetAttribute("xformOp:transform").Get() != self.last_pose:
                self.last_pose = None
                self._write()
            elif self.focus_path:
                anchor = self._anchor(self.stage)
                if anchor != self.last_anchor:
                    self._write(anchor)
