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


async def run_aiv_follow(app, viewport, runtime, folder):
    """Only the explicit follow demo starts work. Never replace a browser's active job."""
    deadline = time.monotonic() + 180.
    while time.monotonic() < deadline:
        await app.next_update_async()
        if runtime.closed or runtime.last_error or runtime.fleet.owner or runtime.local_dispatch:
            return
        if runtime.setup is not None or runtime.command or runtime.show_parking:
            continue
        state = runtime.fleet.snapshot()
        if state['ready'] and state['online'] == sum(runtime.groups.values()):
            runtime.dispatch_jobs()
            runtime.auto_follow = True
            print('[IECS] Started 1000 orders with AIV guidance', flush=True)
            break
    else:
        print('[IECS] AIV fleet did not finish startup, leaving it undispatched', flush=True)
        return
    if os.getenv('SMARTPORT_CAPTURE_AIV_GUIDANCE') != '1':
        return
    from omni.kit.viewport.utility import capture_viewport_to_file
    for name, frames in [('departure', 30), ('road', 200), ('drive', 480)]:
        for _ in range(frames):
            while runtime.auto_follow and not runtime.closed and runtime.local_dispatch:
                await app.next_update_async()
            if runtime.closed or not runtime.local_dispatch:
                return
            await app.next_update_async()
        capture = capture_viewport_to_file(viewport, str(folder / ('aiv-' + name + '.png')))
        await capture.wait_for_result()


async def preview_aiv_guidance(app, viewport, runtime, folder):
    """Show the real bay exit and a sample number without starting the dispatcher."""
    from math import cos, degrees, sin
    from omni.kit.viewport.utility import capture_viewport_to_file
    from smartport.agent_panel.viewport_navigation import ViewportNavigation

    key = 'AIV50'
    for _ in range(2400):
        await app.next_update_async()
        if runtime.closed or runtime.last_error or runtime.fleet.owner or runtime.local_dispatch:
            return
        if runtime.setup is None and not runtime.show_parking and key in runtime.inspector.active:
            break
    else:
        return
    scene = runtime.scene
    display = runtime.ground_display()
    if display.vehicle or str(viewport.camera_path) != scene.parking_camera:
        return
    display.preview_exit(key)
    heading = scene.trucks.vehicles[key]['heading']
    nav = ViewportNavigation()
    nav.track_aiv(runtime.stage, viewport, scene.paths[key], scene.trucks.deck(key))
    # Show the entire exit across the crosswalk, including the first bend.
    nav.yaw, nav.pitch, nav.distance = degrees(heading) - 66., 31., 39.
    nav.pan = [9.5*cos(heading), 9.5*sin(heading)]
    nav.release_aiv(scene.paths[key])
    if os.getenv('SMARTPORT_CAPTURE_AIV_BANDS') == '1':
        from waisi_aiv_ribbons import BAND_COLORS
        display.configure(key, list(BAND_COLORS))
        sample = display.state()
        try:
            for _ in range(42):
                await app.next_update_async()
                if runtime.closed or runtime.fleet.owner or display.state() != sample:
                    return
            await capture_viewport_to_file(viewport, str(folder / 'aiv-bands.png')).wait_for_result()
        finally:
            if not runtime.closed and display.state() == sample:
                display.configure(key)
    for _ in range(56):
        await app.next_update_async()
        if runtime.closed or runtime.fleet.owner or display.preview is None:
            return
    await capture_viewport_to_file(viewport, str(folder / 'aiv-preview.png')).wait_for_result()
    print('[IECS] AIV guidance static preview saved', flush=True)


async def capture_aiv_parking(app, viewport, runtime, folder):
    """Optional startup diagnostic. Only capture the parked fleet before dispatch."""
    from omni.kit.viewport.utility import capture_viewport_to_file
    for _ in range(1800):
        await app.next_update_async()
        if runtime.closed or runtime.last_error or runtime.fleet.owner:
            return
        if runtime.setup is None and not runtime.show_parking:
            break
    else:
        return
    for _ in range(32):
        await app.next_update_async()
    if not runtime.closed and not runtime.fleet.owner and str(viewport.camera_path) == runtime.scene.parking_camera:
        capture = capture_viewport_to_file(viewport, str(folder / 'aiv-parking.png'))
        await capture.wait_for_result()
        if os.getenv('SMARTPORT_CAPTURE_AIV_DETAILS') == '1' and not runtime.fleet.owner:
            await capture_aiv_details(app, viewport, runtime, folder)


async def capture_aiv_details(app, viewport, runtime, folder):
    """Optional parked-vehicle check. Leave the user's view alone once they navigate."""
    from math import cos, sin
    from omni.kit.viewport.utility import capture_viewport_to_file
    from pxr import Gf, Sdf, Usd, UsdGeom
    from smartport.agent_panel.aiv_view import aiv_request, hit_aiv
    from smartport.agent_panel.viewport_navigation import ViewportNavigation

    scene, stage = runtime.scene, runtime.stage
    if runtime.closed or str(viewport.camera_path) != scene.parking_camera:
        return
    data = aiv_request(runtime, viewport, ViewportNavigation(), None, 'aiv-view',
                       {'vehicle': 'AIV01', 'layers': 'topology,conflict'})
    # Exercise the same render hit test as a click on a numbered deck.
    key = 'AIV13'
    point = viewport.world_to_ndc.Transform(scene.trucks.deck(key))
    w, h = viewport.resolution
    hit = []
    viewport.request_query((int((1.+point[0])*w/2), int((1.-point[1])*h/2)),
                           lambda path, *_: hit.append(str(path)))
    for _ in range(60):
        await app.next_update_async()
        if runtime.closed or runtime.fleet.owner or str(viewport.camera_path) != scene.parking_camera:
            return
        if hit:
            break
    data['sample_hit'] = dict(expected=key, found=hit_aiv(runtime, hit[0]) if hit else None, path=hit)
    (folder / 'aiv-view.json').write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    actor = scene.trucks.vehicles['AIV01']
    heading = actor['heading']
    front = Gf.Vec3d(cos(heading), sin(heading), 0.)
    target = actor['floor'] + front * 6.3 - Gf.Vec3d(0., 0., .65)
    path = scene.parking_camera + '_Detail'
    try:
        with Usd.EditContext(stage, scene.layer):
            camera = UsdGeom.Camera.Define(stage, path)
            camera.CreateHorizontalApertureAttr(36.)
            camera.CreateVerticalApertureAttr(20.25)
            camera.CreateFocalLengthAttr(40.)
            eye = target + front * 5. + Gf.Vec3d(0., 0., 2.7)
            camera.AddTransformOp().Set(Gf.Matrix4d().SetLookAt(eye, target, Gf.Vec3d.ZAxis()).GetInverse())
        viewport.camera_path = path
        for _ in range(28):
            await app.next_update_async()
            if runtime.closed or runtime.fleet.owner or str(viewport.camera_path) != path:
                return
        await capture_viewport_to_file(viewport, str(folder / 'aiv-light.png')).wait_for_result()
        # Verify paint, side stencils and roof IDs together on the outer bay.
        if runtime.closed or runtime.fleet.owner or str(viewport.camera_path) != path:
            return
        actor = scene.trucks.vehicles['AIV50']
        heading = actor['heading']
        front = Gf.Vec3d(cos(heading), sin(heading), 0.)
        left = Gf.Vec3d(-sin(heading), cos(heading), 0.)
        target = actor['floor'] + front * .9 + Gf.Vec3d(0., 0., .5)
        eye = target + front * 11. + left * 13. + Gf.Vec3d(0., 0., 8.5)
        with Usd.EditContext(stage, scene.layer):
            camera.MakeMatrixXform().Set(Gf.Matrix4d().SetLookAt(eye, target, Gf.Vec3d.ZAxis()).GetInverse())
        for _ in range(32):
            await app.next_update_async()
            if runtime.closed or runtime.fleet.owner or str(viewport.camera_path) != path:
                return
        await capture_viewport_to_file(viewport, str(folder / 'aiv-finish.png')).wait_for_result()
    finally:
        if str(viewport.camera_path) == path:
            viewport.camera_path = scene.parking_camera if not runtime.closed else '/World/Port_Overview'
        with Usd.EditContext(stage, scene.layer):
            stage.RemovePrim(Sdf.Path(path))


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


async def start_sim2real(app, context, config):
    # Sim2Real serves its own JPEG streams. Keep the default context empty so
    # neither the port renderer nor the live equipment synchronizer runs.
    await context.new_stage_async()
    context.get_stage().GetRootLayer().customLayerData = {"sim2realOnly": True}
    manager = app.get_extension_manager()
    manager.set_extension_enabled_immediate("omni.services.core", True)
    from omni.services.core import main
    from webrtc_auth import install_auth

    server = main.get_app()
    server.state.smartport_sim2real_only = True
    install_auth(server)
    # AgentWebBridge installs the workbench, API and static assets on a Kit update.
    required = {"/sim2real", "/api/sim2real/select", "/static/smartport-sim2real.js"}
    deadline = time.monotonic() + 30
    while not required.issubset({getattr(r, "path", None) for r in server.router.routes}):
        if time.monotonic() >= deadline:
            raise RuntimeError("Sim2Real HTTP routes were not registered")
        await app.next_update_async()
    manager.set_extension_enabled_immediate("omni.services.transport.server.http", True)
    if not manager.is_extension_enabled("omni.services.transport.server.http"):
        raise RuntimeError("Could not start Sim2Real HTTP transport")
    status = {"ready": True, "no_window": True, "sim2real_only": True, "stage": None,
              "viewer_url": f"http://localhost:{config['http_port']}/sim2real"}
    Path(config["status_path"]).write_text(json.dumps(status, indent=2), encoding="utf-8")
    print("[Smart Port Headless] Ready:", json.dumps(status), flush=True)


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
        scripts = str(Path(__file__).resolve().parent)
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
        if config.get("sim2real_only"):
            await start_sim2real(app, context, config)
            return
        session = fleet_mask = None
        if (os.environ.get("SMARTPORT_MONITOR_DIR") and os.environ.get("SMARTPORT_MONITOR_CAD") == "1"
                and Path(config["stage"]).name.casefold() == "waisi.usda"):
            from port_mqtt_vessels import vessel_session
            from port_mqtt_waisi import mask_demo_fleet
            session = vessel_session()
            fleet_mask = mask_demo_fleet(session)
            # On a renderer restart, retire the prior process's live status
            # and task leases while the existing collector waits for the USD.
            folder = Path(os.environ["SMARTPORT_MONITOR_DIR"])
            if (folder/"kit.json").exists() and not (folder/"stop").exists():
                (folder/"kit.json").write_text(json.dumps(dict(
                    updated=time.time(), link="starting", stage="waisi.usda",
                    pid=os.getpid(), task_requests=[])), encoding="utf8")
        success, error = await context.open_stage_async(
            config["stage"], session_layer_url=session.identifier if session else None)
        if not success:
            raise RuntimeError(f"Cannot open Smart Port stage: {error}")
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
                stage = context.get_stage()
                if path and sync_stream_background(stage, path):
                    return stage.GetPrimAtPath(path).GetAttribute("omni:rtx:background:source:type").Get()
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
            initial_mode = "quality" if render_profile == "adaptive" else render_profile
            if not stream.apply_balanced_render_profile(context.get_stage(), product_path, dlss_mode=initial_mode,
                                                       iecs_primary=iecs_primary, edge_jobs=bool(config.get("start_edge_jobs") or config.get("start_aiv_scale"))):
                print("[Smart Port Headless] RTX profile skipped: viewport or required RTX settings unavailable")
                render_profile = "scene"
        from waisi_performance import STREAM_TARGET, configure_monitor_product, monitor_profile
        fast_monitor = bool(os.environ.get("SMARTPORT_MONITOR_DIR") and
                            config["target_fps"] >= 60 and render_profile == "adaptive")
        if fast_monitor:
            configure_monitor_product(context.get_stage().GetPrimAtPath(product_path))
        settings.set_int(STREAM_TARGET, config["target_fps"] if render_profile == "adaptive" else 0)
        window = omni.appwindow.get_default_app_window()
        actual = (window.get_width(), window.get_height())
        if actual != requested:
            raise RuntimeError(f"Framebuffer {actual} differs from requested {requested}")
        frame_live_rtg = None
        if os.environ.get("SMARTPORT_MONITOR_DIR"):
            from port_mqtt_layer import follow
            asyncio.ensure_future(follow(context, os.environ["SMARTPORT_MONITOR_DIR"], config["target_fps"],
                                         fleet_mask=fleet_mask))
        if config.get("live_twin"):
            from waigaoqiao_iecs_runtime import survey_layout

            stage = context.get_stage()
            if survey_layout(stage):
                from waigaoqiao_twin_driver import control_twin
                from waigaoqiao_rtg220_live import DEVICE, uses_rtg220

                control_twin(stage, "start")
                if uses_rtg220(stage):
                    from smartport.agent_panel.runtime_catalog import INITIAL_LIVE_RTG_VIEW_SETTING

                    def frame_live_rtg():
                        settings.set_string(INITIAL_LIVE_RTG_VIEW_SETTING, DEVICE)
            else:
                from rtg_twin_state_receiver import start_live_driver

                start_live_driver()
        sky_source = sync_shared_sky()
        await app.next_update_async()
        viewport = shared_viewport()
        render_state = stream.read_stream_render_quality(context.get_stage(), viewport.render_product_path if viewport else None)
        render_state["use_usd_attributes"] = settings.get("/app/hydra/renderSettings/useUsdAttributes")
        if fast_monitor:
            from launch_kit_webrtc import MONITOR_RESOURCES
            render_state["monitor"] = monitor_profile(context.get_stage().GetPrimAtPath(viewport.render_product_path))
            render_state["resources"] = {key: settings.get(key) for key in MONITOR_RESOURCES}
        if viewport and viewport.resolution:
            render_state["texture_resolution"] = list(viewport.resolution)
            render_state["texture_scale"] = viewport.resolution_scale
        if (render_state.get("resolution") != list(requested)
                or render_state.get("texture_resolution") != list(requested)):
            raise RuntimeError(f"WebRTC viewport did not retain {requested}: {render_state}")
        if config.get('start_edge_fleet') or config.get('start_edge_jobs') or config.get('start_aiv_scale'):
            from smartport.agent_panel.project_interfaces import external_iecs
            from smartport.agent_panel.scene_runtime import SceneRuntime

            owner = SceneRuntime(Path(__file__).resolve().parents[2])
            owner.bind(context.get_stage())
            action = 'start_edge_jobs' if config.get('start_edge_jobs') else 'start_edge_fleet'
            runtime = external_iecs(owner, {'action': 'start_aiv_scale' if config.get('start_aiv_scale') else action})
            if config.get('start_aiv_scale') and os.getenv('SMARTPORT_PREVIEW_AIV_GUIDANCE') == '1':
                asyncio.ensure_future(preview_aiv_guidance(app, viewport, runtime, status_path.parent))
            elif config.get('run_aiv_follow'):
                runtime.process({'action': 'speed', 'value': 1})
                asyncio.ensure_future(run_aiv_follow(app, viewport, runtime, status_path.parent))
            elif config.get('start_aiv_scale') and os.getenv('SMARTPORT_CAPTURE_AIV_PARKING') == '1':
                asyncio.ensure_future(capture_aiv_parking(app, viewport, runtime, status_path.parent))
        status = {"ready": True, "no_window": True, "stage": context.get_stage_url(),
                  "framebuffer": list(actual),
                  "target_fps": settings.get("/exts/omni.kit.livestream.app/primaryStream/targetFps"),
                  "iecs_primary": iecs_primary,
                  "fabric_scene_delegate": bool(settings.get("/app/useFabricSceneDelegate")),
                  "render_profile": render_profile, "rtx_viewport": render_state,
                  "sky_background": sky_source or "scene",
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
