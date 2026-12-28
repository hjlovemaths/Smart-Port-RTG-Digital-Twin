"""Read-only calibration and freshness checks, without USD or a broker."""
import unittest

from omniverse.scripts.port_mqtt_motion import GantryRun, feedback


class MotionTests(unittest.TestCase):
    @staticmethod
    def row(model, **values):
        return dict(model=model, site='Yard_4C' if model == 'RTG' else 'quay',
                    plc=dict(received=1000, values=values, invalid=[]))

    def test_rtg_centimetres_and_feedback_codes(self):
        row = self.row('RTG', ADDR_MTROLLEYPOS=1505, ADDR_MHOISTPOS=1503,
                       ADDR_MH_SPR_LOCK_SEA=2, ADDR_MH_SPR_LANDED_SEA=1)
        motion = feedback(row, 1.05)
        self.assertEqual((motion['state'], motion['trolley_m'], motion['hoist_m']),
                         ('ready', 15.05, 15.03))
        self.assertIs(motion['locked'], True)
        self.assertIs(motion['landed'], True)
        self.assertEqual(feedback(dict(row, pin=True), 2)['state'], 'unregistered')
        self.assertIsNone(feedback(row, 4.0))
        self.assertIsNone(feedback(row, .99))

    def test_qc_seaward_reference_and_independent_locks(self):
        row = self.row('QC', SOP_MTROLLEYPOS=39.13, SOP_MTROLLEYPOSMm=39130, SOP_MHOISTPOS=6030,
                       SOP_MHSPREADERLOCKSEA=1, SOP_MHSPREADERLOCKLAND=2, SOP_MHSPREADERLANDEDSEA=0)
        motion = feedback(row, 1)
        self.assertEqual((motion['encoder_m'], motion['trolley_m'], motion['hoist_m']),
                         (39.13, 7.43, 6.03))
        self.assertIs(motion['locked'], True)
        self.assertIs(motion['land_locked'], False)
        self.assertIs(motion['landed'], False)
        row['plc']['values']['SOP_MTROLLEYPOSMm'] = 40000
        self.assertEqual(feedback(row, 1)['state'], 'disagree')
        del row['plc']['values']['SOP_MTROLLEYPOS']
        self.assertEqual(feedback(row, 1)['trolley_m'], 8.3)

    def test_incomplete_or_bad_feedback_does_not_drive_an_axis(self):
        self.assertIsNone(feedback(self.row('ECH', ADDR_MTROLLEYPOS=10), 1))
        for a,b in [(0,0), (None,12), (1,False), (float('nan'),0), (10,float('inf'))]:
            row = self.row('RTG', ADDR_MTROLLEYPOS=a, ADDR_MHOISTPOS=b)
            self.assertEqual(feedback(row, 1)['state'], 'invalid')
        row = self.row('RTG', ADDR_MTROLLEYPOS=0, ADDR_MHOISTPOS=165, ADDR_MH_SPR_LOCK_SEA=0)
        self.assertIsNone(feedback(row, 1)['locked'])
        self.assertEqual(feedback(row, 1)['state'], 'ready')
        row['plc']['invalid'].append('ADDR_MHOISTPOS')
        self.assertEqual(feedback(row, 1)['state'], 'invalid')

    def test_travel_uses_one_deadline_and_never_predicts_another_fix(self):
        row = dict(self.row('RTG', ADDR_MTROLLEYPOS=40, ADDR_MHOISTPOS=1400,
                            ADDR_MH_SPR_LOCK_SEA=1, ADDR_MH_SPR_LANDED_SEA=2),
                   x=1.2, y=.9, yaw=37., info={'mgRunning': '1'})
        old = dict(row, x=0., y=0.)
        run = GantryRun.plan(old, row, 1.)
        self.assertEqual(run.sample(.9), (0., 0.))
        self.assertAlmostEqual(run.duration, .6)
        x, y = run.sample(1.3)
        self.assertAlmostEqual(x, .6)
        self.assertAlmostEqual(y, .45)
        self.assertIs(GantryRun.plan(dict(old, x=x, y=y), row, 1.3, run), run)
        self.assertEqual(run.sample(2.), (1.2, .9))
        for changed in (dict(site='Yard_1C'), dict(pin=True), dict(x=10.),
                        dict(info={'mgRunning': 0}), dict(alignedBay=18), dict(dockingBay=18),
                        dict(info={'mgRunning': '1', 'trackingState':'stale'})):
            self.assertIsNone(GantryRun.plan(old, dict(row, **changed), 1.))
        self.assertIsNone(GantryRun.plan(old, row, 4.))
        self.assertIsNone(GantryRun.plan(dict(old, motion={'load':'yard'}), row, 1.))
        for flag in ('ADDR_MH_SPR_LOCK_SEA', 'ADDR_MH_SPR_LANDED_SEA'):
            changed = dict(row['plc']['values'])
            changed[flag] = 3 - changed[flag]
            self.assertIsNone(GantryRun.plan(old, dict(row, plc=dict(row['plc'], values=changed)), 1.))
