"""Three-axis motion and contact coordinates for the CAD quay cranes."""

CRANE_ID = "STS_08"
CRANE_ROOT = "/World/ImportedCranes"
CRANE_PATH = CRANE_ROOT + "/" + CRANE_ID
CRANES = tuple(f"STS_{number:02d}" for number in range(1, 17))
SPEEDS_M_PER_S = {"gantry": 1.2, "trolley": 2.0, "hoist": 1.0}
SIM_AXIS_SPEED_FACTOR = 2.0
GUIDE_UP_DEG = 90.0
GUIDE_TRAVEL_S = 0.65
SLIDE_SPEED_MM_S = 1200.


def cad_crane(stage, crane):
    """Return the in-service CAD crane when this stage includes one."""
    from pxr import UsdGeom

    prim = stage.GetPrimAtPath(CRANE_ROOT + "/" + crane)
    return (prim if prim and prim.GetChild("HongKongSpreader")
            and UsdGeom.Imageable(prim).ComputeVisibility() != UsdGeom.Tokens.invisible else None)


def positions(prim):
    return {axis: attr.Get() if (attr := prim.GetAttribute(f"sts:{axis}Position")) and attr.HasValue()
            else (prim.GetAttribute("sts:hoistHome").Get() if axis == "hoist" else 0.0)
            for axis in SPEEDS_M_PER_S}


def limits(prim):
    return {axis: tuple(prim.GetAttribute(f"sts:{axis}{end}").Get() for end in ("Min", "Max"))
            for axis in SPEEDS_M_PER_S}


def port_limits(prim):
    result = limits(prim)
    result["hoist"] = (-1.2, result["hoist"][1])
    return result


def contact(stage, path, state):
    from pxr import Gf, UsdGeom

    spreader = stage.GetPrimAtPath(path + "/HongKongSpreader")
    origin = UsdGeom.XformCache().GetLocalToWorldTransform(spreader).ExtractTranslation()
    return Gf.Vec3d(origin[0], origin[1], state["hoist"])


def travel_directions(matrix):
    """Positive gantry and trolley directions follow the installed CAD axes."""
    from pxr import Gf

    return (matrix.TransformDir(Gf.Vec3d(0, 0, -1)).GetNormalized(),
            matrix.TransformDir(Gf.Vec3d(-1, 0, 0)).GetNormalized())


def pose(stage, prim, point, state=None):
    from pxr import Gf, UsdGeom

    state = positions(prim) if state is None else state
    delta = point - contact(stage, str(prim.GetPath()), state)
    gantry, trolley = travel_directions(UsdGeom.XformCache().GetLocalToWorldTransform(prim))
    axes = dict(gantry=state["gantry"] + Gf.Dot(delta,gantry),
                trolley=state["trolley"] + Gf.Dot(delta,trolley), hoist=point[2])
    for axis, (low, high) in port_limits(prim).items():
        if not low <= axes[axis] <= high:
            raise ValueError(f"{prim.GetName()} {axis} target {axes[axis]:.3f} outside {low}..{high}")
    return axes


class Controller:
    def __init__(self, stage, crane=CRANE_ID, *, port=False):
        from pxr import Gf, Sdf, UsdGeom, Vt
        from usd_motion_properties import attribute_spec

        self.stage = stage
        self.path = CRANE_ROOT + "/" + crane
        self.root = stage.GetPrimAtPath(self.path)
        if not self.root:
            raise ValueError(f"当前场景未加载 {crane}。")
        trolley = [stage.GetPrimAtPath(path) for path in self.root.GetRelationship("sts:trolleyParts").GetTargets()]
        if not trolley or any(not part or not part.IsA(UsdGeom.Xformable) for part in trolley):
            raise ValueError(f"{crane} 的 CAD 小车组件未完整加载。")
        spreader = stage.GetPrimAtPath(self.path + "/HongKongSpreader/spreader")
        cables = stage.GetPrimAtPath(self.path + "/HongKongSpreader/SuspensionCables")
        if not spreader or not cables:
            raise ValueError(f"{crane} 吊具或悬挂缆绳未加载，请重新打开场景。")
        self.hoist_home = self.root.GetAttribute("sts:hoistHome").Get()
        cable_attr = UsdGeom.BasisCurves(cables).GetPointsAttr()
        self.cable_points = list(cable_attr.Get())
        self.limits = port_limits(self.root) if port else limits(self.root)
        self.spreader_size_ft = 20
        self.state = positions(self.root)
        self.targets = dict(self.state)
        self.guide_angle = self.guide_target = 0.0
        self.spreader = None
        self.size_travel = 0.
        self.hoist_datum = 0.
        self.closed = False
        self.stopped = False
        self.parts = {}
        self.readbacks = {}
        self.layer = Sdf.Layer.CreateAnonymous(crane.lower() + "_motion.usda")
        try:
            cache = UsdGeom.XformCache()
            self.spreader_prim = spreader
            scale_attr = spreader.GetAttribute("xformOp:scale:demoCargo")
            self.demo_scale = Gf.Vec3d(scale_attr.Get()) if scale_attr and scale_attr.HasValue() else Gf.Vec3d(1.)
            self.spreader_scale = self.demo_scale
            gantry_direction, trolley_direction = travel_directions(cache.GetLocalToWorldTransform(self.root))
            self.cable_direction = cache.GetLocalToWorldTransform(cables).GetInverse().TransformDir(Gf.Vec3d(0, 0, 1))
            self.cable_spec = attribute_spec(self.layer, cable_attr.GetPath(), cable_attr.GetTypeName())
            for axis, parts, direction in (
                ("gantry", [self.root], gantry_direction),
                ("trolley", trolley, trolley_direction),
                ("hoist", [spreader], Gf.Vec3d(0, 0, 1)),
            ):
                self.parts[axis] = []
                self.readbacks[axis] = attribute_spec(self.layer, self.root.GetPath().AppendProperty(f"sts:{axis}Position"),
                                                     Sdf.ValueTypeNames.Double, custom=True)
                for prim in parts:
                    transform = UsdGeom.Xformable(prim)
                    base = transform.GetLocalTransformation()
                    local_direction = cache.GetLocalToWorldTransform(prim.GetParent()).GetInverse().TransformDir(direction)
                    path = prim.GetPath()
                    name = "xformOp:transform:sts08Motion"
                    op = attribute_spec(self.layer, path.AppendProperty(name), Sdf.ValueTypeNames.Matrix4d)
                    op.default = base
                    order = ["!resetXformStack!", name] if transform.GetResetXformStack() else [name]
                    attribute_spec(self.layer, path.AppendProperty("xformOpOrder"), Sdf.ValueTypeNames.TokenArray,
                                   Sdf.VariabilityUniform).default = Vt.TokenArray(order)
                    self.parts[axis].append((op, base, local_direction))
            stage.GetSessionLayer().subLayerPaths.insert(0, self.layer.identifier)
        except Exception:
            self.close()
            raise

    def command(self, **values):
        crane = self.root.GetName()
        if not values:
            raise ValueError(f"请指定 {crane} 的大车、小车或吊具目标。")
        for axis, value in values.items():
            if axis not in self.limits:
                raise ValueError(f"{crane} 支持大车、小车和吊具轴。")
            low, high = self.limits[axis]
            if type(value) not in (float, int) or not low <= value <= high:
                raise ValueError(f"{crane} {axis} 目标须在 {low:g} 到 {high:g} m 之间。")
        self.targets.update(values)
        self.stopped = False

    def _prepare_spreader(self):
        from pxr import Gf, UsdGeom
        from .imported_sts_spreader import ROOF_Y, Spreader

        if self.spreader is None:
            self.spreader = Spreader(self.stage, self.spreader_prim, self.layer)
            transform = UsdGeom.XformCache().GetLocalToWorldTransform(self.spreader_prim)
            self.hoist_datum = transform.Transform(Gf.Vec3d(0, ROOF_Y, 0))[2] - self.state["hoist"]
            self._apply_spreader_pose()

    def set_spreader_size(self, size_ft, *, smooth=False):
        if type(size_ft) is not int or size_ft not in (20, 40):
            raise ValueError("岸桥吊具支持 20 尺或 40 尺。")
        if self.guide_angle or self.guide_target:
            if size_ft == self.spreader_size_ft:
                return
            raise ValueError("请先开锁，再切换岸桥吊具尺型。")
        self._prepare_spreader()
        self.spreader_size_ft = size_ft
        self.spreader_scale, self.size_travel = self.spreader.dimensions(size_ft)
        self.spreader.target = self.size_travel
        self.stopped = False
        if not smooth:
            self.spreader.travel = self.spreader.target
        self._apply_spreader_pose()
        self.spreader.apply(self.guide_angle, self.spreader_size_ft)

    def configure_cargo_geometry(self, length, width):
        """Match the old compact demo inventory with the same 20/40 ft mechanisms."""
        from math import isfinite

        if not (isfinite(length) and length > 0 and isfinite(width) and width > 0):
            raise ValueError("箱体长度和宽度必须为正。")
        if self.guide_angle or self.guide_target:
            raise ValueError("请先开锁，再调整岸桥吊具尺寸。")
        self._prepare_spreader()
        self.spreader_scale, self.size_travel = self.spreader.dimensions(self.spreader_size_ft, width, length)
        self.spreader.target = self.size_travel
        self.spreader.travel = self.spreader.target
        self._apply_spreader_pose()
        self.spreader.apply(self.guide_angle, self.spreader_size_ft)

    def _apply_spreader_pose(self):
        from pxr import Gf, Vt

        drift = self.state["hoist"] - self.hoist_home - self.hoist_datum
        ratio = Gf.Vec3d(*(self.spreader_scale[i] / self.demo_scale[i] for i in range(3)))
        scale = Gf.Matrix4d(1).SetScale(ratio)
        op, base, direction = self.parts["hoist"][0]
        op.default = scale * base * Gf.Matrix4d(1).SetTranslate(direction * drift)
        cable_delta = self.cable_direction * drift
        self.cable_spec.default = Vt.Vec3fArray([
            Gf.Vec3f(Gf.CompMult(Gf.Vec3d(point), ratio) + cable_delta) if i % 2 == 0 else point
            for i, point in enumerate(self.cable_points)
        ])

    @property
    def spreader_moving(self):
        return self.spreader is not None and self.spreader.moving

    @property
    def spreader_ready(self):
        return self.spreader is None or abs(self.spreader.travel - self.size_travel) < 1e-6

    @property
    def guides_moving(self):
        return self.guide_angle != self.guide_target

    def set_spreader_lock(self, locked):
        if locked and not self.spreader_ready:
            raise ValueError("请等待岸桥吊具伸缩到位。")
        self._prepare_spreader()
        self.guide_target = GUIDE_UP_DEG if locked else 0.0
        self.stopped = False

    def _tick_spreader(self, dt):
        step = GUIDE_UP_DEG * dt / GUIDE_TRAVEL_S
        delta = self.guide_target - self.guide_angle
        self.guide_angle = self.guide_target if abs(delta) <= step else self.guide_angle + (step if delta > 0 else -step)
        step = SLIDE_SPEED_MM_S * dt
        slide = self.spreader.target - self.spreader.travel
        self.spreader.travel += max(-step, min(step, slide))
        self.spreader.apply(self.guide_angle, self.spreader_size_ft)

    def cargo_lock_points(self):
        """World-space centres of the four fitted locks at box-roof level."""
        self._prepare_spreader()
        return self.spreader.roof_points()

    def cargo_contact(self):
        return contact(self.stage, self.path, self.state)

    def cargo_pose(self, point):
        return pose(self.stage, self.root, point, self.state)

    def tick(self, dt, *, axis_sample=None):
        from pxr import Gf, Sdf

        spreader_motion = self.guides_moving or self.spreader_moving
        if self.closed or self.stopped or dt <= 0 or (self.state == self.targets and not spreader_motion):
            return
        with Sdf.ChangeBlock():
            if spreader_motion:
                self._tick_spreader(dt)
            for axis, speed in SPEEDS_M_PER_S.items():
                current, target = self.state[axis], self.targets[axis]
                if current == target:
                    continue
                if axis_sample and axis == axis_sample[0]:
                    value = axis_sample[1]
                else:
                    step = speed * dt
                    value = min(current + step, target) if target > current else max(current - step, target)
                self.state[axis] = value
                if axis == "hoist":
                    self._apply_spreader_pose()
                else:
                    for op, base, direction in self.parts[axis]:
                        op.default = base * Gf.Matrix4d(1).SetTranslate(direction * value)
                self.readbacks[axis].default = value

    def hold(self, *, latch=True):
        self.targets = dict(self.state)
        self.guide_target = self.guide_angle
        if self.spreader is not None:
            self.spreader.target = self.spreader.travel
        self.stopped = self.stopped or latch

    stop = hold

    def resume(self):
        self.stopped = False

    def close(self):
        self.hold()
        paths = self.stage.GetSessionLayer().subLayerPaths
        if self.layer.identifier in paths:
            paths.remove(self.layer.identifier)
        self.closed = True
