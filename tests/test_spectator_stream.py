from pathlib import Path
import importlib.util
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'omniverse/scripts'))
def load(name):
 spec=importlib.util.spec_from_file_location(name,ROOT/'omniverse/scripts'/f'{name}.py');m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m

def test_spectator_configuration_shares_fixed_framebuffer():
 values={}
 from types import SimpleNamespace
 load('spectator_stream').configure_spectator(SimpleNamespace(set=values.__setitem__))
 base='/exts/omni.kit.livestream.app'
 assert values[base+'/primaryStream/allowDynamicResize'] is False
 assert values[base+'/spectatorStream/0/signalPort']==49020
 assert values[base+'/spectatorStream/0/streamPort']==48000
 assert values[base+'/spectatorStream/0/streamType']=='webrtc'

def test_launcher_has_unique_stream_ports():
 cmd=load('launch_kit_webrtc').build_command(Path('D:/Software/kit-app-template'),2560,1440,60,8011,49100,47998)
 assert '--/exts/omni.kit.livestream.app/primaryStream/allowDynamicResize=false' in cmd
 assert '--/exts/omni.kit.livestream.app/spectatorStream/0/signalPort=49020' in cmd


def test_sim2real_only_runs_http_without_primary_or_spectator_streams():
    command = load('launch_kit_webrtc').build_command(
        Path('kit'), 640, 360, 60, 8011, 49100, 47998, sim2real_only=True)
    assert '--/exts/omni.services.transport.server.http/port=8011' in command
    assert not any('omni.kit.livestream.app' in option for option in command)
    assert '--/app/runLoops/main/rateLimitFrequency=60' in command


def test_production_monitor_skips_python_debugger_and_keeps_shared_streams():
    build = load('launch_kit_webrtc').build_command
    args = Path('kit'), 1920, 1080, 30, 8011, 49100, 47998
    regular = build(*args, render_profile='adaptive')
    monitor = build(*args, render_profile='adaptive', monitor=True)
    monitor.remove('--/exts/omni.kit.debug.python/mode=disabled')
    assert monitor == regular


def test_wait_monitor_reports_only_the_owned_child_access_violation(tmp_path, monkeypatch):
    from unittest.mock import patch
    launcher = load('launch_kit_webrtc')
    monkeypatch.setattr(launcher, 'PROJECT_ROOT', tmp_path)
    release = tmp_path/'_build/windows-x86_64/release'
    for path in (release/'kit/kit.exe', release/'apps/smartport.rtg_composer.kit', tmp_path/'waisi.usda'):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    monkeypatch.setenv('SMARTPORT_MONITOR_DIR', str(tmp_path))
    monkeypatch.setattr(sys, 'argv', ['launch', '--kit-root', str(tmp_path), '--stage',
                                     str(tmp_path/'waisi.usda'), '--wait-monitor'])
    with patch.object(launcher.socket, 'socket') as probe, patch.object(launcher.subprocess, 'Popen') as spawn:
        probe.return_value.__enter__.return_value.connect_ex.return_value = 1
        child = spawn.return_value
        child.pid = 12345
        for code, expected in ((3221225477,75), (-1073741819,75), (0,0), (1,1), (75,1)):
            child.wait.return_value = code
            assert launcher.main() == expected
        assert child.wait.call_count == 5


def test_high_rate_monitor_keeps_1080p_and_scopes_the_gpu_budget():
    launcher = load('launch_kit_webrtc')
    args = Path('kit'), 1920, 1080, 60, 8011, 49100, 47998
    cmd = launcher.build_command(*args, render_profile='adaptive', monitor=True)
    base = '--/exts/omni.kit.livestream.app/'
    for option in ('width=1920', 'height=1080', 'targetFps=60'):
        assert base+'primaryStream/'+option in cmd
    assert base+'spectatorStream/0/targetFps=30' in cmd
    assert '--/rtx-transient/dlssg/enabled=false' in cmd
    assert '--/rtx/rtpt/lightcache/cached/enabled=false' in cmd
    for other in (launcher.build_command(*args, render_profile='adaptive'),
                  launcher.build_command(*args, render_profile='quality', monitor=True)):
        assert not any(x.startswith('--'+key+'=') for x in other for key in launcher.MONITOR_RESOURCES)


def test_iecs_primary_reserves_one_high_rate_stream():
    args = (Path('kit'), 1920, 1080, 120, 8011, 49100, 47998)
    command = load('launch_kit_webrtc').build_command(*args, render_profile='performance', iecs_primary=True)
    assert '--/smartport/webrtc/iecsPrimary=true' in command
    assert '--/app/window/blockAllInput=true' in command
    assert not any('/spectatorStream/' in setting for setting in command)
    assert '--/exts/omni.kit.livestream.app/primaryStream/targetFps=120' in command
    assert '--/app/viewport/defaults/tickRate=120' in command
    assert '--/app/runLoops/main/rateLimitFrequency=120' in command
    scene = load('launch_kit_webrtc').build_command(*args, iecs_primary=True)
    assert '--/app/runLoops/main/rateLimitFrequency=120' in scene

def test_balanced_launcher_matches_kit_render_and_update_rate_limits():
    build_command = load('launch_kit_webrtc').build_command
    kit = Path('D:/Software/kit-app-template')
    balanced = build_command(kit, 1920, 1080, 30, 8011, 49100, 47998, render_profile='balanced')
    for loop in ('main', 'present', 'rendering_0', 'rendering_1'):
        prefix = f'--/app/runLoops/{loop}/'
        assert prefix + 'rateLimitEnabled=true' in balanced
        assert prefix + 'rateLimitFrequency=60' in balanced
        assert prefix + 'rateLimitUsePrecisionSleep=true' in balanced
        assert prefix + 'syncToPresent=false' in balanced
    assert '--/app/runLoopsGlobal/syncToPresent=false' in balanced
    assert '--/app/viewport/defaults/tickRate=60' in balanced
    assert '--/persistent/app/viewport/defaults/tickRate=60' in balanced
    assert '--/exts/omni.kit.renderer.core/present/enabled=true' in balanced
    assert '--/exts/omni.kit.renderer.core/present/presentAfterRendering=true' in balanced
    assert '--/exts/omni.kit.viewport.menubar.framerate/currentPreset=balanced' in balanced
    assert '--/rtx-transient/dlssg/enabled=false' in balanced
    assert '--/exts/omni.kit.livestream.app/spectatorStream/0/targetFps=30' in balanced
    performance = build_command(kit, 1920, 1080, 30, 8011, 49100, 47998, render_profile='performance')
    assert performance == balanced
    assert build_command(kit, 1920, 1080, 30, 8011, 49100, 47998, render_profile='adaptive') == balanced
    scene = build_command(kit, 2560, 1440, 60, 8011, 49100, 47998)
    assert not any(argument.startswith('--/app/runLoops') for argument in scene)
    assert '--/app/viewport/defaults/tickRate=0' in scene
    assert not any('/present/' in argument or '/currentPreset=' in argument or 'dlssg/enabled' in argument
                   for argument in scene)


def test_connection_profiles_match_the_shared_framebuffer():
 from types import SimpleNamespace
 spectator=load('spectator_stream')
 launcher=load('launch_kit_webrtc')
 for width,height,fps in ((1920,1080,30),(2560,1440,60)):
  command=launcher.build_command(Path('D:/Software/kit-app-template'),width,height,fps,8011,49100,47998)
  settings = {}
  for argument in command:
   if argument.startswith('--'+spectator.LIVESTREAM_SETTINGS):
    key,value=argument[2:].split('=',1)
    settings[key]=int(value) if value.isdigit() else value
  for index in range(len(spectator.SPECTATOR_SIGNAL_PORTS)):
   profile = spectator.spectator_stream_profile(index, SimpleNamespace(get=settings.get))
   assert profile == {'width':width,'height':height,'targetFps':30}
