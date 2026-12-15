"""Replan a blocked quay departure within its surveyed carriageway."""

from copy import copy
from math import hypot

from build_waigaoqiao_ground import quay_coordinates
from waigaoqiao_iecs_batch import RouteLeg
from waigaoqiao_iecs_edge_traffic import FOLLOW_DISTANCE, _safe_distance
from waigaoqiao_iecs_traffic import truck_envelope


def mark_quay_exit(route):
    """Locate the outbound bridge on a validated quay-to-parking leg."""
    # In quay coordinates the apron ends at y=717. Locate the first
    # southbound crossing, then look for queue space beyond the apron.
    holds = []
    thresholds = iter((640., 560., 480., 400.))
    target = next(thresholds)
    for i, sample in enumerate(route.samples):
        x, y = quay_coordinates(sample[:2])
        if y < 700. and not hasattr(route, 'bridge_x'):
            route.bridge_x = x
        if y <= target:
            holds.append(route.distances[i])
            target = next(thresholds, None)
            if target is None:
                break
    route.bridge_holds = tuple(reversed(holds))


class DetourLeg(RouteLeg):
    """Preserve the already travelled position and protocol progress on a new leg."""

    def __init__(self, original, distance, onward):
        prefix = [p for p, d in zip(original.samples, original.distances) if d < distance - 1e-7]
        super().__init__([*prefix, *onward.samples])
        self.original, self.onward = original, onward
        self.return_lane = getattr(original, 'return_lane', None)
        if hasattr(original, 'bridge_holds'):
            mark_quay_exit(self)
        self.join = distance
        self.join_progress = original.progress_at_distance(distance)

    def distance_at_progress(self, progress):
        if progress <= self.join_progress:
            return self.original.distance_at_progress(progress)
        return self.join + self.onward.distance_at_progress(
            (progress - self.join_progress) / (1. - self.join_progress))

    def progress_at_distance(self, distance):
        if distance <= self.join:
            return self.original.progress_at_distance(distance)
        return self.join_progress + (1. - self.join_progress) * self.onward.progress_at_distance(distance - self.join)

    @staticmethod
    def segment(samples):
        # Reservations use segments only for geometry, not protocol progress.
        return RouteLeg(samples)


def quay_blocked(route, distance, carriageway, poses, vehicle, lookahead=85.):
    start = route.pose(distance)
    if not carriageway or not carriageway[0] <= quay_coordinates(start[:2])[1] <= carriageway[1]:
        return False
    # Start looking while there is still room to change lanes, rather than
    # waiting until the vehicle is already at minimum following distance.
    lookahead = min(lookahead, route.length - distance)
    obstacles = [(key, truck_envelope(pose)) for key, pose in poses.items() if key != vehicle
                 and hypot(start[0]-pose[0], start[1]-pose[1]) <= lookahead + FOLLOW_DISTANCE + 4.]
    return bool(obstacles) and _safe_distance(route, distance, lookahead, obstacles)[0] < lookahead - 1e-6


def plan_quay_bypass(roads, *args):
    """Only immutable survey data are shared with the Kit update thread."""
    local = copy(roads)
    for name in ('_lane_cells', '_links', '_lane_allowed', '_fixture_cost', '_quay_docks'):
        setattr(local, name, getattr(roads, name).copy())
    return blocked_quay_detour(local, *args)


def blocked_quay_detour(roads, route, distance, destination, carriageway, poses, vehicle):
    """Find an obstacle-free forward link; leave swept collision control active."""
    if not quay_blocked(route, distance, carriageway, poses, vehicle):
        return None
    start = route.pose(distance)
    obstacles = [(key, truck_envelope(pose)) for key, pose in poses.items() if key != vehicle]

    # Stay on this side of the painted median throughout the initial merge.
    previous = roads._quay_docks.get(start)
    roads._quay_docks[start] = carriageway
    try:
        links = tuple(roads._nearby_links(start, True))
    finally:
        if previous is None:
            roads._quay_docks.pop(start, None)
        else:
            roads._quay_docks[start] = previous
    for link in links:
        try:
            lane = getattr(route, 'return_lane', None)
            options = {'return_lane': lane} if lane else {}
            onward = RouteLeg(roads._build_route(start, destination, starts=(link,), **options))
        except ValueError:
            continue
        probe = min(85., onward.length)
        allowed, _ = _safe_distance(onward, 0., probe, obstacles)
        if allowed >= probe - 1e-6:
            candidate = DetourLeg(route, distance, onward)
            # A lateral bypass must not silently send an empty truck past
            # its assigned bridge to a different one hundreds of metres away.
            if hasattr(route, 'bridge_x') and abs(candidate.bridge_x - route.bridge_x) > 15.:
                continue
            return candidate
    return None
