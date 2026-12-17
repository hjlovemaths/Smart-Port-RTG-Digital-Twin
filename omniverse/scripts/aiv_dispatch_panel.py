"""Native dispatch desk for the local Waisi discharge simulation."""
import omni.ui as ui
from pxr import Gf

from aiv_dispatch_center import DispatchCenter
from aiv_transfer_panel import ACTIVE, NORMAL, TransferPanel, VIEWS


ACCENT = 0xFF9CED41
MUTED = 0xFFBBA894
AMBER = 0xFF6CCAF6
TEXT = 0xFFEADCC9


class DispatchPanel(TransferPanel):
    def __init__(self, stage):
        self._pending = ()
        super().__init__(stage, fleet=True, title='AIV 动态调度中心', height=720)

    def _controls(self):
        ui.Label('AIV 动态调度中心', height=26, style={'font_size': 19})
        self.status = ui.Label('正在准备实测路线…', height=43, word_wrap=True,
                               style={'color': ACCENT, 'font_size': 15})
        self._playback_controls([('场桥' if key == 'yard' else label, key) for label, key in VIEWS])
        self.roster = ui.VStack(height=0, spacing=3)
        with ui.HStack(height=26, spacing=4):
            self.telemetry = ui.Label('', elided_text=True, style={'font_size': 14})
            self.available = ui.Button('停止接单', width=84, enabled=False, clicked_fn=self._set_enabled,
                                       tooltip='停止接单后，车辆完成当前任务再返场')
        self.info = ui.Label('', height=54, word_wrap=True, style={'font_size': 14, 'color': MUTED})
        ui.Line(height=3)
        self.inputs = ui.HStack(height=28, spacing=5)
        self.capacity = ui.Label('', height=20, elided_text=True, style={'font_size': 14, 'color': MUTED})
        self.notice = ui.Label('', height=34, visible=False, word_wrap=True,
                               style={'font_size': 14, 'color': AMBER})
        ui.Label('待派任务    /    40 尺卸船', height=20, style={'font_size': 15})
        self.queue = ui.Frame(height=0)
        self.queue.set_build_fn(self._build_queue)
        ui.Line(height=3)
        ui.Label('最近调度记录', height=20, style={'font_size': 15})
        self.history = [ui.Label('', elided_text=True, height=18, style={'font_size': 14, 'color': MUTED})
                        for _ in range(3)]

    def _new_fleet(self):
        if not self.rows:
            # The dedicated session does not persist editor layout changes.
            for title in ('Property', 'Content', 'Environments', 'Materials', 'Console', 'Configurator Samples'):
                window = ui.Workspace.get_window(title)
                if window:
                    window.visible = False
        self.notice.visible = False
        self.selected = 0
        return DispatchCenter(self.stage, self.roads)

    def _build_roster(self):
        super()._build_roster(assignment_width=108)
        self.cranes = tuple(self.job.pickups)
        self.areas = tuple(self.job.drops)
        with self.inputs:
            self.crane = ui.ComboBox(0, *self.cranes)
            ui.Label('>', width=14)
            self.area = ui.ComboBox(0, *(f'RTG_{area}' for area in self.areas))
            self.add = ui.Button('新增任务', width=84, clicked_fn=self._enqueue,
                                 style={'background_color': ACTIVE})

    def _station_stops(self, quay):
        # Idle vehicles have no legs. Frame all available cranes even before dispatch.
        poses = self.job.pickups if quay else self.job.drops
        return [Gf.Vec3d(*pose[:3]) for pose in poses.values()]

    def _build_queue(self):
        with ui.VStack(height=0, spacing=3):
            if not self._pending:
                ui.Label('暂无待派任务', height=23, style={'color': MUTED, 'font_size': 14})
            for box_id, crane, slot, urgent in self._pending:
                with ui.HStack(height=24, spacing=4):
                    title = f'{box_id}  {crane[-2:]} > {slot}'
                    ui.Label(title, tooltip=title, elided_text=True,
                             style={'font_size': 14, 'color': AMBER if urgent else TEXT})
                    ui.Button('取消加急' if urgent else '加急', width=62,
                              clicked_fn=lambda b=box_id, u=urgent: self._set_urgent(b, not u),
                              style={'background_color': ACTIVE if urgent else NORMAL, 'font_size': 14})
                    ui.Button('取消', width=47, clicked_fn=lambda b=box_id: self._cancel(b))

    def _change(self, operation, *args):
        if self.failed or not self.job:
            return
        try:
            operation(*args)
            self.notice.visible = False
            self._refresh()
        except ValueError as exc:
            self.notice.text = self.notice.tooltip = str(exc)
            self.notice.visible = True
        except Exception as exc:
            self._fail(exc)

    def _enqueue(self):
        crane = self.cranes[self.crane.model.get_item_value_model().as_int]
        area = self.areas[self.area.model.get_item_value_model().as_int]
        self._change(self.job.enqueue, crane, area)

    def _set_enabled(self):
        item = self._current()
        self._change(self.job.set_enabled, item.key, not item.enabled)

    def _set_urgent(self, box_id, urgent):
        self._change(self.job.set_urgent, box_id, urgent)

    def _cancel(self, box_id):
        self._change(self.job.cancel, box_id)

    def _refresh_details(self, item, telemetry):
        job = self.job
        self.elapsed = job.elapsed
        if self.finished:
            self.paused = True
        elif not self.play.enabled:
            # New work after all vehicles have already returned.
            self.play.enabled = True
            self.play.text = '开始'
        pending = tuple((t.box_id, t.crane, t.slot, t.urgent) for t in job.tickets if t.state == '待派')
        if pending != self._pending:
            self._pending = pending
            self.queue.rebuild()
        running = sum(t.state == '执行中' for t in job.tickets)
        done = sum(t.state == '已完成' for t in job.tickets)
        enabled = sum(j.enabled for j in job.jobs)
        parked = sum(j.phase == 5 for j in job.jobs)
        self.status.text = (f'待派 {len(pending)}   执行中 {running}   已落箱 {done}   {job.elapsed:.0f} s\n'
                            f'接单车辆 {enabled}/{len(job.jobs)}   在库 {parked}   路权预约 {len(job.traffic.reservations)}')
        for (_, state), assignment, trip in zip(self.rows, self.assignments, job.jobs):
            assignment.text = f'{trip.crane} > {trip.equipment[-2:]}区' if trip.phase < 5 else '未派车'
            assignment.tooltip = f'{trip.box_id}    {trip.slot}' if trip.phase < 5 else ''
            label = trip.status if trip.enabled or trip.phase == 5 else f'停派 · {trip.status}'
            if state.text != label:
                state.text = state.tooltip = label
                color = AMBER if not trip.enabled or trip.car.waiting else TEXT
                state.style = {'color': color, 'font_size': 14}
        self.views['route'].enabled = bool(item.legs)
        self.available.enabled = True
        self.available.text = '停止接单' if item.enabled else '恢复接单'
        self.telemetry.text = f'{item.key}  {item.car.speed*3.6:.1f} km/h  余 {item.car.remaining:.0f} m'
        detail = f'{item.box_id}    {item.crane} > {item.slot}' if item.box_id else item.status
        if item.phase == 5 and item.box_id:
            detail = f'上一单    {detail}'
        reason = item.reason or '点击车号跟随车辆，选择「全程」查看路线'
        self.info.text = self.info.tooltip = f'{detail}\n{reason}'
        stock = '/'.join(str(job.free_stock(k)) for k in self.cranes)
        slots = '/'.join(str(job.free_slots(a)) for a in self.areas)
        self.capacity.text = f'余箱 01/02  {stock}   空位 17/15/13  {slots}'
        for i, line in enumerate(self.history):
            line.text = line.tooltip = job.events[-i-1] if i < len(job.events) else ''
