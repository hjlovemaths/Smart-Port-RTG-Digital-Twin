"""Exercise whole-port dispatch with the real composed simulator scene."""

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "omniverse/scripts"), str(ROOT / "services"),
               str(ROOT / "omniverse/extensions/smartport.agent_panel")]


class PortDispatchTests(unittest.TestCase):
    def setUp(self):
        try:
            from pxr import Usd
        except ImportError:
            self.skipTest("Requires the Kit USD runtime")
        from iecs_launch import launch
        from smartport.agent_panel.scene_runtime import SceneRuntime

        self.stage = Usd.Stage.Open(str(ROOT / "omniverse/scenes/smart_port.usda"))
        self.layers = list(self.stage.GetSessionLayer().subLayerPaths)
        self.runtime = launch(stage=self.stage, port=None, with_ui=False,
                              subscribe=False, db_path=":memory:")
        self.addCleanup(self.runtime.close)
        self.engine = self.runtime.engine
        self.owner = SceneRuntime(ROOT)
        self.owner.bind(self.stage)

    def command(self, action, **options):
        from smartport.agent_panel.agent_api import validate_tool_arguments
        from smartport.agent_panel.project_interfaces import _iecs

        args = validate_tool_arguments("control_iecs", {"action": action, **options})
        return _iecs(self.owner, args, web=True)

    def finish(self):
        self.assertTrue(self.runtime.check_scene()["ok"], self.runtime.scene_report)
        self.engine.control("speed", 20)
        for tick in range(1500):
            self.engine.tick(.125)
            if tick % 20 == 0:
                self.runtime.apply_scene()
            if all(order["status"] == "completed" for order in self.engine.orders.values()):
                break
        self.runtime.apply_scene()
        self.assertTrue(all(order["status"] == "completed" for order in self.engine.orders.values()),
                        [(o["id"], o["step"], o["wait_reason"]) for o in self.engine.orders.values()])
        self.assertTrue(self.runtime.check_scene()["ok"], self.runtime.scene_report)
        self.assertFalse(self.engine.road_claims or self.engine.work_lanes or self.engine.equipment)

    def test_workbench_batch_uses_eight_rtgs_seven_sts_and_all_five_quay_lanes(self):
        from iecs_port import LEGACY_CRANES, YARD_OFFSETS, rtg_path
        from pxr import UsdGeom

        fleet = {yard: self.stage.GetPrimAtPath(rtg_path(yard)) for yard in YARD_OFFSETS}
        idle_visibility = {
            yard: UsdGeom.Tokens.inherited if yard in (1, 5, 6, 8) else UsdGeom.Tokens.invisible for yard in fleet
        }

        def visibility():
            return {yard: UsdGeom.Imageable(prim).ComputeVisibility() for yard, prim in fleet.items()}

        self.assertEqual(visibility(), idle_visibility)
        self.command("port_batch")
        self.assertEqual(visibility(), dict.fromkeys(fleet, UsdGeom.Tokens.inherited))
        self.assertEqual(set(self.runtime.port_rtgs), set(YARD_OFFSETS))
        self.assertEqual(set(self.runtime.port_sts), set(LEGACY_CRANES))
        self.assertTrue(all(truck["position"] == truck["home"] for truck in self.engine.vehicles.values()))
        orders = list(self.engine.orders.values())
        self.assertEqual(len(orders), 8)
        self.assertEqual(len(self.engine.vehicles), 26)
        self.assertEqual({o["source"]["lane"] for o in orders if o["flow"] == "unload"}, set(range(1, 6)))
        for order in orders:
            source = self.stage.GetPrimAtPath(order["source_prim"])
            self.assertFalse(source.HasAttribute("xformOp:transform:iecsShipPickup"))
        self.finish()
        self.assertEqual(set(self.runtime.port_rtgs), set(YARD_OFFSETS))
        self.assertEqual(set(self.runtime.port_sts), set(LEGACY_CRANES))
        cache = UsdGeom.XformCache()
        baseline = cache.GetLocalToWorldTransform(self.stage.GetPrimAtPath(rtg_path(5))).ExtractTranslation()[0]
        for yard, offset in YARD_OFFSETS.items():
            root = self.stage.GetPrimAtPath(rtg_path(yard))
            self.assertAlmostEqual(cache.GetLocalToWorldTransform(root).ExtractTranslation()[0] - baseline, offset)
        self.command("reset")
        self.assertEqual(visibility(), idle_visibility)
        self.assertFalse(self.runtime.port_active)
        self.runtime.close()
        self.assertEqual(list(self.stage.GetSessionLayer().subLayerPaths), self.layers)

    def test_gate_moves_loading_and_forty_foot_transfer_complete(self):
        self.command("submit", flow="transfer", port=True, source_yard=1, target_yard=8, size_ft=40)
        self.command("submit", flow="load", port=True, source_yard=4, crane="STS_07", lane=5)
        self.command("submit", flow="gate_in", port=True, target_yard=2)
        self.command("submit", flow="gate_out", port=True, source_yard=6)
        self.finish()
        self.assertEqual({order["flow"] for order in self.engine.orders.values()},
                         {"transfer", "load", "gate_in", "gate_out"})

    def test_full_port_plan_uses_all_equipment_and_the_fourth_vessel(self):
        from iecs_port import FULL_CRANES, PORT_YARD_OFFSETS, VESSELS, rtg_id, rtg_path
        from pxr import Usd, UsdGeom
        from rtg_transfer_motion import GANTRY_PATH, PRIMARY_ROOT

        cache = UsdGeom.XformCache(Usd.TimeCode(self.stage.GetStartTimeCode()))
        gantry_name = GANTRY_PATH.removeprefix(PRIMARY_ROOT)
        positions = [
            cache.GetLocalToWorldTransform(
                self.stage.GetPrimAtPath(rtg_path(number) + gantry_name)
            ).ExtractTranslation()[1]
            for number in range(6, 25)
        ]
        self.assertEqual(len({round(y, 3) for y in positions}), 19)
        self.assertTrue(all(0 < y < 496.30 for y in positions))
        ship = UsdGeom.Imageable.Get(self.stage, VESSELS["berth_04"])
        self.assertEqual(ship.ComputeVisibility(), UsdGeom.Tokens.inherited)
        bounds = UsdGeom.BBoxCache(cache.GetTime(), ["default", "render"])
        berth = bounds.ComputeWorldBound(ship.GetPrim()).ComputeAlignedRange()
        previous = bounds.ComputeWorldBound(self.stage.GetPrimAtPath(VESSELS["berth_02"])).ComputeAlignedRange()
        feeder = self.stage.GetPrimAtPath("/World/PortAndRTG/SMART_PORT_REMOTE_CARGO_SHIP_02")
        feeder_bounds = bounds.ComputeWorldBound(feeder).ComputeAlignedRange()
        self.assertGreater(berth.GetMin()[1] - previous.GetMax()[1], 5)
        self.assertGreater(berth.GetMin()[0] - feeder_bounds.GetMax()[0], 20)

        status = self.command("port_full")
        self.assertTrue(status["full_port_available"])
        orders = list(self.engine.orders.values())
        self.assertEqual(len(orders), 28)
        self.assertEqual(sum(o["flow"] == "transfer" for o in orders), 12)
        self.assertEqual({o["requested_vehicle"] for o in orders},
                         {f"ITT-{number:03d}" for number in range(1, 27)})
        self.assertEqual({o["source"]["equipment"] for o in orders if o["flow"] == "unload"},
                         set(FULL_CRANES))
        self.assertEqual({p["equipment"] for o in orders for p in (o["source"], o["target"])
                          if p["kind"] == "yard"}, {rtg_id(n) for n in PORT_YARD_OFFSETS})
        self.assertEqual({o["source"]["equipment"] for o in orders
                          if o["source"].get("vessel") == VESSELS["berth_04"]},
                         {"STS_13", "STS_14", "STS_15", "STS_16"})

        self.assertTrue(self.runtime.check_scene()["ok"], self.runtime.scene_report)
        self.engine.control("speed", 20)
        self.engine.tick(.05)
        self.assertTrue(any(order["status"] == "running" for order in orders))
        self.command("submit", flow="transfer", port=True, source_yard=1, target_yard=24,
                     truck_number=1)
        manual_order = list(self.engine.orders.values())[-1]
        self.assertEqual(len(self.engine.orders), 29)
        self.assertEqual(manual_order["status"], "queued")

        max_moving_trucks = 0
        for tick in range(1, 10_000):
            before = {vid: truck["position"] for vid, truck in self.engine.vehicles.items()}
            self.engine.tick(.05)
            moving = sum(order["status"] == "running"
                         and self.engine.vehicles[order["vehicle"]]["position"] != before[order["vehicle"]]
                         for order in orders)
            max_moving_trucks = max(max_moving_trucks, moving)
            if tick % 20 == 0:
                self.runtime.apply_scene(incremental=True)
            if all(order["status"] == "completed" for order in self.engine.orders.values()):
                break

        self.runtime.apply_scene()
        pending = [(o["id"], o["step"], o["wait_reason"]) for o in self.engine.orders.values()
                   if o["status"] != "completed"]
        self.assertFalse(pending, pending)
        batch_completed_at = max(order["completed_at"] for order in orders)
        self.assertLess(batch_completed_at, 8_000)
        self.assertGreaterEqual(manual_order["started_at"], batch_completed_at)
        self.assertGreater(max_moving_trucks, 1)
        collision_waits = self.engine.db.execute(
            "SELECT payload FROM events WHERE kind = 'wait_started' AND payload LIKE '%Collision wait:%'"
        ).fetchall()
        self.assertFalse(collision_waits, collision_waits)
        self.assertEqual(manual_order["vehicle"], "ITT-001")
        self.assertTrue(all(self.engine.containers[o["container"]]["location"] == o["target"]["id"]
                            for o in self.engine.orders.values()))
        self.assertTrue(all(truck["position"] == truck["home"] and truck["status"] == "idle"
                            and truck["load"] is None for truck in self.engine.vehicles.values()))
        self.assertFalse(self.engine.road_claims or self.engine.planned_roads or self.engine.port_roads
                         or self.engine.work_lanes or self.engine.equipment or self.engine.reserved)
        self.assertTrue(self.runtime.check_scene()["ok"], self.runtime.scene_report)

    def test_rtg06_wire_ropes_reach_cad_trolley_and_follow_fixed_sheaves(self):
        from pxr import Gf, Usd, UsdGeom
        from build_rtg06_cad import HOIST, ROPES, RTG
        from rtg_transfer_motion import VisualRTG, YARD_OFFSETS

        rope = UsdGeom.BasisCurves.Get(self.stage, ROPES)
        self.assertEqual(list(rope.GetCurveVertexCountsAttr().Get()), [2] * 8)
        hoist_cad = self.stage.GetPrimAtPath(HOIST.AppendChild("CadModel"))
        sheaves = {p.GetDisplayName(): p for p in hoist_cad.GetChildren()}

        def anchors():
            matrix = UsdGeom.XformCache().GetLocalToWorldTransform(rope.GetPrim())
            return [matrix.Transform(Gf.Vec3d(p)) for p in rope.GetPointsAttr().Get()]

        before = anchors()
        cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
        for index, name in enumerate(("输入7", "输入8", "输入9", "输入10")):
            box = cache.ComputeWorldBound(sheaves[name]).ComputeAlignedRange()
            center = box.GetMidpoint()
            for strand in range(2):
                point = index * 4 + strand * 2
                upper, lower = before[point:point + 2]
                self.assertAlmostEqual(upper[2], 13.21, delta=.02)
                self.assertAlmostEqual(lower[2], center[2], delta=.002)
                self.assertAlmostEqual(lower[1], center[1], delta=.002)
                self.assertAlmostEqual(abs(lower[0] - center[0]), box.GetSize()[0] / 2, delta=.015)
                self.assertLess(Gf.Vec2d(*(upper - lower)[:2]).GetLength(), .01)

        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
            motion = VisualRTG(self.stage, 20, root=str(RTG), x_offset=YARD_OFFSETS[6])
            try:
                self.assertTrue(motion.tick_spreader(5))
                for actual, expected in zip(anchors(), before):
                    self.assertLess((actual - expected).GetLength(), 1e-4)
                motion.command(motion.contact() + Gf.Vec3d(1, 6, -.75))
                self.assertTrue(motion.tick(30))
                for index, (actual, initial) in enumerate(zip(anchors(), before)):
                    travel = Gf.Vec3d(1, 6, -.75 if index % 2 else 0)
                    self.assertLess((actual - initial - travel).GetLength(), 1e-4)
            finally:
                motion.close()

    def test_selected_waterfront_trucks_carry_both_box_sizes_and_return(self):
        from pxr import UsdGeom

        self.command("submit", flow="transfer", source_yard=1, target_yard=2, size_ft=40, truck_number=21)
        self.command("submit", flow="unload", target_yard=3, crane="STS_01", size_ft=20, truck_number=26)
        self.command("submit", flow="load", source_yard=4, crane="STS_07", size_ft=20, truck_number=23)
        original = {}
        for number in range(21, 27):
            identity = f"ITT-{number:03d}"
            prim = self.stage.GetPrimAtPath(self.runtime.vehicle_path(identity))
            original[identity] = UsdGeom.XformCache().GetLocalToWorldTransform(prim)
        self.engine.control("speed", 20)
        carried = set()
        for _ in range(1600):
            self.engine.tick(.125)
            for order in self.engine.orders.values():
                if order["step"] != 2 or order["id"] in carried:
                    continue
                self.assertEqual(order["vehicle"], order["requested_vehicle"])
                vehicle = self.engine.vehicles[order["vehicle"]]
                cargo = self.engine.containers[order["container"]]
                height = self.runtime.pickups[order["id"]].height
                self.assertEqual(vehicle["load"], cargo["id"])
                self.assertAlmostEqual(cargo["position"][2] - height/2, vehicle["deck_z"])
                self.runtime.apply_scene()
                prim = self.stage.GetPrimAtPath(self.runtime.vehicle_path(vehicle["id"]))
                anchor = UsdGeom.XformCache().GetLocalToWorldTransform(prim).Transform(
                    prim.GetAttribute("vehicle:mapAnchor").Get())
                self.assertAlmostEqual(anchor[0], vehicle["position"][0])
                self.assertAlmostEqual(anchor[1], vehicle["position"][1])
                carried.add(order["id"])
            if all(order["status"] == "completed" for order in self.engine.orders.values()):
                break
        self.assertEqual(len(carried), 3)
        self.runtime.apply_scene()
        self.finish()
        for identity, matrix in original.items():
            prim = self.stage.GetPrimAtPath(self.runtime.vehicle_path(identity))
            self.assertEqual(UsdGeom.XformCache().GetLocalToWorldTransform(prim), matrix)

    def test_third_berth_simulation_uses_all_four_cad_cranes(self):
        from iecs_port import VESSELS
        from pxr import Sdf, Usd, UsdGeom
        from smartport.agent_panel.imported_sts import Controller
        from unittest.mock import patch

        berth = next(v for v in self.runtime.cached["port_vessels"] if v["id"] == "berth_03")
        cranes = [f"STS_{number:02d}" for number in range(8, 12)]
        self.assertEqual(berth["cranes"], cranes)
        cache = UsdGeom.BBoxCache(0, ["default", "render"])
        hulls = [cache.ComputeWorldBound(self.stage.GetPrimAtPath(VESSELS[key] + "/Hull")).ComputeAlignedRange()
                 for key in ("berth_01", "berth_03", "berth_02")]
        self.assertTrue(all(right.GetMin()[1]-left.GetMax()[1] > 7 for left, right in zip(hulls, hulls[1:])))
        second = VESSELS["berth_02"]
        cargo = next(p for p in Usd.PrimRange(self.stage.GetPrimAtPath(second + "/DemoCargo"))
                     if p.HasAttribute("ship:location"))
        counterpart = str(cargo.GetPath()).replace(second, berth["path"], 1)
        layer = Sdf.Layer.CreateAnonymous()
        self.stage.GetSessionLayer().subLayerPaths.insert(0, layer.identifier)
        with Usd.EditContext(self.stage, layer):
            UsdGeom.Imageable(cargo).MakeInvisible()
            self.assertNotEqual(UsdGeom.Imageable.Get(self.stage, counterpart).ComputeVisibility(), "invisible")
        self.stage.GetSessionLayer().subLayerPaths.remove(layer.identifier)
        for index, crane in enumerate(cranes, 1):
            fields = {"flow": "load", "source_yard": index} if index == 4 else {"flow": "unload", "target_yard": index}
            self.command("submit", port=True, vessel="berth_03", crane=crane, **fields)
        for order in self.engine.orders.values():
            quay = order["target"] if order["flow"] == "load" else order["source"]
            self.assertEqual(quay["vessel"], berth["path"])
        guide_commands = {crane: [] for crane in cranes}
        set_lock = Controller.set_spreader_lock

        def record_lock(controller, locked):
            self.assertEqual(controller.guide_angle, 0 if locked else 90)
            guide_commands[controller.root.GetName()].append(locked)
            set_lock(controller, locked)

        with patch.object(Controller, "set_spreader_lock", record_lock):
            self.finish()
        self.assertEqual(set(self.runtime.port_sts), set(cranes))
        self.assertTrue(all(actions == [True, False] for actions in guide_commands.values()))
        self.assertTrue(all(controller.guide_angle == 0 for controller in self.runtime.port_sts.values()))

    def test_cad_crane_dispatches_forty_foot_ship_stock_at_portal_clearance(self):
        from iecs_port import PortPlanner, VESSELS
        from iecs_ship_pickup import CAD_TRANSIT_Z
        from pxr import Gf, Sdf, Usd, UsdGeom
        from smartport.agent_panel.imported_sts import Controller

        planner = PortPlanner(self.stage, self.engine)
        source, _, _, _ = planner.quay_slot("STS_08", 20)
        fixture = Sdf.Layer.CreateAnonymous("forty_foot_stock.usda")
        self.stage.GetSessionLayer().subLayerPaths.append(fixture.identifier)
        with Usd.EditContext(self.stage, fixture):
            box = UsdGeom.Cube.Define(
                self.stage, VESSELS["berth_03"] + "/DemoCargo/FortyFootStock"
            )
            box.CreateSizeAttr(1)
            box.SetResetXformStack(True)
            box.AddTranslateOp().Set(Gf.Vec3d(*source["point"]))
            box.AddScaleOp().Set(Gf.Vec3f(1.306287, 5.15, .904353))
            for name, kind, value in (
                ("ship:sizeFt", Sdf.ValueTypeNames.Int, 40),
                ("ship:zone", Sdf.ValueTypeNames.String, "D"),
                ("ship:bay", Sdf.ValueTypeNames.Int, 40),
                ("ship:row", Sdf.ValueTypeNames.Int, 0),
            ):
                box.GetPrim().CreateAttribute(name, kind, custom=True).Set(value)

        self.command("submit", port=True, flow="unload", crane="STS_08", target_yard=1, size_ft=40)
        order = next(iter(self.engine.orders.values()))
        self.assertEqual(order["source_prim"], str(box.GetPath()))
        self.finish()
        pickup = self.runtime.pickups[order["id"]]
        self.assertIsInstance(pickup.c, Controller)
        self.assertEqual(pickup.c.spreader_size_ft, 40)
        self.assertGreaterEqual(pickup.clear_z, CAD_TRANSIT_Z)
