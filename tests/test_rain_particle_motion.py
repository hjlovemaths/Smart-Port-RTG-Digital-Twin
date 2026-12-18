import numpy as np
import pytest
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'omniverse/scripts'))
from build_weather_effects import rain_streak_quads
from rain_particle_motion import RainPointBatch, RainSplashPool, landing_heights


def test_every_drop_reaches_road_before_respawning_without_group_reset():
    points = np.asarray(rain_streak_quads()[:40], dtype=np.float32).reshape(-1, 3)
    batch = RainPointBatch(points)
    contacted = np.zeros(20, dtype=bool)
    previous = batch.update(0, 4.5).reshape(-1, 8, 3).copy()
    for distance in np.arange(.025, 60, .025):
        current = batch.update(distance, 4.5).reshape(-1, 8, 3).copy()
        assert current[:, :, 2].min() >= .13 - 1e-6
        contacted |= np.isclose(current[:, 2, 2], .13)
        reset = current[:, 0, 2] > previous[:, 0, 2] + 1
        # Respawn must follow the tail reaching within one simulation step
        # of the road, regardless of other drops in the same mesh.
        assert np.all(previous[reset, 0, 2] < .13 + .026)
        previous = current
    assert contacted.all()


def test_non_wrapping_drops_fall_at_requested_speed_and_fixed_topology():
    points = np.asarray(rain_streak_quads()[:400], dtype=np.float32).reshape(-1, 3)
    batch = RainPointBatch(points)
    before = batch.update(1, 4.5).copy()
    after = batch.update(1.13, 4.5).copy()
    before_tail = before[::8, 2]
    after_tail = after[::8, 2]
    falling = after_tail < before_tail
    np.testing.assert_allclose(before_tail[falling]-after_tail[falling], .13, atol=3e-6)
    assert before.shape == after.shape == points.shape
    # Old geometry only occupied an 8m-tall band. New phases span the column.
    assert np.ptp(after_tail) > 26


def test_highest_roof_intercepts_streaks_and_produces_contacts_on_its_surface():
    points = np.asarray(rain_streak_quads()[:40], dtype=np.float32).reshape(-1, 3)
    batch = RainPointBatch(points)
    # Entire volume is roofed, including a lower hidden tier.
    batch.set_surfaces([(-100, -100, 100, 100, 3.), (-100, -100, 100, 100, 8.)])
    assert np.all(batch.landing_z == 8.)
    hits = []
    for distance in np.arange(0, 60, .05):
        rendered = batch.update(distance, 4.5).reshape(-1, 8, 3)
        assert rendered[:, :, 2].min() >= 8.
        # Finished streaks collapse completely, leaving no hovering white marks.
        finished = rendered[:, 0, 2] == 8.
        assert np.all(np.ptp(rendered[finished], axis=1) == 0)
        hits.extend(batch.contacts.tolist())
    assert len(hits) >= 20
    assert np.all(np.asarray(hits)[:, 2] == 8.)


def test_slanted_trajectory_hits_roof_at_its_actual_xy_not_emitter_xy():
    points = np.asarray(rain_streak_quads()[:2], dtype=np.float32).reshape(-1, 3)
    batch = RainPointBatch(points)
    batch.set_surfaces([(-100, -100, 100, 100, 6.)], (10., 20.), 12.)
    center = batch.landing_points[0].copy()
    x, y = center[:2] + [10, 20]
    batch.set_surfaces([(x-.05, y-.05, x+.05, y+.05, 6.)], (10., 20.), 12.)
    assert batch.landing_z[0] == 6.
    np.testing.assert_allclose(batch.landing_points[0], center)
    batch.set_surfaces([(x+1., y+1., x+2., y+2., 6.)], (10., 20.), 12.)
    assert batch.landing_z[0] == np.float32(.13)


def test_splash_pool_expires_and_stays_bounded_under_torrential_bursts():
    pool = RainSplashPool()
    centers = np.array([[1, 2, .13], [3, 4, 8.]], dtype=np.float32)
    pool.spawn(centers, 10.)
    points = pool.update(10.08).reshape(pool.CAPACITY, pool.VERTICES, 3)
    assert np.all(points[:2, :, 2] >= centers[:, None, 2])
    assert np.max(points[1, :, 2]) > 8.05
    expired = pool.update(10.3).reshape(pool.CAPACITY, pool.VERTICES, 3)
    assert np.all(np.ptp(expired, axis=1) == 0)
    pool.spawn(np.tile(centers, (500, 1)), 11.)
    assert pool.update(11.1).shape == (128*36, 3)
    counts, indices = pool.topology()
    assert sum(n-2 for n in counts) == 2048
    assert sum(counts) == len(indices) == 128*36


def test_wind_steers_the_whole_ribbon_and_the_leading_tip_stays_at_contact():
    points = np.asarray(rain_streak_quads()[:2], dtype=np.float32)
    batch = RainPointBatch(points)
    for wind in (0., 12.):
        batch.set_surfaces([], wind_speed=wind)
        impact = float(batch.phase[0] - batch.length[0])
        for offset in (-.04, .01, .08):
            drop = batch.update(impact + offset, wind)
            tail, tip = drop[:2].mean(axis=0), drop[2:4].mean(axis=0)
            expected = (tail[2] - tip[2])*wind*np.array([.035, .011])
            np.testing.assert_allclose(tip[:2] - tail[:2], expected, atol=3e-6)
            if offset > 0.:
                np.testing.assert_allclose(tip, batch.landing_points[0], atol=3e-6)


def test_deck_and_sea_levels_clip_streaks_and_are_cached_across_roof_changes():
    batch = RainPointBatch(rain_streak_quads()[:6])
    calls = []
    floor = np.array([-.033, .045, -5.4], dtype=np.float32)

    def ground(xy):
        calls.append(xy)
        return floor

    batch.set_surfaces([(-100, -100, 100, 100, 4.)], ground=ground)
    batch.set_surfaces([], ground=ground)
    assert len(calls) == 1
    np.testing.assert_array_equal(batch.landing_z, floor)
    contacts = []
    for distance in np.arange(0., 35., .1):
        points = batch.update(distance, 4.5).reshape(-1, 8, 3)
        assert np.all(points[:, :, 2] >= floor[:, None])
        contacts.extend(batch.contacts[:, 2])
    assert set(contacts) == set(floor)
    batch.set_surfaces([], anchor=(10., 0.), ground=ground)
    assert len(calls) == 2


def test_rotated_roof_rejects_empty_corners_of_its_world_bounding_box():
    c = 2**-.5
    roofs = [(50., 50., 1.2, 6., 8., c, c)]
    xy = np.array([(47., 53.), (53., 53.), (50., 50.)])
    result = landing_heights(roofs, xy, np.zeros(3))
    np.testing.assert_array_equal(result, [8., 0., 8.])


def test_waisi_pavement_includes_raised_tracks_and_sea_below_quay():
    pytest.importorskip('pxr.Usd')
    from pxr import Sdf, Usd, UsdGeom
    from rain_surface_effects import _survey_ground

    stage = Usd.Stage.CreateInMemory()
    for role, size, z in [('Water', 40., -5.4), ('Landside', 30., -.035),
                          ('Roads', 20., .045), ('FittedBays', 10., .112)]:
        mesh = UsdGeom.Mesh.Define(stage, '/World/' + role)
        mesh.GetPrim().CreateAttribute('userProperties:site_role', Sdf.ValueTypeNames.String).Set(role)
        mesh.CreatePointsAttr([(0., 0., z), (size, 0., z), (size, size, z), (0., size, z)])
        mesh.CreateFaceVertexCountsAttr([4])
        mesh.CreateFaceVertexIndicesAttr([0, 1, 2, 3])
        mesh.CreateExtentAttr([(0., 0., z), (size, size, z)])
    sample = _survey_ground(stage)
    np.testing.assert_allclose(sample([[5., 5.], [15., 5.], [25., 5.], [35., 5.]]),
                               [.112, .045, -.035, -5.4])


def test_live_waisi_stacks_honor_hidden_ids_high_cube_scales_and_rotations():
    pytest.importorskip('pxr.Usd')
    from pxr import Gf, Usd, UsdGeom, UsdShade
    from rain_surface_effects import RainSurfaceEffects, YARD_ROOTS

    stage = Usd.Stage.CreateInMemory()
    UsdShade.Material.Define(stage, '/World/SMART_PORT_WEATHER/Looks/RainStreakMaterial')
    stage.DefinePrim('/World/Landside', 'Mesh')  # Survey can still be loading.
    field = UsdGeom.PointInstancer.Define(stage, YARD_ROOTS[1] + '/Yard_4C')
    field.AddTranslateOp().Set(Gf.Vec3d(20., 30., -.033))
    field.AddRotateZOp().Set(45.)
    field.CreatePrototypesRel().SetTargets([field.GetPath().AppendChild('C40_blue')])
    field.CreatePositionsAttr([(0., 0., 0.), (0., 0., 2.591)])
    field.CreateScalesAttr([(1., 1., 1.), (1., 1., 2.896/2.591)])
    field.CreateProtoIndicesAttr([0, 0])
    field.CreateIdsAttr([411, 412])
    field.CreateExtentAttr([(-1.219, -6.096, 0.), (1.219, 6.096, 5.487)])
    effects = RainSurfaceEffects(stage)
    try:
        effects.refresh((20., 30.), 0.)
        assert effects.ground is None
        assert len(effects.roofs) == 1
        x, y, half_x, half_y, z, c, s = effects.roofs[0]
        np.testing.assert_allclose((x, y, half_x, half_y, z), (20., 30., 1.219, 6.096, 5.454))
        np.testing.assert_allclose((c, s), (2**-.5, 2**-.5))
        field.CreateInvisibleIdsAttr([412])
        effects.refresh((20., 30.), .6)
        assert effects.roofs[0][4] == pytest.approx(2.558)
        field.CreateVisibilityAttr().Set('invisible')
        effects.refresh((20., 30.), 1.2)
        assert effects.roofs == []
    finally:
        effects.close()
