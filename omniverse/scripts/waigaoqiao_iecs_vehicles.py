"""Session-only truck and STS actors for the surveyed IECS batch."""

import builtins
import math
import re

from pxr import Gf, Sdf, Tf, Usd, UsdGeom
from smartport.agent_panel import imported_sts

from build_parked_yard_trucks import MODEL as TRUCK_MODEL, add_roof_digits
from build_waigaoqiao_ground import east_north, quay_coordinates
from build_waigaoqiao_parking import PARKING_PATH
from port_container_markings import number_box, ship_path, update_stock
from rtg_driver_cargo import world
from ship_transfer_plan import solve
from sts_control import STSController
from usd_motion_properties import attribute_spec
from waigaoqiao_iecs_routes import PARKING_DECK_OFFSET, QUAY_MARKINGS
from waigaoqiao_kit_population import HEIGHT
from waigaoqiao_rtg06_motion import BOX, survey_axes
from waigaoqiao_sts_operations import BERTH_LOCALS, CARGO_ROOT, CRANE_PATH, SHIP_TRANSFER_Z


ROOT = "/World/WaigaoqiaoIECS"
TRUCK = "/World/ParkedYardTrucks/Group1_Bay01"
TRUCK_RECORD = "/World/PortMapData/Equipment/Truck_01"
AIV_MODEL = "/ParkingVehicleAssets/AGV"
PARKING_MODEL = "/ParkingVehicleAssets/Truck"
HOIST = CRANE_PATH + "/Gantry/Trolley/Hoist"
FITTINGS = "/UpperFittings/TopCornerCastings"
CONTACT_TOLERANCE = .035
SURVEY_CRANES = imported_sts.CRANES


def _translate(point):
    return Gf.Matrix4d(1).SetTranslate(Gf.Vec3d(point))


def _rotate(yaw):
    return Gf.Matrix4d(1).SetRotate(Gf.Rotation(Gf.Vec3d.ZAxis(), math.degrees(yaw)))


def _prim(stage, value):
    return stage.GetPrimAtPath(value) if isinstance(value, (str, Sdf.Path)) else value


def _world_pose_spec(stage, layer, prim):
    path = prim.GetPath().AppendProperty("xformOp:transform:iecsBatch")
    spec = layer.GetAttributeAtPath(path)
    if spec is not None:
        return spec
    with Usd.EditContext(stage, layer):
        attr = prim.GetAttribute("xformOp:transform:iecsBatch")
        if not attr:
            xf = UsdGeom.Xformable(prim)
            op = xf.AddTransformOp(UsdGeom.XformOp.PrecisionDouble, "iecsBatch")
            xf.SetXformOpOrder([op], resetXformStack=True)
            attr = op.GetAttr()
        return attribute_spec(layer, attr.GetPath(), attr.GetTypeName())


def _set_world(stage, layer, prim, pose):
    _world_pose_spec(stage, layer, prim).default = pose


def _hide(stage, path):
    prim = stage.GetPrimAtPath(path)
    if prim:
        UsdGeom.Imageable(prim).CreateVisibilityAttr().Set(UsdGeom.Tokens.invisible)
        slot = prim.GetAttribute('ship:location').Get()
        if slot and slot.isdigit():
            update_stock(stage, ship_path(prim), {int(slot): ''})


def world_floor(prim):
    """The cargo root is the surveyed center of its bottom face."""
    return world(prim).ExtractTranslation()


def place_floor(stage, layer, cargo_prim, floor_xyz, heading_rad=None):
    """Move a batch box, optionally aligning its long axis with vehicle yaw."""
    cargo = _prim(stage, cargo_prim)
    if heading_rad is None:
        pose = world(cargo)
    else:
        # The reference mesh already has the surveyed 1C rotation baked into it.
        axis = survey_axes(stage)[1][0]
        pose = _rotate(heading_rad - math.atan2(axis[1], axis[0]))
    pose.SetTranslateOnly(Gf.Vec3d(floor_xyz))
    _set_world(stage, layer, cargo, pose)


def quay_heading(stage):
    """Westbound truck heading on the surveyed quay."""
    axis = world(stage.GetPrimAtPath(CARGO_ROOT)).TransformDir(Gf.Vec3d.YAxis())
    return math.atan2(-axis[1], -axis[0])


def quay_deck(stage):
    """Position the trailer deck under STS_01 at the calibrated quay elevation."""
    frame = world(stage.GetPrimAtPath(CARGO_ROOT))
    return _quay_deck_at(stage, frame, 71.05)


def _quay_deck_at(stage, frame, along):
    floor = frame.Transform(Gf.Vec3d(30, along, 0))
    markings = stage.GetPrimAtPath(QUAY_MARKINGS)
    centers = markings.GetAttribute("smartPort:laneCenters").Get() if markings else None
    if centers:
        handoff = markings.GetAttribute("smartPort:handoffAcross")
        across = handoff.Get() if handoff and handoff.HasValue() else centers[0]
        station, _ = quay_coordinates(floor[:2])
        floor = Gf.Vec3d(*east_north((station, across)), floor[2])
    local = stage.GetPrimAtPath(TRUCK_RECORD).GetAttribute("vehicle:deckCenterLocal").Get()
    floor[2] = world(stage.GetPrimAtPath(TRUCK)).Transform(local)[2]
    return floor


def quay_slots(stage):
    """Five ISO 40-ft floor centers on the outboard hatch 17–19 covers."""
    frame = world(stage.GetPrimAtPath(CARGO_ROOT))
    return tuple(frame.Transform(Gf.Vec3d(*point)) for point in BERTH_LOCALS)


class SurveyFleet:
    """Move copies of the surveyed truck by exact trailer floor center and yaw."""

    def __init__(self, stage, layer, *, root=ROOT, hide_original=True):
        self.stage, self.layer = stage, layer
        self.root = root
        truck = stage.GetPrimAtPath(TRUCK)
        record = stage.GetPrimAtPath(TRUCK_RECORD)
        self.deck_local = record.GetAttribute("vehicle:deckCenterLocal").Get() if record else None
        if not truck or self.deck_local is None:
            raise ValueError("缺少外高桥集卡模型或承载面标定")
        self.original_pose = world(truck)
        self.yard_deck = self.original_pose.Transform(self.deck_local)
        self.yard_heading = math.radians(truck.GetAttribute("vehicle:driverHeadingDeg").Get() + 180)
        self.deck_height = self.yard_deck[2] - record.GetAttribute("smartPort:siteAnchor").Get()[2]
        self.vehicles = {}
        self.managed_body = None
        # Waisi overrides the parking prototype with a detailed tractor.
        # Keep the surveyed deck frame for motion, cargo, and route clearance.
        self.parking_frame = None
        self.aiv_frame = None
        self.aiv_deck_height = self.deck_height
        if stage.GetPrimAtPath(AIV_MODEL):
            from port_registered_parking import aiv_frame
            self.aiv_frame = aiv_frame(stage)
            # Fitted AIVs carry the box on the raised twistlock pads. Legacy
            # surveys only have a flat top panel in the original Y-up CAD.
            pads = stage.GetPrimAtPath(AIV_MODEL).GetAttribute('vehicle:deckHeightM').Get()
            self.aiv_deck_height = pads or self.aiv_frame.Transform(Gf.Vec3d(0., 243.2, 0.))[2]
        self.beacon_mount = None
        parked = stage.GetPrimAtPath(PARKING_PATH + "/TruckFleet/T001/Body")
        if parked and stage.GetPrimAtPath(PARKING_MODEL):
            deck = self._pose(Gf.Vec3d(0., PARKING_DECK_OFFSET, self.deck_height), -math.pi / 2)
            frame = UsdGeom.Xformable(parked).GetLocalTransformation()
            pads = stage.GetPrimAtPath(PARKING_MODEL).GetAttribute('vehicle:deckHeightM').Get()
            if pads:
                frame *= Gf.Matrix4d().SetScale(Gf.Vec3d(1., 1., self.deck_height / pads))
            self.parking_frame = frame * deck.GetInverse()
            if roof := UsdGeom.Mesh.Get(stage, PARKING_MODEL + "/Components/Roof"):
                low, high = roof.GetExtentAttr().Get()
                center = (low + high) * .5
                center[2] = high[2]
                self.beacon_mount = self.parking_frame.Transform(Gf.Vec3d(center))
        self._batch_stage = None
        if hide_original:
            with Usd.EditContext(stage, layer):
                _hide(stage, TRUCK)
                _hide(stage, "/World/ParkedTruckNumbers/Truck01")

    def begin_batch(self):
        """Build initial vehicles privately; publish them after the last mount."""
        if self._batch_stage is not None or self.vehicles:
            raise ValueError("集卡批量构建必须在首辆车创建前开始")
        self._live_stage, self._live_layer = self.stage, self.layer
        self._batch_stage = Usd.Stage.CreateInMemory('iecs_trucks_build.usda')
        # The public layer contains only vehicle opinions. This private source
        # placeholder keeps internal truck references valid until it is mounted
        # over the real stage, without publishing an opinion on the parked car.
        UsdGeom.Xform.Define(self._batch_stage, TRUCK)
        if self.parking_frame is not None:
            UsdGeom.Xform.Define(self._batch_stage, PARKING_MODEL)
        if self.aiv_frame is not None:
            UsdGeom.Xform.Define(self._batch_stage, AIV_MODEL)
        self.layer = Sdf.Layer.CreateAnonymous('iecs_trucks.usda')
        self._batch_stage.GetRootLayer().subLayerPaths.insert(0, self.layer.identifier)
        self.stage = self._batch_stage
        return self.stage, self.layer

    def publish_batch(self):
        """Attach the complete layer once and rebind public vehicle handles."""
        if self._batch_stage is None:
            raise ValueError("集卡批量构建尚未开始")
        stage, parent, layer = self._live_stage, self._live_layer, self.layer
        parent.subLayerPaths.insert(0, layer.identifier)
        self.stage = stage
        for truck in self.vehicles.values():
            truck['prim'] = stage.GetPrimAtPath(truck['prim'].GetPath())
        self._batch_stage = None
        return stage, layer

    def spawn(self, vehicle_id, deck_floor_xyz, heading_rad, *, instance_body=False, registry_profile=None):
        if vehicle_id in self.vehicles:
            raise ValueError(f"集卡编号重复：{vehicle_id}")
        name = Tf.MakeValidIdentifier(vehicle_id)
        path = self.root + "/Trucks/" + name
        if (existing := self.stage.GetPrimAtPath(path)) and existing.IsDefined():
            raise ValueError(f"集卡场景编号重复：{vehicle_id}")
        if self._batch_stage is not None:
            existing = self._live_stage.GetPrimAtPath(path)
            if existing and existing.IsDefined():
                raise ValueError(f"集卡场景编号重复：{vehicle_id}")
        deck_height = self.deck_height
        with Usd.EditContext(self.stage, self.layer):
            prim = UsdGeom.Xform.Define(self.stage, path).GetPrim()
            scene_id = registry_profile["scene_id"] if registry_profile else vehicle_id
            if instance_body:
                body = UsdGeom.Xform.Define(self.stage, path + "/Body")
                body.SetXformOpOrder([])
                if registry_profile and registry_profile['vehicle_type'] == 'aiv' and self.aiv_frame is not None:
                    deck_height = self.aiv_deck_height
                    deck = self._pose(Gf.Vec3d(0., 0., deck_height), -math.pi / 2)
                    body.GetPrim().GetReferences().AddInternalReference(AIV_MODEL)
                    frame = self.aiv_frame * deck.GetInverse()
                    body.AddTransformOp(opSuffix='aivFrame').Set(frame)
                    # The two recessed end shelves are at Y=241.84 in the
                    # Y-up CAD, well below the raised cargo supports.
                    for attr, x in (('beaconMountLocal', 904.), ('rearBeaconMountLocal', -904.)):
                        mount = frame.Transform(Gf.Vec3d(x, 241.84, 0.))
                        prim.CreateAttribute('vehicle:' + attr, Sdf.ValueTypeNames.Double3).Set(mount)
                elif self.parking_frame is not None:
                    # Reference the same clean prototype as the parked trucks.
                    # Numbers, cargo, and status lights remain per vehicle.
                    body.GetPrim().GetReferences().AddInternalReference(PARKING_MODEL)
                    body.AddTransformOp(opSuffix="parkingFrame").Set(self.parking_frame)
                    if self.beacon_mount is not None:
                        prim.CreateAttribute("vehicle:beaconMountLocal", Sdf.ValueTypeNames.Double3,
                                             custom=True).Set(self.beacon_mount)
                elif registry_profile:
                    # Reference the clean asset, not Truck_01 with its session
                    # decals. The manager authors the only roof label.
                    if self.managed_body is None:
                        template = UsdGeom.Xform.Define(self.stage, self.root + "/ManagedTruckBody")
                        template.GetPrim().GetReferences().AddReference(TRUCK_MODEL.as_posix(), "/root")
                        template.CreateVisibilityAttr(UsdGeom.Tokens.invisible)
                        self.managed_body = template.GetPath()
                        self.stage.OverridePrim(self.managed_body.AppendChild("env_light")).SetActive(False)
                    body.GetPrim().GetReferences().AddInternalReference(self.managed_body)
                else:
                    body.GetPrim().GetReferences().AddInternalReference(TRUCK)
                body.CreateVisibilityAttr().Set(UsdGeom.Tokens.inherited)
                body.GetPrim().SetInstanceable(True)
                prim.CreateAttribute("smartPort:deviceId", Sdf.ValueTypeNames.String, custom=True).Set(scene_id)
            else:
                prim.GetReferences().AddInternalReference(TRUCK)
                prim.SetInstanceable(False)
            if registry_profile:
                prim.CreateAttribute("vehicle:type", Sdf.ValueTypeNames.String, custom=True).Set(registry_profile["vehicle_type"])
            else:
                prim.SetDisplayName(vehicle_id)
            UsdGeom.Imageable(prim).CreateVisibilityAttr().Set(UsdGeom.Tokens.inherited)
            number = re.search(r"\d+$", vehicle_id)
            if number and not registry_profile:
                if instance_body and self.parking_frame is not None:
                    from port_equipment_labels import _panel, tractor_panels

                    roof, plate = tractor_panels(self.parking_frame, self.beacon_mount is not None)
                    external = vehicle_id.startswith('EXT')
                    _panel(self.stage, path + "/IECSTruckNumber", vehicle_id,
                           'plate' if external else 'roof', plate if external else roof)
                else:
                    add_roof_digits(self.stage, path + "/IECSTruckNumber", number.group())
            map_record = UsdGeom.Xform.Define(self.stage, "/World/PortMapData/Equipment/" + name).GetPrim()
            map_record.CreateAttribute("smartPort:deviceId", Sdf.ValueTypeNames.String, custom=True).Set(scene_id)
            map_record.CreateRelationship("smartPort:geometry", custom=True).SetTargets([prim.GetPath()])
        self.vehicles[vehicle_id] = {"prim": prim, "cargo": None, "deck_height": deck_height,
                                     "pose_spec": _world_pose_spec(self.stage, self.layer, prim)}
        self.move(vehicle_id, deck_floor_xyz, heading_rad)
        return prim

    def _pose(self, floor, heading_rad):
        return (self.original_pose * _translate(-self.yard_deck)
                * _rotate(heading_rad - self.yard_heading) * _translate(floor))

    def move(self, vehicle_id, deck_floor_xyz, heading_rad):
        truck = self.vehicles[vehicle_id]
        floor = Gf.Vec3d(deck_floor_xyz)
        if truck.get("floor") == floor and truck.get("heading") == heading_rad:
            return
        pose = self._pose(floor, heading_rad)
        with Sdf.ChangeBlock():
            truck["pose_spec"].default = pose
            if truck["cargo"]:
                _, relative, cargo_spec = truck["cargo"]
                cargo_spec.default = relative * pose
        truck.update(floor=floor, heading=heading_rad, pose=pose)

    def path(self, vehicle_id):
        return str(self.vehicles[vehicle_id]["prim"].GetPath())

    def deck(self, vehicle_id):
        return Gf.Vec3d(self.vehicles[vehicle_id]["floor"])

    def deck_height_for(self, vehicle_id):
        """Ground-to-seat distance, including truck stops planned before gate entry."""
        return self.vehicles.get(vehicle_id, {}).get('deck_height', self.deck_height)

    def short_slot_forward(self, slot):
        """Signed distance to the short box centre, not its corner casting."""
        truck = self.stage.GetPrimAtPath(TRUCK)
        offset = truck.GetAttribute('vehicle:shortSlotOffsetM').Get()
        if offset is not None and slot.lower() in ('front', 'rear'):
            return offset if slot.lower() == 'front' else -offset
        # Legacy survey stages only provide the two original seat markers.
        seat = self.stage.GetPrimAtPath(f"{TRUCK}/ContainerSeat/ISO20_{slot.title()}")
        if not seat:
            raise ValueError(f"集卡模型缺少 20 尺 {slot} 箱位")
        offset = world(seat).ExtractTranslation() - self.yard_deck
        return Gf.Dot(offset, Gf.Vec3d(math.cos(self.yard_heading), math.sin(self.yard_heading), 0.))

    def cargo(self, vehicle_id):
        carried = self.vehicles[vehicle_id]["cargo"]
        return carried[0] if carried else None

    def spawn_cargo(self, cargo_id, floor_xyz, heading_rad):
        path = self.root + "/Cargo/" + Tf.MakeValidIdentifier(cargo_id)
        if self.stage.GetPrimAtPath(path):
            raise ValueError(f"集装箱场景编号重复：{cargo_id}")
        with Usd.EditContext(self.stage, self.layer):
            cargo = UsdGeom.Xform.Define(self.stage, path).GetPrim()
            cargo.GetReferences().AddInternalReference(BOX)
            cargo.SetInstanceable(False)
            cargo.SetDisplayName(cargo_id)
            number_box(self.stage, cargo.GetPath().AppendChild('UpperFittings'), cargo_id, 40, 'blue')
            UsdGeom.Imageable(cargo).CreateVisibilityAttr().Set(UsdGeom.Tokens.inherited)
        place_floor(self.stage, self.layer, cargo, floor_xyz, heading_rad)
        return cargo

    def attach(self, vehicle_id, cargo_prim):
        truck = self.vehicles[vehicle_id]
        cargo = _prim(self.stage, cargo_prim)
        if truck["cargo"]:
            raise ValueError(f"{vehicle_id} 已有载箱")
        if any(other["cargo"] and other["cargo"][0] == cargo for other in self.vehicles.values()):
            raise ValueError("该集装箱已由另一辆集卡承载")
        if (world_floor(cargo) - truck["floor"]).GetLength() > CONTACT_TOLERANCE:
            raise ValueError(f"箱底尚未落稳在 {vehicle_id} 承载面")
        relative = world(cargo) * truck["pose"].GetInverse()
        truck["cargo"] = (cargo, relative, _world_pose_spec(self.stage, self.layer, cargo))

    def detach(self, vehicle_id):
        truck = self.vehicles[vehicle_id]
        cargo = self.cargo(vehicle_id)
        truck["cargo"] = None
        return cargo

    def close(self):
        self.vehicles.clear()


class SurveyQuay:
    """Animate ISO pickup and delivery at a calibrated surveyed crane."""

    def __init__(self, stage, layer, fleet, crane="STS_01", *, slot_count=5, use_ship_stock=False,
                 hide_ship_stock=True):
        if type(slot_count) is not int or not 1 <= slot_count <= 5:
            raise ValueError("岸桥可预留一至五个船上箱位")
        self.stage, self.layer, self.fleet = stage, layer, fleet
        self.crane = crane
        cad = imported_sts.cad_crane(stage, crane)
        if crane not in SURVEY_CRANES or (crane != "STS_01" and not cad):
            raise ValueError(f"{crane} 缺少外高桥装卸位标定")
        self.hoist_path = cad.GetPath().AppendPath("HongKongSpreader/spreader") if cad else HOIST
        driver = getattr(builtins, "_smartport_sts_driver", None)
        hoist = stage.GetPrimAtPath(self.hoist_path)
        held = hoist.GetAttribute("smartport:stsDriverHeldCargo").Get() if hoist else None
        if held or (crane == "STS_01" and driver and not driver.closed and driver.stage == stage):
            raise ValueError(f"请先退出 {crane} 驾驶并卸下吊具上的集装箱")
        self.frame = world(stage.GetPrimAtPath(CARGO_ROOT))
        self.dock_deck = quay_deck(stage)
        self.dock_heading = quay_heading(stage)
        self.transfer_z = self.frame.Transform(Gf.Vec3d(0, 0, SHIP_TRANSFER_Z))[2]
        if cad:
            self.transfer_z = max(24., self.transfer_z)
        self.slots = quay_slots(stage)[:slot_count]
        self.stock_paths = ()
        self.cargo = self.attached = None
        self.phase = ""
        self._steps = []
        self._waiting_for_lock = False
        self.allow_place = None
        self._waiting_to_place = False
        self.controller = imported_sts.Controller(stage, crane, port=True) if cad else STSController(stage, crane)
        try:
            with Usd.EditContext(stage, layer):
                if crane == "STS_01" and not use_ship_stock:
                    for size in (20, 40):
                        _hide(stage, f"{CARGO_ROOT}/ISO_{size}ft")
                else:
                    self._reserve_ship_slots(cad, slot_count, hide_ship_stock)
        except Exception:
            self.close()
            raise

    def _reserve_ship_slots(self, cad, slot_count, hide_ship_stock):
        # Reuse the floors of real top-tier 40-foot boxes. Their lower tier
        # remains visible and supports the batch's replacement cargo.
        vessel = _prim(self.stage, cad.GetAttribute("sts:servingVessel").Get())
        if not vessel:
            raise ValueError(f"{self.crane} 缺少已分配的作业船舶")
        self.frame = world(vessel)
        cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
        home = self.controller.cargo_contact()
        candidates = []
        for bay in vessel.GetChild("Model").GetChildren():
            if not bay.GetName().startswith("Bay"):
                continue
            top = {}
            for box in Usd.PrimRange(bay, Usd.TraverseInstanceProxies()):
                tier = box.GetAttribute("ship:tier").Get()
                row = box.GetAttribute("ship:row").Get()
                if row is None or tier is None or tier < 82:
                    continue
                if UsdGeom.Imageable(box).ComputeVisibility() == UsdGeom.Tokens.invisible:
                    continue
                prior = top.get(row)
                if not prior or tier > prior[0]:
                    top[row] = (tier, box)
            floors = []
            for _, box in top.values():
                if box.GetAttribute("ship:sizeFt").Get() != 40:
                    continue
                volume = cache.ComputeRelativeBound(box, vessel).ComputeAlignedRange()
                if volume.IsEmpty():
                    continue
                floor = volume.GetMidpoint()
                floor[2] = volume.GetMin()[2]
                point = self.frame.Transform(floor)
                if self._can_reach(point):
                    floors.append((floor, point, box.GetPath()))
            if not floors:
                continue
            deck = _quay_deck_at(self.stage, self.frame, floors[0][0][1])
            if self._can_reach(deck):
                favored = self.crane == "STS_08" and bay.GetName() == "Bay18"
                along = abs(quay_coordinates(deck[:2])[0] - quay_coordinates(home[:2])[0])
                candidates.append((not favored, along, bay.GetName(), deck, floors))
        if not candidates:
            raise ValueError(f"{self.crane} 行程内缺少可用的 40 尺甲板箱位和集卡交接线")
        _, _, self.bay, self.dock_deck, floors = min(candidates, key=lambda candidate: candidate[:3])
        slots = sorted(floors, key=lambda slot: -slot[0][0])[:slot_count]
        self.slots = tuple(point for _, point, _ in slots)
        self.stock_paths = tuple(path for _, _, path in slots)
        self.stock_vessel = vessel.GetPath()
        if hide_ship_stock:
            self.hide_stock()

    def hide_stock(self):
        vessel = self.stage.GetPrimAtPath(self.stock_vessel)
        vessel.SetInstanceable(False)
        for path in self.stock_paths:
            _hide(self.stage, path)

    def _can_reach(self, floor):
        roof = floor + Gf.Vec3d(0, 0, HEIGHT)
        if roof[2] >= self.transfer_z:
            return False
        try:
            self.controller.cargo_pose(roof)
            roof[2] = self.transfer_z
            self.controller.cargo_pose(roof)
            return True
        except ValueError:
            return False

    def _contact(self):
        if isinstance(self.controller, imported_sts.Controller):
            return self.controller.cargo_lock_points()
        cache = UsdGeom.XformCache()
        return tuple(cache.GetLocalToWorldTransform(self.stage.GetPrimAtPath(
            f"{HOIST}/STS_SpreaderEnd{end}/CornerLock{side}")).Transform(Gf.Vec3d(0, 0, -.5))
            for end in ("Front", "Rear") for side in ("Front", "Rear"))

    def _openings(self):
        fitting = self.stage.GetPrimAtPath(str(self.cargo.GetPath()) + FITTINGS)
        pose = world(fitting)
        return tuple(pose.Transform(Gf.Vec3d(point))
                     for point in fitting.GetAttribute("smartPort:openingCenters").Get())

    def begin(self, cargo_prim, vehicle_id, loading=False, berth_floor=None):
        if self._steps:
            raise ValueError(f"{self.crane} 当前交接尚未完成")
        cargo = _prim(self.stage, cargo_prim)
        berth = self.slots[0] if berth_floor is None else Gf.Vec3d(berth_floor)
        if all((berth - floor).GetLength() > CONTACT_TOLERANCE for floor in self.slots):
            raise ValueError(f"船上落点不在 {self.crane} 已标定的箱位内")
        deck = self.fleet.deck(vehicle_id)
        if (deck - self.dock_deck).GetLength() > CONTACT_TOLERANCE:
            raise ValueError(f"{vehicle_id} 未在 {self.crane} 装卸线就位")
        on_truck = self.fleet.cargo(vehicle_id)
        if (loading and on_truck != cargo) or (not loading and on_truck):
            raise ValueError(f"{vehicle_id} 装载状态和岸桥任务不一致")
        source, target = (deck, berth) if loading else (berth, deck)
        if (world_floor(cargo) - source).GetLength() > CONTACT_TOLERANCE:
            raise ValueError("箱底不在岸桥任务的标定起点")
        self.cargo, self.vehicle, self.loading, self.destination = cargo, vehicle_id, loading, target
        openings = self._openings()
        pick = sum(openings, Gf.Vec3d(0)) / len(openings)
        drop = pick + target - source
        pick_high, drop_high = Gf.Vec3d(pick), Gf.Vec3d(drop)
        pick_high[2] = drop_high[2] = self.transfer_z
        if isinstance(self.controller, imported_sts.Controller):
            size = cargo.GetAttribute("ship:sizeFt")
            self.controller.set_spreader_size(size.Get() if size and size.HasValue() else 40)
            axes = [self.controller.cargo_pose(point) for point in (pick_high, pick, drop_high, drop)]
        else:
            axes = [solve(self.stage, self.controller, point) for point in (pick_high, pick, drop_high, drop)]
        self._steps = [
            ("起升至通过高度", {"hoist": axes[0]["hoist"]}, None),
            ("对准取箱位", axes[0], None),
            ("下降闭锁", axes[1], self._pick),
            ("起升载箱", axes[0], None),
            ("横移载箱", axes[2], None),
            ("落箱开锁", axes[3], self._drop),
            ("起升离开交接位", axes[2], None),
        ]
        self._command_step()

    def _command_step(self):
        self.phase, axes, _ = self._steps[0]
        self._waiting_to_place = (self.phase == "落箱开锁" and self.allow_place is not None
                                  and not self.allow_place())
        if self._waiting_to_place:
            self.phase = "等待 IECS 放箱许可"
            return
        self.controller.command(**axes)

    def _pick(self):
        openings = self._openings()
        if any(min((pin-opening).GetLength() for opening in openings) > CONTACT_TOLERANCE
               for pin in self._contact()):
            raise ValueError(f"{self.crane} 四角锁头与箱孔未对齐")
        if isinstance(self.controller, imported_sts.Controller):
            self.controller.set_spreader_lock(True)
        if self.loading:
            self.fleet.detach(self.vehicle)
        self.attached = world(self.cargo) * world(self.stage.GetPrimAtPath(self.hoist_path)).GetInverse()

    def _drop(self):
        if (world_floor(self.cargo) - self.destination).GetLength() > CONTACT_TOLERANCE:
            raise ValueError("岸桥箱底尚未落稳")
        if isinstance(self.controller, imported_sts.Controller):
            self.controller.set_spreader_lock(False)
        self.attached = None
        if not self.loading:
            self.fleet.attach(self.vehicle, self.cargo)

    def advance(self, dt):
        if not math.isfinite(dt) or dt < 0:
            raise ValueError(f"{self.crane} 仿真步长无效")
        controller = self.controller
        while dt > 1e-9 and self._steps:
            step = min(dt, .1)
            axes_moving = controller.state != controller.targets
            if dt > .1 and isinstance(controller, imported_sts.Controller) and not self._waiting_to_place:
                # CAD axes travel linearly to clamped targets. Combine samples
                # up to the next handoff, preserving its original 0.1 s boundary.
                if self._waiting_for_lock:
                    remaining = (abs(controller.guide_target - controller.guide_angle)
                                 * imported_sts.GUIDE_TRAVEL_S / imported_sts.GUIDE_UP_DEG)
                else:
                    remaining = max(abs(controller.targets[k] - controller.state[k]) / speed
                                    for k, speed in imported_sts.SPEEDS_M_PER_S.items())
                step = min(dt, max(1, math.ceil(remaining * 10 - 1e-9)) * .1)
            dt -= step
            controller.tick(step)
            if axes_moving and self.attached is not None:
                _set_world(self.stage, self.layer, self.cargo, self.attached * world(self.stage.GetPrimAtPath(self.hoist_path)))
            if self._waiting_to_place:
                self._command_step()
                if self._waiting_to_place:
                    return False
                continue
            if self._waiting_for_lock:
                if not controller.guides_moving:
                    self._waiting_for_lock = False
                    self._command_step()
                continue
            if any(abs(controller.state[k] - v) > 1e-5 for k, v in controller.targets.items()):
                continue
            _, _, at_target = self._steps[0]
            if at_target:
                at_target()
            self._steps.pop(0)
            if self._steps:
                self._waiting_for_lock = bool(getattr(controller, "guides_moving", False))
                if not self._waiting_for_lock:
                    self._command_step()
        if self._steps:
            return False
        self.phase = ""
        self.cargo = None
        return True

    def close(self):
        self.controller.close()
        self._steps.clear()
        self.cargo = self.attached = None
