import json
import unittest
from unittest.mock import Mock, patch

from services.port_mqtt_readonly import State, TOPICS, client_for, position
from services.port_mqtt_lanes import LaneMap, conflicts, render_vehicles


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.state = State()
        self.vehicle = dict(vehicleNo='A', longitude=121.6457, latitude=31.3348,
                            heading=90, aivCommstatus='1')

    def batch(self, shard, ts, rows, now=1):
        self.state.ingest('monitor_realMsg/vehicle/'+shard,
                          json.dumps(dict(ts=ts, business_data=json.dumps(rows))), now)

    def test_shards_and_expiry(self):
        self.batch('1', 10, [self.vehicle])
        self.batch('2', 11, [dict(self.vehicle, vehicleNo='B')], 3)
        self.batch('1', 9, [], 4)
        self.assertEqual(len(self.state.snapshot(5)['devices']), 2)
        self.assertEqual([r['name'] for r in self.state.snapshot(10)['devices']], ['B'])
        self.assertFalse(self.state.snapshot(12)['devices'])

    def test_coordinate_and_invalid_data(self):
        self.batch('0', 1, [self.vehicle, None, dict(self.vehicle, longitude=0)])
        row, = self.state.snapshot(1)['devices']
        self.assertEqual((row['x'], row['y'], row['yaw']), (0, 0, 0))
        self.assertEqual(self.state.rejected, 2)
        self.assertFalse(position('rtg', dict(machNo='H1', rtgLocationNormal=False,
                                             rtgCenterCoordinate='121.6457,31.3348'))['good'])

    def test_newest_shard_wins(self):
        self.batch('1', 10, [self.vehicle])
        self.batch('2', 12, [dict(self.vehicle, heading=0)])
        row, = self.state.snapshot(2)['devices']
        self.assertEqual(row['yaw'], 90)

    def test_monitor_lane_and_sample_time_survive_a_newer_direct_pose(self):
        self.state = State(LaneMap([], lambda point: point))
        self.state.roads = {'R7':('纬一路',True)}
        monitor = dict(self.vehicle, vehicleType='ITK', vehicleRoad=' R7 ', vehicleLane=2, laneNum=4)
        self.batch('1', 900, [monitor])
        self.batch('2', 800, [dict(monitor, vehicleLane=3)])
        raw = self.state.devices['vehicle', 'A'][2]
        self.assertEqual(raw['lane_hint'], ('R7', '2', 900))
        self.direct('ITK', dict(longitude=121.6457, latitude=31.3348, vehicleHeading=90,
                                vehicleRoad='R8', vehicleLane=9), name='A')
        row, = self.state.snapshot(1.1)['devices']
        self.assertEqual(row['timestamp'], 1000)
        self.assertEqual((row['roadName'],row['junction']),('纬一路',True))
        self.assertEqual(row['info']['vehicleLane'], 9)
        self.assertEqual((row['info']['reportedRoad'], row['info']['reportedLane'],
                          row['info']['laneTimestamp']), ('R7', '2', 900))
        self.assertNotIn('lane_hint', row)

    def test_monitor_lane_fields_are_bounded_and_do_not_leak_into_direct_only_rows(self):
        monitor = dict(self.vehicle, vehicleType='ITK', vehicleRoad={'secret': 1},
                       vehicleLane=' ', laneNum=3)
        self.batch('1', 1000, [monitor])
        row, = self.state.snapshot(1.1)['devices']
        self.assertEqual(row['info']['reportedLane'], '3')
        self.assertNotIn('reportedRoad', row['info'])
        self.assertNotIn('secret', repr(row))
        self.direct('ITK', dict(longitude=121.6457, latitude=31.3348, vehicleHeading=90,
                                vehicleRoad='R8', vehicleLane=9), name='A', stamp=10000, now=10.)
        row, = self.state.snapshot(10.)['devices']
        self.assertNotIn('reportedRoad', row['info'])
        self.assertNotIn('reportedLane', row['info'])
        self.assertNotIn('laneTimestamp', row['info'])

    def test_device_information_is_bounded_and_keys_are_separate(self):
        for topic,row in [('rtg',dict(rtgCenterCoordinate='121.6457,31.3348',rtgLocationNormal=False,
                                      sosWorkMode='4',sosposition='2L02')),
                          ('qc',dict(qcCenterCoordinate='121.6458,31.3349',qcWorkType='自动')),
                          ('vehicle',dict(self.vehicle,vehicleType='AIV',energyLevel='62',vehicleSpeed=0))]:
            payload = dict(ts=999,business_data=[dict(row,machNo='A',empNo='private',trkServeradd='secret',
                                                       colorMsg='待核实',abnormalMsg={'nested':'private'})])
            self.state.ingest('monitor_realMsg/'+topic+'/1',json.dumps(payload),1)
        snap = self.state.snapshot(2)
        self.assertNotIn('private',repr(snap))
        self.assertNotIn('secret',repr(snap))
        devices = {r['kind']:r for r in snap['devices']}
        self.assertEqual(devices['rtg']['timestamp'],999)
        self.assertIs(devices['rtg']['info']['rtgLocationNormal'],False)
        self.assertEqual(devices['qc']['info']['qcWorkType'],'自动')
        self.assertEqual(devices['vehicle']['info']['vehicleSpeed'],0)
        self.assertEqual(devices['vehicle']['info']['energyLevel'],'62')
        self.assertFalse(self.state.snapshot(10)['devices'])

    def test_subscription_only(self):
        with patch('paho.mqtt.client.Client') as factory:
            client = client_for(self.state,'test','test',38084)
            self.assertEqual(factory.call_args.kwargs['transport'], 'websockets')
            client.ws_set_options.assert_called_once_with(path='/mqtt')
            client.on_connect(client,None,None,Mock(is_failure=False),None)
            client.subscribe.assert_called_once_with([(t,0) for t in TOPICS])
            client.publish.assert_not_called()
            client.will_set.assert_not_called()
            client.on_message(client,None,Mock(retain=True))
            self.assertFalse(self.state.devices)

    def test_tcp_base_filters_only_request_monitor_and_location(self):
        with patch('paho.mqtt.client.Client') as factory:
            client = client_for(self.state, 'test', 'test', 1883)
            client.subscribe.return_value = 0, 1
            self.assertEqual(factory.call_args.kwargs['transport'], 'tcp')
            client.connect_async.assert_called_once_with('10.140.20.201', 1883, keepalive=30)
            client.ws_set_options.assert_not_called()
            client.on_connect(client, None, None, Mock(is_failure=False), None)
            client.subscribe.assert_called_once()
            subscriptions, = client.subscribe.call_args.args
            filters = {topic for topic, qos in subscriptions}
            self.assertTrue(all(qos == 0 for _, qos in subscriptions))
            self.assertEqual(filters, {'monitor_realMsg/vehicle/#', 'monitor_realMsg/rtg/#',
                                       'monitor_realMsg/qc/#', 'monitor_realMsg/ship/#',
                                       'device/device_location'})
            for topic in filters:
                self.assertNotIn(topic.split('/')[0].lower(), ('#', '+', 'dataready', 'command'))
            client.publish.assert_not_called()
            client.will_set.assert_not_called()

    def test_subscription_ack_and_received_counts_are_independent(self):
        with patch('paho.mqtt.client.Client'):
            client = client_for(self.state, 'test', 'test', 1883)
            client.subscribe.return_value = 0, 1
            client.on_connect(client, None, None, Mock(is_failure=False), None)
            replies = [Mock(is_failure=False) for _ in self.state.filters]
            client.on_subscribe(client, None, 1, replies, None)
            name = 'monitor_realMsg/vehicle/#'
            packet = Mock(topic='monitor_realMsg/vehicle/1', retain=True, payload=b'{}')
            client.on_message(client, None, packet)
            stream = self.state.snapshot(1.)['streams'][name]
            self.assertEqual(stream, dict(granted=True, count=0, last=None, session=1))
            packet.retain = False
            client.on_message(client, None, packet)
            client.on_disconnect(client)
            stream = self.state.snapshot(1.)['streams'][name]
            self.assertFalse(stream['granted'])
            self.assertEqual(stream['count'], 1)
            self.assertFalse(self.state.fixes)

    def test_conflicting_crane_positions_and_supplemental_expiry(self):
        qc = dict(machNo='H1', machType='QC', qcCenterCoordinate='121.6457,31.3348')
        self.state.ingest('monitor_realMsg/qc/1', json.dumps(dict(ts=1000, business_data=[qc])), 1.)
        self.direct('QC', dict(qcCenterCoordinate='121.6557,31.3348'))
        self.direct('AIV', dict(longitude=121.6457, latitude=31.3348, vehicleHeading='45'))
        self.state.ingest('device/device_location', json.dumps(dict(curTime=1000,
                          qcList=[dict(craneNo='H1', qcGantryState=0)])), 1.)
        nearby = dict(vehicleNo='unrelated', vehicleType='OTK')
        self.state.ingest('vehicle/peripheral_information/H1', json.dumps(dict(
            curTime=1000, machType='AIV', machNo='H1', aroundVehicleList=[nearby, nearby])), 1.)
        rows = {r['model']:r for r in self.state.snapshot(1.1)['devices']}
        self.assertEqual(set(rows), {'AIV','QC'})
        self.assertEqual(rows['QC']['x'], 0.)
        self.assertTrue(rows['QC']['info']['positionConflict'])
        self.assertEqual(rows['QC']['info']['gantryState'], 0)
        self.assertEqual(rows['AIV']['info']['nearbyCount'], 1)
        self.assertNotIn('unrelated', repr(rows))
        self.assertNotIn('nearbyCount', repr(self.state.snapshot(4.1)))

    def direct(self, model, fields, name='H1', stamp=1000, now=1., encoded=False):
        if model == 'QC':
            route, pid = 'qc_location_escalation/receipt/', 22
        elif model in ('RTG', 'ECH'):
            route, pid = 'device_state/rtg/request/', 215
        else:
            route, pid = 'real_data/receipt/', 610
        row = dict(machNo=name, machType=model, curTime=stamp)
        row.update(fields)
        payload = dict(ts=stamp, machNo=name, pid=pid,
                       business_data=json.dumps(row) if encoded else row)
        self.state.ingest(route + name, json.dumps(payload), now)

    def test_direct_positions_without_monitor_are_separate_and_redacted(self):
        private = dict(empNo='private-employee', task={'order': 'private-order'})
        self.direct('QC', dict(private, qcCenterCoordinate='121.6457,31.3348', qcStatus=0))
        crane = dict(private, rtgCenterCoordinate='121.6457,31.3348', sosposition='2L02')
        self.direct('RTG', crane, encoded=True)
        self.direct('ECH', crane, name='H2')
        self.direct('ITK', dict(private, longitude=121.6457, latitude=31.3348,
                                vehicleHeading='90', speed='1.25'), encoded=True)
        snap = self.state.snapshot(1.2)
        for token in ('business_data', 'empNo', 'private-employee', 'private-order'):
            self.assertNotIn(token, repr(snap))
        self.assertEqual(len(snap['devices']), 4)
        devices = {(r['kind'], r['name']): r for r in snap['devices']}
        qc, rtg, ech, truck = (devices[key] for key in
                               [('qc', 'H1'), ('rtg', 'H1'), ('rtg', 'H2'), ('vehicle', 'H1')])
        for row, model, source in [(qc, 'QC', 'qc_location_escalation'),
                                   (rtg, 'RTG', 'device_state'), (ech, 'ECH', 'device_state'),
                                   (truck, 'ITK', 'real_data')]:
            self.assertEqual((row['model'], row['info']['positionSource']), (model, source))
            self.assertEqual((row['x'], row['y']), (0., 0.))
        self.assertEqual(qc['info']['qcStatus'], 0)
        self.assertEqual(rtg['slot'], '2L02')
        self.assertNotIn('slot', ech)
        self.assertEqual((truck['yaw'], float(truck['info']['heading'])), (0., 90.))
        self.assertEqual(float(truck['info']['vehicleSpeed']), 1.25)
        self.assertFalse(self.state.snapshot(5.1)['devices'])

    def stream(self, model='ITK', offset=5.8, name='H1', count=6, cadence=.2):
        fields = (dict(rtgCenterCoordinate='121.6457,31.3348') if model=='RTG'
                  else dict(longitude=121.6457,latitude=31.3348,vehicleHeading=90))
        for i in range(count):
            stamp = 10000 + i*200
            self.direct(model, dict(fields, curTime=stamp-64), name,
                        stamp, 10+offset+i*cadence, encoded=True)
        return fields

    def test_h350_receipt_time_is_separate_from_both_raw_timestamps(self):
        self.direct('ITK', dict(longitude=121.641809, latitude=31.334634,
                               vehicleHeading='121.85', curTime=1797920344292),
                    'H350', 1797920344356, 1797920346.630, encoded=True)
        row, = self.state.snapshot(1797920346.8)['devices']
        self.assertEqual(row['timestamp'], 1797920344356)
        self.assertEqual(row['info']['positionReceived']-row['timestamp'], 2274)
        self.assertEqual(row['timestamp']-row['info']['businessTime'], 64)
        self.assertNotIn('timeAllowanceMs',row['info'])

    def test_consistent_offset_restores_local_silence_window_without_replaying(self):
        for model,offset,silence in [('ITK',5.8,2.), ('RTG',5.8,4.)]:
            with self.subTest(model=model):
                self.state = State()
                fields = self.stream(model,offset)
                last = 11.+offset
                row, = self.state.snapshot(last+silence-.01)['devices']
                self.assertEqual(row['timestamp'],11000)
                self.assertEqual(row['info']['timeAllowanceMs'],2000)
                self.direct(model,fields,stamp=11000,now=last+.1)
                self.direct(model,dict(fields,curTime=10936),stamp=11200,now=last+.2)
                self.direct(model,dict(fields,curTime=10700),stamp=11400,now=last+.4)
                self.assertFalse(self.state.snapshot(last+silence+.01)['devices'])

    def test_allowance_bound_and_expiration_apply_to_both_clocks(self):
        fields = self.stream()
        # Warm, continuous stream can cross the original 6 s boundary.
        self.direct('ITK',fields,stamp=11200,now=17.4)
        row, = self.state.snapshot(17.5)['devices']
        self.assertEqual(row['timestamp'],11200)
        self.direct('ITK',dict(fields,curTime=19401),stamp=11400,now=18.4)
        self.direct('ITK',dict(fields,curTime=11300),stamp=13200,now=19.31)
        self.direct('ITK',fields,stamp=11310,now=19.31)
        self.assertFalse(self.state.snapshot(19.32)['devices'])
        self.direct('ITK',fields,stamp=20000,now=26.3)
        self.assertFalse(self.state.snapshot(26.31)['devices'])

    def test_independent_cold_start_burst_and_monitor_expiry(self):
        fields = self.stream()
        for name in ['other','burst']:
            if name=='burst':
                self.stream(name=name,cadence=.002)
            self.direct('ITK',fields,name,stamp=11400,now=17.5)
        self.assertEqual([r['name'] for r in self.state.snapshot(17.6)['devices']], ['H1'])
        backup = dict(self.vehicle,vehicleNo='H1',vehicleType='ITK')
        self.batch('1',12000,[backup],17.7)
        active, = self.state.snapshot(18.7)['devices']
        self.assertEqual(active['info']['positionSource'],'real_data')
        fallback, = self.state.snapshot(19.)['devices']
        self.assertEqual(fallback['info']['positionSource'],'monitor_realMsg')
        self.assertEqual(fallback['info']['positionReceived'],17700)
        self.assertNotIn('timeAllowanceMs',fallback['info'])
        self.batch('1',12000,[backup],23.)
        self.assertFalse(self.state.snapshot(25.71)['devices'])

    def test_monotonic_receipt_is_not_refreshed_by_wall_clock_steps(self):
        clock = Mock(return_value=50.)
        self.state = State(clock=clock)
        self.direct('ITK',dict(longitude=121.6457,latitude=31.3348,vehicleHeading=90))
        self.batch('1',1000,[self.vehicle])
        clock.return_value = 51.9
        self.assertEqual(len(self.state.snapshot(20.)['devices']),2)
        clock.return_value = 52.
        self.assertEqual(len(self.state.snapshot(.5)['devices']),1)
        clock.return_value = 58.1
        self.assertFalse(self.state.snapshot(.5)['devices'])

    def test_future_monitor_cannot_poison_order_and_old_batch_cannot_reappear(self):
        self.batch('1',1000,[self.vehicle])
        self.batch('1',20000,[self.vehicle],2.)
        self.batch('2',3000,[self.vehicle],3.)
        row, = self.state.snapshot(3.)['devices']
        self.assertEqual(row['timestamp'],3000)
        self.batch('1',4000,[self.vehicle],20.)
        self.assertFalse(self.state.snapshot(20.)['devices'])

    def test_direct_identity_must_match_topic_and_pid(self):
        for extra in [dict(machNo='H2'), dict(machType='QC'), dict(pid=22)]:
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.direct('RTG', dict(extra, rtgCenterCoordinate='121.6457,31.3348'))
        self.assertFalse(self.state.snapshot(1.)['devices'])

    def test_one_rtg_prefers_direct_then_returns_to_monitor(self):
        monitor = dict(machNo='H1', machType='RTG', rtgCenterCoordinate='121.6458,31.3348',
                       rtgLocationNormal=True, onlineState='1', sosWorkMode='4')
        self.direct('RTG', dict(rtgCenterCoordinate='121.6457,31.3348'), stamp=1000, now=1.)
        self.state.ingest('monitor_realMsg/rtg/1', json.dumps(dict(ts=2000, business_data=[monitor])), 2.)
        row, = self.state.snapshot(4.9)['devices']
        self.assertEqual((row['info']['positionSource'], row['x']), ('device_state', 0.))
        self.assertEqual(row['info']['sosWorkMode'], '4')
        fallback, = self.state.snapshot(5.1)['devices']
        self.assertEqual(fallback['info']['positionSource'], 'monitor_realMsg')
        self.assertEqual(fallback['x'], position('rtg', monitor)['x'])
        self.assertFalse(self.state.snapshot(10.1)['devices'])

    def test_rtg_delayed_direct_packet_has_separate_age_and_silence_limits(self):
        fix = dict(rtgCenterCoordinate='121.6433338,31.3343349',sosposition='2G14')
        self.direct('RTG',fix,stamp=1000,now=4.85)
        self.assertEqual(self.state.snapshot(8.8)['devices'][0]['slot'],'2G14')
        self.direct('RTG',fix,stamp=1000,now=8.81)  # duplicate cannot extend the silence timer
        self.assertFalse(self.state.snapshot(8.86)['devices'])
        self.direct('RTG',fix,stamp=2000,now=7.)
        self.assertTrue(self.state.snapshot(9.99)['devices'])
        self.assertFalse(self.state.snapshot(10.)['devices'])
        for invalid in (dict(fix,curTime=1000),dict(fix,curTime=21000)):
            self.direct('RTG',invalid,stamp=15000,now=15.)
        self.direct('RTG',fix,stamp=7000,now=15.)
        self.direct('ECH',fix,stamp=10000,now=15.)
        self.assertFalse(self.state.snapshot(15.)['devices'])

    def test_travel_past_older_bay_requires_consistent_time_block_and_motion(self):
        for bay, running, stamp, expected in [('2G23','1',1000,'device_state'),
                                              ('2C23','1',1000,'monitor_realMsg'),
                                              ('2G23','0',1000,'monitor_realMsg'),
                                              ('2G23','1',6900,'monitor_realMsg')]:
            self.state = State()
            monitor = dict(machNo='H240',machType='RTG',sosposition=bay,
                           rtgCenterCoordinate='121.6457,31.3348')
            self.state.ingest('monitor_realMsg/rtg/1', json.dumps(dict(ts=stamp,business_data=[monitor])), 7.)
            self.direct('RTG',dict(rtgCenterCoordinate='121.64583,31.33473',sosposition='2G28',
                                   mgRunning=running), name='H240',stamp=7000,now=10.9)
            row, = self.state.snapshot(11.1)['devices']
            self.assertGreater(row['info']['positionDelta'],12.)
            self.assertEqual(row['info']['positionSource'],expected)

    def test_mid_snapshot_plc_arrival_is_visible_only_in_the_next_frame(self):
        self.direct('RTG',dict(rtgCenterCoordinate='121.6457,31.3348'))
        def receive(now):
            self.state.ingest('plc_data/rtg/H1',json.dumps(dict(pid=12,device_no='H1',
                              ADDR_MTROLLEYPOS=109,ADDR_MHOISTPOS=1420)),now)
        receive(1.)
        with patch.object(self.state.direct,'enrich',side_effect=lambda *_: receive(1.22)):
            self.assertEqual(self.state.snapshot(1.2)['devices'][0]['plc']['received'],1000)
        self.assertEqual(self.state.snapshot(1.4)['devices'][0]['plc']['received'],1220)

    def test_otk_missing_heading_uses_only_matching_monitor_vehicle(self):
        self.direct('OTK', dict(longitude=121.6457, latitude=31.3348, speed='2.5'))
        other = dict(self.vehicle, vehicleType='OTK', vehicleNo='H2', heading=90)
        self.batch('1', 1100, [other], 1.1)
        self.assertEqual([r['name'] for r in self.state.snapshot(1.2)['devices']], ['H2'])
        same = dict(other, vehicleNo='H1', longitude=121.6459, heading=180)
        self.batch('2', 1300, [same], 1.3)
        truck, = [r for r in self.state.snapshot(1.4)['devices'] if r['name'] == 'H1']
        self.assertEqual((truck['info']['positionSource'], truck['x']), ('real_data', 0.))
        self.assertEqual((truck['yaw'], float(truck['info']['heading'])), (270., 180.))

    def test_direct_older_duplicate_or_bad_clocks_cannot_replace_or_extend_pose(self):
        truck = dict(longitude=121.6457, latitude=31.3348, vehicleHeading='0', speed='0')
        self.direct('AIV', truck, stamp=2000, now=2.)
        changed = dict(truck, vehicleHeading='90')
        self.direct('AIV', changed, stamp=1000, now=2.1)
        self.direct('AIV', changed, stamp=2000, now=2.2)
        self.direct('AIV', changed, stamp=28803000, now=3.)
        self.direct('AIV', dict(changed, curTime=28803000), stamp=3100, now=3.1)
        row, = self.state.snapshot(3.2)['devices']
        self.assertEqual((row['timestamp'], row['yaw']), (2000, 90.))
        self.assertFalse(self.state.snapshot(6.05)['devices'])

    def test_plc_join_never_replaces_monitor_pose_or_extends_its_lifetime(self):
        data = dict(machNo='H220',rtgCenterCoordinate='121.6457,31.3348',qcCenterCoordinate='121.6457,31.3348')
        for kind in ('rtg','qc'):
            self.state.ingest('monitor_realMsg/'+kind+'/1',json.dumps(dict(ts=1000,business_data=[data])),1.)
        plc=dict(pid='12',device_no='H220',ADDR_MTROLLEYPOS='931',ADDR_MHOISTPOS='1502',
                 ADDR_MGROLLEYPOS='',ADDR_MH_SPR_LOCK_SEA='0',secret='private')
        topic='plc_data/rtg/H220'
        self.state.ingest(topic,json.dumps(plc),1.1)
        rtg,qc=self.state.snapshot(1.2)['devices']
        self.assertEqual(rtg['x'],0)
        self.assertNotIn('plc',qc)
        self.assertEqual(rtg['plc']['values'],{'ADDR_MTROLLEYPOS':931,'ADDR_MHOISTPOS':1502,
                                              'ADDR_MH_SPR_LOCK_SEA':0})
        self.state.ingest('plc_data/qc/H220',json.dumps(dict(pid=12,device_no='H220',SOP_MTROLLEYPOS='58.05')),1.3)
        self.assertEqual(self.state.snapshot(1.4)['devices'][1]['plc']['values'],{'SOP_MTROLLEYPOS':58.05})
        self.assertNotIn('plc',self.state.snapshot(4.2)['devices'][0])
        self.state.ingest(topic,json.dumps(plc),9.)
        self.assertFalse(self.state.snapshot(10.)['devices'])

    def test_plc_bad_values_and_mismatched_device(self):
        data=dict(pid=12,device_no='H220',ADDR_MTROLLEYPOS=-1526333440,ADDR_MHOISTPOS='NaN')
        with self.assertRaises(ValueError):
            self.state.ingest('plc_data/rtg/H221',json.dumps(data),1)
        self.state.ingest('plc_data/rtg/H220',json.dumps(data),1)
        sample=self.state.plc['rtg','H220']
        self.assertFalse(sample['values'])
        self.assertEqual(sample['invalid'],['ADDR_MTROLLEYPOS','ADDR_MHOISTPOS'])

    def test_one_topic_multiple_chunks(self):
        for i, size in enumerate([20,20,19]):
            self.batch('same', 1000+i, [dict(self.vehicle, vehicleNo=f'{i}-{n}') for n in range(size)])
        self.assertEqual(len(self.state.snapshot(1)['devices']), 59)

    def test_no_stale_replay(self):
        self.batch('1', 1000, [self.vehicle], now=90)
        self.assertFalse(self.state.devices)

    def test_lane_fit_and_spacing_keep_measured_coordinates(self):
        lanes = LaneMap([(dict(lvid=str(i),rvid='X',num=str(i)), [[(0,y),(100,y)]])
                         for i,y in [(1,0),(2,5)]], lambda p:p)
        cars = []
        for name,x in [('H1',30.), ('H2',40.), ('H3',56.)]:
            car = dict(name=name, kind='vehicle', model='ITK', yaw=0., x=x, y=2., good=True)
            car['match'] = lanes.match(car,'X','2')
            cars.append(car)
        self.assertTrue(list(conflicts(cars)))
        counts = render_vehicles(cars)
        self.assertEqual(counts['reported'],3)
        self.assertEqual(counts['pin'],0)
        self.assertEqual(cars[0]['x'],30.)
        drawn = [dict(car,**car['display']) for car in cars]
        self.assertTrue(all(r['y']==5 for r in drawn))
        self.assertFalse(list(conflicts(drawn)))
        self.assertIsNone(lanes.match(dict(cars[0],yaw=90),'X','2'))
        self.assertIsNone(lanes.match(dict(cars[0],y=50),'X','2'))

    def test_crossing_conflict_has_one_marker(self):
        cars = [dict(name=name,kind='vehicle',model='ITK',x=0.,y=0.,yaw=a,good=True)
                for name,a in [('H1',0),('H2',90)]]
        self.assertEqual(render_vehicles(cars)['pin'],1)

    def test_production_model_type_and_heading(self):
        for code in ('ITK', 'OTK', 'AIV'):
            row = position('vehicle', dict(self.vehicle, vehicleType=code, heading=0))
            self.assertEqual((row['model'],row['yaw']), (code,90))
        crane = dict(machNo='H220', machType='RTG', rtgCenterCoordinate='121.6457,31.3348',
                     wkt='121.6457,31.3348 121.6458,31.3348 121.6458,31.3347 121.6457,31.3347')
        self.assertEqual(position('rtg', crane)['yaw'], 0.)
        self.assertEqual(position('rtg', dict(crane,machType='ECH'))['model'], 'ECH')

    def test_rtg_keeps_reported_yard_and_bay(self):
        crane = dict(machNo='H218', rtgCenterCoordinate='121.6457,31.3348')
        for slot in ('2L02','1501','1K88','3C/046'):
            row = position('rtg',dict(crane,sosposition=slot))
            self.assertEqual(row['slot'], slot)
            self.assertEqual((row['x'], row['y']), (0., 0.))
        for slot in ('',None,'invalid'):
            self.assertNotIn('slot',position('rtg',dict(crane,sosposition=slot)))
        self.assertNotIn('slot',position('rtg',dict(crane,sosposition='2L02',machType='ECH')))
