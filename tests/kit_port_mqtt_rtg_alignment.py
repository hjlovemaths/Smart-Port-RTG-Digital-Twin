"""Offline replay of the H220 2C18 offsets, with synthetic inventory and PLC edges."""
import math

from pxr import Gf, Usd, UsdGeom

from kit_port_mqtt_rtg_motion import ROOT, Layer, check_tool, head_poses
from kit_port_mqtt_rtg_sizes import openings
from port_mqtt_layer import monitor_key


def verify():
    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    layer = Layer(stage, smooth=True)
    stacks = layer.stacks
    yard = stacks.yards['2C']
    survey = layer.survey
    key = ('rtg', 'H220')
    raw = dict(kind='rtg', model='RTG', name='H220', slot='2C18', good=True,
               x=-149.729, y=43.010, yaw=0., info=dict(positionSource='device_state', mgRunning='0'))
    inventory = [dict(bay=18, row=6, level=n, containerSize=40, id=str(n)) for n in (1, 2, 3)]
    _, origin, axis, _ = next(g for g in survey.guides['RTG'] if g[0] == 'Yard_2C')

    def at_bay(bay, offset=0.):
        station = survey.yards['Yard_2C'][2][bay]+offset
        return dict(raw, slot=f'2C{bay}', x=origin[0]+axis[0]*station, y=origin[1]+axis[1]*station)

    def frame(now, lock, *, sample=raw, trolley=370, hoist=820, landed=1, size=2):
        plc = dict(received=round(now*1000), values=dict(
            ADDR_MTROLLEYPOS=trolley, ADDR_MHOISTPOS=hoist, ADDR_MH_SPR_LOCK_SEA=lock,
            ADDR_MH_SPR_LANDED_SEA=landed, ADDR_MH_SPR_SIZE_SEA=size))
        row = survey.register(dict(sample, plc=plc), now, stock=stacks, sample_time=now)
        layer.animate(now)
        layer.apply([row], now)
        assert row['motion']['state'] == 'live' and not layer.failed_rigs
        assert row['motion']['encoder_m'] == trolley/100
        return row

    def point():
        rig = layer.rigs[key]
        check_tool(rig)
        prim = rig.body.GetChild('Spreader')
        return UsdGeom.XformCache().GetLocalToWorldTransform(prim).Transform(rig.datum)

    def clear(now):
        layer.apply([], now)
        survey.gantries.clear()
        assert not stacks.held

    stacks.sync('2C', inventory)
    top = yard.boxes[1863]
    row = frame(1., 1)
    assert row['alignedBay'] == 18 and abs(row['gantryAdjustment']+.776) < .002
    assert row['motion']['aligned_row'] == 6 and row['motion']['row_adjustment_m'] == .176
    assert Gf.IsClose(point(), Gf.Vec3d(top.x, top.y, top.top), .0001)
    # The four lock pivots, not just the root, must sit on the surveyed box.
    yaw = math.radians(top.yaw-90.)
    c, s = math.cos(yaw), math.sin(yaw)
    for x, y, _ in openings(stage, 40):
        expected = Gf.Vec3d(top.x+c*x-s*y, top.y+s*x+c*y, top.top)
        assert any(Gf.IsClose(p, expected, .0001) for p, _ in head_poses(stage, layer.rigs[key]))
    closed = frame(1.2, 2)['motion']
    assert closed['load_origin'] == dict(block='2C', bay=18, row=6, level=3)
    assert list(stacks.held) == [top] and yard.hidden == {1863}
    body = stacks.held[top][0].GetAttr().GetPrim()
    assert monitor_key(stage, str(body.GetPath())+'/CAD') == 'rtg/H220'
    assert Gf.IsClose(point(), Gf.Vec3d(top.x, top.y, top.top), .0001)
    # Keep the box and tool size through transient PLC size loss, a conflicting
    # size sample, and a short stall in the application update loop.
    for t, size in ((1.4, 0), (1.6, 1), (3.1, 2)):
        lifted = frame(t, 2, landed=2, size=size)['motion']
        assert lifted['load'] == 'yard' and lifted['display_size_ft'] == 40
        assert top in stacks.held and stacks.held[top][0].GetAttr().GetPrim() == body
        assert abs(point()[2] - 8.312) < .001
    assert raw['x'] == -149.729 and raw['y'] == 43.010 and 'motion' not in raw
    clear(3.2)

    # Inventory deletion adjacent to lock preserves the exact former box.
    # A late lock without such evidence must not steal the new top box.
    for start, delay, expected in ((4., .3, 'yard'), (6., 1.2, 'estimated')):
        stacks.sync('2C', inventory)
        old = yard.boxes[1863]
        frame(start, 1)
        stacks.sync('2C', inventory[:2])
        result = frame(start+delay, 2)['motion']
        assert result['load'] == expected and (old in stacks.held) == (expected == 'yard')
        assert not yard.hidden and stacks.nearest(old.x, old.y, old.yaw).slot == 1862
        clear(start+delay+.1)

    # Stale slot, direction conflict, explicit travel and out-of-window fixes.
    for i, fix in enumerate((dict(raw, slot='2C19'), at_bay(18, 1.65),
                             dict(raw, info=dict(raw['info'], positionConflict=True)),
                             dict(raw, info=dict(raw['info'], mgRunning='1')))):
        pose = survey.register(dict(fix, name='Test'+str(i)), 8.)
        assert 'alignedBay' not in pose and pose['gantryAdjustment'] == 0.
    stacks.sync('2C', inventory)
    moving = dict(raw, info=dict(raw['info'], mgRunning='1'))
    assert 'aligned_row' not in frame(9., 1, sample=moving)['motion']
    assert not frame(9.1, 2)['motion']['load']
    assert frame(9.4, 2)['motion']['load'] == 'yard'
    clear(9.6)
    for t, kwargs in ((10., dict(size=1)), (11., dict(trolley=450)),
                      (12., dict(sample=dict(at_bay(18), slot='2C19')))):
        assert frame(t, 2, **kwargs)['motion']['load'] == 'estimated'
        assert not yard.hidden
        clear(t+.2)

    # Backup fixes can be biased by more than half a reported bay. Only
    # accept a larger correction with a landed, matching physical top box.
    backup = dict(at_bay(18, -1.96), info=dict(positionSource='monitor_realMsg'), timestamp=1000)
    assert 'alignedBay' not in frame(12.3, 1, sample=backup, trolley=435, size=1)
    clear(12.4)
    contact = frame(12.5, 1, sample=backup, trolley=435)
    assert contact['alignedBay'] == 18 and contact['motion']['aligned_row'] == 6
    assert abs(contact['gantryAdjustment']-1.96) < .001
    assert Gf.IsClose(point(), Gf.Vec3d(top.x, top.y, top.top), .0001)
    assert frame(12.6, 2, sample=backup, trolley=435)['motion']['load'] == 'yard'
    lifted = frame(12.7, 2, sample=backup, trolley=435, landed=2, hoist=910)
    assert lifted['alignedBay'] == 18 and lifted['motion']['aligned_row'] == 6
    clear(12.8)
    backup = dict(backup, **{k:raw[k] for k in ('x','y')})
    assert 'alignedBay' not in frame(13., 1, sample=backup, landed=2)
    assert 'alignedBay' not in frame(13.4, 1, sample=backup, landed=2)
    second = dict(backup, timestamp=1600)
    assert frame(13.5, 1, sample=second, landed=2)['dockingBay'] == 18
    assert frame(13.8, 1, sample=second, landed=2)['alignedBay'] == 18
    clear(13.9)

    # A short tool has clearance even if the next 20 ft stack is much taller.
    stacks.sync('2C', [dict(bay=bay, row=6, level=n, id=f'{bay}.{n}', containerSize=20)
                       for bay, count in ((17, 2), (19, 5)) for n in range(1, count+1)])
    short = frame(14., 2, sample=at_bay(17, -.85), size=1, hoist=505)['motion']
    assert short['load'] == 'yard' and short['display_size_ft'] == 20
    assert yard.hidden == {1762} and abs(point()[2]-yard.boxes[1762].top) < .001
    clear(14.1)

    # Reproduce the 4C17 short-tool -> 4C28 long-tool change using an
    # isolated 4C2824 lift, followed by an unlock in the truck lane.
    yard = stacks.yards['4C']
    stacks.sync('4C', [dict(bay=28, row=2, level=n, id=str(n), containerSize=40)
                       for n in range(1,5)])
    _, anchor, direction, _ = next(g for g in survey.guides['RTG'] if g[0]=='Yard_4C')
    def position(bay):
        station = survey.yards['Yard_4C'][2][bay]
        return dict(raw, slot=f'4C{bay}', x=anchor[0]+direction[0]*station,
                    y=anchor[1]+direction[1]*station)
    start = frame(15.,1,sample=position(17),size=1,trolley=94,hoist=1529,landed=2)
    assert start['motion']['display_size_ft']==20
    clear(15.1)
    stopped = position(28)
    frame(16.,1,sample=stopped,size=2,trolley=643,hoist=1529,landed=2)
    rig = layer.rigs[key]
    lane, second = (round(100*rig.guide[i][0]) for i in (0,-2))
    for n in range(8):
        frame(16.25+n*.25,1,sample=stopped,trolley=second,hoist=1036)
    loaded = frame(18.25,2,sample=stopped,trolley=second,hoist=1036)['motion']
    origin = dict(block='4C',bay=28,row=2,level=4)
    assert loaded['load_origin']==origin and loaded['display_size_ft']==40
    assert loaded['load']=='yard' and yard.hidden=={2824}
    frame(18.5,2,sample=stopped,trolley=second,hoist=1500,landed=2)
    frame(19.,2,sample=stopped,trolley=lane,hoist=1500,landed=2)
    for n in range(14):
        frame(19.5+n*.25,2,sample=stopped,trolley=lane,hoist=395,landed=2)
    empty = frame(23.,1,sample=stopped,trolley=lane,hoist=395)['motion']
    assert empty['yard_release']['destination'] is None and empty['yard_release']['origin']==origin
    assert not empty['load'] and not stacks.held
    layer.close()
    assert not stage.GetRootLayer().dirty
    print('H220: surveyed bay, row, four lock openings, contact, late stock and short-box clearance passed')


if __name__ == '__main__':
    verify()
