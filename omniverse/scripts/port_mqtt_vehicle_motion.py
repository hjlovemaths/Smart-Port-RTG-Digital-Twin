"""Render vehicle observations at the Kit clock, without predicting past a fix."""

import math

from port_mqtt_vehicle_frame import separate_frame, yard_hit

_DIRECT_WINDOW = .42
_SLOW_WINDOW = 1.05
_SLOW_LIMIT = 3.2
_MARGIN = .08
_MAX_INTERVAL = 1.6


def _turn(a, b):
    return (b - a + 180.) % 360. - 180.


def _steering(row, origin, dx, dy, turn):
    """Endpoint tangents in units of the chord, with the chord itself removed."""
    span = math.hypot(dx, dy)
    if (not .15 < span < 18. or abs(turn) > 60.
            or ('poseStamp' not in row and row.get('pathFilter') != 'steering')
            or row.get('pathFilter') in ('straight', 'rest', 'reacquired', 'gap')
            or row.get('yardHeading') is not None or row.get('deck_alignment')
            or row.get('work_lane') or row.get('bridge') or row.get('quay')
            or row.get('quayEdge') or row.get('obstacleGuard')):
        return None
    mid = origin[2] + .5*turn
    bearing = math.degrees(math.atan2(dy, dx))
    # Use the same cab end on reverse runs. The signed chord handles travel.
    offset = (mid - bearing + 90.) % 180. - 90.
    if abs(offset) > 30.:
        return None
    # A chord through a steady turn bisects its two tangents. Limit departure
    # from that bisector so a noisy short fix cannot induce a counter-turn.
    limit = .12 * abs(turn)
    if span >= 6. and row.get('pathFilter') == 'steering' and abs(turn) < 3.:
        # Allow a shallow S on a confirmed lane change between parallel headings.
        limit = min(10., .8*span)
    elif abs(turn) < .15:
        return None
    bias = max(-limit, min(limit, offset))
    # Circular cubic Bezier handle length = chord / (3 cos²(turn/4)).
    scale = 1. / math.cos(math.radians(turn)*.25)**2
    first, last = math.radians(bias-.5*turn), math.radians(bias+.5*turn)
    return (mid-bias, scale*math.cos(first)-1., scale*math.sin(first),
            scale*math.cos(last)-1., scale*math.sin(last))


def _slope(steer, p):
    _, x0, y0, x1, y1 = steer
    a, b = (1.-p)*(1.-3.*p), p*(3.*p-2.)
    return 1.+a*x0+b*x1, a*y0+b*y1


def _tangent(dx, dy, steer, progress):
    if not steer:
        return dx, dy
    along, cross = _slope(steer, progress)
    return dx*along-dy*cross, dy*along+dx*cross


class _Track:
    __slots__ = ('seen', 'stamp', 'target', 'source', 'suspect', 'row',
                 'start', 'duration', 'origin', 'delta', 'bend', 'coast',
                 'period', 'arrival', 'window', 'blocked', 'safe', 'checked', 'curve', 'yielded', 'steer')

    def __init__(self, row, now, target, stamp, source):
        self.seen = now
        self.target = target
        self.stamp = stamp
        self.source = source
        self.suspect = None
        self.period = None
        self.arrival = now
        self.window = 0.
        self.row = row
        self.blocked = False
        self.yielded = False

    def observe(self, now, stamp, source, filtered, slow=False):
        if not filtered or source != self.source or self.stamp is None or stamp is None:
            self.period, self.arrival, self.window = None, now, 0.
        elif stamp > self.stamp:
            # Only distinct, accepted poses advance either clock. The source
            # cadence and gaps as seen by Kit can differ even for a steady GPS.
            interval = (stamp-self.stamp) / 1000.
            gap = now-self.arrival
            self.arrival = now
            if slow:
                # Sharded monitor batches can be timestamped 1 s apart
                # while reaching Kit 1.5–3 s apart. Budget from the actual
                # per-vehicle gap, not from the collector's 5 Hz snapshots.
                if gap > 5. or interval >= 8.:
                    self.period, self.window = None, 0.
                    return
                reserve = min(_SLOW_LIMIT, gap+.22) if gap > _SLOW_WINDOW else 0.
                self.window = max(0., self.window-.18*gap, reserve)
                if interval > _MAX_INTERVAL:
                    self.period = None
                    return
            elif max(interval, gap) > _MAX_INTERVAL:
                self.period, self.window = None, 0.
                return
            else:
                # Direct feeds release 150 ms of buffer per second once
                # arrivals are regular again.
                window = min(1.5, gap+_MARGIN) if gap > _DIRECT_WINDOW else 0.
                self.window = max(self.window-.15*gap, window)
            if self.period is None:
                self.period = interval
            else:
                self.period += .25*(interval-self.period)

    def move(self, now, duration, origin, target, continuing, window=0.):
        if continuing and (self.blocked or self.yielded):
            # Try a newly reported route from rest. Keep the original
            # deadline so a stream of fixes cannot strand the display.
            duration = min(duration, max(.001, self.start+self.duration-now))
            continuing, window = False, 0.
        self.blocked, self.safe, self.checked = False, origin, 0.
        self.yielded = False
        self.curve = None
        dx, dy = target[0] - origin[0], target[1] - origin[1]
        length2 = dx*dx + dy*dy
        turn = _turn(origin[2], target[2])
        steer = _steering(self.row, origin, dx, dy, turn)
        # A longer window eases off near the fix. Preserve the usual initial
        # speed as far as the monotone cubic allows, even after a short gap.
        nominal = max(duration, (self.period or 0.)+_MARGIN)
        coast = min(1., max(0., window/nominal-1.))
        duration = max(duration, window)
        bend = coast
        if continuing and length2 > 1e-6:
            # Project the previous velocity. The cubic's endpoint slopes
            # are 1+bend in [0,2] and 1-coast in [0,1], keeping it monotone.
            t = min(1., max(0., (now - self.start) / self.duration))
            rate = (1. + self.bend*(1.-t)*(1.-3.*t) + self.coast*t*(2.-3.*t)) / self.duration
            # A new fix can arrive mid-corner. Match the actual tangents
            # here, not the angle between the two straight chords.
            vx, vy = _tangent(self.delta[0], self.delta[1], self.steer, self._progress(t))
            ux, uy = _tangent(dx, dy, steer, 0.)
            ratio = (vx*ux + vy*uy) * rate * duration / (ux*ux + uy*uy)
            bend = max(-1., min(1., ratio - 1.))
        self.origin = origin
        self.delta = (dx, dy, turn)
        self.start, self.duration, self.bend, self.coast = now, duration, bend, coast
        self.steer = steer

    def _progress(self,t):
        return t + t*(1.-t)*(self.bend*(1.-t) + self.coast*t)

    def interpolate(self, t):
        x0, y0, yaw0 = self.origin
        dx, dy, turn = self.delta
        p = self._progress(t)
        x, y = x0 + dx*p, y0 + dy*p
        yaw = (yaw0 + turn*p) % 360.
        if self.steer and 0. < p < 1.:
            axis, a0, b0, a1, b1 = self.steer
            along = p*(1.-p)*((1.-p)*a0-p*a1)
            side = p*(1.-p)*((1.-p)*b0-p*b1)
            x, y = x+dx*along-dy*side, y+dy*along+dx*side
            u, v = _slope(self.steer,p)
            yaw = (axis+math.degrees(math.atan2(v,u))) % 360.
        if self.curve:
            # Clearance offsets have zero slope at both joins.
            k = 16.*p*p*(1.-p)*(1.-p)
            x,y = x+k*self.curve[0],y+k*self.curve[1]
        edge = self.row.get('quayEdge')
        if edge:
            # Check the rotated body at this frame, including the trailer.
            nx,ny,limit,half_length,half_width = edge
            angle = math.radians(yaw)
            a,b = math.cos(angle),math.sin(angle)
            extent = half_length*abs(nx*a+ny*b) + half_width*abs(ny*a-nx*b)
            excess = max(0., nx*x+ny*y+extent-limit)
            x, y = x-excess*nx, y-excess*ny
        return x, y, yaw

    def clear_turn(self,yard):
        """Use the least bow needed to clear a clipped stack corner."""
        dx,dy,turn = self.delta
        span = math.hypot(dx,dy)
        if (not 3.<=span<=18. or not 6.<=abs(turn)<=60. or self.row.get('quayEdge')
                or self.row.get('bridge') or self.row.get('quay')):
            return
        size = yard.SIZE[self.row['model']]
        count = math.ceil((span+math.radians(abs(turn))*math.hypot(*size)/2)*3.)
        def clear():
            return all(not yard_hit(yard,self.row,self.interpolate(i/count))
                       for i in range(1,count))
        # A late heading near a corner can bend the fitted arc into a stack.
        # If necessary, retry the shorter chord within the same clearance budget.
        fitted = self.steer
        for attempt in ((fitted, None) if fitted else (None,)):
            self.steer, self.curve = attempt, None
            if clear():
                return
            sign = math.copysign(1.,turn)
            for offset in (.35,.7,1.05,1.4):
                if offset>span*.16:
                    break
                for side in (sign,-sign):
                    self.curve = (side*offset*dy/span,-side*offset*dx/span)
                    if clear():
                        return
        self.curve, self.steer = None, fitted

    def yard_pose(self, yard, t):
        if self.blocked:
            return self.safe
        length,width = yard.SIZE.get(self.row['model'], (14., 2.8))
        pose = self.interpolate(t)
        # A slow frame can jump past a corner. Subdivide long steps on
        # the actual eased path, including the arc swept by the trailer.
        dt = t-self.checked
        travel = math.hypot(pose[0]-self.safe[0],pose[1]-self.safe[1])
        turn = max(abs(self.delta[2])*dt, abs(_turn(self.safe[2],pose[2])))
        if self.steer and abs(self.delta[2]) < 3.:
            # A lane change can sweep both ends even with zero net yaw.
            bias = abs(self.origin[2]+.5*self.delta[2]-self.steer[0])
            turn = max(turn, 6.*bias*(self._progress(t)-self._progress(self.checked)))
        if travel > .5 or turn > 3.:
            steps = math.ceil(travel + math.radians(turn)*math.hypot(length,width)/2)
            for i in range(1,steps):
                sample = self.interpolate(self.checked+dt*i/steps)
                if yard_hit(yard,self.row,sample):
                    self.blocked = True
                    return self.safe
        if yard_hit(yard,self.row,pose):
            self.blocked = True
            return self.safe
        self.safe, self.checked = pose,t
        return pose


class VehicleMotion:
    """Keep the raw target separate from the displayed row shared with the camera.

    Call step before processing a new batch and push once per visible vehicle.
    Repeated observations rebind the camera row without restarting the motion.
    """
    def __init__(self, yard=None):
        self.yard = yard
        self._tracks = {}
        self._moving = {}

    def __len__(self):
        return len(self._moving)

    def moving(self, key):
        return key in self._moving

    def pop(self, key, default=None):
        self._tracks.pop(key, None)
        return self._moving.pop(key, default)

    def push(self, key, row, prev, now):
        target = row['x'], row['y'], row['yaw']
        info = row.get('info', {})
        source = row.get('poseSource', info.get('positionSource'))
        stamp = row.get('poseStamp', row.get('timestamp'))
        filtered = 'poseStamp' in row
        slow = row['model'] == 'OTK' or source == 'monitor_realMsg'
        track = self._tracks.get(key)
        # A validated 1 Hz external or monitor feed may arrive without any
        # intermediate snapshots. Keep the shorter lifecycle for raw feeds.
        lifetime = _MAX_INTERVAL if filtered else .65
        if (not prev or track is None or not 0 < now-track.seen <= lifetime
                or prev.get('model') != row['model'] or prev.get('pin') or row.get('pin')
                or (row.get('positionReset') and not row.get('obstacleGuard'))):
            self._moving.pop(key, None)
            self._tracks[key] = _Track(row, now, target, stamp, source)
            return

        gap = now - track.seen
        track.row, track.seen = row, now
        origin = prev['x'], prev['y'], prev['yaw']
        moving = key in self._moving
        # A gantry can move underneath the last accepted pose between two
        # telemetry ticks. Never reuse that origin as a safe waiting point.
        if getattr(self.yard,'cranes',None) and yard_hit(self.yard,row,origin):
            self._moving.pop(key,None)
            self._tracks[key] = _Track(row,now,target,stamp,source)
            return
        if stamp is not None and track.stamp is not None and stamp < track.stamp:
            row['x'], row['y'], row['yaw'] = origin
            return
        speed = info.get('vehicleSpeed')
        sparse_truck = slow and row['model'] in ('ITK', 'OTK')
        track.observe(now, stamp, source, filtered, sparse_truck)
        stopped = (filtered and (not slow or sparse_truck) and stamp == row.get('timestamp')
                   and isinstance(speed, (int, float)) and abs(speed) <= .2)
        if stopped:
            track.period, track.window = None, 0.
        if target == track.target:
            if moving:
                # A fresh zero-speed sample can confirm the same endpoint.
                # Release the buffer once, without restarting on duplicates.
                if stopped and stamp != track.stamp:
                    finish = max(_DIRECT_WINDOW, math.hypot(target[0]-origin[0], target[1]-origin[1])/16.)
                    if now+finish < track.start+track.duration:
                        track.move(now, finish, origin, target, True)
                row['x'], row['y'], row['yaw'] = origin
            track.suspect = None
            track.stamp, track.source = stamp, source
            return

        # Require a second distinct observation before moving to a remote fix.
        distance = math.hypot(target[0]-track.target[0], target[1]-track.target[1])
        turn = abs(_turn(track.target[2], target[2]))
        if not filtered and stamp is not None and track.stamp is not None:
            if (turn > 60. or distance > (15. if slow else 8.)
                    or (source != track.source and distance > 4.)):
                pending = track.suspect
                if pending and stamp <= pending[3]:
                    row['x'], row['y'], row['yaw'] = origin
                    return
                if (not pending or math.hypot(pending[0]-target[0], pending[1]-target[1]) > (16. if slow else 8.)
                        or abs(_turn(pending[2], target[2])) > 60.):
                    track.suspect = (*target, stamp)
                    row['x'], row['y'], row['yaw'] = origin
                    return

        sample_gap = (stamp-track.stamp)*.001 if stamp is not None and track.stamp is not None else 0.
        track.target, track.source, track.stamp = target, source, stamp
        track.suspect = None
        jump = (30. if slow else 18.) if filtered else (15. if slow else 8.)
        transverse = False
        if filtered and self.yard is not None and not (row.get('deck_alignment') or row.get('work_lane')):
            # A registration jump across the truck's axis is not a valid
            # steering manoeuvre. Do not animate a sideways traverse.
            mid = math.radians(origin[2]+.5*_turn(origin[2],target[2]))
            dx,dy = target[0]-origin[0],target[1]-origin[1]
            side = abs(dy*math.cos(mid)-dx*math.sin(mid))
            if side>max(.42,.5*math.hypot(dx,dy)) and turn<25.:
                row['pathFilter'] = 'reacquired'
                transverse = True
        # Fill longer telemetry gaps only along a credible, unobstructed
        # forward or reverse run. Never animate a jump across the port.
        recovery = False
        if (filtered and self.yard and jump<distance<=45. and turn<20.
                and isinstance(speed,(float,int)) and abs(speed)>.5 and sample_gap>1.
                and distance<=max(12.,abs(speed)*1.6)*sample_gap):
            dx,dy = target[0]-origin[0],target[1]-origin[1]
            angle = math.radians(origin[2])
            n = math.ceil(math.hypot(dx,dy))
            if (abs(dy*math.cos(angle)-dx*math.sin(angle))<.18*distance and
                    not any(yard_hit(self.yard,row,(origin[0]+dx*i/n,origin[1]+dy*i/n,
                            origin[2]+_turn(origin[2],target[2])*i/n)) for i in range(1,n))):
                recovery = True
                row['pathFilter'] = 'gap'
        if turn > 60. or (distance > jump and not recovery) or target == origin:
            track.window = 0.
            self._moving.pop(key, None)
            return
        # At ~5 Hz, two sample periods absorb one missing fix and arrival
        # jitter. External trucks and the monitor feed deliver ~1 Hz fixes.
        duration = (_SLOW_WINDOW if slow else _DIRECT_WINDOW) if stamp is not None else min(.25, max(.10, gap))
        if filtered:
            if track.period is not None:
                duration = max(duration, min(1.45 if slow else .75, track.period+_MARGIN))
            # The adapter has already confirmed these observations. Ease a
            # short outage back into motion instead of snapping across it.
            duration = max(duration, min(2.8 if recovery else 1.8,
                                         math.hypot(target[0]-origin[0], target[1]-origin[1])/16.))
        window = track.window if turn < 10. else 0.
        if slow:
            # A confirmed reversal after reaching the previous stop starts
            # a new run. Do not spread it over the preceding dwell time.
            if window and sparse_truck and not moving and hasattr(track, 'delta'):
                u, v, _ = track.delta
                dx, dy = target[0]-origin[0], target[1]-origin[1]
                prior, span = math.hypot(u,v), math.hypot(dx,dy)
                if min(prior, span) > .5 and u*dx+v*dy < -.95*prior*span:
                    window = track.window = 0.
            if (not sparse_truck or not isinstance(speed, (float, int)) or abs(speed) <= .2 or transverse
                    or row.get('work_lane') or row.get('deck_alignment') or row.get('clearance')
                    or info.get('trackingState') in ('held','pending','stale')):
                window = 0.
            # Don't brake almost to rest at every sparse fix. Keep the
            # endpoint slope at least 70% of the mean for a steady run.
            duration = max(duration, window/1.3)
        track.move(now, duration, origin, target, moving, window)
        if transverse:
            # Wait out the ordinary sample window. A newer observation can
            # replace an implausible lateral jump before it is displayed.
            track.blocked = True
        elif self.yard is not None:
            track.clear_turn(self.yard)
        self._moving[key] = track
        row['x'], row['y'], row['yaw'] = origin

    def _frame(self,poses):
        if self.yard is not None:
            separate_frame(self._tracks,self._moving,poses,self.yard)
        for key,pose in poses.items():
            yield key,self._tracks[key].row,*pose

    def settle(self):
        # A newly visible vehicle may have appeared in an older animation.
        return self._frame({})

    def step(self, now):
        done = []
        poses = {}
        for key, track in self._moving.items():
            t = max(0., (now - track.start) / track.duration)
            if t >= 1.:
                # The layer already validated the observation. If the chord
                # cut through a stack, resume at the fix without drawing it.
                x, y, yaw = track.target
                done.append(key)
            elif self.yard is not None:
                x, y, yaw = track.yard_pose(self.yard,t)
            else:
                x, y, yaw = track.interpolate(t)
            poses[key] = x,y,yaw
        for key in done:
            del self._moving[key]
        yield from self._frame(poses)
