"""Three-axis motion and contact coordinates for the CAD quay cranes."""

CRANE_ID = "STS_08"
CRANE_ROOT = "/World/ImportedCranes"
CRANE_PATH = CRANE_ROOT + "/" + CRANE_ID
CRANES = tuple(f"STS_{number:02d}" for number in (*range(8, 12), *range(13, 17)))
SPEEDS_M_PER_S = {"gantry": 1.2, "trolley": 2.0, "hoist": 1.0}
GUIDE_UP_DEG = 90.0
GUIDE_TRAVEL_S = 0.65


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


def pose(stage, prim, point, state=None):
    state = positions(prim) if state is None else state
    delta = point - contact(stage, str(prim.GetPath()), state)
    axes = dict(gantry=state["gantry"] + delta[1], trolley=state["trolley"] - delta[0], hoist=point[2])
    for axis, (low, high) in port_limits(prim).items():
        if not low <= axes[axis] <= high:
            raise ValueError(f"{prim.GetName()} {axis} target {axes[axis]:.3f} outside {low}..{high}")
    return axes


class Controller:
    def __init__(self, stage, crane=CRANE_ID, *, port=False):
        from pxr import Gf, Sdf, Usd, UsdGeom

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
        self.cable_points = list(UsdGeom.BasisCurves(cables).GetPointsAttr().Get())
        self.cable_attr = UsdGeom.BasisCurves(cables).GetPointsAttr()
        self.limits = port_limits(self.root) if port else limits(self.root)
        self.spreader_size_ft = 20
        self.state = positions(self.root)
        self.targets = dict(self.state)
        self.guide_angle = self.guide_target = 0.0
        self.guides = []
        self.closed = False
        self.stopped = False
        self.parts = {}
        self.readbacks = {}
        self.layer = Sdf.Layer.CreateAnonymous(crane.lower() + "_motion.usda")
        stage.GetSessionLayer().subLayerPaths.insert(0, self.layer.identifier)
        try:
            cache = UsdGeom.XformCache()
            with Usd.EditContext(stage, self.layer):
                for axis, parts, direction in (
                    ("gantry", [self.root], Gf.Vec3d(0, 1, 0)),
                    ("trolley", trolley, Gf.Vec3d(-1, 0, 0)),
                    ("hoist", [spreader], Gf.Vec3d(0, 0, 1)),
                ):
                    self.parts[axis] = []
                    self.readbacks[axis] = self.root.CreateAttribute(
                        f"sts:{axis}Position", Sdf.ValueTypeNames.Double, custom=True,
                    )
                    for prim in parts:
                        transform = UsdGeom.Xformable(prim)
                        base = transform.GetLocalTransformation()
                        local_direction = cache.GetLocalToWorldTransform(prim.GetParent()).GetInverse().TransformDir(direction)
                        op = transform.AddTransformOp(opSuffix="sts08Motion")
                        op.Set(base)
                        transform.SetXformOpOrder([op], resetXformStack=transform.GetResetXformStack())
                        self.parts[axis].append((op, base, local_direction))
                self.cable_direction = cache.GetLocalToWorldTransform(cables).GetInverse().TransformDir(Gf.Vec3d(0, 0, 1))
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

    def set_spreader_size(self, size_ft):
        if size_ft != self.spreader_size_ft:
            raise ValueError(f"{self.root.GetName()} 当前吊具匹配 20 尺场景箱。")

    @property
    def guides_moving(self):
        return self.guide_angle != self.guide_target

    def set_spreader_lock(self, locked):
        from pxr import Gf, Usd, UsdGeom

        if not self.guides:
            spreader = self.stage.GetPrimAtPath(self.path + "/HongKongSpreader/spreader")
            parts = [prim for prim in Usd.PrimRange(spreader) if prim.GetDisplayName().startswith("吊具板06")]
            if len(parts) != 4:
                raise ValueError(f"{self.root.GetName()} 未找到完整的四块 CAD 角导板。")
            with Usd.EditContext(self.stage, self.layer):
                for part in parts:
                    transform = UsdGeom.Xformable(part)
                    end = 1 if transform.GetLocalTransformation().ExtractTranslation()[2] > 0 else -1
                    # The four 60 mm bores run along X in the Y-up CAD assembly.
                    pivot = Gf.Vec3d(0., 613., end * 2898.)
                    original = transform.GetOrderedXformOps()
                    op = transform.AddTransformOp(opSuffix="stsGuideFlap")
                    op.Set(Gf.Matrix4d(1))
                    transform.SetXformOpOrder([op, *original], resetXformStack=transform.GetResetXformStack())
                    self.guides.append((op, pivot, -end))
        self.guide_target = GUIDE_UP_DEG if locked else 0.0
        self.stopped = False

    def _tick_guides(self, dt):
        from pxr import Gf

        step = GUIDE_UP_DEG * dt / GUIDE_TRAVEL_S
        delta = self.guide_target - self.guide_angle
        angle = self.guide_target if abs(delta) <= step else self.guide_angle + (step if delta > 0 else -step)
        for op, pivot, direction in self.guides:
            rotation = Gf.Rotation(Gf.Vec3d(1, 0, 0), direction * angle)
            op.Set(Gf.Matrix4d(1).SetTranslate(-pivot)
                   * Gf.Matrix4d(1).SetRotate(rotation)
                   * Gf.Matrix4d(1).SetTranslate(pivot))
        self.guide_angle = angle

    def cargo_contact(self):
        return contact(self.stage, self.path, self.state)

    def cargo_pose(self, point):
        return pose(self.stage, self.root, point, self.state)

    def tick(self, dt):
        from pxr import Gf, Usd

        if self.closed or self.stopped or dt <= 0 or (self.state == self.targets and not self.guides_moving):
            return
        with Usd.EditContext(self.stage, self.layer):
            if self.guides_moving:
                self._tick_guides(dt)
            for axis, speed in SPEEDS_M_PER_S.items():
                current, target = self.state[axis], self.targets[axis]
                if current == target:
                    continue
                step = speed * dt
                value = min(current + step, target) if target > current else max(current - step, target)
                for op, base, direction in self.parts[axis]:
                    displacement = value - self.hoist_home if axis == "hoist" else value
                    op.Set(base * Gf.Matrix4d(1).SetTranslate(direction * displacement))
                if axis == "hoist":
                    delta = self.cable_direction * (value - self.hoist_home)
                    self.cable_attr.Set([Gf.Vec3f(Gf.Vec3d(point) + delta) if i % 2 == 0 else point
                                         for i, point in enumerate(self.cable_points)])
                self.readbacks[axis].Set(value)
                self.state[axis] = value

    def hold(self):
        self.targets = dict(self.state)
        self.guide_target = self.guide_angle
        self.stopped = True

    stop = hold

    def close(self):
        self.hold()
        paths = self.stage.GetSessionLayer().subLayerPaths
        if self.layer.identifier in paths:
            paths.remove(self.layer.identifier)
        self.closed = True
