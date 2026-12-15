"""Kit --exec bootstrap for launch_kit_webrtc.py; keeps Agent HUD in the stream."""

import asyncio
import json
import os
from pathlib import Path
import sys
import time
import traceback

import carb.settings
import omni.appwindow
import omni.kit.app
import omni.usd


_sky_update = None


async def report_waisi_twin(context, stage, status, status_path, frame_rtg):
    from waigaoqiao_twin_driver import twin_status

    previous = None
    framed = False
    while context.get_stage() == stage:
        live = twin_status(stage)
        if not live.get("running"):
            return
        health = (live["applied_bay"], live["stale"], live["error"], live["message_panels"],
                  live["task_visuals"], live["task_visual_error"])
        if health != previous:
            previous = health
            status["live_twin"] = {key: live[key] for key in
                                   ("received", "applied", "applied_bay", "stale", "error",
                                    "gantry_plc_m", "gantry_station_m",
                                    "work_mode_indicator", "message_panels", "task_visuals", "task_visual_error")}
            status_path.write_text(json.dumps(status, indent=2, ensure_ascii=False), encoding="utf-8")
            print("[Smart Port Headless] RTG_220:", json.dumps(status["live_twin"], ensure_ascii=False))
        if live["applied"] and not framed:
            framed = True
            frame_rtg()
        await asyncio.sleep(.25)


async def start() -> None:
    global _sky_update
    config = json.loads(os.environ["SMARTPORT_HEADLESS_CONFIG"])
    status_path = Path(config["status_path"])
    app = omni.kit.app.get_app()
    settings = carb.settings.get_settings()
    try:
        if settings.get("/app/window/enabled"):
            raise RuntimeError("This entry point requires --no-window")
        for _ in range(12):
            await app.next_update_async()
        if config.get("usd_scene_delegate"):
            preference_key = "/persistent/app/useFabricSceneDelegate"
            preference = settings.get(preference_key)
            settings.set_bool("/app/useFabricSceneDelegate", False)
            # Composer mirrors the runtime toggle to Preferences.
            if preference is None:
                settings.destroy_item(preference_key)
            else:
                settings.set_bool(preference_key, preference)
        context = omni.usd.get_context()
        success, error = await context.open_stage_async(config["stage"])
        if not success:
            raise RuntimeError(f"Cannot open Smart Port stage: {error}")
        scripts = str(Path(__file__).resolve().parent)
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
        import rtg_viewport_only_livestream as stream
        from omni.kit.viewport.utility import get_active_viewport, get_viewport_from_window_name
        from smart_port_time_of_day import STREAM_SKY_SETTING, STREAM_SKY_SYNC_INTERVAL_SECONDS, sync_stream_background

        settings.set_bool(STREAM_SKY_SETTING, True)

        def shared_viewport():
            return get_viewport_from_window_name("Viewport") or get_active_viewport()

        next_sky_check = 0.0

        def sync_shared_sky(_event=None):
            nonlocal next_sky_check
            now = time.monotonic()
            if _event is not None and now < next_sky_check:
                return
            next_sky_check = now + STREAM_SKY_SYNC_INTERVAL_SECONDS
            try:
                viewport = shared_viewport()
                path = viewport.render_product_path if viewport is not None else None
                return bool(path) and sync_stream_background(context.get_stage(), path)
            except RuntimeError:
                # A viewport can be between render products during resize.
                return False

        sync_stream_background(context.get_stage())
        sync_shared_sky()
        # The viewport can replace its product during stream initialization.
        _sky_update = app.get_update_event_stream().create_subscription_to_pop(
            sync_shared_sky, name="smartport.webrtc.skyBackground")

        stream.start_viewport_only_livestream(
            width=config["width"], height=config["height"], target_fps=config["target_fps"],
            http_port=config["http_port"], signal_port=config["signal_port"],
            stream_port=config["stream_port"], hide_kit_ui=True, allow_dynamic_resize=False,
        )
        from omni.services.livestream.webrtc import extension as web_client
        from rtg_webrtc_viewer import install_viewer_page

        install_viewer_page(Path(web_client.__file__).parent / "web")
        from omni.services.core import main
        from webrtc_auth import install_auth
        install_auth(main.get_app())
        for _ in range(24):
            await app.next_update_async()
        render_profile = config.get("render_profile", "scene")
        from launch_kit_webrtc import PACED_RENDER_PROFILES, balanced_run_loop_settings

        iecs_primary = bool(settings.get("/smartport/webrtc/iecsPrimary"))
        if iecs_primary or render_profile in PACED_RENDER_PROFILES:
            # Late-loaded livestream extensions supply their own loop settings.
            for key, value in balanced_run_loop_settings(config["target_fps"]).items():
                settings.set(key, float(value) if key.endswith("/rateLimitFrequency") else value)
        # This launcher disables dynamic resize for both admin and IECS.
        # A QHD framebuffer alone can still contain an upscaled HD viewport.
        requested = (config["width"], config["height"])
        await stream.fit_fixed_stream_texture(app, shared_viewport(), *requested)
        if render_profile in PACED_RENDER_PROFILES:
            viewport = shared_viewport()
            product_path = viewport.render_product_path if viewport is not None else None
            if not stream.apply_balanced_render_profile(context.get_stage(), product_path, dlss_mode=render_profile,
                                                       iecs_primary=iecs_primary, edge_jobs=bool(config.get("start_edge_jobs"))):
                print("[Smart Port Headless] RTX profile skipped: viewport or required RTX settings unavailable")
                render_profile = "scene"
        window = omni.appwindow.get_default_app_window()
        actual = (window.get_width(), window.get_height())
        if actual != requested:
            raise RuntimeError(f"Framebuffer {actual} differs from requested {requested}")
        frame_live_rtg = None
        if config.get("live_twin"):
            from waigaoqiao_iecs_runtime import survey_layout

            stage = context.get_stage()
            if survey_layout(stage):
                from waigaoqiao_twin_driver import control_twin
                from waigaoqiao_rtg220_live import DEVICE, uses_rtg220

                control_twin(stage, "start")
                if uses_rtg220(stage):
                    from smartport.agent_panel.runtime_catalog import INITIAL_LIVE_RTG_VIEW_SETTING

                    frame_live_rtg = lambda: settings.set_string(INITIAL_LIVE_RTG_VIEW_SETTING, DEVICE)
            else:
                from rtg_twin_state_receiver import start_live_driver

                start_live_driver()
        sky_ready = sync_shared_sky()
        await app.next_update_async()
        viewport = shared_viewport()
        render_state = stream.read_stream_render_quality(context.get_stage(), viewport.render_product_path if viewport else None)
        render_state["use_usd_attributes"] = settings.get("/app/hydra/renderSettings/useUsdAttributes")
        if viewport and viewport.resolution:
            render_state["texture_resolution"] = list(viewport.resolution)
            render_state["texture_scale"] = viewport.resolution_scale
        if (render_state.get("resolution") != list(requested)
                or render_state.get("texture_resolution") != list(requested)):
            raise RuntimeError(f"WebRTC viewport did not retain {requested}: {render_state}")
        if config.get('start_edge_fleet') or config.get('start_edge_jobs'):
            from smartport.agent_panel.project_interfaces import external_iecs
            from smartport.agent_panel.scene_runtime import SceneRuntime

            owner = SceneRuntime(Path(__file__).resolve().parents[2])
            owner.bind(context.get_stage())
            external_iecs(owner, {'action': 'start_edge_jobs' if config.get('start_edge_jobs') else 'start_edge_fleet'})
        status = {"ready": True, "no_window": True, "stage": context.get_stage_url(),
                  "framebuffer": list(actual),
                  "target_fps": settings.get("/exts/omni.kit.livestream.app/primaryStream/targetFps"),
                  "iecs_primary": iecs_primary,
                  "fabric_scene_delegate": bool(settings.get("/app/useFabricSceneDelegate")),
                  "render_profile": render_profile, "rtx_viewport": render_state,
                  "sky_background": "color" if sky_ready else "scene",
                  "viewer_url": f"http://localhost:{config['http_port']}"}
        status_path.write_text(json.dumps(status, indent=2), encoding="utf-8")
        print("[Smart Port Headless] Ready:", json.dumps(status))
        if frame_live_rtg is not None:
            asyncio.ensure_future(report_waisi_twin(context, stage, status, status_path, frame_live_rtg))
    except Exception as exc:
        status_path.write_text(json.dumps({"ready": False, "error": str(exc)}), encoding="utf-8")
        traceback.print_exc()
        app.post_quit(1)


asyncio.ensure_future(start())
