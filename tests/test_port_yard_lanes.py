"""Replay yard-entry fixes through the real monitor and the spacing pass."""
import json
import math

import pytest

from services.port_mqtt_lanes import FleetTracks, LaneMap, SIZE
from services.port_mqtt_readonly import PROJECT, ROOT, State, shapefile_features
from services.port_yard_clearance import YardClearance


ROAD = '1000000085351438301'
GPS = dict(longitude=121.6464309,latitude=31.3342664)


@pytest.fixture(scope='module')
def lanes():
    return LaneMap(shapefile_features(ROOT/'doc/map/iecs/lane_vector.shp'),PROJECT,
                   yard=YardClearance.load(ROOT,PROJECT))


def pos(x,y,yaw=147.89,stamp=10000,hint=('', ''),name='H321'):
    return dict(kind='vehicle',model='ITK',name=name,x=x,y=y,yaw=yaw,timestamp=stamp,
                good=True,info=dict(positionSource='real_data',vehicleSpeed=9.09),lane_hint=hint)


def collides(road_map, pose):
    return road_map.yard.overlaps(pose['x'],pose['y'],pose['yaw'],*SIZE['ITK'])


def test_h321_direct_report_keeps_gps_and_recovers_the_reported_road(lanes):
    state = State(lanes)
    state.link='subscribed'
    monitor = dict(GPS,vehicleNo='H321',vehicleType='ITK',heading=302.11,vehicleRoad=ROAD,vehicleLane='1')
    direct = dict(GPS,machNo='H321',machType='ITK',curTime=10000,vehicleHeading=302.11,speed=9.09)
    state.ingest('monitor_realMsg/vehicle/1',json.dumps(dict(ts=9800,business_data=[monitor])),9.8)
    state.ingest('real_data/receipt/H321',json.dumps(dict(pid=610,ts=10000,business_data=direct)),10.)
    snapshot = state.snapshot(10.)
    row, = snapshot['devices']
    assert row['info']['reportedRoad']==ROAD and row['info']['positionSource']=='real_data'
    assert (row['x'],row['y'],row['yaw'])==(69.559,-59.163,147.89)
    assert collides(lanes,row) and lanes.match(row,ROAD,'1') is None
    d = row['display']
    assert d['yardGuard']=='reported' and d['number']=='1' and not d.get('pin')
    assert (d['x'],d['y'],d['yaw'])==pytest.approx((72.44,-54.57,147.908),abs=.01)
    assert d['shift']==5.42 and not collides(lanes,d)
    assert snapshot['lanes']['yardCorrected']==1
    assert state.snapshot(10.1)['devices'][0]['display']==d


def test_steady_travel_holds_lateral_correction_without_sawtooth(lanes):
    tracks=FleetTracks()
    x,y=PROJECT(tuple(GPS.values()))
    angle=math.radians(147.9078)
    previous=None
    for i in range(24):
        row=pos(x+i*math.cos(angle),y+i*math.sin(angle),stamp=10000+200*i,hint=(ROAD,'1',10000))
        tracks.render([row],lanes,10.+.2*i)
        d=row['display']
        assert d['number']=='1' and not collides(lanes,d) and not d.get('pin')
        assert d['shift']==pytest.approx(5.42,abs=.01)
        if previous:
            assert math.dist(previous,(d['x'],d['y']))==pytest.approx(1.,abs=.001)
        previous=d['x'],d['y']


def test_no_reassignment_on_a_clear_unmatched_approach(lanes):
    # The same truck near 2Q later has no registered lane but is clear.
    row=pos(-293.006,-314.368)
    FleetTracks().render([row],lanes,10.)
    assert not collides(lanes,row)
    assert (row['display']['x'],row['display']['y'])==(-293.006,-314.368)
    assert 'yardGuard' not in row['display']


@pytest.mark.parametrize('operation,road,xy', [
    ('16', '1000000424021335301', PROJECT((121.6465796,31.3337537))),  # H220, 3C02
    ('02', '1000000675331289301', (382.612,-303.398)),                # H220, 4C07
])
def test_h220_stopped_external_truck_faces_the_painted_arrow(lanes, operation, road, xy):
    tracks = FleetTracks()
    def sample(stamp, speed, distance=0.):
        x,y = xy
        row = dict(kind='vehicle', model='OTK', name='TEST', good=True, timestamp=stamp,
                   x=x-.847324*distance, y=y+.531076*distance, yaw=338., lane_hint=(road,'3'),
                   info=dict(positionSource='monitor_realMsg', vehicleSpeed=speed,
                             taskType=operation, heading='112.0'))
        tracks.render([row],lanes,stamp/1000)
        assert row['yaw']==338. and row['info']['heading']=='112.0'
        assert row['display']['number']=='3' and not row['display'].get('pin')
        return row['display']

    for stamp in (1000,1000,2000):
        d = sample(stamp,0.)
        assert d['yaw']==pytest.approx(147.922,abs=.001)
        assert d['yardHeading']==302.08
    # A stale monitor heading on departure must not flip the cab again.
    assert sample(3000,2.,2.)['yaw']==pytest.approx(147.922,abs=.001)
    tracks = FleetTracks()
    assert sample(4000,2.)['yaw']==pytest.approx(327.922,abs=.001)
    # A new speed at the very same GPS position reuses the accepted pose.
    assert sample(5000,0.)['yaw']==pytest.approx(147.922,abs=.001)


def test_parked_direction_needs_a_unique_full_length_yard_straight():
    road = dict(lvid='L',rvid='R',num='1',lv_fc='3',dummy='2',slnid='A',elnid='B')
    line = [(0.,0.),(100.,0.)]
    def heading(*, x=50., model='OTK', speed=0., shared=False, **attributes):
        features = [(dict(road,**attributes),[line])]
        if shared:
            features.append((dict(road,lvid='L2',slnid='B',elnid='A'),[line[::-1]]))
        lanes = LaneMap(features,lambda p:p)
        row = pos(x,0.,yaw=180.)
        row['model'] = model
        row['info']['vehicleSpeed'] = speed
        FleetTracks().render([row],lanes,10.)
        return row['display']['yaw']
    assert heading()==0.
    for options in (dict(x=6.), dict(x=94.), dict(shared=True), dict(slnid=''),
                    dict(speed=1.), dict(speed=None), dict(model='ITK'), dict(model='AIV'),
                    dict(lv_fc='2'), dict(dummy='1')):
        assert heading(**options)==180.


@pytest.mark.parametrize('model,stale', [('ITK',False),('OTK',False),('OTK',True)])
def test_4c07_straight_holds_cab_through_gps_jitter_stop_and_reverse(lanes,model,stale):
    tracks = FleetTracks()
    # H220, 4C07 lane 3. Alternate left/right fixes and short steps that
    # make the course between fixes disagree with the measured cab bearing.
    x,y = 382.612,-303.398
    yaw = 147.921839642
    a,b = math.cos(math.radians(yaw)),math.sin(math.radians(yaw))
    stations = [0.,1.,2.,3.,3.4,3.8,4.2,4.2,4.2,3.8,3.4,3.,2.,1.]
    for i,t in enumerate(stations):
        sign = (-1)**i
        speed = 0. if i in (7,8) else 2.
        bearing = 338. if stale and i else yaw+3.*sign
        row = pos(x+a*t-b*.23*sign,y+b*t+a*.23*sign,bearing,
                  10000+200*i,('1000000675331289301','3'))
        row.update(model=model)
        row['info'].update(vehicleSpeed=speed,courseAngle=302.+sign*8.)
        raw = row['x'],row['y'],row['yaw']
        tracks.render([row],lanes,10.+.2*i)
        assert raw==(row['x'],row['y'],row['yaw'])
        d = row['display']
        assert d['number']=='3' and not d.get('pin')
        assert d['yaw']==pytest.approx(yaw,abs=.00001)
        assert d.get('pathFilter')!='steering'
        assert (d['x'],d['y'])==pytest.approx((x+a*t,y+b*t),abs=.001)


def test_straight_lock_releases_for_a_measured_lane_change_and_exit():
    features = [(dict(lvid=str(i),rvid='R',num=str(i),lv_fc='3',dummy='2'),
                 [[(0.,y),(100.,y)]]) for i,y in enumerate((0.,5.7),1)]
    lanes = LaneMap(features,lambda p:p)
    fleet = FleetTracks()
    def sample(i,x,y,yaw,lane):
        row = pos(x,y,yaw,10000+200*i,('R',lane))
        fleet.render([row],lanes,10.+.2*i)
        return row['display']
    assert sample(0,40.,0.,0.,'1')['yaw']==0.
    change = [sample(i,40.+i,i*.38,20.8,'1' if i<8 else '2') for i in range(1,16)]
    assert any(p['yaw']>1. and p['yaw']<35. for p in change)
    for i in range(16,56):
        d = sample(i,40.+i,5.7,0.,'2')
    assert d['number']=='2' and d['y']==pytest.approx(5.7) and d['yaw']==pytest.approx(0.)
    for i in range(1,19):
        angle = math.radians(i*5.)
        d = sample(55+i,95.+13.*math.sin(angle),5.7+13.*(1.-math.cos(angle)),i*5.,'')
    assert 'number' not in d and 80.<d['yaw']<100.


def test_entrance_needs_evidence_and_reacquires_after_a_bad_fix(lanes):
    x,y=PROJECT(tuple(GPS.values()))
    tracks=FleetTracks()
    for stamp,hint in [(10000,(ROAD,'1',6000)),(10200,('another','1'))]:
        row=pos(x,y,stamp=stamp,hint=hint)
        tracks.render([row],lanes,stamp/1000)
        assert row['display']['pin'] and row['display']['yardGuard']=='blocked'
    row=pos(x,y,stamp=10400,hint=(ROAD,'1'))
    tracks.render([row],lanes,10.4)
    assert not row['display'].get('pin') and row['display']['number']=='1'
    crossing=pos(x,y,yaw=57.9,hint=(ROAD,'1'))
    FleetTracks().render([crossing],lanes,10.)
    assert crossing['display']['pin'] and 'number' not in crossing['display']


def test_unique_adjacent_straight_does_not_use_a_distant_task(lanes):
    row=pos(221.374,36.653)
    row['info'].update(vehicleSpeed=0.,targetAreaCode='XQ3637')
    FleetTracks().render([row],lanes,10.)
    d=row['display']
    assert d['number']=='3' and d['yardGuard']=='unique'
    assert d['shift']==pytest.approx(9.22,abs=.02) and not collides(lanes,d)


def test_spacing_must_not_put_the_back_of_a_queue_in_a_stack():
    segment = dict(lvid='L',rvid='R',num='1')
    yz=YardClearance([(1.,0.,1.,0.,.5,5.)])
    lanes=LaneMap([(segment,[[(0.,0.),(100.,0.)]])],lambda p:p,yard=yz)
    a,b=pos(10.,0.,0.,name='A'),pos(20.,0.,0.,name='B')
    FleetTracks().render([a,b],lanes,10.)
    assert a['display']['yardGuard']=='spacing' and a['display']['x']==10.
    assert not any(collides(lanes,r['display']) for r in (a,b))
    assert sum(bool(r['display'].get('pin')) for r in (a,b))==1
