"""WebRTC presets must advertise resize support and retain requested sizes."""
import importlib.util
import os
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "omniverse/scripts/rtg_viewport_only_livestream.py"
spec = importlib.util.spec_from_file_location("rtg_livestream_resolution_test", SCRIPT)
stream = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stream)


@pytest.fixture
def settings(monkeypatch):
    values = {}
    carb = ModuleType("carb")
    settings_module = ModuleType("carb.settings")
    settings_module.get_settings = lambda: SimpleNamespace(set=values.__setitem__)
    carb.settings = settings_module
    monkeypatch.setitem(sys.modules, "carb", carb)
    monkeypatch.setitem(sys.modules, "carb.settings", settings_module)
    return values


def test_stream_accepts_browser_resize_and_os_clamped_frames(settings):
    stream._configure_livestream(width=2560, height=1440)
    assert settings["/exts/omni.kit.livestream.app/primaryStream/allowDynamicResize"] is True
    assert settings["/app/window/width"] == 2560
    assert settings["/app/window/height"] == 1440


def test_fixed_size_stream_can_explicitly_opt_out(settings):
    stream._configure_livestream(allow_dynamic_resize=False)
    assert settings["/exts/omni.kit.livestream.app/primaryStream/allowDynamicResize"] is False


def test_live_fix_only_changes_resize_capability(settings):
    stream.enable_livestream_dynamic_resize()
    assert settings == {"/exts/omni.kit.livestream.app/primaryStream/allowDynamicResize": True}


@pytest.mark.parametrize("preset,size", [("1080p", (1920, 1080)), ("2k", (2560, 1440))])
def test_presets_request_their_named_resolution(monkeypatch, preset, size):
    monkeypatch.setattr(stream, "start_viewport_only_livestream", lambda **kwargs: kwargs)
    result = getattr(stream, "start_viewport_only_livestream_" + preset)(hide_kit_ui=False)
    assert (result["width"], result["height"]) == size
    assert result["hide_kit_ui"] is False


def test_qhd_preset_preserves_explicit_overrides(monkeypatch):
    monkeypatch.setattr(stream, "start_viewport_only_livestream", lambda **kwargs: kwargs)
    result = stream.start_viewport_only_livestream_2k(width=1280, height=720, target_fps=30)
    assert (result["width"], result["height"], result["target_fps"]) == (1280, 720, 30)


@pytest.fixture(scope="module")
def usd_plugins():
    pytest.importorskip("pxr.Usd")
    from pxr import Plug

    # USD discovers schema definitions once, before composing its first stage.
    kit = Path(os.getenv("SMARTPORT_KIT_ROOT", "D:/Software/kit-app-template"))
    extensions = kit / "_build/windows-x86_64/release/extscache"
    plugin = next(extensions.glob("omni.usd.schema.render_settings.rtx-*/usd_plugins"), None)
    if plugin:
        Plug.Registry().RegisterPlugins(str(plugin))


def test_performance_profile_only_changes_dlss_mode(usd_plugins):
    from pxr import Gf, Usd, UsdRender

    stage = Usd.Stage.CreateInMemory()
    product = UsdRender.Product.Define(stage, "/Render/Product")
    product.CreateResolutionAttr(Gf.Vec2i(1920, 1080))
    root_before = stage.GetRootLayer().ExportToString()

    assert stream.apply_balanced_render_profile(stage, product.GetPath())
    overrides = {attr.GetName(): attr.Get() for attr in product.GetPrim().GetAuthoredAttributes()}
    assert overrides["omni:rtx:post:dlss:execMode"] == "balanced"

    assert stream.apply_balanced_render_profile(stage, product.GetPath(), dlss_mode="performance")
    overrides["omni:rtx:post:dlss:execMode"] = "performance"
    assert {attr.GetName(): attr.Get() for attr in product.GetPrim().GetAuthoredAttributes()} == overrides
    assert stage.GetRootLayer().ExportToString() == root_before


@pytest.mark.parametrize("fleet_options", [{"iecs_primary": True}, {"edge_jobs": True}])
def test_quality_requires_renderer_schema_and_keeps_other_products_unchanged(usd_plugins, fleet_options):
    from pxr import Gf, Usd, UsdRender

    stage = Usd.Stage.CreateInMemory()
    product = UsdRender.Product.Define(stage, "/Render/Stream")
    other = UsdRender.Product.Define(stage, "/Render/Other")
    product.CreateResolutionAttr(Gf.Vec2i(2560, 1440))
    # A plain product accepts arbitrary attributes without registering them with RTX.
    root_before = stage.GetRootLayer().ExportToString()
    assert not stream.apply_balanced_render_profile(stage, product.GetPath(), dlss_mode="quality")
    assert not stream.read_stream_render_quality(stage, product.GetPath())["settings"]
    assert stage.GetRootLayer().ExportToString() == root_before

    schemas = ("OmniRtxSettingsRtAdvancedAPI_1", "OmniRtxPostDebugSettingsAPI_1",
               "OmniRtxPostDofAPI_1", "OmniRtxPostMotionBlurAPI_1", "OmniRtxDebugSettingsAPI_1")
    if not Usd.SchemaRegistry().FindAppliedAPIPrimDefinition(schemas[0]):
        pytest.skip("requires the Kit RTX RenderProduct schema")
    for schema in schemas:
        assert product.GetPrim().ApplyAPI(schema)
    root_before = stage.GetRootLayer().ExportToString()
    assert stream.apply_balanced_render_profile(stage, product.GetPath(), dlss_mode="quality")
    state = stream.read_stream_render_quality(stage, product.GetPath())
    assert state["resolution"] == [2560, 1440]
    assert state["settings"] == {
        "omni:rtx:post:aa:op": "dlss", "omni:rtx:post:dlss:execMode": "quality",
        "omni:rtx:post:aa:sharpness": pytest.approx(.65),
        "omni:rtx:post:motionblur:enabled": False, "omni:rtx:post:dof:overrideEnabled": True,
        "omni:rtx:post:dof:enabled": False, "omni:rtx:dlss:frameGeneration": False,
    }
    assert not stream.read_stream_render_quality(stage, other.GetPath())["settings"]
    assert stage.GetRootLayer().ExportToString() == root_before

    assert stream.apply_balanced_render_profile(stage, product.GetPath(), dlss_mode="quality", **fleet_options)
    dedicated = stream.read_stream_render_quality(stage, product.GetPath())
    assert dedicated["resolution"] == state["resolution"]
    assert dedicated["settings"] == {
        **state["settings"],
        "omni:rtx:rt:directLighting:samples": 1,
        "omni:rtx:rt:indirectdiffuse:maxBounces": 1,
        "omni:rtx:reflections:halfResolution": True,
    }
    assert not stream.read_stream_render_quality(stage, other.GetPath())["settings"]
    assert stage.GetRootLayer().ExportToString() == root_before


def test_fixed_primary_texture_waits_for_hydra_and_matches_the_product(usd_plugins):
    from pxr import Gf, Usd, UsdRender

    stage = Usd.Stage.CreateInMemory()
    product = UsdRender.Product.Define(stage, "/Render/Stream")
    product.CreateResolutionAttr(Gf.Vec2i(1280, 720))
    root_before = stage.GetRootLayer().ExportToString()

    class DelayedTexture:
        fill_frame, resolution_scale = True, .5
        actual = 1280, 720
        frames = 0

        @property
        def resolution(self):
            return self.actual

        @resolution.setter
        def resolution(self, value):
            self.requested = value

        async def next_update_async(self):
            self.frames += 1
            if self.frames == 3:
                self.actual = self.requested

    viewport = DelayedTexture()
    viewport.stage, viewport.render_product_path = stage, product.GetPath()
    # The fake Kit update completes inline on each turn.
    fit = stream.fit_fixed_stream_texture(viewport, viewport, 3840, 2160)
    assert list(fit.__await__()) == []
    assert (viewport.fill_frame, viewport.resolution_scale, viewport.frames) == (False, 1., 3)
    assert viewport.resolution == tuple(product.GetResolutionAttr().Get()) == (3840, 2160)
    assert stage.GetRootLayer().ExportToString() == root_before
