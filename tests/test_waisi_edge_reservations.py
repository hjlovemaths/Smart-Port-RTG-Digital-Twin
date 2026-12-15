"""Reservation geometry checks independent of a running USD stage."""
from itertools import product
from math import cos, hypot, pi, sin
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))
import waigaoqiao_iecs_edge_traffic as traffic


class Leg:
    def __init__(self, pose, length):
        self.pose = pose
        self.distances = list(range(length + 1))
        self.samples = list(map(pose, self.distances))


def test_turn_vertices_are_unique_and_repeated_passes_keep_their_distances():
    route = Leg(lambda d: (min(d, 12 - d), 0., 0., min(d, 12 - d) * .1), 12)
    cells = traffic.RoadReservations(lambda _: False)._cells(route)
    points = [p for group in cells.values() for p in group]
    # A 1 m interval has two sweep steps. Both visits to each vertex
    # also occur as endpoints of the neighboring swept intervals.
    assert sorted(p[4] for p in points) == [i / 2 for i in range(25)]
    assert all(p[-1] for p in points)


@pytest.mark.parametrize('parking,local,bridge', [
    (False, False, False), (False, True, False), (False, False, True),
    (True, False, False), (True, True, False),
])
def test_last_conflict_in_both_directions_matches_exhaustive_pairs(parking, local, bridge):
    # Revisit the first cells after entering the last one. The maximum
    # distance on each leg can come from a different overlapping pair.
    first = Leg(lambda d: (min(d, 120 - d), 0., 0., 0.), 120)
    roads = traffic.RoadReservations(lambda _: parking)
    limit = -.94 if bridge else -.25 if local and not parking else .90
    for second in (Leg(lambda d: (90. - d, 0., 0., pi), 96),
                   Leg(lambda d: (22., d - 28., 0., pi / 2), 76),
                   Leg(lambda d: (d, 0., 0., 0.), 72),
                   Leg(lambda d: (d, 10., 0., 0.), 72)):
        left, right = ([p for v in roads._cells(leg, parking=parking).values() for p in v]
                       for leg in (first, second))
        matches = [(a[4], b[4]) for a, b in product(left, right)
                   if (not parking or not local or min(a[4], b[4]) < traffic.CROSSING_LOOKAHEAD)
                   and (a[5] or b[5] or a[2]*b[2] + a[3]*b[3] < limit)
                   and hypot(a[0]-b[0], a[1]-b[1]) < 2*traffic.BODY_REACH
                   and traffic._overlap(a[:4], b[:4])]
        options = dict(parking=parking, local_crossings=local, bridge_merge=bridge)
        for index, (a, b) in enumerate(((second, first), (first, second))):
            last = max((pair[index] for pair in matches), default=-float('inf'))
            assert roads._clashes(a, b, **options) == bool(matches)
            assert roads.lane_conflicts[a, b, parking, local, bridge] == last
            if matches:
                assert roads._clashes(a, b, last + 2*traffic.BODY_REACH, **options)
                assert not roads._clashes(a, b, last + 2*traffic.BODY_REACH + 1e-6, **options)


def test_shared_bend_skips_pairwise_overlap_but_keeps_the_crossing(monkeypatch):
    roads = traffic.RoadReservations(lambda _: False)
    bend = Leg(lambda d: (8*sin(d/8), 8*(1-cos(d/8)), 0., d/8), 12)
    crossing = Leg(lambda d: (4., d - 5., 0., pi / 2), 15)
    a, b = roads._cells(bend), roads._cells(crossing)
    overlap = traffic._overlap
    with monkeypatch.context() as context:
        context.setattr(traffic, '_overlap', lambda *_: pytest.fail('same-lane sweep was not skipped'))
        assert roads.compute_turns(a, a) == []

    # All distances fit in one bucket. The perpendicular road has no
    # shared heading, so every intersecting sweep contributes to its bounds.
    hits = [(p[4], q[4]) for ps in a.values() for qs in b.values()
            for p, q in product(ps, qs) if p[2]*q[2] + p[3]*q[3] < .98
            and overlap(p[:4], q[:4])]
    s, t = zip(*hits)
    assert roads.compute_turns(a, b) == [(min(s), max(s), min(t), max(t))]
    assert roads.compute_turns(b, a) == [(min(t), max(t), min(s), max(s))]


def test_exit_limit_preserves_last_conflict_across_cells_and_repeated_passes():
    roads = traffic.RoadReservations(lambda _: True)
    following = Leg(lambda d: (d - 85., -2., 0., 0.), 180)
    leader = Leg(lambda d: (min(d, 206 - d) - 61., -2., 0., 0.), 180)
    for leg in (following, leader):
        leg.length = leg.distances[-1]
    expected = []
    for s, pose in zip(following.distances, following.samples):
        if s < traffic.CROSSING_LOOKAHEAD:
            continue
        a = traffic.truck_envelope(pose)
        hits = []
        for t, other in zip(leader.distances, leader.samples):
            if t < traffic.CROSSING_LOOKAHEAD:
                continue
            b = traffic.truck_envelope(other)
            if (hypot(a[0]-b[0], a[1]-b[1]) < traffic.FOLLOW_DISTANCE and
                    (traffic._overlap(a, b) or traffic._too_close_ahead(a, b) or traffic._too_close_ahead(b, a))):
                hits.append(t)
        if hits:
            expected.append((s - 2 * traffic.CROSSING_STRIDE, max(hits) + 2 * traffic.CROSSING_STRIDE))
    assert expected
    for distance in (0., 45., 120., 158., 190.):
        limit = next((s for s, last in expected if last >= distance), float('inf'))
        assert roads.exit_turn_limit(following, leader, distance) == limit
    assert roads.exit_turns[following, leader] == expected
