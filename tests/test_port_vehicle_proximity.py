"""Replay close approaches and ambiguous yard fixes without a connection."""
import math
import pytest

from services.port_mqtt_lanes import FleetTracks, LaneMap, SIZE, conflicts
from services.port_mqtt_quay import AXIS, CENTERS, local
from services.port_mqtt_readonly import PROJECT, ROOT, shapefile_features
from services.port_yard_clearance import YardClearance


@pytest.fixture(scope='module')
def lanes():
    return LaneMap(shapefile_features(ROOT/'doc/map/iecs/lane_vector.shp'),PROJECT,
                   yard=YardClearance.load(ROOT,PROJECT))


def car(name, x, y, yaw, stamp, speed=0., model='ITK', source='real_data'):
    return dict(kind='vehicle',name=name,model=model,good=True,x=x,y=y,yaw=yaw,timestamp=stamp,
                info=dict(positionSource=source,vehicleSpeed=speed))


def quay(name, u, v, stamp, yaw=330.94):
    a,b = AXIS
    return car(name,u*a-v*b,u*b+v*a,yaw,stamp)


def render(fleet, lanes, *rows):
    raw = [(r['x'],r['y'],r['yaw']) for r in rows]
    fleet.render(list(rows),lanes,rows[0]['timestamp']/1000)
    assert raw==[(r['x'],r['y'],r['yaw']) for r in rows]
    visible = [dict(r,**r['display']) for r in rows if not r['display'].get('pin')]
    assert not list(conflicts(visible))
    if lanes.yard:
        for v in visible:
            assert not lanes.yard.overlaps(v['x'],v['y'],v['yaw'],*SIZE[v['model']])
    return [r['display'] for r in rows]


def test_rear_vehicle_waits_on_observed_segment_and_recovers():
    lanes = LaneMap([],lambda p:p)
    fleet = FleetTracks()
    def tick(t,x,y):
        return render(fleet,lanes,car('follow',x,0.,0.,t,4.),car('lead',y,0.,0.,t))
    tick(1000,0.,17.)
    behind,ahead = tick(1500,2.,17.)
    assert 0<behind['x']<2. and behind['clearance']>0. and not behind.get('pin')
    assert ahead['x']==17. and not ahead.get('pin')
    assert tick(1500,2.,17.)[0]==behind
    behind,ahead = tick(2500,3.,20.)
    assert behind['x']==3. and not behind.get('clearance')


def test_short_yield_expires_and_never_moves_a_parked_neighbour():
    lanes = LaneMap([],lambda p:p)
    fleet = FleetTracks()
    for stamp in (1000,1500,2000,2500,3000):
        left,right = render(fleet,lanes,car('A',0. if stamp==1000 else 2.,0.,0.,stamp,4.),
                           car('B',17.,0.,0.,stamp))
        assert right['x']==17.
        if 1000<stamp<3000:
            assert left['clearance']>0.
    assert left.get('pinReason')=='vehicle' and left['pin']


def test_coincident_coordinates_yield_to_direct_position_no_fake_lane():
    fleet = FleetTracks()
    lanes = LaneMap([],lambda p:p)
    for t in range(1000,3200,200):
        a,b = render(fleet,lanes,car('A',0.,0.,0.,t),car('Z',0.,0.,90.,t,source='monitor_realMsg'))
        assert b.get('pin') and b['pinReason']=='coincident'
        assert not a.get('pin') and a['x']==b['x']==a['y']==b['y']==0.


def test_h305_follows_adjacent_physical_through_road_only_after_motion(lanes):
    fleet = FleetTracks()
    for j in range(7):
        r = car('H305',-259.302+1.69*j,-104.84-1.065*j,327.35,1000+200*j,7.9)
        d, = render(fleet,lanes,r)
        if j==0:
            assert d['yardGuard']=='blocked' and d['pin']
        else:
            assert not d.get('pin') and d['number']=='1' and 8.<d['shift']<8.1
            assert d['yaw']==pytest.approx(327.91,abs=.01)
    f = FleetTracks()
    for j in range(3):
        r = car('turn',-259.302-.5*j,-104.84-.8*j,327.35,1000+200*j,7.9)
        d, = render(f,lanes,r)
        assert d.get('pin')


@pytest.mark.parametrize('x,y,yaw,speed',[(251.947,-16.245,90.,0.),(-362.5,326.8,237.61,.12)])
def test_stopped_external_truck_needs_distinct_stable_readings(lanes,x,y,yaw,speed):
    fleet = FleetTracks()
    for stamp in (1000,1000,1200,1500,2000,2500):
        d, = render(fleet,lanes,car('OTK',x,y,yaw,stamp,speed,'OTK'))
        if stamp<1800:
            assert d['pin'] and d['yardGuard']=='blocked'
        else:
            assert not d.get('pin') and d['yardGuard']=='parked'
            assert abs(math.sin(math.radians(d['yaw']-147.92)))<.002


def test_h445_clear_of_rail_cannot_remain_in_lane_six(lanes):
    f = FleetTracks()
    render(f,lanes,quay('H445',-204.2,743.88,1000))
    for n in range(1,7):
        d, = render(f,lanes,quay('H445',-204.2,736.5,1000+500*n))
    assert d.get('inlandFix') and not d.get('quay')
    assert local(d['x'],d['y'])[1]==pytest.approx(736.5)


def test_distinct_stops_same_bank_only_and_preserve_occupied_lane(lanes):
    f = FleetTracks()
    for stamp in (1000,1500,2000):
        a,b = render(f,lanes,quay('A',-359.,749.2,stamp),quay('B',-361.7,752.45,stamp))
    assert a['quaySeparation'] and not a.get('pin') and not b.get('pin')
    assert local(a['x'],a['y'])[1]==pytest.approx(CENTERS[4])
    assert local(b['x'],b['y'])[1]==pytest.approx(CENTERS[3])
    f = FleetTracks()
    for stamp in (1000,1500,2000):
        a,b,c = render(f,lanes,quay('A',-359.,749.2,stamp),quay('B',-361.7,752.45,stamp),
                       quay('C',-359.,747.4,stamp))
    assert sum(bool(r.get('pin')) for r in (a,b,c))==1
    assert not any(r.get('quaySeparation') for r in (a,b,c))
