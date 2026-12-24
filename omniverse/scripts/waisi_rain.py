"""Switch precipitation at the surveyed port. The daylight clock owns the sky and lamps."""
from pathlib import Path

import smart_port_environment as weather


WEATHER_ASSET = Path(__file__).resolve().parents[1] / "scenes/weather_effects.usda"


def current_amount(stage):
    if weather.current_environment_mode(stage) != "rain":
        return None
    root = stage.GetPrimAtPath(weather.WAISI_DAYLIGHT_PATH)
    return weather.normalize_rain_amount(weather._get_attribute_value(
        root, weather.RAIN_AMOUNT_ATTRIBUTE, weather.DEFAULT_RAIN_AMOUNT))


def configure(stage, amount):
    """Load the existing four drop distributions only for a rainy session."""
    from rain_pavement import remove_rain_layer, wet_materials

    with weather._session_edit_context(stage):
        rain = stage.GetPrimAtPath(weather.RAIN_EFFECT_PATH)
        if not amount:
            if rain:
                weather._set_attribute_if_changed(rain, "visibility", "invisible", "Token")
                weather._configure_rain_layers(stage, weather.DEFAULT_RAIN_AMOUNT, False)
                weather._restore_rain_look(stage)
            remove_rain_layer(stage)
        else:
            if not rain:
                root = stage.DefinePrim(weather.WEATHER_ROOT_PATH, "Xform")
                root.GetReferences().AddReference(WEATHER_ASSET.as_posix(), weather.WEATHER_ROOT_PATH)
                # These two legacy planes match the classic port's footprint.
                for path in (weather.RAIN_EFFECT_PATH + "/WetRoadSheen", weather.ATMOSPHERE_OVERLAY_PATH):
                    stage.GetPrimAtPath(path).SetActive(False)
                rain = weather._valid_prim(stage, weather.RAIN_EFFECT_PATH)
                # Limit diffuse return from the yard's high-mast floodlights.
                streak = stage.GetPrimAtPath(weather.WEATHER_ROOT_PATH + "/Looks/RainStreakMaterial/PreviewSurface")
                weather._set_attribute(streak, "inputs:diffuseColor", (.23, .26, .28), "Color3f")
            weather._set_attribute_if_changed(rain, "visibility", "inherited", "Token")
            weather._configure_rain_layers(stage, amount, True)
            wet_materials(stage, amount, surveyed=True)


def light_drops(stage, amount, daylight):
    """Keep the subpixel refracted-sky contribution in step with dusk."""
    from rain_surface_effects import SPLASH_PATH
    strength = .22 + .78 * daylight
    for path, power in (
        (weather.WEATHER_ROOT_PATH + "/Looks/RainStreakMaterial/PreviewSurface",
         weather.RAIN_AMOUNT_PROFILES[amount]["emission"] * 1.55),
        (SPLASH_PATH + "/Material/Surface", 9.),
    ):
        shader = stage.GetPrimAtPath(path)
        if shader:
            weather._set_attribute(shader, "inputs:emissiveColor", (power*strength,)*3, "Color3f")


def set_mode(stage, mode, *, manual=False):
    from smart_port_time_of_day import current_hour, follows_clock, restore_time

    if mode == "fog":
        raise ValueError("The separate fog preset is only available in the classic port")
    root = weather._valid_prim(stage, weather.WAISI_DAYLIGHT_PATH)
    hour, live = current_hour(stage), follows_clock(stage)
    amount = weather.normalize_rain_amount(weather._get_attribute_value(
        root, weather.RAIN_AMOUNT_ATTRIBUTE, weather.DEFAULT_RAIN_AMOUNT))
    previous = weather.current_environment_mode(stage)
    # Release the outgoing bindings before sampling the original surfaces.
    if previous == "snow" and mode != "snow":
        import waisi_snow
        waisi_snow.clear(stage)
    if mode == "snow":
        import waisi_snow
        grade = weather.normalize_snow_amount(weather._get_attribute_value(
            root, weather.SNOW_AMOUNT_ATTRIBUTE, weather.DEFAULT_SNOW_AMOUNT))
        if previous == "rain":
            configure(stage, None)
        try:
            waisi_snow.configure(stage, grade)
        except Exception:
            if previous == "rain":
                configure(stage, amount)
            raise
    elif previous == "rain" or mode == "rain":
        configure(stage, amount if mode == "rain" else None)
    if manual:
        import shanghai_weather
        shanghai_weather.manual(stage)
    with weather._session_edit_context(stage):
        weather._set_attribute_if_changed(root, weather.RAIN_AMOUNT_ATTRIBUTE, amount, "Token")
        if mode == "snow":
            weather._set_attribute_if_changed(root, weather.SNOW_AMOUNT_ATTRIBUTE, grade, "Token")
        weather._set_attribute_if_changed(root, weather.ENVIRONMENT_MODE_ATTRIBUTE, mode, "Token")
    # The Clear button sends "day" even at midnight. Preserve the clock.
    restore_time(stage, hour, live)
    return weather.current_environment_mode(stage)
