"""Moving STS_01 ship scan with temporary scene overlays."""

import asyncio
import math

from large_vessel_layout import SHIP
from rtg_lidar_mounts import mount_transform, world_pose
from sts_lidar_mounts import CRANE_ID, HOIST_PATH, STS_MOUNTS, under_spreader_pose

from . import sim_pointcloud, sim_workbench

RANGE_M = 60
TRAVEL_M = 6
ROOT = "/World/SmartPortShipScan"


def _scan_target(stage, position, limits, metres_per_unit):
    from pxr import Gf, Usd, UsdGeom

    ship = stage.GetPrimAtPath(SHIP)
    if not ship:
        raise ValueError("当前场景没有可扫描的船舶。")
    eye, deck, _, _ = under_spreader_pose(stage)
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"]).ComputeWorldBound(ship).ComputeAlignedRange()
    low, high = bounds.GetMin(), bounds.GetMax()
    if bounds.IsEmpty() or not (low[0] < eye[0] < high[0] and low[1] < eye[1] < high[1]
                                and (eye[2] - high[2]) * metres_per_unit >= 3):
        raise ValueError("请先将 STS_01 吊具停在船箱区上方。")
    crane = f"/World/STSControls/{CRANE_ID}"
    direction = mount_transform(stage, crane, None).TransformDir(Gf.Vec3d(0, -1, 0))
    sign = 1 if (bounds.GetMidpoint()[0] - eye[0]) * direction[0] >= 0 else -1
    target = max(limits[0], min(limits[1], position + sign * TRAVEL_M))
    end = eye + direction * (target - position)
    if abs(target - position) < 1 or not (low[0] < end[0] < high[0] and low[1] < end[1] < high[1]):
        raise ValueError("STS_01 当前船侧位置没有足够的扫描行程。")
    return target, deck[2]


class ScanOverlay:
    def __init__(self, stage, metres_per_unit, deck_z):
        from pxr import Gf, Sdf, Usd, UsdGeom

        self.stage = stage
        self.metres_per_unit = metres_per_unit
        self.deck_z = deck_z
        self.samples = {}
        self.layer = Sdf.Layer.CreateAnonymous("smartport_ship_scan.usda")
        stage.GetSessionLayer().subLayerPaths.insert(0, self.layer.identifier)
        try:
            with Usd.EditContext(stage, self.layer):
                self.rays = UsdGeom.BasisCurves.Define(stage, ROOT + "/Sweep")
                self.rays.CreateTypeAttr(UsdGeom.Tokens.linear)
                self.rays.SetWidthsInterpolation(UsdGeom.Tokens.constant)
                self.rays.CreateWidthsAttr([0.075 / metres_per_unit])
                self.rays.CreateDisplayColorAttr([Gf.Vec3f(0.05, 0.95, 1.0)])
                self.points = UsdGeom.Points.Define(stage, ROOT + "/Returns")
                self.points.SetWidthsInterpolation(UsdGeom.Tokens.constant)
                self.points.CreateWidthsAttr([0.095 / metres_per_unit])
                self.points.CreateDisplayColorPrimvar(UsdGeom.Tokens.vertex)
        except Exception:
            self.close()
            raise

    def draw_fans(self, fans):
        from pxr import Gf, Usd

        vertices, counts = [], []
        for origin, ends in fans:
            ends = [Gf.Vec3f(end) for end in ends]
            for end in ends:
                vertices.extend((Gf.Vec3f(origin), end))
                counts.append(2)
            if len(ends) > 1:
                vertices.extend(ends)
                counts.append(len(ends))
        with Usd.EditContext(self.stage, self.layer):
            self.rays.GetCurveVertexCountsAttr().Set(counts)
            self.rays.GetPointsAttr().Set(vertices)

    def sweep(self, phase):
        from pxr import Gf

        fans = []
        row = round(22 * (1 - abs(2 * (phase % 1) - 1)))
        for mount in STS_MOUNTS:
            transform = mount_transform(self.stage, mount.parent_path, None)
            origin, yaw, pitch = world_pose(transform, mount.offset, mount.angles)
            origin = Gf.Vec3d(*origin)
            fan = sim_pointcloud._scan_directions(yaw, pitch, rotary=False).reshape(23, 71, 3)[row, ::10]
            ends = []
            for x, y, z in fan:
                if z >= -0.15:
                    continue
                reach = min(RANGE_M / self.metres_per_unit, max(0, (self.deck_z - origin[2]) / z))
                end = Gf.Vec3f(origin + Gf.Vec3d(float(x), float(y), float(z)) * float(reach))
                ends.append(end)
            fans.append((origin, ends))
        self.draw_fans(fans)

    def add_returns(self, points, labels):
        from pxr import Gf, Usd

        for point, label in zip(points, labels):
            voxel = tuple(math.floor(axis * self.metres_per_unit / 0.08) for axis in point)
            self.samples[voxel] = point, label
        colors = (Gf.Vec3f(0.08, 0.9, 1.0), Gf.Vec3f(1.0, 0.59, 0.12))
        lift = 0.035 / self.metres_per_unit
        with Usd.EditContext(self.stage, self.layer):
            self.points.GetPointsAttr().Set([Gf.Vec3f(x, y, z + lift) for (x, y, z), _ in self.samples.values()])
            self.points.GetDisplayColorAttr().Set([colors[label] for _, label in self.samples.values()])

    def close(self):
        layers = self.stage.GetSessionLayer().subLayerPaths
        if self.layer.identifier in layers:
            layers.remove(self.layer.identifier)

    def hide_sweep(self):
        from pxr import Usd

        with Usd.EditContext(self.stage, self.layer):
            self.rays.MakeInvisible()


async def run(runtime, stage):
    import omni.kit.app
    from pxr import UsdGeom

    if runtime.stage != stage:
        raise ValueError("港区场景已切换。")
    positions, limits, moving = sim_workbench._status(runtime, "sts01")
    if moving:
        raise ValueError("请等待 STS_01 当前动作结束后再演示。")
    runtime._guard_manual("sts", CRANE_ID)
    scale = UsdGeom.GetStageMetersPerUnit(stage)
    target, deck_z = _scan_target(stage, positions["trolley_m"], limits["trolley_m"], scale)
    runtime.set_view({"target": "spreader", "device_path": HOIST_PATH, "view": "angled",
                      "azimuth_deg": -145, "elevation_deg": 34, "distance_m": 77, "field_of_view_deg": 61})
    operation = runtime.operations[runtime.ship_scan_id]
    operation.update(progress=0.0, range_m=RANGE_M)
    app = omni.kit.app.get_app()
    display = ScanOverlay(stage, scale, deck_z)
    motion = sample = None
    try:
        display.sweep(0)
        motion = sim_workbench.start_sts_motion(runtime, positions, "trolley_m", target)
        thresholds = iter((0, 0.5, 1))
        threshold = next(thresholds)
        started = asyncio.get_running_loop().time()
        async with asyncio.timeout(45):
            while threshold is not None or sample is not None:
                await app.next_update_async()
                if motion["status"] in {"failed", "cancelled"}:
                    if motion.get("error"):
                        raise ValueError(motion["error"])
                    raise asyncio.CancelledError
                operation["progress"] = motion["progress"]
                display.sweep((asyncio.get_running_loop().time() - started) * 0.75)
                if sample is not None and sample.done():
                    points, labels, _ = sample.result()
                    display.add_returns(points, labels)
                    operation["point_count"] = len(display.samples)
                    sample = None
                if sample is None and threshold is not None and motion["progress"] >= threshold:
                    sample = asyncio.create_task(sim_pointcloud.scan_ship(stage, RANGE_M))
                    threshold = next(thresholds, None)
        display.hide_sweep()
        operation["phase"] = "show_returns"
        await asyncio.sleep(2)
        return {"point_count": len(display.samples), "travel_m": abs(target - positions["trolley_m"])}
    finally:
        if runtime.stage == stage and motion is not None and runtime.sim_sts_motion_id == motion["operation_id"]:
            sim_workbench.stop_sts_motion(runtime)
        display.close()
        if sample is not None:
            sample.cancel()
            await asyncio.gather(sample, return_exceptions=True)
