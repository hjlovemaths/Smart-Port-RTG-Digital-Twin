"""Exercise the production MQTT callbacks offline, including asynchronous SUBACKs."""
import json
import socket
import time
from itertools import count
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from services.port_mqtt_readonly import (DISCOVERY_TOPICS, State, client_for, fail_startup,
                                        load_rosters, startup_error, stop_clients)
from services.port_mqtt_subscriptions import DeviceSubscriptions, StreamTraffic, device_topics


class Broker:
    def __init__(self, seed=False):
        self.now = 100.
        self.state = State(clock=lambda:self.now)
        with patch('paho.mqtt.client.Client'):
            self.client = client_for(self.state, 'test', 'test', 1883)
        self.ids = count(1)
        self.requests = {}
        self.client.subscribe.side_effect = self.subscribe
        if seed:
            self.loaded = load_rosters(self.state.subscriptions)
        self.connect()

    def subscribe(self, filters):
        mid = next(self.ids)
        assert all(qos == 0 for topic,qos in filters)
        assert all(topic in DISCOVERY_TOPICS or ('+' not in topic and '#' not in topic)
                   for topic, _ in filters)
        self.requests[mid] = [topic for topic,qos in filters]
        return 0, mid

    def connect(self):
        c = self.client
        c.on_connect(c, None, None, Mock(is_failure=False), None)
        mid = max(self.requests)
        assert self.requests[mid] == DISCOVERY_TOPICS
        self.ack(mid)

    def ack(self, mid, refused=()):
        codes = [SimpleNamespace(is_failure=i in refused) for i in range(len(self.requests[mid]))]
        self.client.on_subscribe(self.client, None, mid, codes, None)

    def send(self, topic, payload, retain=False):
        msg = SimpleNamespace(topic=topic, payload=json.dumps(payload).encode(), retain=retain)
        with patch('services.port_mqtt_readonly.time.time', return_value=self.now):
            self.client.on_message(self.client, None, msg)

    def monitor(self, kind, *rows, **kwargs):
        self.send('monitor_realMsg/'+kind+'/1',
                  dict(ts=int(self.now*1000), business_data=json.dumps(rows)), **kwargs)

    def streams(self):
        return self.state.snapshot(self.now)['streams']


def truck(name, model='ITK'):
    return dict(vehicleNo=name, vehicleType=model, longitude=121.64, latitude=31.34, heading=0)


@patch('services.iecs_quay_tasks.device_roster')
def test_three_directory_queries_before_mqtt_no_repoll_and_no_synthetic_inventory(query):
    query.side_effect = [{'H350':'ITK', 'V1':'AIV','沪GJ7569':'OTK','B1':'BUS_M','+':'ITK'},
                         {'H103':'1'}, {'H240':'0', 'E2':'1'}]
    b = Broker(seed=True)
    assert b.loaded and query.call_count == 3
    assert b.state.snapshot(b.now)['vehicleRoster']=={'vehicle/H350':'ITK','vehicle/V1':'AIV'}
    assert b.state.snapshot(b.now)['qcRoster']=={'qc/H103':'1'}
    assert b.state.snapshot(b.now)['rtgRoster']==['rtg/H240']
    assert [c.args[0] for c in query.call_args_list]==['vehicle','qc','rtg']
    assert not b.state.snapshot(b.now)['devices']
    assert len(b.requests)==7
    assert b.requests[2]==['real_data/receipt/H350']
    assert b.requests[7]==['device_state/rtg/request/E2']
    assert all(v['registered'] for v in b.streams().values() if v.get('device'))
    b.monitor('vehicle',truck('H350'),truck('临时','OTK'))
    assert len(b.requests)==8
    assert not b.streams()['real_data/receipt/临时']['registered']
    b.now+=130.
    b.monitor('vehicle')
    assert 'real_data/receipt/临时' not in b.streams()
    assert 'real_data/receipt/H350' in b.streams()
    b.client.on_disconnect()
    b.connect()
    assert query.call_count==3 and len(b.requests)==15


@patch('services.iecs_quay_tasks.device_roster')
def test_roster_outage_and_reconnect_keep_monitor_and_only_exact_vehicle_topics(query):
    query.side_effect = TimeoutError()
    b = Broker(seed=True)
    assert not b.loaded and query.call_count == 3
    assert b.requests == {1: DISCOVERY_TOPICS}
    b.monitor('vehicle', truck('H350'), truck('+'), truck('#'))
    b.ack(2, refused=(0,))
    assert b.streams()['real_data/receipt/H350']['status'] == 'rejected'
    assert b.state.snapshot(b.now)['devices'][0]['info']['positionSource'] == 'monitor_realMsg'
    b.client.on_disconnect()
    b.connect()
    assert query.call_count == 3
    assert list(b.requests.values()) == [DISCOVERY_TOPICS, ['real_data/receipt/H350']] * 2
    assert 'real_data/receipt/+' not in b.streams()


@patch('services.iecs_quay_tasks.device_roster')
def test_partial_directory_failure_and_equipment_type_correction(query):
    query.side_effect = [TimeoutError(),{'H103':''},{'H240':'1'}]
    b = Broker(seed=True)
    assert not b.loaded and query.call_count==3
    assert 'plc_data/rtg/H240' not in b.streams()
    b.monitor('vehicle',truck('H350'))
    assert 'real_data/receipt/H350' in b.streams()
    b.monitor('rtg',dict(machNo='H240',machType='RTG'))
    assert b.streams()['plc_data/rtg/H240']['registered']
    b.now+=1
    b.monitor('rtg',dict(machNo='H240',machType='ECH'))
    b.client.unsubscribe.assert_called_once_with(['plc_data/rtg/H240'])
    assert 'device_state/rtg/request/H240' in b.streams()


def test_per_device_discovery_is_independent_of_geometry_and_repeated_shards():
    b = Broker()
    assert set(b.streams()) == set(DISCOVERY_TOPICS)
    b.monitor('vehicle', truck('unused'), retain=True)
    b.monitor('vehicle', truck('H350'), truck('沪GJ7569','OTK'), truck('V01','AIV'))
    b.monitor('vehicle', truck('H350'), truck('V01','AIV'))
    b.monitor('rtg', dict(machNo='H240',machType='RTG'), dict(machNo='E-2',machType='ECH'))
    b.monitor('qc', dict(machNo='H103'))
    assert list(b.requests.values())[1:] == [
        ['real_data/receipt/H350'], ['real_data/receipt/沪GJ7569'],
        ['real_data/receipt/V01','vehicle/peripheral_information/V01'],
        ['device_state/rtg/request/H240','plc_data/rtg/H240'],
        ['device_state/rtg/request/E-2'],
        ['qc_location_escalation/receipt/H103','plc_data/qc/H103']]
    assert all('+' not in topic for topic in b.streams())
    b.client.publish.assert_not_called()
    b.client.will_set.assert_not_called()
    assert b.streams()['plc_data/rtg/H240']['status']=='pending'
    b.ack(5,refused=(1,))
    b.ack(2)
    streams = b.streams()
    assert streams['real_data/receipt/H350']['device']=='vehicle/H350'
    assert streams['real_data/receipt/H350']['granted']
    assert not streams['real_data/receipt/V01']['granted']
    assert streams['device_state/rtg/request/H240']['granted']
    assert streams['plc_data/rtg/H240']['status']=='rejected'
    assert b.state.link=='subscribed'


@pytest.mark.parametrize('name',['#','+','H/+','H#1','H1+','H\x00','A/B','\ud800',{},[],None,'','A'*65])
def test_untrusted_identifier_never_creates_a_subscription(name):
    assert device_topics('vehicle', truck(name)) is None


def test_traffic_is_exactly_attributed_and_reconnect_restores_only_discovered_ids():
    b = Broker()
    b.monitor('vehicle',truck('H350'))
    b.ack(2)
    topic = 'real_data/receipt/H350'
    row = dict(pid=610, machNo='H350', machType='ITK', curTime=100100,
               vehicleHeading=180, latitude=31.34, longitude=121.64)
    payload = dict(pid=610,ts=100200,business_data=json.dumps(row))
    b.now = 100.5
    b.send(topic, payload)
    b.send('real_data/receipt/unknown',payload)
    b.send(topic,payload,retain=True)
    b.now = 101.5
    stream = b.streams()[topic]
    assert stream['count']==1 and stream['rate']==.2 and stream['kbps']>0
    assert stream['last']==100500
    assert 'real_data/receipt/unknown' not in b.streams()
    assert b.state.snapshot(b.now)['devices'][0]['info']['positionSource']=='real_data'
    b.client.on_disconnect()
    assert not b.streams()[topic]['granted']
    b.connect()
    assert b.requests[4] == [topic]
    b.ack(2)  # late acknowledgement from the old connection
    assert not b.streams()[topic]['granted']
    b.ack(4)
    assert b.streams()[topic]['granted']
    b.monitor('vehicle',truck('H350'))
    assert len(b.requests)==4


def test_expiry_requires_both_monitor_and_direct_silence_and_allows_rediscovery():
    b = Broker()
    b.monitor('vehicle',truck('H350'),truck('T'))
    b.ack(2)
    b.ack(3)
    b.now = 210.
    b.send('real_data/receipt/T',dict(pid=610,ts=210000,business_data=dict(
        machNo='T',machType='ITK',curTime=210000,vehicleHeading=0,latitude=31.34,longitude=121.64)))
    b.client.unsubscribe.assert_not_called()
    b.now = 221.
    b.monitor('rtg')
    b.client.unsubscribe.assert_called_once_with(['real_data/receipt/H350'])
    assert 'real_data/receipt/H350' not in b.streams()
    assert 'real_data/receipt/T' in b.streams()
    b.monitor('vehicle',truck('H350'))
    assert b.requests[4]==['real_data/receipt/H350']
    assert b.streams()['real_data/receipt/H350']['count']==0


def test_receipt_gaps_use_monotonic_callback_times_per_filter_and_reset_on_reconnect():
    b = Broker()
    topic, monitor = 'real_data/receipt/H366', 'monitor_realMsg/vehicle/#'
    b.monitor('vehicle', truck('H366'))
    b.ack(2)
    b.send(topic, {})  # Even a malformed non-retained packet reached the receiver.
    assert 'gapMs' not in b.streams()[topic]
    b.now = 100.2
    b.send(topic, {}, retain=True)
    b.monitor('vehicle', truck('H366'))
    b.now = 100.487
    packet = SimpleNamespace(topic=topic, retain=False, payload=b'{}')
    with patch('services.port_mqtt_readonly.time.time', return_value=45.):
        b.client.on_message(b.client, None, packet)
    b.now = 101.
    streams = b.streams()
    assert streams[topic]['count'] == 2 and streams[topic]['last'] == 45000
    assert streams[topic]['gapMs'] == streams[topic]['maxGapMs'] == 487
    assert streams[monitor]['gapMs'] == 200
    b.client.on_disconnect()
    b.connect()
    b.ack(4)
    b.now = 102.
    b.monitor('vehicle', truck('H366'))
    b.send(topic, {})
    for key in (topic, monitor):
        stream = b.streams()[key]
        assert stream['count'] == 3 and stream['rate'] == .4
        assert 'gapMs' not in stream and 'maxGapMs' not in stream
    b.now += .25
    b.send(topic, {})
    assert b.streams()[topic]['gapMs'] == 250


def test_expiring_offline_device_forgets_receipt_history_without_unsubscribe():
    b = Broker()
    topic = 'real_data/receipt/H366'
    b.monitor('vehicle', truck('H366'))
    b.ack(2)
    b.send(topic, {})
    b.now += 1.
    b.send(topic, {})
    assert b.streams()[topic]['gapMs'] == 1000
    b.client.on_disconnect()
    b.now += 121.
    b.state.maintain_subscriptions(b.now)
    assert topic not in b.state.packets and topic not in b.state.traffic
    b.client.unsubscribe.assert_not_called()
    b.connect()
    b.monitor('vehicle', truck('H366'))
    b.ack(4)
    b.send(topic, {})
    assert b.streams()[topic]['count'] == 1 and 'gapMs' not in b.streams()[topic]


def test_reassigned_filter_does_not_mix_two_sessions():
    b = Broker()
    pool = b.state.subscriptions
    pool.TOPIC_BUDGET = len(DISCOVERY_TOPICS)+1
    pool.start_session = Mock()
    topic = 'real_data/receipt/H366'
    b.monitor('vehicle', truck('H366'))
    b.ack(2)
    b.send(topic, {})
    b.now += .5
    b.send(topic, {})
    assert b.streams()[topic]['gapMs'] == 500
    # A corrected device type requires two filters on another connection.
    b.monitor('vehicle', truck('H366', 'AIV'))
    b.client.unsubscribe.assert_called_once_with([topic])
    stream = b.streams()[topic]
    assert stream['session'] == 2 and stream['count'] == 0 and 'gapMs' not in stream


def test_initial_fleet_requests_are_bounded_and_missing_ack_cannot_stall_discovery():
    b = Broker()
    b.monitor('vehicle',*(truck(str(i)) for i in range(150)))
    assert len(b.requests)==1+DeviceSubscriptions.IN_FLIGHT
    b.now += 16.
    b.monitor('rtg')
    assert b.streams()['real_data/receipt/0']['status']=='timeout'
    sub = b.state.subscriptions.sessions[0]
    while sub.pending:
        assert len(sub.pending)<=DeviceSubscriptions.IN_FLIGHT
        b.ack(next(iter(sub.pending)))
    assert len(b.requests)==151
    assert b.streams()['real_data/receipt/149']['granted']


def test_stats_use_completed_seconds_only_and_expire():
    stats = StreamTraffic()
    stats.record(1.1, 500, .5)
    stats.record(1.2, 500, 1.5)
    stats.record(6.1, 1000, 5.)
    assert stats.summary(6.3)==dict(rate=.4,kbps=1.6,busyMs=.4,maxMs=1.5,
                                   gapMs=4900,maxGapMs=100)
    stats.record(6.2, 100, 1.)
    assert stats.summary(7.)==dict(rate=.4,kbps=1.76,busyMs=1.2,maxMs=5.,
                                   gapMs=100,maxGapMs=4900)
    assert stats.summary(12.)==dict(rate=0,kbps=0,busyMs=0,maxMs=0,gapMs=100)
    # An interruption longer than the window is visible once its end falls
    # inside a complete second. Bursts within one tick are valid zero gaps.
    stats.record(13., 100, 1.)
    stats.record(13., 100, 1.)
    assert stats.summary(14.)['gapMs'] == 0
    assert stats.summary(14.)['maxGapMs'] == 6800
    assert 'maxGapMs' not in stats.summary(19.)


def test_596_filters_split_below_200_including_monitor_and_independent_packet_ids():
    """Replay the production filter counts on mock brokers with per-client MIDs."""
    state = State(clock=lambda: 100.)
    clients = []

    def create(*args, **kwargs):
        c = Mock()
        c.requests = {}
        def subscribe(filters):
            mid = len(c.requests) + 1
            c.requests[mid] = [t for t,qos in filters]
            return 0, mid
        c.subscribe.side_effect = subscribe
        clients.append(c)
        return c

    def connect(c):
        c.on_connect(c, None, None, Mock(is_failure=False), None)

    def ack(c, mid):
        c.on_subscribe(c, None, mid, [Mock(is_failure=False) for _ in c.requests[mid]], None)

    with patch('paho.mqtt.client.Client', side_effect=create):
        primary = client_for(state, 'test', 'test', 1883)
        pool = state.subscriptions
        pool.seed('vehicle', {f'T{i}':'ITK' for i in range(235)}, 100.)
        pool.seed('vehicle', {f'H{i}':'AIV' for i in range(850,916)}, 100.)
        pool.seed('qc', {f'H{i}':'' for i in range(101,124)}, 100.)
        pool.seed('rtg', {f'H{i}':'0' if i<281 else '1' for i in range(201,299)}, 100.)
        connect(primary)
        assert len(clients) == 1
        ack(primary, 1)
        assert len(clients) == 4
        for c in clients[1:]:
            c.loop_start.assert_called_once()
            connect(c)
        # First device MID is 1 on each secondary. Acking one must not
        # accidentally grant topics on the others.
        ack(clients[1], 1)
        assert clients[1].requests[1][0] in pool.granted
        assert clients[2].requests[1][0] not in pool.granted
        for s in pool.sessions:
            while s.pending:
                ack(s.client, next(iter(s.pending)))
            assert sum(map(len, s.client.requests.values())) == s.used <= pool.TOPIC_BUDGET
        topics = [t for c in clients for names in c.requests.values() for t in names]
        streams = state.snapshot(100.)['streams']
        assert len(set(topics)) == len(topics) == len(streams) == 596
        assert all(s['granted'] for s in streams.values())
        assert all(t in DISCOVERY_TOPICS or not set('+#').intersection(t) for t in topics)
        assert primary.requests[1] == DISCOVERY_TOPICS
        assert streams['real_data/receipt/H902']['session'] == streams['vehicle/peripheral_information/H902']['session']
        for topic in ('real_data/receipt/H903', 'plc_data/qc/H103', 'plc_data/rtg/H240'):
            assert streams[topic]['session'] > 1
        s = pool.sessions[-1]
        s.client.on_disconnect()
        assert state.link == 'subscribed'
        assert all(v['granted'] == (v['session'] != s.number) for v in state.snapshot(100.)['streams'].values())
        # A working secondary must keep accepting poses even while another
        # secondary is offline. A message on the wrong client is ignored.
        topic = 'real_data/receipt/H902'
        assigned = clients[streams[topic]['session']-1]
        payload = dict(pid=610, ts=100000, business_data=dict(
            machNo='H902', machType='AIV', curTime=99950, vehicleHeading=90,
            longitude=121.64, latitude=31.34))
        packet = SimpleNamespace(topic=topic, retain=False, payload=json.dumps(payload).encode())
        with patch('services.port_mqtt_readonly.time.time', return_value=100.):
            primary.on_message(primary, None, packet)
            assigned.on_message(assigned, None, packet)
        assert state.snapshot(100.)['streams'][topic]['count'] == 1
        assert state.snapshot(100.)['devices'][0]['name'] == 'H902'
        assigned.on_message(assigned, None, packet)
        assert state.snapshot(100.)['streams'][topic]['gapMs'] == 0
        connect(s.client)
        while s.pending:
            ack(s.client, next(iter(s.pending)))
        assert all(v['granted'] for v in state.snapshot(100.)['streams'].values())
        assert state.snapshot(100.)['streams'][topic]['gapMs'] == 0
        stop_clients(state, primary)
        for c in clients:
            c.disconnect.assert_called_once()
            c.loop_stop.assert_called_once()
            c.publish.assert_not_called()


def test_topic_capacity_and_send_error_are_not_broker_denials():
    b = Broker()
    pool = b.state.subscriptions
    pool.TOPIC_BUDGET, pool.MAX_SESSIONS = len(DISCOVERY_TOPICS)+1, 1
    b.client.subscribe.side_effect = lambda filters: (4, None)
    b.monitor('vehicle', truck('H1'), truck('H2'))
    assert b.streams()['real_data/receipt/H1']['status'] == 'send_failed'
    assert b.streams()['real_data/receipt/H2']['status'] == 'capacity'
    b.now += 119
    b.monitor('vehicle', truck('H2'))
    b.client.subscribe.side_effect = b.subscribe
    b.now += 2
    b.monitor('vehicle', truck('H2'))
    b.ack(2)
    assert b.streams()['real_data/receipt/H2']['granted']


@pytest.mark.parametrize('rc,expected,refused', [
    (3,'服务暂不可用',False), (4,'用户名或密码',True), (5,'登录授权',True)])
def test_connack_refusal_survives_disconnect_and_clears_on_recovery(tmp_path,rc,expected,refused):
    from paho.mqtt.client import convert_connack_rc_to_reason_code
    state = State()
    client = client_for(state,'private-name','private-password',1883)
    client.on_connect(client,None,None,convert_connack_rc_to_reason_code(rc),None)
    client.on_disconnect(client,None,None,SimpleNamespace(value=128),None)
    assert state.login_refused is refused and expected in startup_error(state)
    with pytest.raises(SystemExit,match=expected):
        fail_startup(state,tmp_path)
    message = (tmp_path/'mqtt-error.txt').read_text(encoding='utf8')
    assert 'private' not in message and 'CONNACK' in message and expected in message
    with patch.object(client,'subscribe',return_value=(0,1)):
        client.on_connect(client,None,None,convert_connack_rc_to_reason_code(0),None)
    assert not state.login_refused and not state.connection_error
    assert '回执' in startup_error(state)


def test_transport_failure_and_subscription_denial_are_distinct():
    b = Broker()
    assert '定位数据' in startup_error(b.state)
    b.client.on_disconnect()
    assert '连接中断' in startup_error(b.state)
    b.client.on_connect_fail(b.client,None)
    assert '传输连接' in startup_error(b.state)
    b.client.on_connect(b.client,None,None,Mock(is_failure=False),None)
    b.ack(max(b.requests),refused=(0,))
    assert '订阅权限' in startup_error(b.state)


def test_real_paho_subscribe_packets_and_subacks_over_a_local_socket_pair():
    """Run the real Paho codec and callback dispatch without an external broker."""
    state = State(clock=time.monotonic)
    client = client_for(state, 'test', 'test', 1883)
    # Windows implements socketpair with a loopback listener. Some test
    # sandboxes deny the local connection without waking the listener.
    default_timeout = socket.getdefaulttimeout()
    try:
        socket.setdefaulttimeout(2.)
        local, broker = socket.socketpair()
    except (TimeoutError, PermissionError):
        pytest.skip('Loopback sockets unavailable')
    finally:
        socket.setdefaulttimeout(default_timeout)
    broker.settimeout(2)

    def read(size):
        data = b''
        while len(data) < size:
            chunk = broker.recv(size-len(data))
            assert chunk
            data += chunk
        return data

    def packet(kind):
        assert read(1)[0] == kind
        size = read(1)[0]
        assert size < 128
        return read(size)

    def send(kind, body):
        size = len(body)
        header = [kind, size] if size < 128 else [kind, 128+(size%128), size//128]
        broker.sendall(bytes(header)+body)
        client.loop_read()
        client.loop_write()

    def text(value):
        data = value.encode()
        return len(data).to_bytes(2,'big') + data

    def subscription(*names):
        data = packet(0x82)
        assert data[2:] == b''.join(text(t)+b'\x00' for t in names)
        return data[:2]

    with local, broker, patch('socket.create_connection', return_value=local):
        client.connect('127.0.0.1', 1883)
        packet(0x10)
        send(0x20, b'\x00\x00')
        mid = subscription(*DISCOVERY_TOPICS)
        send(0x90, mid+bytes(len(DISCOVERY_TOPICS)))
        payload = json.dumps(dict(ts=int(time.time()*1000),
                                  business_data=[truck('H350'),truck('沪GJ7569','OTK')]))
        send(0x30, text('monitor_realMsg/vehicle/1')+payload.encode())
        first = subscription('real_data/receipt/H350')
        second = subscription('real_data/receipt/沪GJ7569')
        send(0x90, second+b'\x80')
        send(0x90, first+b'\x00')
        streams = state.snapshot(time.time())['streams']
        assert streams['real_data/receipt/H350']['granted']
        assert streams['real_data/receipt/沪GJ7569']['status']=='rejected'
        assert state.link == 'subscribed'
        client.disconnect()
