"""Launch the installed Smart Port Composer as a windowless WebRTC server."""

from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import socket
import subprocess
from spectator_stream import SPECTATOR_SIGNAL_PORTS, SPECTATOR_TARGET_FPS


PROJECT_ROOT = Path(__file__).resolve().parents[2]
PACED_RENDER_PROFILES = ("balanced", "performance", "quality", "adaptive")

# Reserve memory for geometry, the live CAD fleet and WebRTC surfaces before
# Kit opens the stage. These settings are local to the headless monitor.
MONITOR_RESOURCES = {
    "/rtx-transient/resourcemanager/enableTextureStreaming": True,
    "/rtx-transient/resourcemanager/texturestreaming/memoryBudget": .16,
    "/rtx-transient/resourcemanager/texturestreaming/streamingBudgetMB": 32,
    "/rtx-transient/resourcemanager/maxMipCount": 12,
    "/rtx-transient/resourcemanager/compressionMipSizeThreshold": 256,
    "/rtx/rtpt/lightcache/cached/enabled": False,
}


def balanced_run_loop_settings(fps: int) -> dict[str, bool | int | str]:
    rate = max(2 * SPECTATOR_TARGET_FPS, fps)
    settings = {
        "/app/runLoopsGlobal/syncToPresent": False,
        "/exts/omni.kit.renderer.core/present/enabled": True,
        "/exts/omni.kit.renderer.core/present/presentAfterRendering": True,
        "/rtx-transient/dlssg/enabled": False,
        # An unmatched menu preset avoids a late Kit preset overwriting the limits.
        "/exts/omni.kit.viewport.menubar.framerate/currentPreset": "balanced",
    }
    for loop in ("main", "present", "rendering_0", "rendering_1"):
        prefix = f"/app/runLoops/{loop}/"
        settings.update({prefix + "rateLimitEnabled": True,
                         prefix + "rateLimitFrequency": rate,
                         prefix + "rateLimitUsePrecisionSleep": True,
                         prefix + "syncToPresent": False})
    return settings


def build_command(kit_root: Path, width: int, height: int, fps: int,
                  http_port: int, signal_port: int, stream_port: int, *,
                  render_profile: str = "scene", iecs_primary: bool = False,
                  sim2real_only: bool = False, monitor: bool = False) -> list[str]:
    release = kit_root / "_build/windows-x86_64/release"
    bootstrap = PROJECT_ROOT / "omniverse/scripts/start_headless_webrtc.py"
    paced = sim2real_only or iecs_primary or render_profile in PACED_RENDER_PROFILES
    loop_rate = max(2 * SPECTATOR_TARGET_FPS, fps) if paced else 0
    command = [
        str(release / "kit/kit.exe"),
        str(release / "apps/smartport.rtg_composer.kit"),
        "--no-window",
        "--ext-folder", str(PROJECT_ROOT / "omniverse/extensions"),
        "--exec", f'"{bootstrap.as_posix()}"',
        "--/app/content/emptyStageOnStart=true",
        "--/app/window/enabled=false",
        "--/app/window/scaleToMonitor=false",
        "--/app/window/dpiScaleOverride=1.0",
        f"--/app/window/width={width}",
        f"--/app/window/height={height}",
        f"--/app/renderer/resolution/width={width}",
        f"--/app/renderer/resolution/height={height}",
        "--/app/renderer/skipWhileMinimized=false",
        f"--/app/viewport/defaults/tickRate={loop_rate}",
        f"--/persistent/app/viewport/defaults/tickRate={loop_rate}",
        "--/app/viewport/outline/enabled=false",
        "--/app/viewport/createCameraModelRep=false",
        "--/app/viewport/defaults/hud/visible=false",
        "--/smartport/webrtc/browserAgentOnly=true",
        f"--/exts/omni.services.transport.server.http/port={http_port}",
    ]
    if monitor:
        # Composer's developer bundle normally starts debugpy on every launch.
        # Keep tracing off the production update thread. Kit starts a debugger
        # only for its 'listen' and 'connect' modes.
        command.append("--/exts/omni.kit.debug.python/mode=disabled")
        if fps >= 60 and render_profile == "adaptive":
            command.extend(f"--{key}={str(value).lower()}" for key, value in MONITOR_RESOURCES.items())
    if not sim2real_only:
        command.extend(stream_settings(width, height, fps, signal_port, stream_port, iecs_primary))
    if iecs_primary:
        command.extend(("--/smartport/webrtc/iecsPrimary=true", "--/app/window/blockAllInput=true"))
    if loop_rate:
        # Apply limits before Kit starts its run loops. Independent pacing also
        # works before the headless renderer starts producing present events.
        command.extend(f"--{key}={str(value).lower()}" for key, value in balanced_run_loop_settings(fps).items())
    return command


def stream_settings(width: int, height: int, fps: int, signal_port: int, stream_port: int,
                    iecs_primary: bool) -> list[str]:
    return [
        "--/exts/omni.kit.livestream.app/primaryStream/allowDynamicResize=false",
        f"--/exts/omni.kit.livestream.app/primaryStream/width={width}",
        f"--/exts/omni.kit.livestream.app/primaryStream/height={height}",
        f"--/exts/omni.kit.livestream.app/primaryStream/signalPort={signal_port}",
        f"--/exts/omni.kit.livestream.app/primaryStream/streamPort={stream_port}",
        f"--/exts/omni.kit.livestream.app/primaryStream/targetFps={fps}",
        *[
            f"--/exts/omni.kit.livestream.app/spectatorStream/{index}/{key}={value}"
            for index, port in enumerate(() if iecs_primary else SPECTATOR_SIGNAL_PORTS)
            for key, value in {
                "streamType": "webrtc", "signalPort": port, "streamPort": 48000 + index * 2,
                "targetFps": SPECTATOR_TARGET_FPS, "width": width, "height": height, "allowDynamicResize": "false",
            }.items()
        ],
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kit-root", type=Path,
                        default=Path(os.environ.get("SMARTPORT_KIT_ROOT", "D:/Software/kit-app-template")))
    parser.add_argument("--stage", type=Path, help="USD stage to open (defaults to the configured project stage)")
    parser.add_argument("--sim2real-only", action="store_true",
                        help="Serve Sim2Real via HTTP without a persistent port scene or WebRTC streams")
    parser.add_argument("--usd-scene-delegate", action="store_true",
                        help="Use the USD scene delegate for this Kit launch")
    parser.add_argument("--live-twin", action="store_true",
                        help="Start the live TwinState receiver after opening the stage")
    parser.add_argument("--width", type=int, default=2560)
    parser.add_argument("--height", type=int, default=1440)
    parser.add_argument("--fps", type=int, default=60)
    parser.add_argument("--iecs-primary", action="store_true",
                        help="Reserve the primary video stream for IECS and omit shared spectator streams")
    fleet_mode = parser.add_mutually_exclusive_group()
    fleet_mode.add_argument("--start-edge-fleet", action="store_true",
                            help="Start the local 76-device synchronized motion test when the Waisi IECS workbench opens")
    fleet_mode.add_argument("--start-aiv-scale", action="store_true",
                            help="Mount 50 numbered AIVs and 46 cranes on 96 edge ports, waiting for dispatch")
    parser.add_argument("--run-aiv-follow", action="store_true",
                        help="With --start-aiv-scale, dispatch the 1000-order test and follow a moving AIV at 1x")
    fleet_mode.add_argument("--start-edge-jobs", action="store_true",
                            help="Open 76 digital equipment endpoints and wait for the external IECS job script")
    parser.add_argument("--render-profile", choices=("scene", *PACED_RENDER_PROFILES), default="scene",
                        help="RTX profile for the shared viewport (default: scene)")
    parser.add_argument("--http-port", type=int, default=8011)
    parser.add_argument("--signal-port", type=int, default=49100)
    parser.add_argument("--stream-port", type=int, default=47998)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--wait-monitor", action="store_true",
                        help="Report the exit of this specific Kit child to its read-only collector")
    args = parser.parse_args()
    if args.sim2real_only:
        if (args.stage or args.live_twin or args.iecs_primary or args.start_edge_fleet
                or args.start_edge_jobs or args.start_aiv_scale or args.run_aiv_follow):
            parser.error("--sim2real-only cannot run a shared stage, live twin or IECS fleet")
        # The tiny Kit window is never streamed. Each camera keeps its native resolution.
        args.width, args.height, args.fps = 640, 360, 60
        args.usd_scene_delegate = True
        args.stage = PROJECT_ROOT / "omniverse/scenes/sim2real_yard.usda"
    elif args.stage is None:
        config_path = PROJECT_ROOT / "omniverse/config/project.json"
        project = json.loads(config_path.read_text(encoding="utf-8"))
        args.stage = config_path.parent / project.get("webStage", project["stage"])
    if min(args.width, args.height, args.fps) <= 0 or args.width % 2 or args.height % 2:
        parser.error("Width and height must be positive even numbers; FPS must be positive")
    if (args.start_edge_fleet or args.start_edge_jobs or args.start_aiv_scale) and (
            args.live_twin or args.stage.name.casefold() != 'waisi.usda'):
        parser.error("Edge fleet modes require the waisi.usda stage without --live-twin")
    if args.start_edge_fleet and not args.iecs_primary:
        parser.error("The automatic motion test requires --iecs-primary")
    if args.run_aiv_follow and not (args.start_aiv_scale and args.iecs_primary):
        parser.error("--run-aiv-follow requires --start-aiv-scale and --iecs-primary")
    if any(not 1 <= port <= 65535 for port in (args.http_port, args.signal_port, args.stream_port)):
        parser.error("Ports must be between 1 and 65535")
    monitor = bool(os.environ.get("SMARTPORT_MONITOR_DIR"))
    if args.wait_monitor and not monitor:
        parser.error("--wait-monitor requires a monitor session")
    command = build_command(args.kit_root.resolve(), args.width, args.height, args.fps,
                            args.http_port, args.signal_port, args.stream_port,
                            render_profile=args.render_profile, iecs_primary=args.iecs_primary,
                            sim2real_only=args.sim2real_only, monitor=monitor)
    for path in (Path(command[0]), Path(command[1]), args.stage):
        if not path.is_file():
            parser.error(f"Required file does not exist: {path}")
    stage_name = args.stage.name.casefold()
    default_vehicle_type = "ITK" if stage_name in {"waigaoqiao_kit.usda", "waisi.usda"} else "AIV"
    # A fleet session drives articulated instances every frame, including
    # when admin watches the primary stream and IECS uses a spectator stream.
    # Set both Composer settings before loading its scene, without persisting them
    # to the desktop application's preferences. An explicit USD override wins.
    fleet_renderer = ((monitor or args.iecs_primary or args.start_edge_jobs or args.start_aiv_scale) and stage_name == "waisi.usda"
                      and not args.live_twin and not args.usd_scene_delegate)
    usd_scene_delegate = args.usd_scene_delegate or (stage_name == "waisi.usda" and not fleet_renderer)
    if fleet_renderer:
        command.extend(("--/app/settings/persistent=false", "--/app/useFabricSceneDelegate=true",
                        "--/persistent/app/useFabricSceneDelegate=true"))
    iecs_vehicle_type = os.environ.get("SMARTPORT_IECS_VEHICLE_TYPE", default_vehicle_type)
    viewer_url = f"http://localhost:{args.http_port}" + ("/sim2real" if args.sim2real_only else "")
    if args.dry_run:
        print(json.dumps({"command": command, "stage": str(args.stage.resolve()),
                          "render_profile": args.render_profile, "usd_scene_delegate": usd_scene_delegate,
                          "live_twin": args.live_twin, "iecs_primary": args.iecs_primary, "start_edge_fleet": args.start_edge_fleet,
                          "start_edge_jobs": args.start_edge_jobs, "start_aiv_scale": args.start_aiv_scale,
                          "run_aiv_follow": args.run_aiv_follow,
                          "iecs_vehicle_type": iecs_vehicle_type,
                          "sim2real_only": args.sim2real_only, "viewer_url": viewer_url}, indent=2))
        return 0
    # Refuse to steal the existing stream or discard an open USD session.
    for port in ((args.http_port,) if args.sim2real_only else (args.http_port, args.signal_port)):
        with socket.socket() as probe:
            probe.settimeout(1)
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                parser.error(f"Port {port} is already in use. Save and close the running Kit app first.")
    speech_python=PROJECT_ROOT / '.cache/local-speech/venv/Scripts/python.exe'
    if not args.sim2real_only and speech_python.is_file():
        try:
            speech=subprocess.run([str(speech_python),str(PROJECT_ROOT/'services/local_speech/manage.py'),'start'],cwd=PROJECT_ROOT,capture_output=True,timeout=45,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            if speech.returncode:
                print('Local speech service was not started; the viewer will show its availability.')
        except (OSError,subprocess.TimeoutExpired):
            print('Local speech service is unavailable; continuing the WebRTC startup.')
    run_dir = PROJECT_ROOT / ".cache/webrtc-headless" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    run_dir.mkdir(parents=True)
    status_path = run_dir / "status.json"
    config = {"stage": str(args.stage.resolve()), "width": args.width, "height": args.height,
              "target_fps": args.fps, "http_port": args.http_port,
              "render_profile": args.render_profile, "sim2real_only": args.sim2real_only,
              "signal_port": args.signal_port, "stream_port": args.stream_port,
              "usd_scene_delegate": usd_scene_delegate, "live_twin": args.live_twin, "start_edge_fleet": args.start_edge_fleet,
              "start_edge_jobs": args.start_edge_jobs, "start_aiv_scale": args.start_aiv_scale,
              "run_aiv_follow": args.run_aiv_follow,
              "status_path": str(status_path)}
    environment = dict(os.environ, SMARTPORT_HEADLESS_CONFIG=json.dumps(config),
                       SMARTPORT_IECS_VEHICLE_TYPE=iecs_vehicle_type)
    # The authenticated viewer can connect before the viewport is registered.
    environment['SMARTPORT_MONITOR_ROAM'] = '1' if (
        monitor and stage_name == 'waisi.usda' and environment.get('SMARTPORT_MONITOR_CAD') == '1'
    ) else '0'
    with (run_dir / "kit.log").open("wb") as log:
        process = subprocess.Popen(command, cwd=Path(command[0]).parents[1], env=environment,
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    result = {"pid": process.pid, "viewer_url": viewer_url,
              "log": str(run_dir / "kit.log"), "status": str(status_path)}
    (PROJECT_ROOT / ".cache/webrtc-headless/latest.json").write_text(
        json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2), flush=True)
    if args.wait_monitor:
        # Keep the original process handle. A port check or a stale pid
        # cannot distinguish a native renderer crash from a manual stop.
        code = process.wait()
        if code & 0xffffffff == 0xc0000005:  # Windows STATUS_ACCESS_VIOLATION
            return 75
        return 1 if code else 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
