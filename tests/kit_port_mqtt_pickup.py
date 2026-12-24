"""Offline stock synchronization, continuous contact and twistlock checks in Waisi."""
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

from pxr import Usd, UsdGeom

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'omniverse/scripts'))
from port_mqtt_layer import Layer, YardCatalog
from port_mqtt_view import MonitorView, OVERVIEW


def verify():
    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    layer = Layer(stage, smooth=True)
    stacks = layer.stacks
    yard = stacks.yards['24']
    data = [dict(bay='78', row='6', level=str(i), containerSize='40', id=str(i)) for i in (1,2,3)]
    with tempfile.TemporaryDirectory() as folder:
        catalog = YardCatalog(Path(folder), stacks)
        (Path(folder)/'yard_24.json').write_text(json.dumps(dict(block='24', updated=1, rows=data)))
        catalog.update({'24':dict(block='24', updated=1, count=3), '3C':dict(block='3C')})
        view = MonitorView(stage, SimpleNamespace(camera_path=OVERVIEW))
        view.layouts, view.yards = catalog.layouts, catalog.summary
        assert view.status('24')['yard']['bays']['78']['6'] == ['1','2','3']
        assert view.status('3C')['yard'] == {'block':'3C'}
        view.close()
    x, y, _ = yard.at(78, 6)
    top = stacks.roof(x, y, yard.yaw)[0]
    _, o, a, _ = next(g for g in layer.survey.guides['RTG'] if g[0]=='Yard_24')
    along = layer.survey.yards['Yard_24'][2][78]
    base = dict(kind='rtg', model='RTG', slot='2478', name='H242', yaw=0., good=True,
                x=o[0]+along*a[0], y=o[1]+along*a[1])

    def frame(now, cm, lock, landed=1):
        plc = dict(received=round(now*1000), values=dict(ADDR_MTROLLEYPOS=392, ADDR_MHOISTPOS=cm,
                   ADDR_MH_SPR_LOCK_SEA=lock, ADDR_MH_SPR_LANDED_SEA=landed, ADDR_MH_SPR_SIZE_SEA=2))
        row = layer.survey.register(dict(base, plc=plc))
        layer.animate(now)
        layer.apply([row], now)
        return row['motion']

    first = frame(1., 500, 1)
    assert first['hoist_m'] == 5 and first['constrained'] and abs(first['display_z']-top)<.001
    locked = frame(1.2, 760, 2)
    assert locked['load'] == 'yard' and len(stacks.held) == 1
    box = next(iter(stacks.held))
    assert box.id == '3' and stacks.nearest(x,y,yard.yaw).id == '2'
    stacks.sync('24',data)
    assert len(yard.hidden) == 1
    moving = frame(1.5, 1100, 2, 2)
    assert moving['travel'] == 'up'
    layer.animate(1.64)
    assert top < moving['display_z'] < 11.112
    rig = layer.rigs['rtg','H242']
    def check_bottom():
        op = stacks.held[box][0]
        body = op.GetAttr().GetPrim().GetChild('CAD')
        assert body.IsA(UsdGeom.Mesh) and not body.IsInstance()
        bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(),['default','render'])
        payload = bounds.ComputeWorldBound(op.GetAttr().GetPrim()).ComputeAlignedRange()
        tip = rig.body.GetChild('Spreader')
        center = UsdGeom.XformCache().GetLocalToWorldTransform(tip).Transform(rig.datum)
        assert abs(center[2]-payload.GetMax()[2]) < .001
        assert payload.GetMin()[2] >= stacks.roof(center[0],center[1],yard.yaw)[0]-.001
    check_bottom()
    assert frame(1.9, 620, 0)['load'] == 'yard'
    for i in range(1, 26):
        layer.animate(1.9+i*.04)
        check_bottom()
    release = frame(2.9, 680, 1)
    assert not release['load'] and not stacks.held
    place = dict(block='24', bay=78, row=6, level=3)
    assert release['yard_release'] == dict(received=2900,origin=place,destination=place)
    assert stacks.nearest(x,y,yard.yaw).id == '3'
    layer.apply([],3.)
    assert not layer.failed_rigs
    layer.close()
    assert not stage.GetRootLayer().dirty
    print('H242: mapped stock, contact, lock, rise, PLC transition, refresh, lower, release passed')


if __name__ == '__main__':
    verify()
