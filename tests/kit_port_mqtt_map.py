"""Offline verification with the production stage, session layer and Kit USD."""
from pathlib import Path
from itertools import product
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

from pxr import Gf, Usd, UsdGeom

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'omniverse/scripts'), str(ROOT/'omniverse/extensions/smartport.agent_panel')]
from port_mqtt_layer import Layer, device_path, monitor_key
from port_mqtt_view import MonitorView, OVERVIEW, view_frame
from port_mqtt_hud import placements, ViewportLabels
from smartport.agent_panel import production_devices
from smartport.agent_panel.device_locations import device_map_state
from smartport.agent_panel.equipment_directory import query_monitor
from smartport.agent_panel.web_bridge import AgentWebBridge


def verify():
    # Two nearly coincident labels across a cell boundary still conflict.
    rows = {key:dict(name=key.split('/')[1], model='RTG', x=x, y=0., good=True)
            for key,x in [('rtg/H245',.02),('rtg/H244',.04),('rtg/H243',.72)]}
    rows['rtg/H243']['offSurface'] = True
    source = SimpleNamespace(rows=rows, label_kinds={'RTG'}, focus='rtg/H245')
    matrix = Gf.Matrix4d(1).SetScale(Gf.Vec3d(1.,1.,.01))
    label, = placements(source,1000,600,matrix,0)
    assert label[0]=='rtg/H245'
    assert ViewportLabels.pick(SimpleNamespace(hits=[(.2,.3,.4,.5,label[0])]),.3,.4)==label[0]
    source.label_kinds=set()
    assert not list(placements(source,1000,600,matrix,0))
    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    viewport = SimpleNamespace(camera_path=OVERVIEW, time=Usd.TimeCode.Default())
    layer = Layer(stage)
    view = MonitorView(stage, viewport)
    rows = [dict(model=model, name=name, kind=kind, x=i*40., y=0., yaw=0., good=True)
            for i, (model, name, kind) in enumerate([
                ('RTG','H220','rtg'), ('QC','H106','qc'), ('ITK','H427','vehicle'),
                ('OTK','沪A12345','vehicle'), ('AIV','H852','vehicle'), ('ECH','H999','rtg')])]
    crane, qc, truck = rows[:3]
    truck.update(x=0., y=-8.6, yaw=180., info={'vehicleSpeed':0.})
    layer.apply(rows)
    view.update(rows, 'subscribed')
    bridge = AgentWebBridge()
    bridge.navigation._context = lambda: (stage, viewport)
    bridge._refresh_iecs_map(stage)
    bridge._iecs_map_requests[None] = time.monotonic()
    for _ in range(100):
        bridge._refresh_iecs_map(stage)
        if None in bridge._iecs_map_snapshots:
            break
    snapshot = bridge._iecs_map_snapshots[None][1]
    assert snapshot['map']['production'] and snapshot['map']['regions']
    assert len(snapshot['devices']) == 5
    assert {d['kind'] for d in snapshot['devices']} == {'rtg','sts','itk','otk','aiv'}
    for d in snapshot['devices']:
        assert monitor_key(stage,d['id']) == d['monitorKey']
        assert view.select(d['monitorKey'])
    assert query_monitor(view, {'identifier':'h220'})['devices'][0]['monitor_key']=='rtg/H220'
    assert query_monitor(view, {})['scene_counts']=={'rtg':1,'sts':1,'vehicle':3}
    assert 'H220' in production_devices.reply(view, *production_devices.command('切到H220视角'))
    view.tick()
    assert view.focus=='rtg/H220' and view.transform.Get().ExtractTranslation()[0]<0
    truck['yaw']=0.
    view.select('rtg/H220')
    view.tick()
    assert view.transform.Get().ExtractTranslation()[0]>0
    root = stage.GetPrimAtPath(device_path(qc))
    assert not root.GetChild('Status') and not root.GetChild('Number')
    bounds = UsdGeom.BBoxCache(viewport.time, ['default'])
    for suffix, side, wall in [('Front',1,-15.7984),('Back',-1,-25.433)]:
        plate = bounds.ComputeWorldBound(root.GetChild('Plate'+suffix)).ComputeAlignedRange()
        sign = root.GetChild('Number'+suffix)
        letter = bounds.ComputeWorldBound(sign).ComputeAlignedRange()
        assert abs(plate.GetMidpoint()[1]-side*.025-wall)<.001
        assert 44.633 < plate.GetMin()[2] < letter.GetMin()[2] < letter.GetMax()[2] < plate.GetMax()[2] < 49.
        assert .005 < side*(letter.GetMidpoint()[1]-wall)-.05 < .01
        a,b,c = sign.GetAttribute('points').Get()[:3]
        assert Gf.Cross(b-a,c-a)[1]*side > 0
    for model in ('ITK','OTK','AIV'):
        for speed, sign in ((0.,1),(-3.,-1),(3.,-1)):
            row = dict(truck, model=model, yaw=90., in_yard=True, quay=True, info={'vehicleSpeed':speed})
            matrix, center, distance = view_frame(row)
            eye = matrix.ExtractTranslation()
            assert (eye[1]-row['y'])*sign > 15 and eye[2]<8.
            assert (eye-center)[2]/distance < .2
            # In the 36 mm lens, the nearest bumper and box roof must fit 16:9.
            half = 8.65 if model=='OTK' else 7.65
            for x,y,z in product((-1.3,1.3),(-half,half),(0.,4.2)):
                u,v,w = matrix.GetInverse().Transform(Gf.Vec3d(x,row['y']+y,z))
                assert abs(u) < -.48*w and abs(v) < -.27*w
    guard = SimpleNamespace(reason=lambda x,y,*_: 'yard' if abs(y+8.6)>2.5 else None)
    for moving in (False, True):
        frame = view_frame(truck, moving=moving, clearance=guard)[0]
        eye = frame.ExtractTranslation()
        assert abs(eye[1]+8.6)<3. and (eye[0]<0)==moving
    wall = SimpleNamespace(reason=lambda x,y,*_: 'building' if x>12. else None)
    assert 8. < view_frame(truck, moving=False, clearance=wall)[0].ExtractTranslation()[0] < 12.
    with patch('port_mqtt_view.time.monotonic', return_value=10.) as clock:
        view.select('vehicle/H427')
        view.tick()
        assert view.transform.Get().ExtractTranslation()[0]>0
        truck['info']['vehicleSpeed']=4.
        view.tick()
        assert view.transform.Get().ExtractTranslation()[0]<0
        truck['info']['vehicleSpeed']=0.
        clock.return_value=11.
        view.tick()
        assert view.transform.Get().ExtractTranslation()[0]<0
        clock.return_value=12.
        view.tick()
        assert view.transform.Get().ExtractTranslation()[0]>0
    layer.apply([dict(truck,offSurface=True)])
    assert not device_map_state(stage,viewport.time)['devices']
    view.close()
    layer.close()
    assert not stage.GetRootLayer().dirty
    print('Verified five live map classes, H220, camera sides, stop delay and both QC numbers.')


if __name__ == '__main__':
    verify()
