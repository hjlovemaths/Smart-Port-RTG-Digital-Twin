"""Rolling assignment of local discharge tickets on the surveyed Waisi stage."""
from dataclasses import dataclass

from aiv_transfer import CRANE_HEADWAY_S, EXIT_CLEARANCE, Delivery, FleetTransfer
from waigaoqiao_iecs_batch import RouteLeg
from waigaoqiao_iecs_vehicles import _hide


INITIAL = (('STS_01', '17'), ('STS_02', '15'), ('STS_01', '17'),
           ('STS_02', '15'), ('STS_01', '17'), ('STS_02', '13'))
YARD_SECONDS = 60.


@dataclass
class Ticket:
    box_id: str
    crane: str
    area: str
    berth: int
    slot: str
    created: float
    state: str = '待派'
    urgent: bool = False
    vehicle: str = ''
    assigned: float | None = None
    completed: float | None = None


class DispatchVehicle(Delivery):
    def __init__(self, run, number, home):
        super().__init__(run, number, home)
        self.enabled = True
        self.reason = ''
        self.ticket = None
        self.phase_since = 0.

    @property
    def available(self):
        # Between unloading and the next dispatch the truck is still at the RTG.
        return self.phase == 5 or (self.phase == 4 and self.car.route is None)

    @property
    def status(self):
        if self.available:
            return self.waiting or ('空闲待命' if self.enabled else '暂停接单')
        return super().status

    def advance(self, dt, owners):
        phase = self.phase
        super().advance(dt, owners)
        if phase != self.phase:
            self.phase_since = self.traffic.time

    def _landed(self):
        self.ticket.state = '已完成'
        self.ticket.completed = self.traffic.time
        self.traffic.stop(self.key)


class DispatchCenter(FleetTransfer):
    """Reserve stock at submission. Bind vehicles only when dispatch is feasible."""

    def __init__(self, stage, roads, orders=INITIAL):
        self.orders = tuple(orders)
        self.events = []
        self.tickets = []
        self.disabled_stations = set()
        self._next_review = 0.
        super().__init__(stage, roads)

    def _prepare(self, roads):
        homes = self._resources(roads, {'STS_01': 5, 'STS_02': 5}, {'17': 1, '15': 1, '13': 1},
                                hide_stock=False)
        self.jobs = [DispatchVehicle(self, i+1, home) for i, home in enumerate(homes[:4])]
        self.roads, self._legs = roads, {}
        for vessel in {quay.stock_vessel for quay in self.quays.values()}:
            self.stage.GetPrimAtPath(vessel).SetInstanceable(False)
        for crane, area in self.orders:
            self.enqueue(crane, area)

    def _log(self, text):
        self.events.append(f'{self.elapsed:.0f}s  {text}')

    def _free_berths(self, crane):
        if crane not in self.quays:
            raise ValueError('未知岸桥')
        used = {t.berth for t in self.tickets if t.crane == crane and t.state != '已取消'}
        return [i for i in range(len(self.quays[crane].slots)) if i not in used]

    def _free_slots(self, area):
        if area not in self.slots:
            raise ValueError('未知箱区')
        used = {t.slot for t in self.tickets if t.state != '已取消'}
        return [slot for slot in self.slots[area] if slot not in used]

    def free_stock(self, crane):
        return len(self._free_berths(crane))

    def free_slots(self, area):
        return len(self._free_slots(area))

    def enqueue(self, crane, area, *, urgent=False):
        berths, slots = self._free_berths(crane), self._free_slots(area)
        if not berths:
            raise ValueError(f'{crane} 可卸的 40 尺船箱已全部分配')
        if not slots:
            raise ValueError(f'{area} 区无空位，请更换箱区')
        ticket = Ticket(f'WQ-40-{len(self.tickets)+1:02}', crane, area, berths[0], slots[0],
                        self.elapsed, urgent=urgent)
        self.tickets.append(ticket)
        self._next_review = 0.
        self._log(f'{ticket.box_id} 入队  {crane} > {ticket.slot}')
        return ticket

    def _pending(self, box_id):
        for ticket in self.tickets:
            if ticket.box_id == box_id and ticket.state == '待派':
                return ticket
        raise ValueError('仅可修改待派任务')

    def cancel(self, box_id):
        self._pending(box_id).state = '已取消'
        self._next_review = 0.
        self._log(f'撤销 {box_id}，已释放船箱和箱位')

    def set_urgent(self, box_id, urgent):
        self._pending(box_id).urgent = urgent
        self._next_review = 0.
        self._log(f'{box_id} ' + ('加急' if urgent else '恢复普通优先级'))

    def set_enabled(self, key, enabled):
        job = next((j for j in self.jobs if j.key == key), None)
        if job is None:
            raise ValueError('未知车辆')
        job.enabled = enabled
        job.waiting = ''
        self._next_review = 0.
        self._log(f'{key} ' + ('恢复接单' if enabled else '暂停接单'))

    def set_station(self, station, enabled):
        """Drain committed work before maintenance. Keep pending cargo on its own vessel."""
        if station not in self.quays and not any(s.equipment == station for s in self.sites.values()):
            raise ValueError('未知交接设备')
        if enabled:
            self.disabled_stations.discard(station)
        else:
            self.disabled_stations.add(station)
        self._next_review = 0.
        self._log(f'{station} ' + ('恢复接单' if enabled else '停派，执行中任务继续'))

    @property
    def done(self):
        return super().done and not any(t.state == '待派' for t in self.tickets)

    def _leg(self, start, end):
        key = (start, end)
        if key not in self._legs:
            self._legs[key] = RouteLeg(self.roads.route(start, end))
        return self._legs[key]

    def _forecast(self):
        """Seconds from now until a station clears, using actual vehicle progress."""
        quay, yard = {}, {}
        speed = self.traffic.speed_mps
        for j in self.jobs:
            if j.phase >= 4:
                continue
            remaining = j.car.remaining / speed
            spent = self.elapsed - j.phase_since
            if j.phase <= 1:
                end = (remaining + CRANE_HEADWAY_S if j.phase == 0
                       else max(0., CRANE_HEADWAY_S - spent))
                quay[j.crane] = max(quay.get(j.crane, 0.), end)
                finish = end + j.legs[1].length / speed + YARD_SECONDS
            else:
                finish = remaining + YARD_SECONDS if j.phase == 2 else max(0., YARD_SECONDS - spent)
            area = j.ticket.area
            yard[area] = max(yard.get(area, 0.), finish)
        return quay, yard

    def _delay(self, leg, vehicle):
        """A moving queue costs less than an actual stop on the proposed route."""
        delay = 0.
        for other in self.jobs:
            if other is vehicle or other.phase not in (0, 2, 4):
                continue
            car = other.car
            if car.route and leg.blocks(car.pose):
                delay += 4. + (min(45., 10. + car.wait_seconds) if car.blocker else 0.)
        return delay

    def _best(self, ready, pending):
        quay, yard = self._forecast()
        speed = self.traffic.speed_mps
        candidates = []
        for job in ready:
            for ticket in pending:
                crane, area = ticket.crane, ticket.area
                empty = self._leg(job.car.pose, self.pickups[crane])
                loaded = self._leg(self.pickups[crane], self.drops[area])
                eta = empty.length / speed
                # On the shared quay lane a stopped STS_02 truck also blocks STS_01 arrivals.
                clear = quay.get(crane, 0.)
                if crane == 'STS_01' and 0 < quay.get('STS_02', 0.) - eta < CRANE_HEADWAY_S + 10:
                    clear = max(clear, quay['STS_02'])
                wait = max(0., clear - eta)
                # Stage vehicles at home, but never hold up a live yard dock.
                if job.phase == 5 and wait > 10.:
                    job.waiting = '等候岸桥作业窗口'
                    continue
                delay = self._delay(empty, job) + self._delay(loaded, job)
                yard_eta = eta + wait + CRANE_HEADWAY_S + loaded.length / speed
                yard_wait = max(0., yard.get(area, 0.) - yard_eta)
                # Give the downstream stop the first approach when both cranes are free.
                upstream = 20. if crane == 'STS_02' and not quay else 0.
                cost = eta + wait + yard_wait + delay + upstream
                rank = (not ticket.urgent, cost, ticket.created, ticket.box_id, job.key)
                candidates.append((rank, job, ticket, empty, loaded, wait + yard_wait, delay))
        return min(candidates, key=lambda c: c[0], default=None)

    def _start(self, choice):
        _, job, ticket, empty, loaded, wait, delay = choice
        area = ticket.area
        quay = self.quays[ticket.crane]
        legs = (empty, loaded, self._leg(self.drops[area], job.home))
        # Only replace the stock mesh when this ticket is committed. Cancellation
        # before dispatch does not touch the scene or require undoing USD edits.
        _hide(self.stage, quay.stock_paths[ticket.berth])
        job.prepare(ticket.box_id, quay, quay.slots[ticket.berth], self.sites[area],
                    self.yards[area], ticket.slot, legs)
        self.traffic.assign(job.key, empty)
        job.ticket = ticket
        job.departed = job.phase_since = ticket.assigned = self.elapsed
        ticket.vehicle, ticket.state = job.key, '执行中'
        job.reason = f'空驶 {empty.length:.0f} m   预计等桥 {wait:.0f} s   路况 +{delay:.0f} s'
        self._log(f'{job.key} 接单 {ticket.box_id} > {ticket.slot}')

    def _dispatch(self):
        released = [j for j in self.jobs if j.phase == 4 and j.available]
        if not released and self.elapsed < self._next_review:
            return
        self._next_review = self.elapsed + 2.
        waiting = [t for t in self.tickets if t.state == '待派']
        pending = [t for t in waiting if t.crane not in self.disabled_stations
                   and self.sites[t.area].equipment not in self.disabled_stations]
        ready = [j for j in self.jobs if j.enabled and j.available]
        for j in released:
            self._log(f'{j.key} 落箱 {j.ticket.box_id} > {j.slot}')
        for job in ready:
            job.waiting = '等待设备恢复接单' if waiting and not pending and job.phase == 5 else ''
        while pending and ready:
            if any(j.phase == 0 and j.car.distance < EXIT_CLEARANCE for j in self.jobs):
                for job in ready:
                    if job.phase == 5:
                        job.waiting = '等候前车驶离'
                ready = [j for j in ready if j.phase != 5]
            choice = self._best(ready, pending)
            if not choice:
                break
            self._start(choice)
            ready.remove(choice[1])
            pending.remove(choice[2])
        for job in released:
            if job.available:
                self.traffic.assign(job.key, job.legs[2])
                self._log(f'{job.key} 空车返场')
