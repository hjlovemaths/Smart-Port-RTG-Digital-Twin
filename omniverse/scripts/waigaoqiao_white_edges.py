"""Keep surveyed divider ends when moving a calibrated white paint run."""

from collections import defaultdict
from math import floor, hypot


COINCIDENT_TOLERANCE_M = 0.025


def station_overlap(first, last, start, end):
    dx, dy = end[0] - start[0], end[1] - start[1]
    square_length = dx * dx + dy * dy
    if square_length == 0:
        return None
    a, b = [((p[0] - start[0]) * dx + (p[1] - start[1]) * dy) / square_length for p in (first, last)]
    if abs(b - a) < 1e-10:
        return (0.0, 1.0) if 0 < a < 1 else None
    low, high = sorted((-a / (b - a), (1 - a) / (b - a)))
    begin, finish = max(0.0, low), min(1.0, high)
    return (begin, finish) if finish > begin else None


def point_at(first, last, progress):
    return tuple(a + progress * (b - a) for a, b in zip(first, last))


def cells(first, last):
    size = 24
    padding = COINCIDENT_TOLERANCE_M
    for x in range(floor((min(first[0], last[0]) - padding) / size), floor((max(first[0], last[0]) + padding) / size) + 1):
        for y in range(floor((min(first[1], last[1]) - padding) / size), floor((max(first[1], last[1]) + padding) / size) + 1):
            yield x, y


def close_to_line(point, start, end):
    dx, dy = end[0] - start[0], end[1] - start[1]
    cross = (point[0] - start[0]) * dy - (point[1] - start[1]) * dx
    return abs(cross) <= COINCIDENT_TOLERANCE_M * hypot(dx, dy)


class MovedDividerRuns:
    """Index the exact replaced pieces, including duplicate mapped dividers."""

    def __init__(self, dividers, replacements):
        self.spans = defaultdict(list)
        self.tiles = defaultdict(list)
        for divider_id, start, end in replacements:
            self.spans[divider_id].append((start, end))
            for polyline in dividers[divider_id]:
                for first, last in zip(polyline, polyline[1:]):
                    section = station_overlap(first, last, start, end)
                    if section is None:
                        continue
                    a, b = (point_at(first, last, ratio) for ratio in section)
                    if hypot(a[0] - b[0], a[1] - b[1]) < 1e-4:
                        continue
                    for tile in cells(a, b):
                        self.tiles[tile].append((a, b))

    def retained(self, divider_id, first, last):
        intervals = [section for start, end in self.spans.get(divider_id, ())
                     if (section := station_overlap(first, last, start, end)) is not None]
        # Source IDs are distinct even when adjacent lane records give the
        # same physical edge. Suppress only geometrically coincident paint.
        nearby = {segment for tile in cells(first, last) for segment in self.tiles.get(tile, ())}
        for a, b in nearby:
            if close_to_line(first, a, b) and close_to_line(last, a, b):
                section = station_overlap(first, last, a, b)
                if section is not None:
                    intervals.append(section)
        consumed = 0.0
        for start, end in sorted(intervals):
            if start > consumed:
                yield point_at(first, last, consumed), point_at(first, last, start)
            consumed = max(consumed, end)
        if consumed < 1:
            yield point_at(first, last, consumed), last
