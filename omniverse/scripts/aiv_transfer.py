"""One or more simultaneous Waisi discharge orders on a shared road network."""
from collections import Counter
from contextlib import ExitStack
from dataclasses import replace
import math

from pxr import Gf, Sdf, Usd, UsdGeom

from aiv_traffic import AivTraffic, FOLLOW_DISTANCE
from waigaoqiao_iecs_batch import RouteLeg
from waigaoqiao_iecs_vehicles import CONTACT_TOLERANCE, SurveyFleet, SurveyQuay, place_floor, world_floor
from waigaoqiao_iecs_yard import survey_yard_sites


CAR = 'AIV001'
PHASES = ('空车前往 STS_01', '岸桥卸船装车', '重车前往 1D', 'RTG 取箱落场', '空车返场', '任务完成')
# Order the two westbound stops downstream first. Staging distances are
# scheduling hints; the traffic controller still checks actual body clearance.
FLEET_ORDERS = (('STS_01', '17'), ('STS_02', '15')) * 2
EXIT_CLEARANCE = 60.
CRANE_HEADWAY_S = 110.


def ground_pose(fleet, deck, yaw):
    return (*deck[:2], deck[2] - fleet.deck_height, yaw)


class Delivery:
    """One physical vehicle and its current pair of crane handoffs."""

    def __init__(self, run, number, home):
        self.stage, self.layer = run.stage, run.layer
        self.traffic, self.fleet = run.traffic, run.fleet
        self.key = f'AIV{number:03}'
        self.home = home
        self.fleet.spawn(self.key, self._deck(home), home[3], instance_body=True,
                         registry_profile={'scene_id': self.key, 'vehicle_type': 'aiv'})
        self.traffic.add(self.key, home)
        self.legs = ()
        self.phase = 5
        self.departed = None
        self.box_id = self.crane = self.equipment = self.slot = self.waiting = ''

    def prepare(self, box_id, quay, berth, site, yard, slot, legs):
        self.box_id = box_id
        self.quay, self.crane = quay, quay.crane
        self.yard, self.equipment = yard, site.equipment
        self.slot, self.destination = slot, site.slots[slot]
        self.berth, self.legs = berth, legs
        self.pickup, self.drop = (leg.samples[-1] for leg in legs[:2])
        self.box = self.fleet.spawn_cargo(self.box_id, self.berth, self.pickup[3])
        self.phase = 0
        self.waiting = ''
        self.departed = None

    def _deck(self, pose):
        return Gf.Vec3d(pose[0], pose[1], pose[2] + self.fleet.aiv_deck_height)

    @property
    def car(self):
        return self.traffic.vehicles[self.key]

    @property
    def status(self):
        if self.waiting or self.car.waiting:
            return self.waiting or self.car.waiting
        if self.phase == 1:
            return self.quay.phase
        if self.phase == 3:
            return self.yard.phase
        return ('空车进场', '', '重车运输', '', '空车返场', '已回库')[self.phase]

    def _check_box(self, expected):
        if (world_floor(self.box) - expected).GetLength() > CONTACT_TOLERANCE:
            raise ValueError(f'{self.key} 箱底未对准交接位置，停止任务')

    def _write_floor(self, point):
        place_floor(self.stage, self.layer, self.box, point)

    def _landed(self):
        self.traffic.assign(self.key, self.legs[2])

    def advance(self, dt, owners):
        if self.phase == 5 or self.departed is None:
            return
        if self.phase in (1, 3):
            actor = self.quay if self.phase == 1 else self.yard
            if not actor.advance(dt):
                return
            if self.phase == 1:
                self._check_box(self.fleet.deck(self.key))
                if self.fleet.cargo(self.key) != self.box:
                    raise ValueError(f'{self.key} 装车确认失败')
                self.traffic.assign(self.key, self.legs[1])
            else:
                self._check_box(self.destination)
                self._landed()
        else:
            pose = self.car.pose
            self.fleet.move(self.key, self._deck(pose), pose[3])
            if not self.car.arrived:
                return
            if self.phase in (0, 2):
                station = self.crane if self.phase == 0 else self.equipment
                if station in owners:
                    self.waiting = f'等待 {station} 交接位净空'
                    return
                self.waiting = ''
                owners[station] = self
            if self.phase == 0:
                self._check_box(self.berth)
                self.quay.begin(self.box, self.key, berth_floor=self.berth)
            elif self.phase == 2:
                self._check_box(self.fleet.deck(self.key))
                self.yard.begin(str(self.box.GetPath()), self.destination, self._write_floor)
                self.fleet.detach(self.key)
        self.phase += 1


class FleetTransfer:
    """Share the clock, traffic controller and one actor per crane across all orders."""
    orders = FLEET_ORDERS

    def __init__(self, stage, roads):
        self.stage = stage
        self.layer = Sdf.Layer.CreateAnonymous('aiv_transfer_motion.usda')
        self.traffic = AivTraffic()
        self.jobs = []
        self.owners = {}
        self._cleanup = ExitStack()
        layers = stage.GetSessionLayer().subLayerPaths
        layers.insert(0, self.layer.identifier)
        self._cleanup.callback(self._remove_layer)
        try:
            with Usd.EditContext(stage, self.layer):
                self._prepare(roads)
        except Exception:
            self.close()
            raise

    def _resources(self, roads, cranes, areas, *, hide_stock=True):
        stage, layer = self.stage, self.layer
        self.fleet = SurveyFleet(stage, layer, root='/World/AivTransfer')
        self._cleanup.callback(self.fleet.close)
        for name in ('AGVFleet', 'AGVNumberPaint'):
            prim = stage.GetPrimAtPath('/World/SoutheastParking/' + name)
            if prim:
                UsdGeom.Imageable(prim).MakeInvisible()

        self.quays, self.pickups = {}, {}
        # Survey anchors were measured at a conventional truck deck. Keep
        # the road poses and lift the two cargo contacts to the AIV seat.
        delta = Gf.Vec3d(0., 0., self.fleet.aiv_deck_height - self.fleet.deck_height)
        for crane, count in cranes.items():
            quay = SurveyQuay(stage, layer, self.fleet, crane=crane, slot_count=count,
                              use_ship_stock=True, hide_ship_stock=hide_stock)
            self._cleanup.callback(quay.close)
            if len(quay.slots) < count:
                raise ValueError(f'{crane} 缺少 {count} 个可卸船箱位')
            self.quays[crane] = quay
            self.pickups[crane] = ground_pose(self.fleet, quay.dock_deck, quay.dock_heading)
            quay.dock_deck = quay.dock_deck + delta

        self.sites = {s.id: s for s in survey_yard_sites(stage) if s.id in areas}
        self.yards, self.drops, self.slots = {}, {}, {}
        for area, count in areas.items():
            site = self.sites.get(area)
            if not site or len(site.slots) < count:
                raise ValueError(f'{area} 箱区缺少 {count} 个可用交接位')
            self.drops[area] = ground_pose(self.fleet, site.dock, site.heading + math.pi)
            site = self.sites[area] = replace(site, dock=site.dock + delta)
            self.yards[area] = site.create_actor(stage, layer)
            # Discharge from the far row toward the road.
            self.slots[area] = sorted(site.slots, key=lambda k: (site.slots[k]-site.dock).GetLength(),
                                      reverse=True)
        return [pose for _, pose in roads.workbench_parking_homes(30)[20:]]

    def _prepare(self, roads):
        homes = self._resources(roads, Counter(k for k, _ in self.orders), Counter(k for _, k in self.orders))
        berths = {k: iter(q.slots) for k, q in self.quays.items()}
        slots = {k: iter(v) for k, v in self.slots.items()}
        for i, (crane, area) in enumerate(self.orders):
            job = Delivery(self, i+1, homes[i])
            points = (job.home, self.pickups[crane], self.drops[area], job.home)
            legs = tuple(RouteLeg(roads.route(a, b)) for a, b in zip(points, points[1:]))
            job.prepare(f'WQ-40-{i+1:02}', self.quays[crane], next(berths[crane]),
                        self.sites[area], self.yards[area], next(slots[area]), legs)
            self.jobs.append(job)
        self._dispatch()

    @property
    def elapsed(self):
        return self.traffic.time

    @property
    def done(self):
        return all(j.phase == 5 for j in self.jobs)

    def _dispatch(self):
        # Only release a follower when its predecessor has physically advanced.
        # Keep additional space for the next container at the same crane.
        for i, job in enumerate(self.jobs):
            if job.departed is not None:
                continue
            for prior in reversed(self.jobs[:i]):
                gap = (CRANE_HEADWAY_S * self.traffic.speed_mps if prior.crane == job.crane
                       else EXIT_CLEARANCE)
                if prior.phase == 0 and prior.car.distance < gap:
                    job.waiting = f'待发 · 等待 {prior.key} 拉开间距'
                    break
            else:
                self.traffic.assign(job.key, job.legs[0])
                job.departed = self.elapsed
                job.waiting = ''

    def step(self, dt):
        if not math.isfinite(dt) or dt < 0:
            raise ValueError('仿真时间无效')
        if self.done or not dt:
            return
        with Usd.EditContext(self.stage, self.layer):
            self._dispatch()
            self.traffic.step(dt)
            # Keep the station booked until the outgoing AGV clears the dock.
            for station, job in tuple(self.owners.items()):
                # A new pickup can follow a drop directly, without a trip home.
                if job.phase not in (1, 3) and job.car.distance >= FOLLOW_DISTANCE:
                    del self.owners[station]
            for job in self.jobs:
                job.advance(dt, self.owners)

    def _remove_layer(self):
        layers = self.stage.GetSessionLayer().subLayerPaths
        if self.layer.identifier in layers:
            layers.remove(self.layer.identifier)

    def close(self):
        self._cleanup.close()


class Transfer(FleetTransfer):
    """Original single-box demo and its public controls."""
    orders = (('STS_01', '1D'),)

    def __init__(self, stage, roads):
        super().__init__(stage, roads)
        job = self.jobs[0]
        self.home, self.pickup, self.drop = job.home, job.pickup, job.drop
        self.quay, self.yard, self.legs = job.quay, job.yard, job.legs
        self.slot, self.destination, self.box = job.slot, job.destination, job.box

    @property
    def phase(self):
        return self.jobs[0].phase

    @property
    def car(self):
        return self.jobs[0].car
