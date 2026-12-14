"""Replan a blocked quay departure within its surveyed carriageway."""

from math import hypot

from build_waigaoqiao_ground import quay_coordinates
from waigaoqiao_iecs_batch import RouteLeg
from waigaoqiao_iecs_edge_traffic import FOLLOW_DISTANCE, _safe_distance
from waigaoqiao_iecs_traffic import truck_envelope


class DetourLeg(RouteLeg):
    """Preserve the already travelled position and protocol progress on a new leg."""

    def __init__(self, original, distance, onward):
        prefix = [p for p, d in zip(original.samples, original.distances) if d < distance - 1e-7]
        super().__init__([*prefix, *onward.samples])
        self.original, self.onward = original, onward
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


def blocked_quay_detour(roads, route, distance, destination, carriageway, poses, vehicle):
    """Find an obstacle-free forward link; leave swept collision control active."""
    start = route.pose(distance)
    if not carriageway or not carriageway[0] <= quay_coordinates(start[:2])[1] <= carriageway[1]:
        return None
    obstacles = [(key, truck_envelope(pose)) for key, pose in poses.items() if key != vehicle]
    if not obstacles:
        return None
    # Start looking while there is still room to change lanes, rather than
    # waiting until the vehicle is already at minimum following distance.
    lookahead = min(85., route.length - distance)
    clear, _ = _safe_distance(route, distance, lookahead, obstacles)
    if clear >= lookahead - 1e-6:
        return None
    if all(hypot(start[0] - body[0], start[1] - body[1]) > lookahead + FOLLOW_DISTANCE
           for _, body in obstacles):
        return None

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
            onward = RouteLeg(roads._build_route(start, destination, starts=(link,)))
        except ValueError:
            continue
        probe = min(85., onward.length)
        allowed, _ = _safe_distance(onward, 0., probe, obstacles)
        if allowed >= probe - 1e-6:
            return DetourLeg(route, distance, onward)
    return None
