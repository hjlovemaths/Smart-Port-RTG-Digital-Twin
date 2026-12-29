"""Add a video-only default mode to Kit's installed WebRTC web client.

The stock client and SDK stay in place. ``?controls=1`` retains the original
connection controls, while the default page automatically connects at QHD.
"""

from __future__ import annotations

import argparse
from pathlib import Path


MARKER = "<!-- smartport-video-only-viewer-v1 -->"
VIEWER_HEAD = """
<!-- smartport-video-only-viewer-v1 -->
<script>
  if (location.pathname === '/rtg-driver') document.documentElement.classList.add('smartport-rtg-driver');
  if (location.pathname === '/rtg06-driver') document.documentElement.classList.add('smartport-rtg-driver','smartport-rtg06-driver');
  if (location.pathname === '/sts-driver') document.documentElement.classList.add('smartport-sts-driver');
  if (location.pathname === '/iecs') document.documentElement.classList.add('smartport-iecs');
  if (location.pathname === '/sim') document.documentElement.classList.add('smartport-sim');
  if (['/driver','/rtg-driver','/rtg06-driver','/sts-driver'].includes(location.pathname)) {
    document.documentElement.classList.add('smartport-driver','smartport-video-only');
  }
  if (new URLSearchParams(location.search).get('controls') !== '1') {
    document.documentElement.classList.add('smartport-video-only');
  }
</script>
<style>
  html.smartport-video-only,
  .smartport-video-only body {
    width: 100%; height: 100%; min-height: 0; margin: 0; padding: 0;
    overflow: hidden; background: #080d12; color: #e5edf5;
  }
  .smartport-video-only .container {
    position: fixed; inset: 0; width: 100%; height: 100%; min-height: 0;
    margin: 0; padding: 0;
  }
  .smartport-video-only h1,
  .smartport-video-only .control-panel { display: none; }
  .smartport-video-only .stream-content {
    position: absolute; inset: 0; width: 100%; height: 100%; min-height: 0;
    margin: 0; padding: 0; background: #080d12;
  }
  .smartport-video-only #remote-video {
    display: block;
    width: min(100vw, calc(100vh * var(--stream-ratio, 1.777777778)));
    height: min(100vh, calc(100vw / var(--stream-ratio, 1.777777778)));
    max-width: none; max-height: none;
    margin: 0; padding: 0; border: 0; object-fit: contain;
  }
  .smartport-video-only #loading-info {
    color: #d7e3ef; background: #101820dd; border-radius: 8px;
    pointer-events: auto; cursor: pointer;
  }
</style>
<script>
  if (new URLSearchParams(location.search).get('spectator') === '1') {
    document.documentElement.classList.add('smartport-spectator');
    const toggleSpectatorFullscreen = () => {
      const operation = document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen();
      operation.catch(error => console.warn('Fullscreen:', error));
    };
    document.addEventListener('DOMContentLoaded', () => {
      const button = document.createElement('button');
      button.id = 'spectator-fullscreen'; button.type = 'button'; button.textContent = '全屏';
      button.setAttribute('aria-label', '切换观众画面全屏');
      button.style.cssText = 'position:fixed;right:16px;top:16px;z-index:10000;padding:8px 14px;border:1px solid #8395a6;border-radius:6px;background:#18242de6;color:white;cursor:pointer;';
      button.addEventListener('click', toggleSpectatorFullscreen);
      document.addEventListener('fullscreenchange', () => {button.textContent = document.fullscreenElement ? '退出全屏' : '全屏';});
      document.body.appendChild(button);
    });
    // IECS handles camera gestures on window before this guard blocks any
    // remaining raw input from reaching the streaming SDK.
    const inputGuard = document.documentElement.classList.contains('smartport-iecs') ? document : window;
    for (const event of ['pointerdown','pointerup','pointermove','pointercancel','mousedown','mouseup','mousemove','wheel','dblclick','contextmenu','keydown','keyup','focusin','touchstart','touchmove','touchend','beforeinput','paste']) {
      inputGuard.addEventListener(event, e => {
        if (e.target.closest?.('.control-panel,input,select,button,#iecs-workbench,#iecs-aiv-card,#sim-workbench,#web-navigation,#web-agent,#web-agent-settings,#web-agent-response,#web-device-map,#web-container-info,#web-live-camera,#web-ship-scan,#web-yard-scan,.sts-report-panel') || !document.getElementById('remote-video')) return;
        if (event.startsWith('key') && (e.key === 'F11' || e.key === 'Escape')) { e.stopImmediatePropagation(); return; }
        if (event === 'dblclick') { e.preventDefault(); e.stopImmediatePropagation(); toggleSpectatorFullscreen(); return; }
        if (event.startsWith('key') && (e.ctrlKey || e.metaKey || e.altKey)) { e.stopImmediatePropagation(); return; }
        e.preventDefault(); e.stopImmediatePropagation();
      }, {capture:true, passive:false});
    }
  }
</script>
<link rel="stylesheet" href="/static/smartport-agent.css?v=44">
<link rel="stylesheet" href="/static/smartport-hdt.css?v=26">
<link rel="stylesheet" href="/static/smartport-hdt-realtime.css?v=2">
<link rel="stylesheet" href="/static/smartport-hdt-tablet.css?v=5">
<script type="module" src="/static/smartport-session.js?v=73"></script>
<link rel="stylesheet" href="/static/smartport-iecs.css?v=11">
<link rel="stylesheet" href="/static/smartport-aiv.css?v=1">
<script type="module" src="/static/smartport-aiv-scale-map.js?v=1"></script>
<script type="module" src="/static/smartport-aiv-scale.js?v=1"></script>
<script type="module" src="/static/smartport-aiv.js?v=1"></script>
<link rel="stylesheet" href="/static/smartport-aiv-inspector.css?v=5">
<script type="module" src="/static/smartport-aiv-inspector.js?v=5"></script>
<script type="module" src="/static/smartport-iecs.js?v=23"></script>
<link rel="stylesheet" href="/static/smartport-sim.css?v=4">
<script type="module" src="/static/smartport-sim.js?v=19"></script>
<script type="module" src="/static/smartport-agent.js?v=33"></script>
<script type="module" src="/static/smartport-navigation.js?v=46"></script>
<script type="module" src="/static/smartport-cinema.js?v=2"></script>
<script type="module" src="/static/smartport-driver.js?v=7"></script>
<script type="module" src="/static/smartport-rtg-driver.js?v=11"></script>
<script type="module" src="/static/smartport-sts-driver.js?v=5"></script>
"""


def build_viewer_page(stock_html: str) -> str:
    """Configure the vendor's viewer for the Smart Port routes and roles."""
    replacements = {
        """// Fallback to default configuration using library default signaling port
                        streamConfigurations = {
                            streams: [{
                                name: "Default Stream",
                                type: "primary",
                                port: 49100,
                                streamType: "webrtc",
                                description: "Default WebRTC stream (fallback)"
                            }]
                        };
                        populateStreamDropdown();
                        return streamConfigurations;""": """// The primary port can be reserved for another role.
                        streamConfigurations = {streams: []};
                        populateStreamDropdown();
                        loadingInfo.textContent = error.message || '画面配置获取失败，请刷新页面重试';
                        throw error;""",
        'throw new Error(`HTTP ${response.status}: ${response.statusText}`);': """const body = await response.json().catch(() => ({}));
                            throw new Error(typeof body?.detail === 'string' ? body.detail : `画面配置获取失败（HTTP ${response.status}）`);""",
        "streamConfigurations = await response.json();": """const config = await response.json();
                        const classes = document.documentElement.classList;
                        const rolePage = classes.contains('smartport-iecs') || classes.contains('smartport-sim') ||
                            classes.contains('smartport-driver') || classes.contains('smartport-spectator');
                        const iecsPrimary = classes.contains('smartport-iecs') && config.streams.length === 1 &&
                            config.streams[0].type === 'primary';
                        // Filter before populating controls so manual and automatic connections use the same assignment.
                        const streams = config.streams.filter(stream => Number.isInteger(stream.port) &&
                            stream.port > 0 && stream.port <= 65535 && (!rolePage || iecsPrimary || stream.type === 'spectator'));
                        streamConfigurations = {streams};""",
        "fetch('/api/stream-config')": "fetch('/api/stream-config' + (new URLSearchParams(location.search).get('spectator') === '1' ? '?spectator=1' : ''))",
        "const selectedStream = getSelectedStream();\n                        const resolution = getCurrentResolution();": """const selectedStream = getSelectedStream();
                        const resolution = selectedStream?.width && selectedStream?.height && !selectedStream.allowDynamicResize
                            ? {width: selectedStream.width, height: selectedStream.height}
                            : getCurrentResolution();""",
        "fps: 60,": """fps: selectedStream.targetFps || 60,
                                localizeTextInput: !document.documentElement.classList.contains('smartport-spectator'),
                                nativeTouchEvents: false,""",
        "</head>": VIEWER_HEAD + "\n</head>",
        "<title>Omniverse Kit WebRTC Streaming</title>": "<title>Smart Port · 港区视图</title>",
        "resolutionSelect.value = '1920x1080';": """const viewOnly = document.documentElement.classList.contains('smartport-video-only');
                const requestedResolution = new URLSearchParams(location.search).get('resolution');
                const validResolution = Object.hasOwn(StreamResolution, requestedResolution);
                resolutionSelect.value = document.documentElement.classList.contains('smartport-driver') ? '1280x720' :
                    (validResolution ? requestedResolution : '1920x1080');
                if (viewOnly) {
                    remoteVideo.removeAttribute('poster');
                    // The SDK maps input using the element's bounds. Keep
                    // those bounds equal to the visible video, without a
                    // letterbox inside the element that would offset clicks.
                    const fitStream = () => {
                        if (remoteVideo.videoWidth && remoteVideo.videoHeight) {
                            document.documentElement.style.setProperty('--stream-ratio',
                                remoteVideo.videoWidth / remoteVideo.videoHeight);
                        }
                    };
                    remoteVideo.addEventListener('loadedmetadata', fitStream);
                    remoteVideo.addEventListener('resize', fitStream);
                    loadingInfo.textContent = '正在连接港区画面…';
                    loadingInfo.addEventListener('click', () => {
                        if (!isConnected && !connectButton.disabled) connect();
                    });
                }""",
        "console.log('Stream configurations loaded');": """console.log('Stream configurations loaded');
                    if (!streamConfigurations.streams.length) { loadingInfo.textContent = '当前账号的画面尚未就绪'; return; }
                    if (document.documentElement.classList.contains('smartport-spectator')) resolutionSelect.disabled = true;
                    if (viewOnly && new URLSearchParams(location.search).get('autoconnect') !== '0') {
                        if (!document.documentElement.classList.contains('smartport-driver')) connect();
                        else if (window.smartportDriverReady && window.smartportDriverTransport !== 'jpeg') connect();
                        else window.addEventListener('smartport-driver-ready', () => {
                            if (window.smartportDriverTransport !== 'jpeg') connect();
                        }, {once:true});
                    }""",
        """window.addEventListener('beforeunload', () => {
                    if (isConnected) {
                        AppStreamer.terminate();
                    }
                });""": """// Also release a connecting/paused client when its page closes.
                // Otherwise a refresh can leave a pending streaming session.
                let streamReleased = false;
                const releaseStream = () => {
                    if (streamReleased || !(currentController || isConnected || isPaused)) return;
                    streamReleased = true;
                    try {
                        Promise.resolve(AppStreamer.terminate()).catch(error => console.warn('Stream cleanup:', error));
                    } catch (error) { console.warn('Stream cleanup:', error); }
                };
                window.addEventListener('beforeunload', releaseStream);
                window.addEventListener('pagehide', releaseStream);""",
    }
    for anchor, replacement in replacements.items():
        if stock_html.count(anchor) != 1:
            raise ValueError(f"Unsupported WebRTC client template: expected one {anchor!r}")
        stock_html = stock_html.replace(anchor, replacement, 1)
    return stock_html


def install_viewer_page(web_root: Path) -> Path:
    index = web_root / "index.html"
    backup = web_root / "index.smartport-original.html"
    current = index.read_text(encoding="utf-8")
    if MARKER in current:
        stock = backup.read_text(encoding="utf-8")
    else:
        stock = current
    # Validate before touching the installed client or its backup.
    result = build_viewer_page(stock)
    if MARKER not in current:
        backup.write_text(stock, encoding="utf-8")
    if current != result:
        temporary = index.with_suffix(".smartport-tmp")
        temporary.write_text(result, encoding="utf-8")
        temporary.replace(index)
    assets = Path(__file__).resolve().parents[1] / "web"
    for name in ("smartport-agent.js", "smartport-agent.css", "smartport-panel-drag.js", "smartport-sts-statistics.js", "smartport-navigation.js", "smartport-roam.js", "smartport-device-map.js", "smartport-map-controls.js", "smartport-port-basemap.json", "smartport-session.js", "smartport-speech.js", "smartport-recorder.js", "smartport-cinema.js"):
        (web_root / name).write_bytes((assets / name).read_bytes())
    for name in ("smartport-touch.js", "smartport-hdt-art.js", "smartport-hdt-tablet.css", "smartport-hdt.css", "smartport-hdt.js", "smartport-hdt-analysis.js", "smartport-hdt-realtime.js",
                 "smartport-hdt-realtime.css", "smartport-hdt-ships.js", "smartport-hdt-yard.js", "smartport-hdt-trucks.js",
                 "smartport-hdt-vehicles.js", "smartport-hdt-quay.js", "smartport-hdt-ship-bays.js", "smartport-hdt-eta.js",
                 "smartport-hdt-ship-3d.js", "smartport-hdt-hull.bin", "smartport-hdt-rtg.js"):
        (web_root / name).write_bytes((assets / name).read_bytes())
    return index


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--web-root", required=True, type=Path)
    args = parser.parse_args()
    print("Installed viewport-only web client:", install_viewer_page(args.web_root))
