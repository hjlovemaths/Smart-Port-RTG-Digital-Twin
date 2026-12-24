"""Offline H240 PLC gaps, carried boxes and hard expiry on the Waisi USD stage."""
from pxr import Gf, Usd, UsdGeom

from kit_port_mqtt_rtg_motion import ROOT, Layer, check_tool


def verify():
    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    layer = Layer(stage, smooth=True)
    survey, stacks = layer.survey, layer.stacks
    key = ('rtg', 'H240')
    base = survey.register(dict(kind='rtg', model='RTG', name='H240', slot='2G15',
                                x=-222.618, y=-53.230, yaw=328.02, good=True))
    assert base['site'] == 'Yard_2G'

    def frame(now, received=None, *, pose=base, trolley=109, height=1420, lock=1, landed=2):
        row = dict(pose)
        if received is not None:
            row['plc'] = dict(received=received, values=dict(
                ADDR_MTROLLEYPOS=trolley, ADDR_MHOISTPOS=height, ADDR_MH_SPR_LOCK_SEA=lock,
                ADDR_MH_SPR_LANDED_SEA=landed, ADDR_MH_SPR_SIZE_SEA=2))
        layer.animate(now)
        layer.apply([row], now)
        assert not layer.failed_rigs
        return row.get('motion')

    # A brief lapse immediately after the 3 s TTL used to move the tool
    # 8.85 m back to the CAD origin, then back out on the next packet.
    assert frame(.9) is None
    first = frame(1., 1000)
    rig = layer.rigs[key]
    before = rig.last
    assert first['state'] == 'live' and abs(before[0]+8.85) < .01
    for now, stamp in ((1.2, None), (4., 1000), (4.2, None)):
        held = frame(now, stamp)
        assert held == dict(state='held', site='Yard_2G', received=1000, display_z=first['display_z'])
        assert rig.last == before and not stacks.held
    assert frame(4.4, 4400)['state'] == 'live' and rig.last == before
    check_tool(rig)

    # Freeze a partially interpolated sample, including the load if any.
    frame(4.6, 4600, trolley=180)
    outside = ((1., 0., -1000.),)
    layer.animate(4.64, outside)
    assert rig.last == before and layer.deferred_tools == 1
    assert layer.drives[key].display[0] != layer.drives[key].origin[0]
    layer.animate(4.68, outside, 'rtg/H240')
    current = rig.last
    assert current != before and layer.drives[key].moving and not layer.deferred_tools
    assert frame(4.68)['state'] == 'held'
    layer.animate(4.9)
    assert rig.last == current and not layer.drives[key].moving
    frame(4.91, 4910, trolley=230)
    layer.animate(4.97, outside)
    assert layer.deferred_tools == 1 and layer.drives[key].pending_draw
    pending = rig._pose(layer.drives[key].pending_draw)
    layer.apply([dict(base)], 4.98)
    assert rig.last == pending and layer.drives[key].pending_draw is None
    layer.apply([], 5.)
    assert key not in layer.drives

    # Use an actual instanced yard box. A short gap must never restore it to
    # its source or re-pick an estimated replacement on the next closed lock.
    stacks.sync('2G', [dict(bay=14, row=6, level=1, id='test', containerSize=40)])
    top = stacks.yards['2G'].boxes[1461]
    _, origin, axis, _ = next(g for g in survey.guides['RTG'] if g[0] == 'Yard_2G')
    station = survey.yards['Yard_2G'][2][14]
    pick = dict(base, slot='2G14', reportedBay=14, x=origin[0]+station*axis[0],
                y=origin[1]+station*axis[1])
    assert frame(10., 10000, pose=pick, trolley=392, height=250, lock=2, landed=1)['load'] == 'yard'
    rig = layer.rigs[key]
    initial = rig.last
    body = stacks.held[top][0].GetAttr().GetPrim()
    shifted = dict(pick, x=pick['x']+axis[0], y=pick['y']+axis[1])
    assert frame(13.2, pose=shifted)['state'] == 'held'
    tip = rig.body.GetChild('Spreader')
    point = UsdGeom.XformCache().GetLocalToWorldTransform(tip).Transform(rig.datum)
    x, y, _, bottom = stacks.poses[top]
    assert Gf.IsClose(point, Gf.Vec3d(x, y, bottom+top.height), .0001)
    assert rig.last == initial and stacks.held[top][0].GetAttr().GetPrim() == body
    for t in (14., 16.9):
        assert frame(t, 14000, pose=shifted, trolley=392, height=250, lock=2)['load'] == 'yard'
        assert list(stacks.held) == [top] and stacks.held[top][0].GetAttr().GetPrim() == body
    for t in (17., 19., 19.999):
        assert frame(t, pose=shifted)['received'] == 14000 and list(stacks.held) == [top]
    assert frame(20., pose=shifted) is None and not stacks.held
    assert rig.last == (0., 0., False)

    # Never carry an old pose through a bad reading, pin, site change or removal.
    frame(21., 21000)
    assert frame(21.1, 21100, trolley=0, height=0)['state'] == 'invalid'
    assert frame(21.2) is None and rig.last == (0., 0., False)
    for t, change in ((22., dict(pin=True)), (23., dict(site='Yard_2C'))):
        frame(t, int(t*1000))
        assert frame(t+.1, pose=dict(base, **change)) is None and rig.last == (0., 0., False)
    frame(24., 24000)
    layer.apply([], 24.1)
    assert frame(24.2) is None and key not in layer.drives

    qc = dict(kind='qc', model='QC', name='H101', site='quay', good=True,
              x=0., y=0., yaw=0., info={})
    live = dict(qc, plc=dict(received=25000, values=dict(SOP_MTROLLEYPOS=39.13, SOP_MHOISTPOS=6030)))
    layer.apply([live], 25.)
    assert live['motion']['state'] == 'live'
    layer.apply([qc], 28.)
    assert 'motion' not in qc and not layer.failed_rigs
    layer.close()
    assert not stage.GetRootLayer().dirty
    print('H240: held RTG axes and cargo through PLC gaps, recovery, expiry and QC isolation passed')


if __name__ == '__main__':
    verify()
