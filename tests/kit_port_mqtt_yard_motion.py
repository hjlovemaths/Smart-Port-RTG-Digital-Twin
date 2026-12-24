"""Check motion on a surveyed yard aisle, including turns of the wheel meshes."""
import math
from pathlib import Path
import sys

from pxr import Sdf, Usd

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'omniverse/scripts'), str(ROOT/'services')]
from port_mqtt_layer import Layer
from port_mqtt_vessels import vessel_session
from port_mqtt_truck_cargo import _fresh


def point(line, station):
    x,y,a,b = line[:4]
    return x+a*station, y+b*station, math.degrees(math.atan2(b,a))%360.


def check(layer):
    env = layer.clearance
    sections = {s[6]:s for lines in env.roads.cells.values() for s in lines
                if s[6] in env.medians.lane_ids}
    assert len(sections) == 36
    for key, middle in sections.items():
        for fraction in (.1, .4, .7, .95):
            station = middle[4]*fraction
            for model in ('ITK','OTK','AIV'):
                size = env.SIZE[model]
                assert env.reason(*point(middle,station),*size) == 'poleStrip'
                for side in env.medians.sides[key]:
                    assert env.reason(*point(side,station),*size) != 'poleStrip'
    # 2C/2D: keep a truck on the same side between the lamp posts.
    line = sections['1030000114461677301']
    one, three = env.medians.sides[line[6]]
    def truck(model, name, section, station, now):
        x,y,yaw = point(section,station)
        return dict(kind='vehicle',model=model,name=name,x=x,y=y,yaw=yaw,number=section[8],
                    timestamp=round(now*1000),poseStamp=round(now*1000),good=True,
                    info=dict(positionSource='real_data',vehicleSpeed=5.,reportedRoad=line[7],
                              reportedLane='1',laneTimestamp=round(now*1000)))
    for i,(model,radius) in enumerate((('ITK',.53),('OTK',.55))):
        key = ('vehicle',model)
        now = 30.*i+1.
        def frame(station):
            row = truck(model,model,line,station,now)
            layer.apply([row],now)
            assert row['number']=='1' and row['poleStrip']['kind']=='lane' and not row.get('pin'),row
            assert _fresh(row,now,3.,cargo_only=True) and not _fresh(row,now,3.)
        frame(95.)
        rig = layer.steering[key].cad
        first = layer.objects[key][0].Get()
        for station, direction in ((97.,1.),(95.,-1.)):
            now += .4
            frame(station)
            prev = list(rig.phase)
            frames = 33 if direction>0 else 48
            for j in range(1,frames+1):
                layer.animate(now+j/30.)
                pos,rot = layer.objects[key][:2]
                assert not env.overlaps(*pos.Get()[:2],rot.Get(),*env.SIZE[model])
            now += frames/30.
            for old, new in zip(prev,rig.phase):
                delta = (new-old-math.degrees(direction*2./radius)+180.)%360.-180.
                assert abs(delta)<.01, (model, old, new, delta)
            parked = tuple(rig.phase)
            layer.animate(now+.1)
            assert tuple(rig.phase) == parked
        assert (layer.objects[key][0].Get()-first).GetLength()<.001
        # With both genuine lanes occupied the middle must stay empty.
        rows = [truck(model,name,section,95.,now+.2) for name,section in
                (('left',one),('right',three),(model,line))]
        layer.apply(rows,now+.2)
        assert rows[-1].get('pin') and rows[-1].get('pinReason')=='poleStrip', rows[-1]
        layer.apply([],now+.4)
        layer.apply([],now+16.)


if __name__ == '__main__':
    base = Sdf.Layer.FindOrOpen((ROOT/'omniverse/scenes/waisi.usda').as_posix())
    stage = Usd.Stage.Open(base,vessel_session())
    layer = Layer(stage,smooth=True)
    try:
        check(layer)
    finally:
        layer.close()
    assert not base.dirty
    print('36 strips closed, 1/3 work axes preserved, signed ITK and OTK wheel travel verified')
