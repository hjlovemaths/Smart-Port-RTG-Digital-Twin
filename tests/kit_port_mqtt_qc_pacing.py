"""Kit USD only. Replay sparse QC feedback without connecting to the site."""
from pathlib import Path
import math
import sys

from pxr import Gf, Sdf, Usd, UsdGeom

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'omniverse/scripts'))
from port_mqtt_layer import Layer
from port_mqtt_vessels import C, S, ANGLE, vessel_session
from port_mqtt_waisi import mask_demo_fleet
from port_mqtt_qc_motion import _spreader_pose


def verify():
    root = Sdf.Layer.FindOrOpen((ROOT/'omniverse/scenes/waisi.usda').as_posix())
    session = vessel_session()
    mask = mask_demo_fleet(session)
    stage = Usd.Stage.Open(root,session)
    layer = Layer(stage,smooth=True,high_rate=True,fleet_mask=mask)
    misses = _spreader_pose.cache_info().misses
    assert _spreader_pose.cache_info().currsize == 5
    key = 'qc','H101'

    def sample(t, y=82.17, z=3.33, lock=1, *, received=None, mm=None, size=40):
        row = dict(kind='qc',name='H101',model='QC',site='quay',good=True,
                   x=-370*C-754.175*S,y=-370*S+754.175*C,yaw=ANGLE,info={})
        if y is not None:
            values = dict(SOP_MTROLLEYPOS=y,SOP_MHOISTPOS=1000*z,SOP_MHSPREADERLOCKSEA=lock,
                          SOP_MHSPREADERLANDEDSEA=0,SOP_MHSPREADERSIZESEA=size)
            if mm is not None:
                values['SOP_MTROLLEYPOSMm'] = mm
            row['plc'] = dict(received=int(1000*(t if received is None else received)),values=values)
        layer.animate(t)
        layer.apply([row],t)
        assert not layer.failed_rigs
        return row.get('motion',{})

    def tip():
        pose = UsdGeom.XformCache().GetLocalToWorldTransform(layer.rigs[key].hoist)
        return pose.Transform(Gf.Vec3d(0.,0.,-.05))

    # No berth model was supplied. A box can extend below quay level
    # over the water without pulling the headblock up at lock time.
    sample(1.,z=1.389,lock=2)
    first = tip()
    sample(1.2,z=1.389)
    assert Gf.IsClose(tip(),first,1.e-5)
    sample(2.)
    sample(2.9)
    position = tip()
    box, = layer.stacks.held
    assert abs(position[2]-3.33)<.001
    # An impossible height cannot unlock, move, or replace a carried box.
    for t in (3.1,3.32):
        bad = sample(t,z=-143.05,lock=2)
        assert bad['state']=='held' and bad['hold_reason']=='limits' and bad['received']==2900
        assert Gf.IsClose(position,tip(),.0001) and list(layer.stacks.held)==[box]
    assert sample(3.45)['state']=='live' and list(layer.stacks.held)==[box]
    assert sample(3.6,mm=89000)['hold_reason']=='disagree'
    assert sample(3.8)['state']=='live'
    assert sample(4.,lock=2)['load_count']==0 and not layer.stacks.held
    assert sample(7.25,y=None)['state']=='held' and not layer.rigs[key].locked
    assert not sample(8.01,y=None) and layer.rigs[key].axes is None
    # A prolonged run of corrupt samples does not extend the one-second hold.
    sample(9.)
    assert sample(9.8,z=-143.05)['state']=='held'
    assert sample(10.,z=-143.05)['state']=='limits'
    assert not layer.stacks.held and layer.rigs[key].axes is None

    # Actual H101 trolley sequence with two repeated reads then a burst.
    # The displayed tool and load must travel together, monotonically,
    # even when their lag behind the newest fix exceeds six metres.
    fixes = [(0,63.26,0),(13,63.26,0),(27,63.26,0),(40,60.14,40),
             (53,57.81,53),(66,54.04,66),(80,49.54,80),(94,48.86,94)]
    track = {i:(y,stamp) for i,y,stamp in fixes}
    previous = None
    steps = []
    for i in range(210):
        now = 12.+i/60
        if i in track:
            y,stamp = track[i]
            sample(now,y,18.78,received=12.+stamp/60)
        else:
            layer.animate(now)
        point = tip()
        along = C*point[1]-S*point[0]-754.175+31.7
        assert y-.0001 <= along <= 63.2601
        if previous is not None:
            steps.append(previous-along)
        previous = along
        cargo, = layer.stacks.poses
        x,cy,_,z = layer.stacks.poses[cargo]
        assert math.dist(point,(x,cy,z+cargo.height)) < .001
    assert min(steps)>-1.e-5 and max(steps)<.20 and abs(along-48.86)<.001
    assert _spreader_pose.cache_info().misses==misses
    print('QC corrupt height, held lock, expiry, water, burst, CAD and load passed; peak step',round(max(steps),4))
    layer.close()
    assert not root.dirty


if __name__=='__main__':
    verify()
