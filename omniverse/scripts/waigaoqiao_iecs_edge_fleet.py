"""Drive 76 visible surveyed assets from their independent local edge encoders."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import logging
import math
import time

from pxr import Gf, Sdf, UsdGeom
from smartport.agent_panel import imported_sts

from build_waigaoqiao_ground import east_north
from iecs_motion_fleet import MotionFleet, motion_time
from waigaoqiao_arrows import line_distances, line_point
from waigaoqiao_driving import SurveyPavement
from waigaoqiao_iecs_routes import _load_lanes
from waigaoqiao_iecs_quay_instances import QuayPointFleet
from waigaoqiao_iecs_vehicles import SurveyFleet
from waigaoqiao_iecs_yard import survey_yard_sites
from waigaoqiao_iecs_edge_rtgs import EdgeYardInstances


ROOT = '/World/WaigaoqiaoEdgeFleet'
GROUPS = {'STS': 16, 'RTG': 30, 'AIV': 30}
AXES = ('gantry', 'trolley', 'hoist')
STROKE = 22.
# Surveyed lane feature IDs and the centre stations of 30 non-overlapping
# straight test sections. The two directions are traversed with fixed truck yaw.
TRUCK_STATIONS = {
    '1030000789742090302': range(27, 784, 54),
    '1030000796203082210': (27, 81, 135, 189, 243, 351, 405),
    '1030000738062472211': (27, 81, 135, 189, 243),
    '1030000734412468211': (297,),
    '1030000579870571031': (27, 81),
}


def _road_sections(stage):
    """Reserve separate straight sections of mapped, paved truck lanes for a reversing exercise."""
    lanes, _ = _load_lanes()
    candidates = []
    for lane_id, stations in TRUCK_STATIONS.items():
        lane = lanes.get(lane_id)
        if not lane or lane.turn != '1' or lane.length < max(stations) + 25:
            raise ValueError(f'测绘集卡车道 {lane_id} 缺失或已改变')
        distances = line_distances(lane.points)
        for mid in stations:
            # Include both bumpers of the tractor/trailer throughout its stroke.
            points = [east_north(line_point(lane.points, distances, mid + d)) for d in (-25., 0., 25.)]
            a, centre, b = points
            if math.dist(a, b) < 49.98 or math.dist(centre, tuple((u+v)/2 for u,v in zip(a,b))) > .12:
                raise ValueError(f'车道 {lane_id} 在 {mid} 米处没有足够的直线距离')
            direction = Gf.Vec3d(b[0]-a[0], b[1]-a[1], 0.).GetNormalized()
            candidates.append((Gf.Vec3d(*centre, 0.), direction))
    pavement = SurveyPavement(stage, targets=[(p[0]+x, p[1]+y) for p,_ in candidates
                                              for x in (-26., 0., 26.) for y in (-26., 0., 26.)])
    sections = []
    for centre, direction in candidates:
        if any((centre - origin).GetLength() < 53. for origin, _, _ in sections):
            raise ValueError('测绘集卡路段之间的间距不足')
        side = Gf.Vec3d(-direction[1], direction[0], 0.)
        heights = [pavement.height(*((centre + direction*along + side*across)[:2]))
                   for along in range(-25, 26, 2) for across in (-1.4, 0., 1.4)]
        if any(z is None for z in heights) or max(heights)-min(heights) > .06:
            raise ValueError('集卡往返路段已超出铺装路面')
        centre[2] = heights[len(heights)//2]
        sections.append((centre, direction, math.atan2(direction[1], direction[0])))
    if len(sections) != GROUPS['AIV']:
        raise ValueError(f'仅找到 {len(sections)} 个互相间隔、可供集卡往返的铺装路段')
    return sections


class EdgeMotionScene:
    detailed_quay_hoist = False
    yard_iso20 = False
    def __init__(self, stage):
        self.stage = stage
        self.layer = Sdf.Layer.CreateAnonymous('waigaoqiao_edge_fleet.usda')
        self.cranes, self.sections, self.paths, self.last = {}, {}, {}, {}
        stage.GetSessionLayer().subLayerPaths.insert(0, self.layer.identifier)

    def prepare(self):
        """Yield between mounts so Kit can present frames and process a stop during setup."""
        self.quay = None
        for index, crane in enumerate(imported_sts.CRANES, 1):
            root = imported_sts.cad_crane(self.stage, crane)
            if not root:
                raise ValueError(f'{crane} 的实体模型未加载')
            if self.quay is None:
                self.quay = QuayPointFleet(self.stage, self.layer, root, detailed_hoist=self.detailed_quay_hoist)
            key = f'STS{index:02}'
            controller = self.quay.add(root, index - 1)
            self.cranes[key] = (controller, self._crane_ranges(controller))
            self.paths[key] = controller.path
            yield
        self.quay.finish()
        yield
        sites = [site for site in survey_yard_sites(self.stage) if site.rig is not None]
        if len(sites) < GROUPS['RTG']:
            raise ValueError(f'当前场景仅有 {len(sites)} 个可用的标定场桥')
        yield
        self.yard_instances = EdgeYardInstances(self.stage, self.layer, ROOT, iso20=self.yard_iso20)
        self.yard_sites = {}
        for index, site in enumerate(sites[:GROUPS['RTG']], 1):
            key = f'RTG{index:02}'
            self.yard_sites[key] = site
            self.paths[key] = self.yard_instances.mount(key, site)
            yield
        self.yard_instances.ready()
        # Keep the surveyed Truck_01 prim for deck calibration. The edge
        # fleet supplies its own visible trucks.
        self.trucks = SurveyFleet(self.stage, self.layer, root=ROOT)
        yield from self.prepare_trucks()

    def prepare_trucks(self):
        for index, (centre, direction, yaw) in enumerate(_road_sections(self.stage), 1):
            key = f'AIV{index:02}'
            start = centre - direction * (STROKE / 2.) + Gf.Vec3d(0., 0., self.trucks.deck_height)
            self.sections[key] = (start, direction * STROKE, yaw)
            self.trucks.spawn(key, start, yaw, instance_body=True)
            self.paths[key] = self.trucks.path(key)
            yield

    @staticmethod
    def _crane_ranges(controller):
        ranges = []
        for axis, travel in zip(AXES, (3., 5., 2.)):
            home = controller.state[axis]
            low, high = controller.limits[axis]
            end = home + travel if high - home >= travel else max(low, home - travel)
            ranges.append((home, end - home))
        return ranges

    def apply(self, samples):
        # Direct reads from actual endpoint state share one sample clock. USD writes
        # stay on Kit's update thread and send one set of change notices per frame.
        changed = 0
        quay_changed = False
        yard_changed = False
        with Sdf.ChangeBlock():
            for row in samples:
                if not row['online']:
                    continue
                key = row['id']
                values = row['travel'] if row['role'] == 'AIV' else row['axes']
                if self.last.get(key) == values:
                    continue
                if row['role'] == 'STS':
                    crane, ranges = self.cranes[key]
                    crane.set_axes(*(a + delta * value for (a, delta), value in zip(ranges, values)))
                    quay_changed = True
                elif row['role'] == 'RTG':
                    self.yard_instances.move(key, *values)
                    yard_changed = True
                else:
                    start, stroke, yaw = self.sections[key]
                    self.trucks.move(key, start + stroke * values, yaw)
                self.last[key] = values
                changed += 1
            if quay_changed:
                self.quay.flush()
            if yard_changed:
                self.yard_instances.flush()
        return changed

    def close(self):
        paths = self.stage.GetSessionLayer().subLayerPaths
        if self.layer.identifier not in paths:
            return
        yard = getattr(self, 'yard_instances', None)
        if yard is not None:
            yard.retire()
        with Sdf.ChangeBlock():
            paths.remove(self.layer.identifier)


class EdgeStatus:
    def __init__(self):
        self.fault = ''
        self.state = {}

    def snapshot(self):
        return self.state


def _scene_timing(frames):
    """Count completed USD updates and commits with a changed pose separately."""
    result = dict(update_fps=0., updated_fps=0., p95_frame_ms=0., p95_apply_ms=0.,
                  max_frame_ms=0., window_s=0., samples=len(frames),
                  last_changed=frames[-1][2] if frames else 0)
    if len(frames) < 2:
        return result
    samples = list(frames)
    span = samples[-1][0] - samples[0][0]
    if span <= 0:
        return result
    intervals = sorted((after[0] - before[0]) * 1000. for before, after in zip(samples, samples[1:]))
    times = sorted(frame[1] for frame in samples[1:])
    rank = math.ceil(.95 * len(intervals)) - 1
    result.update(update_fps=round(len(intervals) / span, 1),
                  updated_fps=round(sum(frame[2] > 0 for frame in samples[1:]) / span, 1),
                  p95_frame_ms=round(intervals[rank], 2), p95_apply_ms=round(times[rank], 2),
                  max_frame_ms=round(intervals[-1], 2), window_s=round(span, 3))
    return result


class SurveyEdgeFleetRuntime:
    scene_type = EdgeMotionScene
    protocol_jobs = False
    initial_speed = 10.
    groups = GROUPS

    def __init__(self, stage, *, subscribe=True, guard=None, fleet=None, scene_options=None):
        self.stage, self.engine = stage, self
        self.fleet = MotionFleet() if fleet is None else fleet
        self.external = EdgeStatus()
        self.speed, self.time = self.initial_speed, 0.
        self.closed = self.paused = False
        self.last_error = ''
        self.window = self.subscription = self.order = None
        self.orders, self.vehicles, self.mixed_pending = {}, {}, []
        self.executor = self.command = None
        self.publish_at = 0.
        self.last_setup_tick = time.perf_counter()
        self.frame_samples = deque(maxlen=512)
        if guard:
            guard()
        self.scene = self.scene_type(stage, **(scene_options or {}))
        self.setup = self.scene.prepare()
        try:
            self.publish()
            if subscribe:
                import omni.kit.app
                self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='IECS fleet control')
                self._begin_setup()
                stream = omni.kit.app.get_app().get_update_event_stream()
                self.subscription = stream.create_subscription_to_pop(self.on_update, order=-10, name='Waigaoqiao edge devices')
            else:
                for _ in self.setup:
                    pass
                self.setup = None
                self._start()
                self.advance(0.)
        except Exception:
            self.close()
            raise

    def _begin_setup(self):
        pass

    def _start(self):
        self.fleet.start()
        self.fleet.control('start', speed=self.speed)

    def _external_state(self, state):
        groups = {kind: dict(total=total, online=0, moving=0) for kind, total in self.groups.items()}
        devices = []
        for row in state['devices']:
            group = groups[row['role']]
            group['online'] += int(row['online'])
            group['moving'] += int(row['online'] and row['status'] == 'running')
            devices.append(dict(row, scene_path=self.scene.paths.get(row['id'], '')))
        status = 'fault' if self.last_error else state['status']
        if status == 'idle' and not self.closed:
            status = 'starting'
        phase = {'starting':'准备场景和设备', 'running':'同步往返运动', 'paused':'已暂停',
                 'stopped':'已停止', 'fault':'联测中断'}.get(status, status)
        timing = _scene_timing(self.frame_samples)
        if self.frame_samples:
            self.fleet.scene_timing = self.frame_samples[-1][0], timing
        fleet = dict(state, devices=devices, by_kind=groups, status=status, phase=phase, completed_count=0,
                     mapped=len(self.scene.paths), scene_timing=timing)
        return dict(mode='edge_motion_fleet', role='device', status=status, phase=phase,
                    fault=self.last_error, fleet_76=fleet)

    def snapshot(self):
        return self.cached

    def publish(self, state=None):
        state = self.fleet.snapshot() if state is None else state
        self.time, self.paused = state['elapsed_s'], state['status'] == 'paused'
        self.external.fault = self.last_error
        self.external.state = self._external_state(state)
        speed = self.speed if state['status'] == 'idle' else state['speed']
        self.cached = dict(name='IECS', mode='external', simulation_time=self.time, speed=speed,
                           paused=self.paused, orders=[], vehicles=[], error=self.last_error,
                           mixed_pending=[], supported_flows=[], external=self.external.state)

    def recent_history(self, before=None):
        return []

    def vehicle_path(self, vehicle):
        return self.scene.paths.get(vehicle, '')

    @property
    def scene_report(self):
        return dict(ok=len(self.scene.paths) == sum(self.groups.values()) and not self.last_error,
                    errors=[self.last_error] if self.last_error else [],
                    scenario='16 台桥吊、30 台场桥、30 台集卡同步运动')

    def inventory_preview(self):
        return dict(containers=[])

    def apply_scene(self):
        # The update subscription applies the dated edge readbacks.
        pass

    def focus(self):
        from omni.kit.viewport.utility import get_active_viewport
        if viewport := get_active_viewport():
            viewport.camera_path = '/World/Port_Overview'

    def process(self, command):
        action = command['action']
        if action in ('check_scene', 'inventory_preview'):
            return
        if self.closed or self.last_error:
            raise ValueError(self.last_error or '边缘设备联测已停止')
        if action not in ('speed', 'pause', 'resume'):
            raise ValueError('边缘设备联测支持调速、暂停和继续')
        if self.command:
            if not self.command.done():
                raise ValueError('设备正在确认上一条指令')
            self.command.result()
            self.command = None
        speed = command.get('value') if action == 'speed' else None
        if action == 'speed':
            if type(speed) not in (int, float) or speed not in (1, 5, 10, 20):
                raise ValueError('数字场景速度可选 1×、5×、10× 或 20×')
            self.speed = speed
        if self.setup is not None:
            if action != 'speed':
                raise ValueError(f'请等待 {sum(self.groups.values())} 台设备启动')
        elif self.executor:
            self.command = self.executor.submit(self.fleet.control, action, speed=speed)
        else:
            self.fleet.control(action, speed=speed)
        self.publish()

    def _apply_readback(self, state):
        return self.scene.apply(state['devices'])

    def advance(self, dt):
        if self.closed or self.last_error:
            return
        if self.setup is not None:
            now = time.perf_counter()
            # At high refresh keep the usual 8 ms budget. When Kit is already
            # taking hundreds of milliseconds to draw the unbatched CAD,
            # mount several devices before presenting the next such frame.
            budget = min(.12, max(.008, .20 * (now - self.last_setup_tick)))
            self.last_setup_tick = now
            deadline = now + budget
            while self.setup is not None and time.perf_counter() < deadline:
                try:
                    if next(self.setup) == 'waiting':
                        break
                except StopIteration:
                    self.setup = None
                    self.command = self.executor.submit(self._start)
            if self.setup is not None:
                if time.monotonic() >= self.publish_at:
                    self.publish()
                    self.publish_at = time.monotonic() + .2
                return
        if self.command and self.command.done():
            self.command.result()
            self.command = None
            self.publish_at = 0.
        state = self.fleet.snapshot()
        if self.protocol_jobs or state['status'] in ('running', 'paused', 'stopped'):
            start = motion_time()
            changed = self._apply_readback(state)
            # Timestamp after Sdf.ChangeBlock releases and synchronous notice
            # handlers return. Video encode and presentation run downstream.
            end = motion_time()
            self.frame_samples.append((end, (end-start)*1000., changed))
            while len(self.frame_samples) > 2 and self.frame_samples[1][0] < end - 2.:
                self.frame_samples.popleft()
        now = time.monotonic()
        if now >= self.publish_at:
            self.publish(state)
            self.publish_at = now + .2

    def on_update(self, event):
        import omni.usd
        if omni.usd.get_context().get_stage() != self.stage:
            self.close()
            return
        try:
            self.advance(float(event.payload.get('dt', 0.)))
        except Exception as error:
            logging.getLogger(__name__).exception('边缘设备工作台更新失败')
            self.last_error = str(error)
            self._release()
            self.publish()

    def _release(self):
        self.subscription = None
        if self.setup is not None:
            self.setup.close()
            self.setup = None
        if self.executor:
            self.executor.shutdown(wait=True, cancel_futures=True)
            self.executor = None
        try:
            self.fleet.close()
        finally:
            self.scene.close()

    def close(self):
        if not self.closed:
            self.closed = True
            self._release()
