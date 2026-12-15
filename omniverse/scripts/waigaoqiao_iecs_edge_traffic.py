"""Collision-aware advancement for the protocol fleet's measured road legs."""
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import combinations
from math import ceil, cos, floor, hypot

from waigaoqiao_iecs_traffic import (
    BODY_HALF_LENGTH,
    BODY_HALF_WIDTH,
    BODY_REACH,
    DECK_TO_BODY,
    SWEEP_STEP,
    _overlap,
    can_place,
    truck_envelope,
)


MIN_BUMPER_GAP = 5.
FOLLOW_DISTANCE = 2 * BODY_HALF_LENGTH + MIN_BUMPER_GAP
CROSSING_LOOKAHEAD = 30.
RETURN_CROSSING_LOOKAHEAD = 48.
CROSSING_STRIDE = 3.
LANE_CELL = 18.


def _route_segment(route, samples):
    """Build an independent reservation segment from a route's sampled poses."""
    segment = getattr(route, 'segment', None)
    return segment(samples) if segment else type(route)(samples)


@dataclass(frozen=True)
class RoadCommand:
    token: tuple
    route: object
    requested: float
    duration: float
    parking: str = ''
    handoff: bool = False
    next_route: object = None
    egress: bool = False

    @property
    def gate_entry(self):
        return self.token[:1] == ('gate',) and self.token[-1] == 'entry'


@dataclass
class RoadProgress:
    token: tuple
    fraction: float = 0.
    distance: float = 0.
    admitted: bool = False
    waiting: str = ''
    paired_exit: bool = False
    exit_ahead: tuple = ()
    parking_entry: bool = False
    egress: tuple = ()


class RoadReservations:
    """Find dispatch conflicts at occupied hand-offs, merges and crossings."""
    def __init__(self, parking_contains):
        self.parking_contains = parking_contains
        self.lane_cells = {}
        self.lane_conflicts = {}
        self.turn_windows = {}
        self.stop_conflicts = {}
        self.stop_segments = {}
        self.exit_distances = {}
        self.merge_ends = {}
        self.exit_turns = {}
        self.exit_pairs = {}
        self.return_legs = {}
        self.egress_legs = {}
        self.outbound_legs = set()

    def reuse_routes(self, previous, routes):
        """Reuse only geometry keyed by the exact route objects in this plan.

        Return approaches depend on the complete outbound set, so they are
        deliberately recomputed after this batch has registered its departures.
        """
        if previous.parking_contains is not self.parking_contains:
            return
        routes = set(routes)
        for name in ('lane_cells', 'stop_conflicts'):
            source = getattr(previous, name)
            getattr(self, name).update({key: value for key, value in source.items() if key[0] in routes})
        for name in ('lane_conflicts', 'exit_turns', 'exit_pairs', 'turn_windows'):
            source = getattr(previous, name)
            getattr(self, name).update({key: value for key, value in source.items()
                                       if key[0] in routes and key[1] in routes})
        for name in ('stop_segments', 'exit_distances', 'merge_ends', 'egress_legs'):
            source = getattr(previous, name)
            getattr(self, name).update({key: value for key, value in source.items() if key in routes})

    def return_approach(self, route):
        if route not in self.return_legs:
            # Hold before the junction feeding the entrance, upstream of the
            # driveway and the two outbound turn lanes.
            entry = next((d for d, p in zip(route.distances, route.samples) if self.parking_contains(p)), 0.)
            index = next((i for i, d in enumerate(route.distances) if d >= entry - 6 * FOLLOW_DISTANCE), 0)
            clear = (1 < index < len(route.samples) - 2
                     and not any(self._blocks_remaining(out, 0., route.samples[index], keep_gap=True)
                                 for out in self.outbound_legs))
            self.return_legs[route] = ((_route_segment(route, route.samples[:index + 1]),
                                        _route_segment(route, route.samples[index:]))
                                       if clear else None)
            if clear and hasattr(route, 'bridge_holds'):
                self.return_legs[route][0].bridge_holds = route.bridge_holds
        return self.return_legs[route]

    def distance_to_exit(self, route):
        if route not in self.exit_distances:
            self.exit_distances[route] = next(
                (d for pose, d in zip(route.samples, route.distances) if not self.parking_contains(pose)),
                route.length)
        return self.exit_distances[route]

    def work_lane_egresses(self, route, start=0.):
        # A quay detour keeps the part already driven. Its holding points
        # must be measured from the current position, including on a return
        # approach whose geometry no longer carries the detour metadata.
        key = (route, start) if start else route
        if key not in self.egress_legs:
            options = []
            # A bend at the nominal stop need not block the entire departure.
            # Keep at most one straight stop in each of three short intervals.
            # Reserve through the nearest bridge even when a remote yard
            # crossing or parking aisle cannot yet be claimed.
            bridges = getattr(route, 'bridge_holds', ())
            for distance in (*bridges, *(start + m * FOLLOW_DISTANCE for m in (2, 1, 3))):
                if distance < start + FOLLOW_DISTANCE:
                    continue
                first = bisect_left(route.distances, distance)
                for index in range(first, len(route.samples) - 1):
                    stop = route.distances[index]
                    if stop >= distance + FOLLOW_DISTANCE or stop + BODY_REACH >= route.length:
                        break
                    before, center, after = (truck_envelope(route.pose(stop + offset))
                                             for offset in (-BODY_REACH, 0., BODY_REACH))
                    if not (_like_heading(before, center) and _like_heading(center, after)):
                        continue
                    prefix = _route_segment(route, route.samples[:index + 1])
                    if distance in bridges:
                        prefix.to_bridge = True
                    options.append((prefix, _route_segment(route, route.samples[index:])))
                    break
            self.egress_legs[key] = options
        return self.egress_legs[key]

    def parallel_exits(self, route, other):
        key = route, other
        if key not in self.exit_pairs:
            valid = self._can_leave_abreast(route, other)
            self.exit_pairs[key] = self.exit_pairs[other, route] = valid
        return self.exit_pairs[key]

    def _can_leave_abreast(self, route, other):
        s, t = (truck_envelope(leg.samples[0]) for leg in (route, other))
        if not _like_heading(s, t) or hypot(s[0] - t[0], s[1] - t[1]) > FOLLOW_DISTANCE:
            return False
        # Compare positions on the exit approach, one following distance in
        # from the lot boundary. Separate painted lanes remain side by side.
        a, b = (truck_envelope(leg.pose(max(0., self.distance_to_exit(leg) - FOLLOW_DISTANCE)))
                for leg in (route, other))
        dx, dy = b[0] - a[0], b[1] - a[1]
        across = dy * a[2] - dx * a[3]
        initial_side = (t[1] - s[1]) * s[2] - (t[0] - s[0]) * s[3]
        if not (_like_heading(a, b) and across * initial_side > 0. and abs(across) > 2 * BODY_HALF_WIDTH):
            return False
        # A bay right against the exit may turn immediately across its neighbor.
        # Require a full truck length of parallel straight travel after the
        # two bay maneuvers, with clear envelopes throughout the approach.
        straight = 0.
        last = None
        end = min(leg.progress_at_distance(self.distance_to_exit(leg)) * leg.travel_time for leg in (route, other))
        for tick in range(1, ceil(end * 4)):
            a, b = (truck_envelope(leg.pose_at_progress(tick / (4 * leg.travel_time))) for leg in (route, other))
            if _overlap(a, b) or _too_close_ahead(a, b) or _too_close_ahead(b, a):
                return False
            dx, dy = b[0] - a[0], b[1] - a[1]
            if (last and _like_heading(a, b) and not _like_heading(a, s)
                    and abs(dx * a[2] + dy * a[3]) < 2 * BODY_HALF_LENGTH
                    and 2 * BODY_HALF_WIDTH < abs(dy * a[2] - dx * a[3]) < 4 * BODY_HALF_WIDTH
                    and a[2] * last[2] + a[3] * last[3] > .9999):
                straight += hypot(a[0] - last[0], a[1] - last[1])
                if straight >= 2 * BODY_HALF_LENGTH:
                    return True
            else:
                straight = 0.
            last = a
        return False

    def exit_turn_limit(self, route, leader, leader_distance):
        key = route, leader
        if key not in self.exit_turns:
            # The two parallel straight paths may sweep across one another at
            # the exit bends. Hold only the following truck before that sweep.
            def exit_samples(leg):
                end = self.merge_end(leg)
                for p, d in zip(leg.samples, leg.distances):
                    if d > end:
                        break
                    if d >= CROSSING_LOOKAHEAD:
                        yield d, truck_envelope(p)
            # Check the last conflicting pose in each nearby cell first. A
            # leader can double back, so one match doesn't clear other cells.
            leading = defaultdict(list)
            for distance, body in exit_samples(leader):
                leading[floor(body[0] / FOLLOW_DISTANCE), floor(body[1] / FOLLOW_DISTANCE)].append((distance, body))
            conflicts = []
            for s, a in exit_samples(route):
                ix, iy = floor(a[0] / FOLLOW_DISTANCE), floor(a[1] / FOLLOW_DISTANCE)
                last = -1.
                for i in range(ix - 1, ix + 2):
                    for j in range(iy - 1, iy + 2):
                        for t, b in reversed(leading.get((i, j), ())):
                            if t <= last:
                                break
                            if (hypot(a[0]-b[0], a[1]-b[1]) < FOLLOW_DISTANCE
                                    and (_overlap(a, b) or _too_close_ahead(a, b) or _too_close_ahead(b, a))):
                                last = t
                                break
                if last >= 0.:
                    conflicts.append((max(0., s - 2 * CROSSING_STRIDE), last + 2 * CROSSING_STRIDE))
            self.exit_turns[key] = conflicts
        return next((s for s, last in self.exit_turns[key] if last >= leader_distance), float('inf'))

    def merge_end(self, route):
        if route not in self.merge_ends:
            exit_distance = self.distance_to_exit(route)
            straight_start, heading = exit_distance, None
            end = route.length
            for d, pose in zip(route.distances, route.samples):
                if d < exit_distance:
                    continue
                if heading is None or abs(pose[3] - heading) > .03:
                    straight_start, heading = d, pose[3]
                if d - straight_start >= 2 * FOLLOW_DISTANCE:
                    end = d
                    break
            self.merge_ends[route] = end
        return self.merge_ends[route]

    def _cells(self, route, *, parking=False):
        key = route, parking
        if self.parking_contains(route.samples[0]) and not self.parking_contains(route.samples[-1]):
            self.outbound_legs.add(route)
        if key not in self.lane_cells:
            cells = defaultdict(list)
            stride = 1 if parking else 2
            for index in range(0, len(route.samples), stride):
                pose = route.samples[index]
                if self.parking_contains(pose) == parking:
                    body = truck_envelope(pose)
                    reversing = False
                    if parking:
                        before = route.samples[max(0, index - 1)]
                        after = route.samples[min(index + 1, len(route.samples) - 1)]
                        forward = (after[0] - before[0]) * body[2] + (after[1] - before[1]) * body[3]
                        reversing = forward < -1e-6
                    cells[floor(body[0] / LANE_CELL), floor(body[1] / LANE_CELL)].append(
                        (*body, route.distances[index], reversing, False))
            if not parking:
                # A trailer corner can clip the other lane only between sparse
                # road vertices. Densify the turns without growing straight segments.
                for index, (first, last) in enumerate(zip(route.samples, route.samples[1:])):
                    if cos(last[3] - first[3]) > .9998:
                        continue
                    start, end = route.distances[index:index + 2]
                    steps = max(1, ceil((end - start) / SWEEP_STEP))
                    for tick in range(steps + 1):
                        distance = start + (end - start) * tick / steps
                        pose = route.pose(distance)
                        if not self.parking_contains(pose):
                            body = truck_envelope(pose)
                            cells[floor(body[0] / LANE_CELL), floor(body[1] / LANE_CELL)].append(
                                (*body, distance, False, True))
            for cell, samples in cells.items():
                # The swept pass above visits adjacent turn endpoints twice.
                # Keep the turn flag when a road vertex is also a swept pose.
                # Distinct visits to the same point have different distances.
                if not parking:
                    samples = {p[:6]: p for p in samples}.values()
                cells[cell] = sorted(samples, key=lambda p: p[4], reverse=True)
            self.lane_cells[key] = cells
        return self.lane_cells[key]

    def _clashes(self, first, second, second_distance=0., *, parking=False, local_crossings=False,
                 bridge_merge=False):
        key = first, second, parking, local_crossings, bridge_merge
        if key not in self.lane_conflicts:
            a, b = self._cells(first, parking=parking), self._cells(second, parking=parking)
            inverted = len(a) > len(b)
            if inverted:
                a, b = b, a
            # Straight crossings can yield locally. A turn sweeping across
            # another movement needs its exit clear before either leg is admitted.
            heading_limit = -.94 if bridge_merge else -.25 if local_crossings and not parking else .90
            def last_conflict(left, right):
                # Only the furthest conflicting distance on each leg matters.
                # A route may revisit a cell, so prune by distance even when
                # inspecting cells in reverse insertion order.
                latest = -float('inf')
                for (ix, iy), samples in reversed(left.items()):
                    if samples[0][4] <= latest:
                        continue
                    for i in range(ix - 1, ix + 2):
                        for j in range(iy - 1, iy + 2):
                            near = right.get((i, j))
                            if not near:
                                continue
                            for x, y, ax, ay, s, back_a, _ in samples:
                                if s <= latest:
                                    break
                                for u, v, bx, by, t, back_b, _ in near:
                                    if (parking and local_crossings and min(s, t) >= CROSSING_LOOKAHEAD):
                                        continue
                                    if (back_a or back_b or ax * bx + ay * by < heading_limit) and (
                                            hypot(x - u, y - v) < 2 * BODY_REACH
                                            and _overlap((x, y, ax, ay), (u, v, bx, by))):
                                        latest = s
                                        break
                return latest

            end_a = last_conflict(a, b)
            end_b = last_conflict(b, a) if end_a >= 0. else end_a
            first_end, second_end = (end_b, end_a) if inverted else (end_a, end_b)
            self.lane_conflicts[key] = second_end
            self.lane_conflicts[second, first, parking, local_crossings, bridge_merge] = first_end
        return self.lane_conflicts[key] + 2 * BODY_REACH >= second_distance

    def index_stops(self, route):
        """Index immutable deck segments before an approaching truck needs them."""
        if route not in self.stop_segments:
            cells = defaultdict(list)
            for index, (a, b) in enumerate(zip(route.samples, route.samples[1:])):
                x1, x2 = floor(a[0] / LANE_CELL), floor(b[0] / LANE_CELL)
                y1, y2 = floor(a[1] / LANE_CELL), floor(b[1] / LANE_CELL)
                if x1 == x2 and y1 == y2:
                    cells[x1, y1].append(index)
                    continue
                for i in range(min(x1, x2), max(x1, x2) + 1):
                    for j in range(min(y1, y2), max(y1, y2) + 1):
                        cells[i, j].append(index)
            self.stop_segments[route] = cells
        return self.stop_segments[route]

    def _near_dock_segments(self, route, dock):
        cells = self.index_stops(route)
        x, y = floor(dock[0] / LANE_CELL), floor(dock[1] / LANE_CELL)
        return {n for i in range(x - 2, x + 3) for j in range(y - 2, y + 3)
                for n in cells.get((i, j), ())}

    def turn_zones(self, first, second):
        """Paired distance intervals where distinct turning movements interfere."""
        key = first, second
        if key not in self.turn_windows:
            self.store_turns(first, second, self.compute_turns(self._cells(first), self._cells(second)))
        return self.turn_windows[key]

    def store_turns(self, first, second, zones):
        self.turn_windows[first, second] = zones
        self.turn_windows[second, first] = [(r,v,p,q) for p,q,r,v in zones]

    @staticmethod
    def compute_turns(a, b):
        # Only read the immutable lane geometry. Never touch live progress or USD.
        def follows(cells, point):
            x, y, ax, ay = point[:4]
            ix, iy = floor(x / LANE_CELL), floor(y / LANE_CELL)
            for i in (ix, ix - 1, ix + 1):
                for j in (iy, iy - 1, iy + 1):
                    for u, v, tx, ty, _, _, _ in cells.get((i, j), ()):
                        if (tx * ax + ty * ay > .998 and abs((u-x)*ay - (v-y)*ax) < .3
                                and abs((u-x)*ax + (v-y)*ay) <= CROSSING_STRIDE):
                            return True
            return False

        # A pair of shared-lane poses cannot create a turn conflict. Classify
        # each pose once, before comparing dense sweeps along a common bend.
        buckets, filtered = {}, {}
        turning = {key for key, points in b.items() if any(p[-1] for p in points)}
        for (ix, iy), samples in a.items():
            has_turn = any(p[-1] for p in samples)
            different = None
            for i in range(ix-1, ix+2):
                for j in range(iy-1, iy+2):
                    key = i, j
                    if key not in b or not (has_turn or key in turning):
                        continue
                    if key not in filtered:
                        filtered[key] = [(p, follows(a, p)) for p in b[key]]
                    for (u, v, bx, by, t, _, turn_b), shared in filtered[key]:
                        if shared and different is None:
                            different = [p for p in samples if not follows(b, p)]
                        other_cell = floor(t / FOLLOW_DISTANCE)
                        for x, y, ax, ay, s, _, turn_a in (different if shared else samples):
                            if not (turn_a or turn_b) or ax*bx + ay*by >= .98:
                                continue
                            cell = floor(s / FOLLOW_DISTANCE), other_cell
                            bounds = buckets.get(cell)
                            # Interior pairs cannot extend either interval.
                            if bounds and bounds[0] <= s <= bounds[1] and bounds[2] <= t <= bounds[3]:
                                continue
                            if hypot(x-u, y-v) >= 2*BODY_REACH or not _overlap((x,y,ax,ay), (u,v,bx,by)):
                                continue
                            lo, hi, other_lo, other_hi = bounds or (s, s, t, t)
                            buckets[cell] = min(lo,s), max(hi,s), min(other_lo,t), max(other_hi,t)
        zones = []
        while buckets:
            cell, (lo, hi, other_lo, other_hi) = buckets.popitem()
            pending = [cell]
            while pending:
                x, y = pending.pop()
                for i in range(x-1, x+2):
                    for j in range(y-1, y+2):
                        interval = buckets.pop((i,j), None)
                        if interval:
                            p, q, r, v = interval
                            lo, hi = min(lo,p), max(hi,q)
                            other_lo, other_hi = min(other_lo,r), max(other_hi,v)
                            pending.append((i,j))
            zones.append((lo, hi, other_lo, other_hi))
        return zones

    def _blocks_remaining(self, route, distance, dock, *, keep_gap=False):
        key = route, dock, keep_gap
        if key not in self.stop_conflicts:
            envelope = truck_envelope(dock)
            latest = -float('inf')
            # A turning trailer can clip a parked truck only between two
            # surveyed vertices. Check the swept poses in the nearby segments.
            for index in sorted(self._near_dock_segments(route, dock), reverse=True):
                first, last = route.samples[index:index + 2]
                # The route interpolates deck XY linearly. Even a turning body
                # cannot reach a dock beyond these expanded segment bounds.
                # Include the full following gap and the deck-to-body offset.
                reach = 2 * BODY_REACH + (MIN_BUMPER_GAP if keep_gap else 0.) + abs(DECK_TO_BODY)
                if (envelope[0] < min(first[0], last[0]) - reach
                        or envelope[0] > max(first[0], last[0]) + reach
                        or envelope[1] < min(first[1], last[1]) - reach
                        or envelope[1] > max(first[1], last[1]) + reach):
                    continue
                start, end = route.distances[index:index + 2]
                steps = max(1, ceil((end - start) / (SWEEP_STEP * .5)))
                for tick in range(steps, -1, -1):
                    s = start + (end - start) * tick / steps
                    body = truck_envelope(route.pose(s))
                    if _overlap(body, envelope) or (keep_gap and _too_close_ahead(body, envelope)):
                        latest = s
                        break
                if latest >= 0.:
                    break
            self.stop_conflicts[key] = latest
        return self.stop_conflicts[key] + BODY_REACH >= distance

    def compare(self, trips):
        """Yield mutually exclusive order pairs incrementally while preparing."""
        for (first, (first_legs, first_docks)), (second, (second_legs, second_docks)) in combinations(trips.items(), 2):
            shared = (any(route.blocks(dock) for route in first_legs for dock in second_docks)
                      or any(route.blocks(dock) for route in second_legs for dock in first_docks)
                      or any(self._clashes(a, b) for a in first_legs for b in second_legs))
            yield first, second, shared

    def claim(self, key, command, live, poses, departures, *, parallel_with=None, envelopes=None):
        """Reserve a road leg without blocking another vehicle's work-lane exit."""
        route = command.route
        if not route:
            return ''
        dock = route.samples[-1]
        # All admissions in one tick inspect the same pre-move poses. Compute
        # the dock once per claim and keep the original first-blocker order.
        if envelopes is None:
            envelopes = {name: truck_envelope(pose) for name, pose in poses.items()}
        body = truck_envelope(dock)
        for other, obstacle in envelopes.items():
            if (other != key and hypot(body[0] - obstacle[0], body[1] - obstacle[1]) < 2 * BODY_REACH
                    and _overlap(body, obstacle)):
                return f'等待交接车道放行（{other}）'
        for other in departures:
            if other == key or other in live or other not in poses:
                continue
            car = poses[other]
            if (self._blocks_remaining(route, 0., car, keep_gap=True)
                    or (command.next_route and self._blocks_remaining(command.next_route, 0., car, keep_gap=True))):
                return f'等待前车离开交接位（{other}）'
        for other_key, (other, distance) in live.items():
            # A returning truck reverses off the aisle. Keep the full space it
            # backs through clear, including a same-heading departure queue.
            outbound_pair = command.parking == other.parking == 'leave'
            return_pair = command.parking == other.parking == 'approach'
            # A truck entering from the gate can cross a parking departure
            # far from either origin. Reserve opposing lanes and docks here,
            # then arbitrate the actual intersection with the local lookahead.
            gate_departure = ((command.parking == 'leave' and other.gate_entry) or
                              (other.parking == 'leave' and command.gate_entry))
            if (other_key != parallel_with and command.parking and other.parking and self._clashes(
                    route, other.route, distance, parking=True, local_crossings=outbound_pair)):
                return f'等待停车场交叉或倒车区放行（{other_key}）'
            # Quay exits have no reversing moves. Cross traffic can yield
            # locally under the same turn, crossing and sweep checks as two
            # returns. Still reserve opposing lanes and both handoff points.
            bridge = getattr(route, 'to_bridge', False)
            other_bridge = getattr(other.route, 'to_bridge', False)
            if (self._clashes(route, other.route, distance,
                              local_crossings=outbound_pair or return_pair or gate_departure,
                              bridge_merge=bridge or other_bridge)
                    or (command.parking == 'approach' and other.parking == 'leave'
                        and self._blocks_remaining(other.route, distance, dock, keep_gap=True))
                    or (other.parking == 'approach' and command.parking == 'leave'
                        and self._blocks_remaining(route, 0., other.route.samples[-1], keep_gap=True))
                    or (other.handoff and self._blocks_remaining(route, 0., other.route.samples[-1], keep_gap=True))
                    or (command.handoff and self._blocks_remaining(other.route, distance, dock, keep_gap=True))
                    or (command.handoff and not bridge and other.next_route
                        and self._blocks_remaining(other.next_route, 0., dock))
                    or (other.handoff and not other_bridge and command.next_route
                        and self._blocks_remaining(command.next_route, 0., other.route.samples[-1]))):
                return f'等待道路区段放行（{other_key}）'
        if command.handoff:
            for other, leaving in departures.items():
                if other != key and other not in live and self._blocks_remaining(leaving, 0., dock):
                    return f'等待前车离开交接位（{other}）'
        return ''


def _like_heading(pose, obstacle):
    return pose[2] * obstacle[2] + pose[3] * obstacle[3] > .94


def _too_close_ahead(pose, obstacle):
    if not _like_heading(pose, obstacle):
        return False
    dx, dy = obstacle[0] - pose[0], obstacle[1] - pose[1]
    along = dx * pose[2] + dy * pose[3]
    across = abs(dy * pose[2] - dx * pose[3])
    return 0 < along < FOLLOW_DISTANCE and across < 2 * BODY_HALF_WIDTH


def _same_lane(a, b):
    if not _like_heading(a, b):
        return False
    dx, dy = b[0] - a[0], b[1] - a[1]
    return (abs(dy * a[2] - dx * a[3]) < 2 * BODY_HALF_WIDTH
            and abs(dy * b[2] - dx * b[3]) < 2 * BODY_HALF_WIDTH)


def _safe_distance(route, start, desired, obstacles):
    if desired <= 0.:
        return 0., ''
    reference = truck_envelope(route.pose(start))
    close = [(key, body) for key, body in obstacles
             if hypot(body[0] - reference[0], body[1] - reference[1]) < FOLLOW_DISTANCE + desired + 3.]
    if close:
        count = max(1, ceil(desired / SWEEP_STEP))
        for i in range(1, count + 1):
            probe = truck_envelope(route.pose(start + desired * i / count))
            for key, body in close:
                if _overlap(probe, body):
                    return desired * (i - 1) / count, f'前方或侧方集卡占用（{key}）'
                if _too_close_ahead(probe, body):
                    return desired * (i - 1) / count, f'与前车保持至少 5 米（{key}）'
    return desired, ''


def _advance(state, route, distance, reason):
    state.distance = min(route.length, state.distance + distance)
    if route.length - state.distance <= 1e-7:
        state.distance, state.fraction = route.length, 1.
    else:
        state.fraction = max(state.fraction, route.progress_at_distance(state.distance))
    state.waiting = reason
    return route.pose(state.distance)


def _crossing_probe(route, distance, lookahead):
    length = min(lookahead, route.length - distance)
    count = max(1, ceil(length / CROSSING_STRIDE))
    return [(length * i / count, truck_envelope(route.pose(distance + length * i / count)))
            for i in range(count + 1)]


def _crossing_limits(commands, progress, owners=None, *, travel_limits=None):
    # Find who will reach the swept crossing first. A truck already in the
    # conflict has priority over a truck approaching it, then use a stable tie.
    probes = {}
    nearest = {}
    pairs = []
    for key, command in commands.items():
        state = progress[key]
        if command.route and state.admitted and state.fraction < 1.:
            lookahead = RETURN_CROSSING_LOOKAHEAD if command.parking == 'arrive' else CROSSING_LOOKAHEAD
            if travel_limits and key in travel_limits:
                lookahead = min(lookahead, max(0., travel_limits[key] - state.distance))
            probes[key] = _crossing_probe(command.route, state.distance, lookahead)
    paths = tuple(probes.items())
    for index, (key, path) in enumerate(paths):
        for other, other_path in paths[index + 1:]:
            a, b = path[0][1], other_path[0][1]
            if (min(progress[key].distance, progress[other].distance) >= CROSSING_LOOKAHEAD
                    and ((other, progress[other].token) in progress[key].exit_ahead
                         or (key, progress[key].token) in progress[other].exit_ahead)):
                continue
            if hypot(a[0] - b[0], a[1] - b[1]) > path[-1][0] + other_path[-1][0] + 2 * BODY_REACH + 3.:
                continue
            following = _same_lane(a, b)
            conflict = [(sa, sb) for sa, aa in path for sb, bb in other_path
                        if (not following or not _like_heading(aa, bb))
                        and hypot(aa[0] - bb[0], aa[1] - bb[1]) < 2 * BODY_REACH
                        and _overlap(aa, bb)]
            if not conflict:
                continue
            first = min(sa for sa, _ in conflict)
            second = min(sb for _, sb in conflict)
            nearest[key] = min(nearest.get(key, first), first)
            nearest[other] = min(nearest.get(other, second), second)
            ahead, other_ahead = path[1][1], other_path[1][1]
            blocked_first = _overlap(ahead, b) or _too_close_ahead(ahead, b)
            blocked_second = _overlap(other_ahead, a) or _too_close_ahead(other_ahead, a)
            pairs.append((key, first, other, second, blocked_first, blocked_second))
    limits, retained = {}, {}
    for key, first, other, second, blocked_first, blocked_second in pairs:
        pair = frozenset((progress[key].token, progress[other].token))
        if blocked_first != blocked_second:
            # Let a truck whose tail still occupies the other leg leave.
            # Giving priority to the blocked approach can hold both forever.
            blocked, offset = (key, first) if blocked_first else (other, second)
        elif owners and pair in owners:
            blocked, offset = (other, second) if owners[pair] == key else (key, first)
        else:
            blocked, offset = (other, second) if (nearest[key], key) < (nearest[other], other) else (key, first)
        retained[pair] = other if blocked == key else key
        # At a curved crossing the trailer rotates after its deck center
        # enters. Keep a vehicle radius upstream of the first conflict so
        # the yielding vehicle cannot wedge the other truck into the turn.
        limits[blocked] = min(limits.get(blocked, float('inf')), max(0., offset - BODY_REACH))
    if owners is not None:
        owners.clear()
        owners.update(retained)
    return limits


class EdgeRoadTraffic:
    def __init__(self, parking_contains=None, *, reserve_legs=False, planner=None):
        self.progress = {}
        self.crossing_owners = {}
        self.turn_owners = {}
        self.reservations = RoadReservations(parking_contains or (lambda pose: False)) if reserve_legs else None
        self.planner = planner
        self.pending_turns = None
        self.moving = set()

    def _hold_turns(self, ready, travel_limits):
        # Decide before either truck enters a turn. The bounds cover the
        # complete swept movement, including its merge into the exit lane.
        owners = {}
        roads = self.reservations
        if self.pending_turns:
            source, first, second, task = self.pending_turns
            if source is not roads:
                task.cancel()
                self.pending_turns = None
            elif task.done():
                self.pending_turns = None
                if (first, second) not in roads.turn_windows and not task.cancelled():
                    roads.store_turns(first, second, task.result())
        upcoming = None
        active = [key for key in sorted(ready) if ready[key].route and self.progress[key].admitted
                  and self.progress[key].fraction < 1.]
        if len(active) < 2:
            self.turn_owners = owners
            return
        # Only the admitted portion can own a turn. Do not use the yielding
        # limits added by earlier pairs to decide which later pairs to check.
        admitted_until = travel_limits.copy()
        poses = {key: ready[key].route.pose(self.progress[key].distance) for key in active}
        for a, b in combinations(active, 2):
            ac, bc = ready[a], ready[b]
            sa, sb = self.progress[a], self.progress[b]
            da, db = sa.distance, sb.distance
            pa, pb = poses[a], poses[b]
            horizon = 4 * FOLLOW_DISTANCE
            separation = hypot(pa[0]-pb[0], pa[1]-pb[1])
            if separation > 2*horizon + 2*BODY_REACH:
                # Warm one nearby pair at a time before reaching the braking
                # horizon. Never queue a whole fleet ahead of a live bypass.
                if (self.planner and not self.pending_turns and separation < 4*horizon
                        and (not upcoming or separation < upcoming[0])
                        and (ac.route, bc.route) not in roads.turn_windows
                        and (ac.route, False) in roads.lane_cells and (bc.route, False) in roads.lane_cells):
                    upcoming = separation, ac.route, bc.route
                continue
            if self.reservations.parking_contains(pa) and self.reservations.parking_contains(pb):
                continue
            # If the worker is late, check synchronously as before. A missing
            # result never grants a right of way.
            for lo, hi, other_lo, other_hi in roads.turn_zones(ac.route, bc.route):
                if (lo > admitted_until.get(a, ac.route.length) + BODY_REACH
                        or other_lo > admitted_until.get(b, bc.route.length) + BODY_REACH):
                    continue
                if (da < lo-horizon or db < other_lo-horizon or
                        da > hi+FOLLOW_DISTANCE or db > other_hi+FOLLOW_DISTANCE):
                    continue
                # Two certified parallel departures are protected by the
                # parking-exit controller until they clear its merge.
                if ((b, bc.token) in sa.exit_ahead or (a, ac.token) in sb.exit_ahead) and (
                    hi <= self.reservations.merge_end(ac.route) and other_hi <= self.reservations.merge_end(bc.route)):
                    continue
                gate = ac.token, bc.token, lo, other_lo
                leader = self.turn_owners.get(gate)
                # A truck queued at an earlier junction must not keep a
                # distant merge ahead of a nearer truck. Priority becomes
                # binding as soon as either truck crosses its yield line.
                stop_a = max(0., lo - BODY_REACH - CROSSING_STRIDE)
                stop_b = max(0., other_lo - BODY_REACH - CROSSING_STRIDE)
                if leader is None or (da <= stop_a + 1e-7 and db <= stop_b + 1e-7):
                    leader = a if (lo-da, a) < (other_lo-db, b) else b
                owners[gate] = leader
                wait, limit = (b, stop_b) if leader == a else (a, stop_a)
                travel_limits[wait] = min(travel_limits.get(wait, limit), limit)
                if self.progress[wait].distance >= limit - 1e-7:
                    self.progress[wait].waiting = f'等待转弯车辆驶出并道区（{leader}）'
        self.turn_owners = owners
        if upcoming:
            _, first, second = upcoming
            task = self.planner.submit(roads.compute_turns, roads.lane_cells[first, False],
                                       roads.lane_cells[second, False])
            self.pending_turns = roads, first, second, task

    def step(self, commands, poses, seconds, departures=None):
        """Approve only swept, clear travel in this simulation interval."""
        envelopes = {key: truck_envelope(pose) for key, pose in poses.items()}
        for key, command in commands.items():
            previous = self.progress.get(key)
            if previous is None or previous.token != command.token:
                self.progress[key] = RoadProgress(command.token)
        ready = self._admit(commands, poses, departures or {}, envelopes)
        travel_limits = {}
        for key, command in ready.items():
            state = self.progress[key]
            # An existing truck can use this tick after a successful claim.
            # Include it in both turn and crossing arbitration before motion.
            if not state.admitted and command.egress and command.route and key in poses:
                state.admitted = True
                state.waiting = ''
            if state.exit_ahead:
                state.exit_ahead = tuple((other, token) for other, token in state.exit_ahead
                    if other in commands and commands[other].token == token and self.progress[other].fraction < 1.
                    and (self.progress[other].distance <= self.reservations.merge_end(commands[other].route)
                         or state.distance <= self.reservations.merge_end(ready[key].route)))
            if state.egress:
                travel_limits[key] = state.egress[0].length
            elif self.reservations and command.route and command.parking == 'arrive' and not state.parking_entry:
                if parts := self.reservations.return_approach(command.route):
                    travel_limits[key] = parts[0].length
        if self.reservations:
            self._hold_turns(ready, travel_limits)
        crossing_limits = _crossing_limits(ready, self.progress, self.crossing_owners, travel_limits=travel_limits)
        retry = []
        moved = False
        self.moving = set()
        for key in sorted(ready):
            command = ready[key]
            state = self.progress[key]
            if state.fraction >= 1.:
                continue
            route = command.route
            if route is None:
                state.admitted = True
                state.fraction = command.requested
                continue
            obstacles = [(other, body) for other, body in envelopes.items() if other != key]
            current = route.pose(state.distance)
            if not state.admitted:
                if key not in poses and not can_place(current, (body for _, body in obstacles)):
                    state.waiting = '入口有集卡占用'
                    continue
                state.admitted = True
                envelopes[key] = truck_envelope(current)
                continue
            target_progress = min(command.requested, state.fraction + seconds / command.duration)
            target_distance = route.distance_at_progress(target_progress)
            if key in travel_limits:
                target_distance = min(target_distance, travel_limits[key])
            for leader, _ in state.exit_ahead:
                limit = self.reservations.exit_turn_limit(route, commands[leader].route, self.progress[leader].distance)
                if target_distance > limit:
                    target_distance = limit
                    state.waiting = f'等待出口转弯放行（{leader}）'
            wanted = max(0., target_distance - state.distance)
            if wanted <= 1e-9:
                continue
            allowed = min(wanted, crossing_limits.get(key, wanted))
            swept, reason = _safe_distance(route, state.distance, allowed, obstacles)
            if not swept and allowed < wanted:
                retry.append((key, route, wanted))
            pose = _advance(state, route, swept, reason or ('交叉口或并道让行' if allowed < wanted else ''))
            if swept > 1e-7:
                moved = True
                self.moving.add(key)
            envelopes[key] = truck_envelope(pose)
        if not moved:
            # Release a stopped group only when a truck can clear the short
            # conflict. A one-step gap can let two trucks wedge nose-to-nose.
            for key, route, wanted in retry:
                state = self.progress[key]
                obstacles = [(other, body) for other, body in envelopes.items() if other != key]
                limit = travel_limits.get(key, route.length)
                probe = min(limit - state.distance, max(wanted, 2 * BODY_REACH))
                swept, _ = _safe_distance(route, state.distance, probe, obstacles)
                if swept < probe:
                    continue
                _advance(state, route, wanted, '')
                self.moving.add(key)
                break
        return {key: self.progress[key] for key in commands}

    def _admit(self, commands, poses, departures, envelopes):
        if self.reservations is None:
            return commands
        claims = {}
        approaching = {}
        for key, command in commands.items():
            state = self.progress[key]
            claim, distance = command, state.distance
            if command.parking == 'arrive' and command.route:
                parts = self.reservations.return_approach(command.route)
                if parts:
                    approach, entry = parts
                    if state.parking_entry:
                        claim = replace(command, route=entry)
                        distance = max(0., distance - approach.length)
                    else:
                        claim = replace(command, route=approach, parking='approach', handoff=False)
                        if distance >= approach.length - 1e-7:
                            approaching[key] = replace(command, route=entry)
            claims[key] = claim, distance
        live = {key: claim for key, claim in claims.items()
                if self.progress[key].admitted and self.progress[key].fraction < 1. and claim[0].route}
        for key, (claim, distance) in live.items():
            if egress := self.progress[key].egress:
                live[key] = replace(claim, route=egress[0], handoff=True, next_route=None), distance
        ready = {}
        # Prioritize vehicles clearing a live work lane over new trips.
        def priority(key):
            command = commands[key]
            leaving = command.parking == 'leave' and command.route is not None
            distance = self.reservations.distance_to_exit(command.route) if leaving else 0.
            return key not in departures, command.handoff, not leaving, distance, key

        for key in sorted(commands, key=priority):
            command, distance = claims[key]
            state = self.progress[key]
            if state.egress:
                prefix, onward = state.egress
                if state.distance >= prefix.length - 1e-7:
                    claim = replace(command, route=onward)
                    held = live.pop(key)
                    reason = self.reservations.claim(key, claim, live, poses, departures, envelopes=envelopes)
                    if reason and getattr(command.route, 'bridge_holds', ()):
                        # A short pull-out may have been the only opening at
                        # dispatch. Retry the bridge independently of the yard.
                        for longer, tail in self.reservations.work_lane_egresses(command.route):
                            if not getattr(longer, 'to_bridge', False) or longer.length <= prefix.length + 1e-7:
                                continue
                            pullout = replace(command, route=longer, handoff=True, next_route=None)
                            if not self.reservations.claim(key, pullout, live, poses, departures, envelopes=envelopes):
                                state.egress = longer, tail
                                live[key] = pullout, distance
                                ready[key] = commands[key]
                                break
                        if key in ready:
                            continue
                    if reason:
                        state.waiting = f'已离开作业位，{reason}'
                        live[key] = held
                        continue
                    live[key] = command, distance
                    state.egress = ()
            if not state.admitted or key in approaching:
                if key in approaching:
                    command, distance = approaching[key], 0.
                    live.pop(key, None)
                if key not in poses and command.route and not can_place(command.route.samples[0], envelopes.values()):
                    state.waiting = '等待入口车道放行'
                    continue
                parallel_with = None
                if command.parking == 'leave' and command.route:
                    parallel_with = next((other for other, (trip, distance) in live.items()
                        if trip.parking == 'leave' and distance <= SWEEP_STEP
                        and not self.progress[other].paired_exit
                        and self.reservations.parallel_exits(command.route, trip.route)), None)
                reason = self.reservations.claim(key, command, live, poses, departures,
                                                 parallel_with=parallel_with, envelopes=envelopes)
                if reason and command.egress and not state.admitted:
                    for prefix, onward in self.reservations.work_lane_egresses(command.route, state.distance):
                        pullout = replace(command, route=prefix, handoff=True, next_route=None)
                        if not self.reservations.claim(key, pullout, live, poses, departures, envelopes=envelopes):
                            command = pullout
                            state.egress = prefix, onward
                            reason = ''
                            break
                if reason:
                    state.waiting = reason
                    if key in approaching:
                        live[key] = claims[key]
                    continue
                if command.route:
                    if command.parking == 'leave':
                        state.exit_ahead = tuple((other, trip.token) for other, (trip, distance) in live.items()
                            if trip.parking == 'leave' and distance <= self.reservations.merge_end(trip.route))
                    live[key] = command, distance
                    if key in approaching:
                        state.parking_entry = True
                    if parallel_with is not None:
                        state.paired_exit = self.progress[parallel_with].paired_exit = True
            ready[key] = commands[key]
        return ready
