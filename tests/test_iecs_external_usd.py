"""Exercise the documented HTTP handshakes against the actual port scene."""

import json
import re
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'services'), str(ROOT/'omniverse/scripts'),
                str(ROOT/'omniverse/extensions/smartport.agent_panel')]


class ExternalUnloadTests(unittest.TestCase):
    def test_complete_exchange(self):
        self.run_unload(allow=True)

    def test_landing_refusal_holds_the_box(self):
        self.run_unload(allow=False)

    def test_aiv01_dispatches_between_sts01_and_rtg05(self):
        self.run_unload(allow=True, aiv=True)

    def test_aiv01_dispatches_through_three_device_services(self):
        self.run_unload(allow=True, aiv=True, separate_devices=True)

    def test_waigaoqiao_40ft_dispatches_and_parks(self):
        self.run_survey_unload(allow=True, crane='STS08')

    def test_waigaoqiao_landing_denial_holds_the_box(self):
        self.run_survey_unload(allow=False, crane='STS01')

    def run_survey_unload(self, *, allow, crane):
        try:
            from pxr import Usd
        except ImportError:
            self.skipTest('Requires USD runtime')
        from iecs_external_http import ExternalConfig
        from iecs_launch import launch
        from iecs_test_peer import TestPeer, unload
        from port_shadow import PortShadowStore
        from waigaoqiao_iecs_vehicles import world_floor

        stage = Usd.Stage.Open(str(ROOT/'outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda'))
        layers = list(stage.GetSessionLayer().subLayerPaths)
        root = stage.GetRootLayer().ExportToString()
        peer = TestPeer(0, allow_landing=allow)
        self.addCleanup(peer.close)
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        shadow = PortShadowStore(temp.name, mode='digital_twin')
        config = ExternalConfig(port=0, callback=f'http://127.0.0.1:{peer.port}', qc=crane,
                                rtg='RTG06', token='test-loopback')
        runtime = launch(stage=stage, port=None, with_ui=False, subscribe=False, restart=True, db_path=':memory:',
                         external_config=config, shadow_store=shadow)
        self.addCleanup(runtime.close)
        runtime.process({'action': 'speed', 'value': 20})
        self.assertEqual(runtime.cached['mode'], 'external')
        with self.assertRaisesRegex(ValueError, '真实 IECS'):
            runtime.process({'action': 'mixed'})
        external = runtime.external
        vehicle_id = external.vehicle_id
        home = runtime.batch.homes[vehicle_id]
        with ThreadPoolExecutor(max_workers=1) as pool:
            job = pool.submit(unload, peer, external.snapshot()['listen'], config.token, 50,
                              log=lambda _: None, verify_duplicate=True)
            deadline = time.monotonic() + 52
            while time.monotonic() < deadline and (not job.done() or not allow and not external.fault):
                runtime.advance(.1)
                time.sleep(.002)
            finished = job.result(timeout=1)
        order = external.order
        cargo = runtime.batch.cargo[order['container']]
        self.assertEqual(order['size_ft'], 40)
        if allow:
            self.assertEqual(finished['status'], 'completed')
            self.assertEqual(cargo['station'], 'RTG_06')
            self.assertEqual(cargo['location'], order['target']['id'])
            self.assertLess(sum((a-b)**2 for a,b in zip(world_floor(cargo['prim']), order['target']['point'])), .0004)
            self.assertEqual(runtime.batch.poses[vehicle_id], home)
            self.assertFalse(runtime.batch.leases)
            self.assertFalse(external.fault)
            self.assertGreaterEqual(shadow.snapshot()['revision'], 12)
        else:
            self.assertIn('未准许', external.fault)
            self.assertEqual(order['step'], 1)
            actor = runtime.batch.actors[runtime.batch.crane]
            self.assertIsNotNone(actor.attached)
            self.assertEqual(actor.cargo, cargo['prim'])
            self.assertIsNone(runtime.batch.fleet.cargo(vehicle_id))
            self.assertGreaterEqual(shadow.snapshot()['revision'], 5)
        self.assertEqual(shadow.snapshot()['container_count'], 0)
        self.assertEqual(runtime.external.transport.traffic.read(direction='received', telemetry=True)[0]['direction'], 'received')
        runtime.close()
        self.assertEqual(stage.GetRootLayer().ExportToString(), root)
        self.assertEqual(list(stage.GetSessionLayer().subLayerPaths), layers)

    def run_unload(self, allow, aiv=False, separate_devices=False):
        try:
            from pxr import Usd, UsdGeom
        except ImportError:
            self.skipTest('Requires USD runtime')
        from iecs_external_http import ExternalConfig
        from iecs_core import quay_crossings, route
        from iecs_quay_clearance import quay_route_obstacle
        from iecs_runtime import Runtime
        from iecs_test_peer import TestPeer, unload
        from smartport.agent_panel.project_interfaces import external_iecs

        stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/smart_port.usda'))
        layers = list(stage.GetSessionLayer().subLayerPaths)
        device_ports = {} if separate_devices else None
        peer = TestPeer(0, allow_landing=allow, device_ports=device_ports)
        self.addCleanup(peer.close)
        devices = dict(qc='STS01', rtg='RTG05', vehicle='AIV01', vehicle_type='AIV') if aiv else {}
        config = ExternalConfig(port=0,callback=f'http://127.0.0.1:{peer.port}',
                                token='unit-test-token', **devices)
        runtime = Runtime(stage,port=None,with_ui=False,subscribe=False,db_path=':memory:',
                          external_config=config)
        self.addCleanup(runtime.close)
        if separate_devices:
            from iecs_device_service import DEVICE_TYPES, DeviceService, forward_request

            device_logs = {name: [] for name in DEVICE_TYPES}
            for name, logs in device_logs.items():
                device = DeviceService(name, port=0, twin_port=runtime.external.transport.port,
                                       iecs_port=peer.port, log=logs.append)
                self.addCleanup(device.close)
                device_ports[name] = device.port
            self.assertEqual(len({*device_ports.values(), peer.port, runtime.external.transport.port}), 5)
            status, _, _ = forward_request(
                peer.device_opener, f'http://127.0.0.1:{device_ports["RTG05"]}/process',
                b'{"pid":114,"machType":"QC","machNo":"STS01"}',
                {'Content-Type': 'application/json', 'X-IECS-Token': config.token}, timeout=1,
            )
            self.assertEqual(status, 400)
            self.assertEqual(runtime.external.transport.traffic.read(), [])

        def set_speed(speed):
            with patch('smartport.agent_panel.project_interfaces.iecs_runtime',return_value=runtime):
                external_iecs(SimpleNamespace(stage=stage),{'action':'speed','speed':speed})

        with self.assertRaisesRegex(ValueError,'数字场景速度'):
            set_speed(30)
        set_speed(20)
        self.assertEqual(runtime.cached['speed'],20)
        self.assertEqual(runtime.engine.events[-1]['kind'],'speed')
        with self.assertRaisesRegex(ValueError,'真实 IECS'):
            runtime.process({'action':'submit','flow':'unload'})
        checked_trailer = set()
        carried_y = set()
        checked_approach = False
        with ThreadPoolExecutor(max_workers=1) as pool:
            job = pool.submit(unload,peer,runtime.external.snapshot()['listen'],config.token,22,
                              log=lambda _: None, pilot=aiv, verify_duplicate=True)
            deadline = time.monotonic()+26
            while time.monotonic()<deadline and (not job.done() or not allow and not runtime.external.fault):
                runtime.advance(.1)
                order = runtime.external.order
                if order:
                    truck = runtime.engine.vehicles['ITT-001']
                    cargo = runtime.engine.containers[order['container']]
                    if order['step']==0 and order['path'] and not checked_approach:
                        source = order['source']
                        # The preferred clear approach depends on the current
                        # quay crane footprint and relocated parking area.
                        candidates = [
                            route(truck['home'], source['stop'], target=source,
                                  quay_cross=crossing, parking_shift=runtime.engine.parking_shift)
                            for crossing in quay_crossings(truck['home'], source['stop'], None, source)
                        ]
                        first_clear = next((path for path in candidates
                                            if not quay_route_obstacle(stage, path)), None)
                        self.assertIsNotNone(first_clear)
                        self.assertEqual(order['path'], first_clear)
                        self.assertIsNone(quay_route_obstacle(stage,order['path']))
                        checked_approach = True
                    if cargo['owner']=='ITT-001':
                        checkpoint = ('quay' if cargo['position'][0]<-200 else
                                      'turn' if abs(abs(truck['heading'])-90)>30 else 'yard')
                        if checkpoint not in checked_trailer:
                            self.assert_front_slot(stage,runtime,truck,cargo)
                            checked_trailer.add(checkpoint)
                        if checkpoint=='turn' and runtime.engine.speed==20:
                            set_speed(10)
                            self.assertEqual(runtime.cached['speed'],10)
                    yard_rig = runtime.yard_drops.get(order['id'])
                    if yard_rig and yard_rig.attached:
                        carried_y.add(yard_rig.contact()[1])
                time.sleep(.003)
            finished = job.result(timeout=1)

        traffic = runtime.external.transport.traffic
        inbound = traffic.read(direction='received')
        self.assertTrue(all(entry['direction']=='received' and 'request' not in entry for entry in inbound))
        dispatches = [traffic.read(entry['id']) for entry in inbound if entry['pid']==114]
        self.assertEqual(len(dispatches),2)
        self.assertEqual(json.loads(dispatches[0]['request'])['taskList'][0]['soaCntrnoHb'],'TWIN000001')
        self.assertTrue(json.loads(dispatches[0]['response'])['success'])
        self.assertTrue(any(json.loads(entry['response'])['duplicate'] for entry in dispatches))
        outbound = traffic.read(direction='sent')
        permission = traffic.read(next(entry['id'] for entry in outbound if entry['pid']==173))
        self.assertEqual(permission['path'],'/landBoxApply')
        self.assertEqual(permission['status'],200)
        self.assertEqual(json.loads(permission['request'])['cntrNo'],'TWIN000001')
        self.assertEqual(json.loads(permission['response'])['cntrReleaseFlag'],'1' if allow else '0')
        self.assertFalse(any(entry['pid'] in (129,215) for entry in outbound))
        self.assertTrue(any(entry['pid'] in (129,215) for entry in traffic.read(telemetry=True)))

        self.assertEqual(len(runtime.engine.orders),1)
        self.assertTrue(checked_approach)
        order = next(iter(runtime.engine.orders.values()))
        cargo = runtime.engine.containers['TWIN000001']
        rig = runtime.pickups[order['id']]
        if allow:
            self.assertEqual(order['status'],'completed')
            self.assertEqual(cargo['location'],order['target']['id'])
            self.assertEqual(order['vehicle'],'ITT-001')
            self.assertEqual(runtime.engine.vehicles['ITT-001']['status'],'idle')
            original = stage.GetPrimAtPath(rig.box_path)
            visual = stage.GetPrimAtPath(cargo['visual_prim'])
            self.assertEqual(UsdGeom.Imageable(original).ComputeVisibility(),'invisible')
            self.assertNotEqual(UsdGeom.Imageable(visual).ComputeVisibility(),'invisible')
            center = UsdGeom.BBoxCache(Usd.TimeCode.Default(),['default','render']).ComputeWorldBound(
                visual).ComputeAlignedRange().GetMidpoint()
            for actual,expected in zip(center,order['target']['point']):
                self.assertAlmostEqual(actual,expected,places=2)
            self.assertTrue(runtime.yard_drops[order['id']].finished)
            self.assertEqual(checked_trailer,{'quay','turn','yard'})
            self.assertAlmostEqual(rig.place[1],rig.source[1],places=4)
            self.assertAlmostEqual(runtime.yard_drops[order['id']].pick[1],order['target']['point'][1],places=4)
            self.assertTrue(carried_y)
            for y in carried_y:
                self.assertAlmostEqual(y,order['target']['point'][1],places=4)
            packets = [m['pid'] for m in peer.messages]
            self.assertEqual(packets.count(115),1)
            self.assertEqual(packets.count(225),1)
            self.assertLess(packets.index(173),packets.index(212))
            self.assertLess(packets.index(234),packets.index(213))
            if aiv:
                self.assert_aiv_exchange(stage, runtime, peer.messages, finished, traffic)
            if separate_devices:
                self.assert_independent_device_exchange(device_logs, traffic)
        else:
            self.assertIn('未准许',runtime.external.fault)
            self.assertTrue(runtime.engine.paused)
            self.assertEqual(cargo['location'],'SPREADER/STS_01')
            self.assertTrue(rig.attached)
            self.assertEqual(order['step'],1)
            self.assertNotIn(225,[m['pid'] for m in peer.messages])
        runtime.close()
        self.assertEqual(list(stage.GetSessionLayer().subLayerPaths),layers)

    def assert_aiv_exchange(self, stage, runtime, messages, finished, traffic):
        self.assertEqual((finished['qc'], finished['rtg'], finished['vehicle']),
                         ('STS01', 'RTG05', 'AIV01'))
        self.assertEqual(finished['vehicle_type'], 'AIV')
        self.assertTrue(finished['aiv_completion_confirmed'])
        truck = stage.GetPrimAtPath(runtime.vehicle_path('ITT-001'))
        self.assertEqual(truck.GetAttribute('vehicle:aivId').Get(), 'AIV 1')
        vehicle = runtime.engine.vehicles['ITT-001']
        self.assertEqual(vehicle['position'], vehicle['home'])

        machine_for_type = {'QC': 'STS01', 'RTG': 'RTG05', 'AIV': 'AIV01'}
        for message in messages:
            self.assertEqual(message['machNo'], machine_for_type[message['machType']], message)
        business = [message for message in messages
                    if message['machType'] == 'AIV' and message['pid'] not in (411, 418)]
        self.assertEqual([message['pid'] for message in business],
                         [413, 425, 428, 425, 425, 428, 425, 417])
        self.assertEqual(len({message['taskId'] for message in business}), 1)
        self.assertEqual([(int(message['cmdIdx']), int(message['cmdStatus']))
                          for message in business if message['pid'] == 425],
                         [(1, 1), (2, 3), (1, 1), (2, 3)])
        self.assertEqual(str(business[-1]['taskStatus']), '8')
        self.assertTrue(any(message['pid'] == 411 for message in messages))
        self.assertTrue(any(message['pid'] == 418 for message in messages))
        receipt_payloads = [json.loads(traffic.read(entry['id'])['request'])
                            for entry in traffic.read(direction='received') if entry['pid'] == 414]
        self.assertCountEqual([int(payload['receiptType']) for payload in receipt_payloads], [0, 1])

    def assert_independent_device_exchange(self, logs, traffic):
        expected = {
            'STS01': ('QC', {114, 120, 123}, {115, 117, 173}),
            'RTG05': ('RTG', {211, 219, 220, 226}, {212, 213, 214, 225}),
            'AIV01': ('AIV', {412, 414, 419, 427}, {413, 417, 425, 428}),
        }
        aggregate_received = traffic.read(direction='received')
        aggregate_sent = traffic.read(direction='sent')
        packet_line = re.compile(r'(?P<event>收到 .*?|发送 .*?)\s+PID \d+\s+/\S+\s+(?P<body>\{.*\})$')
        for name, (kind, inbound, outbound) in expected.items():
            device_received, device_sent = set(), set()
            for line in logs[name]:
                match = packet_line.search(line)
                if not match:
                    continue
                event, packet = match['event'], json.loads(match['body'])
                self.assertEqual((packet['machType'], packet['machNo']), (kind, name))
                if event == f'收到 IECS → {name}':
                    device_received.add(packet['pid'])
                else:
                    self.assertEqual(event, f'发送 {name} → IECS')
                    device_sent.add(packet['pid'])

            self.assertLessEqual(inbound, device_received, name)
            self.assertLessEqual(outbound, device_sent, name)
            self.assertLessEqual(inbound, {msg['pid'] for msg in aggregate_received if msg['machine'] == name})
            self.assertLessEqual(outbound, {msg['pid'] for msg in aggregate_sent if msg['machine'] == name})

    def assert_front_slot(self,stage,runtime,vehicle,cargo):
        from pxr import Gf, Usd, UsdGeom
        cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(),['default','render'])
        truck = stage.GetPrimAtPath(runtime.vehicle_path(vehicle['id']))
        deck = Gf.Range3d()
        for part in Usd.PrimRange(truck,Usd.TraverseInstanceProxies()):
            if part.IsA(UsdGeom.Boundable) and 'trailer_side_rail' in part.GetName():
                deck.UnionWith(cache.ComputeRelativeBound(part,truck).ComputeAlignedRange())
        visual = stage.GetPrimAtPath(cargo['visual_prim'])
        box_center = cache.ComputeWorldBound(visual).ComputeAlignedRange().GetMidpoint()
        world_to_truck = UsdGeom.XformCache().GetLocalToWorldTransform(truck).GetInverse()
        local = world_to_truck.Transform(box_center)
        # The asset's cab is toward -Y. Check the front edge and support height
        # in truck coordinates, independent of the world-space travel heading.
        length_scale = UsdGeom.XformCache().GetLocalToWorldTransform(truck).TransformDir(Gf.Vec3d(0,1,0)).GetLength()
        front_gap = (local[1]-deck.GetMin()[1])*length_scale-cargo['visual_size'][1]/2
        self.assertAlmostEqual(front_gap,.08,places=3)
        self.assertAlmostEqual(local[2]-cargo['visual_size'][2]/2,deck.GetMax()[2],places=3)


if __name__ == '__main__':
    unittest.main()
