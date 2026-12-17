"""Traffic control for the surveyed AGVs. World poses are (x, y, z, yaw in radians).

The parking AGV's origin is at its centre, unlike the offset trailer reference
used by the IECS truck controller. No USD or simulation-clock dependency here.
"""
from dataclasses import dataclass
from itertools import combinations
from math import ceil, cos, hypot, isfinite, remainder, sin, sqrt, tau


BODY_HALF_LENGTH = 13.7 / 2
BODY_HALF_WIDTH = 3.06 / 2
BODY_REACH = hypot(BODY_HALF_LENGTH, BODY_HALF_WIDTH)
FOLLOW_DISTANCE = 2 * BODY_HALF_LENGTH + 5.
HORIZON = 45.
STRIDE = 2.
DETOUR_LEAD = 50.
ACCEL = 1.2
BRAKING = 1.5
EPS = 1e-7
OBSTRUCTION = '前车或障碍物占用'
DEPARTURE = '等待同车道远端车辆发车'


def truck_envelope(pose):
    x, y, _, heading = pose
    return x, y, cos(heading), sin(heading)


def _overlap(a, b):
    """Separating axes of two identical oriented body rectangles."""
    x, y, ax, ay = a
    u, v, bx, by = b
    dx, dy = u - x, v - y
    if dx*dx + dy*dy > 4 * BODY_REACH**2:
        return False
    parallel = 1. + abs(ax*bx + ay*by)
    cross = abs(ax*by - ay*bx)
    length = BODY_HALF_LENGTH * parallel + BODY_HALF_WIDTH * cross
    width = BODY_HALF_WIDTH * parallel + BODY_HALF_LENGTH * cross
    return (abs(dx*ax + dy*ay) < length and abs(dx*bx + dy*by) < length
            and abs(dx*ay - dy*ax) < width and abs(dx*by - dy*bx) < width)


def can_place(pose, obstacles):
    """Check a deck pose against already transformed AGV envelopes."""
    body = truck_envelope(pose)
    return not any(_overlap(body, other) for other in obstacles)


def blocked(a, b):
    """Whether two envelopes intersect or the first follows too closely."""
    x, y, ax, ay = a
    u, v, bx, by = b
    dx, dy = u - x, v - y
    return (_overlap(a, b) or
            (ax*bx + ay*by > .96 and 0. < dx*ax + dy*ay < FOLLOW_DISTANCE
             and abs(dx*ay - dy*ax) < 2 * BODY_HALF_WIDTH))


@dataclass
class AivState:
    pose: tuple
    route: object = None
    distance: float = 0.
    speed: float = 0.
    reason: str = ''
    blocker: str = ''
    wait_seconds: float = 0.
    retry_at: float = 0.

    @property
    def waiting(self):
        return f'{self.reason}（{self.blocker}）' if self.blocker else ''

    @property
    def remaining(self):
        return max(0., self.route.length - self.distance) if self.route is not None else 0.

    @property
    def arrived(self):
        return self.route is not None and self.remaining <= EPS


@dataclass(frozen=True)
class DetourRequest:
    key: str
    blocker: str
    pose: tuple
    obstacle: tuple
    reason: str


def _cycles(edges):
    """Each stopped vehicle waits for one immediate blocker."""
    seen = set()
    for key in edges:
        path = {}
        while key in edges and key not in seen:
            seen.add(key)
            path[key] = len(path)
            key = edges[key]
        if key in path:
            yield tuple(path)[path[key]:]


def _preview(state):
    length = min(state.remaining, HORIZON)
    shape = [(0., truck_envelope(state.pose))]
    for i in range(1, ceil(length / STRIDE) + 1):
        offset = min(i * STRIDE, length)
        shape.append((offset, truck_envelope(state.route.pose(state.distance + offset))))
    return shape


def _crossing(first, second):
    """Projected body conflict intervals on each approach. Ignore common lanes."""
    lo = other_lo = float('inf')
    hi = other_hi = -1.
    for s, a in first:
        for t, b in second:
            dx, dy = a[0] - b[0], a[1] - b[1]
            if abs(dx) > 2*BODY_REACH or abs(dy) > 2*BODY_REACH:
                continue
            if (a[2]*b[2] + a[3]*b[3] > .99 and
                    abs(dx*a[3] - dy*a[2]) < .5 and abs(dx*b[3] - dy*b[2]) < .5):
                continue
            if _overlap(a, b):
                lo, hi = min(lo, s), max(hi, s)
                other_lo, other_hi = min(other_lo, t), max(other_hi, t)
    if hi >= 0.:
        return (lo, hi), (other_lo, other_hi)


class AivTraffic:
    """Rolling right-of-way reservations and bounded acceleration per AGV."""
    def __init__(self, speed_mps=6.):
        if not isfinite(speed_mps) or speed_mps <= 0.:
            raise ValueError('AIV 行驶速度必须为正数')
        self.speed_mps = speed_mps
        self.vehicles = {}
        self.reservations = {}
        self.deadlocks = ()
        self.time = 0.
        self._next_check = 0.
        self._limits = {}
        self._priority = {}
        self._departures = {}

    def add(self, key, pose):
        if key in self.vehicles:
            raise ValueError(f'AIV 编号重复：{key}')
        if not can_place(pose, (truck_envelope(v.pose) for v in self.vehicles.values())):
            raise ValueError(f'AIV 起点已占用：{key}')
        self.vehicles[key] = AivState(tuple(pose))
        self._next_check = 0.
        return self.vehicles[key]

    def _release(self, key):
        self.reservations = {pair: owner for pair, owner in self.reservations.items() if key not in pair}
        self.deadlocks = tuple(group for group in self.deadlocks if key not in group)
        self._priority.pop(key, None)
        self._departures = {pair: at for pair, at in self._departures.items() if key not in pair}
        self._next_check = 0.

    def remove(self, key):
        self._release(key)
        del self.vehicles[key]

    def stop(self, key):
        self._release(key)
        self.vehicles[key] = AivState(self.vehicles[key].pose)

    def assign(self, key, route):
        current = self.vehicles[key]
        start = route.pose(0.)
        if (not isfinite(route.length) or route.length <= EPS
                or hypot(start[0]-current.pose[0], start[1]-current.pose[1]) > .05):
            raise ValueError(f'{key} 规划起点与当前位置不一致或路线无效')
        self._release(key)
        self.vehicles[key] = AivState(current.pose, route, speed=current.speed)
        for other, state in self.vehicles.items():
            if other == key or state.remaining <= EPS:
                continue
            self._sequence(key, other)
            self._sequence(other, key)
        return self.vehicles[key]

    def _sequence(self, rear, front):
        """A stop on a shared final lane must stay vacant for through traffic."""
        leader, follower = self.vehicles[front], self.vehicles[rear]
        if follower.distance > EPS:
            return
        # Do not hold an AGV that is already leading in single file.
        lead = truck_envelope(leader.pose)
        tail = truck_envelope(follower.pose)
        dx, dy = tail[0] - lead[0], tail[1] - lead[1]
        if (lead[2]*tail[2] + lead[3]*tail[3] > .99 and dx*lead[2] + dy*lead[3] > 0.
                and abs(dx*lead[3] - dy*lead[2]) < 2 * BODY_HALF_WIDTH):
            return
        target = follower.route.pose(follower.route.length)
        x, y, ax, ay = truck_envelope(target)
        u, v, bx, by = truck_envelope(leader.route.pose(leader.route.length))
        gap = (u - x)*ax + (v - y)*ay
        if (ax*bx + ay*by > .99 and gap > 0. and abs((u - x)*ay - (v - y)*ax) < 1.
                and gap < leader.remaining and
                _overlap((x, y, ax, ay), truck_envelope(leader.route.pose(leader.route.length - gap)))):
            self._departures[rear, front] = max(
                2 * FOLLOW_DISTANCE, leader.route.length - gap - follower.route.length + FOLLOW_DISTANCE)

    def _reserve(self, active, bodies):
        limits = {}
        for (rear, front), distance in self._departures.items():
            if active[front].distance < distance and active[rear].distance <= EPS:
                limits[rear] = (0., front, DEPARTURE)
        paths = {key: _preview(state) for key, state in active.items() if key not in limits}
        # First check the way out. A queue downstream of the junction must
        # not take priority over vehicles that can clear the intersection.
        for key, path in paths.items():
            state = active[key]
            x, y, ax, ay = bodies[key]
            nearby = [(other, b) for other, b in bodies.items() if other != key
                      and hypot(b[0]-x, b[1]-y) <= DETOUR_LEAD + FOLLOW_DISTANCE]
            # Leave room to change lanes around a parked vehicle, unless the
            # requested stop or an earlier turn takes us clear of its position.
            for other, body in nearby:
                u, v, bx, by = body
                along = (u-x)*ax + (v-y)*ay
                if (other not in active and ax*bx + ay*by > .99 and 0. < along < state.remaining
                        and abs((u-x)*ay - (v-y)*ax) < 2 * BODY_HALF_WIDTH
                        and _overlap(truck_envelope(state.route.pose(state.distance + along)), body)):
                    stop = max(0., along - DETOUR_LEAD)
                    if key not in limits or stop < limits[key][0]:
                        limits[key] = (stop, other, OBSTRUCTION)
            for offset, body in path[1:]:
                if key in limits and offset >= limits[key][0]:
                    break
                blocker = next((other for other, b in nearby if blocked(body, b)), None)
                if blocker is not None:
                    limits[key] = (offset, blocker, OBSTRUCTION)
                    break
        road_limits = limits.copy()
        owners = {}
        for a, b in combinations(sorted(paths), 2):
            pa, pb = bodies[a], bodies[b]
            if hypot(pa[0]-pb[0], pa[1]-pb[1]) > 2 * (HORIZON + BODY_REACH):
                continue
            crossing = _crossing(paths[a], paths[b])
            if not crossing:
                continue
            # Opposite routes committed to the same straight segment have no
            # safe winner. Hold both while there is still space for a detour.
            if (pa[2]*pb[2] + pa[3]*pb[3] < -.995 and
                    blocked(paths[a][-1][1], pb) and blocked(paths[b][-1][1], pa)):
                limits[a] = (0., b, OBSTRUCTION)
                limits[b] = (0., a, OBSTRUCTION)
                continue
            bounds = {a: crossing[0], b: crossing[1]}
            previous = self.reservations.get((a, b))

            def priority(key):
                lo, hi = bounds[key]
                limit = road_limits.get(key, (float('inf'),))[0]
                congested = limit <= hi + STRIDE
                state = active[key]
                held = state.blocker in (a, b) and state.reason == OBSTRUCTION
                # Keep the owner until the tail clears. Age the queue when
                # allocating a fresh reservation, with stable tie-breaking.
                return (held, lo > 0., congested, self._priority.get(key, 0.) <= self.time,
                        key != previous, lo / self.speed_mps - active[key].wait_seconds, key)

            owner = owners[a, b] = min((a, b), key=priority)
            other = b if owner == a else a
            stop = max(0., bounds[other][0] - STRIDE - BODY_REACH)
            if other not in limits or stop < limits[other][0]:
                limits[other] = (stop, owner, '路口或并道让行')
        self.reservations = owners
        self._limits = {key: (active[key].distance + room, blocker, reason)
                        for key, (room, blocker, reason) in limits.items()}
        self._next_check = self.time + .2

    def _move(self, key, state, bodies, dt):
        stop, blocker, reason = self._limits.get(key, (state.route.length, '', ''))
        room = min(state.remaining, max(0., stop - state.distance))
        speed = min(self.speed_mps, state.route.speed(state.distance), state.speed + ACCEL*dt,
                    sqrt(2.*BRAKING*room))
        travel = min(room, (state.speed + speed)*.5*dt)
        if travel > EPS:
            end = state.route.pose(state.distance + travel)
            swept = travel + BODY_REACH * abs(remainder(end[3] - state.pose[3], tau))
            count = ceil(swept / .3)
            for i in range(1, count + 1):
                sample = end if i == count else state.route.pose(state.distance + travel*i/count)
                body = truck_envelope(sample)
                obstacle = next((other for other, b in bodies.items() if other != key and blocked(body, b)), None)
                if obstacle is not None:
                    blocker, reason = obstacle, OBSTRUCTION
                    break
            else:
                state.distance += travel
                state.pose = end
                bodies[key] = body
                state.speed = 0. if state.arrived else speed
                state.reason = state.blocker = ''
                state.wait_seconds = 0.
                if state.arrived:
                    self._release(key)
                return
        state.speed = 0.
        state.blocker = blocker
        state.reason = reason
        state.wait_seconds += dt

    def _reroute(self, obstacles):
        edges = {key: state.blocker for key, state in self.vehicles.items()
                 if state.blocker and state.wait_seconds >= 1.}
        self.deadlocks = tuple(_cycles(edges))
        cycles = {key: group for group in self.deadlocks for key in group}
        for key in sorted(edges):
            state = self.vehicles[key]
            group = cycles.get(key)
            if group:
                # One victim per cycle. Give it a chance to clear a purely
                # logical hold first, without waiving any physical checks.
                if key != min(group):
                    continue
                if self._priority.get(key, 0.) <= self.time:
                    self._priority[key] = self.time + 3.
                    self._next_check = 0.
            elif state.reason == DEPARTURE:
                continue
            if state.wait_seconds < (2. if group else 6.) or self.time < state.retry_at:
                continue
            other = self.vehicles.get(state.blocker)
            if other and other.remaining > EPS and other.wait_seconds < 1.:
                continue
            pose = other.pose if other else obstacles.get(state.blocker)
            if pose is not None and (not other or other.speed <= EPS):
                state.retry_at = self.time + 10.
                yield DetourRequest(key, state.blocker, state.pose, pose, '循环等待' if group else '持续拥堵')

    def step(self, seconds, obstacles=()):
        """Advance simulation seconds. Return rate-limited replans for stopped vehicles."""
        if not isfinite(seconds) or seconds < 0.:
            raise ValueError('仿真时长无效')
        if not hasattr(obstacles, 'items'):
            obstacles = {f'障碍物{i}': pose for i, pose in enumerate(obstacles, 1)}
        bodies = {key: truck_envelope(pose) for key, pose in obstacles.items()}
        bodies.update({key: truck_envelope(v.pose) for key, v in self.vehicles.items()})
        while seconds > EPS:
            dt = min(.1, seconds)
            active = {key: v for key, v in self.vehicles.items() if v.remaining > EPS}
            if not active:
                self.time += seconds
                break
            if self.time + EPS >= self._next_check:
                self._reserve(active, bodies)
            for key, state in active.items():
                self._move(key, state, bodies, dt)
            self.time += dt
            seconds -= dt
        return list(self._reroute(obstacles)) if self.vehicles else []
