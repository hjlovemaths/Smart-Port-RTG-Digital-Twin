"""Click-to-drive planning on the same directed survey graph as IECS.

The Kit thread supplies a prepared SurveyRoads. Queries work on private
restrictions and never put temporary closures into the shared route cache.
"""
from bisect import bisect_right
from collections import defaultdict
from copy import copy
from functools import lru_cache
import math

from aiv_network import snap_to_lane
from aiv_traffic import FOLLOW_DISTANCE, blocked, can_place, truck_envelope
from build_waigaoqiao_ground import MAP_ROOT, QUAY_ANGLE, quay_coordinates
from waigaoqiao_arrows import line_distances
from waigaoqiao_iecs import shapefile_features
from waigaoqiao_iecs_batch import RouteLeg, TRUCK_SPEED
from waigaoqiao_iecs_routes import RoadLink, _blend_lateral, _curve, _project
from waigaoqiao_road_clearance import RouteObstruction


class RoutePlan(RouteLeg):
    """A drivable leg with the directed lanes and original parking connector."""

    def __init__(self, samples, lanes, target, entry):
        super().__init__(samples)
        self.lanes = tuple(lanes)
        self.target = target
        self.entry = entry
        self.join = line_distances(entry.points)[-1]


def _query_graph(roads, closed, delays):
    graph = copy(roads)
    graph._lane_allowed = roads._lane_allowed.copy()
    graph._lane_allowed.update(dict.fromkeys(closed, False))
    graph._fixture_cost = roads._fixture_cost.copy()
    graph.stay_on_lane = True
    graph.sample_m = min(graph.sample_m, 1.)
    if delays:
        if any(not math.isfinite(t) or t < 0 for t in delays.values()):
            raise ValueError('车道等待时间必须为非负有限秒数')
        # The survey A* uses metres. Add the equivalent travel distance on
        # entering a congested lane, retaining its original turn penalty.
        graph.next = {
            key: tuple((other, cost + TRUCK_SPEED * delays.get(other, 0.)) for other, cost in links)
            for key, links in roads.next.items()
        }
    return graph


def _departure(roads, start, previous, distance):
    if start in roads._homes:
        return roads._parking_link(start, True)
    point = quay_coordinates(start[:2])
    if previous and 0. <= distance < previous.join and math.dist(previous.pose(distance)[:2], start[:2]) < .1:
        # The parking aisle is not in lane_vector.shp. Keep the remaining
        # measured egress instead of snapping across the lot to a through road.
        points = [point]
        points.extend(quay_coordinates(p[:2]) for p, d in zip(previous.samples, previous.distances)
                      if distance < d < previous.join)
        points.append(previous.entry.points[-1])
        return RoadLink(previous.entry.lane, previous.entry.distance, tuple(points))
    hit = snap_to_lane(roads, *start[:2], yaw=start[3], straight_only=False)
    if not hit:
        raise ValueError('当前位置无法接入同向实测车道')
    if hit.offset < .3:
        return RoadLink(hit.lane, hit.distance, (point,))
    # A vehicle may be between centre lines during an interrupted lane change.
    ahead = hit.distance + max(12., 7. * hit.offset)
    if ahead > roads.lanes[hit.lane].length:
        raise ValueError('剩余车道过短，无法沿当前朝向并入车道')
    goal, heading = roads._lane_position(hit.lane, ahead)
    return RoadLink(hit.lane, ahead, _curve(point, start[3] - QUAY_ANGLE, goal, heading))


def _sections(graph, entry, end, keys):
    points = list(entry.points)
    offsets = []
    for i, key in enumerate(keys):
        first = entry.distance if i == 0 else 0.
        last = end.distance if i + 1 == len(keys) else graph.lanes[key].length
        section = graph._section(key, first, last)
        offsets.append(len(points) - (1 if i == 0 else 0))
        points.extend(section[1:] if i == 0 else section)
    return points, offsets


def _obstruction(leg, obstacles):
    """Check both body overlap and the traffic controller's required headway."""
    if not obstacles:
        return
    for i, sample in enumerate(leg.samples):
        for body in obstacles:
            if math.dist(sample[:2], body[:2]) > FOLLOW_DISTANCE + 2.:
                continue
            if blocked(truck_envelope(sample), body):
                return i, body
            if i:
                mid = leg.pose((leg.distances[i-1] + leg.distances[i]) * .5)
                if blocked(truck_envelope(mid), body):
                    return i, body


@lru_cache(maxsize=1)
def _adjacent_lanes():
    """Require a shared internal white divider on the same directed road."""
    dividers = {row['ldid'] for row, _ in shapefile_features(MAP_ROOT / 'lane_divider.shp')
                if row['type'] == '2' and row['color'] == '1' and row['raised'] == '0'}
    sides = defaultdict(list)
    for lane, _ in shapefile_features(MAP_ROOT / 'lane_vector.shp'):
        if lane['direction'] == '1':
            for side in ('lldid', 'rldid'):
                if lane[side] in dividers:
                    sides[lane['rvid'], lane[side]].append(lane['lvid'])
    adjacent = defaultdict(list)
    for group in sides.values():
        if len(group) == 2:
            a, b = group
            adjacent[a].append(b)
            adjacent[b].append(a)
    return dict(adjacent)


def _bypass(graph, plan, points, offsets, index, blocker, bodies):
    """Use a parallel measured lane only when both merges fit in this segment."""
    key = plan.lanes[index]
    lane = graph.lanes[key]
    if lane.turn != '1' or len(lane.points) != 2:
        return
    lo = offsets[index]
    hi = offsets[index + 1] if index + 1 < len(offsets) else len(points)
    start, last = points[lo], points[hi-1]
    length = math.dist(start, last)
    # Fully clear the lane before entering the stopped vehicle's headway.
    hold, span = FOLLOW_DISTANCE + 1.5, FOLLOW_DISTANCE + 25.5
    if length < 2. * span:
        return
    dx, dy = ((v-u)/length for u, v in zip(start, last))
    ox, oy = quay_coordinates(blocker[:2])
    station = (ox-start[0])*dx + (oy-start[1])*dy
    if not span <= station <= length - span:
        return
    for other in _adjacent_lanes().get(key, ()):
        parallel = graph.lanes.get(other)
        if not parallel or len(parallel.points) != 2 or not graph._lane_is_paved(other):
            continue
        a, b = parallel.points
        across = (a[1]-start[1])*dx - (a[0]-start[0])*dy
        if not 3.3 <= abs(across) <= 4.5:
            continue
        if (abs((b[1]-a[1])*dx - (b[0]-a[0])*dy) > .15 or
                (a[0]-start[0])*dx + (a[1]-start[1])*dy > station - span or
                (b[0]-start[0])*dx + (b[1]-start[1])*dy < station + span):
            continue
        count = math.ceil(2 * span)
        merged = points[:lo+1]
        for i in range(count + 1):
            s = station - span + 2 * span * i / count
            shift = _blend_lateral(abs(s - station), span, hold, 0., across)
            merged.append((start[0] + dx*s - dy*shift, start[1] + dy*s + dx*shift))
        merged.extend(points[hi-1:])
        try:
            samples = graph._sample_route(plan.samples[0], plan.target.pose, merged)
        except ValueError:
            continue
        lanes = (*plan.lanes[:index+1], other, *plan.lanes[index:])
        candidate = RoutePlan(samples, lanes, plan.target, plan.entry)
        if _obstruction(candidate, bodies) is None:
            return candidate


def plan_route(roads, start, target_xy, *, closed=(), delays=None, max_distance=4.,
               obstacles=(), previous=None, distance=0.):
    """Plan to a world XY click. All poses use (east, north, pavement z, yaw radians).

    closed contains lane IDs, delays maps IDs to seconds, obstacles contains
    stationary vehicle poses. A failure leaves the caller's previous leg intact.
    """
    start = tuple(start)
    if len(start) != 4 or not all(map(math.isfinite, start)):
        raise ValueError('起点需要有限的世界坐标和朝向')
    target = snap_to_lane(roads, *target_xy, max_distance=max_distance)
    if not target:
        raise ValueError('目标附近没有可停靠的铺装直行车道')
    if math.dist(start[:2], target.pose[:2]) < .05:
        raise ValueError('车辆已在目标位置')
    closed = frozenset(closed)
    if target.lane in closed:
        raise ValueError('目标车道已封闭')
    entry = _departure(roads, start, previous, distance)
    if entry.lane in closed:
        raise ValueError('当前车道或停车场出口已封闭')
    end = RoadLink(target.lane, target.distance, (quay_coordinates(target.pose[:2]),))
    bodies = tuple(map(truck_envelope, obstacles))
    if not can_place(target.pose, bodies):
        raise ValueError('目标车位已被占用')
    graph = _query_graph(roads, closed, delays)
    # Validate only the portions actually traversed. A parked vehicle behind
    # the origin or beyond the stop must not close the entire lane.
    for _ in range(20):
        try:
            _, _, keys = graph._route_chain((entry,), (end,), ())
        except ValueError as exc:
            raise ValueError('没有可通行的有向路线，请检查目标及封路状态') from exc
        points, offsets = _sections(graph, entry, end, keys)
        try:
            samples = graph._sample_route(start, target.pose, points)
        except RouteObstruction as exc:
            # Localize the fixture at its station along the chosen geometry.
            point = quay_coordinates(exc.position)
            index = min(range(len(keys)), key=lambda i: _gap(point, points, offsets, i))
        else:
            plan = RoutePlan(samples, keys, target, entry)
            collision = _obstruction(plan, bodies)
            if collision is None:
                return plan
            station = plan.distances[collision[0]]
            lengths = line_distances(points)
            index = max(0, bisect_right([lengths[k] for k in offsets], station) - 1)
            bypass = _bypass(graph, plan, points, offsets, index, collision[1], bodies)
            if bypass:
                return bypass
        if index in (0, len(keys) - 1):
            raise ValueError('出发或到达车道被占用，暂无可用绕行路径')
        graph._lane_allowed[keys[index]] = False
    raise ValueError('沿途障碍过多，暂无可用绕行路径')


def _gap(point, points, offsets, index):
    first = offsets[index]
    last = offsets[index + 1] - 1 if index + 1 < len(offsets) else len(points) - 1
    return min((math.dist(point, tuple(u + (v-u) * _project(point, a, b) for u, v in zip(a, b)))
                for a, b in zip(points[first:last], points[first+1:last+1]) if a != b),
               default=math.inf)
