"""Start Omniverse WebRTC streaming with only the RTX viewport visible.

Run in Omniverse Kit Script Editor after opening smart_port.usda:

    exec(open(r"D:/dnt/project/Smart Port RTG Digital Twin/omniverse/scripts/rtg_viewport_only_livestream.py", encoding="utf-8").read())
    start_viewport_only_livestream()

Open the stream in a browser or WPF WebView2:

    http://localhost:8011

Restore the normal Kit UI:

    restore_kit_ui()
"""

from __future__ import annotations

import builtins
import math
import time
from typing import Any


DEFAULT_HTTP_PORT = 8011
DEFAULT_SIGNAL_PORT = 49100
DEFAULT_STREAM_PORT = 47998
DEFAULT_TARGET_FPS = 60
DEFAULT_STREAM_WIDTH = 1920
DEFAULT_STREAM_HEIGHT = 1080
QHD_STREAM_WIDTH = 2560
QHD_STREAM_HEIGHT = 1440
PRIMARY_RTG_PATH = "/World/PortAndRTG/RTG_PRIMARY_DYNAMIC"
RTG_FOLLOW_TARGET_PATH = (
    f"{PRIMARY_RTG_PATH}/ANIM_CTRL_RTG_GANTRY_TRAVEL"
)
RTG_FOLLOW_CAMERA_PATH = "/World/RTGViewportFollowCamera"
RTG_FOLLOW_TARGET_LOCAL = (0.0, 5.0, 4.8)
DEFAULT_FOLLOW_DISTANCE = 52.0
DEFAULT_FOLLOW_AZIMUTH_DEGREES = 60.0
DEFAULT_FOLLOW_PITCH_DEGREES = 15.0
VIEWPORT_RESTORE_HOTKEY_EXT_ID = "smartport.rtg_viewport_only_livestream"
VIEWPORT_RESTORE_HOTKEY = "CTRL + SHIFT + F12"
VIEWPORT_RESTORE_ACTION_ID = "restore_kit_ui"


def _set_editor_menu_hidden(hidden: bool) -> None:
    """Control the native menu, which is not an omni.ui Workspace window."""

    try:
        from omni.kit.mainwindow import get_main_window

        main = get_main_window()
        if main is None:
            return
        menu = main.get_main_menu_bar()
        saved = "_rtg_editor_menu_visibility_before_stream"
        if hidden:
            if not hasattr(builtins, saved):
                setattr(builtins, saved, bool(menu.visible))
            if menu.visible:
                menu.visible = False
        elif hasattr(builtins, saved):
            menu.visible = getattr(builtins, saved)
            delattr(builtins, saved)
    except (ImportError, AttributeError):
        # Some Kit experiences have no main-window extension.
        return


def _stop_editor_chrome_guard() -> None:
    sub = getattr(builtins, "_rtg_editor_chrome_sub", None)
    if sub is not None:
        sub.unsubscribe()
    builtins._rtg_editor_chrome_sub = None


def _start_editor_chrome_guard() -> None:
    """Keep late-created/toggled menus out of a viewport-only stream."""

    import carb.settings
    import omni.kit.app

    _stop_editor_chrome_guard()
    _set_editor_menu_hidden(True)
    settings = carb.settings.get_settings()
    last_check = [0.0]

    def on_update(*_args: Any) -> None:
        now = time.monotonic()
        if now - last_check[0] < 0.5:
            return
        last_check[0] = now
        if settings.get("/app/window/hideUi"):
            _set_editor_menu_hidden(True)

    builtins._rtg_editor_chrome_sub = (
        omni.kit.app.get_app().get_update_event_stream()
        .create_subscription_to_pop(on_update)
    )


def _clear_viewport_selection() -> None:
    try:
        import omni.usd  # type: ignore

        selection = omni.usd.get_context().get_selection()
        try:
            selection.clear_selected_prim_paths()
        except Exception:
            selection.set_selected_prim_paths([], False)
    except Exception:
        pass


def _set_presentation_guides(settings, viewport, read_only: bool) -> None:
    saved = getattr(builtins, "_rtg_stream_guides_before", {})
    if read_only:
        values = {"/app/transform/operation": "select"}
        if viewport is not None:
            for guide in ("boundingBox", "grid", "axis"):
                values[f"/persistent/app/viewport/{viewport.id}/guide/{guide}/visible"] = False
        for key, value in values.items():
            if key not in saved:
                saved[key] = settings.get(key)
            settings.set(key, value)
        builtins._rtg_stream_guides_before = saved
    else:
        for key, value in saved.items():
            if value is None:
                settings.destroy_item(key)
            else:
                settings.set(key, value)
        saved.clear()


def _set_viewport_read_only(enabled: bool = True) -> None:
    """Prevent editing while retaining camera navigation and click inspection."""

    import carb.settings  # type: ignore

    settings = carb.settings.get_settings()
    read_only = bool(enabled)
    # IECS navigation uses authenticated workbench actions. Its primary video
    # must keep raw Kit input blocked, including after a viewport reconfiguration.
    settings.set("/app/window/blockAllInput", bool(settings.get("/smartport/webrtc/iecsPrimary")))
    settings.set("/app/window/drawMouse", True)
    settings.set("/persistent/app/viewport/coiDoubleClick", True)
    settings.set("/persistent/app/viewport/coiDoubleClickObjectOnly", True)
    settings.set("/persistent/app/viewport/pickingMode", "type:ALL")
    settings.set("/persistent/app/viewport/pickingModeNoKinds", True)
    settings.set("/persistent/app/viewport/pickingModeIncludeRef", True)
    settings.set("/exts/omni.kit.viewport.window/startup/cameraManipulator/enabled", True)
    settings.set("/exts/omni.kit.viewport.window/startup/selectionManipulator/enabled", True)

    try:
        from omni.kit.viewport.utility import get_active_viewport
    except ImportError:
        viewport = None
    else:
        viewport = get_active_viewport()
    _set_presentation_guides(settings, viewport, read_only)

    # Keep picking enabled for device/container information, but hide Kit's
    # orange/yellow USD-selection contour in the streamed viewport.
    outline_key = "/app/viewport/outline/enabled"
    if read_only:
        if not hasattr(builtins, "_rtg_stream_outline_before"):
            builtins._rtg_stream_outline_before = settings.get(outline_key)
        outline_visible = False
    elif hasattr(builtins, "_rtg_stream_outline_before"):
        previous_outline = builtins._rtg_stream_outline_before
        outline_visible = True if previous_outline is None else bool(previous_outline)
        del builtins._rtg_stream_outline_before
    else:
        outline_visible = None
    if outline_visible is not None:
        settings.set(outline_key, outline_visible)
        try:
            from omni.kit.actions.core import get_action_registry
            if viewport is not None:
                get_action_registry().execute_action(
                    "omni.kit.viewport.actions", "toggle_selection_hilight_visibility",
                    viewport_api=viewport, visible=outline_visible,
                )
        except ImportError:
            pass

    previous = getattr(builtins, "_rtg_viewport_read_only_sub", None)
    if previous is not None:
        try:
            previous.unsubscribe()
        except Exception:
            pass
        builtins._rtg_viewport_read_only_sub = None

    # Selection changes are consumed by rtg_twin_state_receiver to open the
    # RTG/container/truck information panels.  Never clear them here.
    _enable_existing_viewport_interaction()


def _enable_existing_viewport_interaction() -> None:
    """Re-enable interaction on already-created viewport windows where possible."""

    try:
        from omni.kit.viewport.utility import get_active_viewport_window  # type: ignore

        window = get_active_viewport_window()
        if window is not None:
            for attr, value in (
                ("enabled", True),
                ("visible", True),
                ("mouse_enabled", True),
                ("keyboard_enabled", True),
            ):
                try:
                    setattr(window, attr, value)
                except Exception:
                    pass
    except Exception:
        pass


    try:
        import omni.kit.viewport_legacy as vp  # type: ignore

        interface = vp.acquire_viewport_interface()
        for instance in interface.get_instance_list():
            window = interface.get_viewport_window(instance)
            if not window:
                continue
            for method_name, value in (
                ("disable_selection_rect", False),
                ("set_selection_enabled", True),
                ("set_picking_enabled", True),
                ("set_mouse_enabled", True),
                ("set_keyboard_enabled", True),
            ):
                method = getattr(window, method_name, None)
                if callable(method):
                    try:
                        method(value)
                    except Exception:
                        pass
    except Exception:
        pass


def _capture_viewport_window_state() -> None:
    """Remember the normal viewport geometry before filling the stream frame."""

    if hasattr(builtins, "_rtg_viewport_window_state_before_stream"):
        return
    try:
        import omni.ui as ui  # type: ignore

        window = ui.Workspace.get_window("Viewport")
        if window is None:
            return
        state = {}
        for attr in (
            "position_x",
            "position_y",
            "width",
            "height",
            "flags",
            "noTabBar",
            "dock_tab_bar_visible",
            "padding_x",
            "padding_y",
        ):
            try:
                state[attr] = getattr(window, attr)
            except Exception:
                pass
        builtins._rtg_viewport_window_state_before_stream = state
    except Exception:
        pass


def _restore_viewport_window_state() -> None:
    """Put the Viewport back so other Kit windows are visible again."""

    try:
        import omni.ui as ui  # type: ignore

        window = ui.Workspace.get_window("Viewport")
        if window is None:
            return
        state = getattr(builtins, "_rtg_viewport_window_state_before_stream", {})
        for attr, value in state.items():
            try:
                setattr(window, attr, value)
            except Exception:
                pass
        if not state:
            # A state-less restore can happen after re-running this script in the
            # Script Editor.  Fall back to Kit's normal titled/docked viewport.
            try:
                window.noTabBar = False
                window.dock_tab_bar_visible = True
                window.flags = int(window.flags) & ~int(ui.WINDOW_FLAGS_NO_TITLE_BAR)
            except Exception:
                pass
        try:
            window.visible = True
        except Exception:
            pass
    except Exception:
        pass
    if hasattr(builtins, "_rtg_viewport_window_state_before_stream"):
        del builtins._rtg_viewport_window_state_before_stream


def _remove_viewport_restore_hotkey() -> None:
    hotkey = getattr(builtins, "_rtg_viewport_restore_hotkey", None)
    try:
        import omni.kit.actions.core  # type: ignore
        import omni.kit.hotkeys.core  # type: ignore

        hotkeys = omni.kit.hotkeys.core.get_hotkey_registry()
        if hotkey is not None:
            hotkeys.deregister_hotkey(hotkey)
        else:
            hotkeys.deregister_hotkey(
                VIEWPORT_RESTORE_HOTKEY_EXT_ID,
                VIEWPORT_RESTORE_HOTKEY,
            )
        actions = omni.kit.actions.core.get_action_registry()
        actions.deregister_action(
            VIEWPORT_RESTORE_HOTKEY_EXT_ID,
            VIEWPORT_RESTORE_ACTION_ID,
        )
    except Exception:
        pass
    builtins._rtg_viewport_restore_hotkey = None


def _install_viewport_restore_hotkey() -> None:
    """Register a global escape shortcut while viewport-only mode is active."""

    if getattr(builtins, "_rtg_viewport_restore_hotkey", None) is not None:
        return
    try:
        import omni.kit.actions.core  # type: ignore
        import omni.kit.hotkeys.core  # type: ignore

        actions = omni.kit.actions.core.get_action_registry()
        if actions.get_action(
            VIEWPORT_RESTORE_HOTKEY_EXT_ID,
            VIEWPORT_RESTORE_ACTION_ID,
        ) is None:
            actions.register_action(
                VIEWPORT_RESTORE_HOTKEY_EXT_ID,
                VIEWPORT_RESTORE_ACTION_ID,
                restore_kit_ui,
                "Restore Kit UI",
                "Exit viewport-only mode and restore Kit windows",
            )
        hotkeys = omni.kit.hotkeys.core.get_hotkey_registry()
        existing = hotkeys.get_hotkey(
            VIEWPORT_RESTORE_HOTKEY_EXT_ID,
            VIEWPORT_RESTORE_HOTKEY,
        )
        builtins._rtg_viewport_restore_hotkey = existing or hotkeys.register_hotkey(
            VIEWPORT_RESTORE_HOTKEY_EXT_ID,
            VIEWPORT_RESTORE_HOTKEY,
            VIEWPORT_RESTORE_HOTKEY_EXT_ID,
            VIEWPORT_RESTORE_ACTION_ID,
        )
        print(
            f"[RTG Viewport Stream] restore Kit UI hotkey: {VIEWPORT_RESTORE_HOTKEY}"
        )
    except Exception as exc:
        print(f"[RTG Viewport Stream] restore hotkey unavailable: {exc}")

def _viewport_window_titles() -> tuple[str, ...]:
    try:
        import omni.ui as ui  # type: ignore

        titles = []
        for window in ui.Workspace.get_windows():
            title = str(getattr(window, "title", "") or window)
            if "viewport" in title.lower():
                titles.append(title)
        return tuple(titles) or ("Viewport",)
    except Exception:
        return ("Viewport",)


def _fit_viewport_to_main_window(width: int | None = None, height: int | None = None) -> None:
    """Make the Viewport content fill the Kit framebuffer without a tab bar."""

    try:
        import omni.ui as ui  # type: ignore
    except Exception as exc:
        print(f"[RTG Viewport Stream] viewport resize unavailable: {exc}")
        return

    target_width = int(width or ui.Workspace.get_main_window_width() or DEFAULT_STREAM_WIDTH)
    target_height = int(height or ui.Workspace.get_main_window_height() or DEFAULT_STREAM_HEIGHT)

    for title in _viewport_window_titles():
        try:
            ui.Workspace.show_window(title, True)
        except Exception:
            pass
        window = None
        try:
            window = ui.Workspace.get_window(title)
        except Exception:
            pass
        if window is None:
            continue

        # noTabBar alone is insufficient for an already-created/docked viewport
        # in Kit 110.  Keep both the native window title and the dock tab hidden;
        # otherwise their ~24 px height turns a 1920x1080 stream into 1920x1056
        # and the livestream extension continuously retries the resize.
        try:
            window.flags = int(window.flags) | int(
                ui.WINDOW_FLAGS_NO_COLLAPSE
                | ui.WINDOW_FLAGS_NO_RESIZE
                | ui.WINDOW_FLAGS_NO_MOVE
                | ui.WINDOW_FLAGS_NO_TITLE_BAR
            )
        except Exception:
            pass
        for attr, value in (
            ("visible", True),
            ("dock_tab_bar_visible", False),
            ("noTabBar", True),
            ("position_x", 0),
            ("position_y", 0),
            ("width", target_width),
            ("height", target_height),
            ("padding_x", 0),
            ("padding_y", 0),
        ):
            try:
                setattr(window, attr, value)
            except Exception:
                pass


def _schedule_viewport_fit(width: int, height: int, frames: int = 8) -> None:
    """Repeat viewport fitting while Kit finishes applying hideUi/layout changes."""

    previous = getattr(builtins, "_rtg_viewport_fit_sub", None)
    if previous is not None:
        try:
            previous.unsubscribe()
        except Exception:
            pass
        builtins._rtg_viewport_fit_sub = None

    try:
        import omni.kit.app  # type: ignore

        state = {"remaining": int(frames)}

        def _on_update(*_args: Any) -> None:
            _fit_viewport_to_main_window(width, height)
            state["remaining"] -= 1
            if state["remaining"] <= 0:
                sub = getattr(builtins, "_rtg_viewport_fit_sub", None)
                if sub is not None:
                    try:
                        sub.unsubscribe()
                    except Exception:
                        pass
                    builtins._rtg_viewport_fit_sub = None

        stream = omni.kit.app.get_app().get_update_event_stream()
        builtins._rtg_viewport_fit_sub = stream.create_subscription_to_pop(_on_update)
    except Exception as exc:
        print(f"[RTG Viewport Stream] viewport fit scheduler unavailable: {exc}")
        _fit_viewport_to_main_window(width, height)


def _enable_extension(ext_id: str) -> None:
    import omni.kit.app  # type: ignore

    manager = omni.kit.app.get_app().get_extension_manager()
    manager.set_extension_enabled_immediate(ext_id, True)


def enable_livestream_dynamic_resize(enabled: bool = True) -> None:
    """Allow browser resolution changes and OS-adjusted app framebuffer sizes.

    This only changes the primary-stream setting; it does not reopen the stage,
    restart Kit, or change the current camera. Reconnect the web client once so
    it refreshes the stream's advertised resize capability.
    """
    import carb.settings  # type: ignore

    carb.settings.get_settings().set(
        "/exts/omni.kit.livestream.app/primaryStream/allowDynamicResize", bool(enabled)
    )


def _configure_livestream(
    http_port: int = DEFAULT_HTTP_PORT,
    signal_port: int = DEFAULT_SIGNAL_PORT,
    stream_port: int = DEFAULT_STREAM_PORT,
    target_fps: int = DEFAULT_TARGET_FPS,
    width: int = DEFAULT_STREAM_WIDTH,
    height: int = DEFAULT_STREAM_HEIGHT,
    allow_dynamic_resize: bool = True,
) -> None:
    import carb.settings  # type: ignore

    settings = carb.settings.get_settings()
    settings.set("/exts/omni.kit.livestream.app/primaryStream/streamType", "webrtc")
    settings.set("/exts/omni.kit.livestream.app/primaryStream/signalPort", int(signal_port))
    settings.set("/exts/omni.kit.livestream.app/primaryStream/streamPort", int(stream_port))
    settings.set("/exts/omni.kit.livestream.app/primaryStream/targetFps", int(target_fps))
    # Windowed Windows can clamp a 2560x1440 request to 2560x1421 because of
    # native window decorations. Accept the actual framebuffer instead of
    # dropping every frame after the client negotiated a different size.
    enable_livestream_dynamic_resize(allow_dynamic_resize)
    settings.set("/app/window/width", int(width))
    settings.set("/app/window/height", int(height))
    settings.set("/exts/omni.services.transport.server.http/port", int(http_port))


def _hide_non_viewport_windows() -> None:
    """Best-effort fallback for Kit builds where /app/window/hideUi is partial."""

    try:
        import omni.ui as ui  # type: ignore
    except Exception:
        return

    keep_tokens = ("viewport",)
    for window in ui.Workspace.get_windows():
        title = str(getattr(window, "title", "") or window)
        should_keep = any(token in title.lower() for token in keep_tokens)
        try:
            if should_keep:
                window.visible = True
            else:
                window.visible = False
        except Exception:
            try:
                ui.Workspace.show_window(title, should_keep)
            except Exception:
                pass


def _rtg_follow_target_world(stage: Any) -> Any:
    """Return the moving RTG portal center in world coordinates."""

    from pxr import Gf, Usd, UsdGeom  # type: ignore

    target_prim = stage.GetPrimAtPath(RTG_FOLLOW_TARGET_PATH)
    if not target_prim:
        return None
    matrix = UsdGeom.XformCache(Usd.TimeCode.Default()).GetLocalToWorldTransform(
        target_prim
    )
    return matrix.Transform(Gf.Vec3d(*RTG_FOLLOW_TARGET_LOCAL))


def _default_follow_eye(target: Any) -> Any:
    """Return a 60-degree oblique side-view eye position around the RTG."""

    from pxr import Gf  # type: ignore

    azimuth = math.radians(DEFAULT_FOLLOW_AZIMUTH_DEGREES)
    pitch = math.radians(DEFAULT_FOLLOW_PITCH_DEGREES)
    horizontal = DEFAULT_FOLLOW_DISTANCE * math.cos(pitch)
    return Gf.Vec3d(
        float(target[0]) + horizontal * math.sin(azimuth),
        float(target[1]) - horizontal * math.cos(azimuth),
        float(target[2]) + DEFAULT_FOLLOW_DISTANCE * math.sin(pitch),
    )


def _look_at_camera_matrix(eye: Any, target: Any) -> Any:
    from pxr import Gf  # type: ignore

    matrix = Gf.Matrix4d(1.0)
    matrix.SetLookAt(eye, target, Gf.Vec3d(0.0, 0.0, 1.0))
    return matrix.GetInverse()


def _matrix_close(left: Any, right: Any, tolerance: float = 1e-7) -> bool:
    if left is None or right is None:
        return left is right
    try:
        return left == right or all(
            abs(float(left[row][column]) - float(right[row][column])) <= tolerance
            for row in range(4)
            for column in range(4)
        )
    except Exception:
        return False


def _vector_close(left: Any, right: Any, tolerance: float = 1e-7) -> bool:
    if left is None or right is None:
        return left is right
    try:
        return left == right or all(
            abs(float(left[index]) - float(right[index])) <= tolerance
            for index in range(3)
        )
    except Exception:
        return False


def _ensure_rtg_follow_camera(stage: Any) -> tuple[str, Any, Any] | None:
    """Create the session camera once without resetting a saved user view."""

    from pxr import Gf, Sdf, Usd, UsdGeom  # type: ignore

    target = _rtg_follow_target_world(stage)
    if target is None:
        print(
            f"[RTG Viewport Stream] RTG follow target missing: {RTG_FOLLOW_TARGET_PATH}"
        )
        return None

    existing = stage.GetPrimAtPath(RTG_FOLLOW_CAMERA_PATH)
    had_camera = bool(existing and existing.IsValid())
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        camera = UsdGeom.Camera.Define(stage, RTG_FOLLOW_CAMERA_PATH)
        camera.CreateProjectionAttr(UsdGeom.Tokens.perspective)
        camera.CreateFocalLengthAttr(18.0)
        camera.CreateHorizontalApertureAttr(36.0)
        camera.CreateVerticalApertureAttr(20.25)
        camera.CreateClippingRangeAttr(Gf.Vec2f(0.03, 2500.0))
        prim = camera.GetPrim()
        prim.CreateAttribute("omni:kit:cameraLock", Sdf.ValueTypeNames.Bool).Set(
            False
        )
        center_attr = prim.CreateAttribute(
            "omni:kit:centerOfInterest",
            Sdf.ValueTypeNames.Vector3d,
            custom=True,
        )
        transform_attr = prim.GetAttribute("xformOp:transform")
        if not transform_attr:
            transform_attr = UsdGeom.Xformable(prim).AddTransformOp().GetAttr()
        if not had_camera or transform_attr.Get() is None:
            center_attr.Set(target)
            transform_attr.Set(_look_at_camera_matrix(_default_follow_eye(target), target))
        prim.CreateAttribute("xformOpOrder", Sdf.ValueTypeNames.TokenArray).Set(
            ["xformOp:transform"]
        )
    return RTG_FOLLOW_CAMERA_PATH, transform_attr, center_attr


def _stop_rtg_camera_follow() -> None:
    previous = getattr(builtins, "_rtg_viewport_follow_sub", None)
    if previous is not None:
        try:
            previous.unsubscribe()
        except Exception:
            pass
    builtins._rtg_viewport_follow_sub = None
    builtins._rtg_viewport_follow_state = None


def authored_start_camera(stage: Any) -> str | None:
    """Use the map's saved camera when its root layer binds a scene camera."""
    from pxr import UsdGeom

    if stage is None:
        return None
    settings = stage.GetRootLayer().customLayerData.get("cameraSettings", {})
    path = settings.get("boundCamera", "")
    if path.startswith("/World/") and UsdGeom.Camera.Get(stage, path):
        return path
    return None


def _start_rtg_camera_follow() -> str | None:
    """Follow RTG translation while retaining mouse-adjusted relative view."""

    try:
        import omni.kit.app  # type: ignore
        import omni.usd  # type: ignore
        from omni.kit.viewport.utility import get_active_viewport  # type: ignore
        from pxr import Gf, Sdf, Usd  # type: ignore

        stage = omni.usd.get_context().get_stage()
        if stage is None:
            return None
        camera_info = _ensure_rtg_follow_camera(stage)
        if camera_info is None:
            return None
        camera_path, transform_attr, center_attr = camera_info
        viewport = get_active_viewport()
        follow_path = Sdf.Path(camera_path)
        target = _rtg_follow_target_world(stage)
        current_matrix = transform_attr.Get()
        current_center = center_attr.Get()
        state = {
            "stage": stage,
            "target": target,
            "matrix": current_matrix,
            "center": current_center,
        }
        _stop_rtg_camera_follow()
        builtins._rtg_viewport_follow_state = state

        def _on_update(*_args: Any) -> None:
            follow_state = getattr(builtins, "_rtg_viewport_follow_state", None)
            if not follow_state or follow_state.get("stage") is not stage:
                return
            # A focused IECS order uses a different camera. Catch up the RTG
            # translation when the operator returns to this viewport camera.
            if viewport is not None and viewport.camera_path != follow_path:
                return
            new_target = _rtg_follow_target_world(stage)
            if new_target is None:
                return
            matrix_now = transform_attr.Get()
            center_now = center_attr.Get()

            # A gesture changed the camera since our previous update.  Save
            # that new orbit/zoom as the relative follow view and do not snap
            # it back to the default camera.
            if not _matrix_close(matrix_now, follow_state["matrix"]) or not _vector_close(
                center_now,
                follow_state["center"],
            ):
                follow_state["matrix"] = matrix_now
                follow_state["center"] = center_now
                follow_state["target"] = new_target
                return

            old_target = follow_state["target"]
            delta = Gf.Vec3d(
                float(new_target[0]) - float(old_target[0]),
                float(new_target[1]) - float(old_target[1]),
                float(new_target[2]) - float(old_target[2]),
            )
            if _vector_close(delta, Gf.Vec3d(0.0, 0.0, 0.0)):
                return

            moved_matrix = Gf.Matrix4d(matrix_now)
            moved_matrix.SetTranslateOnly(matrix_now.ExtractTranslation() + delta)
            moved_center = (
                Gf.Vec3d(center_now) + delta if center_now is not None else new_target
            )
            with Usd.EditContext(stage, stage.GetSessionLayer()), Sdf.ChangeBlock():
                transform_attr.Set(moved_matrix)
                center_attr.Set(moved_center)
            follow_state["target"] = new_target
            follow_state["matrix"] = moved_matrix
            follow_state["center"] = moved_center

        stream = omni.kit.app.get_app().get_update_event_stream()
        builtins._rtg_viewport_follow_sub = stream.create_subscription_to_pop(
            _on_update,
            name="RTGViewportCameraFollow",
        )
        print(
            "[RTG Viewport Stream] camera follows RTG; mouse-adjusted view is retained"
        )
        return camera_path
    except Exception as exc:
        print(f"[RTG Viewport Stream] RTG camera follow unavailable: {exc}")
        _stop_rtg_camera_follow()
        return None


def _set_viewport_camera(camera_path: str | None = None) -> None:
    if not camera_path:
        return
    try:
        from omni.kit.viewport.utility import get_active_viewport  # type: ignore

        viewport = get_active_viewport()
        if viewport is not None:
            viewport.camera_path = camera_path
    except Exception as exc:
        print(f"[RTG Viewport Stream] camera bind skipped: {exc}")


_QUALITY_OVERRIDES = {
    "omni:rtx:post:aa:op": "dlss",
    "omni:rtx:post:aa:sharpness": 0.65,
    "omni:rtx:post:dlss:execMode": "quality",
    "omni:rtx:post:motionblur:enabled": False,
    "omni:rtx:post:dof:overrideEnabled": True,
    "omni:rtx:post:dof:enabled": False,
    "omni:rtx:dlss:frameGeneration": False,
}

# The IECS viewport keeps full-size silhouettes, labels and DLSS Quality.
# Spend less of each frame on secondary lighting across the entire yard.
_IECS_QUALITY_OVERRIDES = {
    "omni:rtx:rt:directLighting:samples": 1,
    "omni:rtx:rt:indirectdiffuse:maxBounces": 1,
    "omni:rtx:reflections:halfResolution": True,
}


async def fit_fixed_stream_texture(app: Any, viewport: Any, width: int, height: int) -> None:
    """Match the active Hydra texture and RenderProduct to the fixed primary stream."""
    from pxr import Gf, Usd, UsdRender

    if viewport is None:
        raise RuntimeError("WebRTC stream viewport is unavailable")
    requested = (width, height)
    stage = viewport.stage
    original = UsdRender.Product.Get(stage, viewport.render_product_path) if viewport.render_product_path else None
    resolution_attr = original.GetResolutionAttr() if original else None
    print("[RTG Viewport Stream] Before fixed-size capture:",
          f"Hydra texture={viewport.resolution}, scale={viewport.resolution_scale},",
          f"RenderProduct={resolution_attr.Get() if resolution_attr else None},",
          f"resolution authored={resolution_attr.HasAuthoredValueOpinion() if resolution_attr else None}")
    # A fill-frame viewport follows the UI canvas and may ignore a fixed
    # texture size when the window is laid out again.
    viewport.fill_frame = False
    viewport.resolution_scale = 1.0
    viewport.resolution = requested
    product_size = None
    for _ in range(120):
        await app.next_update_async()
        path = viewport.render_product_path
        product = UsdRender.Product.Get(stage, path) if path else None
        if not product:
            continue
        attr = product.GetResolutionAttr()
        product_size = tuple(attr.Get())
        if product_size != requested:
            with Usd.EditContext(stage, stage.GetSessionLayer()):
                attr.Set(Gf.Vec2i(*requested))
        elif viewport.resolution == requested:
            return
    raise RuntimeError(f"WebRTC requires {requested}, got texture {viewport.resolution}, RenderProduct {product_size}")


def read_stream_render_quality(stage: Any, render_product_path: Any) -> dict:
    """Read composed settings recognized by the RTX schemas on the captured viewport."""
    from pxr import UsdRender

    product = UsdRender.Product.Get(stage, render_product_path) if render_product_path else None
    if not product:
        return {}
    prim = product.GetPrim()
    definition = prim.GetPrimDefinition()
    values = {name: prim.GetAttribute(name).Get() for name in _QUALITY_OVERRIDES
              if definition.GetAttributeDefinition(name)}
    for name in _IECS_QUALITY_OVERRIDES:
        if definition.GetAttributeDefinition(name) and prim.GetAttribute(name).HasAuthoredValueOpinion():
            values[name] = prim.GetAttribute(name).Get()
    return {"render_product": str(prim.GetPath()), "resolution": list(product.GetResolutionAttr().Get()),
            "settings": values}


def apply_balanced_render_profile(stage: Any, render_product_path: Any, *, dlss_mode: str = "balanced",
                                  iecs_primary: bool = False, edge_jobs: bool = False) -> bool:
    """Reduce RTX work for the shared stream through its USD session layer."""
    from pxr import Sdf, Usd, UsdRender  # type: ignore

    if not render_product_path:
        return False
    product = UsdRender.Product.Get(stage, render_product_path)
    if not product:
        return False
    prim = product.GetPrim()
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        if dlss_mode == "quality":
            # Use Kit's RenderProduct APIs. Creating an arbitrary lookalike
            # attribute also succeeds in USD, even when Hydra cannot consume it.
            definition = prim.GetPrimDefinition()
            for name, value in _QUALITY_OVERRIDES.items():
                if not definition.GetAttributeDefinition(name):
                    return False
                options = prim.GetAttribute(name).GetMetadata("allowedTokens")
                if options and value not in options:
                    return False
            if not all(prim.GetAttribute(name).Set(value) for name, value in _QUALITY_OVERRIDES.items()):
                return False
            if iecs_primary or edge_jobs:
                # Versions with fewer advanced RTX controls can still use Quality.
                for name, value in _IECS_QUALITY_OVERRIDES.items():
                    if definition.GetAttributeDefinition(name):
                        prim.GetAttribute(name).Set(value)
        overrides = (
            # Stream through newly visible yard/crane materials without blocking
            # a frame for synchronous material loading or MDL warmup.
            ("omni:rtx:material:db:syncLoads", Sdf.ValueTypeNames.Bool, False),
            ("omni:rtx:scene:hydra:materialSyncLoads", Sdf.ValueTypeNames.Bool, False),
            ("omni:rtx:scene:hydra:mdlMaterialWarmup", Sdf.ValueTypeNames.Bool, False),
        )
        if dlss_mode != "quality":
            overrides += (("omni:rtx:post:dlss:execMode", Sdf.ValueTypeNames.Token, dlss_mode),
                          ("omni:rtx:dlss:frameGeneration", Sdf.ValueTypeNames.Bool, False))
        return all(prim.CreateAttribute(name, type_name, custom=False).Set(value) for name, type_name, value in overrides)


def start_viewport_only_livestream(
    http_port: int = DEFAULT_HTTP_PORT,
    signal_port: int = DEFAULT_SIGNAL_PORT,
    stream_port: int = DEFAULT_STREAM_PORT,
    target_fps: int = DEFAULT_TARGET_FPS,
    width: int = DEFAULT_STREAM_WIDTH,
    height: int = DEFAULT_STREAM_HEIGHT,
    camera_path: str | None = None,
    hide_kit_ui: bool = True,
    read_only: bool = True,
    allow_dynamic_resize: bool = True,
) -> str:
    """Enable WebRTC streaming and show only the RTX viewport in the stream."""

    import carb.settings  # type: ignore

    _configure_livestream(
        http_port, signal_port, stream_port, target_fps, width, height,
        allow_dynamic_resize=allow_dynamic_resize,
    )

    settings = carb.settings.get_settings()
    from spectator_stream import configure_spectator
    iecs_primary = bool(settings.get("/smartport/webrtc/iecsPrimary"))
    if not iecs_primary:
        configure_spectator(settings)
    settings.set("/smartport/webrtc/browserAgentOnly", True)
    if hide_kit_ui:
        # Capture before hideUi mutates the existing viewport flags so the
        # normal docked layout can be restored accurately later.
        _capture_viewport_window_state()
    settings.set("/app/window/hideUi", bool(hide_kit_ui))
    settings.set("/app/docks/disabled", bool(hide_kit_ui))
    settings.set("/app/viewport/defaults/noTitleBar", bool(hide_kit_ui))
    _set_viewport_read_only(read_only)
    if hide_kit_ui:
        _install_viewport_restore_hotkey()
        _hide_non_viewport_windows()
        _start_editor_chrome_guard()
        # Establish the exact capture geometry before the primary stream starts.
        _fit_viewport_to_main_window(int(width), int(height))
    else:
        _stop_editor_chrome_guard()
        _set_editor_menu_hidden(False)

    for ext_id in (
        "omni.kit.livestream.webrtc",
        "omni.kit.livestream.app",
        "omni.services.transport.server.http",
        "omni.services.livestream.webrtc",
    ):
        _enable_extension(ext_id)

    if camera_path is None:
        import omni.usd
        camera_path = authored_start_camera(omni.usd.get_context().get_stage())
    if camera_path is None:
        camera_path = _start_rtg_camera_follow()
    else:
        _stop_rtg_camera_follow()
    _set_viewport_camera(camera_path)

    if hide_kit_ui:
        _schedule_viewport_fit(int(width), int(height))

    url = f"http://localhost:{int(http_port)}"
    print(f"[RTG Viewport Stream] viewport-only WebRTC page: {url}")
    print(
        f"[RTG Viewport Stream] stream profile: {int(width)}x{int(height)} "
        f"@ {int(target_fps)} FPS"
    )
    if iecs_primary:
        print("[RTG Viewport Stream] IECS primary video; camera navigation via workbench")
    elif read_only:
        print(
            "[RTG Viewport Stream] click inspection enabled; native camera controls preserved"
        )
    print("[RTG Viewport Stream] restore Kit UI with restore_kit_ui()")
    return url


def restore_kit_ui() -> None:
    """Restore normal Kit docking/UI after viewport-only streaming setup."""

    import carb.settings  # type: ignore

    settings = carb.settings.get_settings()
    _stop_editor_chrome_guard()
    settings.set("/smartport/webrtc/browserAgentOnly", False)
    settings.set("/app/window/hideUi", False)
    settings.set("/app/docks/disabled", False)
    settings.set("/app/viewport/defaults/noTitleBar", False)
    _set_editor_menu_hidden(False)
    _remove_viewport_restore_hotkey()
    _stop_rtg_camera_follow()
    _set_viewport_read_only(False)
    previous = getattr(builtins, "_rtg_viewport_fit_sub", None)
    if previous is not None:
        try:
            previous.unsubscribe()
        except Exception:
            pass
        builtins._rtg_viewport_fit_sub = None
    _restore_viewport_window_state()
    try:
        import omni.ui as ui  # type: ignore

        for title in (
            "Stage",
            "Layer",
            "Render Settings",
            "Property",
            "Content",
            "Console",
            "Script Editor",
        ):
            try:
                ui.Workspace.show_window(title, True)
            except Exception:
                pass
    except Exception:
        pass
    print("[RTG Viewport Stream] Kit UI restore requested")


def enable_viewport_interaction() -> None:
    """Re-enable local viewport selection/camera interaction after read-only streaming."""

    import carb.settings  # type: ignore

    settings = carb.settings.get_settings()
    settings.set("/app/window/drawMouse", True)
    settings.set("/persistent/app/viewport/coiDoubleClick", True)
    settings.set("/persistent/app/viewport/coiDoubleClickObjectOnly", True)
    settings.set("/persistent/app/viewport/pickingMode", "type:ALL")
    settings.set("/persistent/app/viewport/pickingModeNoKinds", True)
    settings.set("/persistent/app/viewport/pickingModeIncludeRef", True)
    settings.set("/exts/omni.kit.viewport.window/startup/cameraManipulator/enabled", True)
    settings.set("/exts/omni.kit.viewport.window/startup/selectionManipulator/enabled", True)
    _set_viewport_read_only(False)
    _enable_existing_viewport_interaction()
    try:
        import omni.ui as ui  # type: ignore

        ui.Workspace.show_window("Viewport", True)
    except Exception:
        pass
    print("[RTG Viewport Stream] viewport interaction restored")


def print_viewport_interaction_status() -> None:
    """Print key viewport interaction settings and the current USD selection."""

    import carb.settings  # type: ignore

    settings = carb.settings.get_settings()
    paths = (
        "/app/window/hideUi",
        "/app/docks/disabled",
        "/app/window/drawMouse",
        "/persistent/app/viewport/coiDoubleClick",
        "/persistent/app/viewport/coiDoubleClickObjectOnly",
        "/persistent/app/viewport/pickingMode",
        "/persistent/app/viewport/pickingModeNoKinds",
        "/persistent/app/viewport/pickingModeIncludeRef",
        "/exts/omni.kit.viewport.window/startup/cameraManipulator/enabled",
        "/exts/omni.kit.viewport.window/startup/selectionManipulator/enabled",
    )
    for path in paths:
        try:
            print(f"[RTG Viewport Stream] {path} = {settings.get(path)}")
        except Exception as exc:
            print(f"[RTG Viewport Stream] {path} unavailable: {exc}")
    try:
        import omni.usd  # type: ignore

        selected = list(omni.usd.get_context().get_selection().get_selected_prim_paths())
        print(f"[RTG Viewport Stream] selected prims = {selected}")
    except Exception as exc:
        print(f"[RTG Viewport Stream] selection query unavailable: {exc}")


def select_primary_rtg(path: str = PRIMARY_RTG_PATH) -> str:
    """Select the primary RTG root in the current USD stage."""

    import omni.usd  # type: ignore

    selection = omni.usd.get_context().get_selection()
    try:
        selection.set_selected_prim_paths([path], False)
    except Exception:
        selection.clear_selected_prim_paths()
        selection.set_prim_path_selected(path, True, True, True, True)
    print(f"[RTG Viewport Stream] selected: {path}")
    return path


def select_primary_rtg_and_frame(path: str = PRIMARY_RTG_PATH) -> str:
    """Select the primary RTG and ask the active viewport to frame/focus it."""

    selected = select_primary_rtg(path)
    try:
        from omni.kit.viewport.utility import frame_viewport_selection  # type: ignore

        frame_viewport_selection()
        print("[RTG Viewport Stream] frame_viewport_selection requested")
        return selected
    except Exception:
        pass

    try:
        from omni.kit.viewport.utility import get_active_viewport_window  # type: ignore

        viewport_window = get_active_viewport_window()
        viewport_api = getattr(viewport_window, "viewport_api", None)
        for method_name in (
            "frame_selection",
            "focus_selection",
            "frame_selected",
            "focus_selected",
        ):
            method = getattr(viewport_api, method_name, None)
            if callable(method):
                method()
                print(f"[RTG Viewport Stream] {method_name} requested")
                return selected
    except Exception as exc:
        print(f"[RTG Viewport Stream] frame selected fallback failed: {exc}")

    print("[RTG Viewport Stream] selected RTG; press F in the viewport to frame it")
    return selected


def start_stream_for_wpf(**kwargs: Any) -> str:
    """Alias with a WPF-oriented name for Script Editor use."""

    return start_viewport_only_livestream(**kwargs)


def start_viewport_only_livestream_1080p(**kwargs: Any) -> str:
    """Start viewport-only streaming at a sharp, stable 1920x1080 and 60 FPS."""

    kwargs.setdefault("width", DEFAULT_STREAM_WIDTH)
    kwargs.setdefault("height", DEFAULT_STREAM_HEIGHT)
    kwargs.setdefault("target_fps", DEFAULT_TARGET_FPS)
    return start_viewport_only_livestream(**kwargs)


def start_viewport_only_livestream_2k(**kwargs: Any) -> str:
    """Request QHD (2560x1440) and allow browser/OS resolution renegotiation."""
    kwargs.setdefault("width", QHD_STREAM_WIDTH)
    kwargs.setdefault("height", QHD_STREAM_HEIGHT)
    kwargs.setdefault("target_fps", DEFAULT_TARGET_FPS)
    return start_viewport_only_livestream(**kwargs)
