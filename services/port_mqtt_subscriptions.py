"""Assign exact per-device topics to bounded, independent MQTT sessions."""
from collections import deque


def device_topics(kind, row):
    """Use identity independently of pose validity. A missing heading is OK."""
    if not isinstance(row, dict) or kind not in ('vehicle', 'rtg', 'qc'):
        return None
    vehicle = kind == 'vehicle'
    name = row.get('vehicleNo' if vehicle else 'machNo')
    if not isinstance(name, (str, int)) or isinstance(name, bool):
        return None
    name = str(name).strip()
    if not name or len(name) > 64 or not name.isprintable() or any(c in name for c in '/+#'):
        return None
    model = str(row.get('vehicleType' if vehicle else 'machType') or kind).upper()
    if vehicle and model in ('ITK', 'AIV', 'OTK'):
        routes = ['real_data/receipt/']
        if model == 'AIV':
            routes.append('vehicle/peripheral_information/')
    elif kind == 'rtg' and model in ('RTG', 'ECH'):
        routes = ['device_state/rtg/request/']
        if model == 'RTG':
            routes.append('plc_data/rtg/')
    elif kind == 'qc' and model == 'QC':
        routes = ['qc_location_escalation/receipt/', 'plc_data/qc/']
    else:
        return None
    return kind + '/' + name, tuple(prefix + name for prefix in routes)


class _Session:
    """SUBSCRIBE acknowledgements and message IDs are scoped to one client."""
    def __init__(self, number, reserved=0):
        self.number = number
        self.used = reserved
        self.client = None
        self.ready = False
        self.pending = {}
        self.waiting = deque()
        self.obsolete = set()


class DeviceSubscriptions:
    """Assign whole devices before subscribing. Never retry a denial on another client."""
    IDLE = 120.
    MAX_DEVICES = 2048
    IN_FLIGHT = 16
    # The production sample stopped accepting filters at exactly 200 per
    # connection. Include the shared filters in the first session's budget.
    TOPIC_BUDGET = 160
    MAX_SESSIONS = 8

    def __init__(self, reserved=0):
        self.sessions = [_Session(1, reserved)]
        self.assignment = {}
        self.devices = {}
        self.registered = set()
        self.vehicle_roster = {}
        self.qc_roster = {}
        self.rtg_roster = set()
        self.monitor_stamps = {}
        self.last_seen = {}
        self.owners = {}
        self.granted = set()
        self.failed = {}
        self.next_check = 0.
        self.dirty = False
        self.start_session = None

    def reset(self, session):
        session.ready = False
        session.pending.clear()
        session.obsolete.clear()
        session.waiting.clear()
        for key, owner in self.assignment.items():
            if owner is session:
                session.waiting.append(key)
                for topic in self.devices[key]:
                    self.granted.discard(topic)
                    self.failed.pop(topic, None)

    def seed(self, kind, directory, now):
        """Install subscriptions, never poses, from a startup HTTPS directory."""
        for name, code in directory.items():
            row = (dict(vehicleNo=name, vehicleType=code) if kind == 'vehicle'
                   else dict(machNo=name))
            entry = device_topics(kind, row)
            if entry is None:
                continue
            key, topics = entry
            if kind == 'vehicle' and str(code).upper() in ('ITK', 'AIV'):
                self.vehicle_roster[key] = str(code).upper()
            if kind == 'qc':
                self.qc_roster[key] = str(code) if str(code) in ('1','2','3') else ''
            if kind == 'rtg' and code == '0':
                self.rtg_roster.add(key)
            if kind == 'rtg' and code != '0':
                topics = topics[:1]
            self._register(key, topics, now)
            self.registered.add(key)

    def _assign(self, key, topics, preferred=None):
        session = preferred
        if session is None or session.used + len(topics) > self.TOPIC_BUDGET:
            session = next((s for s in self.sessions if s.used + len(topics) <= self.TOPIC_BUDGET), None)
        if session is None:
            if len(self.sessions) >= self.MAX_SESSIONS:
                self.failed.update(dict.fromkeys(topics, 'capacity'))
                return
            session = _Session(len(self.sessions) + 1)
            self.sessions.append(session)
        session.used += len(topics)
        session.obsolete.difference_update(topics)
        session.waiting.append(key)
        self.assignment[key] = session
        self.dirty = True

    def _detach(self, key):
        old = self.devices.pop(key)
        session = self.assignment.pop(key, None)
        if session is not None:
            session.used -= len(old)
            session.waiting = deque(k for k in session.waiting if k != key)
            for mid, (group, _) in list(session.pending.items()):
                if group == old:
                    del session.pending[mid]
            # Retire local counters even if the owning connection is offline.
            # _assign cancels this for filters retained on the same session.
            session.obsolete.update(old)
        self.granted.difference_update(old)
        for topic in old:
            self.failed.pop(topic, None)
            del self.owners[topic]
        self.dirty = True
        return session

    def _register(self, key, topics, now):
        old = self.devices.get(key)
        if old != topics:
            previous = self._detach(key) if old else None
            self.devices[key] = topics
            self.owners.update(dict.fromkeys(topics, key))
            self._assign(key, topics, previous)
        self.last_seen[key] = now

    def discover(self, kind, rows, now, stamp):
        for row in rows:
            entry = device_topics(kind, row)
            if entry is None:
                continue
            key, topics = entry
            if key not in self.devices and len(self.devices) >= self.MAX_DEVICES:
                continue
            if stamp <= self.monitor_stamps.get(key, -1):
                continue
            self.monitor_stamps[key] = stamp
            self._register(key, topics, now)

    def pump(self, session, now):
        while session.ready and session.waiting and len(session.pending) < self.IN_FLIGHT:
            key = session.waiting.popleft()
            topics = self.devices[key]
            rc, mid = session.client.subscribe([(topic, 0) for topic in topics])
            if rc:
                self.failed.update(dict.fromkeys(topics, 'send_failed'))
            else:
                session.pending[mid] = (topics, now)

    def acknowledge(self, session, mid, codes, now):
        group = session.pending.pop(mid, None)
        if not group:
            return
        for index, topic in enumerate(group[0]):
            if index >= len(codes):
                self.failed[topic] = 'timeout'
            elif codes[index].is_failure:
                self.failed[topic] = 'rejected'
            else:
                self.granted.add(topic)
        self.pump(session, now)

    def maintain(self, now):
        """Only release temporary devices after both telemetry sources go quiet."""
        if now >= self.next_check:
            self.next_check = now + 1.
            for session in self.sessions:
                for mid, (topics, sent) in list(session.pending.items()):
                    if now-sent >= 15.:
                        del session.pending[mid]
                        self.failed.update(dict.fromkeys(topics, 'timeout'))
                        self.dirty = True
            for key, last in list(self.last_seen.items()):
                if key not in self.registered and now-last >= self.IDLE:
                    self._detach(key)
                    del self.last_seen[key]
                    self.monitor_stamps.pop(key, None)
        if not self.dirty:
            return ()
        self.dirty = False
        if len(self.assignment) < len(self.devices):
            for key, topics in self.devices.items():
                if key not in self.assignment:
                    self._assign(key, topics)
                    if key in self.assignment:
                        for topic in topics:
                            self.failed.pop(topic, None)
        removed = []
        for session in self.sessions:
            if session.obsolete:
                if session.ready:
                    session.client.unsubscribe(list(session.obsolete))
                removed.extend(session.obsolete)
                session.obsolete.clear()
            if session.client is None and session.waiting and self.start_session:
                self.start_session(session)
            self.pump(session, now)
        return removed

    def status(self):
        result = {}
        for topic, key in self.owners.copy().items():
            session = self.assignment.get(key)
            granted = topic in self.granted
            result[topic] = dict(device=key, granted=granted, registered=key in self.registered,
                                 session=session.number if session else None,
                                 status='granted' if granted else self.failed.get(topic, 'pending'))
        return result


class StreamTraffic:
    """One subscription filter, including non-retained packets rejected by parsing."""
    def __init__(self):
        self.buckets = deque(maxlen=6)
        self.last_seen = self.gap_ms = None

    def reset_intervals(self):
        """Never bridge a reconnect, but keep recent payload and cost counters."""
        self.last_seen = self.gap_ms = None
        for bucket in self.buckets:
            bucket[5] = None

    def record(self, now, size, ms):
        second = int(now)
        if not self.buckets or self.buckets[-1][0] != second:
            self.buckets.append([second, 0, 0, 0., 0., None])
        bucket = self.buckets[-1]
        bucket[1] += 1
        bucket[2] += size
        bucket[3] += ms
        bucket[4] = max(bucket[4], ms)
        if self.last_seen is not None:
            # Both times are monotonic callback entry times. Attribute a gap
            # to the second packet even when the first predates the window.
            self.gap_ms = round((now-self.last_seen)*1000)
            if bucket[5] is None or self.gap_ms > bucket[5]:
                bucket[5] = self.gap_ms
        self.last_seen = now

    def summary(self, now):
        """Last observed interval and statistics for the five complete seconds."""
        second = int(now)
        count = size = 0
        busy = peak = 0.
        max_gap = None
        # A snapshot can cover hundreds of filters. Fold each in a single
        # pass without retaining any packet history.
        for when, packets, payload, cost, longest, gap in self.buckets.copy():
            if 1 <= second-when <= 5:
                count += packets
                size += payload
                busy += cost
                peak = max(peak, longest)
                if gap is not None and (max_gap is None or gap > max_gap):
                    max_gap = gap
        result = dict(rate=count/5, kbps=round(size*8/5000, 3),
                      busyMs=round(busy/5, 4), maxMs=round(peak, 3))
        latest = self.gap_ms
        if latest is not None:
            result['gapMs'] = latest
            if max_gap is not None:
                result['maxGapMs'] = max_gap
        return result
