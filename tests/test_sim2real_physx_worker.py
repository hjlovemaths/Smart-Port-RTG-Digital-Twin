import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


SCRIPTS = Path(__file__).resolve().parents[1] / "omniverse" / "scripts"
sys.path.insert(0, str(SCRIPTS))
from sim2real_physx_worker import Axis, Geometry, PHASES, STEP, read_parameters


WAISI_FIXED_BAY = {
    "fixedGantry": True,
    "pickup": {"x": 0, "y": 0.60988546, "z": 2.446},
    "dropoff": {"x": 0, "y": -8.758731179, "z": 1.229},
}


def test_travel_length_respects_rtg220_stack_clearance():
    valid = read_parameters({"ropeLengthM": 10.8})
    assert Geometry.read({}, valid).anchor_height == pytest.approx(20.5516)
    with pytest.raises(ValueError, match="clearance"):
        Geometry.read({"anchorHeight": 20}, valid)
    with pytest.raises(ValueError, match="ropeLengthM"):
        read_parameters({"ropeLengthM": 11})


def test_fixed_gantry_requires_same_bay_and_rejects_unreachable_longitudinal_wind():
    parameters = read_parameters({})
    geometry = Geometry.read(WAISI_FIXED_BAY, parameters)
    assert geometry.fixed_gantry and geometry.pickup[0] == geometry.dropoff[0]
    assert not Geometry.read({}, parameters).fixed_gantry
    different_bay = {**WAISI_FIXED_BAY, "dropoff": {"x": 1, "y": -8.758731179, "z": 1.229}}
    with pytest.raises(ValueError, match="同一贝位"):
        Geometry.read(different_bay, parameters)
    too_much_drift = read_parameters({"windSpeedMps": 25, "windDirectionDeg": 0})
    with pytest.raises(ValueError, match="稳态偏移"):
        Geometry.read(WAISI_FIXED_BAY, too_much_drift)


def test_crane_drive_brakes_to_the_target_with_exactly_zero_velocity():
    axis = Axis(-6, 2.3, 0.65)
    previous_velocity = 0
    for _ in range(30 * round(1 / STEP)):
        axis.move(6)
        assert abs(axis.velocity) <= axis.speed
        assert abs(axis.velocity - previous_velocity) <= axis.acceleration * STEP + 1e-12
        previous_velocity = axis.velocity
        if axis.arrived(6):
            break
    assert (axis.position, axis.velocity) == (6, 0)


@pytest.mark.parametrize(("settings", "layout"), [
    ({}, {}),
    ({"massKg": 2500, "ropeLengthM": 10.8, "windSpeedMps": 25, "ropeDamping": 0.05}, {}),
    ({}, WAISI_FIXED_BAY),
    ({"windSpeedMps": 5, "windDirectionDeg": 35}, WAISI_FIXED_BAY),
])
def test_native_physx_grabs_swings_and_sets_the_box_on_the_deck(tmp_path, settings, layout):
    configured = os.environ.get("SMARTPORT_TEST_ISAAC_ROOT")
    if not configured:
        pytest.skip("Set SMARTPORT_TEST_ISAAC_ROOT to run the isolated Isaac Sim smoke test")
    isaac = Path(configured)
    worker = SCRIPTS / "sim2real_physx_worker.py"
    source, output = tmp_path / "settings.json", tmp_path / "trajectory.json"
    source.write_text(json.dumps({"parameters": settings, "layout": layout}), encoding="utf-8")
    environment = {**os.environ, "ISAAC_PATH": str(isaac), "EXP_PATH": str(isaac / "apps"),
                   "CARB_APP_PATH": str(isaac / "kit"), "PYTHONPATH": str(isaac / "site")}
    with (tmp_path / "worker.log").open("w", encoding="utf-8") as log:
        result = subprocess.run(
            [str(isaac / "kit" / "python" / "kit.exe"), str(worker), "--input", str(source), "--output", str(output)],
            env=environment, stdout=log, stderr=subprocess.STDOUT, timeout=120,
        )
    assert result.returncode == 0, (tmp_path / "worker.log").read_text(encoding="utf-8", errors="replace")[-6000:]
    trajectory = json.loads(output.read_text(encoding="utf-8"))
    assert (trajectory["engine"], trajectory["sampleRate"]) == ("PhysX", 30)
    frames = trajectory["frames"]
    assert list(dict.fromkeys(frame["phase"] for frame in frames)) == list(PHASES)
    assert any(frame["attached"] for frame in frames if frame["phase"] == "transfer")
    parked = [frame for frame in frames if frame["phase"] == "settle"]
    assert all(frame["velocity"] == {"gantry": 0, "trolley": 0, "hoist": 0} for frame in parked)
    assert max(frame["sway"]["offset"] for frame in parked) > 0.5
    geometry = Geometry.read(layout, read_parameters(settings))
    sway_axis = "y" if geometry.fixed_gantry else "x"
    extremes = [frame["sway"][sway_axis] for frame in parked]
    assert max(extremes) - min(extremes) > 0.5
    if geometry.fixed_gantry:
        assert all(frame["anchor"]["x"] == geometry.pickup[0] for frame in frames)
        assert all(frame["velocity"]["gantry"] == 0 for frame in frames)
        if settings.get("windDirectionDeg") == 35:
            assert any(abs(frame["sway"]["x"]) > 0.003 for frame in parked)
    final = frames[-1]
    assert final["complete"] and not final["attached"]
    assert final["container"]["x"] == pytest.approx(geometry.dropoff[0], abs=0.065)
    assert final["container"]["y"] == pytest.approx(geometry.dropoff[1], abs=0.065)
    assert final["container"]["z"] == pytest.approx(geometry.dropoff[2] + geometry.container[2] / 2, abs=0.02)
