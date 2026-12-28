"""Offline steering, articulation, clearance and measured yard lane changes."""
import math
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from services.port_mqtt_lanes import FleetTracks, LaneMap
from services.port_yard_clearance import YardClearance

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'omniverse/scripts'))
from port_mqtt_steering import (FRONT, HITCH, JOINT_LIMIT, NEUTRAL, TRACK,
                                Steering, clear_angles, steer_fleet)
from port_mqtt_vehicle_frame import _body, _touch, include_load


def pose(model, x=0., y=0., yaw=0., speed=5.):
    return dict(model=model,kind='vehicle',name='TEST',good=True,x=x,y=y,yaw=yaw,
                info=dict(positionSource='real_data',vehicleSpeed=speed))


@pytest.mark.parametrize('model',['ITK','OTK'])
@pytest.mark.parametrize('side',[1,-1])
@pytest.mark.parametrize('travel',[1,-1])
def test_ackermann_turn_and_return_to_straight(model,side,travel):
    """Keep the wheel sign when reversing with the same steering input."""
    rig = Steering(model)
    dt, radius = .04, 16.*side
    assert rig.advance(pose(model),0.)==NEUTRAL
    prev = NEUTRAL
    for i in range(1,121):
        a = travel*5.*dt*i/radius
        x,y = radius*math.sin(a),radius*(1.-math.cos(a))
        row = pose(model,x,y,math.degrees(a)%360.)
        angles = rig.advance(row,i*dt)
        assert all(0. < side*value <= limit for value,limit in zip(angles,(JOINT_LIMIT[model],32.,32.)))
        for old,value,rate in zip(prev,angles,(26.,55.,55.)):
            assert abs(value-old) <= rate*dt+1.e-8
        prev = angles
    _,left,right = angles
    assert left>right  # Inside wheel turns farther in either direction.
    for wheel,offset in ((left,TRACK[model]/2),(right,-TRACK[model]/2)):
        measured = (FRONT[model]-HITCH[model])/math.tan(math.radians(wheel))+offset
        assert measured==pytest.approx(radius,abs=.001)

    # The cab and trailer must not continue sweeping once stopped mid-bend.
    stopped = pose(model,x,y,row['yaw'],speed=0.)
    for i in range(121,151):
        assert rig.advance(stopped,i*dt)==angles
    for i in range(151,301):
        distance = (i-150)*dt*travel*5.
        row = pose(model,x+distance*math.cos(a),y+distance*math.sin(a),stopped['yaw'])
        now = rig.advance(row,i*dt)
        assert all(abs(v)<=abs(p)+1.e-8 for v,p in zip(now,prev))
        prev = now
    assert now==NEUTRAL


@pytest.mark.parametrize('flag',[dict(yardStraight=True),dict(yardHeading=0.),
                                 dict(bridge='1'),dict(obstacleGuard={'reason':'rtg'}),
                                 dict(pathFilter='straight'),dict(pathFilter='rest')])
def test_alignment_corrections_do_not_command_a_steering_angle(flag):
    rig = Steering('OTK')
    rig.advance(pose('OTK'),1.)
    assert rig.advance(dict(pose('OTK',.5,.01,2.),**flag),1.1)==NEUTRAL


@pytest.mark.parametrize('flag',[dict(pin=True),dict(deck_alignment={'crane':'H220'}),
                                 dict(work_lane={'block':'4C'}),dict(positionReset=True),
                                 dict(pathFilter='reacquired'),dict(offSurface=True)])
def test_registration_resets_a_turn_without_fictitious_steering(flag):
    rig = Steering('ITK')
    rig.advance(pose('ITK'),1.)
    assert rig.advance(pose('ITK',.5,0.,2.),1.1)!=NEUTRAL
    assert rig.advance(dict(pose('ITK',1.,.03,4.),**flag),1.2)==NEUTRAL


@pytest.mark.parametrize('model',['ITK','OTK'])
def test_parked_jitter_cannot_turn_front_wheels(model):
    rig = Steering(model)
    for i in range(30):
        row = pose(model,x=.03*(i%2),yaw=.10*(i%2),speed=0.)
        assert rig.advance(row,i*.05)==NEUTRAL


@pytest.mark.parametrize('model',['ITK','OTK'])
@pytest.mark.parametrize('direction',[1,-1])
def test_aligned_axles_keep_signed_travel_across_heading_wrap(model,direction):
    motion = Steering(model)
    motion.advance(pose(model,yaw=359.99),1.)
    start = motion.last
    row = pose(model,x=direction*.5,y=.02,yaw=.01)
    assert motion.advance(row,1.1)==NEUTRAL
    motion.integrate_roll(start,0.,row,0.,False)
    assert motion.tractor_metres == motion.trailer_metres == pytest.approx(direction*.5)


def test_duplicate_stop_snapshot_flushes_deferred_axle_travel_once():
    motion = Steering('ITK')
    row = pose('ITK',x=.5)
    key = ('vehicle','truck')
    writes = []
    def write(angles):
        writes.append((angles,motion.tractor_metres,motion.trailer_metres))
        motion.tractor_metres = motion.trailer_metres = 0.
    rig = SimpleNamespace(motion=motion,drawn=NEUTRAL,write=write,
                          cad=SimpleNamespace(pending_roll=False))
    motion.advance(pose('ITK'),1.)
    args = {key:rig},{key:(row,)},set()
    steer_fleet(*args,1.1,None,deferred={key})
    assert not writes
    steer_fleet(*args,1.11,None,snapshot=True)
    steer_fleet(*args,1.12,None,snapshot=True)
    assert writes == [(NEUTRAL,.5,.5)]
    assert motion.last == (.5,0.,0.,1.1)


def test_adjacent_truck_limits_articulation_before_contact():
    yard = YardClearance()
    row = pose('OTK')
    angles = (20.,15.,14.)
    free,parts = clear_angles(row,angles,yard,[])
    assert free==angles
    other = _body((-3.,3.65,0.),yard.SIZE['ITK'],{})
    assert not _touch(_body((0.,0.,0.),yard.SIZE['OTK'],row),other)
    assert any(_touch(part,other) for part in parts)
    safe,parts = clear_angles(row,angles,yard,[other])
    assert 0.<safe[0]<angles[0]
    assert not any(_touch(part,other) for part in parts)


@pytest.mark.parametrize('snapshot',[False,True])
def test_fleet_neighbours_match_ordered_full_scan(monkeypatch,snapshot):
    yard = YardClearance()
    # Interleave quadrants, exact cutoffs and a load shifted inside the window.
    rows = {
        'first':pose('ITK',0.,0.),
        'corner':pose('AIV',21.999,-21.999),
        'edge':pose('AIV',-22.,0.),
        'pinned':dict(pose('ITK',0.,.5),pin=True),
        'second':pose('OTK',-2.,3.7),
        'hidden':pose('ITK',0.,-1.),
        'overhang':dict(pose('ITK',22.3,20.),_longitudinal=(-.6,16.41)),
        'negative':pose('ITK',-22.01,-22.01),
        'across':pose('AIV',-43.99,-43.99),
        'far':pose('AIV',-340.,100.),
    }
    objects = {('vehicle',name):(dict(row,name=name),) for name,row in rows.items()}
    objects['rtg','crane'] = (pose('RTG'),)
    hidden = {('vehicle','hidden')}
    rigs = {}
    turns = ('second','first','negative')
    initial = (15.,20.,19.)
    written = {}
    for name in turns:
        row = rows[name]
        motion = Steering(row['model'])
        motion.last = row['x'],row['y'],row['yaw'],1.
        motion.angles = initial
        rigs['vehicle',name] = SimpleNamespace(motion=motion,write=lambda a,n=name: written.update({n:a}))

    bodies = {name:(_body((r['x'],r['y'],r['yaw']),yard.SIZE[r['model']],r),)
              for name,r in rows.items() if name!='hidden' and not r.get('pin')}
    expected = {}
    def compare(row,angles,yard,others):
        name = row['name']
        reference = [p for key,parts in bodies.items() if key!=name
                     and abs(parts[0][0]-row['x'])<22. and abs(parts[0][1]-row['y'])<22.
                     for p in parts]
        assert others == reference
        expected[name],parts = clear_angles(row,initial,yard,reference)
        bodies[name] += parts
        return clear_angles(row,angles,yard,others)

    monkeypatch.setattr('port_mqtt_steering.clear_angles',compare)
    steer_fleet(rigs,objects,hidden,1.1,yard,snapshot=snapshot)
    assert tuple(written)==turns
    assert written==expected
    assert len(bodies['second'])==3


def test_itk_clips_progressively_as_an_adjacent_queue_gets_closer():
    yard = YardClearance()
    row = pose('ITK')
    previous = 20.
    for cm in range(550,269,-5):
        neighbour = _body((-2.,cm/100.,0.),yard.SIZE['ITK'],{})
        angles,parts = clear_angles(row,(20.,15.,14.),yard,[neighbour])
        assert not any(_touch(part,neighbour) for part in parts)
        assert 0. <= previous-angles[0] < .7
        previous = angles[0]
    assert previous < 1.


def test_only_the_45ft_overhang_sweeps_the_corner():
    yard = YardClearance([(-8.65,1.55,1.,0.,.03,.03)])
    row = pose('ITK')
    angles = (4.,15.,14.)
    assert clear_angles(row,angles,yard,[])[0]==angles
    load = SimpleNamespace(dock=SimpleNamespace(center=-2.19635),
                           box=SimpleNamespace(length=13.716))
    include_load(row,yard.SIZE['ITK'],load)
    safe,_ = clear_angles(row,angles,yard,[])
    assert 0. < safe[0] < angles[0]
    include_load(row,yard.SIZE['ITK'],None)
    assert clear_angles(row,angles,yard,[])[0]==angles


@pytest.mark.parametrize('model',['ITK','OTK'])
@pytest.mark.parametrize('direction',[1,-1])
def test_shallow_lane_change_follows_measured_diagonal(model,direction):
    # A 5.7 m lane change over 48 m peaks near 10 degrees. Each individual
    # heading is well inside the straight-road noise threshold.
    features = [(dict(lvid=str(i),rvid='R',num=str(i),lv_fc='3',dummy='2'),
                 [[(-20.,y),(100.,y)]]) for i,y in enumerate((0.,5.7),1)]
    lanes = LaneMap(features,lambda p:p)
    fleet = FleetTracks()
    seen = []
    for i in range(52):
        u = min(1.,i/48.)
        y = (0. if direction==1 else 5.7)+direction*5.7*u*u*(3.-2.*u)
        yaw = math.degrees(math.atan(direction*6.*5.7/48.*u*(1.-u)))%360.
        row = pose(model,float(i),y,yaw)
        row.update(timestamp=10000+i*200,lane_hint=('R','1' if y<=2.85 else '2'))
        fleet.render([row],lanes,10.+i*.2)
        assert (row['x'],row['y'],row['yaw'])==(i,y,yaw)
        d = row['display']
        assert not d.get('pin') and not d.get('positionReset')
        assert abs(d['y']-y)<.2
        if seen:
            assert -.001 <= direction*(d['y']-seen[-1]['y']) <= .22
            assert abs((d['yaw']-seen[-1]['yaw']+180.)%360.-180.)<4.
        seen.append(d)
    assert seen[0]['number']!=seen[-1]['number']
    assert 9.<direction*((seen[24]['yaw']+180.)%360.-180.)<11.
    assert (seen[-1]['y'],seen[-1]['yaw'])==pytest.approx((y,0.))
