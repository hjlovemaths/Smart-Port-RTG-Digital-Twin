"""Surveyed yard handoffs at RTG06 and other guide-aligned CAD cranes."""

from collections import deque
from dataclasses import dataclass
import math
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom, Vt

from waigaoqiao_driving import YARD_RTGS
from waigaoqiao_kit_population import HEIGHT, ROOT as STOCK, WIDTH, inside_bay
from waigaoqiao_rtg_display_positions import GAUGES_M
from waigaoqiao_lock_heads import prepare_lock_heads
from waigaoqiao_rtg06_motion import (
    BOX, INSERTION_DEPTH, LOCK_SECONDS, PIN_CLEARANCE, PIN_EXTENSION, ROOT as RTG06,
    ROPES, SPREADER, TROLLEY, UP, SurveyRTGMotion, origin_height, rig_present, survey_axes,
)


ROW_PREFIX = "1C/046/R"
FITTINGS = "UpperFittings/TopCornerCastings"
AXIS_SPEEDS = (.5, 1.3, .8)
LOAD_CLEARANCE_M = .6
PORT_RECORDS = '/World/PortMapData'
OPERATING_MODEL = Sdf.Path('/SurveyYardOperatingRTGModel')
OPERATING_ASSET_NAME = 'Waigaoqiao_YardRTG_Operating.usdc'
OPERATING_ASSET = (Path(__file__).resolve().parents[2] / 'outputs' / 'waigaoqiao_blender' /
                   OPERATING_ASSET_NAME)
HALF_BOX = 6.096
# Move the parked crane only along its own guides to align with the measured bay.
MAX_STATION_ADJUSTMENT = 3.0
TRUCK_HALF_WIDTH = 1.300


def _visible_geometry(root):
    if not root or not root.IsActive() or not root.IsLoaded() or not root.IsDefined():
        return False
    image = UsdGeom.Imageable(root)
    if not image or image.ComputeVisibility() == UsdGeom.Tokens.invisible:
        return False
    for part in Usd.PrimRange(root, Usd.TraverseInstanceProxies()):
        if not part.IsA(UsdGeom.Gprim):
            continue
        image = UsdGeom.Imageable(part)
        if image.ComputeVisibility() == UsdGeom.Tokens.invisible or image.ComputePurpose() == UsdGeom.Tokens.guide:
            continue
        points = UsdGeom.PointBased(part)
        if not points or points.GetPointsAttr().HasValue():
            return True
    return False


def native_yard_visible(stage):
    return all(_visible_geometry(stage.GetPrimAtPath(path)) for path in (TROLLEY, SPREADER, ROPES))


def _operating_model_visible(model):
    return bool(model and all(_visible_geometry(model.GetChild(part)) for part in ('Trolley', 'Spreader', 'Ropes')))


def _require_visible(visible, equipment):
    if not visible:
        raise ValueError(f'{equipment} 场桥模型不可见或缺少可渲染的运动部件')


@dataclass(frozen=True)
class YardSite:
    id: str
    equipment: str
    dock: Gf.Vec3d
    heading: float
    slots: dict
    rig: Sdf.Path | None
    station: float = 0.
    lift_floor: float = 0.

    def create_actor(self, stage, layer):
        if self.rig is None:
            return SurveyYardHandoff(stage, layer, self.dock)
        return CalibratedYardHandoff(stage, layer, self)


def yard_slots(stage):
    """Return floor centres for the empty ground slots of the reserved 40-foot bay."""
    yard, (along, _, _) = survey_axes(stage)
    slot = UsdGeom.XformCache().GetLocalToWorldTransform(stage.GetPrimAtPath(BOX)).ExtractTranslation()
    rows = yard.GetAttribute("iecs:stackRowCenters").Get()
    return {f"{ROW_PREFIX}{row:02d}": anchor + along * Gf.Dot(slot - anchor, along)
            for row, anchor in enumerate(rows, 1) if row != 3}


def _yard_stock(stage, area, local, cache):
    inst = UsdGeom.PointInstancer.Get(stage, f'{STOCK}/Yards/Yard_{area}')
    if not inst:
        return ()
    transform = cache.GetLocalToWorldTransform(inst.GetPrim()) * local
    names = [path.name for path in inst.GetPrototypesRel().GetTargets()]
    invisible = set(inst.GetInvisibleIdsAttr().Get())
    return tuple((transform.Transform(Gf.Vec3d(p)), HALF_BOX if names[k].startswith('C40_') else 3.029)
                 for p, k, identity in zip(inst.GetPositionsAttr().Get(),
                                           inst.GetProtoIndicesAttr().Get(), inst.GetIdsAttr().Get())
                 if identity not in invisible)


def _guided_site(stage, rig, cache, deck_height):
    device_id = rig.GetAttribute('smartPort:deviceId').Get()
    if (not isinstance(device_id, str) or not device_id.startswith('RTG_') or
            not rig.GetAttribute('smartPort:guideFitted').Get()):
        return None
    model = rig.GetChild('Operating')
    if not (_operating_model_visible(model) if model else _visible_geometry(rig.GetChild('Structure'))):
        return None
    area = rig.GetAttribute('smartPort:siteArea').Get()
    yard = stage.GetPrimAtPath(f'{PORT_RECORDS}/Yard_{area}')
    if not yard:
        return None

    def field(name):
        return yard.GetAttribute(f'iecs:{name}').Get()

    tracks, rows, lane = (field(name) for name in ('wheelTrackCenters', 'stackRowCenters', 'truckLaneCenter'))
    if (not tracks or len(tracks) != 2 or not rows or lane is None or
            abs((tracks[1] - tracks[0]).GetLength() - GAUGES_M[0]) > .002 or
            (field('truckLaneWidthM') or 0.) <= 2 * TRUCK_HALF_WIDTH + .20):
        return None
    matrix = cache.GetLocalToWorldTransform(rig)
    local = matrix.GetInverse()
    lane_x, _, _ = local.Transform(lane)
    road_axle, stack_axle = sorted(local.Transform(p)[0] for p in tracks)
    road_margin = field('fixedGearRoadsideInwardM')
    stack_margin = field('fixedGearStacksideInwardM')
    if lane_x - TRUCK_HALF_WIDTH < road_axle + road_margin + .15:
        return None
    points = field('bayCornersENU')
    numbers = field('bayNumbers')
    centres = field('bayCentersENU')
    axis = Gf.Vec3d(*field('yardAxisEastNorth'), 0.)
    low, high = field('reachableGantryCenterStationRangeM')
    station_origin = (tracks[0] + tracks[1]) / 2
    stock = _yard_stock(stage, area, local, cache)
    candidate_bays = []
    for i, (number, centre) in enumerate(zip(numbers, centres)):
        if number % 2:
            continue
        world = Gf.Vec3d(*centre, rows[0][2])
        along = local.Transform(world)[1]
        if (abs(along) <= MAX_STATION_ADJUSTMENT and
                low <= Gf.Dot(world - station_origin, axis) <= high):
            ring = [tuple(local.Transform(Gf.Vec3d(*point, 0.)))[:2]
                    for point in points[i * 4:i * 4 + 4]]
            candidate_bays.append((abs(along), along, number, ring))
    for _, along, number, ring in sorted(candidate_bays):
        nearby = [(p, half) for p, half in stock if abs(p[1] - along) < HALF_BOX + half + .12]
        slots = {}
        for row, centre in enumerate(rows, 1):
            x, _, z = local.Transform(centre)
            if (x + WIDTH / 2 > stack_axle - stack_margin - .15 or
                    not inside_bay(x, along, 2 * HALF_BOX, ring) or
                    any(abs(p[0] - x) < WIDTH + .12 for p, _ in nearby)):
                continue
            slots[f'{area}/{number:03d}/R{row:02d}'] = matrix.Transform(Gf.Vec3d(x, along, z))
        if not slots:
            continue
        position = matrix.Transform(Gf.Vec3d(lane_x, along, 0.))
        position[2] = lane[2] + deck_height
        direction = matrix.TransformDir(Gf.Vec3d.YAxis())
        lift_floor = max((rows[0][2] + HEIGHT, *(p[2] + matrix.ExtractTranslation()[2] + HEIGHT
                                               for p, _ in nearby)))
        return YardSite(area, device_id, position, math.atan2(direction[1], direction[0]),
                        slots, rig.GetPath(), along, lift_floor)
    return None


def _operating_asset(stage):
    packaged = Path(stage.GetRootLayer().realPath).parent / OPERATING_ASSET_NAME
    return packaged.resolve() if packaged.is_file() else OPERATING_ASSET


def operating_model_in_use(rig):
    model = rig.GetChild('Operating')
    return bool(model and (not model.GetAttribute('smartPort:preparedOperatingModel').Get()
                           or model.GetAttribute('smartPort:operatingModelInUse').Get()))


def mount_yard_operating_model(stage, rig):
    from waisi_crane_detail import attach_running_gear, fit_operating_ropes
    from waisi_rtg_finishes import bind_rtg_finishes
    equipment = rig.GetAttribute('smartPort:deviceId').Get() if rig else None
    _require_visible(_visible_geometry(rig), equipment or '当前')
    model = rig.GetChild('Operating')
    if model:
        if operating_model_in_use(rig):
            raise ValueError('当前场桥操作模型已被占用')
        _require_visible(_operating_model_visible(model), equipment or '当前')
        model.CreateAttribute('smartPort:operatingModelInUse', Sdf.ValueTypeNames.Bool, custom=True).Set(True)
        return UsdGeom.Xform(model)
    asset = _operating_asset(stage)
    if not asset.is_file():
        raise ValueError(f'{equipment or "当前"} 缺少场桥操作模型文件')
    spec = stage.GetEditTarget().GetPrimSpecForScenePath(rig.GetPath())
    previous_instanceable = spec.instanceable if spec and spec.HasInfo('instanceable') else None
    rig.SetInstanceable(False)
    model = UsdGeom.Xform.Define(stage, rig.GetPath().AppendChild('Operating'))
    model.GetPrim().GetReferences().AddReference(asset.as_posix(), OPERATING_MODEL)
    bind_rtg_finishes(model.GetPrim(), asset)
    attach_running_gear(model.GetPrim(), 'RTG')
    fit_operating_ropes(UsdGeom.Mesh(model.GetPrim().GetChild('Ropes')))
    if not _operating_model_visible(model.GetPrim()):
        stage.RemovePrim(model.GetPath())
        if previous_instanceable is None:
            rig.ClearInstanceable()
        else:
            rig.SetInstanceable(previous_instanceable)
        _require_visible(False, equipment or '当前')
    for part in ('Structure', 'Tires'):
        if image := UsdGeom.Imageable(rig.GetChild(part)):
            image.MakeInvisible()
    return model


def survey_yard_sites(stage):
    """Enumerate visible RTGs with deck centers and unoccupied surveyed 40-foot slots."""
    truck = stage.GetPrimAtPath('/World/ParkedYardTrucks/Group1_Bay01')
    record = stage.GetPrimAtPath(f'{PORT_RECORDS}/Equipment/Truck_01')
    if not truck or not record:
        return ()
    local_deck = record.GetAttribute('vehicle:deckCenterLocal').Get()
    anchor = record.GetAttribute('smartPort:siteAnchor').Get()
    if local_deck is None or anchor is None:
        return ()
    cache = UsdGeom.XformCache()
    deck = cache.GetLocalToWorldTransform(truck).Transform(local_deck)
    deck_height = deck[2] - anchor[2]
    sites = []
    if rig_present(stage) and stage.GetPrimAtPath(BOX) and native_yard_visible(stage):
        heading = truck.GetAttribute('vehicle:driverHeadingDeg').Get()
        if heading is not None:
            device_id = stage.GetPrimAtPath(RTG06).GetAttribute('smartPort:deviceId').Get() or 'RTG_06'
            sites.append(YardSite('1C', device_id, deck, math.radians(180. + heading), yard_slots(stage), None))
    fleet = stage.GetPrimAtPath(YARD_RTGS)
    if fleet:
        asset_available = _operating_asset(stage).is_file()
        guides = [site for rig in fleet.GetChildren() if (asset_available or rig.GetChild('Operating'))
                  and (site := _guided_site(stage, rig, cache, deck_height))]
        sites.extend(sorted(guides, key=lambda site: ((site.dock - deck).GetLength(), site.id)))
    return tuple(sites)


def _corner_centres(stage, cargo_path, cache):
    castings = stage.GetPrimAtPath(Sdf.Path(cargo_path).AppendPath(FITTINGS))
    points = castings.GetAttribute("smartPort:openingCenters").Get() if castings else None
    if not points or len(points) != 4:
        raise ValueError("交接箱缺少外高桥 40 尺箱的四角锁孔坐标")
    matrix = cache.GetLocalToWorldTransform(castings)
    return [matrix.Transform(p) for p in points]


class SurveyYardHandoff:
    """Operate the native gantry, trolley, hoist and locks on successive leased boxes."""

    def __init__(self, stage, layer, truck_floor):
        _require_visible(native_yard_visible(stage), 'RTG_06')
        self.stage = stage
        self.truck_floor = Gf.Vec3d(truck_floor)
        self.slots = yard_slots(stage)
        self.motion = SurveyRTGMotion(stage, layer, truck_floor=self.truck_floor, bind_sample=False)
        datum = self.motion.box_base
        self._opening_offsets = tuple(p - datum for p in _corner_centres(stage, BOX, UsdGeom.XformCache()))
        self._box_height = origin_height(stage)
        self._steps = deque()
        self._supports = [self.truck_floor, *self.slots.values()]

    @property
    def busy(self):
        return bool(self._steps)

    @property
    def phase(self):
        return self._steps[0][0] if self._steps else ""

    @property
    def floor(self):
        return Gf.Vec3d(self.motion.box_floor)

    def begin(self, cargo_path, destination_floor, write_floor):
        """Engage a stopped box and move it between the deck and a reserved ground slot."""
        if self.busy:
            raise ValueError("RTG06 已在执行箱区交接")
        _require_visible(native_yard_visible(self.stage), 'RTG_06')
        cargo = self.stage.GetPrimAtPath(cargo_path)
        if not cargo or cargo.GetPath() == Sdf.Path(BOX) or not callable(write_floor):
            raise ValueError("RTG06 需要一只独立的仿真交接箱")
        cache = UsdGeom.XformCache()
        floor = cache.GetLocalToWorldTransform(cargo).ExtractTranslation()
        destination = Gf.Vec3d(destination_floor)
        supports = []
        for position in (floor, destination):
            support = next((p for p in self._supports if (position - p).GetLength() <= PIN_CLEARANCE), None)
            if support is None:
                raise ValueError("请先将集卡或交接箱停到 1C46 实测交接点")
            supports.append(support)
        if (supports[0] == self.truck_floor) == (supports[1] == self.truck_floor):
            raise ValueError("1C46 交接必须在集卡承载面与堆位之间执行")
        openings = _corner_centres(self.stage, cargo_path, cache)
        if any(min((p - (floor + offset)).GetLength() for p in openings) > PIN_CLEARANCE
               for offset in self._opening_offsets):
            raise ValueError("交接箱的尺寸或朝向与 RTG06 四角锁孔不匹配")
        pick, drop = map(self.motion.handoff_position, (floor, supports[1]))
        # The transfer corridor crosses other ground slots. Raise a carried
        # box above the top of any single-tier box before traversing the bay.
        highest_yard_roof = self.motion.floor + self._box_height
        safe_floor = max(floor[2], supports[1][2], highest_yard_roof) + LOAD_CLEARANCE_M
        safe_z = self.motion.handoff_position(Gf.Vec3d(floor[0], floor[1], safe_floor))[2]
        raised_pick, raised_drop = (*pick[:2], safe_z), (*drop[:2], safe_z)
        steps = (
            ("RTG06 吊具起升", (*self.motion.position[:2], safe_z), None),
            ("RTG06 对位取箱", raised_pick, None),
            ("RTG06 下降闭锁", pick, True),
            ("RTG06 提箱离开承载面", raised_pick, None),
            ("RTG06 带箱横移", raised_drop, None),
            ("RTG06 落箱开锁", drop, False),
            ("RTG06 起升退出", raised_drop, None),
        )
        if any(not low - 1e-6 <= value <= high + 1e-6
               for _, target, _ in steps
               for value, (low, high) in zip(target, self.motion.limits)):
            raise ValueError("RTG06 交接超出 1C46 实测行程")
        self.motion.bind_transfer_cargo(floor, write_floor)
        self._steps.extend(steps)

    def advance(self, dt):
        """Advance by simulated seconds and report when the truck or slot is released."""
        if not self.busy:
            return False
        _require_visible(native_yard_visible(self.stage), 'RTG_06')
        if not math.isfinite(dt) or dt < 0:
            raise ValueError("RTG06 仿真步长无效")
        if not dt:
            return False
        self.motion.advance_lock(dt)
        _, target, lock = self._steps[0]
        next_pose = tuple(desired if abs(desired - current) <= speed * dt
                          else current + math.copysign(speed * dt, desired - current)
                          for current, desired, speed in zip(self.motion.position, target, AXIS_SPEEDS))
        blocked = self.motion.move(next_pose)
        if any(abs(a - b) > 1e-7 for a, b in zip(self.motion.position, target)):
            if blocked and any(abs(a - b) > 1e-7 for a, b in zip(self.motion.position, next_pose)):
                raise ValueError(blocked)
            return False
        if lock is not None:
            self.motion.set_lock(lock)
            if self.motion.lock_target is not None:
                return False
        self._steps.popleft()
        return not self.busy


class CalibratedYardHandoff:
    """Use the CAD trolley, hoist ropes and twistlocks at a guide-fit yard."""

    def __init__(self, stage, layer, site):
        self.stage = stage
        self.site = site
        self._steps = deque()
        self._writer = None
        self._locked = False
        self._lock_elapsed = 0.
        self._height = origin_height(stage) + PIN_EXTENSION - INSERTION_DEPTH
        self._floor = None
        with Usd.EditContext(stage, layer):
            rig = stage.GetPrimAtPath(site.rig)
            model = mount_yard_operating_model(stage, rig)
            self._model = model.GetPrim()
            gantry = model.AddTranslateOp()
            gantry.Set(Gf.Vec3d(0., site.station, 0.))
            self._gantry_spec = layer.GetAttributeAtPath(gantry.GetAttr().GetPath())
            self._matrix = UsdGeom.XformCache().GetLocalToWorldTransform(model.GetPrim())
            self._inverse = self._matrix.GetInverse()
            spreader = model.GetPrim().GetChild('Spreader')
            calibration = model.GetPrim().GetChild('LockCalibration')
            cache = UsdGeom.XformCache()
            rotations = prepare_lock_heads(stage, spreader, calibration, cache)
            fitting_pose = cache.GetLocalToWorldTransform(calibration)
            holes = [fitting_pose.Transform(p) for p in calibration.GetAttribute('smartPort:openingCenters').Get()]
            centre = sum(holes, Gf.Vec3d(0.)) / len(holes)
            self._openings = [p - centre + UP * origin_height(stage) for p in holes]
            self._datum = spreader.GetAttribute('smartPort:contactDatum').Get()
            trolley = UsdGeom.Xformable(model.GetPrim().GetChild('Trolley')).AddTranslateOp(
                UsdGeom.XformOp.PrecisionDouble, 'yardIECS')
            hoist = UsdGeom.Xformable(spreader).AddTranslateOp(
                UsdGeom.XformOp.PrecisionDouble, 'yardIECS')
            trolley.Set(Gf.Vec3d(0.))
            hoist.Set(Gf.Vec3d(0.))
            ropes = UsdGeom.Mesh(model.GetPrim().GetChild('Ropes'))
            self._rope_points = ropes.GetPointsAttr().Get()
            ropes.GetPointsAttr().Set(self._rope_points)
            ropes.GetExtentAttr().Set(UsdGeom.PointBased.ComputeExtent(self._rope_points))
            threshold = (min(p[2] for p in self._rope_points) + max(p[2] for p in self._rope_points)) / 2
            # Native Vt array arithmetic moves all endpoints with the trolley
            # and applies vertical hoist travel only to the bottom endpoints.
            self._rope_hoist = Vt.Vec3fArray([Gf.Vec3f(0., 0., float(p[2] < threshold)) for p in self._rope_points])
            self._rope_spec = layer.GetAttributeAtPath(ropes.GetPointsAttr().GetPath())
            self._rope_extent = layer.GetAttributeAtPath(ropes.GetExtentAttr().GetPath())
            self._trolley_spec = layer.GetAttributeAtPath(trolley.GetAttr().GetPath())
            self._spreader_spec = layer.GetAttributeAtPath(hoist.GetAttr().GetPath())
            self._lock_specs = [layer.GetAttributeAtPath(op.GetAttr().GetPath()) for op in rotations]
        self._position = Gf.Vec3d(self._datum)

    def apply_edge_axes(self, gantry, trolley, hoist):
        """Follow a local edge encoder sample within the surveyed parking bay."""
        self._gantry_spec.default = Gf.Vec3d(0., self.site.station + 2. * gantry, 0.)
        self._move(self._datum + Gf.Vec3d(3. * trolley, 0., 1.5 * hoist), math.inf)

    @property
    def busy(self):
        return bool(self._steps)

    @property
    def phase(self):
        return self._steps[0][0] if self._steps else ''

    @property
    def floor(self):
        return self._floor

    def begin(self, cargo_path, destination_floor, write_floor):
        if self.busy:
            raise ValueError(f'{self.site.equipment} 已在执行箱区交接')
        _require_visible(_operating_model_visible(self._model), self.site.equipment)
        cargo = self.stage.GetPrimAtPath(cargo_path)
        if not cargo or not callable(write_floor):
            raise ValueError(f'{self.site.equipment} 缺少箱区交接箱')
        cache = UsdGeom.XformCache()
        floor = cache.GetLocalToWorldTransform(cargo).ExtractTranslation()
        destination = Gf.Vec3d(destination_floor)
        supports = (self.site.dock, *self.site.slots.values())
        if any(all((point - support).GetLength() > PIN_CLEARANCE for support in supports)
               for point in (floor, destination)):
            raise ValueError(f'请将集卡和集装箱对准 {self.site.id} 的交接位')
        if ((floor - self.site.dock).GetLength() <= PIN_CLEARANCE) == (
                (destination - self.site.dock).GetLength() <= PIN_CLEARANCE):
            raise ValueError(f'{self.site.id} 交接必须在集卡承载面和箱位之间执行')
        openings = _corner_centres(self.stage, cargo_path, cache)
        if any(min((p - floor - offset).GetLength() for p in openings) > PIN_CLEARANCE
               for offset in self._openings):
            raise ValueError(f'交接箱四角锁孔与 {self.site.equipment} 吊具未对齐')
        pick = self._inverse.Transform(floor + UP * self._height)
        drop = self._inverse.Transform(destination + UP * self._height)
        safe_floor = max(floor[2], destination[2], self.site.lift_floor) + LOAD_CLEARANCE_M
        raised_z = self._inverse.Transform(Gf.Vec3d(0., 0., safe_floor + self._height))[2]
        raised_pick = Gf.Vec3d(pick[0], pick[1], raised_z)
        raised_drop = Gf.Vec3d(drop[0], drop[1], raised_z)
        self._steps.extend((f'{self.site.equipment} {name}', pose, lock) for name, pose, lock in (
            ('吊具起升', Gf.Vec3d(self._position[0], self._position[1], max(raised_z, self._position[2])), None),
            ('对位取箱', raised_pick, None), ('下降闭锁', pick, True), ('提箱', raised_pick, None),
            ('带箱横移', raised_drop, None), ('落箱开锁', drop, False), ('起升退出', raised_drop, None),
        ))
        self._writer = write_floor
        self._floor = floor

    def _move(self, target, dt):
        # Local X is the trolley travel axis. Local Y is the calibrated bay
        # station and the short CAD alignment offset at that fixed station.
        self._position = Gf.Vec3d(*(desired if abs(desired - current) <= speed * dt
                                   else current + math.copysign(speed * dt, desired - current)
                                   for desired, current, speed in zip(target, self._position, (1.3, .5, .8))))
        shift = self._position - self._datum
        trolley = Gf.Vec3d(shift[0], shift[1], 0.)
        rope = self._rope_points + Gf.Vec3f(trolley) + self._rope_hoist * shift[2]
        with Sdf.ChangeBlock():
            self._trolley_spec.default = trolley
            self._spreader_spec.default = shift
            self._rope_spec.default = rope
            self._rope_extent.default = UsdGeom.PointBased.ComputeExtent(rope)
        if self._locked:
            self._floor = self._matrix.Transform(self._position) - UP * self._height
            self._writer(self._floor)

    def advance(self, dt):
        if not self.busy:
            return False
        _require_visible(_operating_model_visible(self._model), self.site.equipment)
        if not math.isfinite(dt) or dt < 0:
            raise ValueError(f'{self.site.equipment} 仿真步长无效')
        _, target, lock = self._steps[0]
        if self._position != target:
            self._move(target, dt)
            if self._position != target:
                return False
        if lock is not None:
            self._lock_elapsed = min(LOCK_SECONDS, self._lock_elapsed + dt)
            fraction = self._lock_elapsed / LOCK_SECONDS
            with Sdf.ChangeBlock():
                angle = 90. * (fraction if lock else 1. - fraction)
                for spec in self._lock_specs:
                    spec.default = Gf.Vec3f(0., 0., angle)
            if fraction < 1.:
                return False
            self._lock_elapsed = 0.
            self._locked = lock
        self._steps.popleft()
        if self.busy:
            return False
        self._writer = None
        return True
