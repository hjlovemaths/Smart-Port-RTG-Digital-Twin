"""Regression checks for the single-mesh snowfall in the Waisi viewport."""
import gc
from pathlib import Path
import sys
from weakref import ref

import numpy as np
import pytest

pytest.importorskip("pxr")
from pxr import Usd, UsdGeom  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "omniverse/scripts"))
import snow_particles as snow  # noqa: E402


@pytest.fixture
def stage():
    stage = Usd.Stage.CreateInMemory()
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        yield stage
        snow.clear(stage)
    assert stage not in snow._active
    assert not stage.GetRootLayer().dirty


def _flakes(stage, t, amount="medium", camera=(100., -120., 2.), wind=0., daylight=1.):
    assert snow.update(stage, t, amount, wind, camera, daylight)
    mesh = UsdGeom.Mesh.Get(stage, snow.FLAKES)
    assert mesh.ComputeVisibility() == "inherited"
    return np.array(mesh.GetPointsAttr().Get()).reshape(-1, 6, 3)


def test_fixed_topology_per_grade_dimming_and_reentry(stage):
    sizes = []
    for n, amount in enumerate(snow.COUNTS):
        flakes = _flakes(stage, n, amount)
        mesh = UsdGeom.Mesh.Get(stage, snow.FLAKES)
        assert len(flakes) == len(mesh.GetFaceVertexCountsAttr().Get()) == snow.COUNTS[amount]
        assert len(mesh.GetFaceVertexIndicesAttr().Get()) == 6 * len(flakes)
        assert flakes[:, :, 2].min() >= .13 - 1e-5
        sizes.append(np.count_nonzero(np.ptp(flakes, axis=1).max(axis=1) > .001))
    assert all(a < b for a, b in zip(sizes, sizes[1:]))
    glow = stage.GetPrimAtPath(snow.FLAKES + "/Ice/Surface").GetAttribute("inputs:emissiveColor")
    bright = glow.Get()[0]
    _flakes(stage, 4., daylight=0.)
    assert 0. < glow.Get()[0] < bright
    snow.clear(stage)
    assert mesh.ComputeVisibility() == "invisible" and stage not in snow._active
    _flakes(stage, 5.)
    assert sum(prim.IsA(UsdGeom.Mesh) for prim in stage.Traverse()) == 1


def test_fall_flutter_wind_and_world_lock(stage):
    before = _flakes(stage, 0., camera=(0., 0., 110.))
    after = _flakes(stage, .1, camera=(0., 0., 110.))
    near = (np.abs(before[:, 0, :] - [0., 0., 110.]) < 2.5).all(axis=1)
    dz = after[near, 0, 2] - before[near, 0, 2]
    assert (dz < -.02).all() and np.ptp(dz) > .07
    assert np.ptp(after[near, 3, 2] - after[near, 2, 2]) > .005
    snow.clear(stage)
    _flakes(stage, 0., camera=(0., 0., 110.))
    shifted = _flakes(stage, .1, camera=(.1, .1, 110.))
    # Exclude the subpixel distance correction. Camera movement must not
    # carry particles along like an overlay fixed to the viewport.
    np.testing.assert_allclose(shifted[near].mean(axis=1), after[near].mean(axis=1), atol=.0001)
    snow.clear(stage)
    _flakes(stage, 0., camera=(0., 0., 110.))
    windy = _flakes(stage, .1, camera=(0., 0., 110.), wind=10.)
    assert (windy[near, 0, 0] - after[near, 0, 0]).mean() > .26
    assert np.abs(windy[:, :, 2] - 110.).max() < 18.1


def test_hidden_or_removed_container_releases_blocked_flakes(stage):
    roof = UsdGeom.Cube.Define(stage, "/World/LiveContainers/TestContainer")
    roof.CreateSizeAttr(12.)
    roof.AddTranslateOp().Set((100., -120., 0.))
    points = _flakes(stage, 0.)
    inside = (np.abs(points[:, 0, :2] - (100., -120.)) < 5.).all(axis=1)
    assert np.min(points[inside, :, 2]) >= 6.
    roof.CreateVisibilityAttr("invisible")
    points = _flakes(stage, .6)
    assert np.min(points[inside, :, 2]) < .15


def test_closing_stage_without_clear_does_not_retain_particles():
    stage = Usd.Stage.CreateInMemory()
    _flakes(stage, 0.)
    weak = ref(stage)
    del stage
    gc.collect()
    assert weak() is None
