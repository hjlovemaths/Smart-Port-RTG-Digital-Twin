"""Route jobs for the independent Waisi AIV simulation. No live device I/O."""
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
import logging

from aiv_network import snap_to_lane
from aiv_planner import RoutePlan, plan_route
from aiv_traffic import AivTraffic
from build_waigaoqiao_ground import east_north


# First two westbound lanes after the parking exit. Serve the far stops first.
DEMO_ROWS = (
    ('1030000762821531301', (5, 3, 1, 9, 7)),
    ('1030000760901529301', (6, 4, 2, 10, 8)),
)


@dataclass
class Order:
    target: tuple
    previous: RoutePlan | None = None
    distance: float = 0.
    job: Future | None = None
    error: str = ''
    detours: int = 0
    detour_from: tuple | None = None


class Dispatch:
    """Single planning worker. Only the simulation thread may change vehicle poses."""

    def __init__(self, roads):
        self.roads = roads
        self.homes = {f'AIV{i:03}': pose for i, (_, pose) in
                      enumerate(roads.workbench_parking_homes(30)[20:], 1)}
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='aiv-planning')
        self.orders = {}
        self.reset()

    def _cancel(self, key):
        order = self.orders.get(key)
        if order and order.job:
            order.job.cancel()
            order.job = None

    def close(self):
        for key in self.orders:
            self._cancel(key)
        self.worker.shutdown(wait=False, cancel_futures=True)

    def reset(self):
        for key in self.orders:
            self._cancel(key)
        self.orders.clear()
        self.closed = set()
        self.traffic = AivTraffic()
        for key, pose in self.homes.items():
            self.traffic.add(key, pose)
        self.paused = False
        self.starting = False
        self.elapsed = 0.

    @property
    def vehicles(self):
        return self.traffic.vehicles

    def dispatch(self, key, xy):
        hit = snap_to_lane(self.roads, *xy)
        if not hit:
            raise ValueError('请点击铺装直行车道，距中心线不超过 4 米')
        if hit.lane in self.closed:
            raise ValueError('目标车道已封闭')
        self._cancel(key)
        # Preserve the exit connector when retargeting inside the parking lot.
        previous = self.orders.get(key)
        order = Order(tuple(hit.pose[:2]))
        if previous:
            order.previous, order.distance = previous.previous, previous.distance
        self.orders[key] = order
        self._plan(key)
        return hit

    def _plan(self, key):
        self._cancel(key)
        car, order = self.vehicles[key], self.orders[key]
        if car.route:
            order.previous, order.distance = car.route, car.distance
        self.traffic.stop(key)
        order.error = ''
        order.detour_from = None
        order.job = self.worker.submit(plan_route, self.roads, car.pose, order.target,
                                       closed=frozenset(self.closed), previous=order.previous,
                                       distance=order.distance, obstacles=self._parked(key))

    def _parked(self, key):
        return tuple(car.pose for k, car in self.vehicles.items()
                     if k != key and (car.arrived or (not car.route and car.pose != self.homes[k]
                                                     and (k not in self.orders or not self.orders[k].job))))

    def set_closed(self, lanes):
        """Invalidate both committed and outstanding routes on a closure."""
        lanes = set(lanes)
        added, removed = lanes - self.closed, self.closed - lanes
        self.closed = lanes
        for key, order in self.orders.items():
            car = self.vehicles[key]
            if (order.job or (removed and order.error) or
                    (car.route and not car.arrived and added.intersection(car.route.lanes))):
                self._plan(key)

    def demo(self):
        self.reset()
        self.starting = True
        for lane, numbers in DEMO_ROWS:
            for i, n in enumerate(numbers):
                point, _ = self.roads._lane_position(lane, 97. - 21. * i)
                self.dispatch(f'AIV{n:03}', east_north(point))

    def _accept(self, key, order):
        job, order.job = order.job, None
        detour, order.detour_from = order.detour_from, None
        if detour:
            current = self.vehicles[key]
            if (current.pose, current.blocker) != detour:
                return
        try:
            route = job.result()
            if self.closed.intersection(route.lanes):
                raise ValueError('路线经过封闭车道')
            self.traffic.assign(key, route)
            if detour:
                order.detours += 1
            order.previous, order.distance = route, 0.
        except Exception as exc:
            if not isinstance(exc, ValueError):
                logging.exception('AIV route failed for %s', key)
            if not detour:
                order.error = str(exc)

    def step(self, seconds):
        for key, order in self.orders.items():
            if order.job and order.job.done():
                self._accept(key, order)
        if self.starting:
            self.starting = any(o.job for o in self.orders.values())
            if self.starting:
                return
        if self.paused or seconds <= 0:
            return
        self.elapsed += seconds
        for request in self.traffic.step(seconds):
            key = request.key
            order = self.orders[key]
            car = self.vehicles[key]
            if not order.job and car.route:
                # Keep the original route and reservations while a detour is
                # evaluated. Discard it if the queue clears in the meantime.
                order.detour_from = car.pose, request.blocker
                obstacles = set(self._parked(key))
                obstacles.add(request.obstacle)
                order.job = self.worker.submit(
                    plan_route, self.roads, car.pose, order.target, closed=frozenset(self.closed),
                    obstacles=tuple(sorted(obstacles)), previous=car.route, distance=car.distance)
