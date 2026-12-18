"""Scale DLSS on the main Waisi viewport at the clock's 2 Hz polling rate."""
import math

STREAM_TARGET = "/smartport/webrtc/adaptiveTargetFps"
MODE = "omni:rtx:post:dlss:execMode"
LEVELS = ("quality", "balanced", "performance")


class FrameBudget:
    """Require sustained load, and leave time for reconstruction after a switch."""

    def __init__(self, target, now):
        self.target = target
        self.ready = now + 2.0
        self.last = now
        self.low = self.high = self.capped = 0
        self.probe_delay = 20
        self.upgraded = -math.inf

    def sample(self, mode, fps, now):
        gap = now - self.last
        self.last = now
        if gap > 1.5 or now < self.ready or not fps or not math.isfinite(fps) or fps <= 0:
            self.low = self.high = self.capped = 0
            return mode
        index = 0 if mode == "auto" else LEVELS.index(mode)
        ratio = fps / self.target
        self.low = self.low + 1 if ratio < .90 else 0
        self.high = self.high + 1 if ratio >= 1.25 else 0
        self.capped = self.capped + 1 if ratio >= .98 else 0
        if self.low >= 3 and index < len(LEVELS) - 1:
            # A capped stream cannot advertise spare GPU headroom. Back off
            # if a trial at the next higher quality immediately failed.
            self.probe_delay = min(240, 2 * self.probe_delay) if now - self.upgraded < 10 else 20
            index += 1
        elif index and (self.high >= 6 or self.capped >= 2 * self.probe_delay):
            self.upgraded = now
            index -= 1
        else:
            return mode
        self.ready = now + 1.5
        self.low = self.high = self.capped = 0
        return LEVELS[index]


class ViewportBudget:
    def __init__(self, attr, target, now):
        self.attr = attr
        self.budget = FrameBudget(target, now)
        self.mode = attr.Get()
        session = attr.GetPrim().GetStage().GetSessionLayer()
        previous = session.GetAttributeAtPath(attr.GetPath())
        self.original = previous.default if previous and previous.HasDefaultValue() else None
        self.changed = False
        self.overridden = False

    def poll(self, fps, now):
        if self.overridden or self.attr.Get() != self.mode:
            # Respect manual Kit edits until the user explicitly re-enables us.
            self.overridden = True
            return
        product = self.attr.GetPrim()
        if product.GetAttribute("omni:rtx:rt:ecoMode:enabled").Get():
            idle = product.GetAttribute("omni:rtx:rt:ecoMode:maxFramesWithoutChange").Get()
            if idle is None or idle <= 30:
                return
        desired = self.budget.sample(self.mode, fps, now)
        if desired != self.mode:
            from pxr import Usd
            stage = product.GetStage()
            with Usd.EditContext(stage, stage.GetSessionLayer()):
                if self.attr.Set(desired):
                    self.mode = desired
                    self.changed = True

    def restore(self):
        if self.changed and not self.overridden and self.attr and self.attr.Get() == self.mode:
            from pxr import Usd
            stage = self.attr.GetPrim().GetStage()
            with Usd.EditContext(stage, stage.GetSessionLayer()):
                if self.original is None:
                    self.attr.Clear()
                else:
                    self.attr.Set(self.original)
            self.changed = False


def update(owner, stage, now):
    import carb.settings
    from omni.kit.viewport.utility import get_viewport_from_window_name

    settings = carb.settings.get_settings()
    stream = settings.get(STREAM_TARGET)
    row = getattr(owner, "_adaptive_row", None)
    desktop = stream is None and row is not None and not settings.get("/smartport/webrtc/browserAgentOnly")
    state = getattr(owner, "_frame_budget", None)
    if not desktop and not stream and not state:
        if row is not None and row.visible:
            row.visible = False
        return
    viewport = get_viewport_from_window_name("Viewport")
    product = None
    if viewport and viewport.stage == stage and viewport.render_product_path:
        product = stage.GetPrimAtPath(viewport.render_product_path)
    attr = None
    if product and product.GetAttribute("omni:rtx:post:aa:op").Get() == "dlss":
        attr = product.GetAttribute(MODE)
    if row is not None:
        row.visible = bool(desktop and attr and attr.Get() in (*LEVELS, "auto"))
    if desktop and row.visible:
        model = owner._adaptive_dlss.model
        if getattr(owner, "_adaptive_product", None) != attr:
            owner._adaptive_product = attr
            model.set_value(attr.Get() == "auto")
        target = 60 if model.get_value_as_bool() else 0
    else:
        target = stream or 0
    if state and (state.attr != attr or state.budget.target != target):
        state.restore()
        state = owner._frame_budget = None
    if not target or not attr or attr.Get() not in (*LEVELS, "auto"):
        return
    if not state:
        state = owner._frame_budget = ViewportBudget(attr, target, now)
    state.poll(viewport.fps, now)
    if desktop and state.overridden:
        model.set_value(False)
        owner._frame_budget = None
