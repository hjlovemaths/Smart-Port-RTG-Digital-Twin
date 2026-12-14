"""Apply RTG_220 TwinState positions through 2C, 3C, 4C and their crossings."""

import builtins
from dataclasses import dataclass
from hashlib import sha256
import math
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom, Vt

from rtg_live_control import _piecewise_map
from rtg_task_state_machine import ROW_TROLLEY_M
from waigaoqiao_iecs_yard import (
    OPERATING_MODEL, _operating_asset, mount_yard_operating_model, operating_model_in_use,
)
from waigaoqiao_rtg220_lock_fit import fit_lock_heads, separate_lock_shanks
from waigaoqiao_runtime import MAP_ROOT


DEVICE = 'RTG_220'
CROSSING_FIELD = 'CR'
PLC_GANTRY_ZERO_M = {'2C': 155.723, '3C': 155.721, '4C': 76.031}
AREAS = tuple(PLC_GANTRY_ZERO_M)
# PLC encoder readings at the west and east handoffs for each crossing.
CROSSING_GATES_M = {('2C', '3C'): (309.82, .02), ('3C', '4C'): (309.84, .05)}
CROSSING_ENCODER_LENGTH_M = 24.75
CROSSING_JOIN_MARGIN_M = 6.
RAIL_END_TOLERANCE_M = .35
GANTRY_BLEND_LIMIT_M = 2.
RIG = '/World/SurveyYardRTGs/RTG_4C'
TRUCK_STOP_M = .48
# Actual LOAD/UNLOAD grip stops fall at several encoder readings around the
# same marked truck lane. Keep the CAD lock line on the lane at those stops.
TRUCK_STOP_READINGS_M = (.30, .85)
# Work-contact readings in R6-to-R1 order. The 3C R1 engineering stop and
# the shared R6/R2 stops for 4C are provisional until measured in those yards.
TROLLEY_STACK_STOPS_M = {
    '2C': (3.84, 6.65, 9.39, 12.39, 15.135, ROW_TROLLEY_M[1]),
    '3C': (3.84, 6.65, 9.39, 12.39, 15.13, ROW_TROLLEY_M[1]),
    '4C': (3.84, 6.44, 9.44, 12.22, 15.13, 17.96),
}
SHORT_SPREADER = Path(__file__).resolve().parents[1] / 'scenes/rtg220_spreader_20ft.usdc'


def uses_rtg220(stage):
    return stage.GetRootLayer().customLayerData.get('smartPort', {}).get('liveRtg') == DEVICE


@dataclass(frozen=True)
class YardGuide:
    origin: Gf.Vec3d
    along: Gf.Vec3d
    across: Gf.Vec3d
    station_limits: tuple
    half_gauge: float
    truck_x: float
    truck_road_z: float
    trolley_stops: tuple[tuple[float, float], ...]

    @classmethod
    def read(cls, stage, area, gauge):
        yard = stage.GetPrimAtPath(f'{MAP_ROOT}/Yard_{area}')
        if not yard:
            raise ValueError(f'当前场景缺少 {area} 堆场标定')
        tracks = yard.GetAttribute('iecs:wheelTrackCenters').Get()
        axis = yard.GetAttribute('iecs:yardAxisEastNorth').Get()
        limits = yard.GetAttribute('iecs:reachableGantryCenterStationRangeM').Get()
        lane = yard.GetAttribute('iecs:truckLaneCenter').Get()
        rows = yard.GetAttribute('iecs:stackRowCenters').Get()
        if not (tracks and len(tracks) == 2 and axis and limits and lane is not None and rows and len(rows) == 6):
            raise ValueError(f'{area} 缺少 RTG 导轨或车道坐标')
        if abs((tracks[1] - tracks[0]).GetLength() - gauge) > .002:
            raise ValueError(f'{area} 导轨轨距与 RTG_220 的 CAD 轨距不匹配')
        origin = (tracks[0] + tracks[1]) / 2
        along = Gf.Vec3d(*axis, 0.).GetNormalized()
        across = Gf.Cross(along, Gf.Vec3d.ZAxis())
        if Gf.Dot(rows[0] - lane, across) < 0:
            across = -across
        truck_x = Gf.Dot(lane - origin, across)
        stops = (*((reading, truck_x) for reading in TRUCK_STOP_READINGS_M), *(
            (reading, Gf.Dot(row - origin, across)) for reading, row in zip(TROLLEY_STACK_STOPS_M[area], rows)
        ))
        return cls(origin, along, across, tuple(limits), gauge / 2, truck_x, lane[2], stops)

    def trolley_x(self, reading):
        first, last = self.trolley_stops[0][0], self.trolley_stops[-1][0]
        # Preserve travel and the existing CAD range check beyond the work stops.
        bounded = max(first, min(last, reading))
        return _piecewise_map(bounded, self.trolley_stops) + (reading - bounded)

    def pose(self, station):
        up = Gf.Vec3d.ZAxis()
        heading = Gf.Cross(up, self.across)
        position = self.origin + self.along * station
        return Gf.Matrix4d(*self.across, 0., *heading, 0., *up, 0., *position, 1.)


class RTG220LiveMotion:
    def __init__(self, stage, *, fit_spreader=True):
        self.stage = stage
        self.fit_spreader = fit_spreader
        self.parked_edit_layer = None
        self.layer = None
        self.last_pose = None
        self.last_yard = None
        self.last_tool_pose = None
        self.gantry_target = self.gantry_rendered = self.gantry_from = None
        self.gantry_elapsed = self.gantry_duration = 0.
        self.size_ft = 40
        self.size_points = None
        self.long_spreader_digest = None
        self.rig = stage.GetPrimAtPath(RIG)
        if not self.rig or not self.rig.GetAttribute('smartPort:guideFitted').Get():
            raise ValueError('当前场景缺少已标定的 RTG_220')
        gauge = self.rig.GetAttribute('smartPort:wheelGaugeM').Get()
        self.guides = {area: YardGuide.read(stage, area, gauge) for area in AREAS}
        self.station_limits = {area: list(guide.station_limits) for area, guide in self.guides.items()}
        for (west, east), (west_gate, east_gate) in CROSSING_GATES_M.items():
            self.station_limits[west][1] = west_gate - PLC_GANTRY_ZERO_M[west]
            self.station_limits[east][0] = east_gate - PLC_GANTRY_ZERO_M[east]
        self.reset_xform = UsdGeom.Xformable(self.rig).GetResetXformStack()
        self.parent_inverse = (Gf.Matrix4d(1.) if self.reset_xform
                               else UsdGeom.XformCache().GetParentToWorldTransform(self.rig).GetInverse())

    def _mount(self):
        if operating_model_in_use(self.rig):
            raise ValueError('RTG_220 已被另一套场景动作占用')
        parked = UsdGeom.XformCache().GetLocalToWorldTransform(self.rig)
        session = self.stage.GetSessionLayer()
        self.layer = self.parked_edit_layer
        if self.layer is None:
            self.layer = Sdf.Layer.CreateAnonymous('waisi_rtg220_live.usda')
            session.subLayerPaths.insert(0, self.layer.identifier)
        try:
            with Usd.EditContext(self.stage, self.layer):
                model = mount_yard_operating_model(self.stage, self.rig).GetPrim()
                self.spreader = model.GetChild('Spreader')
                self.datum = self.spreader.GetAttribute('smartPort:contactDatum').Get()
                xform = UsdGeom.Xformable(self.rig)
                self.gantry = xform.AddTransformOp(opSuffix='rtg220Live')
                self.gantry.Set(parked * self.parent_inverse)
                xform.SetXformOpOrder([self.gantry], self.reset_xform)
                self.trolley = self._axis(model.GetChild('Trolley'))
                self.hoist = self._axis(self.spreader)
                self.trolley.Set(Gf.Vec3d(0.))
                self.hoist.Set(Gf.Vec3d(0.))
                self.ropes = UsdGeom.Mesh(model.GetChild('Ropes'))
                self.rope_points = tuple(self.ropes.GetPointsAttr().Get())
                heights = [p[2] for p in self.rope_points]
                self.rope_split = (min(heights) + max(heights)) / 2
                self.hoist_ceiling = (self.datum[2] + min(h for h in heights if h >= self.rope_split)
                                      - max(h for h in heights if h < self.rope_split))
                self.axes = self.rig.CreateAttribute('smartPort:liveAxesM', Sdf.ValueTypeNames.Double3, custom=True)
                self.yard = self.rig.CreateAttribute('smartPort:liveYard', Sdf.ValueTypeNames.String, custom=True)
                self.bay = self.rig.CreateAttribute('smartPort:liveBay', Sdf.ValueTypeNames.Int, custom=True)
                self.size = self.spreader.CreateAttribute('smartPort:spreaderSizeFt', Sdf.ValueTypeNames.Int, custom=True)
                self.size.Set(40)
                self.last_tool_pose = self.datum[0], self.datum[2]
            if self.fit_spreader:
                self.set_spreader_size(40)
        except Exception:
            self.close()
            raise

    @staticmethod
    def _axis(prim):
        return UsdGeom.Xformable(prim).AddTranslateOp(UsdGeom.XformOp.PrecisionDouble, 'rtg220Live')

    def _gantry_pose(self, area, reading):
        if area != CROSSING_FIELD:
            guide = self.guides[area]
            station = reading - PLC_GANTRY_ZERO_M[area]
            low, high = self.station_limits[area]
            if not low - RAIL_END_TOLERANCE_M <= station <= high + RAIL_END_TOLERANCE_M:
                raise ValueError(f'RTG_220 大车 PLC 米数 {reading:.2f} 超出 {area} 标定行程')
            station = min(high, max(low, station))
            return guide, station, guide.pose(station)

        if self.last_yard is not None:
            previous, previous_reading = self.last_yard
            for (west, east), (west_gate, east_gate) in CROSSING_GATES_M.items():
                gates = {west: west_gate, east: east_gate}
                if previous in gates and abs(previous_reading - gates[previous]) <= CROSSING_JOIN_MARGIN_M:
                    break
            else:
                raise ValueError(f'{previous} 大车位置尚未到达已标定的过街入口')
        else:
            raise ValueError('RTG_220 正在过街，需先收到相邻堆场的位置以确定路段')

        if not -RAIL_END_TOLERANCE_M <= reading <= CROSSING_ENCODER_LENGTH_M + RAIL_END_TOLERANCE_M:
            raise ValueError(f'RTG_220 过街 PLC 米数 {reading:.2f} 超出 {west}–{east} 标定行程')
        west_pose = self.guides[west].pose(west_gate - PLC_GANTRY_ZERO_M[west])
        east_pose = self.guides[east].pose(east_gate - PLC_GANTRY_ZERO_M[east])
        station = min(CROSSING_ENCODER_LENGTH_M, max(0., reading))
        west_point = west_pose.ExtractTranslation()
        point = west_point + (east_pose.ExtractTranslation() - west_point) * (station / CROSSING_ENCODER_LENGTH_M)
        matrix = west_pose if previous == west else east_pose
        matrix.SetTranslateOnly(point)
        return self.guides[previous], station, matrix

    def _draw_gantry(self, position):
        matrix = Gf.Matrix4d(self.gantry_target)
        matrix.SetTranslateOnly(position)
        if matrix == self.gantry_rendered:
            return False
        self.gantry.Set(matrix * self.parent_inverse)
        self.gantry_rendered = matrix
        return True

    def _set_gantry_target(self, matrix, interpolate_for):
        position = matrix.ExtractTranslation()
        if (interpolate_for <= 0. or self.gantry_rendered is None or
                (position - self.gantry_rendered.ExtractTranslation()).GetLength() > GANTRY_BLEND_LIMIT_M):
            self.gantry_target = matrix
            self.gantry_duration = 0.
            self._draw_gantry(position)
        elif matrix != self.gantry_target:
            self.gantry_from = self.gantry_rendered.ExtractTranslation()
            self.gantry_target = matrix
            self.gantry_elapsed = 0.
            self.gantry_duration = interpolate_for

    def tick(self, dt):
        """Advance the displayed gantry between validated PLC positions."""
        if not self.gantry_duration or not math.isfinite(dt) or dt <= 0.:
            return False
        self.gantry_elapsed += dt
        progress = min(1., self.gantry_elapsed / self.gantry_duration)
        target = self.gantry_target.ExtractTranslation()
        if progress == 1.:
            self.gantry_duration = 0.
            position = target
        else:
            position = self.gantry_from + (target - self.gantry_from) * progress
        with Usd.EditContext(self.stage, self.layer):
            return self._draw_gantry(position)

    def apply(self, pose, *, interpolate_for=0., pickup_hoist_m=None):
        area = str(pose.get('currentField')).strip().upper()
        if area not in self.guides and area != CROSSING_FIELD:
            self.last_yard = self.last_pose = None
            raise ValueError(f'{area} 超出 RTG_220 的 2C–4C 跟随范围')
        try:
            number = max(0, int(pose.get('currentBay') or 0))
        except (TypeError, ValueError, OverflowError):
            number = 0
        distance = pose.get('bigcarElecDistance')
        trolley = pose.get('trolleyMeter')
        hoist = pose.get('hoistMeter')
        if any(type(value) not in (int, float) or not math.isfinite(value) for value in (distance, trolley, hoist)):
            raise ValueError('RTG_220 遥测缺少有效的大车、小车或吊具坐标')
        engine = pose.get('bigcarEngineDistance')
        if distance == 0. and type(engine) in (float, int) and math.isfinite(engine) and abs(engine) > CROSSING_JOIN_MARGIN_M:
            raise ValueError('RTG_220 大车电气侧为零，发动机侧读数超出零点范围')
        visual_hoist = hoist
        if pickup_hoist_m is not None:
            gap = hoist - pickup_hoist_m
            # Close the measured pickup gap, then fade the correction as the
            # hoist lifts away from the trailer. Keep the PLC reading intact.
            if 0. < gap < .45:
                weight = min(1., (.45 - gap) / (.45 - .24))
                visual_hoist -= weight * gap
        sample = area, number, distance, trolley, hoist, visual_hoist
        if sample == self.last_pose:
            if interpolate_for <= 0. and self.gantry_duration:
                with Usd.EditContext(self.stage, self.layer):
                    self._set_gantry_target(self.gantry_target, 0.)
            return
        guide, station, matrix = self._gantry_pose(area, distance)
        x = guide.trolley_x(trolley)
        if not -guide.half_gauge < x < guide.half_gauge:
            raise ValueError(f'RTG_220 小车位置超出 {area} CAD 门架')
        if self.layer is None:
            self._mount()
        if not 0 <= hoist < self.hoist_ceiling:
            raise ValueError(f'RTG_220 吊具高度超出 {area} CAD 行程')
        with Usd.EditContext(self.stage, self.layer):
            self._set_gantry_target(matrix, interpolate_for)
            tool_pose = x, visual_hoist
            if any(abs(value - previous) > 1e-8 for value, previous in zip(tool_pose, self.last_tool_pose)):
                trolley_shift = Gf.Vec3d(x - self.datum[0], 0., 0.)
                hoist_shift = Gf.Vec3d(x - self.datum[0], 0., visual_hoist - self.datum[2])
                points = Vt.Vec3fArray([
                    p + Gf.Vec3f(hoist_shift if p[2] < self.rope_split else trolley_shift)
                    for p in self.rope_points
                ])
                self.trolley.Set(trolley_shift)
                self.hoist.Set(hoist_shift)
                self.ropes.GetPointsAttr().Set(points)
                self.ropes.GetExtentAttr().Set(UsdGeom.PointBased.ComputeExtent(points))
                self.last_tool_pose = tool_pose
            self.axes.Set(Gf.Vec3d(station, trolley, hoist))
            self.yard.Set(area)
            self.bay.Set(number)
        self.last_pose = sample
        if area in self.guides:
            self.last_yard = area, distance

    def set_spreader_size(self, feet):
        if self.size_points is not None and feet == self.size_ft:
            return
        mesh = UsdGeom.Mesh(self.spreader.GetChild('Body'))
        if self.size_points is None:
            original = mesh.GetPointsAttr().Get()
            self.long_spreader_digest = sha256(memoryview(original)).hexdigest()
            self.size_points = {40: fit_lock_heads(mesh, original, 40, self.datum)}
            with Usd.EditContext(self.stage, self.layer):
                separate_lock_shanks(mesh, self.size_points[40], self.datum)
        if feet not in self.size_points:
            endpoint_stage = Usd.Stage.Open(str(SHORT_SPREADER))
            endpoint = endpoint_stage.GetDefaultPrim()
            short_points = endpoint.GetAttribute('smartPort:shortPoints').Get()
            expected = endpoint.GetAttribute('smartPort:longPointsSHA256').Get()
            if len(short_points) != len(self.size_points[40]) or self.long_spreader_digest != expected:
                raise ValueError('RTG_220 工作吊具与 20 尺 CAD 标定不匹配')
            self.size_points[20] = fit_lock_heads(mesh, short_points, 20, self.datum)
        points = self.size_points[feet]
        with Usd.EditContext(self.stage, self.layer):
            mesh.GetPointsAttr().Set(points)
            mesh.GetExtentAttr().Set(UsdGeom.PointBased.ComputeExtent(points))
            self.size.Set(feet)
        self.size_ft = feet

    def contact(self):
        return UsdGeom.XformCache().GetLocalToWorldTransform(self.spreader).Transform(self.datum)

    def close(self):
        if self.layer is not None:
            if self.layer == self.parked_edit_layer:
                self.layer.Clear()
            else:
                self.stage.GetSessionLayer().subLayerPaths.remove(self.layer.identifier)
            self.layer = None
        self.last_pose = None
        self.last_yard = None
        self.last_tool_pose = None
        self.gantry_target = self.gantry_rendered = self.gantry_from = None
        self.gantry_elapsed = self.gantry_duration = 0.
        self.size_ft = 40
        self.size_points = None
        self.long_spreader_digest = None


class RTG220SimControl:
    """Drive the visible 4C CAD rig from SIM axis commands in a reversible layer."""

    owner = 'sim'
    motion = None  # The separate RTG06 sample has no motion controller in this lease.

    def __init__(self, stage):
        self.stage = stage
        self.live = RTG220LiveMotion(stage, fit_spreader=False)
        self.guide = self.live.guides['4C']
        rig_position = UsdGeom.XformCache().GetLocalToWorldTransform(self.live.rig).ExtractTranslation()
        station = Gf.Dot(rig_position - self.guide.origin, self.guide.along)
        asset = Sdf.Layer.FindOrOpen(str(_operating_asset(stage)))
        datum_path = OPERATING_MODEL.AppendChild('Spreader').AppendProperty('smartPort:contactDatum')
        datum = asset.GetAttributeAtPath(datum_path) if asset else None
        ropes = asset.GetAttributeAtPath(OPERATING_MODEL.AppendChild('Ropes').AppendProperty('points')) if asset else None
        if not datum or not ropes:
            raise ValueError('RTG_220 操作模型缺少 CAD 吊具或钢丝绳标定')
        x, _, hoist = datum.default
        heights = [p[2] for p in ropes.default]
        split = (min(heights) + max(heights)) / 2
        ceiling = hoist + min(h for h in heights if h >= split) - max(h for h in heights if h < split)
        stops = self.guide.trolley_stops
        monotonic = tuple(dict((y, reading) for reading, y in reversed(stops)).items())
        trolley = _piecewise_map(x, tuple(sorted(monotonic)))
        if x < stops[0][1]:
            trolley = stops[0][0] + x - stops[0][1]
        elif x > stops[-1][1]:
            trolley = stops[-1][0] + x - stops[-1][1]
        clearance = .05
        self.limits = (tuple(self.live.station_limits['4C']),
                       (stops[0][0] - self.guide.half_gauge - stops[0][1] + clearance,
                        stops[-1][0] + self.guide.half_gauge - stops[-1][1] - clearance),
                       (0., ceiling - clearance))
        self.position = tuple(min(hi, max(lo, value)) for value, (lo, hi) in
                              zip((station, trolley, hoist), self.limits))
        # Register the empty edit layer while reading the parked rig, before
        # an operator command needs to produce its first moving frame.
        self.live.parked_edit_layer = Sdf.Layer.CreateAnonymous('waisi_rtg220_sim.usda')
        stage.GetSessionLayer().subLayerPaths.insert(0, self.live.parked_edit_layer.identifier)

    def get_positions(self):
        return self.position

    def claim(self):
        from waigaoqiao_rtg_control import KEY, active_control
        from waigaoqiao_twin_driver import twin_status

        other = active_control(self.stage)
        if other is self:
            return
        twin = twin_status(self.stage)
        if other or operating_model_in_use(self.live.rig) or (twin.get('running') and twin.get('mode') == 'follow'):
            raise ValueError('RTG_220 已由其他仿真链路控制')
        try:
            self._apply(self.position)
            setattr(builtins, KEY, self)
        except Exception:
            self.live.close()
            raise

    def _apply(self, values):
        station, trolley, hoist = values
        self.live.apply({'currentField': '4C', 'bigcarElecDistance': station + PLC_GANTRY_ZERO_M['4C'],
                         'trolleyMeter': trolley, 'hoistMeter': hoist})
        self.position = values

    def set_gantry_safe(self, value):
        self._apply((value, *self.position[1:]))

    def set_trolley_safe(self, value):
        self._apply((self.position[0], value, self.position[2]))

    def set_hoist_safe(self, value):
        self._apply((*self.position[:2], value))

    def close(self):
        from waigaoqiao_rtg_control import KEY, active_control

        self.live.close()
        if active_control(self.stage) is self:
            delattr(builtins, KEY)

    def dispose(self):
        self.close()
        layer = self.live.parked_edit_layer
        if layer is not None:
            self.stage.GetSessionLayer().subLayerPaths.remove(layer.identifier)
            self.live.parked_edit_layer = None
