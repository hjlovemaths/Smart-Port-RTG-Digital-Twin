"""Offline replay and live body checks with the Waisi AIV and real LOD overlays."""
from concurrent.futures import Future
from pathlib import Path
import sys
from types import SimpleNamespace

from pxr import Usd, UsdGeom

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / name) for name in ('omniverse/scripts', 'services', 'blender')]
from port_hdt_replay import TRUCK
from port_mqtt_layer import Layer, device_path
from port_mqtt_lod import PortLod
from port_mqtt_view import MonitorView, OVERVIEW


def visible_meshes(cad):
    body = cad.GetChild('Body')
    # A local override below an instance root can exist on disk and still
    # be ignored at composition time. Check the composed body and its meshes.
    assert body and not body.IsInstance()
    return {p.GetPath().MakeRelativePath(body.GetPath())
            for p in Usd.PrimRange(body, Usd.TraverseInstanceProxies())
            if p.IsA(UsdGeom.Mesh) and UsdGeom.Imageable(p).ComputeVisibility() == 'inherited'}


def verify():
    stage = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/waisi.usda'))
    layer = Layer(stage, smooth=True)
    viewport = SimpleNamespace(camera_path=OVERVIEW, resolution=(1920, 1080))
    view = MonitorView(stage, viewport)
    replay = view.replay
    lod = PortLod(stage)

    def live_fix(now, x, loaded, task='T'):
        stamp = int(now*1000)
        row = dict(kind='vehicle', model='AIV', name='H801', good=True,
                   x=x, y=-54.57, yaw=147.91, timestamp=stamp,
                   info=dict(positionReceived=stamp, vehicleSpeed=4.,
                             withContainer='1' if loaded else '0', taskId=task))
        layer.animate(now, focus='vehicle/H801')
        layer.apply([row], now, camera_path=viewport.camera_path)
        assert not row.get('pin') and not row.get('offSurface')
        return row

    row = live_fix(100., 72.44, True)
    live = stage.GetPrimAtPath(device_path(row))
    cad = live.GetChild('CAD')
    prototype = cad.GetPrototype()
    meshes = visible_meshes(cad)
    assert prototype and meshes and live.GetChild('DeckLoad')
    owner = {}
    # Play far enough from H801's live position to demote the live number.
    points = [dict(at=i*10000, x=800+50*i, y=0, heading=90, speed=18 if i else None) for i in range(4)]
    ticket = replay.offer('H801', 'AIV', dict(leg='2', size='40'), dict(points=points, source='plan'))

    def send(action, now):
        future = Future()
        form = dict(replay=action, ticket=ticket, at=0, rate=1)
        replay.commands.put_nowait((future, form, owner, now))
        replay.tick(now)
        future.result()

    try:
        # An empty report ends the current load. A later load needs a new task.
        for now, suspend, loaded, task in ((101., False, True, 'T'), (103., True, True, 'T'),
                                           (105., True, False, 'T'), (107., True, True, 'T2')):
            send('start', now)
            if suspend:
                # Production calls this once after mounting the overlay,
                # skips live frames, then waits for a fresh fix after release.
                layer.suspend_fleet(now)
                assert ('vehicle', 'H801') in layer.hidden
            else:
                lod.update(viewport, layer, '', now)
                assert ('vehicle', 'H801') in lod.details
            assert not visible_meshes(cad)
            assert visible_meshes(stage.GetPrimAtPath(TRUCK+'/CAD')) == meshes
            assert stage.GetPrimAtPath(TRUCK+'/Load/Body')
            send('stop', now+1.)
            if suspend:
                assert not visible_meshes(cad)
                x = 72.44 - .1*(now-101.)
                live_fix(now+1., x, loaded, task)
                assert ('vehicle', 'H801') not in layer.hidden
                assert abs(live.GetAttribute('xformOp:translate').Get()[0] - x) < .001
            lod.update(viewport, layer, 'vehicle/H801', now+1.)
            assert not stage.GetPrimAtPath(TRUCK)
            assert ('vehicle', 'H801') not in lod.details
            assert cad.GetPrototype() == prototype and visible_meshes(cad) == meshes
            assert bool(live.GetChild('DeckLoad')) == loaded
            assert ('H801' in layer.trucks.loads) == loaded
            for part in ['Number', 'Status', 'CAD'] + (['DeckLoad'] if loaded else []):
                assert UsdGeom.Imageable(live.GetChild(part)).ComputeVisibility() == 'inherited'
    finally:
        lod.close()
        view.close()
        layer.close()
    assert not stage.GetRootLayer().dirty
    print('AIV body, live prototype, load and number survive repeated replay and LOD switches')


if __name__ == '__main__':
    verify()
