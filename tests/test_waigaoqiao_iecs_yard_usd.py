"""Exercise both directions of the reserved yard handoff on the surveyed rig."""

from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "omniverse/scripts"))


class WaigaoqiaoYardUsdTests(unittest.TestCase):
    def test_releases_leased_boxes_without_moving_the_native_sample(self):
        try:
            from pxr import Gf, Sdf, Usd, UsdGeom
        except ImportError:
            self.skipTest("Requires the Kit USD runtime")
        from waigaoqiao_iecs_runtime import truck_deck
        from waigaoqiao_iecs_yard import SurveyYardHandoff
        from waigaoqiao_rtg06_motion import BOX, SPREADER

        stage = Usd.Stage.Open(str(ROOT / "outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda"))
        session = stage.GetSessionLayer()
        layer = Sdf.Layer.CreateAnonymous("testWaigaoqiaoYard.usda")
        session.subLayerPaths.insert(0, layer.identifier)

        def floor(path):
            transform = UsdGeom.XformCache().GetLocalToWorldTransform(stage.GetPrimAtPath(path))
            return transform.ExtractTranslation()

        native = floor(BOX)
        deck = truck_deck(stage)
        handoff = SurveyYardHandoff(stage, layer, deck)
        transfers = []
        for index, slot in enumerate(handoff.slots.values(), 1):
            box_path = f"/World/TestWaigaoqiaoHandoffBox{index}"
            with Usd.EditContext(stage, layer):
                box = UsdGeom.Xform.Define(stage, box_path)
                box.GetPrim().GetReferences().AddInternalReference(BOX)
                translate = box.AddTranslateOp(opSuffix="testCargo")
                box.SetXformOpOrder([translate])

            def place_at(position, op=translate):
                with Usd.EditContext(stage, layer):
                    op.Set(position)

            transfers.append((box_path, slot, place_at))
        self.assertEqual(len(transfers), 5)

        def move(box_path, destination, place_at):
            start_floor = floor(box_path)
            start_spreader = floor(SPREADER)
            handoff.begin(box_path, destination, place_at)
            self.assertFalse(handoff.advance(0))
            self.assertEqual(floor(SPREADER), start_spreader)
            saw_locked = False
            for _ in range(500):
                finished = handoff.advance(.15)
                current_floor = floor(box_path)
                if handoff.motion.locked:
                    self.assertLess((current_floor - handoff.floor).GetLength(), .001)
                    saw_locked = True
                if handoff.phase == "RTG06 带箱横移":
                    self.assertGreater(current_floor[2], native[2] + 3.1)
                if finished:
                    break
            self.assertTrue(saw_locked)
            self.assertFalse(handoff.busy)
            self.assertFalse(handoff.motion.locked)
            self.assertGreater((start_floor - floor(box_path)).GetLength(), 1)
            self.assertLess((destination - floor(box_path)).GetLength(), .001)
            self.assertEqual(floor(BOX), native)
            self.assertIsNone(layer.GetPrimAtPath(BOX))
            self.assertFalse(handoff.advance(1))

        for box_path, slot, place_at in transfers:
            place_at(deck)
            move(box_path, slot, place_at)
        for box_path, slot, place_at in reversed(transfers):
            self.assertLess((slot - floor(box_path)).GetLength(), .001)
            move(box_path, deck, place_at)
            # The vehicle carries this box away before the next pickup.
            place_at(deck + Gf.Vec3d(30, 0, 0))
