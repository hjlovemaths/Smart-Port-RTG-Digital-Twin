"""Port-local wall clock and manual previews, independent of simulation time."""
import math
import time

from harbor_sun import port_now, sun_angles

TIME_ATTRIBUTE = "smartPort:timeOfDayHours"
LIVE_ATTRIBUTE = "smartPort:followClock"
DAYLIGHT_ATTRIBUTE = "smartPort:daylight"
VIEWPORT_SETTLE_SECONDS = .75
STREAM_SKY_SETTING = "/smartport/webrtc/stableSkyBackground"
STREAM_SKY_SYNC_INTERVAL_SECONDS = .25


def _viewport_product_key(stage):
    """Viewports can appear after stage lighting has already initialized."""
    try:
        from omni.kit.viewport.utility import get_active_viewport
        viewport = get_active_viewport()
        if viewport is None:
            return None
        path = str(viewport.render_product_path)
        return path if _optional_prim(stage, path) is not None else None
    except (ImportError, AttributeError, RuntimeError):
        return None


def _viewport_is_rendering():
    """A RenderProduct can exist before Hydra has delivered its first frame."""
    try:
        from omni.kit.viewport.utility import get_active_viewport
        viewport = get_active_viewport()
        return viewport is not None and viewport.fps > 0
    except (ImportError, AttributeError, RuntimeError):
        return False


def _has_usd_bindings():
    try:
        import pxr  # noqa: F401 - verify that the USD bindings actually load
    except ModuleNotFoundError as exc:
        if exc.name != "pxr":
            raise
        return False
    return True


def _restore_clear_sky(stage, procedural=False):
    import smart_port_environment as w
    sky = w._valid_prim(stage, w.DAY_SKY_PATH)
    with w._session_edit_context(stage):
        w._set_attribute(sky, "visibility", "inherited", "Token")
        w._set_attribute(sky, "inputs:texture:format", "latlong", "Token")
        # Explicit absolute assets remain resolvable after session overrides
        # and after the viewport recreates its render product during startup.
        texture = str(w.DAY_BACKGROUND_TEXTURE.resolve()).replace("\\", "/") if w.DAY_BACKGROUND_TEXTURE.is_file() else ""
        if not procedural:
            w._set_attribute(sky, "inputs:texture:file", texture, "Asset")
        for prim in stage.Traverse():
            if prim.GetTypeName() == "RenderProduct":
                w._set_attribute(prim, "omni:rtx:lights:visibilityOverride", "perLight", "Token")
                w._set_attribute(prim, "omni:rtx:background:source:type", "domeLight" if procedural or texture else "color", "Token")
                w._set_attribute(prim, "omni:rtx:background:source:texture:path", "", "Asset")
                w._set_attribute(prim, "omni:rtx:post:compositing:postTonemapBackgroundComposite", False, "Bool")


def _optional_prim(stage, path):
    """A non-null stage can still be empty while Kit opens its layers."""
    if stage is None:
        return None
    try:
        prim = stage.GetPrimAtPath(path)
        return prim if prim is not None and prim.IsValid() else None
    except RuntimeError:  # The previous stage may have just closed.
        return None


def _clock_root(stage):
    import smart_port_environment as w
    return _optional_prim(stage, w.ENVIRONMENT_ROOT_PATH) or _optional_prim(stage, w.WAISI_DAYLIGHT_PATH)


def _environment_ready(stage):
    import smart_port_environment as w
    if _optional_prim(stage, w.WAISI_DAYLIGHT_PATH) is not None:
        return all(_optional_prim(stage, w.WAISI_DAYLIGHT_PATH + path) is not None
                   for path in ("/DayHarborSky", "/DaySun"))
    return all(_optional_prim(stage, path) is not None for path in (
        w.ENVIRONMENT_ROOT_PATH, w.DAY_SKY_PATH, w.DAY_SUN_PATH,
        w.NIGHT_STREET_LIGHTS_PATH,
    ))


def lighting_at(hour, day=None):
    hour = float(hour)
    if not math.isfinite(hour) or not 0 <= hour <= 24:
        raise ValueError("Time must be between 0 and 24 hours")
    phase = hour % 24
    if day is None:
        # Retain the original, repeatable manual preview on the classic stage.
        elevation = 65 * math.sin((phase - 6) * math.pi / 12)
        rotation_z = (phase - 12) * 15 - 38
    else:
        elevation, rotation_z = sun_angles(day, phase)
    daylight = max(0.0, min(1.0, (elevation + 10) / 36))
    daylight = daylight * daylight * (3 - 2 * daylight)
    sine = max(0.0, math.sin(math.radians(elevation)))
    sun = sine ** .35 * math.exp(-.16 / max(sine, .001))
    sky_daylight = max(0.0, min(1.0, (elevation + 6) / 18))
    sky_daylight = sky_daylight * sky_daylight * (3 - 2 * sky_daylight)
    twilight = math.exp(-((elevation + 4) / 9) ** 2)
    # Sky tint alone does not make night: the dome also illuminates the port
    # and its reflected/background radiance must fall with the sun. Retain a
    # small night floor and a short twilight contribution, not daytime power.
    sky_strength = .003 + .997 * min(1., sky_daylight + .15 * twilight)
    warmth = max(0.0, 1 - max(0.0, elevation) / 25)
    # Live street lighting ramps up between +3 and -4 degrees of sun
    # elevation. The reverse curve runs at dawn, even after a clock jump.
    fraction = (3 - elevation) / 7 if day is not None else 1 - daylight / .65
    fraction = max(0., min(1., fraction))
    return dict(hour=hour, elevation=elevation, daylight=daylight, sun=sun,
                lamp_fraction=fraction * fraction * (3 - 2 * fraction),
                sky_daylight=sky_daylight, twilight=twilight, sky_strength=sky_strength,
                color=(1.0, .95 - .43 * warmth, .86 - .62 * warmth),
                rotation=(90 - elevation, 0.0, rotation_z))


def follows_clock(stage):
    import smart_port_environment as w
    root = _clock_root(stage)
    # An existing hour without a mode is a pre-clock manual session.
    return w._get_attribute_value(root, LIVE_ATTRIBUTE,
                                  w._get_attribute_value(root, TIME_ATTRIBUTE, None) is None)


def current_hour(stage):
    import smart_port_environment as w
    root = _clock_root(stage)
    if root is None:
        return 12.0
    fallback = 0.0 if w.current_environment_mode(stage) == "night" else 12.0
    return float(w._get_attribute_value(root, TIME_ATTRIBUTE, fallback))


def sync_stream_background(stage, product_path=None):
    """Keep the streamed sky visible when RTX has no baked lighting dome."""
    try:
        import carb.settings
    except ImportError:
        return False
    if not carb.settings.get_settings().get(STREAM_SKY_SETTING):
        return False

    from pxr import Gf
    import smart_port_environment as w

    root = _optional_prim(stage, w.ENVIRONMENT_ROOT_PATH)
    if root is None:
        # Independent driver viewports share the survey stage's session
        # lighting, but create their own render products after startup.
        if product_path and _optional_prim(stage, w.WAISI_DAYLIGHT_PATH):
            product = _optional_prim(stage, str(product_path))
            if product is not None and product.GetTypeName() == "RenderProduct":
                from harbor_daylight import configure_sky_product
                with w._session_edit_context(stage):
                    configure_sky_product(product, estuary=True)
                return True
        return False
    if product_path is None:
        products = [prim for prim in stage.Traverse() if prim.GetTypeName() == "RenderProduct"]
    else:
        product = _optional_prim(stage, str(product_path)) if product_path else None
        products = [product] if product is not None and product.GetTypeName() == "RenderProduct" else []
    if not products:
        return False
    mode = w.current_environment_mode(stage)
    daylight = w._get_attribute_value(root, DAYLIGHT_ATTRIBUTE, None)
    if daylight is None:
        daylight = lighting_at(current_hour(stage))["daylight"]
    if mode == "fog":
        amount = w.normalize_fog_amount(w._get_attribute_value(root, w.FOG_AMOUNT_ATTRIBUTE, None))
        color = tuple((c + (1 - c) * .55) * (.025 + .975 * daylight)
                      for c in w.FOG_AMOUNT_BACKGROUND_COLORS[amount])
    elif mode == "rain":
        color = tuple(c * (.08 + .92 * daylight) for c in w.ENVIRONMENT_PRESETS[mode].background_color)
    else:
        color = tuple(night + (day - night) * daylight
                      for night, day in zip((.008, .015, .04), w.DAY_BACKGROUND_FALLBACK_COLOR))
    with w._session_edit_context(stage):
        for product in products:
            w._set_attribute_if_changed(product, "omni:rtx:background:source:color", Gf.Vec3f(*color), "Color3f")
            w._set_attribute_if_changed(product, "omni:rtx:post:compositing:postTonemapBackgroundComposite",
                                        mode == "fog", "Bool")
            w._set_attribute_if_changed(product, "omni:rtx:background:source:type", "color", "Token")
    return True


def _store_clock(root, profile, live):
    import smart_port_environment as w
    w._set_attribute(root, TIME_ATTRIBUTE, profile["hour"], "Float")
    w._set_attribute(root, DAYLIGHT_ATTRIBUTE, profile["daylight"], "Float")
    w._set_attribute_if_changed(root, LIVE_ATTRIBUTE, live, "Bool")


def _configure_waisi_products(stage):
    from pxr import Usd
    from harbor_daylight import configure_sky_product
    # Restrict discovery to render products, never traverse the whole yard.
    render = stage.GetPrimAtPath("/Render")
    if render:
        for product in Usd.PrimRange(render):
            if product.GetTypeName() == "RenderProduct":
                configure_sky_product(product, estuary=True)


def set_night_detail(stage, enabled):
    import smart_port_environment as w
    from harbor_daylight import NIGHT_DETAIL
    root = _optional_prim(stage, w.WAISI_DAYLIGHT_PATH)
    if root is not None:
        with w._session_edit_context(stage):
            w._set_attribute_if_changed(root, NIGHT_DETAIL, bool(enabled), "Bool")
            _configure_waisi_products(stage)


def _apply_waisi(stage, profile, live):
    import smart_port_environment as w
    import shanghai_weather
    from harbor_daylight import bind_sky
    from waisi_rain import current_amount, light_drops
    from waisi_streetlights import set_streetlights
    from waisi_crane_lighting import set_crane_lights
    from waisi_horizon import set_horizon
    from waisi_water import configure_water
    from waisi_wear import configure_wear

    path = w.WAISI_DAYLIGHT_PATH
    root = w._valid_prim(stage, path)
    sky = w._valid_prim(stage, path + "/DayHarborSky")
    sun = w._valid_prim(stage, path + "/DaySun")
    # Derive each change from the unfiltered solar profile. A minute tick
    # must not clear a shower or progressively dim the scene.
    amount = current_amount(stage)
    snow = w.current_snow_amount(stage)
    observation = shanghai_weather.current(stage)
    mode = "day" if profile["daylight"] > .05 else "night"
    angle = .65
    if amount:
        mode = "rain"
        strength = {"light": .34, "medium": .56, "heavy": .79, "torrential": 1.}[amount]
        angle = 9. + 18. * strength
        # Only a diffuse trace of the key survives under the lower deck.
        # The port lights provide warm reflections even in daytime rain.
        lamps = profile["lamp_fraction"]
        profile = dict(profile, rain_strength=strength,
                       sun=profile["sun"] * .35 * (1. - strength)**2,
                       lamp_fraction=lamps + (1. - lamps) * .28 * strength)
    elif snow:
        mode = "snow"
        strength = {"light": .26, "medium": .50, "heavy": .76, "torrential": 1.}[snow]
        angle = 12. + 21. * strength
        lamps = profile["lamp_fraction"]
        profile = dict(profile, snow_strength=strength, cloud_cover=.83 + .17 * strength,
                       sun=profile["sun"] * .19 * (1. - strength)**2,
                       lamp_fraction=lamps + (1. - lamps) * .34 * strength)
    elif observation:
        # Keep overcast and fog dry. They change the visible sky, the shadow
        # penumbra and the strength of direct sunlight independently of rain.
        mist = max(0., 1. - observation.visibility_m / 4000.)
        cover = max(observation.cloud, mist)
        angle += 17. * cover**3
        profile = dict(profile, cloud_cover=cover,
                       sun=profile["sun"] * (1. - .97 * cover**3),
                       lamp_fraction=profile["lamp_fraction"] + (1. - profile["lamp_fraction"]) * .16 * mist)
    with w._session_edit_context(stage):
        bind_sky(stage, sky, profile, path + "/Looks/HarborProceduralSky", intensity=750.)
        if amount:
            light_drops(stage, amount, profile["sky_daylight"])
        w._set_attribute(sun, "xformOp:rotateXYZ", profile["rotation"], "Float3")
        w._set_attribute(sun, "inputs:color", profile["color"], "Color3f")
        w._set_attribute(sun, "inputs:angle", angle, "Float")
        w._set_attribute(sun, "inputs:intensity", 1350 * profile["sun"], "Float")
        # Waisi yard masts switch on at 16:00 Shanghai time. At midnight
        # solar control is already at full power and takes over for dawn.
        set_streetlights(stage, profile["lamp_fraction"], yard_on=profile["hour"] >= 16.)
        set_crane_lights(stage, profile["lamp_fraction"])
        set_horizon(stage, profile)
        configure_water(stage)
        configure_wear(stage)
        _configure_waisi_products(stage)
        w._set_attribute_if_changed(root, w.ENVIRONMENT_MODE_ATTRIBUTE, mode, "Token")
        _store_clock(root, profile, live)
    return profile


def follow_clock(stage):
    now = port_now()
    return _apply_time(stage, now.hour + now.minute / 60, configure=False, live=True, day=now.date())


def apply_time(stage, hour, configure=True):
    """Select a fixed hour until the user explicitly resumes the clock."""
    import smart_port_environment as w
    day = port_now().date() if _optional_prim(stage, w.WAISI_DAYLIGHT_PATH) else None
    return _apply_time(stage, hour, configure, live=False, day=day)


def restore_time(stage, hour, live):
    """Restore the user's clock mode after a temporary lighting preview."""
    if live:
        return follow_clock(stage)
    return apply_time(stage, hour, configure=False)


def _apply_time(stage, hour, configure, live, day):
    import smart_port_environment as w
    p = lighting_at(hour, day)
    if _optional_prim(stage, w.WAISI_DAYLIGHT_PATH):
        return _apply_waisi(stage, p, live)
    procedural = _has_usd_bindings()
    mode = w.current_environment_mode(stage)
    if configure and mode in ("day", "night"):
        desired = "day" if p["daylight"] > .05 else "night"
        if mode != desired:
            w.apply_environment_mode(stage, desired)
            mode = desired
    root = w._valid_prim(stage, w.ENVIRONMENT_ROOT_PATH)
    sky = w._valid_prim(stage, w.DAY_SKY_PATH)
    sun = w._valid_prim(stage, w.DAY_SUN_PATH)
    d = p["daylight"]
    with w._session_edit_context(stage):
        _store_clock(root, p, live)
        # Keep the authored sun transform order; its existing rotateXYZ is
        # the only rotation in this project's environment layer.
        w._set_attribute(sun, "xformOp:rotateXYZ", p["rotation"], "Float3")
        if mode in ("rain", "fog"):
            if mode == "rain":
                grade = w._get_attribute_value(root, w.RAIN_AMOUNT_ATTRIBUTE, "medium")
                sky_scale, sun_scale = w.RAIN_ATMOSPHERE_PROFILES[grade][:2]
                fog_color = w.RAIN_ATMOSPHERE_PROFILES[grade][2]
            else:
                grade = w._get_attribute_value(root, w.FOG_AMOUNT_ATTRIBUTE, "medium")
                sky_scale, sun_scale = {"light":(1.08,.65),"medium":(1,.32),"heavy":(.94,.1)}[grade]
                fog_color = w.FOG_AMOUNT_BACKGROUND_COLORS[grade]
            preset = w.ENVIRONMENT_PRESETS[mode]
            w._set_attribute(sky, "inputs:intensity", preset.sky_intensity * sky_scale * (.08 + .92*d), "Float")
            w._set_attribute(sun, "inputs:intensity", preset.sun_intensity * sun_scale * p["sun"], "Float")
            for prim in stage.Traverse():
                if prim.GetTypeName() == "RenderProduct":
                    w._set_attribute(prim, "omni:rtx:fog:color", tuple(c*(.10+.90*d) for c in fog_color), "Color3f")
                    if mode == "fog":
                        w._set_attribute(prim, "omni:rtx:background:source:color",
                                         tuple((c+(1-c)*.55)*(.025+.975*d) for c in fog_color), "Color3f")
        else:
            w._set_attribute(root, w.ENVIRONMENT_MODE_ATTRIBUTE, "day" if d > .05 else "night", "Token")
            w._set_attribute(sky, "inputs:exposure", 0.0, "Float")
            if not procedural:
                w._set_attribute(sky, "inputs:intensity", 650*p["sky_strength"], "Float")
                w._set_attribute(sky, "inputs:color", tuple(a+(b-a)*d for a,b in zip((.12,.22,.55),(1,1,1))), "Color3f")
            w._set_attribute(sun, "inputs:intensity", 2200*p["sun"], "Float")
            w._set_attribute(sun, "inputs:color", p["color"], "Color3f")
            _restore_clear_sky(stage, procedural)
            for prim in stage.Traverse():
                if prim.GetTypeName() == "RenderProduct":
                    w._set_attribute(prim, "omni:rtx:background:source:color",
                                     tuple(a+(b-a)*d for a,b in zip((.008,.015,.04), w.DAY_BACKGROUND_FALLBACK_COLOR)), "Color3f")
            enabled = p["lamp_fraction"] > 0
            w._set_attribute(w._valid_prim(stage, w.NIGHT_STREET_LIGHTS_PATH), "visibility", "inherited" if enabled else "invisible", "Token")
            w._configure_rtg_floodlights(stage, enabled)
        if procedural:
            from harbor_daylight import configure as configure_daylight
            configure_daylight(stage, p, enabled=mode in ('day', 'night'))
    sync_stream_background(stage)
    return p


def reapply_if_set(stage):
    import smart_port_environment as w
    if not _environment_ready(stage):
        return
    root = _clock_root(stage)
    hour = w._get_attribute_value(root, TIME_ATTRIBUTE, None)
    if hour is not None:
        restore_time(stage, hour, follows_clock(stage))
    else:
        sync_stream_background(stage)


def build_controls(owner):
    import omni.ui as ui
    import omni.usd
    import smart_port_environment as w
    stage = omni.usd.get_context().get_stage()
    hour = current_hour(stage) if stage else 12.0
    owner._time_pending = None
    owner._time_last_apply = 0.0
    # Reading the clock isn't sufficient: light state must be initialized
    # once the stage is complete, including panels built after loading.
    owner._time_stage = None
    owner._time_product_key = None
    owner._time_settle_at = None
    owner._time_syncing = False
    owner._time_displayed = None
    with ui.HStack(height=22, spacing=6):
        owner._time_live = ui.CheckBox(width=20)
        owner._time_live.model.set_value(follows_clock(stage))
        ui.Label("Follow Beijing time (UTC+8)")
    owner._shanghai_row = ui.HStack(height=22, spacing=6, visible=False)
    with owner._shanghai_row:
        owner._shanghai_live = ui.CheckBox(width=20)
        ui.Label("Follow Shanghai weather")

    def toggle_weather(model):
        if owner._time_syncing:
            return
        import shanghai_weather
        current = omni.usd.get_context().get_stage()
        if shanghai_weather.supported(current):
            if model.get_value_as_bool():
                shanghai_weather.follow(current)
            else:
                shanghai_weather.manual(current)
                reapply_if_set(current)

    owner._shanghai_live.model.add_value_changed_fn(toggle_weather)

    def select_snow(grade):
        current = omni.usd.get_context().get_stage()
        if not _optional_prim(current, w.WAISI_DAYLIGHT_PATH):
            return
        w.apply_weather_controls(current, snow_amount=grade)
        if w.current_environment_mode(current) != "snow":
            w.apply_environment_mode(current, "snow")

    owner._snow_row = ui.HStack(height=26, spacing=4, visible=False)
    with owner._snow_row:
        for grade, label in w.SNOW_AMOUNT_LABELS.items():
            ui.Button(label, clicked_fn=lambda value=grade: select_snow(value))
    with ui.HStack(height=28, spacing=6):
        ui.Label("Time of day", width=90)
        owner._time_slider = ui.FloatSlider(min=0, max=24, step=1/60, format="%.2f h")
        owner._time_slider.model.set_value(hour)
        owner._time_label = ui.Label(_clock_label(hour), width=52)
    with ui.HStack(height=18):
        for label in ("00:00", "06:00", "12:00", "18:00", "24:00"):
            ui.Label(label)
    owner._night_row = ui.HStack(height=22, spacing=6, visible=False)
    with owner._night_row:
        owner._night_detail = ui.CheckBox(width=20)
        ui.Label("Detailed lighting in rain, snow and at night (lower FPS)")

    def change_detail(model):
        if not owner._time_syncing:
            set_night_detail(omni.usd.get_context().get_stage(), model.get_value_as_bool())

    owner._night_detail.model.add_value_changed_fn(change_detail)
    owner._adaptive_row = ui.HStack(height=22, spacing=6, visible=False)
    with owner._adaptive_row:
        owner._adaptive_dlss = ui.CheckBox(width=20)
        ui.Label("Adaptive DLSS (60 FPS target)")

    def changed(model):
        value = model.get_value_as_float()
        owner._time_label.text = _clock_label(value)
        if not owner._time_syncing:
            owner._time_pending = value
            owner._time_live.model.set_value(False)

    def toggle(model):
        if not owner._time_syncing:
            owner._time_pending = "auto" if model.get_value_as_bool() else owner._time_slider.model.get_value_as_float()

    owner._time_slider.model.add_value_changed_fn(changed)
    owner._time_live.model.add_value_changed_fn(toggle)


def _clock_label(hour):
    minutes = round(hour*60)
    return f"{minutes//60:02d}:{minutes%60:02d}"


def _sync_controls(owner, hour, live):
    if getattr(owner, "_time_slider", None) is None:
        return
    if owner._time_displayed == (hour, live):
        return
    owner._time_syncing = True
    try:
        owner._time_live.model.set_value(live)
        owner._time_slider.model.set_value(hour)
        owner._time_label.text = _clock_label(hour)
        owner._time_displayed = (hour, live)
    finally:
        owner._time_syncing = False


def tick(owner):
    """Kit update callback. Poll wall time even if the timeline is paused."""
    import omni.usd
    now = time.monotonic()
    stage = omni.usd.get_context().get_stage()
    pending = getattr(owner, "_time_pending", None)
    changed_stage = getattr(owner, "_time_stage", None) is not stage
    if stage is not None and not changed_stage and getattr(owner, "_time_water", False) and now >= owner._water_next:
        owner._water_next = now + 1 / 8
        try:
            from waisi_water import drift
            from waisi_wakes import tick_wakes
            drift(stage, now, owner._time_product_key)
            tick_wakes(stage, owner, now, owner._time_product_key)
        except RuntimeError:  # The viewport or stage can close between frames.
            owner._time_water = False
    if not changed_stage and pending is None and now < getattr(owner, "_time_next_check", 0):
        return
    if not _environment_ready(stage):
        owner._time_stage = None
        if getattr(owner, "_shanghai_row", None) is not None:
            owner._shanghai_row.visible = False
        if getattr(owner, "_snow_row", None) is not None:
            owner._snow_row.visible = False
        return
    if pending is not None and now - owner._time_last_apply < .10:
        return
    owner._time_next_check = now + .5
    product_key = _viewport_product_key(stage)
    rebind = changed_stage or product_key != getattr(owner, "_time_product_key", None)
    if rebind:
        import smart_port_environment as w
        root = _optional_prim(stage, w.WAISI_DAYLIGHT_PATH)
        owner._time_waisi = root is not None
        if getattr(owner, "_snow_row", None) is not None:
            owner._snow_row.visible = owner._time_waisi
        if getattr(owner, "_shanghai_row", None) is not None:
            import shanghai_weather
            owner._shanghai_row.visible = owner._time_waisi and shanghai_weather.supported(stage)
        if getattr(owner, "_night_row", None) is not None:
            from harbor_daylight import NIGHT_DETAIL
            owner._night_row.visible = root is not None
            owner._adaptive_row.visible = False
            if root is not None:
                owner._time_syncing = True
                try:
                    owner._night_detail.model.set_value(w._get_attribute_value(root, NIGHT_DETAIL, False))
                finally:
                    owner._time_syncing = False
        owner._time_stage = stage
        owner._time_product_key = product_key
        owner._time_settle_at = now + VIEWPORT_SETTLE_SECONDS if product_key else None
        from waisi_water import MATERIAL
        owner._time_water = _optional_prim(stage, MATERIAL) is not None
        owner._water_next = now
    # A new viewport may deliver its first frame after its product exists.
    settle_at = getattr(owner, "_time_settle_at", None)
    if settle_at is not None and now >= settle_at and _viewport_is_rendering():
        owner._time_settle_at = None
        rebind = True

    try:
        live = follows_clock(stage) if pending is None else pending == "auto"
        if live:
            minute = port_now()
            if rebind or pending is not None or minute != getattr(owner, "_time_minute", None):
                follow_clock(stage)
                owner._time_minute = minute
        elif pending is not None:
            apply_time(stage, pending)
        elif rebind:
            apply_time(stage, current_hour(stage), configure=False)
        if pending is not None:
            owner._time_pending = None
            owner._time_last_apply = now
            owner._time_displayed = None
        _sync_controls(owner, current_hour(stage), live)
    except Exception as exc:
        # A stage may close during an update. Retry on the next poll, without
        # interrupting the bridge's equipment and weather callbacks.
        owner._time_pending = None
        owner._time_product_key = None
        owner._time_minute = None
        if hasattr(owner, "_set_ui_result"):
            owner._set_ui_result(str(exc), error=True)
        else:
            print(f"[Smart Port] Time of day: {exc}")

    if getattr(owner, "_time_waisi", False):
        try:
            from shanghai_weather import tick as weather_tick
            weather_tick(owner, stage, now)
        except Exception as exc:
            # The stage or control window may be closing. Keep the RTG
            # bridge and clock running independently of weather.
            if not getattr(owner, "_weather_tick_failed", False):
                print(f"[Smart Port] Shanghai weather update: {exc}")
            owner._weather_tick_failed = True
        else:
            owner._weather_tick_failed = False
        try:
            from waisi_performance import update
            update(owner, stage, now)
        except (ImportError, RuntimeError, AttributeError):
            # No viewport during stage teardown or an offline USD conversion.
            pass
