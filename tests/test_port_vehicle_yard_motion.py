"""Exercise the final Kit poses between validated yard fixes, without USD."""
import math
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace

from services.port_mqtt_lanes import FleetTracks, LaneMap
from services.port_mqtt_readonly import PROJECT, ROOT
from services.port_yard_clearance import YardClearance

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'omniverse/scripts'))
from port_mqtt_vehicle_motion import VehicleMotion
from port_mqtt_vehicle_frame import include_load, yard_hit


class Yard(YardClearance):

    def __init__(self, x, y):
        super().__init__([(x,y,1.,0.,.01,.01)])
        self.checks = []

    def overlaps(self, x, y, yaw, length, width):
        self.checks.append((x,y,yaw,length,width))
        return super().overlaps(x,y,yaw,length,width)


class Replay:
    def __init__(self, yard):
        self.motion = VehicleMotion(yard)
        self.prev = {}

    def step(self, now):
        for _,row,x,y,yaw in self.motion.step(now):
            row.update(x=x,y=y,yaw=yaw)
            self.prev.update(row)
        return tuple(self.prev.get(k) for k in ('x','y','yaw'))

    def push(self, now, x, y, yaw, model='ITK', **extra):
        self.step(now)
        stamp = round(now*1000)
        row = dict(x=x,y=y,yaw=yaw,model=model,poseStamp=stamp,timestamp=stamp,
                   info=dict(positionSource='real_data'),**extra)
        self.motion.push('truck',row,self.prev,now)
        self.prev.update(row)


class YardMotionTests(unittest.TestCase):
    def test_yard_lateral_corrections_do_not_steer_intermediate_frames(self):
        feature = dict(lvid='lane',rvid='yard',num='1',lv_fc='3',dummy='2')
        lanes = LaneMap([(feature,[[(0.,0.),(150.,0.)]])],lambda p:p)
        for model in ('ITK','OTK'):
            fleet = FleetTracks()
            replay = Replay(YardClearance())
            filters = set()
            for i in range(30):
                now = 1.+i*.2
                row = dict(kind='vehicle',name='T',model=model,good=True,timestamp=1000+200*i,
                           x=40.+i,y=1.2+.3*(-1)**i,yaw=3.*(-1)**i,lane_hint=('yard','1'),
                           info=dict(vehicleSpeed=5.,positionSource='real_data'))
                fleet.render([row],lanes,now)
                d = row['display']
                filters.add(d.get('pathFilter'))
                replay.push(now,d['x'],d['y'],d['yaw'],model,pathFilter=d.get('pathFilter'))
                for j in range(1,5):
                    x,y,yaw = replay.step(now+j*.04)
                    self.assertAlmostEqual(yaw,0.)
            self.assertIn('straight',filters)
            self.assertAlmostEqual(replay.step(now+2.)[0],69.)

    def test_long_gap_only_connects_clear_longitudinal_travel(self):
        for obstacle,expected in ((YardClearance(),True),(Yard(12.,0.),False)):
            live = VehicleMotion(obstacle)
            first = dict(model='ITK',x=0.,y=0.,yaw=0.,info=dict(vehicleSpeed=8.),
                         timestamp=1000,poseStamp=1000,poseSource='real_data')
            live.push('H',first,{},1.)
            fix = dict(first,timestamp=4000,poseStamp=4000,x=25.)
            live.push('H',fix,first,1.3)
            assert bool(live)==expected
            if expected:
                assert fix.get('pathFilter')=='gap' and fix['x']==0.
                x = next(iter(live.step(2.)))[2]
                assert 0<x<25
                assert next(iter(live.step(3.1)))[2]==25.
            else:
                # A discontinuous observation may reappear on the far side,
                # but no in-between pose may drive through the obstruction.
                assert not list(live.step(2.))

    def test_45_foot_rear_overhang_uses_the_visible_dock_center(self):
        row = dict(model='ITK')
        stack = Yard(-8.65,0.)
        size = stack.SIZE['ITK']
        self.assertFalse(yard_hit(stack,row,(0.,0.,0.)))
        cargo = SimpleNamespace(dock=SimpleNamespace(center=-2.19635),
                                box=SimpleNamespace(length=13.716))
        include_load(row,size,cargo)
        self.assertTrue(yard_hit(stack,row,(0.,0.,0.)))
        self.assertFalse(yard_hit(stack,row,(0.,0.,180.)))
        include_load(row,size,None)
        self.assertFalse(yard_hit(stack,row,(0.,0.,0.)))

    def test_h418_turn_after_gap_takes_a_clear_continuous_arc(self):
        yard = YardClearance.load(ROOT,PROJECT)
        start = (27.17,-151.25,96.84)
        finish = (13.88,-139.96,147.92)
        self.assertTrue(yard.overlaps(*[(a+b)/2 for a,b in zip(start,finish)],*yard.SIZE['ITK']))
        replay = Replay(yard)
        replay.push(0.,*start)
        replay.push(.22,*finish)
        old = start
        for i in range(1,121):
            current = replay.step(.22+.01*i)
            self.assertLess(math.dist(old[:2],current[:2]),.2)
            self.assertFalse(yard.overlaps(*current,*yard.SIZE['ITK']))
            old = current
        self.assertEqual(current,finish)

    def test_separately_timed_trucks_approach_without_overlapping(self):
        yard = YardClearance()
        motion = VehicleMotion(yard)
        def row(x, stamp, model, source):
            return dict(model=model,x=x,y=0.,yaw=0.,timestamp=stamp,poseStamp=stamp,
                        poseSource=source,info=dict(vehicleSpeed=6.))
        lead = row(20.,0,'OTK','monitor_realMsg')
        follow = row(2.,0,'ITK','real_data')
        motion.push('lead',lead,{},0.)
        motion.push('follow',follow,{},0.)
        lead2,follow2 = row(29.,250,'OTK','monitor_realMsg'),row(11.,250,'ITK','real_data')
        motion.push('lead',lead2,lead,.25)
        motion.push('follow',follow2,follow,.25)
        for i in range(1,111):
            for _,r,x,y,yaw in motion.step(.25+.01*i):
                r.update(x=x,y=y,yaw=yaw)
            self.assertGreater(lead2['x']-follow2['x'],(17.27+15.21)/2)
        self.assertEqual((lead2['x'],follow2['x']),(29.,11.))
        self.assertFalse(motion)

    def test_h321_intersection_between_safe_approach_and_lane_fix(self):
        yard = YardClearance.load(ROOT,PROJECT)
        x,y = PROJECT((121.6464309,31.3342664))
        yaw = 147.89
        a = math.radians(yaw)
        c,s = math.cos(a),math.sin(a)
        size = yard.SIZE['ITK']
        self.assertTrue(yard.overlaps(x,y,yaw,*size))
        # Synthetic fixes around the reported intersection. The straight
        # chord between two clear positions clips the end of the stack.
        approach = (x-8*c,y-8*s,yaw)
        lane = (x+5*c+5.42*s,y+5*s-5.42*c,yaw)
        self.assertFalse(yard.overlaps(*approach,*size))
        self.assertFalse(yard.overlaps(*lane,*size))
        guarded,baseline = Replay(yard),Replay(None)
        for replay in (guarded,baseline):
            replay.push(0.,*approach)
            replay.push(.2,*lane)
        self.assertTrue(yard.overlaps(*baseline.step(.6),*size))
        for i in range(1,31):
            self.assertFalse(yard.overlaps(*guarded.step(.2+i*.04),*size))
        self.assertEqual(guarded.step(1.5),lane)

    def test_rotating_trailer_cannot_sweep_through_stack(self):
        yard = Yard(-7.45,0.)
        replay = Replay(yard)
        replay.push(0.,0.,0.,335.)
        replay.push(.2,0.,0.,25.)
        clear = replay.step(.28)
        self.assertGreater(clear[2],335.)
        self.assertEqual(replay.step(.41),clear)
        count = len(yard.checks)
        # The proposed angle has cleared the far side but is still synthetic.
        self.assertEqual(replay.step(.59),clear)
        self.assertEqual(len(yard.checks),count)
        self.assertEqual(replay.step(.63),(0.,0.,25.))
        self.assertFalse(replay.motion)

    def test_slow_frame_cannot_skip_a_blocked_interval(self):
        replay = Replay(Yard(8.75,0.))
        replay.push(0.,0.,0.,0.)
        replay.push(.2,17.5,0.,0.)
        self.assertEqual(replay.step(1.26),(0.,0.,0.))
        self.assertEqual(replay.step(1.31),(17.5,0.,0.))

    def test_fresh_route_can_move_back_away_from_a_stack(self):
        # Approach along the vehicle axis. A lateral-only jump must not
        # advance at all, even before the first obstructed frame.
        replay = Replay(Yard(8.75,0.))
        replay.push(0.,0.,0.,0.)
        replay.push(.2,17.5,0.,0.)
        first = replay.step(.25)
        self.assertGreater(first[0],0.)
        self.assertEqual(replay.step(.56),first)
        replay.push(.6,.2,0.,0.)
        self.assertLess(replay.step(.7)[0],first[0])
        self.assertEqual(replay.step(1.05),(.2,0.,0.))

    def test_reject_pure_sideways_flight_even_on_open_ground(self):
        replay = Replay(YardClearance())
        replay.push(0.,0.,0.,90.)
        replay.push(.2,12.,0.,90.)
        for t in (.23,.35,.52,.72,.88):
            self.assertEqual(replay.step(t),(0.,0.,90.))
        replay.push(.89,0.,1.,90.)
        self.assertEqual(replay.step(1.3),(0.,1.,90.))

    def test_repeated_updates_cannot_hold_a_confirmed_destination_forever(self):
        replay = Replay(Yard(6.,7.3))
        replay.push(0.,0.,0.,90.)
        replay.push(.2,12.,0.,90.)
        replay.step(.6)
        replay.push(.61,12.1,0.,90.)
        replay.step(.81)
        replay.push(.82,12.2,0.,90.)
        self.assertEqual(replay.step(.96),(12.2,0.,90.))

    def test_safe_motion_uses_the_template_bounds_and_retains_quay_clearance(self):
        for model in ('ITK','OTK','AIV'):
            with self.subTest(model=model):
                yard = Yard(200.,200.)
                live,baseline = Replay(yard),Replay(None)
                length,width = yard.SIZE[model]
                edge = (0.,1.,0.,length/2,width/2)
                for replay in (live,baseline):
                    replay.push(0.,0.,-length/2,55.,model,quayEdge=edge)
                    replay.push(.2,1.,-length/2,112.,model,quayEdge=edge)
                for i in range(1,40):
                    now = .2+i*.01
                    self.assertEqual(live.step(now),baseline.step(now))
                self.assertEqual(len(yard.checks),39)
                for _,y,yaw,l,w in yard.checks:
                    self.assertEqual((l,w),yard.SIZE[model])
                    angle = math.radians(yaw)
                    self.assertLessEqual(y+(l*abs(math.sin(angle))+w*abs(math.cos(angle)))/2,1e-8)
