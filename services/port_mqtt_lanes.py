"""Registration for the rendered fleet only. All coordinates are ENU metres."""
from collections import defaultdict, Counter
import math

if __package__:
    from .port_yard_clearance import YardClearance
    from .port_vehicle_path import VehiclePaths
    from .iecs_collision import rectangle, overlap
    from .port_mqtt_bridges import BridgeLanes, bridge_pose
    from .port_mqtt_quay import quay_pose, guard_quay, guard_wheels, stopped_inland, separate_stopped
else:
    from port_yard_clearance import YardClearance
    from port_vehicle_path import VehiclePaths
    from iecs_collision import rectangle, overlap
    from port_mqtt_bridges import BridgeLanes, bridge_pose
    from port_mqtt_quay import quay_pose, guard_quay, guard_wheels, stopped_inland, separate_stopped

# Conservative bounds measured on the Z-up CAD templates, including cab.
SIZE = YardClearance.SIZE
CELL = 25.
GAP = .45
# A stationary OTK can drift about 3 m outside an edge lane.
PARKED_YARD_RADIUS = 3.25
# Only for a footprint already intersecting a surveyed stack. The larger
# search is restricted to the lane directly bordering that stack.
YARD_RECOVERY_RADIUS = 10.
# Adjacent yard lane centres can be 5.7 m apart. Allow continuity across
# their midpoint, but never pull a truck across a full lane on a road ID.
LANE_RADIUS = 2.5
KNOWN_LANE_RADIUS = 3.25
HINT_WINDOW_MS = 2000
# Display only. Brief gaps occur even while the broker remains subscribed.
VEHICLE_HOLD = 6.
MAX_HELD_AGE = 22.


class LaneMap:
    def __init__(self, features, project, *, yard=None):
        self.yard = yard
        self.cells = defaultdict(list)
        self.bridges = BridgeLanes()
        self.yard_lanes = set()
        self.through_lanes = set()
        self.bridge_lanes = set()
        self.public_lanes = set()
        self.road_straights = {}
        physical_edges = set()
        yard_straights = {}
        for properties, parts in features:
            lane = properties['lvid']
            road, number = properties['rvid'], properties['num']
            start, end = properties.get('slnid'), properties.get('elnid')
            if properties.get('dummy') == '2' and start and end:
                physical_edges.add((start, end))
            # Physical yard lanes only, excluding virtual junction connectors.
            if properties.get('lv_fc')=='1' and properties.get('dummy')=='2':
                self.public_lanes.add(lane)
            elif properties.get('lv_fc') == '3' and properties.get('dummy') == '2':
                self.yard_lanes.add(lane)
            elif properties.get('lv_fc')=='2' and properties.get('dummy')=='2':
                self.through_lanes.add(lane)
            elif properties.get('lv_fc')=='5' and properties.get('dummy')=='2':
                self.bridge_lanes.add(lane)
            for part in parts:
                points = [project(pt) for pt in part]
                station = 0.
                for (x,y),(xx,yy) in zip(points,points[1:]):
                    length = math.hypot(xx-x,yy-y)
                    if length < .01:
                        continue
                    a, b = (xx-x)/length, (yy-y)/length
                    if lane in self.yard_lanes and len(parts)==1 and len(points)==2:
                        yard_straights[lane] = start, end, length
                    segment = (x,y,a,b,length,station,lane,road,number)
                    if (len(parts)==1 and len(points)==2 and length>=12. and
                            (lane in self.public_lanes or lane in self.through_lanes or lane in self.bridge_lanes)):
                        self.road_straights[lane] = segment, properties.get('lldid'), properties.get('lv_fc')
                    if properties.get('lv_fc') == '5':
                        self.bridges.add(segment)
                    pad = (13. if lane in self.bridge_lanes else
                           YARD_RECOVERY_RADIUS if lane in self.yard_lanes or lane in self.through_lanes else 8.)
                    for i in range(math.floor((min(x,xx)-pad)/CELL), math.floor((max(x,xx)+pad)/CELL)+1):
                        for j in range(math.floor((min(y,yy)-pad)/CELL), math.floor((max(y,yy)+pad)/CELL)+1):
                            self.cells[i,j].append(segment)
                    station += length
        # The paint follows the physical lane from slnid to elnid. A second
        # edge on the same alignment in reverse means the lane is shared.
        self.yard_spans = {lane: span for lane,(_,_,span) in yard_straights.items()}
        self.directed_yard_spans = {lane: span for lane,(start,end,span) in yard_straights.items()
                                    if start and end and (end,start) not in physical_edges}

    def on_yard_straight(self, pose, row, previous):
        """Require both ends of an already aligned truck on a physical straight."""
        model = row['model']
        span = self.yard_spans.get(pose.get('lane'))
        if model not in ('ITK','OTK') or span is None:
            return False
        if min(pose['station'],span-pose['station']) < SIZE[model][0]/2:
            return False
        # A diagonal heading corroborated by travel is a real steering input.
        if previous and _speed(row) > .2 and not _along_axis(pose['yaw'],row['yaw']):
            dx,dy = row['x']-previous.x, row['y']-previous.y
            if math.hypot(dx,dy) >= .45:
                bearing = math.degrees(math.atan2(dy,dx))
                if abs(_angle(bearing,row['yaw'])) < 6.:
                    return False
        angle = math.radians(pose['yaw'])
        return abs(math.cos(angle)*pose['b']-math.sin(angle)*pose['a']) < 1e-6

    def follow_lane_change(self, match, row, previous, dx, dy, dt):
        """Let a corroborated diagonal traverse parallel yard lanes without snapping."""
        old = previous.pose
        span = self.yard_spans.get(match['lane'])
        if (span is None or old.get('lane') not in self.yard_spans
                or row['model'] not in ('ITK','OTK') or old.get('road') != match.get('road')
                or dt > 1.6 or _speed(row) <= .2 or not .25 <= math.hypot(dx,dy) <= 12.
                or min(match['station'],span-match['station']) < SIZE[row['model']][0]/2):
            return
        a,b = match['a'],match['b']
        forward,side = dx*a+dy*b,dy*a-dx*b
        diagonal = abs(math.degrees(math.atan2(side,abs(forward))))
        bearing = math.degrees(math.atan2(dy,dx))
        if (not 2. <= diagonal <= 30. or abs(_angle(bearing,row['yaw'])) > 3.
                or abs(_angle(match['yaw'],row['yaw'])) < 2.):
            return
        # Require two independent samples going the same way. Ignore lane
        # numbers alone, and release the lock only between actual straights.
        x,y = row['x'],row['y']
        cell = math.floor(x/CELL),math.floor(y/CELL)
        for sx,sy,u,v,length,_,lane,road,_ in self.cells.get(cell,()):
            if (road!=match['road'] or lane==match['lane'] or lane not in self.yard_spans
                    or u*a+v*b<.999 or not 0 <= (x-sx)*u+(y-sy)*v <= length):
                continue
            offset = (sx-match['x'])*(-b)+(sy-match['y'])*a
            cross = (y-match['y'])*a-(x-match['x'])*b
            if not 3. <= abs(offset) <= 8. or not 0. <= cross/offset <= 1.:
                continue
            match['diagonal'] = side
            if side*old.get('diagonal',0.)>0.:
                match.update(x=x,y=y,yaw=row['yaw'],shift=0.)
            return

    def orient_parked_otk(self, pose):
        """Choose the cab end of an accepted straight, never a turn or shared lane."""
        span = self.directed_yard_spans.get(pose.get('lane'))
        if span is None or min(pose['station'],span-pose['station']) < SIZE['OTK'][0]/2:
            return
        forward = math.degrees(math.atan2(pose['b'],pose['a']))
        # Change only the sign of the fitted axis. This preserves the entire
        # clearance-checked footprint, including during alignment after a turn.
        if abs(_angle(pose['yaw'],forward)) > 135.:
            pose.update(yaw=(pose['yaw']+180.)%360., yardHeading=True)

    def match(self, row, road, number, previous=None, *, previous_road=None, confirmed=False):
        x,y = row['x'],row['y']
        theta = math.radians(row['yaw'])
        ux,uy = math.cos(theta),math.sin(theta)
        best = None
        for sx,sy,a,b,length,start,lane,rid,num in self.cells.get((math.floor(x/CELL), math.floor(y/CELL)),()):
            dot = ux*a+uy*b
            explicit = bool(road and number and road == rid and number == num)
            continuing = lane == previous
            # A measured diagonal during a lane change applies equally to
            # parallel candidates on this road, even if the hint lags.
            if abs(dot) < (.87 if explicit or rid == previous_road else .96):
                continue
            t = (x-sx)*a + (y-sy)*b
            if not -.5 <= t <= length+.5:
                continue
            t = min(length,max(0.,t))
            px,py = sx+t*a,sy+t*b
            shift = math.hypot(x-px,y-py)
            if shift > (KNOWN_LANE_RADIUS if explicit or continuing else LANE_RADIUS):
                continue
            # A single changed hint must not win a tie against the tracked
            # lane. Two independent reports can break a near tie. Don't
            # stack both bonuses or an old number will delay a real turn.
            bonus = .25 if rid == road else 0.
            if continuing:
                bonus += .85
            elif explicit and (previous is None or confirmed):
                bonus += 1. if previous is None else 1.3
            score = (shift + 10*(1-abs(dot)) - bonus, not explicit, lane)
            if best is None or score < best[0]:
                sign = 1 if dot >= 0 else -1
                best = score,dict(x=px,y=py,yaw=math.degrees(math.atan2(b*sign,a*sign))%360,
                                  lane=lane,road=rid,number=num,station=start+t,a=a,b=b,shift=round(shift,2),
                                  source='reported' if explicit else 'nearest')
        return best[1] if best else None

    def yard_match(self, row, yaw, hint, previous, *, parked=False):
        """Recover a blocked vehicle along a real straight, at the same station."""
        x,y = row['x'],row['y']
        length,width = SIZE[row['model']]
        theta = math.radians(yaw)
        ux,uy = math.cos(theta),math.sin(theta)
        candidates = {}
        for sx,sy,a,b,span,start,lane,rid,num in self.cells.get((math.floor(x/CELL),math.floor(y/CELL)),()):
            through = lane in self.through_lanes
            if lane not in self.yard_lanes and not through:
                continue
            dot = ux*a+uy*b
            t = (x-sx)*a+(y-sy)*b
            if (not parked and abs(dot)<.985) or not 0<=t<=span:
                continue
            if parked and (abs(b)>=.96 or min(t,span-t)<length/2):
                continue
            explicit = hint.fresh and (hint.road,hint.number)==(rid,num)
            continuing = previous is not None and lane==previous.pose.get('lane')
            offset = abs((x-sx)*b-(y-sy)*a)
            if offset>YARD_RECOVERY_RADIUS:
                continue
            if parked and row['yaw']!=90. and offset>PARKED_YARD_RADIUS:
                continue
            if through:
                # Main streets at the edge of a yard have a wider paved
                # shoulder. Require independent evidence of longitudinal
                # travel before using one, never infer a turn across it.
                if parked or abs(dot)<.996 or min(t,span-t)<length/2:
                    continue
                if not explicit and not continuing:
                    if not previous or not 0<row['timestamp']-previous.stamp<=2500:
                        continue
                    dx,dy = x-previous.x,y-previous.y
                    travel = dx*a+dy*b
                    if travel<.35 or abs(dx*b-dy*a)>.15*travel+.12:
                        continue
            px,py = sx+t*a,sy+t*b
            heading = (math.degrees(math.atan2(b,a))+(180 if dot<0 else 0))%360
            if self.yard.overlaps(px,py,heading,length,width):
                continue
            # Reject skip-lane jumps. Moving one ordinary capture radius
            # back toward the reported position must touch the yard again.
            if offset>KNOWN_LANE_RADIUS:
                fraction = min(1.,(6. if through else KNOWN_LANE_RADIUS)/offset)
                if not self.yard.overlaps(px+(x-px)*fraction,py+(y-py)*fraction,heading,length,width):
                    continue
            if offset>6.5 and not parked and (row['model']!='ITK' or abs(dot)<.996 or min(t,span-t)<length/2):
                continue
            # A verified road can end under the trailer at the entrance.
            # With no evidence, require the entire truck on a unique straight.
            rank = 2 if parked else 0 if continuing else 1 if explicit else 2
            if parked and hint.fresh and not explicit:
                continue
            if rank==2 and (min(t,span-t)<length/2 or (hint.fresh and not parked)):
                continue
            pose = dict(x=px,y=py,yaw=heading,lane=lane,road=rid,number=num,
                        station=start+t,a=a,b=b,shift=round(offset,2),yardHeading=True,
                        source='reported' if explicit else 'nearest',
                        yardGuard='parked' if parked else ('continuity','reported','unique')[rank])
            if lane not in candidates or offset<candidates[lane][1]:
                candidates[lane] = rank,offset,pose
        if candidates:
            best = min(r for r,_,_ in candidates.values())
            choices = [p for r,_,p in candidates.values() if r==best]
            if len(choices)==1:
                return choices[0]

    def guard_yard(self, row, pose, hint, previous):
        """Test the whole post-filter footprint. Leave legal unmatched fixes alone."""
        if not self.yard or pose.get('bridge') or pose.get('quay'):
            return pose
        size = SIZE[row['model']]
        blocked = self.yard.overlaps(pose['x'],pose['y'],pose['yaw'],*size)
        # Do not let the smoothing budget slowly undo an acquired correction
        # while successive raw observations still run through a stack.
        continuing = previous and previous.pose.get('yardGuard') in ('reported','unique','continuity','parked')
        if not blocked and not continuing:
            return pose
        raw_blocked = self.yard.overlaps(row['x'],row['y'],row['yaw'],*size)
        if not raw_blocked:
            if not blocked:
                return pose
            return dict(x=row['x'],y=row['y'],yaw=row['yaw'],yardGuard='raw')
        # Stationary external trucks sometimes send north for the entire
        # stop. Never extend this exception to a turn or a travelling vehicle.
        parked = (row['model']=='OTK' and previous and previous.stationary(row))
        match = self.yard_match(row,row['yaw'],hint,previous,parked=parked)
        if match:
            if not parked and previous and abs(_angle(pose['yaw'],match['yaw']))>135.:
                match['yaw'] = (match['yaw']+180.)%360.
            return match
        if not blocked:
            return pose
        # A bad heading, a junction or an ambiguous road is insufficient
        # evidence to invent a lane or a destination. Preserve the observation.
        return dict(x=row['x'],y=row['y'],yaw=row['yaw'],pin=True,yardGuard='blocked')

    def parked_otk(self, row, old, road, number):
        """Resolve a stationary truck's missing or stale bearing on a yard straight."""
        x, y = row['x'], row['y']
        half = SIZE['OTK'][0] / 2
        candidates = []
        for sx,sy,a,b,length,start,lane,rid,num in self.cells.get((math.floor(x/CELL), math.floor(y/CELL)), ()):
            t = (x-sx)*a + (y-sy)*b
            if not 0 <= t <= length:
                continue
            shift = abs((x-sx)*b - (y-sy)*a)
            if shift > PARKED_YARD_RADIUS:
                continue
            # Both ends must fit one straight. Never infer across a junction.
            if (lane not in self.yard_lanes or min(t, length-t) < half
                    or (row['yaw'] == 90. and abs(b) >= .96)):
                return None
            yaw = math.degrees(math.atan2(b, a)) % 360.
            bearing = row['yaw']
            if old and abs(math.cos(math.radians(old['yaw']-yaw))) >= .87:
                bearing = old['yaw']
            if abs(_angle(bearing, yaw)) > 135.:
                yaw = (yaw+180.) % 360.
            candidates.append((rid, dict(x=sx+t*a, y=sy+t*b, yaw=yaw, lane=lane, number=num,
                                         station=start+t, a=a, b=b, shift=round(shift, 2),
                                         source='nearest', yardHeading=True)))
        if not candidates:
            return None
        rid, first = candidates[0]
        if len(candidates) == 1:
            return first
        # A lane number alone is useful only between parallel lanes of
        # one road. A previous registration wins over a flickering hint.
        if any(r != rid or abs(p['a']*first['a'] + p['b']*first['b']) < .99 for r,p in candidates):
            return None
        for _, pose in candidates:
            if old and pose['lane'] == old.get('lane'):
                return pose
        hinted = [p for _,p in candidates if p['number'] == number and (not road or rid == road)]
        return hinted[0] if len(hinted) == 1 else None


def _angle(a, b):
    return (b-a+180.) % 360. - 180.


def _along_axis(a, b):
    # Reversing and a stale opposite bearing still describe the same axis.
    return abs((b-a+90.) % 180. - 90.) <= 12.


def _speed(row):
    try:
        return min(18., abs(float(row['info']['vehicleSpeed'])))
    except (KeyError, TypeError, ValueError):
        return 8.


class _LaneHint:
    """A monitor observation can be reused by many faster direct fixes."""
    def __init__(self, raw, stamp, previous):
        self.road, self.number = raw[:2]
        self.stamp = raw[2] if len(raw) > 2 else stamp
        self.fresh = bool(self.road and self.number and abs(stamp-self.stamp) <= HINT_WINDOW_MS)
        self.confirmed = False
        if not self.fresh or not previous:
            return
        old = previous.hint
        if not old.fresh:
            return
        gap = self.stamp-old.stamp
        same = self.road == old.road and self.number == old.number
        if gap < 0 or (gap == 0 and not same):
            self.fresh = False
        elif same:
            self.confirmed = old.confirmed if gap == 0 else gap <= HINT_WINDOW_MS


class _Fix:
    """Last accepted measurement and its lane correction, before queue spacing."""
    def __init__(self, row, pose, hint, previous=None):
        self.x, self.y = row['x'], row['y']
        self.stamp = row['timestamp']
        self.source = row['info']['positionSource']
        self.model = row['model']
        self.speed = _speed(row)
        self.rest = (previous.rest if previous and previous.same_stop(row)
                     else self.stamp if self.speed<=.2 else None)
        self.pose = pose
        self.hint = hint
        self.pending = None
        self.votes = previous.votes if previous else (0, 0.)

    def same_stop(self,row):
        return (self.rest is not None and _speed(row)<=.2
                and 0<row['timestamp']-self.stamp<=2500
                and math.hypot(row['x']-self.x,row['y']-self.y)<.25)

    def stationary(self,row):
        return self.same_stop(row) and row['timestamp']-self.rest>=800

    def check_direction(self, row, dx, dy, distance, dt):
        # A single heading glitch must not flip the cab. Conversely an
        # incorrect initial sign must not lock an ITK in reverse forever.
        # Real reversing has travel opposite to the reported cab heading.
        yaw = row['yaw']
        bearing = math.degrees(math.atan2(dy, dx))
        if (self.model == 'ITK' and self.source == row['info']['positionSource'] == 'real_data'
                and dt <= 1.6 and .12 <= distance <= 6. and _speed(row) > .3
                and abs(_angle(yaw, bearing)) <= 27.
                and abs(_angle(self.pose['yaw'], yaw)) > 135.):
            count, travel = self.votes
            self.votes = count+1, travel+distance
            if count+1 < 3 or travel+distance < 2.:
                return
            self.pose = dict(self.pose, yaw=(self.pose['yaw']+180.) % 360.)
        self.votes = (0, 0.)


class FleetTracks:
    """Stabilise lane offsets without advancing a vehicle beyond received fixes."""
    def __init__(self):
        self.tracks = {}
        self.yard = None
        self.spacing = {}
        self.recent = {}
        self.pins = set()
        self.visible = {}
        self.paths = VehiclePaths()

    def render(self, devices, lanes, now):
        """Keep accepted display poses across brief gaps, never feed them back as fixes."""
        old_tracks, old_spacing = self.tracks, self.spacing
        self.update(devices, lanes)
        if now is None:
            self.recent.clear()
        for name, (expires, last) in list(self.recent.items()):
            if now >= expires or now < last['timestamp']/1000 - 1:
                del self.recent[name]
            elif name not in self.tracks:
                # Do not move a queue, advance an outlier vote or restart the
                # timer using a held pose. Preserve the filter for reacquisition.
                info = {k:last['info'][k] for k in ('positionSource','longitude','latitude') if k in last['info']}
                devices.append(dict(last, good=False, info=dict(info, trackingState='held')))
        counts = render_vehicles(devices, self)
        for row in devices:
            if row['kind'] != 'vehicle':
                continue
            name = row['name']
            if row['info'].get('trackingState') == 'held':
                self.tracks[name] = old_tracks[name]
                if name in old_spacing:
                    self.spacing[name] = old_spacing[name]
            elif now is None or row['model'] not in ('ITK','OTK','AIV'):
                self.recent.pop(name, None)
            elif row['display']['poseStamp'] == row['timestamp']:
                expires = min(now + VEHICLE_HOLD, row['timestamp']/1000 + MAX_HELD_AGE)
                last = row.copy()
                last.pop('match', None)
                self.recent[name] = expires, last
        return counts

    def update(self, devices, lanes):
        self.yard = lanes.yard
        current = {}
        for row in devices:
            if row['kind'] != 'vehicle':
                continue
            key = row['name']
            prev = self.tracks.get(key)
            if prev and prev.model != row['model']:
                prev = None
            hint = _LaneHint(row.pop('lane_hint', ('', '')), row['timestamp'], prev)
            pose, state = self._register(row, prev, lanes, hint)
            if pose is not None:
                guard_quay(pose, row, SIZE[row['model']], prev)
                pose = lanes.guard_yard(row,pose,hint,prev)
                if pose.get('yardGuard'):
                    state = None
                if lanes.on_yard_straight(pose, row, prev):
                    pose['yardStraight'] = True
                prev = _Fix(row, pose, hint, prev)
            # Same-position speed updates reuse the fix. Correct the accepted
            # pose here too, before the next observation and deck registration.
            if prev.model == 'OTK' and prev.speed == 0. and prev.stamp == row['timestamp']:
                lanes.orient_parked_otk(prev.pose)
            current[key] = prev
            row['match'] = dict(prev.pose, poseStamp=prev.stamp, poseSource=prev.source)
            if state:
                row['info'] = dict(row['info'], trackingState=state)
        self.tracks = current

    def smooth_spacing(self, vehicles, groups):
        """Bound changes to ITK queue offsets, including on leaving the lane."""
        current = {}
        bounds = {}
        for view in vehicles:
            if view['model'] != 'ITK':
                continue
            name = view['name']
            fix = self.tracks[name]
            base = fix.pose
            x, y = base['x'], base['y']
            if view.get('lane') is not None:
                a, b = view['a'], view['b']
            else:
                angle = math.radians(view['yaw'])
                a, b = math.cos(angle), math.sin(angle)
            delta = (view['x']-x)*a + (view['y']-y)*b
            previous = self.spacing.get(name)
            if previous and fix.stamp >= previous[0]:
                stamp, px, py, ox, oy = previous
                # Project the last applied displacement, not a signed lane
                # number. Adjacent map segments can have opposite directions.
                old = ox*a + oy*b
                travel = (x-px)*a+(y-py)*b
                budget = min(1., 2.5*(fix.stamp-stamp)*.001, .50*abs(travel))
                info = view.get('info',{})
                if (abs(old)>.001 and abs(delta)<.001 and fix.stamp>stamp
                        and view.get('quay') and view.get('lane') and not view.get('changing')
                        and info.get('targetAreaCode')=='ANQU' and info.get('taskType') in ('DSCH','LOAD')
                        and not info.get('trackingState') and fix.speed<=.2
                        and fix.rest is not None and fix.stamp-fix.rest>=800):
                    # A stationary truck could retain several metres of
                    # separation indefinitely after its leader left. Only
                    # unwind toward the observed station on a clear lane.
                    clear = all(other is view or
                                abs(other['station']-view['station']) >
                                .5*(SIZE[view['model']][0]+SIZE[other['model']][0])+GAP+abs(old)
                                for other in groups[view['lane']])
                    if clear:
                        budget = min(.35, .001*(fix.stamp-stamp))
                        view['_queueRecovery'] = True
                delta = max(old-budget, min(old+budget, delta))
                bounds[name] = max(-6., old-max(0.,travel)), min(6., old-min(0.,travel))
                if view.get('_queueRecovery') and abs(delta)<abs(old):
                    low,high = bounds[name]
                    bounds[name] = min(low,delta),max(high,delta)
            view['x'], view['y'] = x+delta*a, y+delta*b
            current[name] = fix.stamp, x, y, delta*a, delta*b
        # A stopped leader cannot donate its share of queue spacing. Let the
        # follower brake to a stop, but never push it through its prior pose.
        # queue_positions already sorted each group by increasing station.
        for group in groups.values():
            if len(group) < 2:
                continue
            for sign in (1, -1):
                leader = None
                for view in reversed(group) if sign == 1 else group:
                    name = view['name']
                    a, b = view['a'], view['b']
                    yaw = math.radians(view['yaw'])
                    if sign*(math.cos(yaw)*a + math.sin(yaw)*b) < .98:
                        leader = None
                        continue
                    if leader and name in bounds:
                        stamp, x, y, ox, oy = current[name]
                        gap = sign*((leader['x']-x)*a + (leader['y']-y)*b)
                        need = .5*(SIZE[view['model']][0]+SIZE[leader['model']][0])+GAP
                        low, high = bounds[name]
                        delta = sign*min(sign*(ox*a+oy*b), gap-need)
                        delta = max(low, min(high, delta))
                        view['x'], view['y'] = x+delta*a, y+delta*b
                        current[name] = stamp, x, y, delta*a, delta*b
                    leader = view
        for view in vehicles:
            if view['model'] != 'ITK':
                continue
            _, _, _, ox, oy = current[view['name']]
            delta = ox*view['a']+oy*view['b'] if 'a' in view else math.hypot(ox,oy)
            if abs(delta) >= .001:
                view['spacing'] = round(delta, 2)
                guard_quay(view, self.tracks[view['name']].pose, SIZE[view['model']], None)
            else:
                view.pop('spacing', None)
        self.spacing = current

    @staticmethod
    def _register(row, prev, lanes, hint):
        x, y, yaw = row['x'], row['y'], row['yaw']
        road, number = hint.road, hint.number
        source, stamp = row['info']['positionSource'], row['timestamp']
        previous_lane = None
        # Geographic heading 0/360 maps to ENU yaw 90. Some parked OTKs
        # report this constantly, even on a NW-SE stack road.
        stopped = row['model'] == 'OTK' and _speed(row) == 0.
        zero_bearing = stopped and yaw == 90.
        if prev:
            if stamp <= prev.stamp:
                return None, 'stale' if stamp < prev.stamp else None
            old = prev.pose
            previous_lane = old.get('lane')
            dx, dy = x-prev.x, y-prev.y
            distance = math.hypot(dx, dy)
            dt = (stamp-prev.stamp) / 1000.
            speed = max(prev.speed, _speed(row))
            if prev.stationary(row):
                if old.get('quay') or abs(_angle(old['yaw'],yaw))>15.:
                    inland = stopped_inland(row,SIZE[row['model']],bool(old.get('quay')))
                    if inland:
                        return inland,None
                if not old.get('quay') and abs(_angle(old['yaw'],yaw))>15.:
                    # A turn during a feed gap can leave the last displayed
                    # cab frozen crosswise after the vehicle has stopped.
                    aligned = quay_pose(row,None)
                    if aligned and aligned['shift']<=3.5 and abs(_angle(old['yaw'],aligned['yaw']))<155.:
                        return aligned,None
            # Other stale headings require two stopped observations. Correct
            # a stranded pose before the stationary filter freezes it again.
            settled = stopped and prev.speed == 0. and distance < .25
            if settled and not old.get('bridge') and not old.get('quay'):
                candidate = lanes.parked_otk(row, old, road, number)
                if candidate and previous_lane in (None, candidate['lane']):
                    off_axis = abs(_angle(old['yaw'], candidate['yaw'])) > 1.
                    cross_error = abs((old['x']-candidate['x'])*candidate['b']
                                      - (old['y']-candidate['y'])*candidate['a'])
                    if not previous_lane or off_axis or cross_error > .3:
                        return candidate, None
            if (distance < (.25 if speed < .5 else .08) and not old.get('changing')
                    and old.get('yardGuard')!='blocked'):
                # Repeated positions often carry different road IDs or GPS
                # bearings. Keep the physical anchor so slow creep accumulates.
                if not prev.same_stop(row):
                    prev.rest = stamp if _speed(row)<=.2 else None
                prev.stamp, prev.source, prev.speed = stamp, source, _speed(row)
                prev.hint = hint
                prev.pending = None
                prev.votes = (0, 0.)
                return None, None
            limit = 1.15 + min(17., 2. + speed*1.3) * dt
            fallback = source == 'monitor_realMsg' and prev.source == 'real_data'
            heading = math.radians(old['yaw'])
            cross = abs(dx*math.sin(heading) - dy*math.cos(heading))
            sideways = cross > max(1.4, .5*distance, 2.*dt*dt)
            # Do not accept an implausible fix just because the same snapshot
            # was consumed multiple times by the render loop.
            if distance > limit or sideways or (fallback and distance > .35):
                p = prev.pending
                if p and stamp <= p[0]:
                    return None, 'pending'
                coherent = (p and source == p[3] and
                            math.hypot(x-p[1],y-p[2]) <= 1. + (stamp-p[0])*.001*min(17.,speed*1.4+3.))
                count = p[4]+1 if coherent else 1
                if count < (4 if distance > limit or sideways else 2):
                    prev.votes = (0, 0.)
                    prev.pending = stamp, x, y, source, count
                    return None, 'pending'
            prev.check_direction(row, dx, dy, distance, dt)
            old = prev.pose
            # GPS drift can point diagonally across a straight even when the
            # reported heading confirms that the cab is still aligned.
            aligned = old.get('yardStraight') and dt <= 2.5 and _along_axis(old['yaw'],yaw)
            if distance >= .45 and not aligned:
                # Choose the nearest end of the axis so reversing is possible.
                bearing = math.degrees(math.atan2(dy,dx)) % 360.
                if abs(_angle(old['yaw'],bearing)) > 90.:
                    bearing = (bearing+180.) % 360.
                if abs(_angle(yaw,bearing)) > 23.:
                    yaw = bearing
            if abs(_angle(old['yaw'],yaw)) > 125. and dt < 2.:
                yaw = (yaw+180.) % 360.
        bridge = lanes.bridges.match(row, road, number, prev.pose if prev else None)
        if bridge:
            match, margin = bridge
            return bridge_pose(match, margin, row, prev), None
        quay = quay_pose(row, prev)
        if quay:
            return quay, 'aligning' if quay.get('changing') else None
        match = lanes.parked_otk(row, prev.pose if prev else None, road, number) if zero_bearing else None
        if match and prev and prev.speed == 0. and previous_lane in (None, match['lane']):
            # Repeated parked fixes have no real transverse motion. Applying
            # the travel-based easing here would feed GPS drift into the pose.
            return match, None
        if not match:
            if not hint.fresh:
                road, number = '', ''
            match = lanes.match(dict(row, yaw=yaw), road, number, previous_lane,
                                previous_road=prev.pose.get('road') if prev else None,
                                confirmed=hint.confirmed and _speed(row) > .3)
        pose = match or dict(x=x,y=y,yaw=yaw)
        if not prev:
            return pose, None

        if match and not zero_bearing:
            lanes.follow_lane_change(match,row,prev,dx,dy,dt)

        # If both fixes belong to this centreline, keep the full projection
        # through small GPS oscillations. Ease real lane changes as before.
        if (old.get('yardStraight') and match and match['lane']==previous_lane
                and match['shift'] <= .75 and lanes.on_yard_straight(match, row, prev)
                and abs(_angle(old['yaw'],match['yaw'])) < .01):
            lateral = (match['x']-old['x'])*match['b']-(match['y']-old['y'])*match['a']
            if abs(lateral) < .01:
                return match, None

        # Rate-limit only the map correction, never the measured translation.
        # This lets a real change of lane pass through while avoiding a jump
        # when a line ends at a junction or a different hint arrives.
        ox, oy = old['x']-prev.x, old['y']-prev.y
        ex, ey = pose['x']-x-ox, pose['y']-y-oy
        correction = math.hypot(ex,ey)
        budget = min(1.15*dt, .30*distance)
        state = None
        if correction > budget:
            pose['x'] = x+ox+ex*budget/correction
            pose['y'] = y+oy+ey*budget/correction
            pose['shift'] = round(math.hypot(pose['x']-x,pose['y']-y),2)
            state = 'aligning'
        change = _angle(old['yaw'],pose['yaw'])
        angle_limit = min(34.*dt, 8.*distance)
        if abs(change) > angle_limit:
            pose['yaw'] = (old['yaw'] + math.copysign(angle_limit,change)) % 360.
        return pose, state


def queue_positions(items):
    """Least-squares spacing along a lane, preserving front-to-back order."""
    # Subtract cumulative half-lengths to convert required gaps to a
    # nondecreasing sequence; merge violating neighbours (isotonic regression).
    items.sort(key=lambda r:(r['station'],r['name']))
    blocks, distances = [], []
    previous = None
    for index, item in enumerate(items):
        half = SIZE[item['model']][0]/2
        distances.append(0 if previous is None else distances[-1]+previous+half+GAP)
        previous = half
        blocks.append((index,1,item['station']-distances[-1]))
        while len(blocks)>1 and blocks[-2][2] > blocks[-1][2]:
            _,n2,v2 = blocks.pop()
            left,n1,v1 = blocks.pop()
            blocks.append((left,n1+n2,(n1*v1+n2*v2)/(n1+n2)))
    for first,count,value in blocks:
        for i in range(first,first+count):
            row = items[i]
            delta = value+distances[i]-row['station']
            if abs(delta) < .001 or abs(delta)>6:
                continue
            row['x'] += delta*row['a']
            row['y'] += delta*row['b']
            row['spacing'] = round(delta,2)


def footprint(row):
    length,width = SIZE[row['model']]
    return rectangle((row['x'],row['y']),row['yaw']+90,length,width)


def conflicts(rows):
    """Sweep the rotated footprints, including across neighbouring lanes."""
    active = []
    for row in sorted(rows,key=lambda r:r['x']):
        active = [(r,shape) for r,shape in active if row['x']-r['x']<18]
        box = footprint(row)
        for other, shape in active:
            if abs(other['y']-row['y'])<18 and overlap(shape,box):
                yield other,row
        active.append((row,box))


def _yield_to_vehicle(view, vehicles, fleet):
    """Use only the last short, observed segment. Never invent a side lane."""
    if (not fleet or view.get('quayEdge') or view.get('wheelClearanceShift')
            or view['info'].get('trackingState') in ('held','stale','pending')):
        return False
    previous = fleet.visible.get(view['name'])
    if not previous:
        return False
    model,stamp,x,y,yaw,observation = previous
    # The first obstructed fix starts a bounded wait. Neither repeated
    # snapshots nor a partially advanced pose can refresh its deadline.
    if model!=view['model'] or not 0<=view['poseStamp']-stamp<=1600:
        return False
    dx,dy,turn = view['x']-x,view['y']-y,_angle(yaw,view['yaw'])
    distance = math.hypot(dx,dy)
    if distance<.02 or distance>7.5 or abs(turn)>35.:
        return False
    nearby = [footprint(other) for other in vehicles if other is not view and not other.get('pin')
              and abs(other['x']-x)<26 and abs(other['y']-y)<26]
    length,width = SIZE[model]
    # Leave a 15 cm buffer on the four sides without changing the CAD.
    def clear(t):
        px,py,angle = x+t*dx,y+t*dy,yaw+t*turn
        if fleet.yard and fleet.yard.overlaps(px,py,angle,length,width):
            return False
        shape = rectangle((px,py),angle+90,length+.30,width+.30)
        return not any(overlap(shape,other) for other in nearby)
    if not clear(0.):
        return False
    low,high = 0.,1.
    if observation!=view['poseStamp']:
        for _ in range(6):
            mid = (low+high)*.5
            if clear(mid):
                low = mid
            else:
                high = mid
    view.update(x=x+low*dx,y=y+low*dy,yaw=(yaw+low*turn)%360,
                clearance=round((1.-low)*distance,2))
    return True


def _resolve_traffic(vehicles, fleet):
    """Brake a closing truck before falling back to an unresolved position."""
    def priority(r):
        # A stale monitor record must not displace a live direct fix.
        return (r.get('info',{}).get('trackingState')!='held',r['good'],
                r.get('poseSource')=='real_data',
                fleet is None or r['name'] not in fleet.pins,
                r.get('source')=='reported',bool(r.get('lane')),-r.get('shift',0),r['name'])

    # Gather conflicts before editing any positions in the sweep. A changed
    # pose has to clear *all* neighbours, so it cannot add a new conflict.
    for a,b in list(conflicts(vehicles)):
        if a.get('pin') or b.get('pin') or not overlap(footprint(a),footprint(b)):
            continue
        first,second = sorted((a,b),key=priority)
        if fleet and first.get('quay') and second.get('quay'):
            def clear(x,y):
                shape = rectangle((x,y),first['yaw']+90,*SIZE[first['model']])
                return not any(overlap(shape,footprint(v)) for v in vehicles
                               if v is not first and not v.get('pin')
                               and abs(v['x']-x)<18 and abs(v['y']-y)<18)
            if separate_stopped(first,second,fleet,clear):
                continue
        if first.get('info',{}).get('trackingState')!='held':
            if _yield_to_vehicle(first,vehicles,fleet) or _yield_to_vehicle(second,vehicles,fleet):
                continue
        first['pin'] = True
        first['pinReason'] = ('held' if first.get('info',{}).get('trackingState')=='held'
                              else 'coincident' if math.hypot(first['x']-second['x'],first['y']-second['y'])<1.5
                              else 'vehicle')
    if fleet is None:
        return
    visible = {}
    for v in vehicles:
        if v.get('pin') or v['info'].get('trackingState')=='held':
            continue
        stamp = fleet.visible[v['name']][1] if v.get('clearance') else v['poseStamp']
        visible[v['name']] = v['model'],stamp,v['x'],v['y'],v['yaw'],v['poseStamp']
    fleet.visible = visible
    fleet.pins = {v['name'] for v in vehicles if v.get('pin')}


def render_vehicles(devices, fleet=None):
    groups = defaultdict(list)
    vehicles = []
    for raw in devices:
        if raw['kind'] != 'vehicle':
            continue
        view = dict(raw)
        if raw.get('info',{}).get('trackingState') == 'held':
            view.update(raw['display'])
            vehicles.append(view)
            continue
        match = view.pop('match',None)
        if match:
            view.update(match)
        if view.get('lane') is not None:
            groups[view['lane']].append(view)
        vehicles.append(view)
    for group in groups.values():
        if len(group)>1:
            queue_positions(group)
    if fleet is not None:
        fleet.smooth_spacing([v for v in vehicles if v.get('info',{}).get('trackingState') != 'held'], groups)
        # Queue offsets run after registration. Give up just the spacing
        # adjustment if it would push either end of a truck across a stack.
        if fleet.yard:
            for view in vehicles:
                if not view.get('spacing') or view['info'].get('trackingState')=='held':
                    continue
                if fleet.yard.overlaps(view['x'],view['y'],view['yaw'],*SIZE[view['model']]):
                    name = view['name']
                    base = fleet.tracks[name].pose
                    view.update(x=base['x'],y=base['y'],yardGuard=base.get('yardGuard','spacing'))
                    view.pop('spacing',None)
                    fleet.spacing.pop(name,None)
    if fleet is not None:
        fleet.paths.apply(vehicles,fleet)
    guard_wheels(vehicles, devices, SIZE)
    _resolve_traffic(vehicles,fleet)
    counts = Counter()
    for raw,view in zip((r for r in devices if r['kind']=='vehicle'),vehicles):
        pose = {k:view[k] for k in ('x','y','yaw','number','shift','spacing','pin','source',
                                    'poseStamp','poseSource','bridge','quay','quayEdge',
                                    'wheelClearanceShift','yardGuard','yardStraight','inlandFix','quaySeparation',
                                    'clearance','pinReason','pathFilter','positionReset') if k in view}
        raw['display'] = pose
        if view.get('yardHeading'):
            pose['yardHeading'] = round((90. - view['yaw']) % 360., 2)
        counts[pose.get('source','unmatched')] += 1
        if pose.get('bridge'):
            counts['bridge'] += 1
        if pose.get('quay'):
            counts['quay'] += 1
        if pose.get('wheelClearanceShift'):
            counts['wheelClearance'] += 1
        if pose.get('yardGuard'):
            counts['yardBlocked' if pose['yardGuard']=='blocked' else 'yardCorrected'] += 1
        state = raw.get('info',{}).get('trackingState')
        if state:
            counts[state] += 1
        if pose.get('spacing'):
            counts['spaced'] += 1
        if pose.get('pin'):
            counts['pin'] += 1
        if pose.get('clearance'):
            counts['yielding'] += 1
    return counts
