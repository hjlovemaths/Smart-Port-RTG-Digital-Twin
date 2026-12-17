"""Local AIV dispatch adapter for the surveyed IECS session and its Kit update thread."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import logging
import re

from aiv_dispatch_center import DispatchCenter
from waigaoqiao_iecs_routes import SurveyRoads
from waigaoqiao_iecs_vehicles import world_floor


FIELDS = {
    'aiv_start': (), 'aiv_reset': (), 'aiv_pause': (), 'aiv_resume': (),
    'aiv_speed': ('speed',), 'aiv_enqueue': ('crane', 'area'),
    'aiv_cancel': ('box_id',), 'aiv_urgent': ('box_id', 'urgent'),
    'aiv_enabled': ('vehicle', 'enabled'), 'aiv_station': ('station', 'enabled'),
    'aiv_focus': ('vehicle',), 'aiv_view': ('view',),
}


def validate(command):
    action = command.get('action')
    if not isinstance(action, str) or action not in FIELDS or set(command) != {'action', *FIELDS[action]}:
        raise ValueError('未知 AIV 指令或参数不完整')
    for key in FIELDS[action]:
        value = command[key]
        if key == 'speed':
            if type(value) is not int or value not in (1, 5, 10, 20):
                raise ValueError('仿真速度可选 1×、5×、10× 或 20×')
        elif key in ('enabled', 'urgent'):
            if type(value) is not bool:
                raise ValueError('接单、设备和加急开关需要布尔值')
        elif not isinstance(value, str) or not re.fullmatch('[A-Za-z0-9_-]{1,32}', value):
            raise ValueError('AIV 指令编号无效')
    return action


class DispatchBatch:
    """Use the same equipment lease and reset lifecycle as the other survey batches."""
    cranes = ('STS_01', 'STS_02')

    def __init__(self, runtime, owner):
        self.runtime = runtime
        self.owner = owner
        self.center = self.future = self.worker = None
        self.capture = SurveyRoads.capture_inputs(runtime.stage)
        self.label = '读取测绘车道与固定设施'
        self.actors, self.cargo, self.vehicles = {}, {}, {}
        self.auto_focus = owner is not None

    @property
    def active(self):
        return not self.runtime.last_error and (self.center is None or not self.center.done)

    def _prepare(self):
        if self.future is None:
            try:
                for _ in range(80):
                    next(self.capture)
            except StopIteration as result:
                # Only detached value arrays and matrices go to the worker.
                self.label = '构建外四路网'
                self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='iecs-aiv-roads')
                self.future = self.worker.submit(SurveyRoads, None, sources=result.value, avoid_fixtures=True)
            return
        if not self.future.done():
            return
        self.worker.shutdown(wait=False)
        roads = self.future.result()
        self.future = self.worker = None
        self.center = DispatchCenter(self.runtime.stage, roads)
        self.actors = self.center.quays
        self.fleet = self.center.fleet
        self.label = '调度就绪'

    def _focus(self, vehicle):
        if vehicle not in self.fleet.vehicles or not self.owner:
            raise ValueError('未找到可聚焦的 AIV 或视口')
        self.auto_focus = False
        self.owner.set_view(dict(target='truck', device_path=self.fleet.path(vehicle), view='angled',
                                 azimuth_deg=-122., elevation_deg=30., distance_m=40.,
                                 field_of_view_deg=64., follow=True))

    def _view(self, view):
        if view not in ('quay', 'yard') or self.owner is None:
            raise ValueError('仅支持双岸桥或堆场视角')
        self.auto_focus = False
        quay = view == 'quay'
        stops = (self.center.pickups if quay else self.center.drops).values()
        offset = (2, 4, 11) if quay else (0, 0, 8)
        point = [sum(p[i] for p in stops) / len(stops) + offset[i] for i in range(3)]
        self.owner.set_view(dict(target='port', view='angled', _focus_point=point,
                                 azimuth_deg=-122. if quay else -32., elevation_deg=22.5 if quay else 37.,
                                 distance_m=118. if quay else 158., field_of_view_deg=78., follow=False))

    def process(self, command):
        action = command['action']
        if self.runtime.last_error:
            raise ValueError('调度已出错，请先复位')
        if action in ('aiv_pause', 'aiv_resume'):
            self.runtime.paused = action == 'aiv_pause'
        elif action == 'aiv_speed':
            self.runtime.speed = command['speed']
        elif not self.center:
            raise ValueError('正在准备 AIV 调度，请稍候')
        elif action == 'aiv_enqueue':
            self.center.enqueue(command['crane'], command['area'])
        elif action == 'aiv_urgent':
            self.center.set_urgent(command['box_id'], command['urgent'])
        elif action == 'aiv_cancel':
            self.center.cancel(command['box_id'])
        elif action == 'aiv_enabled':
            self.center.set_enabled(command['vehicle'], command['enabled'])
        elif action == 'aiv_station':
            self.center.set_station(command['station'], command['enabled'])
        elif action == 'aiv_focus':
            self._focus(command['vehicle'])
        elif action == 'aiv_view':
            self._view(command['view'])
        else:
            raise ValueError('未知 AIV 指令')

    def advance(self, seconds):
        if self.center is None:
            self._prepare()
            return
        if self.runtime.paused:
            return
        self.center.step(seconds)
        for job in self.center.jobs:
            if not job.ticket:
                continue
            if self.auto_focus:
                try:
                    self._focus(job.key)
                except Exception:
                    self.auto_focus = False
                    logging.exception('AIV viewport unavailable, continuing simulation')
            self.cargo[job.box_id] = dict(id=job.box_id, prim=job.box,
                                          location=job.slot if job.phase >= 4 else None)

    def inventory(self):
        return [dict(id=key, size_ft=40, floor=list(world_floor(c['prim'])), path=str(c['prim'].GetPath()))
                for key, c in self.cargo.items()]

    def snapshot(self):
        center, runtime = self.center, self.runtime
        state = dict(ready=center is not None, stage=self.label, error=runtime.last_error,
                     paused=runtime.paused, speed=runtime.speed, time=runtime.time,
                     done=bool(center and center.done), disabled_stations=[], stock={}, slots={},
                     events=[], tickets=[], vehicles=[])
        equipment, busy = {}, []
        if center:
            state.update(time=center.elapsed, tickets=[asdict(t) for t in center.tickets],
                         disabled_stations=sorted(center.disabled_stations), events=center.events[-60:],
                         stock={k: center.free_stock(k) for k in center.pickups},
                         slots={k: center.free_slots(k) for k in center.drops})
            busy = list(center.owners)
            for key in (*center.quays, *(s.equipment for s in center.sites.values())):
                equipment[key] = ('working' if key in busy else
                                  'offline' if key in center.disabled_stations else 'idle')
            for job in center.jobs:
                car = job.car
                state['vehicles'].append(dict(key=job.key, phase=job.phase, status=job.status, reason=job.reason,
                                              box_id=job.box_id, slot=job.slot, crane=job.crane, equipment=job.equipment,
                                              enabled=job.enabled, speed=car.speed, remaining=car.remaining,
                                              pose=list(car.pose), waiting=job.waiting or car.waiting))
                self.vehicles[job.key] = dict(id=job.key, number=job.key[-2:], position=list(car.pose[:3]),
                                              status=job.status, load=job.box_id if job.phase == 2 else None,
                                              order=job.box_id if job.phase < 4 else None)
        return dict(aiv=state, equipment=equipment, reservations={'equipment': busy},
                    vehicles=list(self.vehicles.values()), max_active_trucks=4)

    def close(self):
        if self.worker:
            self.worker.shutdown(wait=False, cancel_futures=True)
        self.capture.close()
        if self.center:
            follow = getattr(self.owner, 'follow', None) or {}
            if follow.get('device_path') in {self.fleet.path(job.key) for job in self.center.jobs}:
                self.owner.follow = self.owner.follow_viewport = None
            self.center.close()
