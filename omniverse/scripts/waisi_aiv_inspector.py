"""Read-only, simulated-time telemetry for the Waisi IECS workbench.

The engine owns the authoritative progress, reservations and surveyed paths.
Never call truck_route(), claim() or a planner from an inspector refresh.
"""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from math import cos, sin, floor, hypot, dist
import re

from build_waigaoqiao_ground import QUAY_ANGLE, ROAD_Z, east_north, quay_coordinates
from iecs_edge_identity import display_wait
from waigaoqiao_iecs_edge_traffic import CROSSING_STRIDE, BODY_REACH
from waigaoqiao_iecs_routes import LANE_INDEX_CELL
from waigaoqiao_road_clearance import CELL_M
from waisi_aiv_replan import replan_info


LAYERS = ('plan', 'granted', 'pending', 'conflict', 'detour', 'topology', 'prediction')
_VEHICLE = re.compile(r'（(AIV\d+|EXT-\d+)）')
_MOVING = {'stage': '前往候车位', 'approach': '前往取箱', 'transport': '前往堆场', 'return': '空车返场'}


def _cells(x, y, radius, size):
    for i in range(floor((x-radius)/size), floor((x+radius)/size)+1):
        for j in range(floor((y-radius)/size), floor((y+radius)/size)+1):
            yield i, j


def _outline(pose):
    """The original 13.697 x 3.064 m AIV, centred on its deck reference."""
    x, y, z, yaw = pose
    u, v = cos(yaw), sin(yaw)
    box = [(x + a*u - b*v, y + a*v + b*u, z)
           for a, b in ((6.85, 1.532), (-6.85, 1.532), (-6.85, -1.532), (6.85, -1.532))]
    return box + box[:1]


class _Lanes:
    """Match direction and location to the survey's lane-vector IDs.

    The routing cache contains poses rather than IDs. Index the original
    centreline segments, including turns, once per survey (not per wave).
    """
    cell = 10.

    def __init__(self, roads):
        self.roads = roads
        self.tiles = defaultdict(list)
        self.ahead = {}
        for key, lane in roads.lanes.items():
            for i, ((ax, ay), (bx, by)) in enumerate(zip(lane.points, lane.points[1:])):
                length = hypot(bx-ax, by-ay)
                if length < 1e-6:
                    continue
                segment = (key, ax, ay, (bx-ax)/length, (by-ay)/length, length,
                           lane.length - roads.distances[key][i])
                for x in range(floor((min(ax,bx)-2.5)/self.cell), floor((max(ax,bx)+2.5)/self.cell)+1):
                    for y in range(floor((min(ay,by)-2.5)/self.cell), floor((max(ay,by)+2.5)/self.cell)+1):
                        self.tiles[x, y].append(segment)

    def match(self, pose):
        x, y = quay_coordinates(pose[:2])
        angle = pose[3] - QUAY_ANGLE
        ux, uy = cos(angle), sin(angle)
        best, name, left = 2.5**2, None, 0.
        tile = floor(x/self.cell), floor(y/self.cell)
        for key, ax, ay, dx, dy, length, remain in self.tiles.get(tile, ()):
            align = dx*ux + dy*uy
            if align < .65 or self.roads._lane_allowed.get(key) is False:
                continue
            offset = max(0., min(length, (x-ax)*dx + (y-ay)*dy))
            score = (ax+dx*offset-x)**2 + (ay+dy*offset-y)**2 + 4.*(1.-align)
            if score < best:
                best, name, left = score, key, remain-offset
        return name, left

    def identify(self, key, pose, route, distance):
        current, left = self.match(pose)
        if not route:
            return current, None
        # The next lane is taken from the actual future trajectory, never an
        # arbitrary connected edge. Cache the lookahead while on the same lane.
        prev = self.ahead.get(key)
        if prev and prev[:2] == (route, current) and prev[2] <= distance < prev[3]:
            return current, prev[4]
        next_id = None
        probe = distance + max(1., left + 1.)
        limit = min(route.length, probe + 240.)
        while probe <= limit:
            name, ahead = self.match(route.pose(probe))
            if name and name != current:
                next_id = name
                break
            probe += max(4., ahead + 1.)
        self.ahead[key] = route, current, distance, probe if next_id else distance+40., next_id
        return current, next_id

    def topology(self, pose):
        x, y = quay_coordinates(pose[:2])
        # Use the road index for the local lane centre lines. Displaying every
        # possible turning combination instead would obscure the intersections.
        shown = set()
        for tile in _cells(x, y, 90., LANE_INDEX_CELL):
            for key, i in sorted(self.roads._lane_cells.get(tile, ())):
                if (key, i) in shown or self.roads._lane_allowed.get(key) is False:
                    continue
                shown.add((key, i))
                (ax, ay), (bx, by) = self.roads.lanes[key].points[i:i+2]
                length = hypot(bx-ax, by-ay)
                if length < 1e-6:
                    continue
                ux, uy = (bx-ax)/length, (by-ay)/length
                offset = max(0., min(length, (x-ax)*ux + (y-ay)*uy))
                if hypot(ax+ux*offset-x, ay+uy*offset-y) > 90.:
                    continue
                start = max(0., offset-95.)
                end = min(length, offset+95.)
                yield [(*east_north((ax+t*ux, ay+t*uy)), ROAD_Z) for t in (start, end)]


def _active_route(scene, key, row, job):
    prior = scene.truck_commands.get(key)
    token = row.get('runId'), row.get('commandId')
    if not job or not prior or token != prior[0] or row.get('orderId') != job['id']:
        return None, None
    progress = scene.traffic.progress.get(key)
    if not progress or progress.token != ('AIV', token[1]):
        return None, None
    leg = scene.truck_detours.get(token)
    if not leg:
        leg = scene.return_options.get(token[1], {}).get(row.get('return_lane'))
    if not leg:
        leg = scene.legs.get(prior[1:])
    return (leg, progress) if leg and not isinstance(leg, str) else (None, None)


def _plan(scene, job, row):
    """Keep the global plan visible beneath any live detour."""
    key = job['vehicle']
    origin = key
    for step in job['steps']:
        if step['device'] != key or step['status'] == 'skipped':
            continue
        command = step['command_id']
        if step['operation'] == 'stage' and not job.get('stage_departure'):
            continue
        target = scene.stage_assignments.get(command) or scene.order_station(job['id'], step['target_device'])
        lane = row.get('return_lane') if row.get('commandId') == command else step.get('return_lane')
        leg = scene.return_options.get(command, {}).get(lane)
        if not leg:
            leg = scene.legs.get((origin, target))
        if leg and not isinstance(leg, str):
            yield leg
        origin = target


def _waiting(job, row, progress, reason, moving):
    if not job or not row.get('online') or row.get('fault') or moving:
        return ''
    if progress and progress.fraction < 1.:
        return reason or ('' if progress.admitted else '等待道路区段放行')
    if job.get('wait_reason'):
        return job['wait_reason']
    if job.get('staging_wait'):
        return '等待设备和交接位放行'
    if progress and row['operation'] in ('approach', 'transport'):
        loading = row['operation'] == 'approach'
        device = job['source_device' if loading else 'target_device']
        return f"等待 {device} {'装' if loading else '卸'}箱交接"
    return ''


def _permit(scene, row, route, progress, reason):
    """Return the current claim boundary, clipped at temporary yield points."""
    if not progress or progress.fraction >= 1.:
        return 0., None
    d = progress.distance
    if not progress.admitted:
        return d, '待预约'
    if reason:
        return d, '等待放行'
    end = route.length
    if progress.egress:
        end = progress.egress[0].length
    elif row['operation'] == 'return' and not progress.parking_entry:
        if parts := scene.traffic.reservations.return_legs.get(route):
            end = parts[0].length
    for (a, b, start_a, start_b), leader in scene.traffic.turn_owners.items():
        if progress.token in (a, b) and leader != row['id']:
            start = start_a if progress.token == a else start_b
            end = min(end, max(d, start - BODY_REACH - CROSSING_STRIDE))
    return end, '已授权' if end >= route.length else '部分授权'


@dataclass
class _Track:
    job_id: str = ''
    wait_s: float = 0.
    reason: str = ''
    speed: float = 0.
    token: tuple = ()
    distance: float = 0.
    replans: int = 0
    detour: object = None


class AivInspector:
    """Keep only the latest frame and per-vehicle simulation counters."""
    def __init__(self):
        self.scene = self.lanes = self.run = self.now = None
        self.tracks = {}
        self.active = {}
        self.registry = {}
        self.lines = {}
        self.paused = False

    def update(self, scene, state):
        batch = state.get('job_batch') or {}
        run, now = batch.get('run_id'), state['elapsed_s']
        if self.run != run or self.now is None or now < self.now:
            self.tracks.clear()
            self.lines.clear()
            self.now = now
        self.paused = state['status'] == 'paused'
        dt = 0. if self.paused else now-self.now
        self.scene, self.run, self.now = scene, run, now
        self.registry = state.get('registry_devices') or scene.scale_profiles or {}
        if self.lanes is None or self.lanes.roads.lanes is not scene.roads.lanes:
            self.lanes = _Lanes(scene.roads)
        elif self.lanes.roads is not scene.roads:
            self.lanes.roads = scene.roads
            self.lanes.ahead.clear()
        jobs = {}
        for job in batch.get('orders', ()):
            key = job.get('vehicle')
            if key and (job['status'] == 'running' or job['status'] == 'queued' and key not in jobs):
                jobs[key] = job
        self.active = {}
        for row in state['devices']:
            key = row['id']
            if row['role'] != 'AIV' or key not in scene.trucks.vehicles:
                continue
            profile = self.registry.get(key, {})
            if profile.get('vehicle_type', 'aiv' if row.get('machType') == 'AIV' else '') != 'aiv':
                continue
            job = jobs.get(key)
            identity = job['id'] if job else ''
            record = self.tracks.get(key)
            if not record or record.job_id != identity:
                self.tracks[key] = record = _Track(identity, replans=record.replans if record else 0)
            leg, progress = _active_route(scene, key, row, job)
            distance = progress.distance if progress else 0.
            token = progress.token if progress else ()
            moved = distance - record.distance if token == record.token else 0.
            record.speed = max(0., moved/dt) if dt else 0.
            record.distance, record.token = distance, token
            if (leg and (detour := scene.truck_detours.get((run, row['commandId'])))
                    and not getattr(detour, 'manual', False) and detour is not record.detour):
                record.replans += 1
                record.detour = detour
            if not self.paused:
                reason = _waiting(job, row, progress, scene.traffic_wait.get(key), moved > 1e-7)
                record.wait_s = record.wait_s + dt if reason and record.reason else 0.
                record.reason = reason or ''
            self.active[key] = row, job, leg, progress

    def _card(self, key, row, job, leg, progress):
        scene, track = self.scene, self.tracks[key]
        actor = scene.trucks.vehicles[key]
        xyz, yaw = tuple(actor['floor']), actor['heading']
        name = self.registry.get(key, {}).get('display_name') or row.get('machNo') or key
        if scene.parking_test((*xyz, yaw)):
            current = '停车位' if dist(xyz[:2], scene.stops[key][:2]) < .1 else '停车场通道'
            following = (scene.roads._parking_lanes.get(scene.stops[key], (None,))[0]
                         if leg and row['operation'] in ('stage', 'approach') else None)
        else:
            current, following = self.lanes.identify(key, (*xyz, yaw), leg, track.distance)
        _, permission = _permit(scene, row, leg, progress, track.reason)
        if not row['online'] or row.get('fault'):
            status = '设备故障' if row.get('fault') else '离线'
        elif not job:
            status = '待派单'
        elif job['status'] == 'queued' and not progress:
            status = '排队中'
        elif track.reason:
            status = '等待交接' if progress and progress.fraction >= 1. else '等待通行'
        elif not progress:
            status = '已接单'
        elif progress.fraction >= 1.:
            status = '已到位'
        elif row['operation'] == 'transport' and job['target_device'].startswith('STS'):
            status = '前往岸桥'
        else:
            status = _MOVING.get(row['operation'], '行驶中')
        start = job.get('source') if job else None
        end = job.get('target') if job else None
        source, target = (row.get('source'), row.get('target')) if progress else (start, end)
        def location(value, endpoint):
            if value == 'PARK-'+key:
                return f'{name} 车位'
            if endpoint and endpoint.startswith('STS') and value:
                station = self.registry.get(endpoint, {}).get('display_name') or endpoint
                return f'{station} · {value}'
            return value
        manual = replan_info(scene, key)
        duration = getattr(leg, 'replan_duration', row.get('duration_s', 0.))
        can_replan = bool(scene.scale_profiles and not self.paused and progress and progress.fraction < 1.
                          and job['status'] == 'running' and not manual['pending']
                          and row['online'] and not row.get('fault') and row['operation'] in _MOVING)
        return dict(id=key, name=name, xyz=xyz, yaw=yaw, loaded=key in scene.loads,
                    waiting=bool(track.reason), wait_s=round(track.wait_s, 2),
                    wait_reason=display_wait(track.reason, self.registry) or None, status=status,
                    task=track.job_id or None, source=location(source, row.get('sourceDevice') if progress else None),
                    target=location(target, row.get('targetDevice') if progress else None),
                    task_source=start, task_target=end, speed_kmh=round(3.6*track.speed, 1),
                    remaining_m=round(max(0., leg.length-track.distance), 1) if leg else None,
                    eta_s=round((1-progress.fraction)*duration, 1) if progress else None,
                    lane=current, next_lane=following, permission=permission, replans=track.replans+manual['count'],
                    can_replan=can_replan, replan_pending=manual['pending'], replan_message=manual['message'])

    def snapshot(self, selected='', layers=None):
        cards = [self._card(key, *data) for key, data in self.active.items()]
        return dict(vehicles=cards, layers=self.layer_paths(selected, layers))

    def layer_paths(self, selected, layers):
        # Kit samples just the selected path, independent of the browser's card poll.
        enabled = set(LAYERS if layers is None else layers)
        result = {layer: [] for layer in LAYERS if layer in enabled}
        if selected in self.active and result:
            self._layers(selected, result)
        return result

    def _path(self, leg, start=0., end=None):
        # Cache simplified straight sections, retaining each change in course.
        # The exact, moving boundary points are inserted after simplification.
        if leg not in self.lines:
            keep = [0]
            for i in range(1, len(leg.samples)-1):
                a, b, c = leg.samples[keep[-1]], leg.samples[i], leg.samples[i+1]
                vx, vy = b[0]-a[0], b[1]-a[1]
                dx, dy = c[0]-b[0], c[1]-b[1]
                if (leg.distances[i] - leg.distances[keep[-1]] >= 22.
                        or vx*dx + vy*dy <= 0.
                        or abs(vx*dy-vy*dx) > .03*hypot(vx, vy)*hypot(dx, dy)):
                    keep.append(i)
            keep.append(len(leg.samples)-1)
            self.lines[leg] = [leg.distances[i] for i in keep], [leg.samples[i][:3] for i in keep]
        distances, points = self.lines[leg]
        end = leg.length if end is None else end
        return [leg.pose(start)[:3], *points[bisect_right(distances, start):bisect_left(distances, end)],
                leg.pose(end)[:3]]

    def _pose(self, key):
        truck = self.scene.trucks.vehicles[key]
        x, y, deck = truck['floor']
        return x, y, deck - truck['deck_height'], truck['heading']

    def _conflicts(self, key, pose, progress):
        scene = self.scene
        # Identify a stopped leader by its internal ID before display aliases
        # are substituted. Crossing ownership is keyed by command token.
        blockers = set(_VEHICLE.findall(scene.traffic_wait.get(key, '')))
        if progress:
            for pair, owner in scene.traffic.crossing_owners.items():
                if progress.token in pair and owner != key:
                    blockers.add(owner)
            for (a, b, start_a, start_b), leader in scene.traffic.turn_owners.items():
                if progress.token in (a, b) and leader != key:
                    leg = self.active[key][2]
                    yield _outline(leg.pose(start_a if progress.token == a else start_b))
        for blocker in sorted(blockers):
            if blocker in scene.trucks.vehicles:
                yield _outline(self._pose(blocker))
        # These are the same light poles, plinths and fixed platforms excluded
        # by the road planner. Deduplicate objects spanning several grid cells.
        if clearance := scene.roads.clearance:
            x, y, z = pose[:3]
            shown = set()
            for cell in _cells(x, y, 65., CELL_M):
                for cx, cy, _, _, name, polygon, _ in clearance.cells.get(cell, ()):
                    if name not in shown and len(polygon) >= 3 and hypot(cx-x, cy-y) <= 65.:
                        shown.add(name)
                        yield [(a, b, z) for a, b in (*polygon, polygon[0])]

    def _layers(self, key, result):
        row, job, leg, progress = self.active[key]
        pose = self._pose(key)
        if 'topology' in result:
            result['topology'] = list(self.lanes.topology(pose))
        if 'conflict' in result:
            result['conflict'] = list(self._conflicts(key, pose, progress))
        if 'plan' in result and job:
            result['plan'] = [self._path(path) for path in _plan(self.scene, job, row)]
            if leg and not result['plan']:
                result['plan'].append(self._path(leg))
        if not leg or progress.fraction >= 1.:
            return
        distance = progress.distance
        boundary, _ = _permit(self.scene, row, leg, progress, self.tracks[key].reason)
        if 'granted' in result and boundary > distance:
            result['granted'].append(self._path(leg, distance, boundary))
        if 'pending' in result and boundary < leg.length:
            result['pending'].append(self._path(leg, boundary))
        if 'detour' in result and (self.run, row['commandId']) in self.scene.truck_detours:
            result['detour'].append(self._path(leg, getattr(leg, 'join', distance)))
        duration = getattr(leg, 'replan_duration', row['duration_s'])
        if 'prediction' in result and duration > 0. and boundary > distance + .01:
            for seconds in (1., 2., 3.):
                fraction = min(1., progress.fraction + seconds/duration)
                target = min(boundary, leg.distance_at_progress(fraction))
                result['prediction'].append(_outline(leg.pose(target)))
                if target >= boundary:
                    break
