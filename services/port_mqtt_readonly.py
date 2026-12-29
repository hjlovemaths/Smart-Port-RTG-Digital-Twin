"""Production monitor -> local snapshot. No command topics, publish or will."""
import argparse
import collections
import getpass
import hashlib
import json
import math
import os
import queue
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import time
import threading
import http.client
from typing import NamedTuple
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'blender'))
sys.path.insert(0, str(ROOT / '.cache/mqtt-deps'))
from waigaoqiao_iecs import LocalENU, shapefile_features

if __package__:
    from . import iecs_quay_tasks as iecs
    from .port_mqtt_lanes import FleetTracks, LaneMap
    from .port_yard_clearance import YardClearance
    from .port_mqtt_subscriptions import DeviceSubscriptions, StreamTraffic
    from .port_vessel_data import poll_vessels
    from .port_device_tasks import poll_tasks, task_id
    from .port_reports import poll_reports
    from .port_fences import poll_fences
    from .port_workers import check_workers, poll_workers
else:
    import iecs_quay_tasks as iecs
    from port_mqtt_lanes import FleetTracks, LaneMap
    from port_yard_clearance import YardClearance
    from port_mqtt_subscriptions import DeviceSubscriptions, StreamTraffic
    from port_vessel_data import poll_vessels
    from port_device_tasks import poll_tasks, task_id
    from port_reports import poll_reports
    from port_fences import poll_fences
    from port_workers import check_workers, poll_workers

PROJECT = LocalENU(121.6457, 31.3348)
MONITOR_TOPICS = ['monitor_realMsg/' + kind + '/#' for kind in ('vehicle', 'rtg', 'qc', 'ship')]
TOPICS = MONITOR_TOPICS + ['plc_data/rtg/+', 'plc_data/qc/+']
DISCOVERY_TOPICS = MONITOR_TOPICS + ['device/device_location']
FIX_TYPES = {
    'qc_location_escalation/receipt': ('qc', 22, ('QC',)),
    'device_state/rtg/request': ('rtg', 215, ('RTG', 'ECH')),
    'real_data/receipt': ('vehicle', 610, ('ITK', 'AIV', 'OTK')),
}


class MqttEnvironment(NamedTuple):
    label: str
    host: str
    transport: str
    default_port: int

    def url(self, port):
        if self.transport == 'tcp':
            return f'tcp://{self.host}:{port}'
        return f'ws://{self.host}:{port}/mqtt'


MQTT_ENVIRONMENTS = {
    'production': MqttEnvironment('生产', '10.140.20.201', 'tcp', 8983),
    'backup': MqttEnvironment('备用', '10.140.20.201', 'tcp', 1883),
    'legacy': MqttEnvironment('旧环境', '10.140.20.163', 'websockets', 38084),
}
CACHE = ROOT / '.cache/port-mqtt'
PLC_TTL = 3.
PLC_KEYS = {
    'rtg': ('ADDR_MGROLLEYPOS', 'ADDR_MTROLLEYPOS', 'ADDR_MHOISTPOS',
            'ADDR_MH_SPR_LOCK_SEA', 'ADDR_MH_SPR_LANDED_SEA', 'ADDR_MH_SPR_SIZE_SEA'),
    'qc': ('SOP_MGROLLEYPOS', 'SOP_MTROLLEYPOS', 'SOP_MHOISTPOS',
           'SOP_MHSPREADERLOCKSEA', 'SOP_MHSPREADERLANDEDSEA', 'SOP_MHSPREADERSIZESEA',
           'SOP_PTROLLEYPOS', 'SOP_PHOISTPOS', 'SOP_MHSPREADERLOCKLAND', 'SOP_MTROLLEYPOSMm'),
}


def plc_sample(kind, name, payload, now):
    """PID 12 has no common sensor timestamp. Expire by local reception time."""
    data = json.loads(payload)
    if (not isinstance(data, dict) or str(data.get('pid')) != '12' or
            not name or len(name)>64 or '/' in name or data.get('device_no') != name):
        raise ValueError('PLC device or message mismatch')
    values, invalid = {}, []
    for field in PLC_KEYS[kind]:
        raw = data.get(field)
        if raw is None or (isinstance(raw,str) and not raw.strip()):
            continue
        try:
            number = float(raw)
            # Reject obvious sentinels / corrupted words, never guess a byte
            # order, measurement origin or conversion from another protocol.
            limit = 1_000_000 if 'POS' in field else 255
            if isinstance(raw,bool) or not math.isfinite(number) or abs(number)>limit:
                raise ValueError
            values[field] = number
        except (TypeError, ValueError, OverflowError):
            invalid.append(field)
    return dict(received=int(now*1000), values=values, invalid=invalid)

# Only fields useful for the live viewer. Never copy whole messages,
# employee identifiers, task objects or connection details into the scene.
INFO_FIELDS = {
    'ship': ('vslCnname', 'vslEnname', 'vbtScdId', 'scdEvoyage', 'scdIvoyage',
             'vbtAbthdirect', 'vbtAstpst', 'vbtAedpst', 'vbtAinoutfg', 'hasShift', 'hasUnDir',
             'vbtAbthdt','vbtAdptdt','vslVtpcode','vesselType','vbtAbthno','berthNo',
             'actuaInOutFlag','actualInOutFlag','berthStatus'),
    'rtg': ('rtgLocationNormal', 'rtgCommstatus', 'onlineState', 'rtgHeartbeat',
            'sosWorkMode', 'sosWorkStatus', 'rtgType', 'moveBayStatus', 'moveBoxStatus', 'abnormal',
            'mgRunning', 'lockStatus', 'sosOnlineStatus', 'taskType'),
    'qc': ('qcLocationNormal', 'qcCommstatus', 'qcWorkType', 'moveBayStatus',
           'qcUpdateTime', 'abnormal', 'qcStatus'),
    'vehicle': ('heading', 'vehicleSpeed', 'vehicleLane', 'laneNum', 'workingMode',
                'aivCommstatus', 'vehicleDrivingState', 'withContainer', 'taskType',
                'targetAreaCode', 'locationStatus', 'courseAngle', 'locationLose', 'coordinateState'),
}


def telemetry(kind, row):
    fields = ('colorMsg', 'attendance') + INFO_FIELDS[kind]
    if kind == 'vehicle' and row.get('vehicleType') == 'AIV':
        fields += ('energyLevel',)
    result = {}
    for field in fields:
        value = row.get(field)
        if type(value) in (bool, int) or (type(value) is float and math.isfinite(value)):
            result[field] = value
        elif isinstance(value, str) and value.strip():
            result[field] = value.strip()[:100]
    if kind == 'ship':
        if 'vslEnname' in result:
            result['vesselEnName'] = result.pop('vslEnname')
        result['vslEnname'] = row['vslCd'].strip()
        return result
    if kind == 'vehicle':
        lon, lat = row['longitude'], row['latitude']
        # AIV §vehicle status: 1/2 are the front and rear small-box
        # positions. 3 is shared by long and twin loads, not a length.
        location = row.get('containerLocation')
        if type(location) in (int,str) and str(location).strip() in ('0','1','2','3'):
            result['containerLocation'] = int(location)
    else:
        lon, lat = row[kind+'CenterCoordinate'].split(',')
    result.update(longitude=round(float(lon), 7), latitude=round(float(lat), 7))
    return result

def _lane_code(value):
    """Bound monitor identifiers before using them for matching or display."""
    if type(value) not in (str, int, float) or not value:
        return ''
    if isinstance(value, float) and not math.isfinite(value):
        return ''
    code = str(value).strip()
    return code if len(code) <= 100 and code.isprintable() else ''


def xy(value):
    lon, lat = map(float, value.split(','))
    if not (121.60 < lon < 121.69 and 31.30 < lat < 31.37):
        raise ValueError('outside port')
    return PROJECT((lon, lat))


def crane_heading(row, fallback):
    # The first edge of the four-corner footprint follows the gantry rails.
    try:
        corners = row['wkt'].split()
        a, b = xy(corners[0]), xy(corners[1])
        if len(corners) == 4 and 5 < math.dist(a, b) < 60:
            return math.degrees(math.atan2(b[1]-a[1], b[0]-a[0]))
    except (KeyError, IndexError, TypeError, AttributeError, ValueError):
        pass
    return fallback


def position(kind, row):
    key = {'vehicle': 'vehicleNo', 'ship': 'vslCd'}.get(kind, 'machNo')
    name = str(row.get(key) or '').strip()
    if not name or len(name) > 64:
        raise ValueError('invalid id')
    good = True
    model = 'SHIP'
    if kind == 'ship':
        a, b = xy(row['startCoordinate']), xy(row['endCoordinate'])
        x, y = (a[0]+b[0])/2, (a[1]+b[1])/2
        length = math.dist(a, b)
        if not 2 < length < 500:
            raise ValueError('invalid berth')
        angle = math.degrees(math.atan2(b[1]-a[1], b[0]-a[0]))
    elif kind == 'vehicle':
        model = str(row.get('vehicleType') or '').upper()
        if model not in ('ITK', 'OTK', 'AIV'):
            model = 'VEHICLE'
        x, y = xy(f"{row['longitude']},{row['latitude']}")
        angle = 90 - float(row['heading'])
        length = 14
        good = str(row.get('aivCommstatus')) == '1'
    else:
        x, y = xy(row[kind+'CenterCoordinate'])
        model = str(row.get('machType') or kind).upper()
        if model not in (('RTG', 'ECH') if kind == 'rtg' else ('QC',)):
            model = 'UNKNOWN'
        angle = crane_heading(row, -32.1 if kind == 'rtg' else -28.3983)
        length = 12 if kind == 'rtg' else 32
        good = row.get(kind+'LocationNormal') is True
        if kind == 'rtg':
            good = good and str(row.get('onlineState')) == '1'
    if not math.isfinite(angle):
        raise ValueError('invalid heading')
    device = dict(kind=kind, model=model, name=name, x=round(x, 3), y=round(y, 3),
                  yaw=round(angle % 360, 2), length=round(length, 2), good=good)
    if model == 'RTG':
        # Keep numeric yard names and leading zeros, e.g. 1501 and 2L02.
        slot = str(row.get('sosposition') or '').strip().upper()
        if re.fullmatch(r'[A-Z0-9]{2}[/-]?[0-9]{1,3}', slot):
            device['slot'] = slot
    return device


FIX_TTL = 4.
RTG_MAX_AGE = 8.
VEHICLE_MAX_AGE = 6.
VEHICLE_SILENCE = 2.
MONITOR_SILENCE = 8.
MONITOR_MAX_ARRIVAL_AGE = 14.
MAX_COMPENSATION = 2.


def _limits(kind, model):
    if kind == 'vehicle':
        return VEHICLE_MAX_AGE, VEHICLE_SILENCE
    if model == 'RTG':
        return RTG_MAX_AGE, FIX_TTL
    return FIX_TTL, FIX_TTL


class _DirectSample:
    """A fixed local deadline and recent receipt offsets for one transmitter."""
    def __init__(self, fix, seen, previous):
        self.fix = fix
        self.seen = seen
        info = fix['info']
        age_limit, silence = _limits(fix['kind'], fix['model'])
        lag = (info['positionReceived'] - fix['timestamp']) / 1000.
        # Never move the deadline when the renderer re-reads this sample.
        budget = age_limit + info.get('timeAllowanceMs', 0) / 1000.
        oldest = max(lag, (info['positionReceived']-info['businessTime'])/1000.)
        self.expires = seen + min(silence, budget - oldest)
        self.history = ()
        if age_limit == FIX_TTL:
            return
        if (previous and previous.fix['model'] == fix['model']
                and 0 <= seen-previous.seen < silence):
            self.history = previous.history
        # A packet that needed compensation to pass the original admission
        # check cannot serve as evidence for further compensation.
        if oldest < age_limit:
            self.history = (*self.history[-23:], (seen, lag))

    def allowance(self, model, seen, silence):
        if model != self.fix['model'] or not 0 <= seen-self.seen < silence:
            return 0.
        # A one-way stream cannot distinguish a clock offset from constant
        # transport time. Require several observations near the lower envelope,
        # spanning real time. A replay burst or a single delay spike won't do.
        samples = [(t,d) for t,d in self.history if 0 <= seen-t <= 12.]
        if len(samples) < 4:
            return 0.
        floor = min(d for _,d in samples)
        stable = [(t,d) for t,d in samples if d <= floor+.75]
        if len(stable) < 4:
            return 0.
        span = stable[-1][0]-stable[0][0]
        source_span = span - (stable[-1][1]-stable[0][1])
        if span < .5 or not .5*span <= source_span <= 1.5*span:
            return 0.
        # Keep the original thresholds for low-latency feeds. Allow only
        # the part above 2 s, capped even for a consistently delayed stream.
        return min(MAX_COMPENSATION, max(0., floor-2.))


def direct_fix(path, name, payload, now, *, previous=None, seen=None):
    kind, pid, models = FIX_TYPES[path]
    env = json.loads(payload)
    row = env['business_data']
    if isinstance(row, str):
        row = json.loads(row)
    model = row['machType']
    if (not name or '/' in name or name.strip() != name or len(name) > 64 or
            row['machNo'] != name or env.get('machNo', name) != name or
            model not in models or str(env['pid']) != str(pid) or str(row.get('pid', pid)) != str(pid)):
        raise ValueError('position identity mismatch')
    stamp = int(env['ts'])
    business_time = int(row['curTime'])
    age_limit, silence = _limits(kind, model)
    if previous:
        prior = previous.fix
        if stamp <= prior['timestamp']:
            return None
        if (age_limit != FIX_TTL and prior['model'] == model and
                business_time <= prior['info']['businessTime']):
            return None
    allowance = previous.allowance(model, seen, silence) if previous else 0.
    allowance_ms = round(allowance * 1000)
    # Some RTG clocks are several minutes or even eight hours ahead.
    # Never let a bad timestamp poison the ordering of subsequent samples.
    if any(not -1 <= now - t/1000 < age_limit + allowance_ms/1000.
           for t in (stamp, business_time)):
        return None
    if row.get('locationLose') == 'Y' or str(row.get('coordinateState')) == '0':
        return None
    if kind == 'vehicle':
        heading = row.get('vehicleHeading')
        missing = heading is None or not str(heading).strip()
        if not missing and not 0 <= float(heading) <= 360:
            raise ValueError('invalid vehicle heading')
        row = dict(row, vehicleNo=name, vehicleType=model, heading=0 if missing else float(heading),
                   vehicleSpeed=row.get('speed'))
    device = position(kind, row)
    info = telemetry(kind, row)
    if 'containerLocation' in info:
        info['containerStamp'] = stamp
    # PID 215 carries the identifier in the envelope. PID 610 places it in
    # business_data. Keep it as text so long identifiers survive JSON in JS.
    ident = task_id(env.get('taskId') if kind == 'rtg' else row.get('taskId'))
    if ident and model in ('RTG', 'ITK', 'AIV'):
        info['taskId'] = ident
    if kind == 'vehicle' and missing:
        # OTK has no bearing. Wait for a fresh heading from the same truck.
        device['yaw'] = None
        info.pop('heading', None)
    info['positionSource'] = path.split('/')[0]
    info.update(positionReceived=int(now*1000), businessTime=business_time)
    if allowance_ms:
        info['timeAllowanceMs'] = allowance_ms
    device.update(info=info, timestamp=stamp)
    return device


def combine_fix(fix, monitor):
    """Direct pose wins. Keep monitor metadata only for the matching equipment."""
    if monitor is None:
        return fix.copy() if fix['yaw'] is not None else None
    if monitor['model'] != fix['model']:
        return monitor
    delta = round(math.hypot(fix['x']-monitor['x'], fix['y']-monitor['y']), 2)
    # A travelling RTG can cover more than 12 m while an old bay report
    # is still cached. Only discount this difference for the same block,
    # forward timestamps and travel within the renderer's 2.5 m/s bound.
    lag = (fix['timestamp']-monitor['timestamp']) / 1000.
    travelling = (fix['model'] == 'RTG' and str(fix['info'].get('mgRunning')) == '1'
                  and fix.get('slot') and fix['slot'][:2] == monitor.get('slot','')[:2]
                  and 0 < lag <= 12. and delta <= 2.5*lag+1.)
    if fix['kind'] in ('qc','rtg') and fix['model'] != 'ECH' and delta > 12 and not travelling:
        # Do not teleport a crane to a different block on conflicting fixes.
        monitor['info'] = dict(monitor['info'], positionDelta=delta, positionConflict=True)
        return monitor
    device = dict(monitor, **fix)
    device['good'] = monitor['good']
    if fix['kind'] != 'vehicle' or fix['yaw'] is None:
        device['yaw'] = monitor['yaw']
    device['info'] = dict(monitor['info'], **fix['info'], positionDelta=delta)
    return device


class DirectTelemetry:
    """Small, expiring cache of metadata. Never derives an AIV pose from neighbours."""
    def __init__(self):
        self.samples = {}

    def store(self, model, name, stamp, now, ttl, fields):
        if not isinstance(name, str) or not name or len(name) > 64 or '/' in name:
            raise ValueError('bad device ID')
        key = model, name
        expires = min(stamp / 1000, now) + ttl
        if stamp / 1000 > now + 1 or now >= expires:
            return
        if key in self.samples and stamp <= self.samples[key][0]:
            return
        if len(self.samples) >= 2048 and key not in self.samples:
            self.samples = {k:v for k,v in self.samples.items() if v[1] > now}
            if len(self.samples) >= 2048:
                raise ValueError('too many devices')
        self.samples[key] = stamp, expires, fields

    def ingest(self, topic, payload, now):
        data = json.loads(payload)
        stamp = int(data['curTime'])
        if topic.startswith('vehicle/peripheral_information/'):
            name = data['machNo']
            if data['machType'] != 'AIV' or name != topic.split('/')[-1]:
                raise ValueError('AIV identity mismatch')
            rows = data['aroundVehicleList']
            if not isinstance(rows, list) or len(rows) > 3000:
                raise ValueError('invalid peripheral list')
            neighbours = {(r.get('vehicleType'), r['vehicleNo']) for r in rows
                          if isinstance(r, dict) and r.get('vehicleNo') and r['vehicleNo'] != name}
            self.store('AIV', name, stamp, now, 3, dict(nearbyCount=len(neighbours)))
        elif topic == 'device/device_location':
            for kind, id_key in [('rtg','rtgNo'), ('qc','craneNo')]:
                for row in data.get(kind+'List') or []:
                    if not isinstance(row, dict) or not row.get(id_key):
                        continue
                    status = row.get(kind+'GantryState')
                    if re.fullmatch(r'[0-9]{1,4}', str(status)):
                        self.store(kind.upper(), row[id_key], stamp, now, 8, dict(gantryState=status))

    def enrich(self, row, now):
        sample = self.samples.get((row['model'], row['name']))
        if sample and now < sample[1]:
            row['info'] = dict(row['info'], **sample[2])


class State:
    def __init__(self, lanes=None, *, clock=None):
        self.lanes = lanes
        self.roads = {}
        # Production uses a monotonic clock for silence. Replays can supply
        # just their local receipt timeline via the existing 'now' parameter.
        self.clock = clock
        self.tracks = FleetTracks()
        self.devices = {}
        self.fixes = {}
        self.plc = {}
        self.counts = collections.Counter()
        self.rejected = 0
        self.link = 'connecting'
        self.connection_error = ''
        self.login_refused = False
        self.broker = ''
        self.direct = DirectTelemetry()
        self.filters = ()
        self.accepted = frozenset()
        self.packets = {}
        # Each Paho connection has its own network loop. Keep changes to
        # membership, acknowledgements and per-device histories ordered.
        self.mqtt_lock = threading.RLock()
        self.subscriptions = None
        self.traffic = {}

    def maintain_subscriptions(self, seen):
        for stale in self.subscriptions.maintain(seen):
            self.packets.pop(stale, None)
            self.traffic.pop(stale, None)

    def ingest(self, topic, payload, now):
        seen = self.clock() if self.clock else now
        prefix, _, path = topic.partition('/')
        kind, _, suffix = path.partition('/')
        route, _, name = topic.rpartition('/')
        if route in FIX_TYPES:
            key = FIX_TYPES[route][0], name
            previous = self.fixes.get(key)
            fix = direct_fix(route, name, payload, now, previous=previous, seen=seen)
            if fix is None:
                return
            if len(self.fixes) >= 2048 and key not in self.fixes:
                self.fixes = {k:v for k,v in self.fixes.items() if seen < v.expires}
                if len(self.fixes) >= 2048:
                    raise ValueError('too many positions')
            self.fixes[key] = _DirectSample(fix, seen, previous)
            self.counts[prefix] += 1
            return
        if topic == 'device/device_location' or topic.startswith('vehicle/peripheral_information/'):
            self.direct.ingest(topic, payload, now)
            return
        if prefix == 'plc_data' and kind in PLC_KEYS:
            sample = plc_sample(kind, suffix, payload, now)
            # Separate cache: PLC packets must not keep old map positions alive.
            if len(self.plc)>=1024 and (kind,suffix) not in self.plc:
                self.plc = {k:v for k,v in self.plc.items() if now-v['received']/1000 < PLC_TTL}
                if len(self.plc)>=1024:
                    raise ValueError('too many PLC devices')
            self.plc[kind,suffix] = sample
            self.counts['plc_'+kind] += 1
            return
        if prefix != 'monitor_realMsg' or kind not in ('rtg','qc','vehicle','ship'):
            return
        envelope = json.loads(payload)
        stamp = int(envelope['ts'])
        # A future batch must not block legitimate updates for the next
        # 30 seconds. Keep the separate vessel/berth timing rules intact.
        age = now - stamp/1000
        if (kind in ('vehicle','rtg') and not -1 <= age < MONITOR_MAX_ARRIVAL_AGE) or abs(age) > 30:
            return
        rows = envelope['business_data']
        if isinstance(rows, str):
            rows = json.loads(rows)
        if not isinstance(rows, list) or len(rows) > 3000:
            raise ValueError('invalid batch')
        if self.subscriptions and kind != 'ship':
            self.subscriptions.discover(kind, rows, seen, stamp)
        # A single topic can carry multiple disjoint chunks of one refresh.
        # Shard membership and order can change on every cycle.
        devices = {k:v for k,v in self.devices.items() if seen-v[1] < 30}
        for row in rows:
            try:
                device = position(kind, row)
                if kind in INFO_FIELDS:
                    device.update(info=telemetry(kind, row), timestamp=stamp)
                    device['info']['positionSource'] = 'monitor_realMsg'
                    if kind != 'ship':
                        device['info']['positionReceived'] = int(now*1000)
                if kind == 'vehicle':
                    # Preserve the monitor's actual hint and timestamp even if
                    # the merged direct position contains its own lane fields.
                    road = _lane_code(row.get('vehicleRoad'))
                    if 'containerLocation' in device['info']:
                        device['info']['containerStamp'] = stamp
                    number = _lane_code(row.get('vehicleLane')) or _lane_code(row.get('laneNum'))
                    if road:
                        device['info']['reportedRoad'] = road
                    if number:
                        device['info']['reportedLane'] = number
                    if road or number:
                        device['info']['laneTimestamp'] = stamp
                    if self.lanes:
                        device['lane_hint'] = road, number, stamp
                key = kind, device['name']
                if key not in devices or stamp > devices[key][0]:
                    devices[key] = stamp, seen, device
            except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
                self.rejected += 1
        self.devices = devices
        self.counts[kind] += 1

    def snapshot(self, now):
        # A PLC sample arriving during lane matching is newer than 'now'.
        # Use the snapshot at entry rather than dropping one frame of axes.
        samples = self.plc.copy()
        devices = self.devices
        fixes = self.fixes.copy()
        clock = self.clock() if self.clock else now
        current = {key:row.copy() for key,(_,received,row) in devices.items()
                   if 0 <= clock-received <= MONITOR_SILENCE}
        # A shallow copy freezes membership while Paho receives per-device packets.
        for key, sample in fixes.items():
            if not sample.seen <= clock < sample.expires:
                continue
            fix = sample.fix
            row = combine_fix(fix, current.get(key))
            if row:
                current[key] = row
            elif key[0] == 'vehicle':
                # A new model with the same name but no heading must not
                # prolong the previous truck's identity on screen.
                track = self.tracks.tracks.get(key[1])
                if track and track.model != fix['model']:
                    self.tracks.recent.pop(key[1], None)
        devices = list(current.values())
        counts = {}
        if self.lanes:
            counts = self.tracks.render(devices, self.lanes, now if self.link == 'subscribed' else None)
        for row in devices:
            match = row.pop('match', None)
            if row['model'] in ('ITK','AIV'):
                road_id = (match or {}).get('road') or row.get('info',{}).get('reportedRoad')
                if road_id in self.roads:
                    row['roadName'], row['junction'] = self.roads[road_id]
            if row.get('info',{}).get('trackingState') == 'held':
                continue
            self.direct.enrich(row, now)
            sample = samples.get((row['kind'],row['name']))
            if (sample and row['model'] in ('RTG','QC') and
                    0 <= now-sample['received']/1000 < PLC_TTL):
                row['plc'] = sample
        accepted = self.accepted
        streams = {topic:dict(granted=topic in accepted) for topic in self.filters}
        if self.subscriptions:
            for stream in streams.values():
                stream['session'] = 1
            with self.mqtt_lock:
                streams.update(self.subscriptions.status())
        for topic, stream in streams.items():
            count, last = self.packets.get(topic, (0, None))
            stream.update(count=count, last=last)
            traffic = self.traffic.get(topic)
            if traffic:
                stream.update(traffic.summary(clock))
        return dict(link=self.link, broker=self.broker, streams=streams, updated=now, batches=self.counts.copy(),
                    rejected=self.rejected, devices=devices, lanes=counts,
                    vehicleRoster=self.subscriptions.vehicle_roster if self.subscriptions else {},
                    rtgRoster=sorted(self.subscriptions.rtg_roster) if self.subscriptions else [],
                    qcRoster=self.subscriptions.qc_roster if self.subscriptions else {})


def load_rosters(subscriptions):
    """One startup pass, outside the MQTT loop. A missing table is recoverable."""
    ok = True
    for kind, label in [('vehicle','车辆'), ('qc','桥吊'), ('rtg','场机')]:
        try:
            directory = iecs.device_roster(kind)
            subscriptions.seed(kind, directory, time.monotonic())
        except (OSError, http.client.HTTPException, RuntimeError, ValueError) as exc:
            print(label, '名册读取失败', type(exc).__name__, flush=True)
            ok = False
            continue
        selected = sum(key.startswith(kind + '/') for key in subscriptions.registered)
        print(label, '台账', len(directory), '条，纳入订阅', selected, '台', flush=True)
    return ok


def connection_failure(reason):
    """Paho v2 converts v3 CONNACK results to ReasonCode values."""
    code = reason.value
    message = {
        132: '服务器不支持当前 MQTT 协议版本',
        133: '服务器拒绝客户端标识',
        134: 'MQTT 用户名或密码未通过验证，请核对当前环境的 MQTT 凭据',
        135: '服务器拒绝 MQTT 登录授权，请核对账号、环境和连接权限',
        136: 'MQTT 服务暂不可用',
        137: 'MQTT 服务器繁忙',
    }.get(code, '服务器拒绝 MQTT 连接')
    return f'{message}（Paho CONNACK 0x{code:02X}）'


def startup_error(state):
    if state.connection_error:
        return state.connection_error
    if state.link == 'subscription rejected':
        return 'MQTT 已连接，但公共主题订阅未全部获准，请核对订阅权限'
    if state.link == 'subscribing':
        return 'MQTT 已连接，尚未收到公共主题订阅回执'
    if state.link == 'subscribed':
        return 'MQTT 已订阅，尚未收到有效的设备定位数据'
    return '尚未收到 MQTT 连接确认，请检查网络和服务状态'


def fail_startup(state, folder, prefix=''):
    # Only fixed diagnostic strings and numeric reason codes, never credentials.
    message = prefix + startup_error(state)
    try:
        (folder/'mqtt-error.txt').write_text(message, encoding='utf8')
    except OSError:
        pass
    raise SystemExit(message)


def environment_for_port(port):
    # Compatibility for callers specifying only a port. An explicit environment
    # always wins, even if the new TCP port used to identify a WebSocket broker.
    if port in (38084, 38985):
        return MQTT_ENVIRONMENTS['legacy']
    return MQTT_ENVIRONMENTS['backup' if port == 1883 else 'production']


def mqtt_port(value):
    if not re.fullmatch(r'[0-9]{1,5}', value) or not 1 <= int(value) <= 65535:
        raise argparse.ArgumentTypeError('MQTT 端口必须是 1 到 65535 的整数。')
    return int(value)


def select_mqtt(name, port, interactive):
    if port is not None:
        env = MQTT_ENVIRONMENTS[name] if name else environment_for_port(port)
        return env, port
    if not interactive:
        env = MQTT_ENVIRONMENTS[name or 'production']
        return env, env.default_port
    if not name:
        choices = {}
        print('\n请选择 MQTT 环境（仅影响 MQTT 连接）')
        for number, (key, env) in enumerate(MQTT_ENVIRONMENTS.items(), 1):
            choices[str(number)] = key
            protocol = 'TCP' if env.transport == 'tcp' else 'WebSocket /mqtt'
            print(f'  {number}. {env.label}  {env.host}  {protocol}')
        while not name:
            name = choices.get(input('环境编号 [1]：').strip() or '1')
            if not name:
                print('请输入上面列出的环境编号。')
    env = MQTT_ENVIRONMENTS[name]
    # The previous production port is retained only for unattended Python callers.
    default = '' if name == 'production' else str(env.default_port)
    hint = f'[{default}]' if default else '（必填）'
    while True:
        value = input(f'{env.label} MQTT 端口 {hint}：').strip() or default
        try:
            return env, mqtt_port(value)
        except argparse.ArgumentTypeError as exc:
            print(exc)


def client_for(state, username, password, port, environment=None):
    import paho.mqtt.client as mqtt
    from paho.mqtt.matcher import MQTTMatcher
    env = environment or environment_for_port(port)
    host, transport = env.host, env.transport
    topics = DISCOVERY_TOPICS if transport == 'tcp' else TOPICS
    subscriptions = DeviceSubscriptions(len(topics)) if transport == 'tcp' else None
    state.subscriptions = subscriptions
    matcher = MQTTMatcher()
    for topic in topics:
        matcher[topic] = topic
    state.filters = tuple(topics)
    state.broker = env.url(port)

    # Offline replay may use wall timestamps, live intervals must not.
    if state.clock is None:
        state.clock = time.monotonic
    now_seen = state.clock

    def make_client(session):
        primary = session is None or session.number == 1
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, 'mqttjs_'+secrets.token_hex(6),
                             clean_session=True, transport=transport)
        if transport == 'websockets':
            client.ws_set_options(path='/mqtt')
        client.username_pw_set(username, password)
        base_mid = None
        if session:
            session.client = client

        def reset_session():
            if session:
                subscriptions.reset(session)
            for topic, traffic in state.traffic.items():
                if ((primary and topic in topics) or
                        (session and subscriptions.assignment.get(subscriptions.owners.get(topic)) is session)):
                    traffic.reset_intervals()

        def connected(c, userdata, flags, reason, properties):
            nonlocal base_mid
            with state.mqtt_lock:
                reset_session()
                if primary:
                    state.accepted = frozenset()
                    state.connection_error = ''
                    state.login_refused = False
                if reason.is_failure:
                    if primary:
                        state.link = 'disconnected'
                        state.connection_error = connection_failure(reason)
                        state.login_refused = reason.value in (134,135)
                    return
                if not primary:
                    session.ready = True
                    subscriptions.pump(session, now_seen())
                    return
                state.link = 'subscribing'
                result = c.subscribe([(t, 0) for t in topics])
                if session:
                    rc, base_mid = result
                    if rc:
                        state.link = 'subscription rejected'

        def subscribed(c, userdata, mid, codes, properties):
            nonlocal base_mid
            with state.mqtt_lock:
                if session and mid != base_mid:
                    subscriptions.acknowledge(session, mid, codes, now_seen())
                    return
                base_mid = None
                state.accepted = frozenset(t for t, code in zip(topics, codes) if not code.is_failure)
                state.link = 'subscribed' if len(state.accepted) == len(topics) else 'subscription rejected'
                if session:
                    session.ready = True
                    subscriptions.dirty = True
                    state.maintain_subscriptions(now_seen())

        def connect_failed(c, userdata):
            if primary:
                with state.mqtt_lock:
                    state.link = 'disconnected'
                    state.connection_error = '无法建立 MQTT 传输连接，请检查内网、端口和服务状态'

        def disconnected(c=None, userdata=None, flags=None, reason=None, properties=None):
            with state.mqtt_lock:
                reset_session()
                if primary:
                    # Paho dispatches a disconnect immediately after a refused
                    # CONNACK. Keep the more specific broker response.
                    if not state.connection_error:
                        before_ack = state.link in ('connecting','disconnected')
                        state.connection_error = ('MQTT 在收到连接确认前断开' if before_ack
                                                  else 'MQTT 连接中断')
                        if reason is not None:
                            state.connection_error += f'（Paho 0x{reason.value:02X}）'
                    state.accepted = frozenset()
                    state.link = 'disconnected'
                if session:
                    for key, group in subscriptions.assignment.items():
                        if group is session:
                            sample = state.fixes.get(tuple(key.split('/', 1)))
                            if sample:
                                sample.history = ()

        def message(c, userdata, msg):
            if msg.retain:
                return
            started = time.perf_counter()
            now, seen, topic = time.time(), now_seen(), msg.topic
            with state.mqtt_lock:
                owner = subscriptions.owners.get(topic) if session else None
                if owner and subscriptions.assignment.get(owner) is not session:
                    return
                name = topic if owner else next(matcher.iter_match(topic), None) if primary else None
                if not name:
                    return
                count, _ = state.packets.get(name, (0, None))
                state.packets[name] = count + 1, int(now*1000)
                try:
                    state.ingest(topic, msg.payload, now)
                    if owner:
                        subscriptions.last_seen[owner] = seen
                    elif session and session.ready:
                        state.maintain_subscriptions(seen)
                except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
                    state.rejected += 1
                finally:
                    if name not in state.traffic:
                        state.traffic[name] = StreamTraffic()
                    state.traffic[name].record(seen, len(msg.payload), (time.perf_counter()-started)*1000)

        client.on_connect = connected
        client.on_connect_fail = connect_failed
        client.on_subscribe = subscribed
        client.on_disconnect = disconnected
        client.on_message = message
        client.reconnect_delay_set(2, 30)
        client.connect_async(host, port, keepalive=30)
        return client

    if subscriptions:
        subscriptions.start_session = lambda session: make_client(session).loop_start()
        return make_client(subscriptions.sessions[0])
    return make_client(None)


def stop_clients(state, primary):
    # No join while holding the callback lock. A disconnect can invoke callbacks.
    with state.mqtt_lock:
        clients = [primary]
        if state.subscriptions:
            state.subscriptions.start_session = None
            clients.extend(s.client for s in state.subscriptions.sessions[1:] if s.client is not None)
    for client in clients:
        client.disconnect()
    for client in clients:
        client.loop_stop()


YARD_INTERVAL = 120
YARD_GAP = 5


def active_yards(snapshot, now):
    """Prioritize a closed lock, fresh PLC, and a reported job, in that order."""
    priorities = {}
    if now - snapshot.get('updated', 0) >= 8:
        return priorities
    for row in snapshot.get('devices', ()):
        if row['model'] != 'RTG':
            continue
        slot = re.fullmatch(r'([A-Z0-9]{2})[/-]?([0-9]{1,3})', row.get('slot', ''))
        if not slot or not int(slot[2]):
            continue
        plc = row.get('plc')
        work = str(row.get('info', {}).get('sosWorkStatus', ''))
        if plc and 0 <= now-plc['received']/1000 < PLC_TTL:
            rank = 4 if plc['values'].get('ADDR_MH_SPR_LOCK_SEA') == 2 else 3
        elif work == '1':
            rank = 2
        elif row.get('good') and not work:
            rank = 1
        else:
            continue
        priorities[slot[1]] = max(priorities.get(slot[1], 0), rank)
    return priorities


class YardSchedule:
    def __init__(self):
        self.last = {}
        self.next_poll = 0.

    def due(self, active, clock):
        if clock < self.next_poll:
            return None
        # First sweep favours lock events. Bound that preference on subsequent
        # sweeps, so a busy area cannot starve other active yards.
        due = (b for b in active if clock-self.last.get(b, -math.inf) >= YARD_INTERVAL)
        return min(due, key=lambda b: (self.last.get(b, -math.inf) - active[b]*YARD_GAP,
                                       -active[b], b), default=None)

    def finished(self, block, clock):
        # Count failed attempts as well. No catch-up burst after an outage.
        self.last[block] = clock
        self.next_poll = clock + YARD_GAP


def write_yard(folder, block, updated, rows, salt, plates=None):
    """Publish a complete set of positions without owner, cargo or container numbers."""
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,16}', block):
        raise ValueError('invalid yard')
    layout = []
    numbers, owners = {}, {}
    for row in rows:
        item = {k: str(row[k]).strip() if row.get(k) is not None else ''
                for k in ('bay', 'row', 'level', 'containerSize', 'isoCd')}
        name = str(row.get('containerNo') or '').strip().upper()
        item['id'] = hashlib.blake2b(name.encode(), key=salt, digest_size=16).hexdigest() if name else ''
        kind = str(row.get('containerType') or '').strip().upper()
        if kind:
            item['containerType'] = kind[:8]
        if plates is not None and re.fullmatch('[A-Z]{4}[0-9]{7}', name):
            numbers[item['id']] = name
            owner = str(row.get('containerOwnerCode') or '').strip().upper()
            if re.fullmatch(r'[A-Z0-9\u4e00-\u9fff][A-Z0-9\u4e00-\u9fff ._&-]{0,31}', owner):
                owners[item['id']] = owner
        layout.append(item)
    data = dict(block=block, updated=updated, rows=layout)
    # Windows page-file backed mapping. Keep only the latest generation alive;
    # the browser, state.json and the layout files never receive the numbers.
    if plates is not None and numbers:
        from multiprocessing.shared_memory import SharedMemory
        # Preserve the ID -> number layout for older readers. Owner codes
        # only travel in the same temporary mapping, never the JSON files.
        if owners:
            numbers['owners'] = owners
        payload = json.dumps(numbers, separators=(',', ':')).encode('ascii')
        try:
            memory = SharedMemory(name='spyard_'+secrets.token_hex(16), create=True, size=len(payload))
            memory.buf[:len(payload)] = payload
            data['plates'] = memory.name
            data['plateBytes'] = len(payload)
        except OSError:
            pass
    path = folder / f'yard_{block}.json'
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, separators=(',', ':')), encoding='utf8')
    tmp.replace(path)
    if plates is not None:
        previous = plates.pop(block, None)
        if 'plates' in data:
            plates[block] = memory
        if previous:
            previous.close()


def poll_yard(block, auth, latest, stop, folder=None, source=None, *, area_stats=False):
    # Only this worker holds the token. The MQTT loop exchanges snapshots
    # by reference and never waits for HTTPS or reads a partially built map.
    schedule = YardSchedule()
    salt = secrets.token_bytes(32)
    token_cache, summaries = {}, {}
    auto = block == 'auto'
    results = {}
    plates = {} if area_stats and sys.platform == 'win32' else None
    if area_stats:
        if __package__:
            from .port_yard_stats import enrich
        else:
            from port_yard_stats import enrich
        jobs = queue.Queue(maxsize=2)
        threading.Thread(target=enrich, args=(jobs, results, stop), name='IECS-YardStats', daemon=True).start()
    while not stop.is_set():
        active = active_yards(source.get('snapshot', {}), time.time()) if auto else {block: 1}
        selected = schedule.due(active, time.monotonic())
        if selected:
            try:
                rows = iecs.get_yard_containers(selected, *auth, _token_cache=token_cache)
                updated = int(time.time()*1000)
                if folder:
                    write_yard(folder, selected, updated, rows, salt, plates)
                summaries[selected] = dict(block=selected, updated=updated, **iecs.yard_summary(rows))
                classes = {}
                for row in rows:
                    full = {'F':'重箱', '2':'重箱', 'E':'空箱', '1':'空箱'}.get(str(row.get('efFg','')).upper())
                    iso = str(row.get('isoCd') or '').upper()
                    kind = str(row.get('containerType') or '').strip().upper()[-2:]
                    category = {'RF':'冷藏箱','RH':'冷藏箱','TK':'罐箱','FR':'框架箱','OT':'开顶箱','DG':'危险箱'}.get(kind)
                    if not category:
                        category = {'R':'冷藏箱','T':'罐箱','P':'框架箱','U':'开顶箱'}.get(iso[2:3] if len(iso)==4 else iso[:1])
                    for label in (full, category):
                        if label:
                            classes[label] = classes.get(label,0) + 1
                if classes:
                    summaries[selected]['categories'] = classes
                if area_stats and not jobs.full():
                    jobs.put_nowait((selected, updated, rows))
            except (OSError, http.client.HTTPException, ValueError, RuntimeError) as exc:
                previous = summaries.get(selected)
                summaries[selected] = (dict(previous, failed=True, stale=True)
                                       if previous and previous.get('updated') else dict(block=selected, failed=True))
                summaries[selected]['error'] = iecs.query_failure(exc)
                print('IECS yard unavailable:', selected, summaries[selected]['error'], flush=True)
            schedule.finished(selected, time.monotonic())
        # The fast state file carries one legacy bay map plus compact metadata
        # per active yard. Detailed layouts are only rewritten on a refresh.
        yards = {b: {k:v for k,v in summaries.get(b, {'block':b}).items() if k != 'bays'} for b in active}
        for key, entry in yards.items():
            stamp, stats = results.get(key, (None, {}))
            if stamp == entry.get('updated'):
                entry.update(stats)
        shown = next((summaries[b] for b in sorted(active) if b in summaries and not summaries[b].get('failed')), None)
        if not shown and active:
            shown = summaries.get(min(active), {'block':min(active)})
        latest.update(yardMode=block, yards=yards, yard=shown)
        stop.wait(1 if auto or area_stats else 60)


def start_monitor_renderer(args, folder, *, focus=''):
    launch = ROOT / 'omniverse/scripts/launch_kit_webrtc.py'
    scene = 'waisi_monitor.usda' if args.ground else 'waisi.usda'
    env = dict(os.environ, SMARTPORT_MONITOR_DIR=str(folder),
               SMARTPORT_MONITOR_CAD='0' if args.light else '1')
    for name in ('SMARTPORT_MQTT_USER', 'SMARTPORT_MQTT_PASSWORD',
                 'SMARTPORT_IECS_CLIENT_ID', 'SMARTPORT_IECS_CLIENT_SECRET'):
        env.pop(name, None)
    if focus:
        env['SMARTPORT_MONITOR_FOCUS'] = focus
    return subprocess.Popen([
        sys.executable, str(launch), '--wait-monitor', '--stage', str(ROOT/'omniverse/scenes'/scene),
        '--http-port', '8012' if args.ground else '8011',
        *(['--usd-scene-delegate'] if args.ground else []), '--width', '1920', '--height', '1080',
        '--fps', str(args.fps or (30 if args.ground else 60)), '--render-profile', 'adaptive',
    ], env=env)


def recover_monitor_renderer(args, folder, code, retried):
    # Exit 75 is reserved by --wait-monitor for a native access violation.
    # Never take over an unrelated viewer or retry a launch / login error.
    if (code != 75 or retried or args.ground or args.resume or
            (folder/'stop').exists() or (folder/'quit-kit').exists()):
        return None
    try:
        heartbeat = folder/'kit.json'
        if time.time()-heartbeat.stat().st_mtime >= 60:
            return None
        report = json.loads(heartbeat.read_bytes())
    except (OSError, ValueError):
        return None
    if not isinstance(report, dict) or report.get('stage') != 'waisi.usda':
        return None
    if report.get('lod'):
        # An experimental renderer must not re-enable prototype swaps on
        # the single recovery attempt. This marker applies to this run only.
        (folder/'disable-lod').touch()
    focus = report.get('focus')
    if not isinstance(focus, str) or not re.fullmatch(r'(rtg|qc|vehicle|ship)/[^\x00-\x1f]{1,128}', focus):
        focus = ''
    print('Kit 渲染进程异常退出，保留本次只读采集并尝试恢复一次。画面就绪后可刷新原网页。', flush=True)
    return start_monitor_renderer(args, folder, focus=focus)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stop', action='store_true', help='Stop the local monitor adapter and clear live overlays')
    scene_mode = parser.add_mutually_exclusive_group()
    scene_mode.add_argument('--full', action='store_true', help='Use the original Waisi scene (default)')
    scene_mode.add_argument('--ground', action='store_true', help='Survey ground only on port 8012')
    parser.add_argument('--light', action='store_true', help='Use geometric markers instead of CAD instances')
    parser.add_argument('--fps', type=int, choices=(30, 60),
                        help='Primary WebRTC and motion target (full port: 60, ground: 30)')
    parser.add_argument('--resume', metavar='SESSION', help='Reconnect an orphaned Kit monitor session')
    parser.add_argument('--choose-mqtt', action='store_true',
                        help='Prompt for MQTT environment and port after credentials unless --port is set')
    parser.add_argument('--mqtt-env', choices=tuple(MQTT_ENVIRONMENTS), help='MQTT server and protocol')
    parser.add_argument('--port', type=mqtt_port, help='MQTT port (1-65535)')
    parser.add_argument('--check-roster', action='store_true',
                        help='Check the three HTTPS device lists without connecting to MQTT or Kit')
    parser.add_argument('--check-workers', action='store_true',
                        help='Check IECS getWorker once and print aggregate counts only')
    parser.add_argument('--workers', action='store_true',
                        help='Show 3D UWB workers on the shared monitor with admin-only personnel cards')
    parser.add_argument('--check', action='store_true', help='sample for 10 seconds without Kit')
    parser.add_argument('--block', help='Poll active IECS yards (auto) or just one yard (e.g. 3C)')
    parser.add_argument('--open-viewer', action='store_true')
    args = parser.parse_args()
    if args.block is not None and not re.fullmatch(r'[A-Za-z0-9_-]{1,16}', args.block):
        parser.error('Invalid block')
    if args.block:
        args.block = 'auto' if args.block.lower() == 'auto' else args.block.upper()
    if args.stop:
        for marker in CACHE.glob('*/launched'):
            if not (marker.parent/'stop').exists():
                (marker.parent/'quit-kit').touch()
                (marker.parent/'stop').touch()
                print('Stop requested:', marker.parent.name)
        return 0
    if args.check_roster:
        return 0 if load_rosters(DeviceSubscriptions()) else 1
    if args.check_workers:
        return check_workers(iecs.credentials(), xy)
    if args.workers and args.check:
        parser.error('请使用 --check-workers 单独校验人员定位。')
    try:
        user = os.environ.pop('SMARTPORT_MQTT_USER', '') or input('MQTT 账号：').strip()
        password = os.environ.pop('SMARTPORT_MQTT_PASSWORD', '') or getpass.getpass('MQTT 密码（输入时不显示）：')
        if not user or not password:
            parser.error('MQTT 账号和密码不能为空。')
        environment, port = select_mqtt(args.mqtt_env, args.port, args.choose_mqtt)
    except (KeyboardInterrupt, EOFError):
        print('\n已取消启动，未连接 MQTT。')
        return 1
    print(f'MQTT 已选择{environment.label}  {environment.url(port)}', flush=True)
    if args.open_viewer and not (args.check or args.resume or args.ground):
        with socket.socket() as probe:
            probe.settimeout(1)
            if probe.connect_ex(('127.0.0.1', 8011)) == 0:
                for heartbeat in CACHE.glob('*/kit.json'):
                    try:
                        info = json.loads(heartbeat.read_text(encoding='utf8'))
                        if (time.time()-info['updated'] < 5 and info['stage'] == 'waisi.usda'
                                and info['broker'] == environment.url(port)
                                and info['link'] == 'subscribed' and info.get('block') == args.block
                                and ('workers' in info) == args.workers):
                            print('已打开同一地址和端口的现有监视画面，沿用原采集会话。')
                            webbrowser.open('http://localhost:8011/login')
                            return 0
                    except (OSError, ValueError, KeyError, TypeError):
                        continue
                parser.error('8011 正在使用。切换 MQTT 环境、端口或人员定位选项前，请先停止原监视会话，再重新启动。')
    auth = iecs.credentials() if args.block or args.workers else None
    if auth and not all(part.strip() for part in auth):
        print('IECS 客户端凭据未填完整，船图、堆场库存、任务和人员定位将无法查询。', flush=True)
        if sys.stdin.isatty():
            print('请重新输入 IECS 客户端凭据。再次留空将仅使用 MQTT 实时定位。', flush=True)
            auth = iecs.credentials()
    for key in ('SMARTPORT_IECS_CLIENT_ID', 'SMARTPORT_IECS_CLIENT_SECRET'):
        os.environ.pop(key, None)
    lanes = LaneMap(shapefile_features(ROOT/'doc/map/iecs/lane_vector.shp'), PROJECT,
                    yard=YardClearance.load(ROOT,PROJECT))
    state = State(lanes, clock=time.monotonic)
    try:
        state.roads = {r['rvid']:(r.get('roadname',''),r.get('injunction')=='1')
                       for r,_ in shapefile_features(ROOT/'doc/map/iecs/road_vector.shp')}
    except (OSError, KeyError, ValueError):
        print('道路名称未加载，车辆位置分组将使用场景区域。', flush=True)
    client = client_for(state, user, password, port, environment)
    if args.resume:
        if args.check or len(args.resume) != 16 or any(c not in '0123456789abcdef' for c in args.resume):
            parser.error('Invalid session')
        folder = CACHE / args.resume
        if (not (folder/'launched').exists() or (folder/'stop').exists()
                or time.time()-(folder/'kit.json').stat().st_mtime > 10
                or time.time()-(folder/'state.json').stat().st_mtime < 10):
            parser.error('Expected an active Kit monitor with a stopped adapter')
    else:
        folder = CACHE / secrets.token_hex(8)
        folder.mkdir(parents=True)
    print('Session:', folder, flush=True)
    print('Broker:', state.broker, flush=True)
    if state.subscriptions:
        load_rosters(state.subscriptions)
    stop_yard = threading.Event()
    latest, source = {}, {}
    if auth and all(part.strip() for part in auth) and not args.check:
        threading.Thread(target=poll_fences, args=(auth, xy, latest, stop_yard),
                         name='IECS-Fences', daemon=True).start()
    if args.workers:
        print('已启用 IECS 人员定位，共享画面显示工人模型，管理员可点选查看人员信息。', flush=True)
        latest['workers'] = dict(updated=time.time(), points=[], pending=True)
        threading.Thread(target=poll_workers, args=(auth, xy, latest, stop_yard),
                         daemon=True).start()
    if auth and args.block:
        threading.Thread(target=poll_yard, args=(args.block, auth, latest, stop_yard, folder, source),
                         kwargs={'area_stats': not args.check}, daemon=True).start()
        if not args.check:
            latest['deviceTasks'] = {}
            latest['agentReports'] = True
            threading.Thread(target=poll_reports, args=(auth, folder, xy, stop_yard),
                             name='IECS-Reports', daemon=True).start()
            threading.Thread(target=poll_tasks, args=(auth, folder, source, latest, stop_yard),
                             daemon=True).start()
        if not (args.check or args.ground or args.light):
            threading.Thread(target=poll_vessels, args=(auth, folder, source, stop_yard),
                             daemon=True).start()
    client.loop_start()
    start = time.monotonic()
    last = -5
    launched = bool(args.resume)
    renderer = None
    retried = False
    try:
        while not (folder / 'stop').exists():
            elapsed = time.monotonic()-start
            if not launched and state.login_refused:
                fail_startup(state, folder)
            if state.subscriptions and state.subscriptions.sessions[0].ready:
                with state.mqtt_lock:
                    state.maintain_subscriptions(time.monotonic())
            snap = state.snapshot(time.time())
            if auth and args.block:
                if 'vesselStatus' in source:
                    snap['vesselStatus'] = source['vesselStatus']
                source['snapshot'] = snap
            snap.update(latest)
            if elapsed-last >= 5:
                print(state.link, dict(state.counts), 'objects', len(snap['devices']),
                      'invalid packets', state.rejected, 'subscriptions',
                      f"{sum(s['granted'] for s in snap['streams'].values())}/{len(snap['streams'])}", flush=True)
                if state.connection_error:
                    print(state.connection_error, flush=True)
                last = elapsed
            if args.check:
                if elapsed >= 10:
                    if state.link != 'subscribed' or not snap['devices']:
                        print(startup_error(state), flush=True)
                    for name, item in snap['streams'].items():
                        print(name, item.get('status', 'granted' if item['granted'] else 'unconfirmed'), item['count'])
                    return 0 if (snap['devices'] and state.link=='subscribed' and
                                 all(s['granted'] for s in snap['streams'].values())) else 1
            else:
                if not launched:
                    if snap['devices']:
                        renderer = start_monitor_renderer(args, folder)
                        (folder/'launched').touch()
                        launched = True
                        start = time.monotonic()
                        last = -5
                    elif elapsed > 30:
                        fail_startup(state, folder, '30 秒内未收到实时对象。')
                tmp = folder / 'state.tmp'
                tmp.write_text(json.dumps(snap, allow_nan=False), encoding='utf8')
                try:
                    tmp.replace(folder/'state.json')
                except PermissionError:
                    pass
                if renderer is not None and (code := renderer.poll()) is not None:
                    renderer = recover_monitor_renderer(args, folder, code, retried)
                    if renderer is None:
                        if code and not (folder/'stop').exists():
                            raise SystemExit('Kit 已退出，请检查本次会话的 kit.log。')
                        break
                    retried = True
                heartbeat = folder / 'kit.json'
                if heartbeat.exists():
                    if args.open_viewer:
                        args.open_viewer = False
                        webbrowser.open('http://localhost:%d/login' % (8012 if args.ground else 8011))
                    if time.time()-heartbeat.stat().st_mtime > 60:
                        break
                elif elapsed > 300:
                    raise SystemExit('Kit startup timeout')
            time.sleep(.2)
    finally:
        stop_yard.set()
        stop_clients(state, client)
        (folder/'stop').touch()
        (folder/'state.json').unlink(missing_ok=True)
        (folder/'state.tmp').unlink(missing_ok=True)
        for name in ('agent-report-request.json','agent-report-result.json','agent-report-result.tmp'):
            (folder/name).unlink(missing_ok=True)


if __name__ == '__main__':
    raise SystemExit(main())
