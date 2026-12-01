from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "omniverse/scripts"))
sys.path.insert(0, str(ROOT / "omniverse/extensions/smartport.agent_panel"))

from smartport.agent_panel.device_locations import device_for_hit, device_map_state, map_coordinates


def test_demo_map_coordinates_align_the_quay_north_and_control_center_southeast():
    assert map_coordinates(0, 0) == {"longitude": 0, "latitude": 0}
    assert map_coordinates(0, 100)["longitude"] == pytest.approx(0.0008983153)
    assert map_coordinates(-100, 0)["latitude"] == pytest.approx(0.0009043695)
    assert map_coordinates(138, 470)["latitude"] < 0 < map_coordinates(138, 470)["longitude"]


def test_sts_and_moving_truck_use_the_same_map_as_scene_picking():
    pytest.importorskip("pxr")
    from pxr import Gf, Usd, UsdGeom

    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    sts_path = "/World/STSControls/STS_01"
    truck_path = "/World/ParkedYardTrucks/Group1_Bay01"
    sts = UsdGeom.Xform.Define(stage, sts_path)
    sts.AddTranslateOp().Set(Gf.Vec3d(-238, 23, 0))
    gantry = UsdGeom.Xform.Define(stage, sts_path + "/Gantry")
    gantry.AddTransformOp(opSuffix="stsControl").Set(Gf.Matrix4d(1).SetTranslate(Gf.Vec3d(-4, 0, 0)))
    truck = UsdGeom.Xform.Define(stage, truck_path)
    truck_position = truck.AddTranslateOp()
    truck_position.Set(Gf.Vec3d(138, 65, 0))
    time = Usd.TimeCode.Default()

    snapshot = device_map_state(stage, time)
    inventory = {device["id"]: device for device in snapshot["devices"]}
    assert snapshot["map"]["control_center"] == map_coordinates(138, 470)
    assert inventory[sts_path]["position"]["latitude"] > snapshot["map"]["control_center"]["latitude"]
    assert device_for_hit(stage, sts_path + "/Gantry/Fixed/Beam", time) == inventory[sts_path]
    assert inventory[sts_path]["axes"]["gantry"] == 4
    assert inventory[truck_path]["position"] == map_coordinates(138, 65)

    truck_position.Set(Gf.Vec3d(118, 80, 0))
    assert device_for_hit(stage, truck_path + "/Cab", time)["position"] == map_coordinates(118, 80)
    assert device_for_hit(stage, "/World/IECS/TruckMarkers/ITT_001/Lens", time)["id"] == truck_path
    external = "/World/IECS/ExternalTrucks/EXT_00004"
    UsdGeom.Xform.Define(stage, external)
    assert device_for_hit(stage, "/World/IECS/TruckMarkers/EXT_00004/Lens", time)["id"] == external
    UsdGeom.Imageable(truck).MakeInvisible()
    assert device_for_hit(stage, truck_path + "/Cab", time) is None


def test_eight_rtgs_keep_map_ids_when_the_linked_fleet_becomes_visible():
    pytest.importorskip("pxr")
    from pxr import Gf, Sdf, Usd, UsdGeom
    from rtg_live_control import GANTRY_PATH
    from rtg_transfer_motion import PRIMARY_ROOT, YARD_OFFSETS, rtg_path
    from smartport.agent_panel.scene_runtime import SceneRuntime

    stage = Usd.Stage.Open(str(ROOT / "omniverse/scenes/smart_port.usda"))
    time = Usd.TimeCode.Default()
    expected = [rtg_path(yard) for yard in YARD_OFFSETS]

    def fleet():
        devices = device_map_state(stage, time)["devices"]
        return {device["id"]: device for device in devices if device["kind"] == "rtg"}

    parked = fleet()
    assert list(parked) == expected
    assert [device["yard"] for device in parked.values()] == list(range(1, 9))
    assert parked[PRIMARY_ROOT]["name"] == "RTG_05 · 5 号场（主 RTG）"
    for yard in (1, 8):
        path = rtg_path(yard)
        crane = parked[path]
        assert UsdGeom.Imageable(stage.GetPrimAtPath(path)).ComputeVisibility() == UsdGeom.Tokens.inherited
        assert crane["visible"] and crane["view_path"].startswith(path + "/")
        assert device_for_hit(stage, crane["view_path"] + "/Mesh", time) == crane
    idle_crane = parked[rtg_path(2)]
    assert idle_crane["view_path"].startswith("/World/PortAndRTG/SMART_PORT_STATIC_RTG_YARD_")
    assert device_for_hit(stage, idle_crane["view_path"] + "/Model", time) == idle_crane

    layer = Sdf.Layer.CreateAnonymous()
    stage.GetSessionLayer().subLayerPaths.append(layer.identifier)
    with Usd.EditContext(stage, layer):
        UsdGeom.Imageable(stage.GetPrimAtPath(rtg_path(2))).MakeVisible()
        moving_path = rtg_path(2) + GANTRY_PATH.removeprefix(PRIMARY_ROOT)
        gantry = UsdGeom.Xformable(stage.GetPrimAtPath(moving_path))
        movement = gantry.AddTranslateOp(opSuffix="testDeviceTravel")
        movement.Set(Gf.Vec3d(0, 30, 0))
    working = fleet()
    assert list(working) == expected
    assert working[rtg_path(2)]["view_path"] == moving_path
    assert working[rtg_path(2)]["position"] != idle_crane["position"]
    assert working[rtg_path(2)]["axes"].keys() == {"gantry", "trolley", "hoist"}
    assert device_for_hit(stage, moving_path + "/Mesh", time) == working[rtg_path(2)]

    owner = SceneRuntime(ROOT)
    owner.bind(stage)
    owner.set_view = lambda args, viewport: args
    working_view = owner.set_device_view(working[rtg_path(2)], None)
    assert working_view["device_path"] == moving_path
    for yard in (1, 8):
        crane = parked[rtg_path(yard)]
        idle_view = owner.set_device_view(crane, None)
        assert idle_view["device_path"] == crane["view_path"]
        assert "distance_m" not in idle_view


def test_waterfront_trucks_are_empty_and_appear_on_map_as_21_to_26():
    pytest.importorskip("pxr")
    from pxr import Usd, UsdGeom
    from smartport.agent_panel.scene_runtime import SceneRuntime

    stage = Usd.Stage.Open(str(ROOT / "omniverse/scenes/smart_port.usda"))
    time = Usd.TimeCode.Default()
    prefix = "/World/WaterfrontCadTrucks/Truck_"
    devices = {d["id"]: d for d in device_map_state(stage, time)["devices"] if d["id"].startswith(prefix)}
    assert len(devices) == 6
    for number in range(21, 27):
        path = prefix + str(number)
        truck = stage.GetPrimAtPath(path)
        assert truck.GetAttribute("vehicle:number").Get() == str(number)
        for component in ("tn__201_w43Yhf5YgNduS", "tn__202_w43Yhf5YgNduS"):
            box = stage.GetPrimAtPath(path + "/truck/tn__aaa0ab9/" + component)
            assert box and UsdGeom.Imageable(box).ComputeVisibility() == UsdGeom.Tokens.invisible
        device = devices[path]
        assert device["name"] == f"{number} 号集卡"
        expected = map_coordinates(138, 298.5 + (number - 21) * 7)
        assert device["position"]["longitude"] == pytest.approx(expected["longitude"], abs=1e-9)
        assert device["position"]["latitude"] == pytest.approx(expected["latitude"], abs=1e-9)
        assert device_for_hit(stage, path + "/truck/tn__aaa0ab9", time) == device
    owner = SceneRuntime(ROOT)
    owner.bind(stage)
    owner.set_view = lambda args, viewport: args
    view = owner.set_device_view(devices[prefix + "21"], None)
    assert view["device_path"] == prefix + "21" and view["view"] == "angled"


def test_waterfront_truck_wheel_geometry_contacts_the_parking_apron():
    pytest.importorskip("pxr")
    from pxr import Usd, UsdGeom

    stage = Usd.Stage.Open(str(ROOT / "omniverse/scenes/smart_port.usda"))
    transforms = UsdGeom.XformCache()

    def world_heights(mesh):
        world = transforms.GetLocalToWorldTransform(mesh)
        return (world.Transform(point)[2] for point in UsdGeom.Mesh(mesh).GetPointsAttr().Get())

    layout = "/World/SMART_PORT_QUAY_YARD_TRAFFIC_LAYOUT"
    apron = stage.GetPrimAtPath(layout + "/SMART_PORT_QUAY_YARD_TRAFFIC_SHORE_APRON")
    ground = max(world_heights(apron))
    for number in range(21, 27):
        truck = stage.GetPrimAtPath(f"/World/WaterfrontCadTrucks/Truck_{number}")
        assembly = truck.GetChild("truck").GetChild("tn__aaa0ab9")
        wheels = [wheel for wheel in assembly.GetChildren() if wheel.GetName().startswith("tn__1_4")]
        assert len(wheels) == 14
        for wheel in wheels:
            bottom = min(z for part in Usd.PrimRange(wheel, Usd.TraverseInstanceProxies())
                         if part.IsA(UsdGeom.Mesh) for z in world_heights(part))
            assert bottom == pytest.approx(ground, abs=.001), wheel.GetPath()
        deck = transforms.GetLocalToWorldTransform(truck).Transform(
            truck.GetAttribute("vehicle:mapAnchor").Get())
        assert deck[2] == pytest.approx(.685, abs=.001)


def test_imported_sts_gantry_and_trolley_update_the_scene_and_map():
    pytest.importorskip("pxr")
    from pxr import Gf, Usd, UsdGeom
    from smartport.agent_panel import imported_sts, sim_workbench
    from smartport.agent_panel.scene_runtime import SceneRuntime

    stage = Usd.Stage.Open(str(ROOT / "omniverse/scenes/smart_port.usda"))
    crane_path = imported_sts.CRANE_PATH
    crane = stage.GetPrimAtPath(crane_path)
    trolley = crane.GetRelationship("sts:trolleyParts").GetTargets()
    feet = crane.GetRelationship("sts:groundSupports").GetTargets()
    time = Usd.TimeCode.Default()

    def position(path):
        return UsdGeom.XformCache(time).GetLocalToWorldTransform(stage.GetPrimAtPath(path)).ExtractTranslation()

    def crane_marker():
        cranes = [device for device in device_map_state(stage, time)["devices"] if device["kind"] == "sts"]
        assert len(cranes) == 11
        return next(device for device in cranes if device["id"] == crane_path)

    initial = crane_marker()
    assert device_for_hit(stage, str(trolley[0]), time) == initial
    paths = [crane_path, *trolley, *feet]
    rest = {path: position(path) for path in paths}
    owner = SceneRuntime(ROOT)
    owner.bind(stage)

    def command(action, **fields):
        return sim_workbench.command(owner, dict(equipment="sts08", action=action, **fields))

    try:
        for axis, target in (("gantry_m", 2.5), ("trolley_m", 5)):
            assert command("move", axis=axis, target_m=target)["busy"]
            for _ in range(35):
                owner.tick(stage, 0.1)
            assert sim_workbench.state(owner, "sts08")["operation"]["status"] == "completed"
        for path in paths:
            expected = Gf.Vec3d(-5 if path in trolley else 0, 2.5, 0)
            assert Gf.IsClose(position(path) - rest[path], expected, 1e-6)
        marker = crane_marker()
        assert marker["axes"] == {"gantry": 2.5, "trolley": 5, "hoist": pytest.approx(24.0121600341797)}
        assert marker["position"]["longitude"] > initial["position"]["longitude"]
        assert marker["position"]["latitude"] == initial["position"]["latitude"]
        with pytest.raises(ValueError, match="限位"):
            command("move", axis="gantry_m", target_m=4.5)
        command("jog", axis="trolley_m", direction=-1)
        owner.tick(stage, 0.1)
        stopped = command("stop")
        owner.tick(stage, 0.1)
        assert stopped["operation"]["status"] == "cancelled"
        assert sim_workbench.state(owner, "sts08")["positions_m"] == stopped["positions_m"]
    finally:
        owner.release()
    assert crane_marker() == initial


def test_sts08_hoist_moves_spreader_and_keeps_cable_tops_attached():
    pytest.importorskip("pxr")
    from pxr import Gf, Usd, UsdGeom
    from smartport.agent_panel import imported_sts, sim_workbench
    from smartport.agent_panel.scene_runtime import SceneRuntime

    stage = Usd.Stage.Open(str(ROOT / "omniverse/scenes/smart_port.usda"))
    cache = UsdGeom.XformCache()
    bounds = UsdGeom.BBoxCache(0, ["default", "render"])
    for crane in imported_sts.CRANES:
        root = stage.GetPrimAtPath(f"{imported_sts.CRANE_ROOT}/{crane}")
        housing = root.GetChild("HongKongSpreader")
        frame = stage.GetPrimAtPath(root.GetRelationship("sts:trolleyParts").GetTargets()[0])
        frame_z = cache.GetLocalToWorldTransform(frame).ExtractTranslation()[2]
        plates = [bounds.ComputeWorldBound(prim).ComputeAlignedRange() for prim in Usd.PrimRange(housing)
                  if prim.GetName().startswith(("tn__15_kV", "tn__16_kV"))]
        ropes = UsdGeom.BasisCurves(housing.GetChild("SuspensionCables"))
        matrix = cache.GetLocalToWorldTransform(ropes.GetPrim())
        endpoints = [matrix.Transform(Gf.Vec3d(point)) for point in ropes.GetPointsAttr().Get()]
        assert len(plates) == 2 and len(endpoints) == 8
        for lower, upper in zip(endpoints[::2], endpoints[1::2]):
            assert tuple(lower)[:2] == pytest.approx(tuple(upper)[:2])
            assert upper[2] == pytest.approx(frame_z + .01, abs=1e-5)
            assert any(plate.Contains(lower) and abs(plate.GetMax()[2] - lower[2] - .008) < 1e-5
                       for plate in plates)

    path = imported_sts.CRANE_PATH + "/HongKongSpreader"
    spreader = stage.GetPrimAtPath(path + "/spreader")
    curves = UsdGeom.BasisCurves(stage.GetPrimAtPath(path + "/SuspensionCables"))
    def position():
        return UsdGeom.XformCache().GetLocalToWorldTransform(spreader).ExtractTranslation()

    initial, points = position(), list(curves.GetPointsAttr().Get())
    owner = SceneRuntime(ROOT)
    owner.bind(stage)
    try:
        state = sim_workbench.state(owner, "sts08")
        home = state["positions_m"]["hoist_m"]
        assert state["limits"]["hoist_m"] == (1.0, 28.0)
        owner.move_sts({"crane_id": "STS_08", "gantry_m": 2, "trolley_m": 3,
                        "hoist_direction": "lower", "hoist_distance_m": 4})
        for _ in range(45):
            owner.tick(stage, .1)
        assert Gf.IsClose(position()-initial, Gf.Vec3d(-3, 2, -4), 1e-5)
        moved = curves.GetPointsAttr().Get()
        for i in range(0, 8, 2):
            assert moved[i][1] == pytest.approx(points[i][1] - 4000, abs=.01)
            assert moved[i+1] == points[i+1]
        assert sim_workbench.state(owner, "sts08")["positions_m"]["hoist_m"] == pytest.approx(home - 4)
        with pytest.raises(ValueError):
            owner.move_sts({"crane_id": "STS_08", "hoist_m": 29})
        with pytest.raises(ValueError):
            owner.move_sts({"crane_id": "STS_08", "hoist_m": 10, "hoist_direction": "raise"})
        sim_workbench.command(owner, {"equipment": "sts08", "action": "jog", "axis": "hoist_m", "direction": 1})
        owner.tick(stage, .1)
        sim_workbench.command(owner, {"equipment": "sts08", "action": "stop"})
        held = position()
        owner.tick(stage, 1)
        assert Gf.IsClose(position(), held, 1e-6)
    finally:
        owner.release()
    assert Gf.IsClose(position(), initial, 1e-6)


def test_sts08_lock_rotates_four_cad_flaps_outward_about_their_hinges():
    pytest.importorskip("pxr")
    from pxr import Gf, Usd, UsdGeom
    from smartport.agent_panel import imported_sts, sim_workbench
    from smartport.agent_panel.scene_runtime import SceneRuntime

    stage = Usd.Stage.Open(str(ROOT / "omniverse/scenes/smart_port.usda"))
    spreader = stage.GetPrimAtPath(imported_sts.CRANE_PATH + "/HongKongSpreader/spreader")
    flaps = [UsdGeom.Xformable(prim) for prim in Usd.PrimRange(spreader)
             if prim.GetDisplayName().startswith("吊具板06")]
    assert len(flaps) == 4
    initial = [flap.GetLocalTransformation() for flap in flaps]
    owner = SceneRuntime(ROOT)
    owner.bind(stage)

    def command(action):
        return sim_workbench.command(owner, {"equipment": "sts08", "action": action})

    try:
        assert command("lock_spreader")["guide_flaps"]["moving"]
        for _ in range(4):
            owner.tick(stage, .08)
        halfway = owner.sts_guide_state()["angle_deg"]
        assert 40 < halfway < 50
        for _ in range(4):
            owner.tick(stage, .1)
        assert owner.sts_guide_state()["angle_deg"] == 90
        for flap, rest in zip(flaps, initial):
            x, _, z = rest.ExtractTranslation()
            end = 1 if z > 0 else -1
            hinge = Gf.Vec3d(x, 613, end * 2898)
            local = rest.GetInverse()
            raised = flap.GetLocalTransformation()
            assert Gf.IsClose(raised.Transform(local.Transform(hinge)), hinge, 1e-6)
            tip = Gf.Vec3d(x, -341, end * 3150)
            expected = Gf.Vec3d(x, 613 + 252, end * (2898 + 954))
            assert Gf.IsClose(raised.Transform(local.Transform(tip)), expected, 1e-6)
        assert command("unlock_spreader")["guide_flaps"]["moving"]
        for _ in range(7):
            owner.tick(stage, .1)
        assert owner.sts_guide_state()["angle_deg"] == 0
        assert [flap.GetLocalTransformation() for flap in flaps] == initial
    finally:
        owner.release()
    assert all(not flap.GetPrim().HasAttribute("xformOp:transform:stsGuideFlap") for flap in flaps)
