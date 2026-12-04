"""Session-layer motion and virtual spreader engagement for the 1C/46 demo."""

from pxr import Gf, Sdf, Usd, UsdGeom, Vt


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
BOX_WIDTH = 2.438


def rig_present(stage):
    return bool(stage and stage.GetPrimAtPath(YARD) and stage.GetPrimAtPath(ROOT))


def survey_axes(stage):
    yard = stage.GetPrimAtPath(YARD)
    axis = yard.GetAttribute('iecs:yardAxisEastNorth').Get()
    along = Gf.Vec3d(*axis, 0).GetNormalized()
    return yard, (along, Gf.Cross(UP, along), UP)


def rig_limits(stage, origin, axes):
    yard = stage.GetPrimAtPath(YARD)
    wheels = yard.GetAttribute('iecs:wheelTrackCenters').Get()
    across = sorted(Gf.Dot(p - origin, axes[1]) for p in wheels)
    floor = yard.GetAttribute('iecs:stackRowCenters').Get()[0][2]
    # The populated layer reserves 9 m on either side of the sample bay.
    # Keep the 12.192 m load inside this gap and clear of both bogie tracks.
    return ((-2.5, 2.5), (across[0] + 1.8, across[1] - 1.8),
            (floor + origin_height(stage) - origin[2], 9.0))


def origin_height(stage):
    fittings = stage.GetPrimAtPath(BOX + '/UpperFittings/TopCornerCastings')
    openings = fittings.GetAttribute('smartPort:openingCenters').Get() if fittings else None
    if openings is None or len(openings) != 4:
        raise ValueError('1C46 演示箱缺少四角锁孔坐标')
    return openings[0][2]


def rig_status(stage):
    if not rig_present(stage):
        return None
    _, axes = survey_axes(stage)
    origin = UsdGeom.XformCache().GetLocalToWorldTransform(stage.GetPrimAtPath(SPREADER)).ExtractTranslation()
    limits = rig_limits(stage, origin, axes)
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

    def __init__(self, stage, motion_layer, truck_floor=None):
        self.stage = stage
        self.position = (0., 0., 0.)
        self.locked = False
        self.height = origin_height(stage)
        yard, self.directions = survey_axes(stage)
        rows = yard.GetAttribute('iecs:stackRowCenters').Get()
        self.floor = rows[0][2]
        cache = UsdGeom.XformCache()
        self.origin = cache.GetLocalToWorldTransform(stage.GetPrimAtPath(SPREADER)).ExtractTranslation()
        self.limits = rig_limits(stage, self.origin, self.directions)
        self.box_base = cache.GetLocalToWorldTransform(stage.GetPrimAtPath(BOX)).ExtractTranslation()
        along = self.directions[0]
        self.yard_supports = tuple(row + along * Gf.Dot(self.box_base - row, along) for row in rows)
        self.box_floor = self.box_base
        self.truck_floor = truck_floor
        self.offset_at_lock = Gf.Vec3d(0.)
        if truck_floor is not None and any(not low <= value <= high for value, (low, high) in
                                           zip(self.handoff_position(truck_floor), self.limits)):
            raise ValueError('外高桥集卡交接点超出 1C46 演示行程')
        with Usd.EditContext(stage, motion_layer):
            self.ops = tuple(self._translate(path, cache) for path in (ROOT, TROLLEY, SPREADER, BOX))
            rope = UsdGeom.Mesh.Get(stage, ROPES)
            self.rope_points = tuple(Gf.Vec3d(p) for p in rope.GetPointsAttr().Get())
            self.rope_inverse = cache.GetLocalToWorldTransform(rope.GetPrim()).GetInverse()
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
            departed = stage.GetPrimAtPath(BOX).CreateAttribute('waigaoqiao:departedSlot', Sdf.ValueTypeNames.Bool,
                                                               custom=True)
            departed.Set(False)
            self.departure_spec = motion_layer.GetAttributeAtPath(departed.GetPath())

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
        return self.origin + sum((axis * delta for axis, delta in zip(self.directions, self.position)), Gf.Vec3d(0.))

    def set_lock(self, lock):
        if lock == self.locked:
            return
        center = self.contact() - UP * self.height
        if lock:
            # The authored ISO opening array defines the virtual engagement.
            # The native CAD pins have a different pitch in this survey export.
            delta = center - self.box_floor
            if abs(delta[2]) > ALIGN_Z or Gf.Vec2d(*delta[:2]).GetLength() > ALIGN_XY:
                raise ValueError('将 40 尺吊具对齐 1C46 演示箱四角并降到箱顶后再闭锁')
            self.offset_at_lock = -delta
        else:
            support = self._support_height(self.box_floor)
            if abs(self.box_floor[2] - support) > ALIGN_Z or not (
                self._on_truck(self.box_floor) or any(self._aligned(self.box_floor, row) for row in self.yard_supports)
            ):
                raise ValueError('将演示箱降到贝位或交接面后再开锁')
        self.locked = lock

    def _aligned(self, point, target):
        return (Gf.Vec2d(*point[:2]) - Gf.Vec2d(*target[:2])).GetLength() <= ALIGN_XY

    def _on_truck(self, point):
        return self.truck_floor is not None and self._aligned(point, self.truck_floor)

    def _support_height(self, point):
        return self.truck_floor[2] if self._on_truck(point) else self.floor

    def move(self, requested):
        """Update gantry, trolley and hoist offsets, returning any blocked-axis reason."""
        if len(requested) != 3 or any(not lo - 1e-6 <= v <= hi + 1e-6
                                      for v, (lo, hi) in zip(requested, self.limits)):
            raise ValueError('RTG06 目标超出 1C46 演示行程')
        gantry, trolley, hoist = (min(hi, max(lo, v)) for v, (lo, hi) in zip(requested, self.limits))
        along, across, _ = self.directions
        center = self.origin + along * gantry + across * trolley + UP * hoist
        reason = ''
        if self.locked:
            cargo = center - UP * self.height + self.offset_at_lock
            horizontal = (gantry, trolley) != self.position[:2]
            clearance = max(self._support_height(self.box_floor), self._support_height(cargo))
            if horizontal and min(cargo[2], self.box_floor[2]) < clearance + TRAVEL_CLEARANCE:
                gantry, trolley = self.position[:2]
                cargo = self.box_floor + UP * (hoist - self.position[2])
                reason = '先起升箱体，留出交接面净空后再平移'
            support = self._support_height(cargo)
            if cargo[2] < support:
                hoist += support - cargo[2]
                cargo[2] = support
            self.box_floor = cargo
        else:
            delta = center - self.box_floor
            overlap = abs(Gf.Dot(delta, across)) < BOX_WIDTH and abs(Gf.Dot(delta, along)) < 12.192
            box_top = self.box_floor[2] + self.height
            if overlap and center[2] < box_top:
                # Stop downward travel at the box top; lateral docking below
                # box-top height would put the spreader through the load.
                if self.contact()[2] < box_top - ALIGN_Z:
                    gantry, trolley = self.position[:2]
                else:
                    hoist = box_top - self.origin[2]
                reason = '吊具已到箱顶，请对齐四角后闭锁'
        target = (gantry, trolley, hoist)
        if target == self.position:
            return reason
        trolley_delta = across * trolley
        hoist_delta = UP * hoist
        rope_delta = self.rope_inverse.TransformDir(trolley_delta)
        rope_hoist = self.rope_inverse.TransformDir(hoist_delta)
        points = Vt.Vec3fArray([Gf.Vec3f(p + rope_delta + (rope_hoist if lower else Gf.Vec3d(0.)))
                               for p, lower in zip(self.rope_points, self.lower)])
        extent = UsdGeom.PointBased.ComputeExtent(points)
        with Sdf.ChangeBlock():
            for (spec, transform), shift in zip(self.ops, (along * gantry, trolley_delta,
                                                    trolley_delta + hoist_delta, self.box_floor - self.box_base)):
                spec.default = transform.TransformDir(shift)
            self.rope_specs[0].default = points
            self.rope_specs[1].default = extent
            self.departure_spec.default = (self.box_floor - self.box_base).GetLength() > ALIGN_Z
        self.position = target
        return reason

    def state(self):
        return status(self.position, self.origin, self.limits, self.locked)
