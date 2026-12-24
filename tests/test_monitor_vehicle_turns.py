"""Offline Kit-clock checks for the signed cab heading and centre trajectory."""
import math
from pathlib import Path
import sys

import pytest

from services.port_yard_clearance import YardClearance

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'omniverse/scripts'))
from port_mqtt_vehicle_motion import VehicleMotion


def turn(a,b):
    return (b-a+180.)%360.-180.


class Drive:
    def __init__(self,model='ITK',source='real_data'):
        self.motion = VehicleMotion(YardClearance())
        self.model, self.source = model, source
        self.row = {}

    def step(self,now):
        for _,row,x,y,yaw in self.motion.step(now):
            row.update(x=x,y=y,yaw=yaw)
        return tuple(self.row[k] for k in ('x','y','yaw'))

    def push(self,now,pose,**extra):
        if self.row:
            self.step(now)
        stamp = round(now*1000)
        row = dict(model=self.model,x=pose[0],y=pose[1],yaw=pose[2],
                   poseStamp=stamp,timestamp=stamp,
                   info=dict(positionSource=self.source,vehicleSpeed=5.),**extra)
        self.motion.push('truck',row,self.row,now)
        self.row = row
        return self.step(now)


def arc(radius,degrees,reverse=False):
    theta = math.radians(degrees)
    r = math.copysign(radius,degrees)*(-1 if reverse else 1)
    return r*math.sin(theta), r*(1.-math.cos(theta)), degrees%360.


def check_tangents(frames,reverse=False):
    for a,b in zip(frames,frames[1:]):
        if math.dist(a[:2],b[:2]) < 1.e-6:
            continue
        course = math.degrees(math.atan2(b[1]-a[1],b[0]-a[0]))
        mid = a[2]+turn(a[2],b[2])*.5
        assert abs(turn(mid,course+(180. if reverse else 0.))) < .02


@pytest.mark.parametrize('sign', [1,-1])
@pytest.mark.parametrize('reverse', [False,True])
def test_retargeting_a_five_hz_turn_keeps_tangents_and_speed(sign,reverse):
    drive = Drive()
    frames = []
    for i in range(21):
        # A new sample arrives before the previous animation finishes.
        target = arc(13.,sign*4.5*i,reverse)
        frames.append(drive.push(i*.2,target))
        frames.extend(drive.step(i*.2+j*.01) for j in range(1,20))
    frames.extend(drive.step(4.+j*.01) for j in range(20,46))
    assert frames[-1]==target
    check_tangents(frames,reverse)
    rates = [sign*turn(a[2],b[2])*100. for a,b in zip(frames,frames[1:])]
    assert min(rates)>=-1.e-6 and max(rates)<24.
    # Start at the second moving fix, after the initial stationary sample.
    assert max(abs(rates[i]-rates[i-1]) for i in range(40,401,20)) < 1.


@pytest.mark.parametrize('model,source', [('OTK','real_data'),('ITK','monitor_realMsg')])
def test_sparse_truck_reaches_a_large_arc_without_repeated_snapshots(model,source):
    drive = Drive(model,source)
    start = drive.push(0.,(0.,0.,0.))
    target = arc(15.,48.)
    assert drive.push(1.,target)==start
    frames = [drive.step(1.+i*.01) for i in range(110)]
    assert frames[-1]==target
    check_tangents(frames)
    for x,y,_ in frames:
        assert math.hypot(x,y-15.)==pytest.approx(15.,abs=.001)
    # A real gap still reacquires instead of extending the previous arc.
    new = arc(15.,68.)
    assert drive.push(3.,new)==new


def test_long_lane_change_steers_out_and_returns_to_parallel():
    drive = Drive()
    drive.push(0.,(0.,0.,0.))
    target = (12.,1.5,0.)
    drive.push(.2,target,pathFilter='steering')
    frames = [drive.step(.2+i*.01) for i in range(81)]
    assert frames[-1]==target
    assert all(a[1]<=b[1]+1.e-8 for a,b in zip(frames,frames[1:]))
    assert 9. < max(turn(0.,p[2]) for p in frames) < 12.
    check_tangents(frames)


def test_short_lateral_correction_cannot_wag_a_parallel_cab():
    drive = Drive()
    drive.push(0.,(0.,0.,0.))
    drive.push(.2,(1.,.15,0.),pathFilter='steering')
    assert all(drive.step(.2+i*.01)[2]==0. for i in range(45))


def test_no_countersteer_when_the_chord_lags_the_new_heading():
    drive = Drive()
    drive.push(0.,(0.,0.,0.))
    drive.push(.2,(8.,.1,20.))
    angles = [turn(0.,drive.step(.2+i*.01)[2]) for i in range(53)]
    assert angles[0]==pytest.approx(0.) and angles[-1]==20.
    assert angles==sorted(angles)
