"""Omniverse controls for the isolated RTG220 grab replay stage."""

import asyncio
import logging
import math

from sim2real_physx_process import Sim2RealError, isaac_root, solve
from sim2real_physx_worker import DEFAULTS, PHASES, Geometry, read_parameters


LOGGER = logging.getLogger(__name__)
ROOT = '/World/Sim2Real'
CAMERAS = {
    '全景': ROOT + '/Cameras/Overview',
    '观摆视角': ROOT + '/Cameras/Sway',
}
FIELDS = (
    ('massKg', '箱重', 'kg'),
    ('ropeLengthM', '转运绳长', 'm'),
    ('ropeDamping', '绳索摆动阻尼', '1/s'),
    ('windSpeedMps', '风速', 'm/s'),
    ('windDirectionDeg', '风向', '°'),
    ('trolleySpeedMps', '小车速度', 'm/s'),
    ('hoistSpeedMps', '吊具速度', 'm/s'),
)


class Sim2RealPanel:
    """Manage the native window and one session-only motion layer for its stage."""

    def __init__(self, stage):
        import omni.kit.app
        import omni.timeline
        import omni.ui as ui
        import omni.usd

        self.stage = stage
        self._app = omni.kit.app.get_app()
        self._context = omni.usd.get_context()
        self._timeline = omni.timeline.get_timeline_interface()
        self._layer = None
        self._original_range = None
        self._task = None
        self._closed = False
        self._overview_pending = True
        self._last_time = None
        self._fields = {}
        self._widgets = []
        self.window = ui.Window('Sim2Real 抓箱仿真', width=440, height=565, visible=False,
                                dockPreference=ui.DockPreference.RIGHT)
        with self.window.frame:
            with ui.ScrollingFrame(horizontal_scrollbar_policy=ui.ScrollBarPolicy.SCROLLBAR_ALWAYS_OFF):
                with ui.VStack(spacing=6, style={'margin': 12}):
                    ui.Label('RTG220 · 外四码头 4C 箱区', height=26, style={'font_size': 18})
                    ui.Label('固定贝位抓箱 → 集卡落箱', height=19, style={'color': 0xFFBCCBD4})
                    with ui.HStack(height=27, spacing=6):
                        for label, path in CAMERAS.items():
                            ui.Button(label, clicked_fn=lambda camera=path: self._choose_camera(camera))
                    ui.Line(height=5, style={'color': 0xFF4B5964})
                    for key, label, unit in FIELDS:
                        default, minimum, maximum = DEFAULTS[key]
                        with ui.HStack(height=24, spacing=8):
                            ui.Label(label, width=118)
                            field = ui.FloatField(tooltip=f'{minimum:g}–{maximum:g} {unit}')
                            field.model.set_value(default)
                            self._fields[key] = field.model
                            self._widgets.append(field)
                            ui.Label(unit, width=32)
                    ui.Label('大车固定于同一贝位', height=20, style={'color': 0xFFBCCBD4})
                    self._solve_button = ui.Button('求解并播放', height=29, clicked_fn=self._start_solve)
                    with ui.HStack(height=27, spacing=6):
                        ui.Button('播放当前轨迹', clicked_fn=self._play)
                        ui.Button('暂停', clicked_fn=self._pause)
                        ui.Button('复位到起点', clicked_fn=self._reset)
                    ui.Line(height=5, style={'color': 0xFF4B5964})
                    self._phase = ui.Label('等待回放', height=25, style={'font_size': 15})
                    self._sway = ui.Label('', height=24)
                    self._status = ui.Label('修改参数后，点击求解并播放。', height=52, word_wrap=True)
        stream = self._app.get_update_event_stream()
        self._update_sub = stream.create_subscription_to_pop(self._update, name='Sim2Real native replay panel')

    def show(self):
        if not self._active():
            return
        self.window.visible = True
        self.window.focus()
        self._update()

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._update_sub = None
        if self._task is not None:
            self._task.cancel()
            self._task = None
        self._remove_motion()
        self.window.destroy()

    def _active(self):
        return not self._closed and self._context.get_stage() == self.stage

    def _set_camera(self, path):
        from omni.kit.viewport.utility import get_active_viewport, get_viewport_from_window_name
        from pxr import Sdf, UsdGeom

        if not self._active() or not UsdGeom.Camera(self.stage.GetPrimAtPath(path)):
            return False
        viewport = get_viewport_from_window_name('Viewport') or get_active_viewport()
        if viewport is None or viewport.stage != self.stage:
            return False
        viewport.camera_path = Sdf.Path(path)
        return True

    def _choose_camera(self, path):
        if self._set_camera(path):
            self._overview_pending = False
        elif self._active():
            self._status.text = '当前视口或场景相机不可用。'

    def _update(self, _event=None):
        if not self._active() or not self.window.visible:
            return
        if self._overview_pending and self._set_camera(CAMERAS['全景']):
            self._overview_pending = False
        current = self._timeline.get_current_time()
        if current == self._last_time:
            return
        self._last_time = current
        frame = current * self.stage.GetTimeCodesPerSecond()
        root = self.stage.GetPrimAtPath(ROOT)
        if not root:
            return

        def sample(name):
            attribute = root.GetAttribute('sim2real:' + name)
            return attribute.Get(frame) if attribute else None

        phase, offset, angle, rope = (sample(name) for name in ('phase', 'swayOffset', 'swayAngle', 'ropeLength'))
        total = self.stage.GetEndTimeCode() / self.stage.GetTimeCodesPerSecond()
        self._phase.text = f'{PHASES.get(phase, "等待回放")}   {current:.1f} / {total:.1f} s'
        self._sway.text = (f'摆幅 {offset:.3f} m    摆角 {angle:.2f}°'
                           if offset is not None and angle is not None else '摆幅 —    摆角 —')
        if rope is not None:
            self._sway.text += f'    绳长 {rope:.2f} m'

    def _parameters(self):
        values = {}
        for key, label, unit in FIELDS:
            value = round(self._fields[key].get_value_as_float(), 6)
            _, minimum, maximum = DEFAULTS[key]
            if not math.isfinite(value) or not minimum <= value <= maximum:
                raise ValueError(f'{label}请输入 {minimum:g}–{maximum:g} {unit}。')
            values[key] = value
        return read_parameters(values)

    def _start_solve(self):
        from sim2real_stage_motion import get_layout

        if not self._active() or self._task is not None:
            return
        try:
            layout = get_layout(self.stage)
            values = self._parameters()
            Geometry.read(layout, values)
        except ValueError as error:
            text = str(error)
            if text == 'travel rope length leaves insufficient clearance over the pickup or dropoff':
                text = '转运绳长过大，箱底无法安全越过箱位。请缩短转运绳长。'
            self._status.text = text
            return
        self._set_solving(True)
        self._status.text = 'PhysX 正在计算抓放轨迹…'
        self._task = asyncio.ensure_future(self._solve_and_play(layout, values))

    def _set_solving(self, solving):
        self._solve_button.enabled = not solving
        for field in self._widgets:
            field.enabled = not solving

    async def _solve_and_play(self, layout, values):
        from sim2real_stage_motion import make_motion_layer

        try:
            trajectory = await asyncio.to_thread(solve, isaac_root(), {'parameters': values, 'layout': layout})
            if not self._active():
                return
            layer = make_motion_layer(self.stage, trajectory)
            self._timeline.pause()
            self._install_motion(layer)
            self._reset()
            await self._app.next_update_async()
            if self._active():
                self._play()
                self._status.text = '已更新抓放轨迹。可暂停、复位或再次求解。'
        except (Sim2RealError, ValueError) as error:
            if self._active():
                self._status.text = str(error)
        except Exception:
            LOGGER.exception('Could not install the Sim2Real replay')
            if self._active():
                self._status.text = '无法生成回放，请查看应用控制台。'
        finally:
            self._task = None
            if self._active():
                self._set_solving(False)

    def _install_motion(self, layer):
        from pxr import Sdf

        session = self.stage.GetSessionLayer()
        if self._layer is None:
            self._original_range = (session.startTimeCode if session.HasStartTimeCode() else None,
                                    session.endTimeCode if session.HasEndTimeCode() else None)
        previous = self._layer.identifier if self._layer else None
        with Sdf.ChangeBlock():
            session.subLayerPaths.insert(0, layer.identifier)
            if previous is not None and previous in session.subLayerPaths:
                session.subLayerPaths.remove(previous)
            # USD ignores time-range metadata on sublayers. Author it only on the session layer.
            session.startTimeCode = layer.startTimeCode
            session.endTimeCode = layer.endTimeCode
        self._layer = layer
        self._last_time = None

    def _remove_motion(self):
        from pxr import Sdf

        if self._layer is None:
            return
        session = self.stage.GetSessionLayer()
        start, end = self._original_range
        with Sdf.ChangeBlock():
            if self._layer.identifier in session.subLayerPaths:
                session.subLayerPaths.remove(self._layer.identifier)
            if session.HasStartTimeCode() and session.startTimeCode == self._layer.startTimeCode:
                if start is None:
                    session.ClearStartTimeCode()
                else:
                    session.startTimeCode = start
            if session.HasEndTimeCode() and session.endTimeCode == self._layer.endTimeCode:
                if end is None:
                    session.ClearEndTimeCode()
                else:
                    session.endTimeCode = end
        self._layer = None
        self._original_range = None

    def _play(self):
        if not self._active() or self._timeline.is_playing():
            return
        start = self.stage.GetStartTimeCode()
        end = self.stage.GetEndTimeCode()
        if end <= start:
            self._status.text = '请先求解抓放轨迹。'
            return
        fps = self.stage.GetTimeCodesPerSecond()
        current = self._timeline.get_current_time() * fps
        if current < start or current >= end - .05:
            current = start
        self._timeline.play(start_timecode=current, end_timecode=end, looping=False)

    def _pause(self):
        if self._active():
            self._timeline.pause()

    def _reset(self):
        if self._active():
            self._timeline.pause()
            self._timeline.set_current_time(self.stage.GetStartTimeCode() / self.stage.GetTimeCodesPerSecond())
            self._last_time = None
