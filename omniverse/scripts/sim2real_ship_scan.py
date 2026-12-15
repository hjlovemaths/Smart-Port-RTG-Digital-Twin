"""Isolated Sim2Real replay of the CAD trolley's laser 110 and camera 104.

All positions are metres in the vessel frame, with z relative to the deck.
No Kit timeline, live stage, external PLC or RTG stream is used here.
"""
import asyncio
import json
import logging
import math
import threading

import numpy as np
from starlette.responses import JSONResponse

from sim2real_ship_scene import load_scene
from smartport.agent_panel import cad_ship_scan as laser, imported_sts
from smartport.agent_panel.imported_sts_spreader import BOX_LENGTH


LOGGER = logging.getLogger(__name__)
_SLOT = threading.Lock()
DT = laser.SAMPLE_PERIOD
GANTRY_SPEED = imported_sts.SPEEDS_M_PER_S['gantry']
CONTAINER_HEIGHT = 2.591
# Simulation tuning only. Section 4.5 does not prescribe braking parameters.
BRAKE = 1.0
SIDE_GUARD = .6
SOFT_ZONE = 2.
CRANES = ('STS_08', 'STS_09', 'STS_10', 'STS_11')
PARAMS = {
    'trolleySpeed': (2., 1., 4.),
    'hoistSpeed': (1., .5, 2.),
    'travelHeight': (16., 6., 21.),
    'clearance': (1., .2, 3.),
}


class InvalidSettings(ValueError):
    pass


def _settings(raw):
    if not isinstance(raw, dict) or raw.keys() - {'mode', 'crane', 'bay', 'row', 'locked', *PARAMS}:
        raise InvalidSettings('请检查船扫参数名。')
    mode = raw.get('mode', 'scan')
    if mode not in ('scan', 'landing'):
        raise InvalidSettings('请选择往返扫描或作业演示。')
    crane, locked = raw.get('crane', CRANES[0]), raw.get('locked', False)
    if crane not in CRANES or type(locked) is not bool:
        raise InvalidSettings('请选择有效的岸桥和开闭锁状态。')
    settings = dict(mode=mode, crane=crane, locked=locked)
    for key, (default, lo, hi) in PARAMS.items():
        value = raw.get(key, default)
        if type(value) not in (int, float) or not lo <= value <= hi:
            raise InvalidSettings(f'{key} 取值范围为 {lo:g}–{hi:g}。')
        settings[key] = value
    for key in ('bay', 'row'):
        if key in raw:
            if key == 'row' and mode == 'scan' and raw[key] is None:
                continue
            if type(raw[key]) is not int or raw[key] < 0:
                raise InvalidSettings('贝位和排号必须为非负整数。')
            settings[key] = raw[key]
    return settings


def _intersections(origin, inv, low, high):
    """Slab intersection for rays from one origin, including vertical faces."""
    a = (low - origin) * inv
    b = (high - origin) * inv
    entry = np.maximum(np.minimum(a, b).max(axis=-1), .1)
    return np.where(entry <= np.maximum(a, b).min(axis=-1), entry, np.inf)


def _inverse(vectors):
    return 1 / np.where(np.abs(vectors) < 1e-12, 1e-12, vectors)


class Sensor:
    """First returns on USD bounds with a moving, masked self-occluder."""

    def __init__(self, scene):
        self.boxes = scene['boxes']
        self.solids = self.boxes + scene['obstacles']
        self.low = np.array([obj['min'] for obj in self.solids])
        self.high = np.array([obj['max'] for obj in self.solids])
        self.camera = np.array(scene['cameraOffset'])
        # CAD fan: +/-60 degrees across the beam (trolley X), +/-10 along
        # the vessel (gantry Y). These angles are measured from the nadir.
        fan = laser.directions()
        self.rays = fan.reshape(-1, 3)
        self.inv = _inverse(self.rays)
        # The fan separates into two sets of slopes per metre of vertical drop.
        # Intersect 121 + 21 slabs per solid, then combine, keeping only the nearest.
        self.ix = _inverse(-fan[0, :, 0] / fan[0, :, 2])
        self.iy = _inverse(-fan[:, 0, 1] / fan[:, 0, 2])

    def sample(self, origin, self_low, self_high):
        low, high = self.low - origin, self.high - origin
        in_fan = ((low[:, 1] <= -low[:, 2] / self.iy[-1])
                  & (high[:, 1] >= -low[:, 2] / self.iy[0]))
        ids = np.flatnonzero(in_fan)
        if not len(ids):
            return np.empty((0, 3)), set(), []
        lo, hi = low[ids], high[ids]
        x0, x1 = lo[:, 0, None] * self.ix, hi[:, 0, None] * self.ix
        y0, y1 = lo[:, 1, None] * self.iy, hi[:, 1, None] * self.iy
        near = np.maximum(np.maximum(np.minimum(x0, x1), -hi[:, 2, None])[:, None, :],
                          np.minimum(y0, y1)[:, :, None])
        far = np.minimum(np.minimum(np.maximum(x0, x1), -lo[:, 2, None])[:, None, :],
                         np.maximum(y0, y1)[:, :, None])
        depths = np.where((near <= far) & (near > 0), near, np.inf).reshape(len(ids), -1)
        owner = depths.argmin(axis=0)
        distance = depths[owner, np.arange(len(self.rays))] / -self.rays[:, 2]
        mask = (distance <= laser.RANGE_M) & (distance < _intersections(
            origin, self.inv, self_low, self_high))
        points = origin + distance[mask, None] * self.rays[mask]
        hits = ids[owner[mask]]
        roof = np.abs(points[:, 2] - self.high[hits, 2]) < 1e-6
        tops = set(hits[roof].tolist())
        # Synthetic camera segmentation: associate unobscured laser roof returns
        # inside the 104 camera's field of view with the source USD instance.
        camera = origin + self.camera
        delta = points - camera
        visible = (roof & (hits < len(self.boxes)) & (np.abs(delta[:, 1]) <= -delta[:, 2])
                   & (np.abs(delta[:, 0]) <= -delta[:, 2] * math.tan(math.radians(32.5))))
        visible &= _intersections(camera, _inverse(delta), self_low, self_high) > 1.
        detections = []
        for i in np.unique(hits[visible]).tolist():
            center = (self.low[i] + self.high[i]) * .5
            center[2] = self.high[i, 2]
            detections.append(dict(index=i, distance=round(float(np.linalg.norm(center-origin)), 2)))
        return points, tops, detections


def _speed(distance, maximum):
    # Reserve a sample interval before braking. Do not advance past a stop.
    if distance <= .001:
        return 0.
    return min(maximum, distance / DT,
               math.sqrt((BRAKE * DT)**2 + 2 * BRAKE * distance) - BRAKE * DT)


def _crossing(start, end, maximum):
    """Sample one rest-to-rest crossing. The return uses the same stations."""
    # Trapezoidal velocity with matching acceleration and deceleration ramps.
    # Round duration up to a sensor tick and scale down to hit the exact edge.
    duration = (end - start) / maximum + maximum / BRAKE
    count = math.ceil(duration / DT)
    mid = np.arange(count) + .5
    speeds = np.minimum(maximum, BRAKE * DT * np.minimum(mid, count - mid))
    distance = np.cumsum(speeds)
    path = np.r_[start, start + (end - start) * (distance / distance[-1])]
    path[-1] = end
    return path.tolist()


def _profile(objects, rows, center, half):
    heights = [[], []]
    for row in rows:
        current, adjacent = [], []
        for obj in objects:
            lo, hi = obj['min'], obj['max']
            if lo[0] <= row['x'] <= hi[0]:
                gap = max(lo[1] - center, center - hi[1]) - half
                if gap < 0:
                    current.append(hi[2])
                elif gap < 6.3:
                    adjacent.append(hi[2])
        heights[0].append(max(current, default=None))
        heights[1].append(max(adjacent, default=None))
    return heights


def _limits(objects, x, y, bottom, half, direction, clearance):
    """Nearest path conflicts per bay, and minimum permitted approach height."""
    gaps = [math.inf, math.inf]
    below, side = None, None
    for obj in objects:
        lo, hi = obj['min'], obj['max']
        dy = max(lo[1] - y, y - hi[1]) - half
        if dy >= SIDE_GUARD:
            continue
        adjacent = int(dy >= 0)
        if lo[0] < x + 1.219 and hi[0] > x - 1.219:
            if adjacent:
                side = max(side if side is not None else -math.inf, hi[2])
            else:
                below = max(below if below is not None else -math.inf, hi[2])
        if hi[2] + clearance <= bottom:
            continue
        near, far = (lo[0]-x, hi[0]-x) if direction > 0 else (x-hi[0], x-lo[0])
        if far >= -1.219:
            gaps[adjacent] = min(gaps[adjacent], max(0., near - 1.219))
    return gaps, below, side


def _jobs(scene, y_min, y_max):
    """Check lock-plane reach separately from the laser's bay station."""
    jobs = []
    for b in scene['bays']:
        if not b['reachable']:
            continue
        for r in scene['rows']:
            stack = [obj for obj in scene['boxes'] if obj['row'] == r['number']
                     and obj['min'][1] <= b['y'] <= obj['max'][1]]
            box = max(stack, key=lambda obj: obj['tier'], default=None)
            center = (box['min'][1] + box['max'][1]) / 2 if box else b['y']
            jobs.append(dict(bay=b['number'], row=r['number'], center=center,
                             targetBay=box['bay'] if box else b['number'],
                             cargo=box['location'] if box else None, feet=box['feet'] if box else 20,
                             reachable=y_min <= center <= y_max))
    return jobs


def _scan_bays(scene, y_min, y_max):
    """Include real 40 ft positions, never the gaps between unrelated hatches."""
    stations = {b['number']: b['y'] for b in scene['bays']}
    for box in scene['boxes']:
        if box['feet'] == 40:
            stations[box['bay']] = round((box['min'][1] + box['max'][1]) / 2, 6)
    return [dict(number=number, center=center, feet=20 if number % 2 else 40)
            for number, center in sorted(stations.items()) if y_min <= center <= y_max]


def simulate(raw, *, scene=None):
    settings = _settings(raw)
    if scene is None:
        scene = load_scene(settings['crane'])
    bay = settings.setdefault('bay', scene['defaultBay'])
    offset = scene['spreaderOffset']
    home = scene['home']
    x_ref = scene['origin'][0] + offset[0] - home['trolley']
    y_ref = scene['origin'][1] + offset[1] - home['gantry']
    y_min, y_max = [y_ref + v for v in scene['limits']['gantry']]
    jobs = _jobs(scene, y_min, y_max)
    scan_bays = _scan_bays(scene, y_min, y_max)
    selected = next((b for b in scan_bays if b['number'] == bay), None)
    if not selected:
        raise InvalidSettings('该岸桥限位内没有所选贝位。')
    landing_mode = settings['mode'] == 'landing'
    target_bay, center, target_feet = bay, selected['center'], selected['feet']
    if landing_mode:
        choices = [j for j in jobs if j['bay'] == bay and j['reachable']]
        if not choices:
            raise InvalidSettings('请按作业箱位选择可达的小贝和排号。')
        if settings['locked']:
            choices = [j for j in choices if j['feet'] == 20]
            if not choices or ('row' in settings and not any(j['row'] == settings['row'] for j in choices)):
                raise InvalidSettings('闭锁带箱时不能伸缩吊具，请选择20尺作业排或开锁后再作业。')
        default = min(choices, key=lambda j: (not j['cargo'], j['row']))
        row = settings.setdefault('row', default['row'])
        job = next((j for j in choices if j['row'] == row), None)
        if not job:
            raise InvalidSettings('目标排不存在或箱中心超出大车行程，请更换排号。')
        target_x = next(r['x'] for r in scene['rows'] if r['number'] == row)
        target_bay, center, target_feet = job['targetBay'], job['center'], job['feet']
    else:
        # A scan is addressed directly to a bay. A previous job's row cannot
        # switch a selected 20 ft station to the adjacent 40 ft centre.
        settings['row'] = None
    bay_half = BOX_LENGTH[target_feet] / 2
    feet = 20
    start = max(-scene['beam']/2, x_ref + scene['limits']['trolley'][0])
    end = min(scene['beam']/2, x_ref + scene['limits']['trolley'][1])
    crossing = _crossing(start, end, settings['trolleySpeed'])
    station = 0
    destinations = {'scan': end, 'return': start}
    on_arrival = {'return': 'complete'}
    if landing_mode:
        destinations['position'] = target_x
        on_arrival.update({'return': 'position', 'position': 'lower'})
    x, y = start, y_ref + home['gantry']
    z = settings['travelHeight']
    load_depth = CONTAINER_HEIGHT if settings['locked'] else 0.
    guard = max(scene['spreaderBelowLock'], load_depth)
    margin = settings['clearance']
    # Mask the measured retracted CAD frame even when scanning a 40 ft bay.
    width, scan_length, height = scene['spreaderSize']
    scan_half = scan_length / 2
    sensor = Sensor(scene)
    frames, seen, matched = [], set(), set()
    phase = 'align'
    incoming = 0.
    reason = ''
    # At minimum speeds allow three beam crossings, full gantry travel,
    # descent, plus time for braking, settling and the soft landing zone.
    budget = ((end - start) * 3 / settings['trolleySpeed'] + abs(center - y) / GANTRY_SPEED
              + z / settings['hoistSpeed'] + 60.)
    for tick in range(math.ceil(budget / DT)):
        # Both legs meet at one zero-speed sample. Plan the first return
        # interval from there, without spending a second tick at the edge.
        reversing = phase == 'scan' and station == len(crossing) - 1
        if reversing:
            phase = 'return'
        next_phase = phase
        if phase == 'align' and abs(center - y) <= .001:
            y, next_phase = center, 'scan'
        elif ((phase == 'return' and station == 0)
              or (phase == 'position' and abs(destinations[phase] - x) <= .001)):
            x, next_phase = destinations[phase], on_arrival[phase]
        origin = np.array([x - offset[0], y - offset[1], scene['origin'][2]])
        if phase == 'position':
            feet = target_feet
        scanning = phase in ('scan', 'return')
        points, detections = [], []
        if scanning:
            self_low = [x-width/2, y-scan_half, z-guard]
            self_high = [x+width/2, y+scan_half, z+height-scene['spreaderBelowLock']]
            hits, tops, detections = sensor.sample(origin, self_low, self_high)
            points = hits.round(3).tolist()
            seen.update(tops)
            matched.update(d['index'] for d in detections)
        obstacles = [sensor.solids[i] for i in seen]
        profile, neighbor = _profile(obstacles, scene['rows'], center, bay_half)
        # A large bay can contain two 20 ft boxes with a gap at its centre.
        # Preserve both detections and prefer the requested station if present.
        nearest = min(scene['rows'], key=lambda r: abs(r['x'] - x))
        observed = sorted({sensor.boxes[i]['bay'] for i in matched
                           if sensor.boxes[i]['row'] == nearest['number']
                           and sensor.boxes[i]['min'][1] < center + bay_half
                           and sensor.boxes[i]['max'][1] > center - bay_half})
        gaps, below, side = _limits(obstacles, x, y, z-guard, BOX_LENGTH[feet] / 2,
                                    -1 if phase == 'return' else 1, margin)
        gap = min(gaps)
        limit = _speed(gap - margin, settings['trolleySpeed']) if phase in destinations else 0.
        vx = vy = vz = down = 0.
        landing = z - load_depth - below if landing_mode and below is not None else None
        next_x = x
        if phase in destinations and next_phase == phase:
            dx = destinations[phase] - x
            if scanning:
                step = 1 if phase == 'scan' else -1
                desired = crossing[station + step]
                if abs(desired - x) <= limit * DT + 1e-9:
                    station += step
                    next_x = desired
                else:
                    # Respect a lower collision limit, without skipping the
                    # next sampling station if the trolley slows or stops.
                    next_x = x + step * limit * DT
                vx = (next_x - x) / DT
            else:
                vx = math.copysign(min(limit, _speed(abs(dx), settings['trolleySpeed'])), dx)
                next_x = x + vx * DT
            if not vx:
                next_phase = 'blocked'
                reason = '相邻贝防撞停车' if gaps[1] < gaps[0] else '当前贝防撞停车'
        elif phase == 'align':
            vy = math.copysign(_speed(abs(center-y), GANTRY_SPEED), center-y)
        elif phase == 'lower':
            if landing is None or (job['cargo'] and not any(
                    sensor.boxes[i]['location'] == job['cargo'] for i in matched)):
                phase, reason = 'blocked', '目标轮廓未确认，停止下降'
            else:
                conflict = side is not None and side > below + .01
                remaining = z - guard - side - margin if conflict else landing
                if remaining <= .001:
                    if conflict:
                        phase, reason = 'blocked', '相邻贝高于目标，停止下降'
                    else:
                        phase = 'landed'
                else:
                    down = min(_speed(remaining, settings['hoistSpeed']),
                               max(.08, remaining / SOFT_ZONE * settings['hoistSpeed']))
                    vz = -down
        sample_vx = vx
        if scanning and vx:
            # The command above is the average over the *next* interval.
            # Report velocity at the sample itself, including zero at reversal.
            if reversing or not incoming:
                sample_vx = 0.
            else:
                sample_vx = math.copysign(min(limit, abs(incoming + vx) / 2), vx)
        frames.append(dict(
            time=round(tick*DT, 3), phase=phase, scanning=scanning, reason=reason, feet=feet,
            origin=origin.round(4).tolist(), spreader=[round(q, 4) for q in (x, y, z)],
            trolley=round(x-x_ref, 3), gantry=round(y-y_ref, 3),
            protection=round(z - (load_depth if phase in ('lower', 'landed') else guard), 3),
            currentBay=bay if bay in observed else (observed[0] if observed else target_bay),
            recognizedBays=observed, currentRow=nearest['number'],
            recognized=bool(observed), matched=len(matched),
            profile=profile, neighbor=neighbor, distances=[round(g, 3) if math.isfinite(g) else None for g in gaps],
            landing=round(landing, 3) if landing is not None else None,
            trolleyLimit=round(limit, 3), hoistLimit=round(down, 3),
            velocity=[round(v, 3) for v in (sample_vx, vy, vz)],
            detections=detections, points=points,
        ))
        if phase in ('complete', 'landed', 'blocked'):
            break
        phase = next_phase
        incoming = vx
        x = next_x
        y += vy*DT
        z += vz*DT
    else:
        raise RuntimeError('Ship scan trajectory exceeded its sample budget')
    return dict(scene=scene, settings=settings, frames=frames, period=DT, range=laser.RANGE_M,
                targetBay=target_bay, targetY=round(center, 3), targetFeet=target_feet, jobs=jobs, scanBays=scan_bays,
                fov=dict(gantry=list(laser.VERTICAL_FOV), trolley=list(laser.HORIZONTAL_FOV)),
                scanStartX=start, scanEndX=end,
                sideGuard=SIDE_GUARD, softZone=SOFT_ZONE)


def _reply(body, status=200):
    return JSONResponse(body, status_code=status, headers={'Cache-Control': 'private, no-store'})


def _solve(data, renderer, token, scene):
    if not _SLOT.acquire(blocking=False):
        return _reply({'detail': '船扫正在计算，请稍后重试。'}, 409)
    try:
        run = simulate(data, scene=scene)
        if renderer is not None:
            run['renderId'] = renderer.remember(token, run)
        return _reply(run)
    except InvalidSettings as exc:
        return _reply({'detail': str(exc)}, 400)
    except Exception:
        LOGGER.exception('Sim2Real CAD ship scan failed')
        return _reply({'detail': '无法计算船扫，请检查外四场景和岸桥传感器。'}, 503)
    finally:
        _SLOT.release()


async def handle(request, renderer=None):
    body = bytearray()
    async for part in request.stream():
        if len(body) + len(part) > 4096:
            return _reply({'detail': '船扫请求过大。'}, 413)
        body.extend(part)
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        return _reply({'detail': '船扫请求需要 JSON 参数。'}, 400)
    try:
        settings = _settings(data)
        scene = await renderer.snapshot(settings['crane']) if renderer is not None else None
    except InvalidSettings as exc:
        return _reply({'detail': str(exc)}, 400)
    except Exception:
        LOGGER.exception('Reading STS geometry failed')
        return _reply({'detail': '无法加载岸桥与船舶，请重试。'}, 503)
    return await asyncio.to_thread(_solve, settings, renderer, request.scope.get('smartport_session_token'), scene)
