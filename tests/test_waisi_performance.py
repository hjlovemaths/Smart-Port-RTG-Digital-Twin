from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "omniverse/scripts"))
import waisi_performance as perf  # noqa: E402


def test_monitor_sky_refresh_and_daytime_mist_keep_lighting_budget(monkeypatch):
    Usd = pytest.importorskip("pxr.Usd")
    from pxr import UsdRender
    import harbor_daylight
    import shanghai_weather
    stage = Usd.Stage.CreateInMemory()
    stage.DefinePrim('/World/KitDaylight', 'Scope')
    monitor = UsdRender.Product.Define(stage, '/Render/Main').GetPrim()
    driver = UsdRender.Product.Define(stage, '/Render/Driver').GetPrim()
    original = stage.GetRootLayer().ExportToString()
    perf.configure_monitor_product(monitor)
    cache = 'omni:rtx:rtpt:lightcache:cached:enabled'
    for distance in (10000., 2000., 10000.):
        monkeypatch.setattr(shanghai_weather, 'current', lambda _: SimpleNamespace(visibility_m=distance))
        for product in (monitor, driver):
            with Usd.EditContext(stage, stage.GetSessionLayer()):
                harbor_daylight.configure_sky_product(product, estuary=True)
        state = perf.monitor_profile(monitor)
        assert state[cache] is False
        assert state['omni:rtx:rtpt:maxBounces'] == 2
        assert state['omni:rtx:rtpt:maxRoughness'] == .25
        assert driver.GetAttribute(cache).Get() == (distance >= 4000.)
        assert driver.GetAttribute('omni:rtx:rtpt:maxBounces').Get() == 4
    assert stage.GetRootLayer().ExportToString() == original


def test_warmup_transient_and_missing_frames_do_not_lower_quality():
    budget = perf.FrameBudget(60, 0)
    for i, fps in enumerate((10, 10, 10, 20, 20, 0, 20, 20, float("nan"), 30, 60, 54), 1):
        assert budget.sample("auto", fps, i / 2) == "auto"
    assert budget.sample("auto", 30, 7) == "auto"
    assert budget.sample("auto", 30, 7.5) == "auto"
    assert budget.sample("auto", 30, 20) == "auto"


def test_steps_in_both_directions_with_settle_time():
    budget = perf.FrameBudget(60, 0)
    mode = "quality"
    changes = []
    for i in range(1, 40):
        desired = budget.sample(mode, 39 if i <= 16 else 80, i / 2)
        if mode != desired:
            changes.append((i / 2, desired))
            mode = desired
    assert changes == [(3., "balanced"), (5.5, "performance"), (11., "balanced"), (15., "quality")]


def test_capped_stream_retries_less_often_after_failed_trial():
    budget = perf.FrameBudget(30, 0)
    mode = "balanced"
    probes = []
    for i in range(1, 180):
        desired = budget.sample(mode, 29.95 if mode == "balanced" else 23, i / 2)
        if mode != desired and desired == "quality":
            probes.append(i / 2)
        mode = desired
    assert probes == [21.5, 65.]


@pytest.mark.parametrize("session_mode", [None, "quality"])
def test_session_override_release_idle_and_manual_edits(session_mode):
    Usd = pytest.importorskip("pxr.Usd")
    from pxr import Sdf, UsdRender
    stage = Usd.Stage.CreateInMemory()
    product = UsdRender.Product.Define(stage, "/Render/Main").GetPrim()
    mode = product.CreateAttribute(perf.MODE, Sdf.ValueTypeNames.Token)
    mode.Set("auto")
    idle = product.CreateAttribute("omni:rtx:rt:ecoMode:enabled", Sdf.ValueTypeNames.Bool)
    idle.Set(True)
    product.CreateAttribute("omni:rtx:rt:ecoMode:maxFramesWithoutChange", Sdf.ValueTypeNames.Int).Set(30)
    layer = stage.GetSessionLayer()
    if session_mode:
        with Usd.EditContext(stage, layer):
            mode.Set(session_mode)
    state = perf.ViewportBudget(mode, 60, 0)
    for i in range(1, 15):
        state.poll(18, i / 2)
    assert mode.Get() == (session_mode or "auto")
    idle.Set(False)
    root = stage.GetRootLayer().ExportToString()
    for i in range(15, 30):
        state.poll(30, i / 2)
    assert mode.Get() == "performance"
    state.restore()
    assert mode.Get() == (session_mode or "auto")
    if session_mode is None:
        spec = layer.GetAttributeAtPath(mode.GetPath())
        assert not spec or not spec.HasDefaultValue()

    state = perf.ViewportBudget(mode, 60, 20)
    for i in range(41, 48):
        state.poll(30, i / 2)
    assert mode.Get() == "balanced"
    with Usd.EditContext(stage, layer):
        mode.Set("quality")
    for i in range(48, 64):
        state.poll(20, i / 2)
    state.restore()
    assert state.overridden and mode.Get() == "quality"
    assert stage.GetRootLayer().ExportToString() == root


def test_only_main_viewport_changes_and_explicit_profiles_win(monkeypatch):
    Usd = pytest.importorskip("pxr.Usd")
    from pxr import Sdf, UsdRender

    stage = Usd.Stage.CreateInMemory()
    main = UsdRender.Product.Define(stage, "/Render/Main").GetPrim()
    driver = UsdRender.Product.Define(stage, "/Render/Driver").GetPrim()
    for product in (main, driver):
        product.CreateAttribute("omni:rtx:post:aa:op", Sdf.ValueTypeNames.Token).Set("dlss")
        product.CreateAttribute(perf.MODE, Sdf.ValueTypeNames.Token).Set("auto")
    vp = SimpleNamespace(stage=stage, render_product_path=main.GetPath(), fps=30.)
    config = {perf.STREAM_TARGET: 0}
    carb = ModuleType("carb")
    carb.settings = SimpleNamespace(get_settings=lambda: config)
    utility = ModuleType("omni.kit.viewport.utility")
    utility.get_viewport_from_window_name = lambda name: vp if name == "Viewport" else None
    for module, value in (("carb", carb), ("carb.settings", carb.settings), (utility.__name__, utility)):
        monkeypatch.setitem(sys.modules, module, value)
    model = SimpleNamespace(set_value=lambda value: setattr(model, "enabled", value),
                            get_value_as_bool=lambda: model.enabled)
    owner = SimpleNamespace(_adaptive_row=SimpleNamespace(visible=False), _adaptive_dlss=SimpleNamespace(model=model))
    for i in range(15):
        perf.update(owner, stage, i / 2)
    assert not owner._adaptive_row.visible
    assert main.GetAttribute(perf.MODE).Get() == "auto"
    config[perf.STREAM_TARGET] = 60
    for i in range(15, 30):
        perf.update(owner, stage, i / 2)
    assert main.GetAttribute(perf.MODE).Get() == "performance"
    assert driver.GetAttribute(perf.MODE).Get() == "auto"
    config[perf.STREAM_TARGET] = 0
    perf.update(owner, stage, 15.)
    assert main.GetAttribute(perf.MODE).Get() == "auto"
    config.clear()
    for i in range(31, 46):
        perf.update(owner, stage, i / 2)
    assert owner._adaptive_row.visible and model.enabled
    assert main.GetAttribute(perf.MODE).Get() == "performance"
    model.enabled = False
    perf.update(owner, stage, 23.)
    assert main.GetAttribute(perf.MODE).Get() == "auto"
    assert driver.GetAttribute(perf.MODE).Get() == "auto"
