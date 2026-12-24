"""Lane, timing and outlier regressions based on the Waisi read-only feeds."""
import json
import math
import unittest

from services.port_mqtt_lanes import FleetTracks, LaneMap, render_vehicles, conflicts
from services.port_mqtt_readonly import State, PROJECT, ROOT, shapefile_features


class FleetContinuityTests(unittest.TestCase):
    def setUp(self):
        self.state = State(LaneMap([], lambda p:p))
        self.state.link = 'subscribed'
        self.coords = dict(longitude=121.6457, latitude=31.3348)

    def report(self, stamp, now, name='T', model='ITK', heading=90):
        row = dict(self.coords, machNo=name, machType=model, curTime=stamp,
                   vehicleHeading=heading, speed=3, taskId='T1')
        self.state.ingest('real_data/receipt/'+name, json.dumps(
            dict(ts=stamp, pid=610, business_data=row)), now)

    def test_brief_direct_gap_preserves_pose_and_resumes_without_duplicates(self):
        self.report(1000, 5.1)
        first, = self.state.snapshot(6.99)['devices']
        track = self.state.tracks.tracks['T']
        for now in (7.01, 9., 11.85):
            frame = self.state.snapshot(now)
            held, = frame['devices']
            self.assertFalse(held['good'])
            self.assertNotIn('taskId', held['info'])
            self.assertNotIn('vehicleSpeed', held['info'])
            self.assertEqual(frame['lanes']['held'], 1)
            self.assertEqual(held['info']['trackingState'], 'held')
            self.assertEqual(held['display'], first['display'])
            self.assertEqual(held['timestamp'], 1000)
            self.assertIs(self.state.tracks.tracks['T'], track)
        self.assertNotIn('trackingState', first['info'])
        self.report(7350, 11.9)
        live, = self.state.snapshot(11.9)['devices']
        self.assertNotIn('trackingState', live['info'])
        self.assertEqual(live['display']['poseStamp'], 7350)

    def test_timeout_replay_disconnect_and_identity_change(self):
        self.report(1000, 1.)
        self.state.snapshot(2.9)
        self.report(1000, 2.95)
        self.assertEqual(self.state.snapshot(3.)['lanes']['held'], 1)
        self.assertFalse(self.state.snapshot(8.91)['devices'])
        self.assertFalse(self.state.tracks.tracks or self.state.tracks.spacing or self.state.tracks.recent)
        self.report(10000, 10.)
        self.state.snapshot(10.)
        self.report(11000, 11., model='AIV')
        new, = self.state.snapshot(11.)['devices']
        self.assertEqual(new['model'], 'AIV')
        only, = self.state.snapshot(13.)['devices']
        self.assertEqual(only['model'], 'AIV')
        self.state.link = 'disconnected'
        self.assertFalse(self.state.snapshot(13.1)['devices'])
        self.state.link = 'subscribed'
        self.assertFalse(self.state.snapshot(13.2)['devices'])

    def test_headingless_otk_never_uses_expired_heading_as_a_new_fix(self):
        monitor = dict(self.coords, vehicleNo='T', vehicleType='OTK', heading=90)
        self.state.ingest('monitor_realMsg/vehicle/1', json.dumps(
            dict(ts=1000, business_data=[monitor])), 1.)
        self.report(8500, 8.5, model='OTK', heading=None)
        last, = self.state.snapshot(9.)['devices']
        self.report(9100, 9.1, model='OTK', heading=None)
        held, = self.state.snapshot(9.1)['devices']
        self.assertEqual(held['info']['trackingState'], 'held')
        self.assertEqual(held['display'], last['display'])
        self.assertEqual(held['timestamp'], 8500)
        self.assertFalse(self.state.snapshot(15.1)['devices'])

    def test_new_model_without_a_bearing_never_keeps_old_truck_on_screen(self):
        self.report(1000, 1.)
        self.state.snapshot(1.)
        self.report(2000, 2., model='OTK', heading=None)
        self.assertFalse(self.state.snapshot(2.)['devices'])

    def test_old_monitor_has_a_hard_age_limit(self):
        row = dict(self.coords, vehicleNo='T', vehicleType='ITK', heading=90)
        self.state.ingest('monitor_realMsg/vehicle/1', json.dumps(
            dict(ts=1000, business_data=[row])), 12.)
        self.state.snapshot(20.)
        self.assertEqual(self.state.snapshot(21.)['lanes']['held'], 1)
        self.assertFalse(self.state.snapshot(23.)['devices'])

    def test_fresh_vehicle_does_not_yield_to_or_queue_behind_held_truck(self):
        self.report(1000, 1., name='Z')
        self.state.snapshot(2.)
        self.report(3200, 3.2, name='A')
        live, held = self.state.snapshot(3.2)['devices']
        self.assertEqual((live['name'],held['name']), ('A','Z'))
        self.assertTrue(held['display']['pin'])
        self.assertFalse(live['display'].get('pin') or live['display'].get('spacing'))

    def test_equally_reliable_conflicting_trucks_do_not_alternate_on_jitter(self):
        def cars(a,b):
            rows = [dict(name=name, model='ITK', kind='vehicle', good=True, x=1., y=0.,
                         yaw=90., timestamp=1000, info=dict(positionSource='real_data'))
                    for name in ('A','B')]
            fleet = self.state.tracks
            fleet.update(rows, self.state.lanes)
            for row,shift in zip(rows, (a,b)):
                row['match']['shift'] = shift
            render_vehicles(rows, fleet)
            return [r['name'] for r in rows if r['display'].get('pin')]
        self.assertEqual(cars(.9,1.), ['B'])
        self.assertEqual(cars(1.,.9), ['B'])


class ParkedTruckTests(unittest.TestCase):
    def setUp(self):
        self.fleet = FleetTracks()
        self.road = dict(lvid='A1', rvid='A', num='1', lv_fc='3', dummy='2')
        self.lanes = LaneMap([(self.road, [[(0.,0.),(100.,0.)]])], lambda p:p)

    def sample(self, stamp=1000, x=20., y=2., yaw=90., speed=0., model='OTK', hint=('', '')):
        row = dict(kind='vehicle', name='T', model=model, x=x, y=y, yaw=yaw,
                   good=True, timestamp=stamp, lane_hint=hint,
                   info=dict(positionSource='real_data',vehicleSpeed=speed))
        self.fleet.update([row], self.lanes)
        render_vehicles([row], self.fleet)
        return row['display']

    def test_waisi_stopped_otk_with_monitor_heading_and_direct_position(self):
        state = State(LaneMap(shapefile_features(ROOT/'doc/map/iecs/lane_vector.shp'), PROJECT))
        coords = dict(longitude=121.6415376, latitude=31.3358811)
        monitor = dict(coords, vehicleNo='T', vehicleType='OTK', heading='0.0')
        state.ingest('monitor_realMsg/vehicle/1', json.dumps(dict(ts=1000,business_data=[monitor])), 1.)
        for n, pos in enumerate((coords, dict(longitude=121.6415488, latitude=31.3358807)), 1):
            direct = dict(pos, machNo='T', machType='OTK', curTime=n*1000, speed=0.)
            state.ingest('real_data/receipt/T', json.dumps(dict(pid=610,ts=n*1000,business_data=direct)), n)
            row, = state.snapshot(n)['devices']
            self.assertEqual(row['info']['positionSource'], 'real_data')
            self.assertEqual((row['info']['heading'],row['yaw']), ('0.0',90.))
            self.assertEqual((row['x'],row['y']),tuple(round(v,3) for v in PROJECT((pos['longitude'],pos['latitude']))))
            d = row['display']
            self.assertEqual((d['number'],d['source'],d['yardHeading']),('3','nearest',302.08))
            self.assertAlmostEqual(d['yaw'],147.919,places=3)
            if n == 1:
                self.assertEqual(d['shift'],2.39)
                self.assertAlmostEqual(d['x'],-397.394,places=2)
                self.assertAlmostEqual(d['y'],117.853,places=2)
            else:
                self.assertAlmostEqual(d['shift'],2.92,delta=.03)

    def test_acquire_after_jitter_preserve_reverse_direction_and_ignore_stale(self):
        self.assertNotIn('number', self.sample(y=3.3))
        self.assertEqual(self.sample(2000,y=3.15)['yaw'],0.)
        self.assertEqual(self.sample(1500,y=3.4)['poseStamp'],2000)
        self.assertEqual(self.sample(3000,y=2.8)['y'],0.)
        self.fleet.update([], self.lanes)
        self.assertEqual(self.sample(yaw=180.)['yaw'],180.)
        self.assertEqual(self.sample(2000,x=20.4)['yaw'],180.)
        self.assertNotIn('yardHeading',self.sample(3000,x=18.,yaw=180.,speed=2.))

    def test_stale_nonzero_bearing_needs_two_distinct_stopped_fixes(self):
        for stamp in (1000,1000,900):
            self.assertNotIn('number',self.sample(stamp,yaw=148.))
        fixed = self.sample(2000,yaw=148.)
        self.assertEqual((fixed['number'],fixed['yaw'],fixed['y']), ('1',180.,0.))
        self.assertEqual(self.sample(3000,yaw=0.,y=2.05)['yaw'],180.)

    def test_parallel_lane_tie_needs_evidence_and_never_flips_on_a_new_hint(self):
        self.lanes = LaneMap([(self.road, [[(0.,0.),(100.,0.)]]),
                              (dict(self.road,lvid='A2',num='2'), [[(0.,5.7),(100.,5.7)]])],lambda p:p)
        self.assertNotIn('number',self.sample(y=2.76, hint=('B','2')))
        second = self.sample(2000,y=2.76,hint=('', '2'))
        self.assertEqual((second['number'],second['shift']), ('2',2.94))
        self.assertEqual(self.sample(3000,y=2.63,hint=('A','1'))['number'],'2')

    def test_stopping_finishes_alignment_even_after_angle_limit(self):
        self.sample(yaw=54.,speed=2.)
        moving = self.sample(2000,x=20.3,yaw=0.)
        self.assertGreater(moving['yaw'],45.)
        stopped = self.sample(3000,x=20.3,yaw=0.)
        self.assertEqual((stopped['yaw'],stopped['y']), (0.,0.))

    def test_no_override_for_moving_trucks_other_models_or_uncertain_geometry(self):
        for opts in (dict(speed=2.), dict(speed=None), dict(model='ITK'), dict(model='AIV'),
                     dict(yaw=65.), dict(x=7.), dict(y=3.5)):
            self.fleet.update([], self.lanes)
            self.assertNotIn('number',self.sample(**opts))
        for feature in [(dict(self.road,dummy='1'), [[(0.,0.),(100.,0.)]]),
                        (dict(self.road,lv_fc='5'), [[(0.,0.),(100.,0.)]])]:
            self.fleet.update([], self.lanes)
            self.lanes = LaneMap([feature],lambda p:p)
            self.assertNotIn('number',self.sample())
        self.lanes = LaneMap([(self.road, [[(0.,0.),(100.,0.)]]),
                              (dict(self.road,lvid='A2',num='2'), [[(0.,4.),(100.,4.)]])],lambda p:p)
        self.fleet.update([], self.lanes)
        self.assertNotIn('number',self.sample())


class TrackTests(unittest.TestCase):
    def setUp(self):
        self.fleet = FleetTracks()
        self.lanes = LaneMap([(dict(lvid=str(n), rvid='A', num=str(n)), [[(0,y),(150,y)]])
                              for n,y in enumerate((0.,3.25,6.5),1)], lambda p:p)

    def sample(self, t, x=20., y=.04, yaw=0., speed=4., lane='1', source='real_data'):
        row = dict(kind='vehicle', name='H1', model='AIV', x=x, y=y, yaw=yaw, timestamp=t,
                   good=True, info=dict(positionSource=source, vehicleSpeed=speed), lane_hint=('A',lane))
        self.fleet.update([row], self.lanes)
        render_vehicles([row])
        self.assertEqual((x,y,yaw), (row['x'],row['y'],row['yaw']))
        self.info = row['info']
        return row['display']

    def test_stopped_lane_flapping_and_heading_noise(self):
        first = self.sample(0, speed=0., lane='3')
        self.assertEqual(first['number'], '1')
        for tick in range(1,34):
            r = self.sample(tick*200, y=.04 + tick%2*.06, yaw=179.*(tick%2),
                            speed=0., lane='3' if tick%2 else '1')
            self.assertEqual((r['x'],r['y'],r['yaw']), (20.,0.,0.))

    def test_moving_between_lines_ignores_alternating_lane_numbers(self):
        for tick in range(20):
            lane = '2' if tick % 2 else '1'
            d = self.sample(tick*200, x=20.+tick*.8, y=1.625, lane=lane)
            self.assertEqual((d['number'], d['y']), ('1', 0.))
            self.assertEqual(d['source'], 'nearest' if lane == '2' else 'reported')

    def test_bad_hints_cannot_pull_a_truck_across_the_midpoint(self):
        for hint in (('', '2'), ('wrong', '2'), ('A', ''), ('A', '2', 1000), ('A', '2', 8000)):
            with self.subTest(hint=hint):
                self.fleet.update([], self.lanes)
                for tick in range(4):
                    row = dict(kind='vehicle', name='H366', model='ITK', x=20.+tick, y=1.55,
                               yaw=0., good=True, timestamp=4100+tick*200, lane_hint=hint,
                               info=dict(positionSource='real_data', vehicleSpeed=5.))
                    self.fleet.update([row], self.lanes)
                    self.assertEqual((row['match']['number'], row['match']['source']), ('1','nearest'))

    def test_stopped_truck_does_not_follow_a_repeated_changed_hint(self):
        self.sample(0, y=1.625, speed=0.)
        for tick in range(1, 10):
            d = self.sample(tick*200, x=20.+tick*.04, y=1.625, speed=0., lane='2')
            self.assertEqual((d['number'], d['y']), ('1', 0.))

    def test_motion_overrides_a_stable_wrong_number_and_no_remote_snap(self):
        self.assertNotIn('number', self.sample(0, y=-5., lane='1'))
        self.fleet.update([], self.lanes)
        for tick in range(16):
            d = self.sample(tick*200, x=20.+tick*.8, y=min(tick*.35, 3.25), lane='1')
            if tick >= 6:
                self.assertEqual((d['number'], d['source']), ('2', 'nearest'))
        self.assertAlmostEqual(d['y'], 3.25)

    def test_only_fresh_distinct_monitor_reports_break_a_lane_tie(self):
        # As on the H366 yard straight, centres are 5.7 m apart.
        lanes = LaneMap([(dict(lvid=str(n), rvid='A', num=str(n)), [[(-10.,y),(100.,y)]])
                         for n,y in enumerate((-2.8, 2.9),1)], lambda p:p)
        state = State(lanes)

        def snapshot(stamp, number=None):
            pos = dict(longitude=121.6457+(stamp-1000)*5e-8, latitude=31.3348)
            if number:
                row = dict(pos, vehicleNo='H366', vehicleType='ITK', heading=90,
                           vehicleRoad='A', vehicleLane=number)
                state.ingest('monitor_realMsg/vehicle/1', json.dumps(
                    dict(ts=stamp,business_data=[row])), stamp/1000.)
            raw = dict(pos, machNo='H366', machType='ITK', vehicleHeading=90, speed=4., curTime=stamp)
            state.ingest('real_data/receipt/H366', json.dumps(
                dict(pid=610, ts=stamp, business_data=raw)), stamp/1000.)
            truck, = state.snapshot(stamp/1000.)['devices']
            return truck

        self.assertEqual(snapshot(1000, '1')['display']['number'], '1')
        for stamp in (1200, 1400, 1600, 1800):
            r = snapshot(stamp, '2' if stamp == 1200 else None)
            self.assertEqual(r['info']['reportedLane'], '2')
            self.assertEqual((r['display']['number'], r['display']['source']), ('1', 'nearest'))
        d = snapshot(2000, '2')['display']
        self.assertEqual((d['number'], d['source']), ('2', 'reported'))
        self.assertLess(abs(d['y']+2.8), .25)  # Start a bounded lateral transition.
        d = snapshot(4100)['display']
        self.assertEqual((d['number'], d['source']), ('2', 'nearest'))

    def test_backward_timestamp_and_duplicate_outlier(self):
        self.sample(1000)
        self.sample(1200, x=21.)
        for _ in range(6):
            r = self.sample(1100, x=14., source='monitor_realMsg')
            self.assertEqual((r['poseStamp'],r['x']), (1200,21.))
            self.assertEqual(self.info['trackingState'], 'stale')
        for _ in range(6):
            self.assertEqual(self.sample(1400, x=48., yaw=179.)['x'], 21.)
            self.assertEqual(self.info['trackingState'], 'pending')
        self.assertEqual(self.sample(1600, x=23.)['x'], 23.)

    def test_reacquire_confirmed_remote_fix_and_drop_missing_id(self):
        self.sample(0)
        for i in (1,2,3):
            self.assertEqual(self.sample(i*200,x=70.+i)['x'],20.)
        self.assertEqual(self.sample(800,x=74.)['x'],74.)
        self.fleet.update([],self.lanes)
        self.assertFalse(self.fleet.tracks)
        self.assertEqual(self.sample(900,x=103.)['x'],103.)

    def test_motion_drives_lane_changes_and_reversing_keeps_bearing(self):
        old = self.sample(0)
        for i in range(1,25):
            r = self.sample(i*200, x=20.+i, y=min(i*.35,6.5), lane='3' if i>7 else '1')
            self.assertLess(abs(r['y']-old['y']),.60)
            self.assertEqual(r['x'],20.+i)
            old = r
        self.assertEqual(r['number'],'3')
        self.assertAlmostEqual(r['y'],6.5)
        for i in range(1,10):
            r = self.sample(4800+i*200, x=44.-i, y=6.5, yaw=180., lane='3')
            self.assertEqual((r['x'],r['yaw']), (44.-i,0.))

    def test_gradual_turn_and_slow_creep(self):
        self.lanes = LaneMap([], lambda p:p)
        self.sample(0, y=0.)
        for n in range(1,21):
            r = self.sample(n*200,x=20+.04*n,y=0.,speed=.2)
        self.assertGreater(r['x'],20.5)
        for n in range(1,21):
            a = math.radians(n*4.5)
            r = self.sample(4000+n*200,x=20.8+13*math.sin(a),y=13*(1-math.cos(a)),yaw=n*4.5,speed=5.)
        self.assertAlmostEqual(r['yaw'],90.)
        self.assertAlmostEqual(r['y'],13.)

    def test_direct_clock_skew_does_not_expire_newly_received_trucks(self):
        s = State(self.lanes)
        raw = dict(machNo='H1', machType='ITK', longitude=121.6457, latitude=31.3348,
                   vehicleHeading='90', curTime=1000, speed='0')
        s.ingest('real_data/receipt/H1',json.dumps(dict(pid=610,ts=1000,business_data=raw)),5.1)
        truck, = s.snapshot(5.35)['devices']
        self.assertEqual(truck['display']['poseStamp'],1000)
        self.assertFalse(s.snapshot(7.1)['devices'])
        s.ingest('real_data/receipt/H1',json.dumps(dict(pid=610,ts=1000,business_data=raw)),9.)
        self.assertFalse(s.snapshot(9.)['devices'])

    def test_filtered_queue_preserves_gap_and_raw_positions(self):
        for tick in range(5):
            rows = [dict(name=name, kind='vehicle',model='ITK',x=x+tick,y=.2,yaw=0.,good=True,
                         timestamp=1000+tick*200,info=dict(positionSource='real_data',vehicleSpeed=5),
                         lane_hint=('A','1')) for name,x in [('H1',25.),('H2',37.)]]
            self.fleet.update(rows,self.lanes)
            render_vehicles(rows, self.fleet)
            self.assertTrue(list(conflicts(rows)))
            self.assertFalse(list(conflicts([dict(r,**r['display']) for r in rows])))

    def test_itk_entering_and_leaving_queue_cannot_reverse_or_move_parked_cab(self):
        def render(t, x, front, direction=0.):
            rows = [dict(name=name, kind='vehicle', model='ITK', x=pos, y=0., yaw=direction,
                         timestamp=t, good=True, info=dict(positionSource='real_data',vehicleSpeed=3.))
                    for name,pos in [('H366',x),('lead',front)] if pos is not None]
            self.fleet.update(rows, self.lanes)
            render_vehicles(rows, self.fleet)
            return rows[0]['display']['x']

        for heading, sign in ((0., 1.), (180., -1.)):
            self.fleet = FleetTracks()
            last = render(0, 60., None, heading)
            for i in range(1,9):
                x = 60.+i*.49*sign
                # A truck appears 11 metres ahead every other packet.
                result = render(200*i, x, x+11.*sign if i%2 else None, heading)
                self.assertGreaterEqual((result-last)*sign, -1e-7)
                self.assertLess((result-last)*sign, .8)
                last = result
            for i in range(9,15):
                self.assertAlmostEqual(render(i*200, x, x+9.*sign if i%2 else None, heading), last)
            self.fleet.update([], self.lanes)
            render_vehicles([], self.fleet)
            self.assertFalse(self.fleet.spacing)

    def test_itk_stopped_leader_keeps_position_and_follower_brakes(self):
        last = None
        for i in range(11):
            cars = [dict(name=name, kind='vehicle', model='ITK', x=x, y=0., yaw=0., good=True,
                         timestamp=200*i,info=dict(positionSource='real_data',vehicleSpeed=2.))
                    for name,x in [('lead',50.),('follow',33.+i*.5)]]
            self.fleet.update(cars, self.lanes)
            render_vehicles(cars, self.fleet)
            a, b = [row['display'] for row in cars]
            self.assertAlmostEqual(a['x'],50.)
            self.assertGreaterEqual(a['x']-b['x'],15.65)
            self.assertFalse(a.get('pin') or b.get('pin'))
            if last is not None:
                self.assertGreaterEqual(b['x'],last-1e-7)
            last = b['x']
