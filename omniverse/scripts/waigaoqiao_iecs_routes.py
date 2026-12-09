"""Directed survey lanes and calibrated Waigaoqiao truck approaches."""
from collections import defaultdict
from dataclasses import dataclass
from heapq import heappop, heappush
import math

from pxr import Gf, UsdGeom
from build_waigaoqiao_ground import MAP_ROOT, ORIGIN, QUAY_ANGLE, ROAD_Z, east_north, quay_coordinates
from build_waigaoqiao_parking import HEADING as PARKING_HEADING, PARKING_PATH, world_point as parking_world
from waigaoqiao_arrows import line_distances, line_point
from waigaoqiao_driving import CELL, SurveyPavement
from waigaoqiao_iecs import LocalENU, shapefile_features


STATIONS = ('quay', 'yard_wait', 'yard', 'quay_wait')
QUAY_WESTBOUND = '1030000888333527298'
QUAY_WEST_TURN = '1030000926033485231'
QUAY_EAST_APPROACH = '1030000761000108298'
QUAY_APPROACH_CONNECTOR = '1030000844483572296'
YARD_WESTBOUND = '1030000267612845301'
YARD_ENTRY_TURN = '1030000122732624290'
YARD_EXIT_TURN = '1030000424012908313'
YARD_TIGHT_ENTRY = '1030000125332634266'
# The native 1C46 lock axis and its surveyed lane are parallel within 0.02°.
YARD_HEADING = math.radians(147.9079222947)
YARD_WAIT_M = 43.
QUAY_WAIT_M = 43.
QUAY_MARKINGS = '/World/QuayLaneMarkings'
QUAY_JOIN_M = 22.
BERTH_APPROACH_M = 60.
PARKING_ENTRY = '1030000663541483031'
PARKING_EXIT = '1030000819151454211'
# Opposing travel lanes on the surveyed Gangjian Road perimeter approach.
GATE_IN = '1030000993581756122'
GATE_OUT = '1030000990361755302'
EAST_APRON_TURN = '1030001102220768208'
PARKING_AISLE = 23.5
PARKING_DECK_OFFSET = 1.43435
LANE_INDEX_CELL = 60.


def _heading(start, end):
    return math.atan2(end[1] - start[1], end[0] - start[0])


@dataclass(frozen=True)
class SurveyLane:
    start: str
    end: str
    points: tuple
    length: float
    turn: str


def _load_lanes():
    convert = LocalENU(*ORIGIN)
    lanes = {}
    network = defaultdict(list)
    for record, parts in shapefile_features(MAP_ROOT / 'lane_vector.shp'):
        if not parts:
            continue
        points = []
        # The pavement arrows use the same feature's first surveyed polyline.
        for node in parts[0]:
            point = quay_coordinates(convert(node))
            if not points or math.dist(point, points[-1]) > .001:
                points.append(point)
        if len(points) < 2:
            continue
        key = record['lvid']
        lane = SurveyLane(record['slnid'], record['elnid'], tuple(points),
                          line_distances(points)[-1], record['direction'])
        lanes[key] = lane
        network[lane.start].append(key)
    return lanes, network


def _connect(lanes, network, source, goal, *, allowed=None):
    pending = [(0., source, '')]
    previous = {}
    while pending:
        cost, current, parent = heappop(pending)
        if current in previous:
            continue
        previous[current] = parent
        if current == goal:
            path = [goal]
            while path[-1] != source:
                path.append(previous[path[-1]])
            return path[::-1]
        lane = lanes[current]
        for key in network[lane.end]:
            next_lane = lanes[key]
            if key in previous or (allowed and not allowed(next_lane.points)):
                continue
            delta = abs(math.remainder(_heading(*lane.points[-2:]) - _heading(*next_lane.points[:2]), math.tau))
            if math.dist(lane.points[-1], next_lane.points[0]) > .55 or delta > math.radians(43):
                continue
            # Matching the node alone can turn against traffic on shared roadway geometry.
            cost_to_lane = next_lane.length + 5. * delta + (35. if next_lane.turn == '32' else 0.)
            heappush(pending, (cost + cost_to_lane, key, current))
    raise ValueError('外高桥实测车道缺少匹配的行驶方向和转向连接')


def directed_lanes():
    """Return the approved outbound/return lane chains, including legal turn records."""
    lanes, network = _load_lanes()
    # Use the broader mapped turns for the 15 m rigid tractor/trailer envelope.
    outbound = [QUAY_WESTBOUND, *_connect(lanes, network, QUAY_WEST_TURN, YARD_ENTRY_TURN), YARD_WESTBOUND]

    def return_bridge(points):
        # Keep northbound traffic on the third bridge and southbound on the western bridge.
        return not (points[0][1] < 617. and points[-1][1] > 515. and all(x < -400. for x, _ in points))

    returning = [YARD_WESTBOUND, *_connect(lanes, network, YARD_EXIT_TURN, QUAY_EAST_APPROACH, allowed=return_bridge)]
    returning.extend(_connect(lanes, network, QUAY_EAST_APPROACH, QUAY_APPROACH_CONNECTOR)[1:])
    for chain in (outbound, returning):
        if any(lanes[a].end != lanes[b].start for a, b in zip(chain, chain[1:])):
            raise ValueError('外高桥联动的指定车道未通过有向节点连接')
    return lanes, outbound, returning


def _blend_lateral(x, start, end, first, last):
    t = min(1., max(0., (x - start) / (end - start)))
    blend = t ** 3 * (10. - 15. * t + 6. * t ** 2)
    return first + (last - first) * blend


def _berth_merge(quay, roadway, leaving):
    """Ease between the surveyed quay lane and the native loading point on the apron."""
    if leaving:
        first, last = quay, roadway
        ramp_start, ramp_end = first[0] - 6., last[0]
    else:
        first, last = roadway, quay
        ramp_start, ramp_end = first[0], last[0] + 5.
    return _lane_change(first, last, ramp_start, ramp_end)


def _lane_change(first, last, ramp_start, ramp_end):
    count = math.ceil(abs(last[0] - first[0]))
    xs = [first[0] + (last[0] - first[0]) * i / count for i in range(count + 1)]
    return [(x, _blend_lateral(x, ramp_start, ramp_end, first[1], last[1])) for x in xs]


def _track(points, step, *, first_heading=None, last_heading=None):
    """Sample the actual lane geometry and interpolate its tangent across short GIS segments."""
    cleaned = [points[0]]
    for point in points[1:]:
        if math.dist(point, cleaned[-1]) > .001:
            cleaned.append(point)
    distances = line_distances(cleaned)
    length = distances[-1]
    count = math.ceil(length / step)
    result = []
    for i in range(count + 1):
        d = length * i / count
        point = line_point(cleaned, distances, d)
        before = line_point(cleaned, distances, d - 2.5)
        after = line_point(cleaned, distances, d + 2.5)
        yaw = math.remainder(_heading(before, after) + QUAY_ANGLE, math.tau)
        result.append((*east_north(point), yaw))
    for i, yaw in ((0, first_heading), (-1, last_heading)):
        if yaw is not None:
            result[i] = (*result[i][:2], yaw)
    return result


def _split_before_end(track, offset):
    distances = line_distances([pose[:2] for pose in track])
    stop = min(range(len(track)), key=lambda i: abs(distances[-1] - distances[i] - offset))
    return track[:stop + 1], track[stop:]


def build_routes(stage, quay_deck, yard_deck, *, sample_m=1.):
    """Return forward deck XY, pavement Z and yaw for the four station legs."""
    if not math.isfinite(sample_m) or sample_m <= 0:
        raise ValueError('集卡路线采样间距必须大于零')
    lanes, outbound, returning = directed_lanes()
    quay = quay_coordinates(quay_deck[:2])
    yard = quay_coordinates(yard_deck[:2])
    quay_heading = math.remainder(math.pi + QUAY_ANGLE, math.tau)
    yard_slope = math.tan(YARD_HEADING - QUAY_ANGLE)

    def yard_line(x):
        return x, yard[1] + (x - yard[0]) * yard_slope

    a, b = lanes[QUAY_WESTBOUND].points
    merge_x = quay[0] - 53.
    quay_merge = (merge_x, a[1] + (b[1] - a[1]) * (merge_x - a[0]) / (b[0] - a[0]))
    yard_entry, yard_exit = lanes[YARD_WESTBOUND].points
    out_points = [*_berth_merge(quay, quay_merge, True), b]
    return_points = [yard, yard_line(yard[0] - 70.), yard_exit]
    approach = lanes[QUAY_APPROACH_CONNECTOR].points[0]
    markings = stage.GetPrimAtPath(QUAY_MARKINGS)
    centers = markings.GetAttribute('smartPort:laneCenters').Get() if markings else None
    if centers:
        # Use the painted second lane for through traffic and change to the
        # first lane at the quay handoff. A dashed separator permits this merge.
        through = centers[1]
        endlane = (b[0] + QUAY_JOIN_M, through)
        out_points = _berth_merge(quay, (merge_x, through), True)
        out_points.extend(_lane_change(endlane, b, endlane[0], b[0]))
        east = returning.index(QUAY_EAST_APPROACH)
        return_points.extend(point for key in returning[1:east] for point in lanes[key].points)
        entry = lanes[QUAY_EAST_APPROACH].points[0]
        startlane = (entry[0] - QUAY_JOIN_M, through)
        return_points.extend(_lane_change(entry, startlane, entry[0], startlane[0]))
        approach = (quay[0] + BERTH_APPROACH_M, through)
    else:
        return_points.extend(point for key in returning[1:-1] for point in lanes[key].points)
    out_points.extend(point for key in outbound[1:-1] for point in lanes[key].points)
    out_points.extend((yard_entry, yard_line(yard[0] + 70.), yard))
    return_points.extend(_berth_merge(quay, approach, False))
    out_track = _track(out_points, sample_m, first_heading=quay_heading, last_heading=YARD_HEADING)
    return_track = _track(return_points, sample_m, first_heading=YARD_HEADING, last_heading=quay_heading)
    quay_wait = BERTH_APPROACH_M + 4. if centers else QUAY_WAIT_M
    tracks = (*_split_before_end(out_track, YARD_WAIT_M), *_split_before_end(return_track, quay_wait))
    pavement = SurveyPavement(stage, targets=[(x, y) for track in tracks for x, y, _ in track])
    routes = {}
    for index, track in enumerate(tracks):
        start, end = STATIONS[index], STATIONS[(index + 1) % len(STATIONS)]
        samples = []
        for x, y, heading in track:
            ground = pavement.height(x, y)
            if ground is None:
                raise ValueError(f'外高桥集卡路线 {start}→{end} 超出路面 ({x:.2f}, {y:.2f})')
            samples.append((x, y, ground, heading))
        for i, station in ((0, start), (-1, end)):
            if station in ('quay', 'yard'):
                x, y, _, heading = samples[i]
                samples[i] = (x, y, ROAD_Z, heading)
        routes[start, end] = tuple(samples)
    return routes


@dataclass(frozen=True)
class RoadLink:
    lane: str
    distance: float
    points: tuple
    cost: float = 0.


def _angle_delta(first, second):
    return abs(math.remainder(first - second, math.tau))


def _project(point, start, end):
    vector = end[0] - start[0], end[1] - start[1]
    fraction = sum((p - a) * v for p, a, v in zip(point, start, vector)) / sum(v * v for v in vector)
    return min(1., max(0., fraction))


def _curve(first, first_yaw, last, last_yaw):
    """Interpolate a meter-scale transition with exact endpoint tangents."""
    length = math.dist(first, last)
    count = max(2, math.ceil(length * 1.4))
    tangent1 = math.cos(first_yaw) * length, math.sin(first_yaw) * length
    tangent2 = math.cos(last_yaw) * length, math.sin(last_yaw) * length
    points = [first]
    for i in range(1, count):
        t = i / count
        square, cube = t * t, t ** 3
        points.append(tuple((2 * cube - 3 * square + 1) * a + (cube - 2 * square + t) * u +
                            (-2 * cube + 3 * square) * b + (cube - square) * v
                            for a, b, u, v in zip(first, last, tangent1, tangent2)))
    return (*points, last)


def _parking_to_quay(point):
    return quay_coordinates(parking_world(*point))


def _parking_local(point):
    x, y = (a - b for a, b in zip(point, parking_world(0, 0)))
    sine, cosine = math.sin(PARKING_HEADING), math.cos(PARKING_HEADING)
    return x * cosine + y * sine, y * cosine - x * sine


class SurveyRoads:
    """Route forward through directed surveyed lanes in deck-center coordinates."""

    def __init__(self, stage, *, sample_m=1.):
        if not math.isfinite(sample_m) or sample_m <= 0:
            raise ValueError('集卡路线采样间距必须大于零')
        self.sample_m = sample_m
        self.lanes, node_network = _load_lanes()
        # The apron turnaround is shared by the surveyed opposing lane pairs.
        turn = self.lanes[EAST_APRON_TURN]
        self.lanes['east-apron-inbound'] = SurveyLane(turn.end, turn.start, turn.points[::-1], turn.length, turn.turn)
        node_network[turn.end].append('east-apron-inbound')
        self.distances = {key: line_distances(lane.points) for key, lane in self.lanes.items()}
        self.next = {}
        self._lane_cells = defaultdict(set)
        pavement_cells = set()
        for key, lane in self.lanes.items():
            links = []
            for other in node_network[lane.end]:
                successor = self.lanes[other]
                angle = _angle_delta(_heading(*lane.points[-2:]), _heading(*successor.points[:2]))
                gap = math.dist(lane.points[-1], successor.points[0])
                if gap <= .55 and angle <= math.radians(43):
                    links.append((other, gap + 5. * angle + (35. if successor.turn == '32' else 0.)))
            self.next[key] = tuple(links)
            for i, (a, b) in enumerate(zip(lane.points, lane.points[1:])):
                if lane.turn == '1':
                    for x in range(math.floor(min(a[0], b[0]) / LANE_INDEX_CELL),
                                   math.floor(max(a[0], b[0]) / LANE_INDEX_CELL) + 1):
                        for y in range(math.floor(min(a[1], b[1]) / LANE_INDEX_CELL),
                                       math.floor(max(a[1], b[1]) / LANE_INDEX_CELL) + 1):
                            self._lane_cells[x, y].add((key, i))
                start, end = east_north(a), east_north(b)
                count = max(1, math.ceil(math.dist(start, end) / 18.))
                for index in range(count + 1):
                    x, y = (u + (v - u) * index / count for u, v in zip(start, end))
                    pavement_cells.add((math.floor(x / CELL), math.floor(y / CELL)))
        targets = {(CELL * (x + dx + .5), CELL * (y + dy + .5)) for x, y in pavement_cells
                   for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
        self.pavement = SurveyPavement(stage, targets=targets)
        self._routes = {}
        self._links = {}
        # The innermost 1C turn takes the 40-foot tractor's rear wheels off the pavement.
        self._lane_allowed = {YARD_TIGHT_ENTRY: False}
        self._homes = {}
        self._gate_links = {}
        self.homes = self._parking_homes(stage)
        self.gate_in = self._gate_stop(GATE_IN, .23)
        self.gate_out = self._gate_stop(GATE_OUT, .77)

    def _section(self, key, first, last):
        points = self.lanes[key].points
        distances = self.distances[key]
        return (line_point(points, distances, first),
                *(p for p, d in zip(points, distances) if first < d < last),
                line_point(points, distances, last))

    def _lane_position(self, key, distance):
        points, distances = self.lanes[key].points, self.distances[key]
        before = line_point(points, distances, distance - 2.)
        after = line_point(points, distances, distance + 2.)
        return line_point(points, distances, distance), _heading(before, after)

    def _gate_stop(self, key, fraction):
        distance = self.lanes[key].length * fraction
        point, heading = self._lane_position(key, distance)
        x, y = east_north(point)
        ground = self.pavement.height(x, y)
        if ground is None:
            raise ValueError('港建路外集卡停靠点超出路面')
        pose = (x, y, ground, math.remainder(heading + QUAY_ANGLE, math.tau))
        self._gate_links[pose] = RoadLink(key, distance, (point,))
        return pose

    def _parking_homes(self, stage):
        fleet = stage.GetPrimAtPath(f'{PARKING_PATH}/TruckFleet')
        if not fleet:
            return ()
        matrix = UsdGeom.XformCache()
        homes = []
        for prim in sorted(fleet.GetChildren(), key=lambda p: p.GetName()):
            transform = matrix.GetLocalToWorldTransform(prim)
            x, y, ground = transform.ExtractTranslation()
            local = _parking_local((x, y))
            if local[1] < PARKING_AISLE:
                continue
            forward = transform.TransformDir(Gf.Vec3d(0., -1., 0.)).GetNormalized()
            heading = math.atan2(forward[1], forward[0])
            pose = (x - PARKING_DECK_OFFSET * forward[0], y - PARKING_DECK_OFFSET * forward[1], ground, heading)
            self._homes[pose] = _parking_local(pose[:2])
            homes.append((str(prim.GetPath()), pose))
        return tuple(homes)

    def _parking_maneuver(self, home):
        x, y = self._homes[home]
        heading = math.remainder(home[3] - PARKING_HEADING, math.tau)
        if _angle_delta(heading, -math.pi / 2) > math.radians(5.):
            # Join the eastbound aisle after clearing the angled bay in its own direction.
            radius = 8.
            top = PARKING_AISLE + radius * (1. - math.cos(heading))
            advance = (y - top) / -math.sin(heading)
            left = x + advance * math.cos(heading)
            count = max(2, math.ceil(radius * abs(heading) / .75))
            points = [(x, y)]
            for index in range(count + 1):
                angle = heading * (1. - index / count)
                points.append((left + radius * (math.sin(angle) - math.sin(heading)),
                               top + radius * (math.cos(heading) - math.cos(angle))))
            points.append((points[-1][0] + 5., PARKING_AISLE))
            return tuple(map(_parking_to_quay, points))
        # Pull the full trailer clear of the parked trucks before swinging into the aisle.
        radius = 2.5
        start = (x, PARKING_AISLE + radius)
        end = (x + radius, PARKING_AISLE)
        points = [(x, y), *_curve(start, -math.pi / 2, end, 0.), (end[0] + 5., end[1])]
        return tuple(map(_parking_to_quay, points))

    def _parking_link(self, pose, leaving):
        key = PARKING_EXIT if leaving else PARKING_ENTRY
        lane = self.lanes[key]
        y = -39.8 if leaving else 12.5
        first, last = (_parking_local(east_north(p)) for p in (lane.points[0], lane.points[-1]))
        distance = lane.length * (y - first[1]) / (last[1] - first[1])
        road, road_heading = self._lane_position(key, distance)
        lot_heading = PARKING_HEADING - QUAY_ANGLE
        maneuver = self._parking_maneuver(pose)
        if leaving:
            points = (*maneuver, *_curve(_parking_to_quay((60.5, PARKING_AISLE)), lot_heading,
                                         _parking_to_quay((71., 11.5)), lot_heading - math.pi / 2),
                      *_curve(_parking_to_quay((71., -14.)), lot_heading - math.pi / 2, road, road_heading))
        else:
            entrance = _parking_to_quay((-62.5, PARKING_AISLE))
            points = (*_curve(road, road_heading, entrance, lot_heading), maneuver[-1])
        return RoadLink(key, distance, points)

    def _is_paved(self, points):
        return all(self.pavement.height(*east_north(p)) is not None for p in points)

    def _road_options(self, pose, leaving):
        cache_key = pose, leaving
        if cache_key not in self._links:
            if pose in self._homes:
                options = (self._parking_link(pose, leaving),)
            elif pose in self._gate_links:
                options = (self._gate_links[pose],)
            else:
                options = tuple(self._nearby_links(pose, leaving))
            if not options:
                raise ValueError(f'作业点缺少同向的实测车道连接 ({pose[0]:.2f}, {pose[1]:.2f})')
            self._links[cache_key] = options
        return self._links[cache_key]

    def _nearby_links(self, pose, leaving):
        stop = quay_coordinates(pose[:2])
        yaw = pose[3] - QUAY_ANGLE
        forward = math.cos(yaw), math.sin(yaw)
        direction = 1. if leaving else -1.
        apron = stop[1] > 735.
        aim = 55. if apron else 34.
        project_ahead = tuple(p + direction * aim * axis for p, axis in zip(stop, forward))
        cx, cy = (math.floor(p / LANE_INDEX_CELL) for p in project_ahead)
        segments = set().union(*(self._lane_cells[x, y] for x in range(cx - 2, cx + 3) for y in range(cy - 2, cy + 3)))
        options = []
        for key, index in segments:
            a, b = self.lanes[key].points[index:index + 2]
            fraction = _project(project_ahead, a, b)
            point = tuple(u + fraction * (v - u) for u, v in zip(a, b))
            delta = point[0] - stop[0], point[1] - stop[1]
            advance = direction * sum(u * v for u, v in zip(delta, forward))
            lateral = abs(delta[0] * forward[1] - delta[1] * forward[0])
            lane_yaw = _heading(a, b)
            if not 8. <= advance <= 100. or lateral > min(15., advance * .33):
                continue
            if _angle_delta(lane_yaw, yaw) > math.radians(19):
                continue
            if apron and (not 755. <= point[1] < 765. or lateral < 1.6):
                continue
            cost = 9. * lateral + abs(advance - aim) + math.dist(stop, point)
            distance = self.distances[key][index] + fraction * math.dist(a, b)
            options.append((cost, key, distance, point, lane_yaw))
        picked = set()
        for cost, key, distance, point, lane_yaw in sorted(options):
            if key in picked:
                continue
            if leaving:
                curve = _curve(stop, yaw, point, lane_yaw)
            else:
                curve = _curve(point, lane_yaw, stop, yaw)
            if self._is_paved(curve):
                picked.add(key)
                yield RoadLink(key, distance, curve, cost)
            if len(picked) == 8:
                return

    def _lane_is_paved(self, key):
        if key not in self._lane_allowed:
            count = max(1, math.ceil(self.lanes[key].length / 4.))
            self._lane_allowed[key] = self._is_paved(
                line_point(self.lanes[key].points, self.distances[key], self.lanes[key].length * i / count)
                for i in range(count + 1))
        return self._lane_allowed[key]

    def _search(self, starts, ends):
        ending = defaultdict(list)
        for end in ends:
            ending[end.lane].append(end)
        destinations = tuple(self._lane_position(link.lane, link.distance)[0] for link in ends)

        def estimate(point):
            return min(math.dist(point, destination) for destination in destinations)

        pending = []
        for i, start in enumerate(starts):
            position = self._lane_position(start.lane, start.distance)[0]
            heappush(pending, (start.cost + estimate(position), start.cost, start.lane, i, ()))
        visited = set()
        result = None
        while pending:
            lower_bound, cost, key, start_index, chain = heappop(pending)
            if result is not None and lower_bound >= result[0]:
                break
            if (chain and key in visited) or self._lane_allowed.get(key) is False:
                continue
            if chain:
                visited.add(key)
            start = starts[start_index]
            first = 0. if chain else start.distance
            for end in ending[key]:
                if end.distance >= first:
                    final_cost = cost + end.distance - first + end.cost
                    if result is None or final_cost < result[0]:
                        result = final_cost, start, end, (*chain, key)
            for successor, penalty in self.next[key]:
                if successor not in visited:
                    next_cost = cost + self.lanes[key].length - first + penalty
                    heappush(pending, (next_cost + estimate(self.lanes[successor].points[0]), next_cost,
                                       successor, start_index, (*chain, key)))
        if result is None:
            raise ValueError('外高桥实测车道缺少匹配的铺装道路和转向连接')
        return result[1:]

    def can_connect(self, pose):
        """Whether a dock has paved, aligned connections in both directions."""
        pose = tuple(map(float, pose))
        try:
            self._road_options(pose, True)
            self._road_options(pose, False)
        except ValueError:
            return False
        return True

    def route(self, start, end):
        """Return cached world XY, pavement Z, and truck yaw between two site poses."""
        start, end = tuple(map(float, start)), tuple(map(float, end))
        if any(len(pose) != 4 or not all(map(math.isfinite, pose)) for pose in (start, end)):
            raise ValueError('外高桥车位需要有限的 X、Y、地面高程和行驶朝向')
        if start == end:
            return (start,)
        if (start, end) not in self._routes:
            self._routes[start, end] = self._build_route(start, end)
        return self._routes[start, end]

    def _build_route(self, start, end):
        starts, ends = self._road_options(start, True), self._road_options(end, False)
        while True:
            entry, exit, keys = self._search(starts, ends)
            unsupported = [key for key in keys if not self._lane_is_paved(key)]
            if not unsupported:
                break
        points = list(entry.points)
        for i, key in enumerate(keys):
            first = entry.distance if i == 0 else 0.
            last = exit.distance if i == len(keys) - 1 else self.lanes[key].length
            points.extend(self._section(key, first, last))
        points.extend(exit.points)
        if end in self._homes:
            yaw = PARKING_HEADING
        else:
            yaw = end[3]
        track = _track(points, self.sample_m, first_heading=start[3], last_heading=yaw)
        if end in self._homes:
            reversing = _track(self._parking_maneuver(end)[::-1], self.sample_m)
            track.extend((x, y, math.remainder(heading + math.pi, math.tau)) for x, y, heading in reversing[1:])
        samples = []
        for x, y, heading in track:
            ground = self.pavement.height(x, y)
            if ground is None:
                raise ValueError(f'外高桥集卡路线超出路面 ({x:.2f}, {y:.2f})')
            samples.append((x, y, ground, heading))
        samples[0], samples[-1] = start, end
        return tuple(samples)
