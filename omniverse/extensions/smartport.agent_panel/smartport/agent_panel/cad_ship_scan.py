"""Live scene raycasts from the imported STS laser 110 mount."""

import asyncio
from collections import Counter
from dataclasses import dataclass
from statistics import median

from . import imported_sts, sim_pointcloud

HORIZONTAL_FOV = (-60., 60.)
VERTICAL_FOV = (-10., 10.)
SCANNER = "laser_110"
RANGE_M = 60
SAMPLE_PERIOD = .25
_active = None


def active_controller(stage, crane=None):
    if _active and _active[0] == stage and crane in (None, _active[1]):
        return _active[2]
    return None


def directions():
    """A downward fan, wide across ship rows and narrow along the bay axis."""
    import numpy as np

    across, along = np.meshgrid(
        np.tan(np.deg2rad(np.linspace(*HORIZONTAL_FOV, 121))),
        np.tan(np.deg2rad(np.linspace(*VERTICAL_FOV, 21))),
    )
    vectors = np.stack((across, along, -np.ones_like(across)), axis=-1)
    return vectors / np.linalg.norm(vectors, axis=-1, keepdims=True)


@dataclass(frozen=True)
class Bay:
    number: int
    y: float
    half_pitch: float

    @property
    def window(self):
        return self.y - self.half_pitch, self.y + self.half_pitch


class Scanner:
    def __init__(self, stage, crane):
        from pxr import Gf, Usd, UsdGeom

        if crane not in imported_sts.CRANES:
            raise ValueError("激光 110 扫描支持 STS_08～STS_11。")
        self.stage, self.crane = stage, crane
        self.root = stage.GetPrimAtPath(f"{imported_sts.CRANE_ROOT}/{crane}")
        if not self.root:
            raise ValueError(f"当前场景没有 {crane}。")
        self.scale = UsdGeom.GetStageMetersPerUnit(stage)
        parts = [stage.GetPrimAtPath(path) for path in self.root.GetRelationship("sts:trolleyParts").GetTargets()]
        sensors = [child for part in parts if part and "激光110" in part.GetDisplayName()
                   for child in part.GetChildren() if child.GetDisplayName() == "EMX-1"]
        if len(sensors) != 1:
            raise ValueError(f"{crane} 未找到唯一的激光 110 CAD 机位。")
        self.sensor = sensors[0]
        self.vessel = self.root.GetAttribute("sts:servingVessel").Get()
        ship = stage.GetPrimAtPath(self.vessel) if self.vessel else None
        layout = (ship.GetChild("DemoBayLayout") or ship.GetChild("BayPlan")) if ship else None
        if not layout or not ship.GetChild("Hull"):
            raise ValueError(f"{crane} 当前没有配置可扫描的船舶贝位。")
        transforms = UsdGeom.XformCache()
        bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
        sensor_bounds = bounds.ComputeWorldBound(self.sensor).ComputeAlignedRange()
        if sensor_bounds.IsEmpty():
            raise ValueError(f"{crane} 激光 110 缺少可用的设备几何。")
        origin = sensor_bounds.GetMidpoint()
        origin[2] = sensor_bounds.GetMin()[2] - .02 / self.scale
        self.local_origin = transforms.GetLocalToWorldTransform(self.sensor).GetInverse().Transform(origin)
        self.ship_to_world = transforms.GetLocalToWorldTransform(ship)
        self.world_to_ship = self.ship_to_world.GetInverse()
        self.hull = bounds.ComputeRelativeBound(ship.GetChild("Hull"), ship).ComputeAlignedRange()
        markers = sorted(
            (self.world_to_ship.Transform(transforms.GetLocalToWorldTransform(marker).ExtractTranslation())[1],
             marker.GetAttribute("ship:bay").Get())
            for marker in layout.GetFilteredChildren(Usd.TraverseInstanceProxies())
            if marker.GetAttribute("ship:bay").HasValue()
        )
        pitch = ship.GetAttribute("ship:displayBayPitch").Get()
        if not markers or (pitch is None and len(markers) < 2):
            raise ValueError(f"{crane} 当前没有配置可扫描的船舶贝位。")
        if pitch is None:
            pitch = median(right[0] - left[0] for left, right in zip(markers, markers[1:]))
        self.bays = [Bay(number, y, pitch / 2) for y, number in markers]
        self.fan = directions()
        self.deck_z = self.ship_to_world.Transform(
            Gf.Vec3d(0, 0, ship.GetAttribute("ship:deckZ").Get()))[2]

    def origin(self):
        from pxr import UsdGeom

        return UsdGeom.XformCache().GetLocalToWorldTransform(self.sensor).Transform(self.local_origin)

    def current_bay(self):
        y = self.world_to_ship.Transform(self.origin())[1]
        bay = min(self.bays, key=lambda bay: abs(bay.y - y))
        if abs(bay.y - y) > bay.half_pitch:
            raise ValueError("激光 110 当前位于贝位之外，无法采集当前贝。")
        return bay

    def demo_targets(self):
        from pxr import Gf, UsdGeom

        origin = self.origin()
        current = imported_sts.positions(self.root)
        limits = imported_sts.limits(self.root)
        gantry_axis, trolley_axis = imported_sts.travel_directions(
            UsdGeom.XformCache().GetLocalToWorldTransform(self.root))
        center_x = self.hull.GetMidpoint()[0]
        candidates = [
            (bay, self.ship_to_world.Transform(Gf.Vec3d(center_x, bay.y, 0)) - origin) for bay in self.bays
        ]
        candidates = [(bay, current["gantry"] + Gf.Dot(delta, gantry_axis) * self.scale, delta)
                      for bay, delta in candidates]
        candidates = [(bay, axis, delta) for bay, axis, delta in candidates
                      if limits["gantry"][0] <= axis <= limits["gantry"][1]]
        if not candidates:
            raise ValueError(f"{self.crane} 当前限位内没有可扫的船舶贝位。")
        bay, gantry, delta = min(candidates, key=lambda item: abs(item[1] - current["gantry"]))
        start = current["trolley"] + Gf.Dot(delta, trolley_axis) * self.scale - 3.
        end = start + 6.
        if not limits["trolley"][0] <= start < end <= limits["trolley"][1]:
            raise ValueError(f"{self.crane} 船箱区上方没有足够的小车扫掠行程。")
        return bay, gantry, start, end

    async def sample(self, bay, range_m):
        import omni.kit.app
        import omni.kit.raycast.query as query

        origin = tuple(self.origin())
        rays = [query.Ray(origin, tuple(ray), .10 / self.scale, range_m / self.scale, False)
                for ray in self.world_rays(self.fan.reshape(-1, 3))]
        hits = await sim_pointcloud._raycast(query, query.acquire_raycast_query_interface(),
                                             omni.kit.app.get_app(), rays)
        paths = [hit.get_target_usd_path() if hit.valid else "" for hit in hits]
        return sim_pointcloud._ship_points(hits, paths, {SCANNER: slice(0, len(hits))},
                                          vessel=self.vessel, bay_window=bay.window,
                                          world_to_ship=self.world_to_ship, crane=self.crane)

    def world_rays(self, rays):
        from pxr import Gf, UsdGeom

        gantry, trolley = imported_sts.travel_directions(UsdGeom.XformCache().GetLocalToWorldTransform(self.root))
        return (trolley * float(x) + gantry * float(y) + Gf.Vec3d(0, 0, float(z)) for x, y, z in rays)

    def metadata(self, bay):
        return {
            "crane_id": self.crane, "vessel_path": self.vessel, "bay_id": f"{bay.number:02d}",
            "horizontal_fov_deg": 120, "vertical_fov_deg": 20, "sensor": SCANNER,
            "source": "simulation_raycast",
        }


async def capture_current_bay(stage, project_root, range_m, crane):
    scanner = Scanner(stage, crane)
    bay = scanner.current_bay()
    x = scanner.world_to_ship.Transform(scanner.origin())[0]
    if not scanner.hull.GetMin()[0] < x < scanner.hull.GetMax()[0]:
        target_bay, gantry, start, end = scanner.demo_targets()
        raise ValueError(f"{crane} 小车未到船箱区上方。可移至 {target_bay.number:02d} 贝"
                         f"（大车 {gantry:.2f} m，小车 {(start + end) / 2:.2f} m）后采集。")
    points, labels, stats = await scanner.sample(bay, range_m)
    if not points:
        raise ValueError("当前贝没有收到船体或箱体点云，请检查机位、遮挡和量程。")
    return await sim_pointcloud.export_capture(project_root, points, labels, {**stats, **scanner.metadata(bay)},
                                               scanner.scale, range_m, crane.lower().replace("_", ""), 1, mode="ship")


async def run(runtime, stage, crane):
    import omni.kit.app
    from pxr import Gf
    from .scene_runtime import iecs_runtime
    from .ship_scan_demo import ScanOverlay

    global _active
    if stage != runtime.stage or _active:
        raise ValueError("当前场景已有船扫任务，或场景已切换。")
    runtime._guard_manual("sts", crane)
    iecs = iecs_runtime(stage)
    if iecs and crane in iecs.port_sts:
        raise ValueError(f"请先复位 IECS 仿真，释放 {crane} 的作业姿态。")
    scanner = Scanner(stage, crane)
    bay, gantry, start, end = scanner.demo_targets()
    controller = runtime.owned_sts.get(crane)
    temporary = controller is None or controller.closed
    if temporary:
        controller = imported_sts.Controller(stage, crane)
    elif controller.state != controller.targets or controller.guides_moving:
        raise ValueError(f"请等待 {crane} 当前动作结束后再扫描。")

    operation = runtime.operations[runtime.ship_scan_id]
    operation.update(scanner.metadata(bay), phase="position", range_m=RANGE_M, progress=0., sample_count=0)
    app = omni.kit.app.get_app()
    loop = asyncio.get_running_loop()
    display = None
    pending = None
    _active = (stage, crane, controller)
    try:
        async def step(last):
            await app.next_update_async()
            if stage != runtime.stage:
                raise asyncio.CancelledError
            now = loop.time()
            runtime._guard_manual("sts", crane, allow_ship_scan=True)
            if controller.stopped:
                raise asyncio.CancelledError
            controller.tick(min(.1, now - last))
            return now

        async def move(**axes):
            controller.command(**axes)
            last = loop.time()
            while controller.state != controller.targets:
                last = await step(last)

        # Keep the spreader clear of deck stacks while positioning the trolley.
        async with asyncio.timeout(65):
            await move(hoist=max(controller.hoist_home, controller.state["hoist"]))
            await move(gantry=gantry, trolley=start)
            origin = scanner.origin()
            focus = list(scanner.ship_to_world.Transform(Gf.Vec3d(scanner.hull.GetMidpoint()[0], bay.y, 0)))
            focus[2] = (origin[2] + scanner.deck_z) / 2
            runtime.set_view({"target": "sts", "crane_id": crane, "_focus_point": focus,
                              "view": "angled", "azimuth_deg": -164, "elevation_deg": 9,
                              "distance_m": 70, "field_of_view_deg": 62})
            display = ScanOverlay(stage, scanner.scale, scanner.deck_z)
            operation["phase"] = "scan"
            totals, faces = Counter(), Counter()
            controller.command(trolley=end)
            last, next_sample = loop.time(), 0.
            finished_sample = False
            while not finished_sample or pending is not None:
                last = await step(last)
                origin = scanner.origin()
                beams = scanner.world_rays(scanner.fan[round((last * 8) % 20), ::10])
                ends = [origin + ray * min(RANGE_M / scanner.scale,
                        max(0, (scanner.deck_z - origin[2]) / ray[2])) for ray in beams]
                display.draw_fans([(origin, ends)])
                operation["progress"] = (controller.state["trolley"] - start) / (end - start)
                if pending and pending.done():
                    points, labels, stats = pending.result()
                    if points:
                        display.add_returns(points, labels)
                    totals.update(stats["returns"])
                    faces.update(stats["ship_faces"])
                    operation["point_count"] = len(display.samples)
                    operation["sample_count"] += 1
                    pending = None
                if pending is None and not finished_sample and last >= next_sample:
                    finished_sample = controller.state == controller.targets
                    pending = asyncio.create_task(scanner.sample(bay, RANGE_M))
                    next_sample = last + SAMPLE_PERIOD
            if not display.samples:
                raise ValueError(f"{crane} 的 {bay.number:02d} 贝未收到船体或箱体点云。")
            display.hide_sweep()
            operation["phase"] = "show_returns"
            points, labels = zip(*display.samples.values())
            stats = {**scanner.metadata(bay), "returns": dict(totals), "ship_faces": dict(faces),
                     "sample_count": operation["sample_count"], "travel_m": end - start}
            result = await sim_pointcloud.export_capture(runtime.project_root, points, labels, stats, scanner.scale,
                                                         RANGE_M, crane.lower().replace("_", ""), 1, mode="ship")
            await asyncio.sleep(2)
            return result
    finally:
        try:
            controller.hold()
            if display:
                display.close()
            if pending:
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
        finally:
            if temporary:
                controller.close()
            _active = None
