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

        if render_profile in PACED_RENDER_PROFILES:
            # Late-loaded livestream extensions supply their own loop settings.
            for key, value in balanced_run_loop_settings(config["target_fps"]).items():
                settings.set(key, float(value) if key.endswith("/rateLimitFrequency") else value)
            viewport = shared_viewport()
            product_path = viewport.render_product_path if viewport is not None else None
            if not stream.apply_balanced_render_profile(context.get_stage(), product_path, dlss_mode=render_profile):
                print("[Smart Port Headless] RTX profile skipped: shared viewport render product unavailable")
                render_profile = "scene"
        window = omni.appwindow.get_default_app_window()
        actual = (window.get_width(), window.get_height())
        requested = (config["width"], config["height"])
        if actual != requested:
            raise RuntimeError(f"Framebuffer {actual} differs from requested {requested}")
        sky_ready = sync_shared_sky()
        status = {"ready": True, "no_window": True, "stage": context.get_stage_url(),
                  "framebuffer": list(actual), "target_fps": config["target_fps"],
                  "render_profile": render_profile, "sky_background": "color" if sky_ready else "scene",
                  "viewer_url": f"http://localhost:{config['http_port']}"}
        status_path.write_text(json.dumps(status, indent=2), encoding="utf-8")
        print("[Smart Port Headless] Ready:", json.dumps(status))
    except Exception as exc:
        status_path.write_text(json.dumps({"ready": False, "error": str(exc)}), encoding="utf-8")
        traceback.print_exc()
        app.post_quit(1)


asyncio.ensure_future(start())
