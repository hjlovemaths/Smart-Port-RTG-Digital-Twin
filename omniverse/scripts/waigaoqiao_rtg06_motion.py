"""Session-layer motion and virtual spreader engagement for the 1C/46 demo."""

from dataclasses import dataclass
import math

from pxr import Gf, Sdf, Usd, UsdGeom, Vt
from waigaoqiao_lock_heads import PIN_EXTENSION, prepare_lock_heads


ROOT = '/World/RTG_06'
YARD = '/World/PortMapData/Yard_1C'
BOX = '/World/Box_1C46_Row03'
TROLLEY = ROOT + '/SurveyTrolley'
SPREADER = ROOT + '/SurveySpreader'
ROPES = ROOT + '/SurveyHoistRopes_001/SurveyHoistRopes'
UP = Gf.Vec3d.ZAxis()
ALIGN_XY = .025
ALIGN_Z = .012
TRAVEL_CLEARANCE = .25
ADJUSTMENT_CLEARANCE = .025
BOX_WIDTH = 2.438
BOX_LENGTH = {20: 6.058, 40: 12.192}
INSERTION_DEPTH = .090
PIN_CLEARANCE = .0015
LOCK_SECONDS = .45
MANUAL_GUIDE_RADIUS = .15
MANUAL_GUIDE_SPEED = .20


@dataclass
class _PlcSample:
    name: str
    path: str
    base: Gf.Vec3d
    floor: Gf.Vec3d
    translate: tuple
    trim: object
    departed: object = None


def rig_present(stage):
    return bool(stage and stage.GetPrimAtPath(YARD) and stage.GetPrimAtPath(ROOT))


def survey_axes(stage):
    yard = stage.GetPrimAtPath(YARD)
    axis = yard.GetAttribute('iecs:yardAxisEastNorth').Get()
    along = Gf.Vec3d(*axis, 0).GetNormalized()
    return yard, (along, Gf.Cross(UP, along), UP)


def rig_limits(stage, origin, axes, *, full_yard=False):
    yard = stage.GetPrimAtPath(YARD)
    wheels = yard.GetAttribute('iecs:wheelTrackCenters').Get()
    across = sorted(Gf.Dot(p - origin, axes[1]) for p in wheels)
    floor = yard.GetAttribute('iecs:stackRowCenters').Get()[0][2]
    gantry = (-2.5, 2.5)
    trolley = (across[0] + 1.8, across[1] - 1.8)
    if full_yard:
        stations = yard.GetAttribute('iecs:reachableGantryCenterStationRangeM').Get()
        if stations:
            offset = Gf.Dot(origin - (wheels[0] + wheels[1]) / 2, axes[0])
            gantry = tuple(station - offset for station in stations)
        # The end-mounted sensors extend beyond the ISO box. Keep the full
        # CAD spreader sweep outside the electrical and power rooms and C9.
        trolley = (trolley[0] + 1.05, trolley[1] - .40)
    return (gantry, trolley,
            (floor + origin_height(stage) + PIN_EXTENSION - INSERTION_DEPTH - origin[2], 9.0))


def origin_height(stage):
    fittings = stage.GetPrimAtPath(BOX + '/UpperFittings/TopCornerCastings')
    openings = fittings.GetAttribute('smartPort:openingCenters').Get() if fittings else None
    if openings is None or len(openings) != 4:
        raise ValueError('1C46 演示箱缺少四角锁孔坐标')
    return openings[0][2]


def rig_status(stage, *, full_yard=False):
    if not rig_present(stage):
        return None
    _, axes = survey_axes(stage)
    origin = UsdGeom.XformCache().GetLocalToWorldTransform(stage.GetPrimAtPath(SPREADER)).ExtractTranslation()
    limits = rig_limits(stage, origin, axes, full_yard=full_yard)
    return status((0., 0., 0.), origin, limits, False)


def status(position, origin, limits, locked):
    return dict(
        gantry_m=position[0], trolley_m=position[1], hoist_m=origin[2] + position[2],
        limits_m=dict(gantry=limits[0], trolley=limits[1],
                      hoist=tuple(origin[2] + z for z in limits[2])),
        cargo_control=True, spreader_size_ft=40., spreader_ready=True, locked=locked,
        simulation_only=True, bay='1C46',
    )


class SurveyRTGMotion:
    """Keep the projected port positions and the original exported model pivots."""

    def __init__(self, stage, motion_layer, truck_floor=None, *, bind_sample=True, plc_spreader=False, full_yard=False):
        self.stage = stage
        self.position = (0., 0., 0.)
        self.locked = False
        self.lock_target = None
        self.lock_progress = 0.
        self.height = origin_height(stage) + PIN_EXTENSION - INSERTION_DEPTH
        yard, self.directions = survey_axes(stage)
        rows = yard.GetAttribute('iecs:stackRowCenters').Get()
        self.floor = rows[0][2]
        cache = UsdGeom.XformCache()
        self.origin = cache.GetLocalToWorldTransform(stage.GetPrimAtPath(SPREADER)).ExtractTranslation()
        self.limits = rig_limits(stage, self.origin, self.directions, full_yard=full_yard)
        self.box_base = cache.GetLocalToWorldTransform(stage.GetPrimAtPath(BOX)).ExtractTranslation()
        along = self.directions[0]
        self.yard_supports = tuple(row + along * Gf.Dot(self.box_base - row, along) for row in rows)
        self.box_floor = self.box_base
        self.truck_floor = truck_floor
        self.offset_at_lock = Gf.Vec3d(0.)
        self.cargo_writer = None
        self.departure_spec = None
        self.trim = self.cargo_trim = self.size_motion = None
        self.spreader_size_ft = 40
        self.plc_samples = {}
        self.yard_travel = None
        if truck_floor is not None and any(not low <= value <= high for value, (low, high) in
                                           zip(self.handoff_position(truck_floor), self.limits)):
            raise ValueError('外高桥集卡交接点超出 1C46 演示行程')
        with Usd.EditContext(stage, motion_layer):
            self.lock_rotations = prepare_lock_heads(stage, stage.GetPrimAtPath(SPREADER),
                stage.GetPrimAtPath(BOX + '/UpperFittings/TopCornerCastings'), cache)
            self.layer = motion_layer
            paths = (ROOT, TROLLEY, SPREADER, BOX) if bind_sample else (ROOT, TROLLEY, SPREADER)
            self.ops = tuple(self._translate(path, cache) for path in paths)
            rope = UsdGeom.Mesh.Get(stage, ROPES)
            self.rope_points = tuple(Gf.Vec3d(p) for p in rope.GetPointsAttr().Get())
            self.trimmed_rope_points = self.rope_points
            self.rope_world = cache.GetLocalToWorldTransform(rope.GetPrim())
            self.rope_inverse = self.rope_world.GetInverse()
            # All eight published ropes share the spreader-side height.
            # Split the two vertex rings using the gap between their Z levels.
            heights = [p[2] for p in self.rope_points]
            threshold = (min(heights) + max(heights)) / 2.
            self.lower = tuple(z < threshold for z in heights)
            points_attr = rope.GetPointsAttr()
            points_attr.Set(Vt.Vec3fArray([Gf.Vec3f(p) for p in self.rope_points]))
            extent_attr = rope.GetExtentAttr()
            extent_attr.Set(UsdGeom.PointBased.ComputeExtent(points_attr.Get()))
            self.rope_specs = tuple(motion_layer.GetAttributeAtPath(a.GetPath()) for a in (points_attr, extent_attr))
            if bind_sample:
                departed = stage.GetPrimAtPath(BOX).CreateAttribute(
                    'waigaoqiao:departedSlot', Sdf.ValueTypeNames.Bool, custom=True)
                departed.Set(False)
                self.departure_spec = motion_layer.GetAttributeAtPath(departed.GetPath())
            if plc_spreader:
                from waigaoqiao_spreader_trim import SurveySpreaderTrim

                spreader = stage.GetPrimAtPath(SPREADER)
                self.spreader_world = cache.GetLocalToWorldTransform(spreader)
                self.trim = SurveySpreaderTrim(stage, spreader, self.spreader_world, self.directions[1])
                box = stage.GetPrimAtPath(BOX)
                self.cargo_trim = SurveySpreaderTrim(stage, box, cache.GetLocalToWorldTransform(box), self.directions[1])
                self.plc_samples[40] = _PlcSample('1C46-03', BOX, self.box_base, self.box_floor, self.ops[3],
                                                  self.cargo_trim, self.departure_spec)
        if full_yard:
            from waigaoqiao_rtg_yard_travel import YardTravel

            self.yard_travel = YardTravel(stage, yard, self.origin, self.directions,
                                          self.limits, self.height, TRAVEL_CLEARANCE)
            self.yard_supports += tuple(self.yard_travel.slots.values())

    def bind_transfer_cargo(self, floor, write_floor):
        """Lease the spreader to a session-owned box positioned on a support."""
        if self.departure_spec is not None or self.locked or self.lock_target is not None:
            raise ValueError('RTG06 当前无法更换交接箱')
        self.box_floor = Gf.Vec3d(floor)
        self.cargo_writer = write_floor

    def _translate(self, path, cache):
        prim = self.stage.GetPrimAtPath(path)
        parent_inverse = cache.GetParentToWorldTransform(prim).GetInverse()
        xform = UsdGeom.Xformable(prim)
        op = xform.AddTranslateOp(UsdGeom.XformOp.PrecisionDouble, 'surveyRTG06')
        op.Set(Gf.Vec3d(0.))
        # Apply site-space translations after the model's original local pose.
        xform.SetXformOpOrder([op, *(old for old in xform.GetOrderedXformOps() if old != op)],
                              resetXformStack=xform.GetResetXformStack())
        layer = self.stage.GetEditTarget().GetLayer()
        return layer.GetAttributeAtPath(op.GetAttr().GetPath()), parent_inverse

    def handoff_position(self, box_floor):
        delta = Gf.Vec3d(box_floor) + UP * self.height - self.origin
        return tuple(Gf.Dot(delta, axis) for axis in self.directions)

    def contact(self):
        return (self.origin + self._trim_offset() +
                sum((axis * delta for axis, delta in zip(self.directions, self.position)), Gf.Vec3d(0.)))

    def _trim_offset(self):
        return self.directions[1] * (self.trim.pose[1] if self.trim else 0.)

    def matches_pickup(self):
        return self.trim is None or abs(self.trim.pose[0]) < 1e-6

    @property
    def sample_id(self):
        return self.plc_samples[self.spreader_size_ft].name if self.plc_samples else '1C46-03'

    @property
    def sample_path(self):
        return self.plc_samples[self.spreader_size_ft].path if self.plc_samples else BOX

    def _short_sample(self):
        from waigaoqiao_plc_20ft_sample import create_sample_20ft
        from waigaoqiao_spreader_trim import SurveySpreaderTrim

        rows = sorted(enumerate(self.yard_supports, 1), key=lambda item: (abs(item[0] - 4), item[0]))
        row = next((i for i, floor in rows if i != 3 and
                    abs(Gf.Dot(floor - self.box_floor, self.directions[1])) >= BOX_WIDTH + .05), None)
        if row is None:
            raise ValueError('1C46 缺少可放置 20 尺演示箱的空排')
        with Usd.EditContext(self.stage, self.layer):
            prim = create_sample_20ft(self.stage, self.layer, row=row)
            cache = UsdGeom.XformCache()
            pose = cache.GetLocalToWorldTransform(prim)
            transform = self._translate(prim.GetPath(), cache)
            trim = SurveySpreaderTrim(self.stage, prim, pose, self.directions[1])
        floor = pose.ExtractTranslation()
        return _PlcSample(f'1C46-{row:02d}-20FT', str(prim.GetPath()), floor, floor, transform, trim)

    def adjustment_block(self):
        if self.lock_target is not None:
            return '请等待锁头翻转到位'
        if self.locked:
            clearance = self._support_height(self.box_floor) + TRAVEL_CLEARANCE
            if self.box_floor[2] < clearance - 1e-6:
                return '先起升已锁箱体，留出交接面净空再调整吊具'
        elif self.contact()[2] < self.box_floor[2] + self.height + INSERTION_DEPTH + ADJUSTMENT_CLEARANCE - 1e-6:
            return '请先将吊具升离箱顶再调整'
        return ''

    def move_trim(self, target):
        reason = self.adjustment_block()
        if reason:
            return reason
        yaw, shift = target
        delta = self.directions[1] * (shift - self.trim.pose[1])
        target_floor = self.box_floor + delta
        target_center = self.contact() + delta
        if self.locked:
            roof = max(self._support_height(target_floor), self._inactive_top(target_floor, yaw))
            if target_floor[2] < roof + TRAVEL_CLEARANCE - 1e-6:
                return '请先起升，为箱体与相邻演示箱留出净空'
        elif target_center[2] < self._inactive_top(target_center, yaw) + ADJUSTMENT_CLEARANCE - 1e-6:
            return '请先将吊具升离相邻演示箱再调整'
        with Sdf.ChangeBlock():
            self.trim.set_pose(yaw, shift)
            if self.locked:
                self.box_floor = target_floor
                self.cargo_trim.set_pose(yaw, 0.)
                self._write_sample_floor()
            self.trimmed_rope_points = self.trim.rope_points(self.rope_points, self.lower, self.rope_world)
            self._write_ropes(*self.position[1:])
        return ''

    def set_spreader_size(self, size):
        if size not in (20, 40):
            raise ValueError('外高桥 RTG06 支持 20 尺和 40 尺吊具')
        if size == self.spreader_size_ft:
            return size
        if self.locked:
            raise ValueError('请先落稳演示箱并开锁，再切换吊具尺寸')
        reason = self.adjustment_block()
        if reason:
            raise ValueError(reason)
        if self.size_motion is None:
            from waigaoqiao_spreader_size import SurveySpreaderSize

            axis = self.spreader_world.GetInverse().TransformDir(self.directions[0]).GetNormalized()
            spreader = self.stage.GetPrimAtPath(SPREADER)
            self.size_motion = SurveySpreaderSize(self.stage, spreader, self.layer, axis)
        if size == 20 and size not in self.plc_samples:
            self.plc_samples[size] = self._short_sample()
        self.spreader_size_ft = self.size_motion.set_size(size)
        sample = self.plc_samples[size]
        self.box_base, self.box_floor, self.cargo_trim = sample.base, sample.floor, sample.trim
        return self.spreader_size_ft

    def _write_ropes(self, trolley, hoist):
        upper = self.rope_inverse.TransformDir(self.directions[1] * trolley)
        lower = upper + self.rope_inverse.TransformDir(UP * hoist)
        points = Vt.Vec3fArray([Gf.Vec3f(p + (lower if end else upper))
                                for p, end in zip(self.trimmed_rope_points, self.lower)])
        self.rope_specs[0].default = points
        self.rope_specs[1].default = UsdGeom.PointBased.ComputeExtent(points)

    def _write_sample_floor(self):
        if self.departure_spec is None:
            return
        sample = self.plc_samples.get(self.spreader_size_ft)
        if sample:
            sample.floor = self.box_floor
        delta = self.box_floor - self.box_base
        spec, parent_inverse = sample.translate if sample else self.ops[3]
        spec.default = parent_inverse.TransformDir(delta)
        departed = delta.GetLength() > ALIGN_Z
        attr = sample.departed if sample else self.departure_spec
        if attr is not None and attr.default != departed:
            attr.default = departed

    def _overlaps(self, delta, feet, yaw_deg=None):
        along, across, _ = self.directions
        yaw = math.radians(yaw_deg if yaw_deg is not None else self.trim.pose[0] if self.trim else 0.)
        length = BOX_LENGTH[self.spreader_size_ft]
        longitudinal = (BOX_LENGTH[feet] + length * abs(math.cos(yaw)) + BOX_WIDTH * abs(math.sin(yaw))) / 2
        transverse = (BOX_WIDTH * (1 + abs(math.cos(yaw))) + length * abs(math.sin(yaw))) / 2
        return abs(Gf.Dot(delta, across)) < transverse and abs(Gf.Dot(delta, along)) < longitudinal

    def _inactive_top(self, point, yaw_deg=None):
        return max((sample.floor[2] + self.height + INSERTION_DEPTH
                    for size, sample in self.plc_samples.items()
                    if size != self.spreader_size_ft and self._overlaps(point - sample.floor, size, yaw_deg)),
                   default=-math.inf)

    def set_lock(self, lock):
        if self.lock_target is not None:
            if lock != self.lock_target:
                raise ValueError('请等待锁头翻转到位')
            return
        if lock == self.locked:
            return
        center = self.contact() - UP * self.height
        if lock:
            if not self.matches_pickup():
                raise ValueError('请匹配箱型并将吊具旋转回中后再闭锁')
            delta = center - self.box_floor
            if abs(delta[2]) > PIN_CLEARANCE or Gf.Vec2d(*delta[:2]).GetLength() > PIN_CLEARANCE:
                raise ValueError('将四个锁头对准锁孔，下降至插入到位后再闭锁')
            self.offset_at_lock = -delta
        else:
            support = self._support_height(self.box_floor)
            if self.trim and abs(self.trim.pose[0]) >= 1e-6:
                raise ValueError('请将吊具旋转回中，落稳后再开锁')
            if abs(self.box_floor[2] - support) > ALIGN_Z or not (
                self._on_truck(self.box_floor) or any(self._aligned(self.box_floor, row) for row in self.yard_supports)
            ):
                raise ValueError('将演示箱降到贝位或交接面后再开锁')
        self.lock_target = lock

    def advance_lock(self, dt):
        if self.lock_target is None:
            return
        delta = max(0., dt) / LOCK_SECONDS
        self.lock_progress = (min(1., self.lock_progress + delta) if self.lock_target
                              else max(0., self.lock_progress - delta))
        t = self.lock_progress
        eased = t*t*(3-2*t)
        with Usd.EditContext(self.stage, self.layer), Sdf.ChangeBlock():
            for op in self.lock_rotations:
                op.Set(Gf.Vec3f(35*eased, 0, 90*eased))
        if t == float(self.lock_target):
            self.locked = self.lock_target
            self.lock_target = None

    def _aligned(self, point, target):
        return (Gf.Vec2d(*point[:2]) - Gf.Vec2d(*target[:2])).GetLength() <= ALIGN_XY

    def _on_truck(self, point):
        return self.truck_floor is not None and self._aligned(point, self.truck_floor)

    def _support_height(self, point):
        return self.truck_floor[2] if self._on_truck(point) else self.floor

    def lower_manually(self, target, dt):
        """While E is held, center a nearby open spreader before insertion."""
        if self.locked or self.lock_target is not None:
            return self.move(target)
        pickup = self.handoff_position(self.box_floor)
        roof = pickup[2] + INSERTION_DEPTH
        delta = Gf.Vec2d(pickup[0]-self.position[0], pickup[1]-self.position[1])
        distance = delta.GetLength()
        if (self.position[2] >= roof - 1e-6 and target[2] <= roof
                and PIN_CLEARANCE < distance <= MANUAL_GUIDE_RADIUS
                and all(lo <= v <= hi for v, (lo, hi) in zip(pickup[:2], self.limits[:2]))):
            step = delta * min(1., MANUAL_GUIDE_SPEED * dt / distance)
            self.move((self.position[0]+step[0], self.position[1]+step[1], roof))
            return '正在对准四角锁孔，保持 E 继续下降'
        reason = self.move(target)
        if reason == '已到箱顶，请对准四角锁孔':
            corrections = [f'{positive if d > 0 else negative} {abs(d)*100:.0f} 厘米'
                           for d, positive, negative in zip(delta, ('W','D'), ('S','A')) if abs(d) >= .005]
            return '已到箱顶，请点按 ' + '、'.join(corrections) + ' 对位后按 E'
        return reason

    def move(self, requested):
        """Update gantry, trolley and hoist offsets, returning any blocked-axis reason."""
        if self.lock_target is not None:
            return '请等待锁头翻转到位'
        if len(requested) != 3 or any(not lo - 1e-6 <= v <= hi + 1e-6
                                      for v, (lo, hi) in zip(requested, self.limits)):
            raise ValueError('RTG06 目标超出允许行程')
        target = tuple(min(hi, max(lo, v)) for v, (lo, hi) in zip(requested, self.limits))
        reason = ''
        if self.yard_travel is not None:
            target, reason = self.yard_travel.restrict(self.position, target, self.locked)
        gantry, trolley, hoist = target
        along, across, _ = self.directions
        previous_floor = self.box_floor
        center = self.origin + along * gantry + across * trolley + UP * hoist + self._trim_offset()
        if self.locked:
            cargo = center - UP * self.height + self.offset_at_lock
            horizontal = (gantry, trolley) != self.position[:2]
            clearance = max(self._support_height(self.box_floor), self._support_height(cargo),
                            self._inactive_top(self.box_floor), self._inactive_top(cargo))
            if horizontal and min(cargo[2], self.box_floor[2]) < clearance + TRAVEL_CLEARANCE:
                gantry, trolley = self.position[:2]
                cargo = self.box_floor + UP * (hoist - self.position[2])
                reason = '先起升箱体，留出交接面净空后再平移'
            floor = self._support_height(cargo)
            support = max(floor, self._inactive_top(cargo))
            if support > floor or (self.trim and abs(self.trim.pose[0]) >= 1e-6):
                support += TRAVEL_CLEARANCE
            if cargo[2] < support:
                hoist += support - cargo[2]
                cargo[2] = support
                if support > floor and not reason:
                    reason = '附近有另一个演示箱，或吊具需要旋转回中，当前无法落箱'
            self.box_floor = cargo
        else:
            delta = center - self.box_floor
            overlap = self._overlaps(delta, self.spreader_size_ft)
            seated = self.box_floor[2] + self.height
            roof = seated + INSERTION_DEPTH
            xy_error = Gf.Vec2d(*delta[:2]).GetLength()
            compatible = self.matches_pickup()
            aligned = compatible and xy_error <= PIN_CLEARANCE
            # Keep the previous manual capture tolerance. The centering guides
            # seat all four heads before allowing travel below the top plate.
            if (compatible and not aligned and xy_error <= ALIGN_XY and center[2] <= roof and
                    hoist < self.position[2] and (gantry, trolley) == self.position[:2]):
                pick = self.handoff_position(self.box_floor)
                pick = (pick[0], pick[1] - (self.trim.pose[1] if self.trim else 0.), pick[2])
                if all(low <= v <= high for v, (low, high) in zip(pick[:2], self.limits[:2])):
                    gantry, trolley = pick[:2]
                    aligned = True
            current = self.contact() - self.box_floor
            inserted = self.contact()[2] < roof - 1e-6 and Gf.Vec2d(*current[:2]).GetLength() <= PIN_CLEARANCE
            if (gantry, trolley) != self.position[:2] and (inserted or
                    (overlap and not aligned and self.contact()[2] < roof - 1e-6)):
                gantry, trolley = self.position[:2]
                aligned = compatible and Gf.Vec2d(*current[:2]).GetLength() <= PIN_CLEARANCE
                overlap = self._overlaps(current, self.spreader_size_ft)
                reason = '请先起升，使锁头退出箱顶后再平移'
            if overlap:
                stop_z = seated if aligned else roof if compatible else roof + ADJUSTMENT_CLEARANCE
                hoist = max(hoist, stop_z - self.origin[2])
                if center[2] <= stop_z + 1e-6 and not reason:
                    reason = ('四角锁头已插入，可闭锁' if aligned else '已到箱顶，请对准四角锁孔' if compatible
                              else '请匹配箱型并将吊具旋转回中后再下降')
            obstacle = self._inactive_top(center) + ADJUSTMENT_CLEARANCE - self.origin[2]
            if hoist < obstacle:
                if (gantry, trolley) != self.position[:2] and self.position[2] < obstacle:
                    gantry, trolley = self.position[:2]
                    hoist = self.position[2]
                else:
                    hoist = obstacle
                reason = '到达另一箱型的箱顶，请与目标演示箱对位后再下降'
        target = (gantry, trolley, hoist)
        if target == self.position:
            return reason
        trolley_delta = across * trolley
        hoist_delta = UP * hoist
        gantry_changed = gantry != self.position[0]
        trolley_changed = trolley != self.position[1]
        spreader_changed = trolley_changed or hoist != self.position[2]
        with Sdf.ChangeBlock():
            # The ropes and trolley inherit gantry travel from their parent.
            shifts = (along * gantry, trolley_delta, trolley_delta + hoist_delta)
            changed = (gantry_changed, trolley_changed, spreader_changed)
            for (spec, transform), shift, dirty in zip(self.ops, shifts, changed):
                if dirty:
                    spec.default = transform.TransformDir(shift)
            if spreader_changed:
                self._write_ropes(trolley, hoist)
            if self.box_floor != previous_floor:
                self._write_sample_floor()
        if self.cargo_writer is not None and self.box_floor != previous_floor:
            self.cargo_writer(Gf.Vec3d(self.box_floor))
        self.position = target
        return reason

    def state(self):
        state = status(self.position, self.origin, self.limits, self.locked)
        state['spreader_size_ft'] = self.spreader_size_ft
        state['spreader_ready'] = self.lock_target is None
        state['lock_transition'] = ('closing' if self.lock_target else 'opening') if self.lock_target is not None else ''
        return state
