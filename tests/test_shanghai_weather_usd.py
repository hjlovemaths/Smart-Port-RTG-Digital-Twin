"""Exercise RTG startup, observation changes and late replies against the Waisi stage."""
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import sys

import pytest

pytest.importorskip("pxr")
from pxr import Usd, UsdRender  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "omniverse/scripts"))
import rain_pavement  # noqa: E402
import shanghai_metar as metar  # noqa: E402
import shanghai_weather as live  # noqa: E402
import smart_port_environment as env  # noqa: E402
import smart_port_time_of_day as clock  # noqa: E402
import waisi_snow  # noqa: E402


NOW = 1797584400
RAIN = metar.Observation("ZSPD", NOW, "小雨", "light", .44, 6000., 8.)
SNOW = metar.Observation("ZSPD", NOW, "大雪", None, 1., 240., 6., snow="heavy")
FOG = metar.Observation("ZSSS", NOW, "雾", None, 1., 250., 1.)
CLEAR = metar.Observation("ZSPD", NOW, "晴", None, 0., 10000., 0.)


@pytest.fixture
def port(monkeypatch):
    stage = Usd.Stage.OpenMasked(str(live.PORT), Usd.StagePopulationMask([
        env.WAISI_DAYLIGHT_PATH, env.WEATHER_ROOT_PATH, waisi_snow.ROOT, "/Render",
    ]))
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        UsdRender.Product.Define(stage, "/Render/Port")
    usd = SimpleNamespace(get_context=lambda: SimpleNamespace(get_stage=lambda: stage))
    monkeypatch.setitem(sys.modules, "omni", SimpleNamespace(usd=usd))
    monkeypatch.setitem(sys.modules, "omni.usd", usd)
    monkeypatch.setattr(clock, "port_now", lambda: datetime(2026, 12, 18, 17, 29))
    monkeypatch.setattr(live, "time", SimpleNamespace(time=lambda: NOW))
    # Capture the worker target, so the tests can deliver replies deterministically.
    monkeypatch.setattr(live, "threading", SimpleNamespace(Thread=Mock()))
    monkeypatch.setattr(metar, "fetch", Mock(side_effect=AssertionError("Unexpected network call")))
    yield stage
    assert not stage.GetRootLayer().dirty and not stage.GetCompositionErrors()


def submit(stage, owner, report, start):
    live.tick(owner, stage, start)
    live._session(stage).pending.put((report, "" if report else "TimeoutError"))
    live.tick(owner, stage, start + 1)


def test_clear_afternoon_does_not_fog_out_the_sky(port):
    owner = SimpleNamespace()
    clock.apply_time(port, 15 + 37 / 60)
    product = port.GetPrimAtPath("/Render/Port")
    density = product.GetAttribute("omni:rtx:fog:distanceDensity")
    end = product.GetAttribute("omni:rtx:fog:endDist")
    tint = product.GetAttribute("omni:rtx:fog:color")
    for i, distance in enumerate((4000., 10000., 16000.)):
        submit(port, owner, replace(CLEAR, visibility_m=distance), i * 610)
        assert end.Get() == distance
        assert 0 < density.Get() * end.Get() < 220.
        assert tint.Get()[0] < tint.Get()[1] < tint.Get()[2]
    clear = density.Get()
    submit(port, owner, RAIN, 1830)
    assert clear < density.Get() and density.Get() * end.Get() < 350.
    submit(port, owner, FOG, 2440)
    assert density.Get() > .8 and end.Get() == FOG.visibility_m
    submit(port, owner, CLEAR, 3050)
    assert density.Get() < .03 and end.Get() == CLEAR.visibility_m
    assert clock.current_hour(port) == pytest.approx(15 + 37 / 60)


def test_startup_and_automatic_rain_fog_and_sun(port, monkeypatch):
    owner = SimpleNamespace()
    monkeypatch.setattr(clock, "time", SimpleNamespace(monotonic=lambda: 0.))
    clock.tick(owner)
    assert clock.follows_clock(port) and clock.current_hour(port) == pytest.approx(17 + 29/60)
    live.threading.Thread.assert_called_once()
    assert not live.current(port)
    submit(port, owner, RAIN, 1)
    assert env.current_environment_mode(port) == "rain"
    assert rain_pavement.rain_layer(port)
    assert "浦东机场" in live.describe(port)
    root = port.GetPrimAtPath(env.WAISI_DAYLIGHT_PATH)
    assert root.GetAttribute(env.RAIN_AMOUNT_ATTRIBUTE).Get() == "light"
    assert root.GetAttribute(env.WIND_SPEED_ATTRIBUTE).Get() == 8.
    product = port.GetPrimAtPath("/Render/Port")
    assert product.GetAttribute("omni:rtx:fog:endDist").Get() == 6000.
    live.tick(owner, port, live.POLL_SECONDS)
    live.threading.Thread.assert_called_once()
    clock.apply_time(port, 12.)
    submit(port, owner, FOG, live.POLL_SECONDS + 2)
    assert not rain_pavement.rain_layer(port)
    assert "虹桥机场" in live.describe(port) and "固定时间" in live.describe(port)
    assert product.GetAttribute("omni:rtx:fog:endDist").Get() == 250.
    sky = root.GetChild("Looks").GetChild("HarborProceduralSky").GetChild("Shader")
    sun = root.GetChild("DaySun").GetAttribute("inputs:intensity")
    cloud = sky.GetAttribute("inputs:cloud_cover")
    dim = sun.Get()
    assert cloud.Get() == 1.
    submit(port, owner, CLEAR, 2 * live.POLL_SECONDS + 4)
    assert cloud.Get() == 0. and sun.Get() > dim
    assert not clock.follows_clock(port) and clock.current_hour(port) == 12.


def test_rain_to_snow_at_night_with_observed_visibility_and_manual_takeover(port):
    owner = SimpleNamespace()
    clock.apply_time(port, 22.)
    submit(port, owner, RAIN, 1)
    submit(port, owner, SNOW, live.POLL_SECONDS + 3)
    assert env.current_snow_amount(port) == "heavy" and "大雪" in live.describe(port)
    assert waisi_snow.snow_layer(port) and not rain_pavement.rain_layer(port)
    assert port.GetPrimAtPath(env.RAIN_EFFECT_PATH).GetAttribute("visibility").Get() == "invisible"
    product = port.GetPrimAtPath("/Render/Port")
    assert product.GetAttribute("omni:rtx:fog:endDist").Get() == 240.
    root = port.GetPrimAtPath(env.WAISI_DAYLIGHT_PATH)
    assert root.GetAttribute(env.WIND_SPEED_ATTRIBUTE).Get() == 6.
    assert clock.current_hour(port) == 22. and not clock.follows_clock(port)
    env.apply_weather_controls(port, snow_amount="暴雪")
    assert "暴雪" in live.describe(port) and "手动" in live.describe(port)
    assert product.GetAttribute("omni:rtx:fog:endDist").Get() == 80.
    live.follow(port)
    submit(port, owner, CLEAR, 2000)
    assert env.current_environment_mode(port) == "night"
    assert not waisi_snow.snow_layer(port) and not rain_pavement.rain_layer(port)


def test_manual_selection_owns_scene_even_with_late_response(port):
    owner = SimpleNamespace()
    clock.apply_time(port, 22.)
    live.tick(owner, port, 0)
    reply = live._session(port).pending
    env.apply_environment_mode(port, "day")
    reply.put((RAIN, ""))
    live.tick(owner, port, 1000)
    assert "手动" in live.describe(port)
    assert env.current_environment_mode(port) == "night" and not live.current(port)
    live.follow(port)
    submit(port, owner, RAIN, 1001)
    assert live.current(port) == RAIN and clock.current_hour(port) == 22.
    env.apply_weather_controls(port, rain_amount="heavy")
    assert live.current(port) is None and "大雨" in live.describe(port)
    live.follow(port, sync_time=True)
    assert clock.follows_clock(port)
    assert clock.current_hour(port) == pytest.approx(17 + 29/60)


def test_outage_retains_fresh_data_then_expires_and_recovers(port, monkeypatch):
    owner = SimpleNamespace()
    submit(port, owner, RAIN, 1)
    submit(port, owner, None, 610)
    assert "上次观测" in live.describe(port)
    assert live.current(port) == RAIN and rain_pavement.rain_layer(port)
    assert live._session(port).next_check == 611 + live.RETRY_SECONDS
    monkeypatch.setattr(live.time, "time", lambda: NOW + metar.MAX_AGE + 1)
    live.tick(owner, port, 620)
    assert not live.current(port) and not rain_pavement.rain_layer(port)
    assert "暂无有效观测" in live.describe(port)
    monkeypatch.setattr(live.time, "time", lambda: NOW)
    submit(port, owner, CLEAR, 622)
    assert live.current(port) == CLEAR and not live._session(port).error


def test_exclude_other_stages_and_pending_panel_changes(port):
    other = Usd.Stage.CreateInMemory()
    other.DefinePrim(env.WAISI_DAYLIGHT_PATH)
    with pytest.raises(ValueError):
        live.follow(other)
    live.tick(SimpleNamespace(), other, 1)
    live.tick(SimpleNamespace(_weather_apply_pending=True), port, 1)
    live.threading.Thread.assert_not_called()
