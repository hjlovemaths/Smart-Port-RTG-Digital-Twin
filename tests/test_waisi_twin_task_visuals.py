"""Surveyed Twin task replay through the actual CAD and yard layers."""

from pathlib import Path
import math
import sys
from tempfile import TemporaryDirectory
from threading import Event
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pxr import Gf, Usd, UsdGeom, UsdShade


PROJECT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(PROJECT / "omniverse/scripts"), str(PROJECT / "omniverse/extensions/smartport.agent_panel")]

from waigaoqiao_iecs_routes import QUAY_ANGLE, _load_lanes
from port_equipment_labels import EquipmentLabels, FLEET_LABELS, MARKER
from waigaoqiao_kit_population import ROOT as STOCK_ROOT
from waigaoqiao_rtg220_live import PLC_GANTRY_ZERO_M
from waigaoqiao_rtg220_lock_fit import SHANK_SUBSET
from waigaoqiao_rtg220_panels import PANEL_ROOT, RTG220LivePanels
from waigaoqiao_rtg220_tasks import SWITCH_CARGO
from waigaoqiao_runtime import MAP_ROOT, surveyed_bay
from waigaoqiao_survey_spreader import corner_centers
from waigaoqiao_twin_driver import KEY, SurveyTwinDriver
from smartport.agent_panel.device_locations import device_for_hit
from webrtc_device_store import DeviceStore


class WaisiTwinTaskVisuals(unittest.TestCase):
    def setUp(self):
        self.stage = Usd.Stage.Open(str(PROJECT / "omniverse/scenes/waisi.usda"))
        with patch("port_shadow.PortShadowStore"):
            self.driver = SurveyTwinDriver(self.stage, "follow")
        self.addCleanup(self.driver.close)

    def receive(self, task, runinfo=None, **changes):
        pose = {
            "currentField": "3C", "currentBay": 47, "trolleyMeter": 8., "hoistMeter": 8.,
            "tool20f": 0, "tool40f": 0, "lockState": 0, "unlockState": 1, "plcStale": False,
            **changes,
        }
        if "bigcarElecDistance" not in pose:
            area = pose["currentField"]
            guide = self.driver.control.guides[area]
            _, _, center, _ = surveyed_bay(self.stage, f"{area}/{pose['currentBay']}")
            station = Gf.Dot(Gf.Vec3d(*center, 0.) - guide.origin, guide.along)
            pose["bigcarElecDistance"] = station + PLC_GANTRY_ZERO_M[area]
        self.driver.receive({"rtgName": "RTG_220", "pose": pose, "task": task, "runinfo": runinfo}, time.time())
        self.assertTrue(self.driver.applied, self.driver.error)
        self.assertIsNone(self.driver.task_visual_error)

    def ids(self):
        instancer = UsdGeom.PointInstancer.Get(self.stage, "/World/RTG220TaskVisuals/Bays/Yard_3C")
        return list(instancer.GetIdsAttr().Get())

    def drive(self):
        for _ in range(30):
            self.driver.task_visuals.tick(.25)

    def test_slow_shadow_write_keeps_only_the_latest_pending_position(self):
        started, release = Event(), Event()
        self.addCleanup(release.set)
        writes = []

        def write(payload):
            writes.append(payload["devices"][0]["axes_m"]["gantry"])
            started.set()
            release.wait(5)

        self.driver.shadow.apply_event.side_effect = write
        self.receive(None, currentBay=38, bigcarElecDistance=129.64)
        self.assertTrue(started.wait(3))
        self.receive(None, currentBay=38, bigcarElecDistance=129.82)
        self.receive(None, currentBay=38, bigcarElecDistance=129.97)
        self.assertAlmostEqual(self.driver.status()["gantry_station_m"], -25.751)
        self.assertEqual(writes, [129.64])
        release.set()
        self.driver.shadow_write[2].result(timeout=3)
        self.driver.shadow_next_at = 0.
        self.driver.advance(0.)
        self.driver.shadow_write[2].result(timeout=3)
        self.assertEqual(writes, [129.64, 129.97])

    def test_device_map_displays_the_raw_distance_as_the_model_moves_within_a_bay(self):
        with patch(f"builtins.{KEY}", self.driver, create=True):
            self.receive(None, currentBay=38, bigcarElecDistance=129.64)
            rig = self.driver.control.rig
            path = str(rig.GetPath())
            at = Usd.TimeCode.Default()
            device = device_for_hit(self.stage, path, at)
            self.assertEqual(device["axes"], {"gantry": 129.64, "trolley": 8., "hoist": 8.})
            station = rig.GetAttribute("smartPort:liveAxesM")
            self.assertAlmostEqual(station.Get()[0], -26.081)

            self.receive(None, currentBay=38, bigcarElecDistance=129.82)
            updated = device_for_hit(self.stage, path, at)
            self.assertEqual(updated["axes"]["gantry"], 129.82)
            self.assertNotEqual(updated["position"], device["position"])
            self.assertAlmostEqual(station.Get()[0], -25.901)
            self.assertEqual(self.driver.status()["applied_bay"], "3C/038")

            self.driver.last_at -= 10.
            self.assertNotIn("gantry", device_for_hit(self.stage, path, at)["axes"])

    def test_live_rig_and_girder_name_move_together_between_plc_samples(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        labels = EquipmentLabels(self.stage, DeviceStore(Path(folder.name) / "devices.sqlite3"))
        self.addCleanup(labels.close)
        labels.refresh()
        rig = self.driver.control.rig
        label = self.stage.GetPrimAtPath(f"{rig.GetPath()}/{MARKER}/GirderNames")
        self.assertTrue(label)
        self.assertFalse(self.stage.GetPrimAtPath(f"{FLEET_LABELS}/{rig.GetName()}"))
        pose = dict(currentField="3C", currentBay=38, bigcarElecDistance=129.64,
                    trolleyMeter=8., hoistMeter=8., lockState=0, unlockState=1)
        receiver = SimpleNamespace(latest_state={"rtgName": "RTG_220", "pose": pose},
                                   latest_state_at=time.time(), stop=lambda: None)
        self.driver.receiver = receiver
        self.driver.advance(0.)
        origin = UsdGeom.XformCache().GetLocalToWorldTransform(rig).ExtractTranslation()
        receiver.latest_state = {"rtgName": "RTG_220", "pose": dict(pose, bigcarElecDistance=129.94)}
        receiver.latest_state_at += .10
        self.driver.advance(0.)
        for expected in (.075, .150, .225, .300):
            self.driver.advance(.03)
            cache = UsdGeom.XformCache()
            rig_pose = cache.GetLocalToWorldTransform(rig)
            self.assertAlmostEqual((rig_pose.ExtractTranslation() - origin).GetLength(), expected, places=4)
            self.assertEqual(cache.GetLocalToWorldTransform(label), rig_pose)
            self.assertEqual(self.driver.status()["gantry_plc_m"], 129.94)

    def test_load_pickup_readings_align_with_the_truck_lane_center(self):
        for area, guide in self.driver.control.guides.items():
            with self.subTest(area=area):
                for reading in (.331, .48, .597, .629):
                    self.assertAlmostEqual(guide.trolley_x(reading), guide.truck_x)

    def test_both_live_spreader_sizes_insert_into_the_iso_openings(self):
        self.receive(None, trolleyMeter=.629, hoistMeter=4.042)
        control = self.driver.control
        mesh = UsdGeom.Mesh(control.spreader.GetChild("Body"))
        red = set(mesh.GetPrim().GetChild("rtg_spreader_twistlock_red").GetAttribute("indices").Get())
        shanks = mesh.GetPrim().GetChild(SHANK_SUBSET)
        self.assertTrue(shanks.GetAttribute("indices").Get())
        self.assertFalse(red.intersection(shanks.GetAttribute("indices").Get()))
        material, _ = UsdShade.MaterialBindingAPI(shanks).ComputeBoundMaterial()
        self.assertEqual(material.GetPrim().GetName(), "rtg_spreader_telescopic_inner_steel")
        indices = mesh.GetFaceVertexIndicesAttr().Get()
        corners = set()
        offset = 0
        for index, count in enumerate(mesh.GetFaceVertexCountsAttr().Get()):
            if index in red:
                corners.update(indices[offset:offset + count])
            offset += count
        for feet in (40, 20, 40):
            with self.subTest(feet=feet):
                control.set_spreader_size(feet)
                points = mesh.GetPointsAttr().Get()
                self.assertLess(max(points[index][2] for index in corners), control.datum[2] - .01)
                for center in corner_centers(feet):
                    expected = control.datum + center
                    nose = [points[index] for index in corners if points[index][2] < expected[2] - .003
                            and abs(points[index][0] - expected[0]) < .10
                            and abs(points[index][1] - expected[1]) < .15]
                    self.assertTrue(nose)
                    self.assertAlmostEqual(min(point[2] for point in nose), expected[2] - .057, places=4)
                    self.assertLessEqual(max(abs(point[0] - expected[0]) for point in nose), .0635 / 2)
                    self.assertLessEqual(max(abs(point[1] - expected[1]) for point in nose), .124 / 2)

    def test_measured_2c_and_4c_gantry_readings_move_the_rig_in_meters(self):
        for area, bay, first, station in (("2C", 82, 272.65, 116.927), ("4C", 27, 95.615, 19.584)):
            with self.subTest(area=area):
                self.receive(None, currentField=area, currentBay=bay, bigcarElecDistance=first)
                control = self.driver.control
                before = UsdGeom.XformCache().GetLocalToWorldTransform(control.rig).ExtractTranslation()
                self.assertAlmostEqual(control.axes.Get()[0], station)
                self.receive(None, currentField=area, currentBay=bay, bigcarElecDistance=first + .45)
                after = UsdGeom.XformCache().GetLocalToWorldTransform(control.rig).ExtractTranslation()
                self.assertAlmostEqual(Gf.Dot(after - before, control.guides[area].along), .45)

    def test_recorded_crossing_encoder_resets_join_both_neighboring_yards(self):
        for source, source_m, start_m, end_m, target, target_m in (
            ("3C", .02, 24.72, .01, "2C", 309.82),
            ("3C", 309.84, .03, 24.74, "4C", .05),
            ("4C", .05, 24.75, 0., "3C", 309.84),
        ):
            with self.subTest(source=source, target=target):
                def read(area, meters):
                    # The crossing and destination may still report the old bay.
                    self.receive(None, currentField=area, currentBay=1, bigcarElecDistance=meters)
                    return UsdGeom.XformCache().GetLocalToWorldTransform(self.driver.control.rig).ExtractTranslation()

                before = read(source, source_m)
                entering = read("CR", start_m)
                midway = read("CR", 12.375)
                leaving = read("CR", end_m)
                after = read(target, target_m)
                self.assertLess((entering - before).GetLength(), .04)
                self.assertLess((after - leaving).GetLength(), .04)
                self.assertLess((midway - (before + after) * .5).GetLength(), .04)
                self.assertGreater((after - before).GetLength(), 24.)

    def test_crossing_without_a_previous_yard_leaves_the_rig_in_place(self):
        control = self.driver.control
        with self.assertRaisesRegex(ValueError, "确定路段"):
            control.apply(dict(currentField="CR", currentBay=1, bigcarElecDistance=12.,
                               trolleyMeter=8., hoistMeter=8.))
        self.assertIsNone(control.layer)

    def test_reported_bay_map_uses_task_bay_and_rows_from_the_truck_lane(self):
        task = dict(taskId="replay-3C090", workType="UNLOAD", startPos="3C9031",
                    containerSize=40, bayMap="131401")
        self.receive(task, currentBay=66)

        instancer = UsdGeom.PointInstancer.Get(self.stage, "/World/RTG220TaskVisuals/Bays/Yard_3C")
        ids = self.ids()
        self.assertEqual(ids, [9011, 9021, 9022, 9023, 9031, 9041, 9042, 9043, 9044, 9061])
        guide = self.driver.control.guides["3C"]
        yard = self.stage.GetPrimAtPath(f"{MAP_ROOT}/Yard_3C")
        rows = yard.GetAttribute("iecs:stackRowCenters").Get()
        _, _, center, _ = surveyed_bay(self.stage, "3C/090")
        bay_station = Gf.Dot(Gf.Vec3d(*center, 0.), guide.along)
        transform = UsdGeom.XformCache().GetLocalToWorldTransform(instancer.GetPrim())
        for identity, position in zip(ids, instancer.GetPositionsAttr().Get()):
            point = transform.Transform(Gf.Vec3d(position))
            row = identity // 10 % 10
            self.assertAlmostEqual(Gf.Dot(point, guide.along), bay_station, places=4)
            self.assertAlmostEqual(Gf.Dot(point - rows[6 - row], guide.across), 0., places=4)

        self.receive(dict(task, bayMap="130401"), currentBay=90)
        self.assertEqual(self.ids(), [identity for identity in ids if identity != 9031])

    def test_truck_approaches_and_parks_facing_the_surveyed_lane_arrow(self):
        lanes, _ = _load_lanes()
        for area, bay in (("2C", 82), ("3C", 90), ("4C", 12)):
            with self.subTest(area=area):
                task = dict(taskId=area, workType="UNLOAD", startPos=f"{area}{bay:02d}31",
                            containerSize=40, bayMap="131401")
                self.receive(task, currentField=area, currentBay=bay)
                truck = self.driver.task_visuals.truck
                lane_id = self.stage.GetPrimAtPath(f"{MAP_ROOT}/Yard_{area}").GetAttribute("iecs:mappedLaneId").Get()
                start, end = lanes[lane_id].points[0], lanes[lane_id].points[-1]
                arrow = math.atan2(end[1] - start[1], end[0] - start[0]) + QUAY_ANGLE
                self.assertAlmostEqual(math.cos(truck.heading - arrow), 1., places=5)
                self.assertLess((truck.station - truck.dock) * truck.direction, 0.)
                self.assertGreater((truck.exit - truck.dock) * truck.direction, 0.)
                self.drive()
                self.assertEqual((truck.phase, truck.station), ("stopped", truck.dock))
                self.driver.task_visuals._remove_truck()

    def test_task_truck_number_stays_with_the_cab_and_uses_the_vehicle_type(self):
        task = dict(taskId="27653539", workType="LOAD", endPos="3C4114", containerSize=20, bayMap="340420")
        stale = {"message": "收到IECS任务指令[进箱],车号H999,ID27653540箱区图:340420"}
        self.receive(task, stale, currentBay=41)
        truck = self.driver.task_visuals.truck
        cab = truck.truck.GetChild("RTG_Model_Lane_Truck").GetChild("white_cab_body")
        shell = next(child for child in cab.GetChildren() if child.IsA(UsdGeom.Mesh))
        path = shell.GetPath().AppendChild("LiveVehicleNumber")
        self.assertFalse(self.stage.GetPrimAtPath(path))
        _, high = UsdGeom.Mesh(shell).GetExtentAttr().Get()

        roof_task = dict(task, carNo="H307", carType="ITK")
        self.receive(roof_task, stale, currentBay=41)
        mesh = UsdGeom.Mesh.Get(self.stage, path)
        self.assertEqual(mesh.GetPrim().GetAttribute("smartPort:label").Get(), "H307")
        self.assertTrue(all(point[1] > high[1] for point in mesh.GetPointsAttr().Get()))
        points = mesh.GetPointsAttr().Get()
        self.assertGreater(points[3][2], points[0][2])  # glyph tops face the cab nose (+Z)
        before = UsdGeom.XformCache().GetLocalToWorldTransform(mesh.GetPrim()).ExtractTranslation()
        truck.tick(.25)
        after = UsdGeom.XformCache().GetLocalToWorldTransform(mesh.GetPrim()).ExtractTranslation()
        self.assertGreater((after - before).GetLength(), 0.)

        # The real guidance packet has an abbreviated ITK detection followed by the OTK task plate.
        guide = {"message": "[引导算法]车号:776,车类型:ITK,箱类型:double_short,任务车号:沪AM776L,任务车类型:OTK"}
        self.receive(dict(task, carNo="沪AM776L"), guide, currentBay=41)
        self.assertIs(self.driver.task_visuals.truck, truck)
        self.assertEqual(mesh.GetPrim().GetAttribute("smartPort:label").Get(), "沪AM776L")
        self.assertEqual(truck.vehicle_label, ("沪AM776L", "OTK"))
        self.assertTrue(all(point[2] > high[2] for point in mesh.GetPointsAttr().Get()))
        texture = self.stage.GetPrimAtPath(str(path) + "_Material/Texture").GetAttribute("inputs:file").Get()
        self.assertTrue(Path(texture.path).is_file())

        numbered = dict(task, containerNo="TCNU1086961")
        self.receive(numbered, guide, currentBay=41)
        self.receive(task, guide, currentBay=41)
        stencil = truck.cargo.GetChild("Box").GetChild("ContainerNumber")
        self.assertEqual(stencil.GetAttribute("smartPort:label").Get(), "TCNU1086961")

    def test_short_box_uses_the_matching_front_or_rear_seat_and_lines_up_with_the_bay(self):
        front = dict(taskId="29533383", workType="UNLOAD", startPos="3C2362", bayMap="424432")
        message = {"message": "收到IECS任务指令[出箱],出箱位置(箱区贝排层):3C2362,车号H374,箱位置:前小箱,ID29533383箱区图:424432"}
        self.receive(None, message, currentBay=23)
        self.receive(front, {"message": "精停引导到位"}, currentBay=23)
        truck = self.driver.task_visuals.truck
        self.assertEqual(truck.slot, "front")
        self.assertGreater(truck.slot_forward, 2.5)
        self.drive()
        self.receive(front, currentBay=23, trolleyMeter=3.807, lockState=1, unlockState=0)
        self.receive(front, currentBay=23, trolleyMeter=.505)
        self.assertEqual(truck.carry, "truck")
        box = UsdGeom.XformCache().GetLocalToWorldTransform(truck.cargo).ExtractTranslation()
        self.assertAlmostEqual(Gf.Dot(box - truck.guide.origin, truck.guide.along), truck.bay_station, places=6)
        self.assertAlmostEqual(Gf.Dot(box - truck.deck(), truck.guide.along), truck.direction * truck.slot_forward)
        self.drive()

        rear = dict(taskId="29533335", workType="LOAD", endPos="3C4722", bayMap="124430")
        self.receive(rear, message)
        truck = self.driver.task_visuals.truck
        self.assertIsNone(truck.slot)
        self.receive(rear, {"message": "收到IECS任务指令[进箱],箱位置：后小箱，ID:29533335箱区图:124430"})
        self.assertIs(self.driver.task_visuals.truck, truck)
        self.assertEqual(truck.slot, "rear")
        self.assertLess(truck.slot_forward, -2.5)
        self.drive()
        box = UsdGeom.XformCache().GetLocalToWorldTransform(truck.cargo).ExtractTranslation()
        self.assertAlmostEqual(Gf.Dot(box - truck.guide.origin, truck.guide.along), truck.bay_station, places=6)

    def test_live_trolley_aligns_the_spreader_to_each_surveyed_stack_row(self):
        for area, bay, readings in (
            ("3C", 23, (3.84, 6.65, 9.39, 12.39, 15.13, 18.06)),
            ("4C", 12, (3.84, 6.44, 9.44, 12.22, 15.13, 17.96)),
        ):
            guide = self.driver.control.guides[area]
            yard = self.stage.GetPrimAtPath(f"{MAP_ROOT}/Yard_{area}")
            rows = yard.GetAttribute("iecs:stackRowCenters").Get()
            for index, (row, reading) in enumerate(zip(rows, readings)):
                with self.subTest(area=area, row=6-index):
                    self.receive(None, currentField=area, currentBay=bay, trolleyMeter=reading)
                    offset = Gf.Dot(self.driver.control.contact() - row, guide.across)
                    self.assertAlmostEqual(offset, 0., places=5)

    def test_widened_rows_keep_stock_and_live_twin_on_the_same_centres(self):
        for area, bay in (("2C", 82), ("3C", 90), ("4C", 12)):
            with self.subTest(area=area):
                yard = self.stage.GetPrimAtPath(f"{MAP_ROOT}/Yard_{area}")
                rows = yard.GetAttribute("iecs:stackRowCenters").Get()
                width = yard.GetAttribute("iecs:stackContainerWidthM").Get()
                for near, far in zip(rows, rows[1:]):
                    self.assertAlmostEqual((far - near).GetLength() - width, .38)

                task = dict(taskId=area, workType="SWITCH", startPos=f"{area}{bay:02d}31",
                            endPos=f"{area}{bay:02d}41", containerSize=40, bayMap="111111")
                self.receive(task, currentField=area, currentBay=bay)
                across = self.driver.control.guides[area].across
                cache = UsdGeom.XformCache()
                for root, physical_rows in ((f"{STOCK_ROOT}/Yards", rows),
                                            ("/World/RTG220TaskVisuals/Bays", tuple(reversed(rows)))):
                    stock = UsdGeom.PointInstancer.Get(self.stage, f"{root}/Yard_{area}")
                    transform = cache.GetLocalToWorldTransform(stock.GetPrim())
                    for identity, point in zip(stock.GetIdsAttr().Get(), stock.GetPositionsAttr().Get()):
                        expected = physical_rows[identity // 10 % 10 - 1]
                        world = transform.Transform(Gf.Vec3d(point))
                        self.assertAlmostEqual(Gf.Dot(world - expected, across), 0., places=5)

    def test_message_panels_close_on_completion_and_empty_task(self):
        panels = RTG220LivePanels(self.stage)
        self.addCleanup(panels.close)
        mode = dict(age_seconds=.1, state="current", workMode=1, is_current=True, label="自动模式")
        task = dict(taskId="test", workType="UNLOAD", startPos="3C9031", bayMap="131401")
        active = dict(task=task, runinfo={"message": "收到作业指令"})
        completed = dict(task=task, runinfo={"message": "本关任务完成 ID:test"})
        self.publish_panels(panels, mode, active)
        self.assertEqual(set(panels.labels), {"WorkMode", "Task", "RunInfo"})

        panels.sync(mode, completed)
        self.assertEqual(set(panels.labels), {"WorkMode", "Task"})
        panels.sync(mode, dict(completed, task=None))
        self.assertEqual(set(panels.labels), {"WorkMode"})

        for name in ("RunInfo", "Task"):
            prim = self.stage.GetPrimAtPath(f"{PANEL_ROOT}/{name}")
            self.assertEqual(UsdGeom.Imageable(prim).ComputeVisibility(), UsdGeom.Tokens.invisible)
        panels.sync(mode, active)
        self.assertEqual(set(panels.labels), {"WorkMode", "Task", "RunInfo"})

    def test_late_notice_texture_does_not_reopen_a_completed_task(self):
        panels = RTG220LivePanels(self.stage)
        self.addCleanup(panels.close)
        started, release = Event(), Event()
        self.addCleanup(release.set)
        mode = dict(age_seconds=.1, state="current", workMode=1, is_current=True, label="自动模式")
        task = {"taskId": "test"}
        active = dict(task=task, runinfo={"message": "收到作业指令"})
        completed = dict(task=task, runinfo={"message": "本关任务完成 ID:test"})

        def render(*args, **kwargs):
            started.set()
            return release.wait(5)

        with patch("waigaoqiao_rtg220_panels._render_floating_runinfo_bitmap", side_effect=render):
            panels.sync(mode, active)
            self.assertTrue(started.wait(3))
            panels.sync(mode, completed)
            release.set()
            self.publish_panels(panels, mode, completed)
        self.assertNotIn("RunInfo", panels.labels)
        self.assertFalse(self.stage.GetPrimAtPath(f"{PANEL_ROOT}/RunInfo"))

    def test_message_panels_keep_their_original_dimensions_as_the_camera_moves(self):
        panels = RTG220LivePanels(self.stage)
        self.addCleanup(panels.close)
        mode = dict(age_seconds=.1, state="current", workMode=1, is_current=True, label="自动模式")
        sample = dict(task={"taskId": "test"}, runinfo={"message": "收到作业指令"})
        for eye in (Gf.Vec3d(210., -170., 40.), Gf.Vec3d(415., -390., 130.)):
            with patch("waigaoqiao_rtg220_panels.active_viewport_camera_position", return_value=eye):
                self.publish_panels(panels, mode, sample)
            cache = UsdGeom.XformCache()
            for name, width, height in (("RunInfo", 13.6, 4.), ("Task", 12.6, 8.2)):
                mesh = UsdGeom.Mesh.Get(self.stage, f"{PANEL_ROOT}/{name}/Face")
                matrix = cache.GetLocalToWorldTransform(mesh.GetPrim())
                points = [matrix.Transform(Gf.Vec3d(point)) for point in mesh.GetPointsAttr().Get()]
                self.assertAlmostEqual((points[1] - points[0]).GetLength(), width, places=5)
                self.assertAlmostEqual((points[2] - points[1]).GetLength(), height, places=5)

    @staticmethod
    def publish_panels(panels, mode, sample):
        panels.sync(mode, sample)
        for _, _, future in tuple(panels.pending.values()):
            future.result(timeout=5)
        panels.sync(mode, sample)

    def test_unload_truck_carries_box_to_exit_without_respawning(self):
        task = dict(taskId="test-unload", workType="UNLOAD", startPos="3C04711",
                    containerSize=20, bayMap="120000")
        self.receive(task)
        visuals = self.driver.task_visuals
        self.assertEqual(visuals.control.size_ft, 20)
        self.assertEqual(self.ids(), [4711, 4721, 4722])
        self.assertEqual((visuals.truck.phase, visuals.truck.carry), ("approaching", ""))
        self.drive()
        self.assertEqual(visuals.truck.phase, "stopped")
        self.receive(task, lockState=1, unlockState=0)
        self.assertEqual(visuals.truck.carry, "spreader")
        self.assertEqual(self.ids(), [4721, 4722])
        self.receive(task, trolleyMeter=.48, hoistMeter=4.)
        self.assertEqual((visuals.truck.phase, visuals.truck.carry), ("leaving", "truck"))
        path = str(visuals.truck.truck.GetPath())
        self.drive()
        self.receive(task, trolleyMeter=.48)
        self.assertIsNone(visuals.truck)
        truck_layer = visuals.truck_layer
        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
            self.stage.OverridePrim(path).SetDisplayName("上一辆集卡")
        self.assertFalse(self.stage.GetPrimAtPath(path).IsDefined())
        self.receive(dict(task, taskId="next-unload"))
        self.assertIs(visuals.truck_layer, truck_layer)
        self.assertTrue(self.stage.GetPrimAtPath(path).IsDefined())
        self.assertEqual(visuals.truck.key[0], "next-unload")

    def test_switch_replays_real_lock_transitions_and_keeps_the_landed_layout(self):
        task = dict(taskId="29535863", workType="SWITCH", startPos="3C2352", endPos="3C2362",
                    containerHeight=2.6, containerNo="HPCU2854663", bayMap="424421")
        self.receive(task, currentBay=23)
        self.assertIn(2352, self.ids())
        self.receive(task, currentBay=23, trolleyMeter=6.519, hoistMeter=5.184, unlockState=0)
        self.assertFalse(self.stage.GetPrimAtPath(SWITCH_CARGO))
        self.receive(task, currentBay=23, trolleyMeter=6.519, hoistMeter=5.184, lockState=1, unlockState=0)
        self.assertNotIn(2352, self.ids())
        self.assertEqual(self.stage.GetPrimAtPath(SWITCH_CARGO).GetDisplayName(), "HPCU2854663")
        stencil = self.stage.GetPrimAtPath(SWITCH_CARGO + "/Box/ContainerNumber")
        self.assertEqual(stencil.GetAttribute("smartPort:label").Get(), "HPCU2854663")

        self.receive(task, currentBay=23, trolleyMeter=4.5, hoistMeter=8., lockState=1, unlockState=0)
        cargo = self.stage.GetPrimAtPath(SWITCH_CARGO)
        floor = UsdGeom.XformCache().GetLocalToWorldTransform(cargo).ExtractTranslation()
        self.assertEqual(floor, self.driver.control.contact() - Gf.Vec3d(0., 0., 2.6))
        self.receive(task, currentBay=23, trolleyMeter=3.844, hoistMeter=5.196, unlockState=0)
        self.assertTrue(self.stage.GetPrimAtPath(SWITCH_CARGO))
        self.assertNotIn(2362, self.ids())
        self.receive(task, currentBay=23, trolleyMeter=3.844, hoistMeter=5.196)
        self.assertFalse(self.stage.GetPrimAtPath(SWITCH_CARGO))
        self.assertNotIn(2352, self.ids())
        self.assertIn(2362, self.ids())
        self.assertEqual(self.driver.task_visuals.stock.number(("3C", 23, 6, 2)), "HPCU2854663")

        self.receive(task, currentBay=23)
        self.receive(dict(task, operationState="COMPLETED"), currentBay=23)
        self.receive(None, currentBay=23)
        self.assertNotIn(2352, self.ids())
        self.assertEqual(self.ids().count(2362), 1)

    def test_cross_bay_switch_without_a_target_map_keeps_only_the_observed_landing(self):
        task = dict(taskId="switch", workType="SWITCH", startPos="3C4731", endPos="3C5141",
                    containerSize=20, bayMap="001000")
        self.receive(task, trolleyMeter=12.39, hoistMeter=2.6, lockState=1, unlockState=0)
        self.assertEqual(self.ids(), [])
        self.receive(task, currentBay=51, trolleyMeter=9.39, hoistMeter=2.6)
        self.assertEqual(self.ids(), [5141])

        next_task = dict(taskId="next", workType="SWITCH", startPos="3C5141", endPos="3C5151",
                         containerSize=20, bayMap="000100")
        self.receive(next_task, currentBay=51)
        self.assertEqual(self.ids().count(5141), 1)

    def test_load_updates_same_bay_and_switches_cad_length(self):
        short_task = dict(taskId="test-short", workType="LOAD", endPos="3C04711",
                          containerSize=20, bayMap="100000")
        self.receive(short_task)
        visuals = self.driver.task_visuals
        mesh = UsdGeom.Mesh(visuals.control.spreader.GetChild("Body"))
        short = mesh.GetExtentAttr().Get()
        long_task = dict(short_task, taskId="test-long", endPos="3C04812", containerSize=40, bayMap="110000")
        self.receive(long_task, currentBay=48, trolleyMeter=.48)
        self.assertEqual(visuals.control.size_ft, 40)
        long = mesh.GetExtentAttr().Get()
        self.assertGreater((long[1][1] - long[0][1]) - (short[1][1] - short[0][1]), 5.)
        self.assertEqual(self.ids(), [4811, 4821])
        truck = visuals.truck
        self.assertEqual(truck.carry, "truck")
        self.receive(dict(long_task, bayMap="300000"), currentBay=48, trolleyMeter=.48)
        self.assertIs(visuals.truck, truck)
        self.assertEqual(self.ids(), [4811, 4812, 4813])
        self.drive()
        self.receive(long_task, currentBay=48, trolleyMeter=.48, lockState=1, unlockState=0)
        self.assertEqual(truck.carry, "spreader")
        self.receive(dict(long_task, bayMap="210000"), currentBay=48, trolleyMeter=18.06)
        self.assertEqual((truck.phase, truck.carry), ("leaving", ""))
        self.driver.close()
        self.assertFalse(self.stage.GetPrimAtPath("/World/RTG220TaskVisuals"))

    def test_load_replays_real_unlock_and_keeps_the_target_box(self):
        task = dict(taskId="29537290", workType="LOAD", endPos="3C4114", containerSize=20,
                    containerHeight=2.6, containerNo="FTAU2423737", bayMap="340420")
        notice = {"message": "收到IECS任务指令[进箱],箱位置:前小箱,ID29537290箱区图:340420"}
        self.receive(task, notice, currentBay=41, trolleyMeter=.629, hoistMeter=4.042)
        self.drive()
        truck = self.driver.task_visuals.truck
        self.assertEqual(truck.carry, "truck")
        roof = truck.deck()[2] + truck.height
        self.receive(task, currentBay=41, trolleyMeter=.629, hoistMeter=4.042)
        self.assertAlmostEqual(self.driver.control.contact()[2], roof, places=6)
        self.assertAlmostEqual(self.driver.control.axes.Get()[2], 4.042)
        self.receive(task, currentBay=41, trolleyMeter=.629, hoistMeter=4.042, lockState=1, unlockState=0)
        self.assertEqual(truck.carry, "spreader")
        self.assertAlmostEqual(truck.cargo_floor[2], truck.deck()[2], places=6)
        self.receive(task, currentBay=41, trolleyMeter=.629, hoistMeter=4.8, lockState=1, unlockState=0)
        self.assertAlmostEqual(self.driver.control.contact()[2], truck.guide.origin[2] + 4.8, places=6)
        control = self.driver.control
        mesh = UsdGeom.Mesh(control.spreader.GetChild("Body"))
        red = set(mesh.GetPrim().GetChild("rtg_spreader_twistlock_red").GetAttribute("indices").Get())
        cache = UsdGeom.XformCache()
        into_box = (cache.GetLocalToWorldTransform(mesh.GetPrim())
                    * cache.GetLocalToWorldTransform(truck.cargo.GetChild("Box")).GetInverse())
        points, indices = mesh.GetPointsAttr().Get(), mesh.GetFaceVertexIndicesAttr().Get()
        roof_in_box = UsdGeom.Mesh(truck.cargo.GetChild("Box").GetChild("Model")).GetExtentAttr().Get()[1][2]
        start = 0
        for face, count in enumerate(mesh.GetFaceVertexCountsAttr().Get()):
            if face in red:
                for index in indices[start:start + count]:
                    self.assertLess(into_box.Transform(Gf.Vec3d(points[index]))[2], roof_in_box - .01)
            start += count
        self.receive(task, currentBay=41, trolleyMeter=17.961, hoistMeter=10.391, lockState=0, unlockState=0)
        self.assertEqual(truck.carry, "spreader")
        self.assertNotIn(4114, self.ids())
        self.receive(task, currentBay=41, trolleyMeter=17.958, hoistMeter=10.391)
        self.assertEqual(truck.carry, "")
        self.assertEqual(self.ids().count(4114), 1)
        self.receive(dict(task, operationState="COMPLETED"), currentBay=41, trolleyMeter=17.958)
        self.drive()
        self.receive(None, currentBay=41)
        self.assertEqual(self.ids().count(4114), 1)


if __name__ == "__main__":
    unittest.main()
