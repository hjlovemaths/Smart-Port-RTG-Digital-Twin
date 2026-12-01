"""Check the composed opening, wheel contact, and existing motion hierarchy."""

import sys
from pathlib import Path

import pytest

pytest.importorskip("pxr")
from pxr import Gf, Usd, UsdGeom

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "omniverse/scripts"))

from build_sts_open_frame import ASSET_PREFIX, GIRDER_SECTIONS, SCENE, bounds
from sts_control import STSController


def test_all_sts_have_open_girders_and_rail_mounted_trolleys():
    stage = Usd.Stage.Open(str(SCENE))
    cranes = list(stage.GetPrimAtPath("/World/STSControls").GetChildren())
    assert len(cranes) == 7
    for crane in cranes:
        gantry = crane.GetChild("Gantry")
        for assembly, sections in GIRDER_SECTIONS.items():
            beams = gantry.GetChild(assembly)
            for name in sections:
                section = beams.GetChild(ASSET_PREFIX + name)
                legacy = next(child for child in section.GetChildren() if child.IsA(UsdGeom.Mesh))
                assert UsdGeom.Imageable(legacy).ComputeVisibility() == "invisible"
                left, right = (bounds(section.GetChild(f"RailGirder{side}")) for side in (1, 2))
                assert right.GetMin()[1] - left.GetMax()[1] > 7

        trolley = gantry.GetChild("Trolley")
        rails = sorted((bounds(part) for part in gantry.GetChild("Boom").GetChildren()
                        if "_trolley_rail_" in part.GetName()), key=lambda rail: rail.GetMidpoint()[1])
        for side, rail in enumerate(rails, 1):
            for axle in (1, 2):
                wheel = bounds(trolley.GetChild(f"TrolleyWheel{side}_{axle}"))
                assert wheel.GetMidpoint()[1] == pytest.approx(rail.GetMidpoint()[1], abs=1e-5)
                assert wheel.GetMin()[2] == pytest.approx(rail.GetMax()[2], abs=1e-5)
        left, right = (bounds(trolley.GetChild(f"TrolleyPlatform{side}")) for side in (1, 2))
        center_y = sum(rail.GetMidpoint()[1] for rail in rails) / 2
        assert left.GetMax()[1] < center_y < right.GetMin()[1]

    controller = STSController(stage, "STS_01")
    gantry = stage.GetPrimAtPath(controller.path + "/Gantry")
    platform = gantry.GetChild("Trolley").GetChild("TrolleyPlatform1")
    girder = gantry.GetChild("Boom").GetChild(ASSET_PREFIX + GIRDER_SECTIONS["Boom"][0]).GetChild("RailGirder1")
    try:
        before, beam = bounds(platform), bounds(girder)
        controller.command(trolley=controller.state["trolley"] + 3)
        for _ in range(45):
            controller.tick(.1)
        travel = bounds(platform).GetMidpoint() - before.GetMidpoint()
        assert (travel - Gf.Vec3d(-3, 0, 0)).GetLength() < 1e-5
        assert bounds(girder) == beam
    finally:
        controller.close()
