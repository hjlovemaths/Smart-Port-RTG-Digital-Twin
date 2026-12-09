"""Validate the independent 40-foot rehearsal slots on the surveyed ship."""
from collections import defaultdict
from itertools import combinations
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "omniverse/scripts"))


class WaigaoqiaoQuayUsdTests(unittest.TestCase):
    def test_ship_stock_matches_yard_iso_geometry_and_clears_working_slots(self):
        try:
            from pxr import Usd, UsdGeom
        except ImportError:
            self.skipTest("Requires the Kit USD runtime")
        from waigaoqiao_iecs_vehicles import quay_slots
        from waigaoqiao_kit_population import HEIGHT, WIDTH
        from waigaoqiao_sts_operations import MODELS, VESSEL
        from waigaoqiao_survey_spreader import CONTAINER_LENGTH

        stage = Usd.Stage.Open(str(ROOT / "outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda"))
        vessel = stage.GetPrimAtPath(VESSEL)
        time = Usd.TimeCode.Default()
        bounds = UsdGeom.BBoxCache(time, ["default", "render"])
        to_local = UsdGeom.XformCache(time).GetLocalToWorldTransform(vessel).GetInverse()
        floors = [to_local.Transform(point) for point in quay_slots(stage)]
        yard_sizes = {}
        for feet, length in CONTAINER_LENGTH.items():
            yard = stage.GetPrimAtPath(f"{MODELS}/C{feet}_faded_teal")
            yard_sizes[feet] = bounds.ComputeUntransformedBound(yard).ComputeAlignedRange().GetSize()
            self.assertLess(max(abs(a - b) for a, b in zip(yard_sizes[feet], (WIDTH, length, HEIGHT))), 1e-4)

        seen_sizes = set()
        stacks = defaultdict(list)
        for prim in Usd.PrimRange(vessel.GetChild("Model"), Usd.TraverseInstanceProxies()):
            feet = prim.GetAttribute("ship:sizeFt").Get()
            if feet not in yard_sizes or UsdGeom.Imageable(prim).ComputeVisibility() == UsdGeom.Tokens.invisible:
                continue
            seen_sizes.add(feet)
            render_path = prim.GetPath().AppendPath(prim.GetAttribute("ship:geometryPath").Get())
            mesh = stage.GetPrimAtPath(render_path)
            self.assertTrue(mesh.IsA(UsdGeom.Mesh), str(render_path))
            box = bounds.ComputeRelativeBound(mesh, vessel).ComputeAlignedRange()
            self.assertLess((box.GetSize() - yard_sizes[feet]).GetLength(), 1e-4, str(prim.GetPath()))
            tier = prim.GetAttribute("ship:tier").Get()
            row = prim.GetAttribute("ship:row").Get()
            bay = prim.GetAttribute("ship:bay").Get()
            row_index = row // 2 if row % 2 == 0 else -(row + 1) // 2
            self.assertAlmostEqual(box.GetMidpoint()[0], row_index * 2.55, places=4)
            if tier < 82:
                self.assertIn(tier, (12, 14, 16))
            stacks[(bay, row, tier >= 82)].append((tier, box.GetMin()[2]))
            lo, hi = box.GetMin(), box.GetMax()
            for floor in floors:
                self.assertFalse(
                    lo[0] < floor[0] + WIDTH / 2 and hi[0] > floor[0] - WIDTH / 2
                    and lo[1] < floor[1] + CONTAINER_LENGTH[40] / 2
                    and hi[1] > floor[1] - CONTAINER_LENGTH[40] / 2 and hi[2] > floor[2] + 1e-4,
                    str(prim.GetPath()),
                )

        self.assertEqual(seen_sizes, {20, 40})
        self.assertTrue(any(len(stack) == 3 for stack in stacks.values()))
        for stack in stacks.values():
            self.assertLessEqual(len(stack), 3)
            ordered = sorted(stack)
            for (lower, low_z), (upper, high_z) in zip(ordered, ordered[1:]):
                self.assertAlmostEqual(high_z - low_z, (upper - lower) / 2 * HEIGHT, places=4)

    def test_five_berth_slots_can_transfer_without_disturbing_other_boxes(self):
        try:
            from pxr import Gf, Sdf, Usd, UsdGeom
        except ImportError:
            self.skipTest("Requires the Kit USD runtime")
        from waigaoqiao_iecs_vehicles import SurveyFleet, SurveyQuay, quay_deck, quay_heading, quay_slots, world_floor
        from waigaoqiao_kit_population import WIDTH
        from waigaoqiao_sts_operations import CARGO_ROOT, VESSEL
        from waigaoqiao_survey_spreader import CONTAINER_LENGTH

        stage = Usd.Stage.Open(str(ROOT / "outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda"))
        vessel = stage.GetPrimAtPath(VESSEL)
        relative = UsdGeom.XformCache().GetLocalToWorldTransform(vessel).GetInverse()
        bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
        hatch = vessel.GetChild("Hatches").GetChild("Hatch_17_19")
        covers = [bounds.ComputeRelativeBound(hatch.GetChild(name), vessel).ComputeAlignedRange()
                  for name in ("Cover0", "Cover2")]
        width, length = WIDTH / 2, CONTAINER_LENGTH[40] / 2
        floors = quay_slots(stage)
        berth = relative.Transform(floors[0])
        stock = []
        for prim in Usd.PrimRange(vessel.GetChild("Model"), Usd.TraverseInstanceProxies()):
            if not prim.IsA(UsdGeom.Mesh) or UsdGeom.Imageable(prim).ComputeVisibility() == UsdGeom.Tokens.invisible:
                continue
            volume = bounds.ComputeRelativeBound(prim, vessel).ComputeAlignedRange()
            lo, hi = volume.GetMin(), volume.GetMax()
            if lo[1] < berth[1] + length and hi[1] > berth[1] - length and hi[2] > berth[2]:
                stock.append((lo, hi))
        self.assertEqual(len(floors), 5)
        for first, second in combinations(map(relative.Transform, floors), 2):
            self.assertGreater(abs(first[0] - second[0]), WIDTH)
        for floor in map(relative.Transform, floors):
            self.assertTrue(any(
                cover.GetMin()[0] <= floor[0] - width and floor[0] + width <= cover.GetMax()[0]
                and cover.GetMin()[1] <= floor[1] - length and floor[1] + length <= cover.GetMax()[1]
                and abs(cover.GetMax()[2] - floor[2]) < 1e-5 for cover in covers
            ), floor)

        session = stage.GetSessionLayer()
        initial_layers = list(session.subLayerPaths)
        layer = Sdf.Layer.CreateAnonymous("testWaigaoqiaoQuay.usda")
        session.subLayerPaths.insert(0, layer.identifier)
        fleet = SurveyFleet(stage, layer)
        quay = SurveyQuay(stage, layer, fleet)
        heading, deck = quay_heading(stage), quay_deck(stage)
        fleet.spawn("TestTruck01", deck, heading)
        cargo = [fleet.spawn_cargo(f"TestBox{index}", floor, heading) for index, floor in enumerate(floors)]

        def finish_move(box):
            for _ in range(600):
                finished = quay.advance(.5)
                floor = relative.Transform(world_floor(box))
                for lo, hi in stock:
                    if (lo[0] < floor[0] + width and hi[0] > floor[0] - width
                            and lo[1] < floor[1] + length and hi[1] > floor[1] - length):
                        self.assertGreaterEqual(floor[2], hi[2] + .01)
                if finished:
                    return
            self.fail("STS01 handoff did not complete")

        try:
            for box, floor in zip(cargo, floors):
                quay.begin(box, "TestTruck01", berth_floor=floor)
                finish_move(box)
                self.assertEqual(fleet.cargo("TestTruck01"), box)
                self.assertLess((world_floor(box) - deck).GetLength(), .001)
                quay.begin(box, "TestTruck01", loading=True, berth_floor=floor)
                finish_move(box)
                self.assertIsNone(fleet.cargo("TestTruck01"))
                for parked, destination in zip(cargo, floors):
                    self.assertLess((world_floor(parked) - destination).GetLength(), .001)
        finally:
            quay.close()
            fleet.close()
            session.subLayerPaths.remove(layer.identifier)
        self.assertEqual(list(session.subLayerPaths), initial_layers)
        practice = stage.GetPrimAtPath(f"{CARGO_ROOT}/ISO_40ft")
        self.assertEqual(UsdGeom.Imageable(practice).ComputeVisibility(), UsdGeom.Tokens.inherited)

    def test_all_surveyed_cad_cranes_handle_forty_foot_boxes_at_distinct_slots(self):
        try:
            from pxr import Sdf, Usd
        except ImportError:
            self.skipTest("Requires the Kit USD runtime")
        from smartport.agent_panel import imported_sts
        from waigaoqiao_iecs_vehicles import SurveyFleet, SurveyQuay, world_floor

        stage = Usd.Stage.Open(str(ROOT / "outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda"))
        layer = Sdf.Layer.CreateAnonymous("test_full_quay_handoffs.usda")
        session = stage.GetSessionLayer()
        session.subLayerPaths.insert(0, layer.identifier)
        fleet = SurveyFleet(stage, layer)
        claims = set()
        handoffs = []
        try:
            for crane in imported_sts.CRANES:
                count = 5 if crane in ("STS_01", "STS_08") else 1
                actor = SurveyQuay(stage, layer, fleet, crane=crane, slot_count=count)
                truck = f"TestTruck{crane[-2:]}"
                handoffs.append((actor, truck))
                self.assertEqual(len(actor.slots), count, crane)
                self.assertTrue(claims.isdisjoint(actor.stock_paths), crane)
                claims.update(actor.stock_paths)
                fleet.spawn(truck, actor.dock_deck, actor.dock_heading)
                cargo = fleet.spawn_cargo(f"TestBox{crane[-2:]}", actor.slots[0], actor.dock_heading)
                actor.begin(cargo, truck)
            self.assertEqual(len(handoffs), 16)
            for _ in range(300):
                completed = [actor.advance(.5) for actor, _ in handoffs]
                if all(completed):
                    break
            else:
                self.fail([(actor.crane, actor.phase) for actor, _ in handoffs])
            for actor, truck in handoffs:
                self.assertLess((world_floor(fleet.cargo(truck)) - actor.dock_deck).GetLength(), .001)
        finally:
            for actor, _ in handoffs:
                actor.close()
            fleet.close()
            session.subLayerPaths.remove(layer.identifier)
