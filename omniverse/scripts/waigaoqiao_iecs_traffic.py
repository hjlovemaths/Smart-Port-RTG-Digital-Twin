"""Following distance and intersection ownership for the directed truck loop."""
from collections import defaultdict
from math import ceil, cos, floor, hypot, sin


HEADWAY_M = 22.
BLOCK_M = 18.
BODY_HALF_LENGTH = 7.9
BODY_HALF_WIDTH = 1.48
DECK_TO_BODY = 1.43435
BODY_REACH = hypot(BODY_HALF_LENGTH, BODY_HALF_WIDTH)
SWEEP_STEP = .55


def _overlap(first, second):
    x, y, ax, ay = first
    ox, oy, bx, by = second
    dx, dy = ox - x, oy - y
    aligned = abs(ax * bx + ay * by)
    crossed = abs(ax * by - ay * bx)
    length = BODY_HALF_LENGTH * (1. + aligned) + BODY_HALF_WIDTH * crossed
    width = BODY_HALF_WIDTH * (1. + aligned) + BODY_HALF_LENGTH * crossed
    return (abs(dx * ax + dy * ay) < length and abs(dx * bx + dy * by) < length and
            abs(dy * ax - dx * ay) < width and abs(dy * bx - dx * by) < width)


def truck_envelope(sample):
    x, y, _, heading = sample
    ax, ay = cos(heading), sin(heading)
    return x + DECK_TO_BODY * ax, y + DECK_TO_BODY * ay, ax, ay


def can_place(sample, obstacles):
    pose = truck_envelope(sample)
    return not any(hypot(pose[0] - other[0], pose[1] - other[1]) < 2 * BODY_REACH
                   and _overlap(pose, other) for other in obstacles)


def advance_with_clearance(leg, distance, desired, obstacles):
    """Keep the rigid tractor/trailer envelope clear throughout its proposed move."""
    start = leg.pose(distance)
    reach = 2 * BODY_REACH + desired + 2 * DECK_TO_BODY
    nearby = [other for other in obstacles if hypot(start[0] - other[0], start[1] - other[1]) < reach]
    if not nearby or desired <= 1e-7:
        return desired
    samples = ceil(desired / SWEEP_STEP)
    for index in range(1, samples + 1):
        probe = desired * index / samples
        if not can_place(leg.pose(distance + probe), nearby):
            return desired * (index - 1) / samples
    return desired


class SurveyTraffic:
    def __init__(self, legs, start):
        self.legs = legs
        self.edge_progress = {}
        self.station_progress = {}
        self.previous = {edge[1]: edge for edge in legs}
        successors = dict(legs.keys())
        self.length = 0.
        for _ in legs:
            edge = (start, successors[start])
            self.station_progress[start] = self.length
            self.edge_progress[edge] = self.length
            self.length += legs[edge].length
            start = edge[1]
        self.block_count = ceil(self.length / BLOCK_M)
        self.block_length = self.length / self.block_count
        self.conflicts = self._conflict_groups()

    def staging(self, station, rank):
        if not rank:
            edge = next(edge for edge in self.legs if edge[0] == station)
            return station, edge, 0.
        edge = self.previous[station]
        distance = self.legs[edge].length - HEADWAY_M * rank
        if distance <= 0:
            raise ValueError(f'外高桥 {station} 候车车道长度不足')
        return None, edge, distance

    def forward_distance(self, start, end):
        return (end - start) % self.length

    def _block(self, progress):
        return min(self.block_count - 1, floor(progress % self.length / self.block_length))

    def _conflict_groups(self):
        # A risk exists where different points of the ring bring two truck bodies
        # together despite their following distance, for example at intersections.
        cells = defaultdict(list)
        parents = {}

        def root(block):
            while parents[block] != block:
                block = parents[block]
            return block

        for edge, leg in self.legs.items():
            for sample, offset in zip(leg.samples, leg.distances):
                s = self.edge_progress[edge] + offset
                x, y, _, heading = sample
                ax, ay = cos(heading), sin(heading)
                x, y = x + DECK_TO_BODY * ax, y + DECK_TO_BODY * ay
                pose = (x, y, ax, ay)
                cell_x, cell_y = floor(x / (2 * BODY_REACH)), floor(y / (2 * BODY_REACH))
                for i in range(cell_x - 1, cell_x + 2):
                    for j in range(cell_y - 1, cell_y + 2):
                        for other_s, other_pose in cells[i, j]:
                            gap = min(self.forward_distance(s, other_s), self.forward_distance(other_s, s))
                            if gap < HEADWAY_M - 2. or not _overlap(pose, other_pose):
                                continue
                            first, second = self._block(s), self._block(other_s)
                            parents.setdefault(first, first)
                            parents.setdefault(second, second)
                            parents[root(second)] = root(first)
                cells[cell_x, cell_y].append((s, pose))
        return {block: root(block) for block in parents}

    def blocks_follower(self, key, positions, vehicles):
        return any(truck != key and vehicles[truck]['order'] and
                   self.forward_distance(progress, positions[key]) <= HEADWAY_M + 2.
                   for truck, progress in positions.items())

    def clearance(self, key, positions, desired):
        """Return travel permitted by the front truck and the next crossing."""
        start = positions[key] % self.length
        other_positions = [position for truck, position in positions.items() if truck != key]
        gap = min((self.forward_distance(start, position) for position in other_positions), default=self.length)
        step = max(0., min(desired, gap - HEADWAY_M))
        if step <= 1e-7:
            return 0., '前方集卡占用车道' if desired > 1e-7 else ''
        occupied = {self.conflicts.get(self._block(point)) for point in other_positions}
        own = self.conflicts.get(self._block(start))
        boundary = (self._block(start) + 1) * self.block_length
        while boundary <= start + step + 1e-8:
            group = self.conflicts.get(self._block(boundary + 1e-8))
            if group is not None and group != own and group in occupied:
                room = max(0., boundary - start - .002)
                return (room, '') if room > 1e-7 else (0., '交叉口有车通过')
            boundary += self.block_length
        return step, ''
