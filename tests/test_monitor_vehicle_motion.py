from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'omniverse/scripts'))
from port_mqtt_vehicle_motion import VehicleMotion


class VehicleTests(unittest.TestCase):
    def setUp(self):
        self.motion = VehicleMotion()
        self.key = 'vehicle', 'H1'
        self.prev = {}

    def step(self, now):
        for key, row, x, y, yaw in self.motion.step(now):
            self.assertEqual(self.key, key)
            self.assertIs(row, self.row)
            row.update(x=x, y=y, yaw=yaw)
            self.prev.update(row)
        return self.prev.get('x')

    def push(self, now, x, yaw=0., model='ITK', source='real_data', **fields):
        self.step(now)
        self.row = dict(x=x, y=0., yaw=yaw, model=model,
                        info={'positionSource': source}, timestamp=int(1000*now))
        self.row.update(fields)
        self.motion.push(self.key, self.row, self.prev, now)
        self.prev.update(self.row)
        return self.row['x']

    def monitor(self, now, x, stamp, speed=5., **fields):
        return self.push(now, x, poseStamp=stamp, timestamp=stamp,
                         info=dict(positionSource='monitor_realMsg', vehicleSpeed=speed), **fields)

    def test_monitor_truck_uses_arrival_gap_without_extrapolating(self):
        for i in range(9):
            self.monitor(i*.2, 0., 1000)
        self.monitor(1.7, 7., 2000)
        positions = [self.monitor(1.7+i*.2, 7., 2000) for i in range(1, 11)]
        self.assertTrue(all(a < b for a, b in zip(positions, positions[1:])))
        self.assertEqual(self.step(6.), 7.)
        self.assertFalse(self.motion)

    def test_sparse_monitor_truck_buffer_is_bounded(self):
        for i in range(20):
            self.monitor(i*.2, 0., 1000)
        self.monitor(4., 12., 5000, model='ITK')
        self.assertLess(self.step(7.), 12.)
        self.assertEqual(self.step(7.21), 12.)

    def test_monitor_stop_releases_buffer_on_fresh_confirmation(self):
        for i in range(10):
            self.monitor(i*.2, 0., 1000)
        self.monitor(2., 5., 2000)
        self.monitor(2.2, 5., 2200, speed=0.)
        self.assertEqual(self.step(2.63), 5.)

    def test_monitor_buffer_excludes_aiv_turns_and_work_lanes(self):
        for model, fields in [('AIV', {}), ('ITK', dict(yaw=20.)), ('OTK', dict(work_lane=True))]:
            with self.subTest(model=model, fields=fields):
                self.motion.pop(self.key)
                for i in range(10):
                    self.monitor(i*.2, 0., 1000, model=model)
                self.monitor(2., 6., 2000, model=model, **fields)
                self.assertEqual(self.step(3.1), 6.)

    def test_outer_truck_repeated_observations_do_not_restart(self):
        self.push(0., 0., model='OTK')
        self.push(.2, 7., model='OTK')
        poses = [self.push(t, 7., model='OTK', timestamp=200) for t in (.4,.6,.8,1.,1.2)]
        for x, y in zip(poses, poses[1:]):
            self.assertAlmostEqual(y-x, 7*.2/1.05)
        self.assertEqual(self.step(1.3), 7.)
        self.assertFalse(self.motion)

    def test_outer_truck_reverse_does_not_inherit_preceding_dwell(self):
        self.monitor(0., 0., 1000, model='OTK')
        self.monitor(.4, 2., 1400, model='OTK')
        self.assertEqual(self.step(1.5), 2.)
        self.assertEqual(self.monitor(1.9, 0., 2900, model='OTK'), 2.)
        poses = [self.step(1.9+i*.05) for i in range(1, 33)]
        self.assertEqual(poses, sorted(poses, reverse=True))
        self.assertTrue(0. < poses[9] < 2.)
        self.assertEqual(poses[-1], 0.)
        self.assertFalse(self.motion)

    def test_irregular_feeds_and_yaw_wrap(self):
        self.push(0., 0., yaw=359.)
        self.push(.2, 1., yaw=1.)
        self.assertAlmostEqual(self.step(.41), .5)
        self.assertAlmostEqual(self.row['yaw'], 0.)
        self.assertAlmostEqual(self.push(.41, 1., yaw=1.), .5)
        self.assertGreater(self.step(.59), .5)
        self.push(.6, 3., yaw=1.)
        for t, x in ((.85, 4.), (1.05, 5.), (1.25, 4.5), (1.5, 3.), (1.7, 3.4)):
            start = self.push(t, x)
            poses = [self.step(t + i*.01) for i in range(20)]
            self.assertEqual(poses, sorted(poses, reverse=x<start))
            self.assertTrue(all(min(start,x)<=p<=max(start,x) for p in poses))
        self.assertEqual(self.step(3.), 3.4)
        self.assertFalse(self.motion)

    def test_filter_isolated_stale_data_and_corner_reset(self):
        self.push(1., 0.)
        self.push(1.2, 1.)
        self.assertGreater(self.push(1.4, -5., timestamp=800), 0.)
        self.assertEqual(self.step(1.7), 1.)
        self.assertEqual(self.push(1.8, 30., yaw=180.), 1.)
        self.assertEqual(self.push(2., 31., yaw=180.), 31.)
        self.assertFalse(self.motion)

    def test_conflict_model_change_and_reacquisition(self):
        self.push(1., 0.)
        self.push(1.2, 1.)
        self.assertEqual(self.push(1.4, 2., pin=True), 2.)
        self.assertFalse(self.motion)
        self.assertEqual(self.push(1.6, 3.), 3.)
        self.assertEqual(self.push(1.8, 4., model='AIV'), 4.)
        self.motion.pop(self.key, None)
        self.assertEqual(self.push(2., 20., model='AIV'), 20.)
        self.assertFalse(self.motion)

    def test_replayed_old_or_duplicate_fixes_never_confirm_a_jump(self):
        self.push(1., 4.)
        for t in (1.2,1.4,1.6):
            self.assertEqual(self.push(t, -1., timestamp=900), 4.)
        for t in (1.8,2.,2.2):
            self.assertEqual(self.push(t, 20., timestamp=1800), 4.)
        self.assertEqual(self.push(2.4, 21., timestamp=2400), 21.)

    def test_confirmed_short_outage_is_interpolated(self):
        self.push(1., 0., poseStamp=1000)
        self.assertEqual(self.push(1.2, 12., poseStamp=2200), 0.)
        self.assertGreater(self.step(1.45),0.)
        self.assertLess(self.step(1.65),12.)
        self.assertEqual(self.step(2.),12.)

    def test_filtered_interval_uses_source_time_not_receipt_or_repeated_frames(self):
        self.push(10., 0., poseStamp=1000)
        self.push(10.2, 3., poseStamp=1600)
        self.assertAlmostEqual(self.step(10.54), 1.5)
        self.push(10.55, 3., poseStamp=1600)
        self.assertLess(self.step(10.8), 3.)
        self.assertEqual(self.step(10.9), 3.)
        # A different source must start with its own interpolation window.
        self.push(11., 4., poseStamp=2700, source='monitor_realMsg')
        self.assertAlmostEqual(self.step(11.525), 3.5)

    def test_long_hold_does_not_make_the_next_move_last_as_long_as_the_gap(self):
        self.push(1., 0., poseStamp=1000)
        for i in range(1,10):
            self.push(1.+.4*i, 0., poseStamp=1000)
        self.push(5., 2., poseStamp=5000)
        self.assertEqual(self.step(5.43), 2.)

    def drive(self, gaps):
        """Replay 4 m/s at 25 FPS, refreshing the last snapshot every 5 frames."""
        frame = fix = 0
        x = self.push(0., 0., poseStamp=10000)
        lag, paused = [], 0
        for i, frames in enumerate(gaps):
            for j in range(1,frames+1):
                frame += 1
                now = frame*.04
                if j == frames:
                    fix = frame
                target = fix*.04*4.
                if j == frames or j%5 == 0:
                    p = self.push(now, target, poseStamp=10000+40*fix)
                else:
                    p = self.step(now)
                self.assertLessEqual(x, p)
                self.assertLessEqual(p, target)
                if i >= 2:  # Skip initial acquisition.
                    lag.append(now-p/4.)
                    paused += p-x < .03*.04
                x = p
        return paused/len(lag), sum(lag)/len(lag)

    def test_irregular_direct_feed_limits_stalls_and_display_delay(self):
        # Typical 200–600 ms updates with occasional 1.32–1.48 s gaps.
        cycle = [5,10,15,5,10,5,35,10,10,10,5,5,33,15,10,5,10,5,37,5]
        paused, delay = self.drive(cycle*6)
        self.assertLess(paused, .12)
        self.assertLess(delay, 1.1)

    def test_sparse_regular_direct_feed_stays_in_motion(self):
        paused, delay = self.drive([25]*22)
        self.assertEqual(paused, 0.)
        self.assertLess(delay, 1.10)

    def test_sparse_direct_feed_without_intermediate_snapshots(self):
        self.push(0., 0., poseStamp=0)
        self.assertEqual(self.push(1.4, 5.6, poseStamp=1400), 0.)
        self.assertTrue(0. < self.push(2.2, -4., poseStamp=1000) < 5.6)
        self.assertEqual(self.step(2.91), 5.6)
        self.assertFalse(self.motion)

    def test_normal_direct_feed_has_no_extra_buffer(self):
        paused, delay = self.drive([5]*45)
        self.assertEqual(paused, 0.)
        self.assertLessEqual(delay, .42)

    def test_buffer_decays_when_updates_become_regular_again(self):
        gaps = [5,5,37]+[5]*45
        self.drive(gaps)
        self.assertAlmostEqual(self.row['x'], 4.*(sum(gaps)*.04-.42), delta=.08)

    def test_distinct_arrivals_not_clock_offset_or_repeated_frames_measure_jitter(self):
        # Source timestamps stay 200 ms apart across a local delivery gap.
        self.push(100., 0., poseStamp=1000)
        for i in range(1,7):
            self.push(100.+.2*i, 0., poseStamp=1000)
        self.push(101.4, 1., poseStamp=1200)
        self.push(101.6, -2., poseStamp=1100)
        self.push(102., 1., poseStamp=1200)
        self.assertTrue(0. < self.step(102.6) < 1.)
        self.assertEqual(self.step(102.91), 1.)

    def test_confirmed_stop_releases_buffer_even_at_same_target(self):
        self.drive([5,5,35])
        stop = dict(positionSource='real_data', vehicleSpeed=0.)
        for frame in (50,55):
            stamp = 10000+50*40
            self.push(frame*.04, 7.2, timestamp=stamp, poseStamp=stamp, info=stop)
        self.assertEqual(self.step(2.43), 7.2)

    def test_turn_does_not_inherit_straight_line_buffer(self):
        self.drive([5,5,35])
        self.push(2., 8., yaw=20., poseStamp=12000)
        self.assertEqual(self.step(2.76), 8.)
        self.assertEqual(self.row['yaw'], 20.)
