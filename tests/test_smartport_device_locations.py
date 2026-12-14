from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "omniverse/scripts"))
sys.path.insert(0, str(ROOT / "omniverse/extensions/smartport.agent_panel"))

from smartport.agent_panel.device_locations import device_for_hit, device_map_state, map_coordinates


def test_map_scan_can_outlive_a_temporary_fleet_record():
    Usd = pytest.importorskip('pxr.Usd')
    from waigaoqiao_runtime import EQUIPMENT_ROOT, device_records

    stage = Usd.Stage.CreateInMemory()
    for name in ('STS01', 'AIV01', 'RTG01'):
        prim = stage.DefinePrim('/World/Models/' + name, 'Xform')
        record = stage.DefinePrim(f'{EQUIPMENT_ROOT}/{name}', 'Xform')
        record.CreateRelationship('smartPort:geometry').SetTargets([prim.GetPath()])
    scan = device_records(stage)
    assert next(scan)[0].GetName() == 'STS01'
    stage.RemovePrim(f'{EQUIPMENT_ROOT}/AIV01')
    assert [record.GetName() for record, _ in scan] == ['RTG01']


def test_point_instance_click_selects_the_rtg_at_the_hit():
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import UsdGeom
    from smartport.agent_panel.device_locations import _fleet_hit_path

    stage = Usd.Stage.CreateInMemory()
    rigs = [UsdGeom.Xform.Define(stage, '/World/Rigs/' + name) for name in ('East', 'West')]
    for rig, x in zip(rigs, (34., -34.)):
        rig.AddTranslateOp().Set((x, 4., 0.))
        UsdGeom.Xform.Define(stage, rig.GetPath().AppendChild('Operating')).AddTranslateOp().Set((0., 2., 0.))
    batch = UsdGeom.PointInstancer.Define(stage, '/World/WaigaoqiaoEdgeFleet/YardRTGs')
    batch.GetPrim().CreateRelationship('iecs:pickTargets').SetTargets([r.GetPath() for r in rigs])
    hit = str(batch.GetPath().AppendPath('Prototypes/Trolley'))
    now = Usd.TimeCode.Default()
    for rig, x in zip(rigs, (23., -30.)):
        assert _fleet_hit_path(stage, hit, now, (x, 5., 18.)) == str(rig.GetPath())
    assert _fleet_hit_path(stage, hit, now, None) == hit


def test_demo_map_coordinates_align_the_quay_north_and_control_center_southeast():
    assert map_coordinates(0, 0) == {"longitude": 0, "latitude": 0}
    assert map_coordinates(0, 100)["longitude"] == pytest.approx(0.0008983153)
    assert map_coordinates(-100, 0)["latitude"] == pytest.approx(0.0009043695)
    assert map_coordinates(138, 470)["latitude"] < 0 < map_coordinates(138, 470)["longitude"]


def test_waigaoqiao_kit_device_map_resolves_the_articulated_equipment_and_surveyed_bay():
    pytest.importorskip("pxr")
    from pxr import Usd
    from smartport.agent_panel.yard_queries import query_bay

    stage = Usd.Stage.Open(str(ROOT / "outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda"))
    time = Usd.TimeCode.Default()
    snapshot = device_map_state(stage, time)
    devices = {device["name"]: device for device in snapshot["devices"]}
    assert len([d for d in devices.values() if d["kind"] == "sts"]) == 16
    crane = devices["STS_01"]
    assert crane["id"] == "/World/ImportedCranes/STS_01"
    assert 121 < crane["position"]["longitude"] < 122
    assert 31 < crane["position"]["latitude"] < 32
    assert device_for_hit(stage, crane["id"] + "/Gantry/Trolley", time) == crane
    assert devices["RTG_06"]["axes"]["hoist"] > 2.5
    assert devices["Truck_01"]["id"] == "/World/ParkedYardTrucks/Group1_Bay01"
    assert query_bay(stage, ROOT, "1C/046")["stacks"][0]["bay_map"] == "001000"
    assert query_bay(stage, ROOT, "35/025")["configured_layout_position_m"].keys() == {"east", "north"}


def test_survey_rtg_map_has_one_crane_per_modeled_yard_and_keeps_rtg06_articulated():
    pytest.importorskip("pxr")
    from pxr import Usd
    from waigaoqiao_runtime import yard_records

    stage = Usd.Stage.Open(str(ROOT / "outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda"))
    time = Usd.TimeCode.Default()
    cranes = [device for device in device_map_state(stage, time)["devices"] if device["kind"] == "rtg"]
    by_yard = {crane["yard"]: crane for crane in cranes}
    assert len(by_yard) == len(cranes)
    guided_yards = {yard.GetAttribute("iecs:area").Get() for yard in yard_records(stage)
                    if yard.GetAttribute("iecs:wheelTrackCenters").Get()}
    assert guided_yards.issubset(by_yard)
    assert by_yard["1C"]["name"] == "RTG_06"
    assert by_yard["1C"]["axes"]["hoist"] > 2.5
    assert by_yard["2C"]["operating_mode"] == "static"
    assert by_yard["2C"]["axis_basis"] == "2C 堆场 · 静态布置"
    assert device_for_hit(stage, by_yard["2C"]["id"], time) == by_yard["2C"]
    for area in ("3M", "3N"):
        assert area not in guided_yards
        assert by_yard[area]["operating_mode"] == "static"
    assert set(by_yard).isdisjoint({"72", "WL", "WR", "2P", "2Q", "2R", "2S", "2T", "SA", "S1", "S2"})


@pytest.mark.parametrize(("scene", "north"), [
    ("outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda", (0, 1, 0)),
    ("omniverse/scenes/smart_port.usda", (-1, 0, 0)),
])
def test_map_yard_click_frames_every_block_north_up_and_orbits_about_it(scene, north):
    pytest.importorskip("pxr")
    from types import SimpleNamespace
    from pxr import Gf, Usd, UsdGeom
    from smartport.agent_panel.device_locations import map_yard_bounds
    from smartport.agent_panel.scene_runtime import SceneRuntime
    from smartport.agent_panel.web_bridge import AgentWebBridge

    stage = Usd.Stage.Open(str(ROOT / scene))
    viewport = SimpleNamespace(camera_path="", time=Usd.TimeCode.Default(), get_texture_resolution=lambda: (1920,1080))
    bridge = AgentWebBridge()
    bridge.navigation._context = lambda: (stage, viewport)
    runtime = SceneRuntime(ROOT)
    panel = SimpleNamespace(_runtime=runtime)
    layout = device_map_state(stage, viewport.time)["map"]
    yards = [r["yard_id"] for r in layout["regions"] if r["kind"] == "yard"]
    assert yards and len(yards) == len(set(yards))
    try:
        for yard in yards:
            (x0,y0,x1,y1), _ = map_yard_bounds(stage, yard)
            view = bridge._focus_map_device(panel, {"yard_id": yard})
            assert view["map_heading_deg"] == pytest.approx(0., abs=1e-6)
            assert view["look_at_m"] == pytest.approx([(x0+x1)/2,(y0+y1)/2,0])
            camera = UsdGeom.Camera.Get(stage, viewport.camera_path).GetCamera(viewport.time)
            assert Gf.IsClose(camera.transform.TransformDir(Gf.Vec3d.YAxis()), Gf.Vec3d(*north), 1e-6)
            assert all(camera.frustum.Intersects(Gf.Vec3d(x,y,18)) for x in (x0,x1) for y in (y0,y1))
        orbit = bridge.navigation.execute({"orbit_x": 20})
        assert orbit["map_heading_deg"] == pytest.approx(-4.4, abs=1e-5)
        assert orbit["target_m"] == pytest.approx(view["look_at_m"])
        with pytest.raises(ValueError, match="所选堆场"):
            bridge._focus_map_device(panel, {"yard_id": "unmapped"})
    finally:
        runtime.close()


def test_waigaoqiao_map_device_zoom_keeps_the_view_at_port_wide_scale():
    pytest.importorskip("pxr")
    from types import SimpleNamespace
    from pxr import Gf, Usd, UsdGeom
    from rtg_viewport_only_livestream import authored_start_camera
    from smartport.agent_panel.scene_runtime import SceneRuntime
    from smartport.agent_panel.viewport_navigation import CAMERA_PATH, map_camera_state
    from smartport.agent_panel.web_bridge import AgentWebBridge

    stage = Usd.Stage.Open(str(ROOT / "outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda"))
    overview = authored_start_camera(stage)
    viewport = SimpleNamespace(camera_path=overview, time=Usd.TimeCode.Default(),
                               get_texture_resolution=lambda: (1920, 1080))
    bridge = AgentWebBridge()
    bridge.navigation._context = lambda: (stage, viewport)
    runtime = SceneRuntime(ROOT)
    panel = SimpleNamespace(_runtime=runtime)
    overview_width = map_camera_state(stage, viewport)["map_camera"]["span_m"][0]
    original = stage.GetRootLayer().ExportToString()
    try:
        for selection in ({"id": "/World/RTG_06"}, {"id": "/World/ImportedCranes/STS_01"},
                          {"id": "/World/ParkedYardTrucks/Group1_Bay01"}, {"yard_id": "1C"}):
            bridge._focus_map_device(panel, selection)
            detail = bridge.navigation.execute({"orbit_x": 31, "orbit_y": -17, "pan_x": 22, "pan_y": -11})
            initial_width = detail["map_camera"]["span_m"][0]
            assert initial_width < overview_width * .5
            initial_target = Gf.Vec3d(*detail["target_m"])
            direction = (Gf.Vec3d(*detail["eye_m"]) - initial_target).GetNormalized()
            camera = UsdGeom.Camera.Get(stage, CAMERA_PATH)
            initial_window = camera.GetCamera().frustum.GetWindow()
            previous = detail
            for _ in range(90):
                view = bridge.navigation.execute({"zoom": -1.2})
                assert str(viewport.camera_path) == CAMERA_PATH
                assert view["focus_path"] == detail["focus_path"]
                assert view["target_m"] == pytest.approx(detail["target_m"])
                assert view["map_heading_deg"] == pytest.approx(detail["map_heading_deg"])
                assert view["map_camera"]["pitch_deg"] == pytest.approx(detail["map_camera"]["pitch_deg"])
                view_direction = (Gf.Vec3d(*view["eye_m"]) - initial_target).GetNormalized()
                assert Gf.IsClose(view_direction, direction, 1e-8)
                assert view["map_camera"]["span_m"][0] >= previous["map_camera"]["span_m"][0] - 1e-5
                if view["distance_m"] == previous["distance_m"]:
                    break
                previous = view
            assert view["map_camera"]["span_m"][0] >= overview_width, selection
            assert camera.GetCamera().frustum.GetWindow() == initial_window

            moved = bridge.navigation.execute({"orbit_x": 10, "zoom": 1.2})
            assert moved["map_heading_deg"] != view["map_heading_deg"]
            assert moved["map_camera"]["span_m"][0] < view["map_camera"]["span_m"][0]
        assert stage.GetRootLayer().ExportToString() == original
    finally:
        runtime.close()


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
        return {device["id"]: device for device in devices if device["id"] in expected}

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


def test_extended_yards_form_a_continuous_row_and_keep_unique_stock():
    pytest.importorskip("pxr")
    from pxr import Usd, UsdGeom, UsdShade
    from build_yard_extension import ORIGINAL_PAVEMENT
    from yard_coordinate_mapping import YARD_COLUMN_CENTERS_X, YARD_COLUMN_SPACING_X_M
    from yard_extension_layout import DECK_END_X, EXTENSION_ROOT, EXTENSION_YARDS, PARKING_SHIFT_X
    from yard_extension_layout import PUBLIC_AREA_ROOT, PUBLIC_AREA_X_RANGE, PUBLIC_AREA_Y_RANGE
    from yard_inventory_loader import PORT_DEMO_YARDS_ROOT
    from rtg_transfer_motion import rtg_path

    stage = Usd.Stage.Open(str(ROOT / "omniverse/scenes/smart_port.usda"))
    time = Usd.TimeCode.Default()
    snapshot = device_map_state(stage, time)
    devices = {device["yard"]: device for device in snapshot["devices"] if device["kind"] == "rtg"}
    assert set(devices) == set(range(1, 25))
    centers = [max(YARD_COLUMN_CENTERS_X), *EXTENSION_YARDS.values()]
    assert all(right - left == YARD_COLUMN_SPACING_X_M for left, right in zip(centers, centers[1:]))
    assert snapshot["map"]["control_center"] == map_coordinates(138 + PARKING_SHIFT_X, 470)
    original = stage.GetPrimAtPath(ORIGINAL_PAVEMENT)
    extension = stage.GetPrimAtPath("/World/PortYardExtension/Pavement")
    original_material = UsdShade.MaterialBindingAPI(original).ComputeBoundMaterial()[0]
    extension_material = UsdShade.MaterialBindingAPI(extension).ComputeBoundMaterial()[0]
    assert original_material and extension_material
    assert original_material.GetPath() == extension_material.GetPath()
    old_extent = UsdGeom.Mesh(original).GetExtentAttr().Get()
    new_extent = UsdGeom.Mesh(extension).GetExtentAttr().Get()
    assert old_extent[1][0] == new_extent[0][0]
    assert old_extent[1][2] == new_extent[0][2]
    ids = set()
    cache = UsdGeom.BBoxCache(time, ["default", "render"])
    public_area = stage.GetPrimAtPath(PUBLIC_AREA_ROOT)
    public_bounds = cache.ComputeWorldBound(public_area).ComputeAlignedRange()
    lo, hi = public_bounds.GetMin(), public_bounds.GetMax()
    assert PUBLIC_AREA_X_RANGE[0] <= lo[0] < hi[0] <= PUBLIC_AREA_X_RANGE[1]
    assert PUBLIC_AREA_Y_RANGE[0] <= lo[1] < hi[1] <= PUBLIC_AREA_Y_RANGE[1]
    assert not stage.GetPrimAtPath(f"{EXTENSION_ROOT}/TruckParking")
    assert not stage.GetPrimAtPath(f"{EXTENSION_ROOT}/PublicParkingLines")
    assert any(region["kind"] == "public" for region in snapshot["map"]["regions"])
    assert not stage.GetPrimAtPath(f"{EXTENSION_ROOT}/WhiteTrafficLines")
    arrows = UsdGeom.Mesh.Get(stage, f"{EXTENSION_ROOT}/YardWorkLaneArrows")
    assert max(point[1] for point in arrows.GetPointsAttr().Get()) < lo[1]
    markings = stage.GetPrimAtPath(f"{EXTENSION_ROOT}/BayMarkings")
    assert markings.GetChild("SMART_PORT_RTG_TIRE_TRACK_YELLOW_SOLID")
    assert markings.GetChild("SMART_PORT_CLEAN_BAY_MARKINGS")
    assert markings.GetChild("SMART_PORT_CLEAN_BAY_NUMBER_DIGITS")
    forecourt = stage.GetPrimAtPath("/World/PortServiceAreas/ControlCenter")
    assert cache.ComputeWorldBound(forecourt).ComputeAlignedRange().GetMin()[0] > hi[0]
    for yard, x in EXTENSION_YARDS.items():
        crane = stage.GetPrimAtPath(rtg_path(yard))
        device = devices[yard]
        assert crane.IsInstance() and device["visible"]
        assert device_for_hit(stage, device["view_path"], time) == device
        assert max(YARD_COLUMN_CENTERS_X) < x < DECK_END_X
        assert snapshot["map"]["bounds"]["sw"]["latitude"] < device["position"]["latitude"]
        root = stage.GetPrimAtPath(f"{PORT_DEMO_YARDS_ROOT}/Yard_{yard:02d}")
        assert cache.ComputeWorldBound(root).ComputeAlignedRange().GetMax()[1] < lo[1] - 4.
        inventory = [prim.GetAttribute("live:containerId").Get() for prim in Usd.PrimRange(root)
                     if prim.HasAttribute("live:containerId")]
        assert inventory and len(set(inventory)) == len(inventory) and not ids.intersection(inventory)
        ids.update(inventory)

    trucks = [device for device in snapshot["devices"] if device["kind"] == "truck"]
    assert {device["name"] for device in trucks} == {f"{number:02d} 号集卡" for number in range(1, 27)}
    assert len(trucks) == 26
    for device in trucks:
        assert device_for_hit(stage, device["id"], time) == device


def test_compact_aiv_parking_composes_24_labeled_vehicles_inside_the_markings():
    pytest.importorskip("pxr")
    from pxr import Usd, UsdGeom

    stage = Usd.Stage.Open(str(ROOT / "omniverse/scenes/smart_port.usda"))
    fleet = stage.GetPrimAtPath("/World/ParkedYardTrucks")
    pavement = stage.GetPrimAtPath("/World/AIVParkingLabels")
    roof = stage.GetPrimAtPath("/World/ParkedTruckNumbers")
    traffic = "/World/SMART_PORT_QUAY_YARD_TRAFFIC_LAYOUT/SMART_PORT_QUAY_YARD_TRAFFIC_"
    stripes = UsdGeom.Mesh.Get(stage, traffic + "YELLOW_WAITING_BAYS")
    transforms = UsdGeom.XformCache()
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
    transform = transforms.GetLocalToWorldTransform(stripes.GetPrim())
    stripe_points = [transform.Transform(point) for point in stripes.GetPointsAttr().Get()]
    roof_labels = {label.GetAttribute("vehicle:number").Get(): label for label in roof.GetChildren()}

    assert fleet.GetAttribute("parking:vehicleCount").Get() == 24
    assert len(fleet.GetChildren()) == len(pavement.GetChildren()) == len(roof_labels) == 24
    assert list(stripes.GetFaceVertexCountsAttr().Get()) == [4] * 96
    for index in range(24):
        row, bay = divmod(index, 12)
        number = f"AIV {index + 1}"
        truck = fleet.GetChild(f"Group{row + 1}_Bay{bay + 1:02d}")
        assert truck.IsInstance() and truck.GetDisplayName() == number
        assert truck.GetAttribute("vehicle:aivId").Get() == number

        outline = stripe_points[index * 16:(index + 1) * 16]
        x_min, x_max = (limit(point[0] for point in outline) for limit in (min, max))
        y_min, y_max = (limit(point[1] for point in outline) for limit in (min, max))
        assert (x_min, x_max) == pytest.approx((465., 483.))
        assert y_max - y_min == pytest.approx(4., abs=2e-5)
        center_y = (y_min + y_max) / 2
        assert center_y == pytest.approx((67.2, 162.2)[row] + bay * 4.4)
        truck_box = bounds.ComputeWorldBound(truck).ComputeAlignedRange()
        assert truck_box.GetMidpoint()[1] == pytest.approx(center_y)
        assert y_min + .22 < truck_box.GetMin()[1] < truck_box.GetMax()[1] < y_max - .22

        roof_label = roof_labels[number].GetChild("Digits")
        floor_label = pavement.GetChild(f"AIV_{index + 1:02d}")
        for label in (roof_label, floor_label):
            assert label.GetAttribute("vehicle:number").Get() == number
            assert UsdGeom.Mesh(label).GetPointsAttr().Get()
        assert transforms.GetLocalToWorldTransform(roof_label) == transforms.GetLocalToWorldTransform(truck)
        floor_box = bounds.ComputeWorldBound(floor_label).ComputeAlignedRange()
        assert truck_box.GetMax()[0] < floor_box.GetMin()[0] < floor_box.GetMax()[0] < x_max - .22
        assert y_min + .22 < floor_box.GetMin()[1] < floor_box.GetMax()[1] < y_max - .22


def test_waterfront_trucks_are_empty_and_appear_on_map_as_21_to_26():
    pytest.importorskip("pxr")
    from pxr import Usd, UsdGeom
    from smartport.agent_panel.scene_runtime import SceneRuntime

    stage = Usd.Stage.Open(str(ROOT / "omniverse/scenes/smart_port.usda"))
    time = Usd.TimeCode.Default()
    prefix = "/World/WaterfrontCadTrucks/Truck_"
    devices = {d["id"]: d for d in device_map_state(stage, time)["devices"] if d["id"].startswith(prefix)}
    assert len(devices) == 6
    transforms = UsdGeom.XformCache(time)
    body_prototypes = set()
    for number in range(21, 27):
        path = prefix + str(number)
        truck = stage.GetPrimAtPath(path)
        assert truck.GetAttribute("vehicle:number").Get() == str(number)
        body = truck.GetChild("Body")
        assert body.IsInstance()
        body_prototypes.add(body.GetPrototype().GetPath())
        for component in ("tn__201_w43Yhf5YgNduS", "tn__202_w43Yhf5YgNduS"):
            box = stage.GetPrimAtPath(path + "/Body/truck/tn__aaa0ab9/" + component)
            assert box and UsdGeom.Imageable(box).ComputeVisibility() == UsdGeom.Tokens.invisible
        device = devices[path]
        assert device["name"] == f"{number} 号集卡"
        from yard_extension_layout import PARKING_SHIFT_X
        expected = map_coordinates(138 + PARKING_SHIFT_X, 298.5 + (number - 21) * 7)
        assert device["position"]["longitude"] == pytest.approx(expected["longitude"], abs=1e-9)
        assert device["position"]["latitude"] == pytest.approx(expected["latitude"], abs=1e-9)
        assert device_for_hit(stage, path + "/Body/truck/tn__aaa0ab9", time) == device
        for panel in ("Roof", "LeftDoor", "RightDoor"):
            paint = UsdGeom.Mesh.Get(stage, path + "/Paint/" + panel)
            assert paint.GetPointsAttr().Get()
            assert paint.GetPrim().GetAttribute("vehicle:number").Get() == str(number)
            assert paint.ComputeVisibility() == UsdGeom.Tokens.inherited
            assert transforms.GetLocalToWorldTransform(paint.GetPrim()) == transforms.GetLocalToWorldTransform(truck)
            assert device_for_hit(stage, str(paint.GetPath()), time) == device
    assert len(body_prototypes) == 1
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
        assembly = truck.GetChild("Body").GetChild("truck").GetChild("tn__aaa0ab9")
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
        assert len(cranes) == 16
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
