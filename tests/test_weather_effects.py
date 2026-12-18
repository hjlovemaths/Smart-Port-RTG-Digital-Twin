from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT_DIR = ROOT / "omniverse" / "scripts"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import build_weather_effects as weather  # noqa: E402


def test_weather_layer_is_sublayered_into_smart_port():
    stage_source = (ROOT / "omniverse" / "scenes" / "smart_port.usda").read_text(
        encoding="utf-8"
    )
    assert "@./weather_effects.usda@" in stage_source


def test_smart_port_opens_in_day_mode_with_default_dome_background():
    stage_source = (ROOT / "omniverse" / "scenes" / "smart_port.usda").read_text(
        encoding="utf-8"
    )
    assert 'custom token smartPort:environmentMode = "day"' in stage_source
    # The current stage authors the RenderProduct token directly.
    assert 'token omni:rtx:background:source:type = "domeLight"' in stage_source
    assert 'token omni:rtx:background:source:type = "color"' not in stage_source


def test_rain_uses_batched_streak_meshes_and_starts_hidden():
    source = weather.build_usda()
    assert source.count('def Mesh "') == 14
    assert 'def Xform "Rain"' in source
    assert 'uniform token[] xformOpOrder = ["xformOp:translate"]' in source
    assert source.count('double3 xformOp:translate = (0, 0, 0)') == 12
    assert source.count("custom int smartPort:phaseCount = 3") == 4
    assert 'token visibility = "invisible"' in source
    assert 'def Mesh "AtmosphereOverlay"' in source
    assert 'def Material "AtmosphereOverlayMaterial"' in source
    assert f"custom int smartPort:rainDropCount = {weather.RAIN_DROP_COUNT}" in source


def test_ground_splashes_are_not_authored():
    assert weather.SPLASH_LAYER_COUNTS == ()
    source = weather.build_usda()
    assert 'def Mesh "SplashLayer' not in source
    assert "RainSplashMaterial" not in source


def test_ground_mist_is_not_authored():
    assert weather.MIST_LAYER_COUNTS == ()
    source = weather.build_usda()
    assert 'def Mesh "MistLayer' not in source
    assert "RainMistMaterial" not in source


def test_container_puddle_material_is_not_authored():
    source = weather.build_usda()
    assert "ContainerPuddleMaterial" not in source


def test_each_rain_drop_is_a_crossed_pair_of_camera_visible_ribbons():
    assert len(weather.rain_streak_quads()) == weather.RAIN_DROP_COUNT * 2


def test_rain_uses_three_runtime_phases_without_root_motion_below_ground():
    source = weather.build_usda()
    assert "xformOp:translate.timeSamples" not in source
    assert source.count('def Mesh "Phase') == 12
    assert "reset before their longest streak crosses Z=0.55 m" in source


def test_each_grade_stays_above_surface_at_its_max_runtime_translation():
    all_quads = weather.rain_streak_quads()
    quad_cursor = 0
    for drop_count, profile in zip(
        weather.RAIN_LAYER_DROP_COUNTS,
        weather.RAIN_LAYER_STREAK_PROFILES,
    ):
        layer_quads = all_quads[quad_cursor : quad_cursor + drop_count * 2]
        quad_cursor += drop_count * 2
        lowest_authored_z = min(point[2] for quad in layer_quads for point in quad)
        max_fall = weather.RAIN_Z_RANGE[0] - profile[0][1] - weather.RAIN_SURFACE_CLIP_Z_M
        assert lowest_authored_z - max_fall >= weather.RAIN_SURFACE_CLIP_Z_M - 1e-9


def test_rain_layers_use_cumulative_density_steps_for_visible_amount_difference():
    assert weather.RAIN_LAYER_DROP_COUNTS == (100, 250, 500, 1150)
    source = weather.build_usda()
    assert 'smartPort:rainLayerDropCounts = "Light=100; Moderate=350 cumulative; Heavy=850 cumulative; Torrential=2000 cumulative"' in source


def test_ground_impacts_are_disabled_for_performance():
    source = weather.build_usda()
    assert 'def Xform "GroundRain"' not in source
    assert "puddles, splashes, and impact mist are disabled" in source


def test_rain_grades_use_distinct_but_thin_streak_lengths():
    assert weather.RAIN_LAYER_STREAK_PROFILES[0][0] == (0.18, 0.38)
    assert weather.RAIN_LAYER_STREAK_PROFILES[-1][0] == (0.42, 0.92)
    assert weather.RAIN_LAYER_STREAK_PROFILES[-1][1] == (0.010, 0.018)
    source = weather.build_usda()
    assert 'smartPort:streakLengthMeters = "0.18-0.38"' in source
    assert 'smartPort:streakLengthMeters = "0.42-0.92"' in source


def test_rain_emitter_is_compact_enough_for_rtg_camera_density_to_read():
    assert weather.AIR_RAIN_X_RANGE == (-24.0, 24.0)
    assert weather.AIR_RAIN_Y_RANGE == (-18.0, 18.0)


def test_wet_sheen_covers_longitudinal_and_cross_roads_only():
    assert len(weather.wet_road_quads()) == len(weather.ROAD_X_RANGES) + len(
        weather.CROSS_ROAD_CENTERS_Y
    )


def test_tapered_ribbons_use_declared_full_width_and_fixed_triangle_budget():
    quads = weather.rain_streak_quads()
    assert len(quads) * 2 == 8000
    cursor = 0
    for count, (_, width_range, _) in zip(
        weather.RAIN_LAYER_DROP_COUNTS, weather.RAIN_LAYER_STREAK_PROFILES
    ):
        for quad in quads[cursor:cursor + count * 2:2]:
            tail = quad[1][0] - quad[0][0]
            head = quad[2][0] - quad[3][0]
            assert width_range[0] <= head <= width_range[1]
            assert abs(tail / head - 0.18) < 1e-9
        cursor += count * 2


def test_runtime_profiles_match_generated_geometry():
    import smart_port_environment as runtime

    cumulative = 0
    for (amount, profile), count, (length, width, _) in zip(
        runtime.RAIN_AMOUNT_PROFILES.items(),
        weather.RAIN_LAYER_DROP_COUNTS,
        weather.RAIN_LAYER_STREAK_PROFILES,
    ):
        cumulative += count
        assert profile["drop_count"] == cumulative, amount
        assert profile["streak_length_m"] == length
        assert profile["streak_width_m"] == width
    assert runtime.RAIN_STREAK_MAX_LENGTHS_M == tuple(
        profile[0][1] for profile in weather.RAIN_LAYER_STREAK_PROFILES
    )


def test_checked_in_weather_asset_matches_generator():
    assert weather.OUTPUT.read_text(encoding="utf-8") == weather.build_usda()
