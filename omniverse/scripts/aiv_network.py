"""World-space picking and temporary USD drawings for the surveyed AIV graph."""
from dataclasses import dataclass
import math

from pxr import Sdf, Usd, UsdGeom, UsdShade

from build_waigaoqiao_ground import MeshBatch, QUAY_ANGLE, ROAD_Z, east_north, quay_coordinates, rgb
from waigaoqiao_arrows import arrow_head, line_distances, line_point, paint_strip
from waigaoqiao_iecs_routes import LANE_INDEX_CELL, _project


@dataclass(frozen=True)
class LaneHit:
    lane: str
    distance: float  # metres along the directed lane
    offset: float    # unsigned distance from the click to the closest point
    pose: tuple      # east, north, pavement z, heading (radians)


def _nearby_segments(roads, point, radius, straight_only):
    # SurveyRoads indexes straight lanes, the only valid destinations by default.
    if not straight_only or radius > 4 * LANE_INDEX_CELL:
        # Bound a lane by its arclength from each endpoint. This also keeps a
        # port-wide radius from enumerating an unbounded grid of empty cells.
        for key, lane in roads.lanes.items():
            if straight_only and lane.turn != '1':
                continue
            if (math.dist(point, lane.points[0]) <= radius + lane.length and
                    math.dist(point, lane.points[-1]) <= radius + lane.length):
                for i in range(len(lane.points) - 1):
                    yield key, i
        return
    x, y = point

    def cells(v):
        return range(math.floor((v - radius) / LANE_INDEX_CELL),
                     math.floor((v + radius) / LANE_INDEX_CELL) + 1)

    yield from set().union(*(roads._lane_cells.get((i, j), ()) for i in cells(x) for j in cells(y)))


def snap_to_lane(roads, x, y, *, max_distance=4., closed=(), yaw=None,
                 max_angle=math.radians(45.), straight_only=True):
    """Find the nearest usable lane in metres, optionally matching a vehicle heading."""
    if not all(math.isfinite(v) for v in (x, y, max_distance)) or max_distance < 0:
        return None
    if yaw is not None and (not math.isfinite(yaw) or not math.isfinite(max_angle) or max_angle < 0):
        return None
    point = quay_coordinates((x, y))
    max_distance += 1e-8  # tolerate round-off in the east/north to quay rotation
    excluded = set(closed)
    nearest = {}
    for key, index in _nearby_segments(roads, point, max_distance, straight_only):
        if key in excluded:
            continue
        a, b = roads.lanes[key].points[index:index + 2]
        fraction = _project(point, a, b)
        px, py = (u + fraction * (v - u) for u, v in zip(a, b))
        offset = math.dist(point, (px, py))
        if offset > max_distance:
            continue
        distance = roads.distances[key][index] + fraction * math.dist(a, b)
        if key not in nearest or (offset, distance) < nearest[key]:
            nearest[key] = offset, distance
    # Test pavement and fixtures only on the few candidates near the click.
    for key in sorted(nearest, key=lambda k: (nearest[k][0], k)):
        offset, distance = nearest[key]
        p, heading = roads._lane_position(key, distance)
        heading = math.remainder(heading + QUAY_ANGLE, math.tau)
        if yaw is not None and abs(math.remainder(heading - yaw, math.tau)) > max_angle:
            continue
        if not roads._lane_is_paved(key):
            continue
        east, north = east_north(p)
        z = roads.pavement.height(east, north)
        if z is None or (roads.clearance and roads.clearance.first_obstacle(east, north, heading)):
            continue
        return LaneHit(key, distance, offset, (east, north, z, heading))
    return None


OVERLAY_PATH = '/World/AivNetworkDebug'


def _strip(batch, key, points, width, z):
    faces = (paint_strip(a, b, width) for a, b in zip(points, points[1:]) if math.dist(a, b) > .001)
    batch.feature(key, faces, z)


def _directions(batch, points, distances, width, z, *, shared=False):
    length = distances[-1]
    count = max(1, math.ceil(length / 45.))
    # Bidirectional survey records share a centreline. Stagger their arrows
    # along the lane to avoid painting two opposing heads on top of each other.
    half = min(width * .77, length * (.19 if shared else .34))
    for i in range(count):
        center = length * (i + (.28 if shared else .5)) / count
        a = line_point(points, distances, center - half)
        b = line_point(points, distances, center + half)
        if math.dist(a, b) > .001:
            batch.polygon(arrow_head(a, b, min(width, length * .5)), z)


def _write(batch, stage, path, color):
    mesh = batch.write(stage, path, color)
    if not mesh:
        return
    # A small emissive component keeps the same overlays legible in night mode.
    material = UsdShade.Material.Define(stage, path + '/Material')
    shader = UsdShade.Shader.Define(stage, path + '/Material/Surface')
    shader.CreateIdAttr('UsdPreviewSurface')
    shader.CreateInput('diffuseColor', Sdf.ValueTypeNames.Color3f).Set(rgb(color))
    shader.CreateInput('emissiveColor', Sdf.ValueTypeNames.Color3f).Set(rgb(color) * .6)
    shader.CreateOutput('surface', Sdf.ValueTypeNames.Token)
    material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), 'surface')
    UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(material)


def _draw_topology(stage, roads, path):
    # All PortMapData surfaces are horizontal. Use a common height just above
    # the surveyed road paint, avoiding 84k individual pavement queries.
    lanes, turns, arrows, branches = MeshBatch(), MeshBatch(), MeshBatch(), MeshBatch()
    allowed = {key for key in roads.lanes if roads._lane_allowed.get(key) is not False}
    ends = {(lane.points[0], lane.points[-1]) for key, lane in roads.lanes.items() if key in allowed}
    for key, lane in roads.lanes.items():
        if key not in allowed:
            continue
        points = [east_north(p) for p in lane.points]
        straight = lane.turn == '1'
        _strip(lanes if straight else turns, key, points, .22 if straight else .12,
               ROAD_Z + (.145 if straight else .125))
        _directions(arrows, points, roads.distances[key], 1.18 if straight else .72, ROAD_Z + .18,
                    shared=(lane.points[-1], lane.points[0]) in ends)
        if sum(target in allowed for target, _ in roads.next[key]) > 1:
            x, y = points[-1]
            branches.polygon([(x - .6, y), (x, y - .6), (x + .6, y), (x, y + .6)], ROAD_Z + .17)
    _write(lanes, stage, path + '/Lanes', '29DCFF')
    _write(turns, stage, path + '/Turns', 'A98BFF')
    _write(arrows, stage, path + '/Directions', 'FFBF38')
    _write(branches, stage, path + '/Branches', 'FFF5C9')


class NetworkOverlay:
    """One removable session layer, with independent topology, closures and route."""

    def __init__(self, stage, roads):
        self.stage = stage
        self.roads = roads
        self._drawing = Usd.Stage.CreateInMemory('aiv_network.usda')
        UsdGeom.Scope.Define(self._drawing, OVERLAY_PATH)
        self.layer = self._drawing.GetRootLayer()
        stage.GetSessionLayer().subLayerPaths.insert(0, self.layer.identifier)

    def _publish(self, drawing, path):
        # Only a single composed stage change is needed per operation.
        with Sdf.ChangeBlock():
            Sdf.CopySpec(drawing.GetRootLayer(), path, self.layer, path)

    def show_network(self, visible=True):
        path = OVERLAY_PATH + '/Topology'
        prim = self._drawing.GetPrimAtPath(path)
        if prim:
            token = UsdGeom.Tokens.inherited if visible else UsdGeom.Tokens.invisible
            UsdGeom.Imageable(prim).CreateVisibilityAttr().Set(token)
        elif visible:
            drawing = Usd.Stage.CreateInMemory()
            UsdGeom.Scope.Define(drawing, path)
            _draw_topology(drawing, self.roads, path)
            self._publish(drawing, path)

    def show_closed(self, lanes):
        path = OVERLAY_PATH + '/Closed'
        batch = MeshBatch()
        for key in sorted(set(lanes)):
            points = [east_north(p) for p in self.roads.lanes[key].points]
            _strip(batch, key, points, .94, ROAD_Z + .33)
        if not batch.points:
            self._drawing.RemovePrim(path)
            return
        drawing = Usd.Stage.CreateInMemory()
        _write(batch, drawing, path, 'FF373E')
        self._publish(drawing, path)

    def show_route(self, samples):
        """Highlight one world-space route and its target. An empty iterable clears it."""
        path = OVERLAY_PATH + '/Route'
        points = [tuple(p[:2]) for p in samples]
        if not points:
            self._drawing.RemovePrim(path)
            return
        drawing = Usd.Stage.CreateInMemory()
        UsdGeom.Scope.Define(drawing, path)
        route, arrows = MeshBatch(), MeshBatch()
        _strip(route, 'route', points, .76, ROAD_Z + .22)
        _directions(arrows, points, line_distances(points), 2., ROAD_Z + .24)
        x, y = points[-1]
        ring = [(x + 2.5 * math.cos(t * math.tau / 40), y + 2.5 * math.sin(t * math.tau / 40))
                for t in range(41)]
        _strip(route, 'target', ring, .49, ROAD_Z + .25)
        _write(route, drawing, path + '/Path', '22F087')
        _write(arrows, drawing, path + '/Directions', 'DFFFF2')
        self._publish(drawing, path)

    def close(self):
        paths = self.stage.GetSessionLayer().subLayerPaths
        if self.layer.identifier in paths:
            paths.remove(self.layer.identifier)
