"""Open a local simulation in the native Smart Port Omniverse app."""

import asyncio
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path


SCRIPT = Path(__file__).resolve()
OMNIVERSE = SCRIPT.parents[1]
SCENE = OMNIVERSE / 'scenes/sim2real_rtg220.usda'
AIV_SCENE = OMNIVERSE / 'scenes/aiv_planning.usda'
TRANSFER_SCENE = OMNIVERSE / 'scenes/aiv_transfer.usda'
FLEET_SCENE = OMNIVERSE / 'scenes/aiv_fleet_transfer.usda'
CAMERA = '/World/Sim2Real/Cameras/Overview'


async def open_scene():
    import carb.settings
    import omni.kit.app
    import omni.usd
    from omni.kit.viewport.utility import get_active_viewport
    from pxr import Sdf

    context = omni.usd.get_context()
    settings = carb.settings.get_settings()
    scene = _scene(settings.get('/smartport/aivPlanning'), settings.get('/smartport/aivTransfer'),
                   settings.get('/smartport/aivFleet'))
    opened, error = await context.open_stage_async(str(scene))
    if not opened:
        raise RuntimeError(f'Could not open {scene}: {error}')
    for _ in range(60):
        await omni.kit.app.get_app().next_update_async()
        viewport = get_active_viewport()
        if viewport is not None:
            if scene == SCENE:
                viewport.camera_path = Sdf.Path(CAMERA)
            carb.settings.get_settings().set_bool(f'/persistent/app/viewport/{viewport.id}/guide/grid/visible', False)
            break
    print(f'[SmartPort] Native stage opened: {scene}', flush=True)


def _scene(aiv, transfer, fleet):
    if fleet:
        return FLEET_SCENE
    if transfer:
        return TRANSFER_SCENE
    return AIV_SCENE if aiv else SCENE


def launch(aiv=False, transfer=False, fleet=False, dispatch_center=False):
    fleet = fleet or dispatch_center
    transfer = transfer or fleet
    aiv = aiv or transfer
    scene = _scene(aiv, transfer, fleet)
    kit_root = Path(os.environ.get('SMARTPORT_KIT_ROOT', 'D:/Software/kit-app-template'))
    release = kit_root / '_build/windows-x86_64/release'
    executable = release / 'kit/kit.exe'
    experience = release / 'apps/smartport.rtg_composer.kit'
    for path in (executable, experience, scene):
        if not path.is_file():
            raise FileNotFoundError(path)
    log_directory = OMNIVERSE.parent / '.cache' / ('aiv-omniverse' if aiv else 'sim2real-omniverse')
    log_directory.mkdir(parents=True, exist_ok=True)
    log_path = log_directory / datetime.now().strftime('kit-%Y%m%d-%H%M%S-%f.log')
    command = [
        str(executable), str(experience), '--ext-folder', str(OMNIVERSE / 'extensions'),
        '--exec', f'"{SCRIPT.as_posix()}"', '--/app/content/emptyStageOnStart=true',
        '--/app/window/enabled=true', '--/app/window/width=1360', '--/app/window/height=850',
        '--/app/renderer/resolution/width=1160', '--/app/renderer/resolution/height=720',
        '--/app/settings/persistent=false', '--/app/viewport/autoFrame/mode=never',
        '--/app/viewport/grid/enabled=false', '--/app/viewport/createCameraModelRep=false',
    ]
    if aiv:
        command.extend(('--/smartport/aivPlanning=true', '--/rtx-transient/dlssg/enabled=false'))
    if transfer:
        command.append('--/smartport/aivTransfer=true')
    if fleet:
        command.append('--/smartport/aivFleet=true')
    if dispatch_center:
        command.append('--/smartport/aivDispatchCenter=true')
    with log_path.open('wb') as log:
        process = subprocess.Popen(command, cwd=release, stdin=subprocess.DEVNULL,
                                   stdout=log, stderr=subprocess.STDOUT)
    print(json.dumps({'pid': process.pid, 'stage': str(scene), 'log': str(log_path)}))


if 'omni.kit.app' in sys.modules:
    asyncio.ensure_future(open_scene())
elif __name__ == '__main__':
    launch(aiv='--aiv' in sys.argv, transfer='--aiv-transfer' in sys.argv, fleet='--aiv-fleet' in sys.argv,
           dispatch_center='--aiv-dispatch-center' in sys.argv)
