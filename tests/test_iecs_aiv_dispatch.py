"""Check the authenticated IECS command adapter against the actual Waisi survey."""
import builtins
import json
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / folder) for folder in
                ('omniverse/scripts', 'services', 'omniverse/extensions/smartport.agent_panel')]
try:
    from pxr import Usd
except ImportError:
    Usd = None


@unittest.skipUnless(Usd, 'Requires Kit USD')
class DispatchWorkbenchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stage = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/waisi.usda'))

    @classmethod
    def tearDownClass(cls):
        del cls.stage

    def setUp(self):
        from smartport.agent_panel.scene_runtime import SceneRuntime
        from waigaoqiao_iecs_runtime import SurveyHandoff

        self.owner = SceneRuntime(ROOT)
        self.owner.bind(self.stage)
        self.owner.set_view = lambda args: setattr(self.owner, 'follow', args)
        self.run_iecs = SurveyHandoff(self.stage, subscribe=False, db_path=':memory:')
        self.addCleanup(self.check_layers)
        binding = patch.object(builtins, '_iecs_runtime', self.run_iecs, create=True)
        binding.start()
        self.addCleanup(binding.stop)
        self.addCleanup(self.run_iecs.close)

    def check_layers(self):
        self.assertFalse(self.stage.GetRootLayer().dirty)
        self.assertFalse(self.stage.GetSessionLayer().subLayerPaths)

    def send(self, action, **fields):
        from smartport.agent_panel.project_interfaces import dispatch_aiv
        from smartport.agent_panel.web_bridge import iecs_snapshot

        dispatch_aiv(self.owner, dict(action='aiv_' + action, **fields))
        snapshot = iecs_snapshot(self.stage, self.run_iecs)
        return json.loads(json.dumps(snapshot, allow_nan=False)).get('aiv')

    def test_raw_vehicle_assets_are_not_rendered_in_the_port(self):
        from pxr import UsdGeom
        for model in ('AGV', 'Truck'):
            self.assertTrue(self.stage.GetPrimAtPath('/ParkingVehicleAssets/' + model).IsAbstract())
        body = self.stage.GetPrimAtPath('/World/SoutheastParking/AGVFleet/AGV001/Body')
        self.assertFalse(body.IsAbstract())
        self.assertNotEqual(UsdGeom.Imageable(body).ComputeVisibility(), 'invisible')
        cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render'])
        size = cache.ComputeWorldBound(body).ComputeAlignedRange().GetSize()
        self.assertTrue(13 < max(size) < 15, size)

    def test_command_validation_ownership_and_interrupted_start(self):
        from iecs_launch import launch
        from smartport.agent_panel.project_interfaces import _iecs, external_iecs

        for action, fields in (
            ('pause', {}), ('start', {'external': True}), ('enable', {}),
            ('enabled', {'vehicle': 'AIV001', 'enabled': 'false'}),
            ('station', {'station': 'RTG_13', 'enabled': 1}),
            ('speed', {'speed': True}), ('speed', {'speed': 99}),
            ('focus', {'vehicle': '/World/RTG_06'}), ('urgent', {'urgent': True}),
        ):
            with self.assertRaises(ValueError):
                self.send(action, **fields)
        self.assertIsNone(self.run_iecs.batch)
        with patch.object(self.run_iecs, 'external', object()):
            with self.assertRaisesRegex(ValueError, '真实 IECS'):
                self.send('start')
        self.assertFalse(self.send('start')['ready'])
        self.assertIs(self.run_iecs.aiv, self.run_iecs.batch)
        with self.assertRaisesRegex(ValueError, 'AIV'):
            _iecs(self.owner, {'action': 'mixed'}, web=True)
        with self.assertRaisesRegex(ValueError, 'AIV'):
            external_iecs(self.owner, {'action': 'start_edge_jobs'})
        with self.assertRaisesRegex(ValueError, 'AIV'):
            launch(stage=self.stage, restart=True, edge_jobs=True)
        with self.assertRaisesRegex(ValueError, '准备'):
            self.send('enqueue', crane='STS_01', area='17')
        self.assertIsNone(self.send('reset'))
        self.assertIsNone(self.run_iecs.batch)
        self.run_iecs.process(dict(action='speed', value=5))
        self.assertEqual(self.run_iecs.speed, 5)

    def test_interactive_dispatch_and_cleanup(self):
        runtime = self.run_iecs
        self.send('start')
        self.send('pause')
        deadline = time.monotonic() + 45.
        while time.monotonic() < deadline:
            runtime.advance(.1)
            state = runtime.cached['aiv']
            if state['ready'] or state['error']:
                break
            time.sleep(.005)
        self.assertTrue(state['ready'], state)
        self.assertEqual(state['time'], 0.)
        self.assertEqual(len(state['tickets']), 6)
        self.assertEqual(len(state['vehicles']), 4)
        self.assertEqual(self.send('enabled', vehicle='AIV004', enabled=False)['vehicles'][-1]['enabled'], False)
        self.send('cancel', box_id='WQ-40-01')
        self.send('enqueue', crane='STS_01', area='17')
        self.send('urgent', box_id='WQ-40-07', urgent=True)
        self.send('enqueue', crane='STS_02', area='13')
        self.send('enqueue', crane='STS_01', area='17')
        self.assertEqual(self.send('speed', speed=20)['slots'], {'17': 0, '15': 0, '13': 0})
        self.assertEqual(self.send('station', station='STS_02', enabled=False)['disabled_stations'], ['STS_02'])
        self.send('resume')
        runtime.advance(.1)
        self.assertTrue(self.owner.follow['follow'])
        current = self.send('focus', vehicle='AIV001')
        self.assertTrue(self.owner.follow['device_path'].endswith('/AIV001'))
        for view in ('quay', 'yard'):
            self.send('view', view=view)
            self.assertEqual(len(self.owner.follow['_focus_point']), 3)
            self.assertFalse(self.owner.follow['follow'])
        self.send('focus', vehicle='AIV001')
        first = next(ticket for ticket in current['tickets'] if ticket['state'] == '执行中')
        self.assertEqual(first['box_id'], 'WQ-40-07')
        self.assertNotEqual(first['vehicle'], 'AIV004')
        self.send('station', station='STS_02', enabled=True)
        self.send('enabled', vehicle='AIV004', enabled=True)
        for _ in range(1600):
            runtime.advance(.1)
            state = runtime.cached['aiv']
            if state['done'] or state['error']:
                break
        self.assertTrue(state['done'], state)
        self.assertTrue(all(j['phase'] == 5 for j in state['vehicles']))
        self.assertEqual(sum(t['state'] == '已完成' for t in state['tickets']), 8)
        self.assertEqual(len(runtime.inventory_preview()['containers']), 8)
        self.assertIsNone(self.send('reset'))
        self.assertIsNone(self.owner.follow)
        self.assertIsNone(runtime.batch)
