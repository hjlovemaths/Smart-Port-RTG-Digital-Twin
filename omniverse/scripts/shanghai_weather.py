"""Poll Shanghai observations off the Kit thread. Only tick() edits the active scene."""
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import queue
import threading
import time
from weakref import WeakKeyDictionary

from harbor_sun import PORT_ZONE
import shanghai_metar as metar


PORT = Path(__file__).resolve().parents[1] / "scenes/waisi.usda"
POLL_SECONDS = 600
RETRY_SECONDS = 120
_sessions = WeakKeyDictionary()


@dataclass
class _Session:
    automatic: bool = True
    report: metar.Observation | None = None
    pending: queue.SimpleQueue | None = None
    next_check: float = 0.
    error: str = ""


def supported(stage):
    # Other projects, including Sim2Real, also compose parts of this survey.
    return bool(stage and Path(stage.GetRootLayer().realPath) == PORT)


def _session(stage):
    if stage not in _sessions:
        _sessions[stage] = _Session()
    return _sessions[stage]


def current(stage):
    state = _sessions.get(stage)
    return state.report if state and state.automatic else None


def manual(stage):
    """Discard a pending reply too, even if the operator selected the same mode."""
    if supported(stage):
        _sessions[stage] = _Session(automatic=False)


def follow(stage, *, sync_time=False):
    if not supported(stage):
        raise ValueError("请先打开外四港区 waisi.usda。")
    if sync_time:
        from smart_port_time_of_day import follow_clock
        follow_clock(stage)
    state = _session(stage)
    state.automatic = True
    if state.error:
        state.next_check = 0.
    return {"follow_weather": True}


def _read(reply):
    # No USD stage, viewport, user credentials or UI objects on this thread.
    try:
        reply.put((metar.fetch(), ""))
    except Exception as exc:
        reply.put((None, type(exc).__name__))


def _apply(stage, report):
    import smart_port_environment as w
    from waisi_rain import set_mode

    root = stage.GetPrimAtPath(w.WAISI_DAYLIGHT_PATH)
    mode = "day"
    with w._session_edit_context(stage):
        wind = report.wind_mps if report else w.DEFAULT_WIND_SPEED_MPS
        w._set_attribute_if_changed(root, w.WIND_SPEED_ATTRIBUTE, wind, "Float")
        if report and report.snow:
            mode = "snow"
            w._set_attribute_if_changed(root, w.SNOW_AMOUNT_ATTRIBUTE, report.snow, "Token")
        elif report and report.rain:
            mode = "rain"
            w._set_attribute_if_changed(root, w.RAIN_AMOUNT_ATTRIBUTE, report.rain, "Token")
    # set_mode restores the current manual or wall-clock time and rebuilds
    # the dome, lamps and all render products using the new observation.
    set_mode(stage, mode)


def _poll(stage, state, now):
    previous = state.report
    if state.pending is not None:
        try:
            report, error = state.pending.get_nowait()
        except queue.Empty:
            pass
        else:
            state.pending = None
            if report and (not previous or report.observed_at >= previous.observed_at):
                state.report = report
            state.error = error
            state.next_check = now + (RETRY_SECONDS if error else POLL_SECONDS)
            if error:
                print(f"[Smart Port] Shanghai weather unavailable ({error}), retry in {RETRY_SECONDS}s")
    if state.report and time.time() - state.report.observed_at > metar.MAX_AGE:
        state.report = None
        state.error = "expired"
        state.next_check = 0.
    if previous != state.report:
        try:
            _apply(stage, state.report)
        except Exception:
            state.report = previous
            state.error = "scene"
            state.next_check = now + RETRY_SECONDS
            raise
        print("[Smart Port] " + describe(stage))
    if state.pending is None and now >= state.next_check:
        reply = queue.SimpleQueue()
        threading.Thread(target=_read, args=(reply,), name="ShanghaiWeather", daemon=True).start()
        state.pending = reply


def describe(stage):
    if not supported(stage):
        return "当前场景未启用上海天气同步。"
    import smart_port_environment as w
    import smart_port_time_of_day as clock

    state = _session(stage)
    when = clock._clock_label(clock.current_hour(stage))
    timing = "上海时间" if clock.follows_clock(stage) else "固定时间"
    if not state.automatic:
        root = stage.GetPrimAtPath(w.WAISI_DAYLIGHT_PATH)
        grade = w._get_attribute_value(root, w.RAIN_AMOUNT_ATTRIBUTE, w.DEFAULT_RAIN_AMOUNT)
        labels = dict(light="小雨", medium="中雨", heavy="大雨", torrential="暴雨")
        snow = w.current_snow_amount(stage)
        label = labels.get(grade, "雨天") if w.current_environment_mode(stage) == "rain" else "无降水"
        if snow:
            label = w.SNOW_AMOUNT_ZH[snow]
        return f"场景为手动天气（{label}），{timing} {when}。"
    obs = state.report
    if not obs:
        status = "暂无有效观测，稍后自动重试" if state.error else "正在获取上海天气"
        return f"{status}，{timing} {when}。"
    station = "浦东机场" if obs.station == "ZSPD" else "虹桥机场"
    stamp = datetime.fromtimestamp(obs.observed_at, PORT_ZONE)
    note = "，更新失败，暂用上次观测" if state.error else ""
    return (f"{station} {stamp:%H:%M} 观测为{obs.label}，风速 {obs.wind_mps:.1f} 米/秒"
            f"{note}。场景{timing} {when}。")


def _sync_controls(owner, stage, state):
    import smart_port_environment as w

    root = stage.GetPrimAtPath(w.WAISI_DAYLIGHT_PATH)
    rain = w._get_attribute_value(root, w.RAIN_AMOUNT_ATTRIBUTE, w.DEFAULT_RAIN_AMOUNT)
    wind = w._get_attribute_value(root, w.WIND_SPEED_ATTRIBUTE, w.DEFAULT_WIND_SPEED_MPS)
    ready = getattr(owner, "_weather_callbacks_ready", False)
    owner._weather_callbacks_ready = False
    owner._time_syncing = True
    try:
        if getattr(owner, "_shanghai_live", None) is not None:
            checkbox = owner._shanghai_live
            if checkbox.model.get_value_as_bool() != state.automatic:
                checkbox.model.set_value(state.automatic)
            checkbox.tooltip = describe(stage)
        if ready:
            model = owner._rain_amount_combo.model.get_item_value_model()
            index = tuple(w.RAIN_AMOUNT_LABELS).index(rain)
            if model.get_value_as_int() != index:
                model.set_value(index)
            model = owner._wind_speed_field.model
            if abs(model.get_value_as_float() - wind) > .001:
                model.set_value(wind)
    finally:
        owner._time_syncing = False
        owner._weather_callbacks_ready = ready


def tick(owner, stage, now):
    if not supported(stage) or getattr(owner, "_weather_apply_pending", False):
        return
    state = _session(stage)
    if state.automatic:
        _poll(stage, state, now)
    _sync_controls(owner, stage, state)
