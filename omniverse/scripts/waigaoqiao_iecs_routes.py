"""Directed survey lanes and calibrated Waigaoqiao truck approaches."""
from collections import defaultdict
from copy import copy
from dataclasses import dataclass
from heapq import heappop, heappush
import math
import sys

from pxr import Gf, UsdGeom
from build_waigaoqiao_ground import MAP_ROOT, ORIGIN, QUAY_ANGLE, ROAD_Z, east_north, quay_coordinates
from build_waigaoqiao_parking import (
    HEADING as PARKING_HEADING, PARKING_PATH, ROWS, STALL_ANGLE, STALL_COUNT, STALL_PITCH, STALL_START,
    world_point as parking_world, extra_truck_stalls,
)
from waigaoqiao_arrows import line_distances, line_point
from waigaoqiao_driving import CELL, SurveyPavement
from waigaoqiao_iecs import LocalENU, shapefile_features
from waigaoqiao_iecs_traffic import BODY_HALF_LENGTH, BODY_HALF_WIDTH, can_place, truck_envelope
from waigaoqiao_road_clearance import RouteObstruction, SurveyRoadClearance
from waigaoqiao_iecs_route_cache import RouteCache, fingerprint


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
# Three eastbound lanes past 3M/3N. Each has its own surveyed left-turn
# connector into the northbound approach to the parking driveway.
PARKING_RETURN_LANES = {
    'direct': '1030000657111595121',
    'middle': '1030000659381597121',
    'outer': '1030000661671600121',
}
PARKING_EXIT = '1030000819151454211'
# Second southbound vector on the same road, 3.75 m from the curb lane.
PARKING_EXIT_INNER = '1030000822621453211'
# Opposing travel lanes on the surveyed Gangjian Road perimeter approach.
GATE_IN = '1030000993581756122'
GATE_OUT = '1030000990361755302'
# Southeast Jingliu Road approach. The inbound survey section
# 1000000889111592032 has twelve lanes; outbound traffic uses its own link.
TWELVE_LANE_ENTRY = '1030000908481583032'
SOUTHEAST_EXIT = PARKING_EXIT_INNER
EAST_APRON_TURN = '1030001102220768208'
PARKING_AISLE = 23.5
PARKING_DECK_OFFSET = 1.43435
LANE_INDEX_CELL = 60.
QUAY_STAGING_LANES = {
    # Crossover between the independent service branches, north of 纬一路.
    # Use the middle lane here: at this station the two outside lanes have foundations.
    'QSTAGE-01': '1030000610740852300',
    # Separate internal road east of 经四路引桥.
    'QSTAGE-02': '1030000497830739031',
    # West-side AIV service road, outside 径一路引桥 and its intersection.
    'QSTAGE-03': '1030000624303381028',
}


def _heading(start, end):
    return math.atan2(end[1] - start[1], end[0] - start[0])


@dataclass(frozen=True)
class SurveyLane:
    start: str
    end: str
    points: tuple
    length: float
    turn: str
    road: str = ''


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
                          line_distances(points)[-1], record['direction'], record['rvid'])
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

    def __init__(self, stage, *, sample_m=1., avoid_fixtures=False, sources=None):
        if not math.isfinite(sample_m) or sample_m <= 0:
            raise ValueError('集卡路线采样间距必须大于零')
        self.sample_m = sample_m
        self.stay_on_lane = False
        self.lanes, node_network = _load_lanes()
        # The apron turnaround is shared by the surveyed opposing lane pairs.
        turn = self.lanes[EAST_APRON_TURN]
        self.lanes['east-apron-inbound'] = SurveyLane(turn.end, turn.start, turn.points[::-1], turn.length, turn.turn)
        node_network[turn.end].append('east-apron-inbound')
        self.distances = {key: line_distances(lane.points) for key, lane in self.lanes.items()}
        self.next = {}
        self.return_forks = set()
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
            self.return_forks.update((key, other) for other, _ in links if other in PARKING_RETURN_LANES.values())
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
        if sources is None and avoid_fixtures:
            sources = (list(SurveyPavement.surfaces(stage)), list(SurveyRoadClearance.sources(stage)),
                       self._parking_homes(stage), self._quay_bounds(stage))
        surfaces, fixtures, homes, quay_bounds = sources if sources is not None else (
            None, None, None, self._quay_bounds(stage))
        self.pavement = SurveyPavement(stage, targets=targets, surfaces=surfaces)
        self.clearance = SurveyRoadClearance(stage, self.pavement, sources=fixtures) if avoid_fixtures else None
        dependencies = ('waigaoqiao_iecs_routes', 'waigaoqiao_driving', 'waigaoqiao_road_clearance',
                        'waigaoqiao_iecs_traffic', 'build_waigaoqiao_ground', 'build_waigaoqiao_parking',
                        'waigaoqiao_arrows', 'waigaoqiao_operations', 'waigaoqiao_iecs',
                        'waigaoqiao_iecs_route_cache')
        paths = [getattr(sys.modules.get(name), '__file__', '') for name in dependencies]
        scene_hash = fingerprint(sources, self.lanes, paths, (sample_m, avoid_fixtures)) if sources else None
        self.route_cache = RouteCache(scene_hash)
        self._routes = {}
        self._links = {}
        # The innermost 1C turn takes the 40-foot tractor's rear wheels off the pavement.
        self._lane_allowed = {YARD_TIGHT_ENTRY: False}
        if quay_bounds:
            left, right, land, water = quay_bounds
            # The survey also contains reverse-use records for these same
            # lanes. The quay operator uses all six as one westbound road.
            for key, lane in self.lanes.items():
                if lane.turn != '1':
                    continue
                for a, b in zip(lane.points, lane.points[1:]):
                    if (b[0] - a[0] > abs(b[1] - a[1]) and a[0] < right and b[0] > left
                            and min(a[1], b[1]) <= water and max(a[1], b[1]) >= land):
                        self._lane_allowed[key] = False
                        break
        self._fixture_cost = {}
        self._homes = {}
        self._parking_lanes = {}
        self._gate_links = {}
        self._quay_docks = {}
        self.homes = self._parking_homes(stage) if homes is None else homes
        self._homes.update((pose, _parking_local(pose[:2])) for _, pose in self.homes)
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

    def protocol_gate_stops(self):
        return self._gate_stop(TWELVE_LANE_ENTRY, .12), self._gate_stop(SOUTHEAST_EXIT, .77)

    def protocol_quay_staging_stops(self):
        """Bind one truck-sized holding position on each surveyed internal branch."""
        stops, occupied = {}, []
        for key, lane in QUAY_STAGING_LANES.items():
            try:
                pose = self._gate_stop(lane, .5)
            except (KeyError, ValueError):
                continue
            x, y, c, s = truck_envelope(pose)
            corners = [(x + a*c - b*s, y + a*s + b*c)
                       for a in (-BODY_HALF_LENGTH, BODY_HALF_LENGTH)
                       for b in (-BODY_HALF_WIDTH, BODY_HALF_WIDTH)]
            if (any(self.pavement.height(*corner) is None for corner in corners)
                    or self.clearance and self.clearance.first_obstacle(pose[0], pose[1], pose[3])
                    or not can_place(pose, occupied)):
                continue
            stops[key] = pose
            occupied.append((x, y, c, s))
        return stops

    @classmethod
    def capture_inputs(cls, stage):
        # Hold value arrays and matrices only. Background route preparation
        # neither traverses nor modifies the live stage.
        surfaces = list(SurveyPavement.surfaces(stage))
        fixtures = []
        for item in SurveyRoadClearance.sources(stage):
            fixtures.append(item)
            yield
        return surfaces, fixtures, cls._parking_homes(stage), cls._quay_bounds(stage)

    @staticmethod
    def _quay_bounds(stage):
        markings = stage.GetPrimAtPath(QUAY_MARKINGS)
        if not markings:
            return ()
        span = markings.GetAttribute('smartPort:longitudinalSpan').Get()
        edges = markings.GetAttribute('smartPort:laneEdges').Get()
        return span[0], span[1], edges[0], edges[-1]

    @staticmethod
    def _parking_homes(stage):
        fleet = stage.GetPrimAtPath(f'{PARKING_PATH}/TruckFleet')
        if not fleet:
            return ()
        matrix = UsdGeom.XformCache()
        homes = []
        for prim in sorted(fleet.GetChildren(), key=lambda p: p.GetName()):
            if prim.GetAttribute('parking:edgeReserve').Get():
                continue
            transform = matrix.GetLocalToWorldTransform(prim)
            x, y, ground = transform.ExtractTranslation()
            local = _parking_local((x, y))
            if local[1] < PARKING_AISLE:
                continue
            forward = transform.TransformDir(Gf.Vec3d(0., -1., 0.)).GetNormalized()
            heading = math.atan2(forward[1], forward[0])
            pose = (x - PARKING_DECK_OFFSET * forward[0], y - PARKING_DECK_OFFSET * forward[1], ground, heading)
            homes.append((str(prim.GetPath()), pose))
        return tuple(homes)

    def workbench_parking_homes(self, count):
        """Use the two painted truck rows around the lot's eastbound aisle."""
        if not self.homes:
            raise ValueError('外高桥停车场缺少已标定车位')
        homes = list(self.homes[:count])
        for center, y, heading in extra_truck_stalls(count - len(homes)):
            deck = (center - PARKING_DECK_OFFSET * math.cos(heading),
                    y - PARKING_DECK_OFFSET * math.sin(heading))
            x, y_world = parking_world(*deck)
            ground = self.pavement.height(x, y_world)
            if ground is None:
                raise ValueError('停车场标线车位缺少铺装路面')
            pose = (x, y_world, ground, math.remainder(heading + PARKING_HEADING, math.tau))
            self._homes[pose] = deck
            homes.append((None, pose))
        if len(homes) != count:
            raise ValueError(f'外高桥停车场只有 {len(homes)} 个可用集卡车位')
        # The two painted rows leave a 17 m eastbound circulation strip.
        # Pair neighboring departures with different tracks through the lot.
        for index, (_, pose) in enumerate(homes):
            self._parking_lanes[pose] = (PARKING_EXIT_INNER, 2.1) if index % 2 else (PARKING_EXIT, -2.1)
        return tuple(homes)

    def _parking_maneuver(self, home):
        x, y = self._homes[home]
        aisle = PARKING_AISLE + self._parking_lanes.get(home, (PARKING_EXIT, 0.))[1]
        heading = math.remainder(home[3] - PARKING_HEADING, math.tau)
        if _angle_delta(heading, -math.pi / 2) > math.radians(5.):
            # Join the eastbound aisle after clearing the angled bay in its own direction.
            radius = 8.
            turn = -math.copysign(1., heading)
            top = aisle + turn * radius * (1. - math.cos(heading))
            advance = (top - y) / math.sin(heading)
            left = x + advance * math.cos(heading)
            count = max(2, math.ceil(radius * abs(heading) / .75))
            points = [(x, y)]
            for index in range(count + 1):
                angle = heading * (1. - index / count)
                points.append((left + turn * radius * (math.sin(angle) - math.sin(heading)),
                               top + turn * radius * (math.cos(heading) - math.cos(angle))))
            points.append((points[-1][0] + 5., aisle))
            return tuple(map(_parking_to_quay, points))
        # Pull the full trailer clear of the parked trucks before swinging into the aisle.
        radius = 2.5
        start = (x, aisle + radius)
        end = (x + radius, aisle)
        points = [(x, y), *_curve(start, -math.pi / 2, end, 0.), (end[0] + 5., end[1])]
        return tuple(map(_parking_to_quay, points))

    def _parking_link(self, pose, leaving):
        exit_lane, offset = self._parking_lanes.get(pose, (PARKING_EXIT, 0.))
        key = exit_lane if leaving else PARKING_ENTRY
        lane = self.lanes[key]
        # The inner lane crosses the 10 m driveway farther from the curb.
        south_shift = 1.4 if exit_lane == PARKING_EXIT_INNER else 0.
        y = -39.8 - south_shift if leaving else 12.5
        first, last = (_parking_local(east_north(p)) for p in (lane.points[0], lane.points[-1]))
        distance = lane.length * (y - first[1]) / (last[1] - first[1])
        road, road_heading = self._lane_position(key, distance)
        lot_heading = PARKING_HEADING - QUAY_ANGLE
        maneuver = self._parking_maneuver(pose)
        if leaving:
            # Skip the pull-forward point used before reversing into a bay.
            # The easternmost bays finish turning beyond the nominal bend.
            turn_x = max(60.5, _parking_local(east_north(maneuver[-2]))[0])
            south = lot_heading - math.pi / 2
            throat_x = 71. + offset
            points = (*maneuver[:-1],
                      *_curve(_parking_to_quay((turn_x, PARKING_AISLE + offset)), lot_heading,
                              _parking_to_quay((throat_x, 11.5)), south),
                      *_curve(_parking_to_quay((throat_x, -14. - south_shift)), south, road, road_heading))
        else:
            entrance = _parking_to_quay((-62.5, PARKING_AISLE + offset))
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

    def external_yard_route(self, start, end, yard_lanes, work_roads, entering):
        # A surveyed work road may include parallel equipment/service lanes.
        # Enter the assigned yard on its truck lane and use public roads in transit.
        local = copy(self)
        local._lane_allowed = self._lane_allowed.copy()
        local.stay_on_lane = True
        for key, lane in self.lanes.items():
            if lane.road in work_roads and key not in yard_lanes:
                local._lane_allowed[key] = False
        dock = end if entering else start
        options = tuple(link for link in self._road_options(dock, not entering) if link.lane in yard_lanes)
        if not options:
            raise ValueError('外集卡交接点未连接到箱区登记的集卡车道')
        local._links = {(dock, not entering): options}
        return local._build_route(start, end)

    def register_quay_dock(self, pose, carriageway):
        """A quay handoff joins surveyed lanes inside its own carriageway."""
        self._quay_docks[pose] = carriageway

    def _nearby_links(self, pose, leaving):
        stop = quay_coordinates(pose[:2])
        yaw = pose[3] - QUAY_ANGLE
        forward = math.cos(yaw), math.sin(yaw)
        direction = 1. if leaving else -1.
        apron = stop[1] > 735.
        carriageway = self._quay_docks.get(pose)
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
            if carriageway:
                lo, hi = carriageway
                if not lo <= point[1] <= hi:
                    continue
            elif apron and (not 755. <= point[1] < 765. or lateral < 1.6):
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
            if self._is_paved(curve) and (not carriageway or all(lo <= point[1] <= hi for point in curve)):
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

    def _lane_fixture_cost(self, key):
        if key not in self._fixture_cost:
            self._fixture_cost[key] = sum(32. for x, y, yaw in _track(self.lanes[key].points, 2.)
                if self.clearance.first_obstacle(x, y, yaw))
        return self._fixture_cost[key]

    def _search(self, starts, ends, avoid=()):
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
                    final_cost = cost + end.distance - first + end.cost + self._fixture_cost.get(key, 0.)
                    if result is None or final_cost < result[0]:
                        result = final_cost, start, end, (*chain, key)
            for successor, penalty in self.next[key]:
                if successor not in visited and (key, successor) not in avoid:
                    next_cost = cost + self.lanes[key].length - first + penalty + self._fixture_cost.get(key, 0.)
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

    def uses_return_lane(self, samples, lane):
        """Check the actual paved path at mid-block, not just the graph nodes."""
        point, heading = self._lane_position(lane, self.lanes[lane].length / 2)
        x, y = east_north(point)
        yaw = heading + QUAY_ANGLE
        dx, dy = math.cos(yaw), math.sin(yaw)
        for a, b, _, angle in reversed(samples):
            if (abs((a-x)*dx + (b-y)*dy) <= self.sample_m
                    and abs((b-y)*dx - (a-x)*dy) < 1.4 and _angle_delta(yaw, angle) < .15):
                return True
        return False

    def route(self, start, end, *, return_lane=None):
        """Return cached world XY, pavement Z, and truck yaw between two site poses."""
        start, end = tuple(map(float, start)), tuple(map(float, end))
        if any(len(pose) != 4 or not all(map(math.isfinite, pose)) for pose in (start, end)):
            raise ValueError('外高桥车位需要有限的 X、Y、地面高程和行驶朝向')
        if start == end:
            return (start,)
        key = (start, end, return_lane) if return_lane else (start, end)
        if key not in self._routes:
            def endpoint(pose):
                link = self._gate_links.get(pose)
                return (self._homes.get(pose), self._parking_lanes.get(pose), self._quay_docks.get(pose),
                        (link.lane, link.distance, link.points, link.cost) if link else None)
            descriptor = (start, end, endpoint(start), endpoint(end), self.stay_on_lane)
            if return_lane:
                descriptor += (return_lane,)
            samples = self.route_cache.get(descriptor, start, end)
            if samples is None:
                samples = self._build_route(start, end, return_lane=return_lane)
                self.route_cache.put(descriptor, samples)
            self._routes[key] = samples
        return self._routes[key]

    def flush_cached_routes(self):
        self.route_cache.flush()

    def _build_route(self, start, end, *, starts=None, return_lane=None):
        starts = self._road_options(start, True) if starts is None else starts
        ends = self._road_options(end, False)
        avoid = ({link for link in self.return_forks if link[1] != return_lane} if return_lane else set())
        for attempt in range(20):
            entry, exit, keys = self._route_chain(starts, ends, avoid)
            if return_lane and return_lane not in keys:
                raise ValueError('此作业位无法接入指定的停车场返程车道')
            sections = []
            for i, key in enumerate(keys):
                first = entry.distance if i == 0 else 0.
                last = exit.distance if i == len(keys) - 1 else self.lanes[key].length
                section = self._section(key, first, last)
                sections.append(section)
            try:
                return self._sample_route(start, end, [*entry.points,
                    *(point for section in sections for point in section), *exit.points])
            except RouteObstruction as error:
                point = quay_coordinates(error.position)
                def closest(line):
                    return min((math.dist(point, tuple(u + (v - u) * _project(point, a, b)
                        for u, v in zip(a, b))) for a, b in zip(line, line[1:]) if a != b), default=math.inf)
                index = min(range(-1, len(keys) + 1),
                            key=lambda i: closest(entry.points if i == -1 else exit.points if i == len(keys)
                                                  else sections[i]))
                if index == -1 or (index == 0 and len(starts) > 1):
                    starts = tuple(link for link in starts if link != entry)
                elif index == len(keys) or (index == len(keys)-1 and len(ends) > 1):
                    ends = tuple(link for link in ends if link != exit)
                elif index > 0:
                    avoid.add((keys[index-1], keys[index]))
                elif len(keys) > 1:
                    avoid.add((keys[0], keys[1]))
                else:
                    raise
                if not starts or not ends or attempt == 19:
                    raise

    def _route_chain(self, starts, ends, avoid):
        while True:
            entry, exit, keys = self._search(starts, ends, avoid)
            unsupported = [key for key in keys if not self._lane_is_paved(key)]
            updated = [key for key in keys if self.clearance and key not in self._fixture_cost
                       and self._lane_fixture_cost(key)]
            if not unsupported and not updated:
                return entry, exit, keys

    def _sample_route(self, start, end, points):
        if end in self._homes:
            yaw = PARKING_HEADING
        else:
            yaw = end[3]
        track = _track(points, self.sample_m, first_heading=start[3], last_heading=yaw)
        if end in self._homes:
            reversing = _track(self._parking_maneuver(end)[::-1], self.sample_m)
            track.extend((x, y, math.remainder(heading + math.pi, math.tau)) for x, y, heading in reversing[1:])
        if self.clearance:
            if self.stay_on_lane:
                # A blocked external-truck route must use a different surveyed
                # link. A lateral offset onto a lamp or equipment strip is invalid.
                for first, last in zip(track, track[1:]):
                    if self.clearance.clear_sweep(first, last):
                        raise RouteObstruction(*first[:2])
            else:
                track = self.clearance.avoid(track, self.pavement)
        samples = []
        for x, y, heading in track:
            ground = self.pavement.height(x, y)
            if ground is None:
                raise ValueError(f'外高桥集卡路线超出路面 ({x:.2f}, {y:.2f})')
            samples.append((x, y, ground, heading))
        samples[0], samples[-1] = start, end
        return tuple(samples)
