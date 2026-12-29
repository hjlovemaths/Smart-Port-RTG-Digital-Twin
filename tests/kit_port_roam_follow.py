"""Exercise the production follow loop in Kit USD Python without Kit, RTX or MQTT."""
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

from pxr import Sdf, Usd, UsdGeom

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'omniverse/scripts'), str(ROOT/'omniverse/extensions/smartport.agent_panel')]
import port_mqtt_layer as monitor
from port_mqtt_vessels import vessel_session
from port_mqtt_view import CAMERA, OVERVIEW
from port_mqtt_waisi import mask_demo_fleet


class Updates:
    """Advance one Kit update at a time, including the one-second reporting clock."""

    def __init__(self):
        self.ready = asyncio.Event()
        self.now = time.time()

    async def next_update_async(self):
        await self.ready.wait()
        self.ready.clear()

    async def step(self, seconds=1/60):
        self.now += seconds
        self.ready.set()
        await asyncio.sleep(0)

    def time(self):
        return self.now

    perf_counter = time


async def exercise(folder):
    root = Sdf.Layer.FindOrOpen((ROOT/'omniverse/scenes/waisi.usda').as_posix())
    session = vessel_session()
    original = list(session.subLayerPaths)
    mask = mask_demo_fleet(session)
    stage = Usd.Stage.Open(root, session)
    context = SimpleNamespace(get_stage=lambda: stage)
    viewport = SimpleNamespace(camera_path=OVERVIEW, resolution=(1920,1080), render_product_path=None)
    server = SimpleNamespace(state=SimpleNamespace())
    app = Updates()
    kit = SimpleNamespace(app=SimpleNamespace(get_app=lambda: app))
    modules = {
        'omni': SimpleNamespace(kit=kit), 'omni.kit': kit, 'omni.kit.app': kit.app,
        'omni.services.core': SimpleNamespace(main=SimpleNamespace(get_app=lambda: server)),
        'omni.kit.viewport.utility': SimpleNamespace(get_active_viewport=lambda: viewport,
                                                     get_active_viewport_window=lambda: None),
    }
    env = dict(SMARTPORT_MONITOR_CAD='1', SMARTPORT_MONITOR_LOD='1',
               SMARTPORT_MONITOR_FOCUS='', SMARTPORT_MONITOR_CAPTURE='0')
    truck = dict(kind='vehicle', model='ITK', name='T01', x=382.612, y=-303.398,
                 yaw=147.92, good=True, info=dict(vehicleSpeed=0.))
    snapshot = dict(updated=app.now, devices=[truck], link='subscribed')
    (folder/'state.json').write_text(json.dumps(snapshot), encoding='utf8')

    def report():
        error = folder/'error.txt'
        assert not error.exists(), error.read_text(encoding='utf8')
        return json.loads((folder/'kit.json').read_bytes())

    with patch.dict(sys.modules, modules), patch.dict(os.environ, env), patch.object(monitor,'time',app):
        follow = asyncio.create_task(monitor.follow(context, folder, 60, fleet_mask=mask))
        try:
            await app.step()
            initial = report()
            assert initial['stage'] == 'waisi.usda' and initial['roam']['mode'] == 'off'
            assert initial['lod']['distant_yards'] and initial['lod']['pending']
            roam = server.state.port_monitor.roam
            owner = {}

            async def command(op, **kwargs):
                request = asyncio.create_task(roam.submit(dict(action='roam', op=op, **kwargs), owner))
                await asyncio.sleep(0)  # enqueue before advancing the Kit update
                await app.step(1.01)
                status = report()
                response = await request
                assert response['ok'] and status['objects'] == {'vehicle': 1}
                assert status['link'] == 'subscribed' and status['rig_errors'] == 0
                assert {'roam_ms','lod_ms'} <= status['timings'].keys()
                return response, status

            result, active = await command('enter', mode='fly')
            lease = result['lease']
            assert viewport.camera_path == result['camera_path'] == roam.path
            assert result['map_camera'] and active['roam']['mode'] == 'fly'
            assert UsdGeom.Camera.Get(stage, roam.path) and not root.dirty
            for _ in range(24):
                await app.step()
            result, stopped = await command('stop', lease=lease)
            assert result['active'] and stopped['roam']['speed_mps'] == 0.
            assert stopped['lod']['distant_yards'] == 81 and not stopped['lod']['pending']
            result, home = await command('home', lease=lease)
            assert not result['active'] and home['roam']['mode'] == 'off'
            assert viewport.camera_path == OVERVIEW
            # A running camera must also release the viewport on monitor shutdown.
            await command('enter', mode='fly')
            assert viewport.camera_path == roam.path
        finally:
            context.get_stage = lambda: None
            await app.step()
            await follow
        report()
        assert (folder/'stop').exists() and server.state.port_monitor is None
        assert viewport.camera_path == OVERVIEW and roam.closed
        for path in (roam.path, CAMERA, monitor.ROOT, '/WaisiRoamLodAssets'):
            assert not stage.GetPrimAtPath(path), path
        assert list(session.subLayerPaths) == original and not root.dirty


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as directory:
        asyncio.run(exercise(Path(directory)))
    print('Verified Waisi follow, local snapshot, roam commands, kit.json, camera and LOD cleanup')
