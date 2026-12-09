"""Check the CAD end-frame travel and the locked 40 ft transport envelope."""

import sys
from pathlib import Path

import pytest

pytest.importorskip("pxr")
from pxr import Gf, Usd, UsdGeom

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "omniverse/scripts"))
sys.path.insert(0, str(ROOT / "omniverse/extensions/smartport.agent_panel"))

from smartport.agent_panel.imported_sts import CRANE_PATH, Controller


def test_cad_spreader_reaches_both_iso_pitches_and_closes_within_gate():
    mask = Usd.StagePopulationMask()
    mask.Add(CRANE_PATH)
    stage = Usd.Stage.OpenMasked(str(ROOT / "omniverse/scenes/smart_port.usda"), mask)
    root_text = stage.GetRootLayer().ExportToString()
    session = stage.GetSessionLayer()
    layers = list(session.subLayerPaths)
    controller = Controller(stage, port=True)
    try:
        controller.set_spreader_size(20)
        pin0, pin1, pin2, _ = controller.cargo_lock_points()
        assert (pin1 - pin0).GetLength() == pytest.approx(2.259)
        assert (pin2 - pin0).GetLength() == pytest.approx(5.853)

        controller.set_spreader_size(40, smooth=True)
        controller.tick(1.)
        assert controller.spreader_moving
        controller.hold()
        assert not controller.spreader_moving
        assert not controller.spreader_ready
        with pytest.raises(ValueError, match="伸缩到位"):
            controller.set_spreader_lock(True)
        controller.set_spreader_size(40, smooth=True)
        controller.tick(2.)
        assert not controller.spreader_moving
        assert controller.spreader_ready
        pin0, pin1, pin2, _ = controller.cargo_lock_points()
        assert (pin1 - pin0).GetLength() == pytest.approx(2.259)
        assert (pin2 - pin0).GetLength() == pytest.approx(11.985)
        assert pin0[2] == pytest.approx(controller.cargo_contact()[2])

        controller.set_spreader_lock(True)
        controller.tick(.65)
        assert not controller.guides_moving
        root = controller.spreader_prim
        head = stage.GetPrimAtPath(root.GetPath().AppendPath("TelescopicGear/Twistlock_1/Head"))
        assert head.GetAttribute("xformOp:rotateY").Get() == pytest.approx(90.)
        bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default"])
        span = bounds.ComputeLocalBound(root).ComputeAlignedRange()
        # The STS08 trolley center is 0.100 m off center in the 12.807 m portal.
        assert max(-span.GetMin()[2], span.GetMax()[2]) * .001 + .100 < 12.807 / 2
        with pytest.raises(ValueError, match="先开锁"):
            controller.set_spreader_size(20)
    finally:
        controller.close()
    assert stage.GetRootLayer().ExportToString() == root_text
    assert list(session.subLayerPaths) == layers
