"""Operator-initiated, command-scoped rerouting for the Waisi AIV simulation."""

from bisect import bisect_left
from copy import copy
from dataclasses import dataclass, replace
from math import floor, hypot

from build_waigaoqiao_ground import quay_coordinates
from waigaoqiao_iecs_batch import RouteLeg, TRUCK_SPEED
from waigaoqiao_iecs_edge_traffic import FOLLOW_DISTANCE, _safe_distance
from waigaoqiao_iecs_quay_detour import DetourLeg
from waigaoqiao_iecs_routes import LANE_INDEX_CELL, PARKING_RETURN_LANES, _project
from waigaoqiao_iecs_traffic import BODY_HALF_WIDTH, truck_envelope


@dataclass
class _Request:
    run: str
    command: str
    count: int
    pending: bool = True
    message: str = '正在重新规划'
    future: object = None


def replan_info(scene, key):
    request = getattr(scene, '_aiv_replans', {}).get(key)
    if not request or request.run != (scene.batch or {}).get('run_id'):
        return dict(pending=False, count=0, message='')
    return dict(pending=request.pending, count=request.count, message=request.message)


def request_replan(runtime, key):
    """Record intent on the Kit thread. Bind it to this exact drive command."""
    if not runtime.aiv_only or runtime.closed or runtime.last_error:
        raise ValueError('请先开启 AIV 大规模测试')
    if runtime.paused:
        raise ValueError('请先继续调度，再重新规划')
    scene = runtime.scene
    batch = scene.batch or {}
    dispatcher = getattr(runtime, 'local_dispatch', None)
    if dispatcher and dispatcher.run_id != batch.get('run_id'):
        raise ValueError('新一轮行驶路线尚未就绪')
    order = next((job for job in batch.get('orders', ()) if job.get('vehicle') == key), None)
    command = scene.truck_commands.get(key)
    progress = scene.traffic.progress.get(key) if command else None
    if (not order or order['status'] != 'running' or not progress or progress.fraction >= 1.
            or command[0][0] != batch.get('run_id') or progress.token != ('AIV', command[0][1])):
        raise ValueError('车辆当前没有进行中的行驶路段')
    previous = replan_info(scene, key)
    if previous['pending']:
        raise ValueError('该车正在重新规划，请等待计算结果')
    if not hasattr(scene, '_aiv_replans'):
        scene._aiv_replans = {}
    scene._aiv_replans[key] = _Request(*command[0], previous['count'])
    return '已申请重新规划，将保留当前任务和交接位'


def _traffic_costs(roads, obstacles):
    """Add a merge penalty to occupied surveyed links, using worker-private caches."""
    for pose in obstacles:
        x, y = point = quay_coordinates(pose[:2])
        index = floor(x / LANE_INDEX_CELL), floor(y / LANE_INDEX_CELL)
        occupied = set()
        for key, i in roads._lane_cells.get(index, ()):
            a, b = roads.lanes[key].points[i:i+2]
            t = _project(point, a, b)
            if hypot(a[0] + t*(b[0]-a[0]) - x, a[1] + t*(b[1]-a[1]) - y) < BODY_HALF_WIDTH:
                occupied.add(key)
        for key in occupied:
            cost = roads._lane_fixture_cost(key) if roads.clearance else roads._fixture_cost.get(key, 0.)
            roads._fixture_cost[key] = cost + 2 * FOLLOW_DISTANCE


def _blocked(route, distance, obstacles):
    look = min(90., route.length - distance)
    return bool(_safe_distance(route, distance, look, obstacles)[1])


def _plan(roads, route, join, obstacles, lane):
    # Never mutate the compiled layout, the disk route cache or a USD prim here.
    local = copy(roads)
    for attr in ('_lane_cells', '_links', '_lane_allowed', '_fixture_cost', '_quay_docks'):
        setattr(local, attr, getattr(roads, attr).copy())
    _traffic_costs(local, obstacles.values())
    bodies = [(key, truck_envelope(pose)) for key, pose in obstacles.items()]
    blocked = _blocked(route, join, bodies)
    start, target = route.pose(join), route.samples[-1]
    carriageway = local._quay_docks.get(route.samples[0])
    if carriageway and carriageway[0] <= quay_coordinates(start[:2])[1] <= carriageway[1]:
        local._quay_docks[start] = carriageway
    links = local._road_options(start, True)
    best = None
    # If a stopped vehicle blocks the best A* connection, try each legal merge
    # individually. Keep the original route unless there is a real improvement.
    groups = ((link,) for link in links) if blocked else (links,)
    for starts in groups:
        try:
            samples = local._build_route(start, target, starts=starts, return_lane=lane)
            onward = RouteLeg(samples)
        except ValueError:
            continue
        if samples[0] != start or samples[-1] != target or _blocked(onward, 0., bodies):
            continue
        if lane and not local.uses_return_lane(samples, lane):
            continue
        if best and onward.travel_time >= best.onward.travel_time:
            continue
        candidate = DetourLeg(route, join, onward)
        if hasattr(route, 'bridge_x') and abs(candidate.bridge_x - route.bridge_x) > 15.:
            continue
        # Reject long loops or a marginal shortcut that adds a merge.
        if candidate.travel_time > route.travel_time + (5. if blocked else -2.):
            continue
        candidate.manual = True
        best = candidate
    return best


def _commit(scene, key, row, commands, poses, departures, candidate):
    command = commands[key]
    progress = scene.traffic.progress[key]
    if not candidate:
        return '未找到更优的安全路线，保留原路线'
    if (candidate.original is not command.route or progress.distance > candidate.join
            or progress.parking_entry or candidate.samples[-1] != command.route.samples[-1]):
        return '车辆已通过变道点或路线已更新，保留当前路线'
    obstacles = [(other, truck_envelope(pose)) for other, pose in poses.items() if other != key]
    if _blocked(candidate, candidate.join, obstacles):
        return '新路线已有车辆占用，保留原路线'
    if (candidate.travel_time > command.route.travel_time - 2.
            and not _blocked(command.route, candidate.join, obstacles)):
        return '前方已放行，保留原路线'
    # The device continues to request progress on its original clock. A
    # longer replacement must not squeeze the drive into the old duration.
    candidate.replan_duration = max(command.duration, candidate.onward.travel_time / (1. - candidate.join_progress))
    updated = replace(command, route=candidate, duration=candidate.replan_duration)
    live = {}
    for other, trip in commands.items():
        p = scene.traffic.progress.get(other)
        if (other != key and p and p.token == trip.token and p.admitted
                and p.fraction < 1. and trip.route):
            live[other] = trip, p.distance
    reason = scene.traffic.reservations.claim(key, updated, live, poses, departures)
    if reason:
        return '保留原路线，' + reason
    # Keep the device's command, order, progress, parking assignment and dock.
    # The ordinary traffic step will acquire this new leg before it can move.
    scene.truck_detours[row['runId'], row['commandId']] = candidate
    commands[key] = updated
    if command.egress:
        departures[key] = candidate
    progress.admitted, progress.egress = False, ()
    return '已切换到新路线，按路权通行'


def apply_replans(scene, rows, commands, poses, departures, now):
    """Poll workers on the Kit thread immediately before traffic.step()."""
    for key, request in getattr(scene, '_aiv_replans', {}).items():
        command, row = commands.get(key), rows.get(key)
        if command and hasattr(command.route, 'replan_duration'):
            commands[key] = command = replace(command, duration=command.route.replan_duration)
        if not request.pending:
            continue
        progress = scene.traffic.progress.get(key)
        if (not command or not command.route or not row or not progress
                or (row.get('runId'), row.get('commandId')) != (request.run, request.command)
                or progress.token != command.token or progress.fraction >= 1.):
            if request.future:
                request.future.cancel()
            request.future = None
            request.pending, request.message = False, '当前行驶工步已结束'
            continue
        if row.get('status') == 'paused':
            continue
        try:
            if not request.future:
                route = command.route
                # Preserve all already approved travel. Do not cut across the
                # charging bays, exit turn or the reverse-in parking maneuver.
                ahead = 3 * TRUCK_SPEED if key in scene.traffic.moving else 0.
                join = progress.distance + ahead
                if command.parking == 'leave':
                    join = max(join, scene.traffic.reservations.merge_end(route))
                index = bisect_left(route.distances, join)
                if progress.parking_entry or route.length - join < 2 * FOLLOW_DISTANCE:
                    request.pending, request.message = False, '已进入最后停靠段，保留原路线'
                    continue
                lane = getattr(route, 'return_lane', None) or PARKING_RETURN_LANES.get(row.get('return_lane'))
                others = {k: p for k, p in poses.items() if k != key}
                args = scene.roads, route, route.distances[index], others, lane
                if scene.road_executor:
                    request.future = scene.road_executor.submit(_plan, *args)
                    continue
                result = _plan(*args)
            elif not request.future.done():
                continue
            else:
                result = request.future.result()
            request.message = _commit(scene, key, row, commands, poses, departures, result)
            request.count += 1
        except (ValueError, RuntimeError, LookupError, ArithmeticError) as error:
            request.message = '保留原路线，' + str(error)
        request.pending, request.future = False, None
