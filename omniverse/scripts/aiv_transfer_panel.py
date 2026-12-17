"""Native controls for single-container and concurrent AIV discharges."""
import asyncio
import logging

import omni.kit.app
import omni.ui as ui
from omni.kit.viewport.utility import get_active_viewport, get_active_viewport_window
from pxr import Gf, Sdf, Usd, UsdGeom

from aiv_network import NetworkOverlay
from aiv_transfer import PHASES, Transfer
from waigaoqiao_iecs_routes import SurveyRoads


CAMERA = '/World/AivTransferView'
ACTIVE = 0xFF766130
NORMAL = 0xFF47392C
VIEWS = (('车队', 'overview'), ('跟随', 'follow'), ('全程', 'route'),
         ('双岸桥', 'quay'), ('双场桥', 'yard'))


class TransferPanel:
    def __init__(self, stage, *, fleet=False, title=None, height=None):
        self.stage = stage
        self.fleet = fleet
        self.selected = 0
        self.rows = []
        self.assignments = []
        self.views = {}
        self.markers = []
        self._route = None
        self.frame = None
        self.job = self.overlay = self.sub = self.viewport = None
        self.layer = Sdf.Layer.CreateAnonymous('aiv_camera.usda')
        stage.GetSessionLayer().subLayerPaths.insert(0, self.layer.identifier)
        self.rate = 8
        self.paused = True
        self.window = ui.Window(title or ('AIV 多车联运' if fleet else 'AIV 船岸联运'), width=380,
                                height=height or (420 if fleet else 330))
        self.window.deferred_dock_in('Stage', ui.DockPolicy.CURRENT_WINDOW_IS_ACTIVE)
        with self.window.frame:
            with ui.ScrollingFrame():
                # A style margin on the outer stack is inherited by every child
                # and clips the rightmost buttons in a narrow Stage dock.
                with ui.HStack(height=0):
                    ui.Spacer(width=8)
                    with ui.VStack(spacing=5, height=0, width=330 if title else ui.Fraction(1)):
                        ui.Spacer(height=3)
                        self._controls()
                    ui.Spacer(width=8)
        self.task = asyncio.ensure_future(self._prepare())

    def _controls(self):
        title = '四车联运   /   40 尺卸船' if self.fleet else 'STS_01   →   AIV001   →   RTG_1D'
        ui.Label(title, height=24, style={'font_size': 18})
        self.status = ui.Label('正在准备实测路线…', height=40, word_wrap=True)
        self._playback_controls()
        if self.fleet:
            self.roster = ui.VStack(height=0, spacing=4)
            ui.Line(height=4)
        self.info = ui.Label('', height=64 if self.fleet else 42, word_wrap=True)
        hint = '点击车号跟随，切换全程查看该车路线' if self.fleet else '本地仿真   /   40 尺卸船   /   1D 箱区'
        ui.Label(hint, height=20, style={'color': 0xFFBBA894, 'font_size': 14})

    def _playback_controls(self, views=VIEWS):
        with ui.HStack(height=30, spacing=5):
            self.play = ui.Button('开始', enabled=False, clicked_fn=self._toggle)
            self.speed = ui.Button('8x', clicked_fn=self._speed)
            self.restart = ui.Button('重新演示', enabled=False, clicked_fn=self._restart)
        with ui.HStack(height=28, spacing=4):
            if self.fleet:
                for text, mode in views:
                    self.views[mode] = ui.Button(text, clicked_fn=lambda m=mode: self._set_view(m))
            else:
                ui.Button('跟随作业', clicked_fn=lambda: self._view(True))
                ui.Button('全程路线', clicked_fn=lambda: self._view(False))

    def _build_roster(self, assignment_width=129):
        self.frame = get_active_viewport_window().get_frame('smartport.aiv.transfer.markers')
        with self.roster:
            for i, item in enumerate(self.job.jobs):
                with ui.HStack(height=25, spacing=5):
                    button = ui.Button(item.key, width=74, clicked_fn=lambda n=i: self._select(n))
                    self.assignments.append(ui.Label(f'{item.crane} → {item.equipment}', width=assignment_width,
                                                     elided_text=True, style={'font_size': 14}))
                    state = ui.Label('', elided_text=True, style={'font_size': 14})
                    self.rows.append((button, state))
        with self.frame:
            with ui.ZStack():
                for i, item in enumerate(self.job.jobs):
                    with ui.Placer(stable_size=True, width=30, height=20) as pin:
                        badge = ui.Button(item.key[-2:], clicked_fn=lambda n=i: self._select(n))
                    self.markers.append((pin, badge))

    def show(self):
        self.window.visible = True
        self.window.focus()

    async def _prepare(self):
        app = omni.kit.app.get_app()
        try:
            capture = SurveyRoads.capture_inputs(self.stage)
            while True:
                try:
                    for _ in range(80):
                        next(capture)
                except StopIteration as result:
                    sources = result.value
                    break
                await app.next_update_async()
            self.roads = await asyncio.get_running_loop().run_in_executor(
                None, lambda: SurveyRoads(None, sources=sources, avoid_fixtures=True))
            self.viewport = get_active_viewport()
            self.original = self.viewport.camera_path
            with Usd.EditContext(self.stage, self.layer):
                camera = UsdGeom.Camera.Define(self.stage, CAMERA)
                camera.CreateClippingRangeAttr(Gf.Vec2f(.3, 15000.))
                camera.CreateFocalLengthAttr(22.)
                camera.CreateHorizontalApertureAttr(36.)
                self.transform = camera.AddTransformOp()
            self.overlay = NetworkOverlay(self.stage, self.roads)
            self._reset()
            self.sub = app.get_update_event_stream().create_subscription_to_pop(
                self._update, name='smartport.aiv.transfer')
        except Exception as exc:
            self._fail(exc)

    def _new_fleet(self):
        from aiv_transfer import FleetTransfer
        return FleetTransfer(self.stage, self.roads)

    def _reset(self):
        if self.job:
            self.job.close()
            self.job = None
        if self.fleet:
            self.job = self._new_fleet()
            if not self.rows:
                self._build_roster()
        else:
            self.job = Transfer(self.stage, self.roads)
        self.finished = False
        self.failed = False
        self.phase = None
        self.elapsed = 0.
        self.play.enabled = self.restart.enabled = True
        self._set_view('overview' if self.fleet else 'follow')

    def _restart(self):
        try:
            self._reset()
            self.paused = True
            self._toggle()
        except Exception as exc:
            self._fail(exc)

    def _toggle(self):
        self.paused = not self.paused
        self.play.text = '继续' if self.paused else '暂停'

    def _speed(self):
        self.rate = {1: 4, 4: 8, 8: 16, 16: 1}[self.rate]
        self.speed.text = f'{self.rate}x'

    def _view(self, follow):
        self._set_view('follow' if follow else 'route')

    def _overview(self):
        self._set_view('overview')

    def _select(self, index):
        self.selected = index
        self._view(True)

    def _current(self):
        return self.job.jobs[self.selected] if self.fleet else self.job

    def _set_view(self, mode):
        if not self.job or self.failed:
            return
        self.mode = mode
        self.follow = mode == 'follow'
        for name, button in self.views.items():
            button.style = {'background_color': ACTIVE if name == mode else NORMAL}
        for i, (button, _) in enumerate(self.rows):
            color = ACTIVE if i == self.selected else NORMAL
            button.style = self.markers[i][1].style = {'background_color': color}
        self.viewport.camera_path = Sdf.Path(CAMERA)
        self._refresh(change_view=True)

    def _pins(self):
        """Project vehicle numbers onto the overview and keep adjacent queue labels readable."""
        self.frame.visible = self.window.visible and self.mode == 'overview'
        if not self.frame.visible:
            return
        width, height = self.frame.computed_width, self.frame.computed_height
        if min(width, height) <= 0:
            return
        projection = self.viewport.view * self.viewport.projection
        occupied = []
        for item, (pin, _) in zip(self.job.jobs, self.markers):
            point = projection.Transform(Gf.Vec3d(*item.car.pose[:3]))
            x = (point[0] + 1) * width / 2 - 15
            y = (1 - point[1]) * height / 2 - 10
            for shift in (0, -22, 22, -44, 44, -66, 66):
                if (0 <= y + shift <= height - 20 and
                        all(abs(x - u) >= 32 or abs(y + shift - v) >= 21 for u, v in occupied)):
                    y += shift
                    break
            occupied.append((x, y))
            pin.offset_x, pin.offset_y = ui.Pixel(x), ui.Pixel(y)

    def _station_stops(self, quay):
        return [Gf.Vec3d(*item.legs[0 if quay else 1].samples[-1][:3]) for item in self.job.jobs]

    def _camera(self, itinerary=None):
        job = self._current()
        if self.mode == 'overview' or itinerary:
            poses = itinerary or (item.car.pose for item in self.job.jobs)
            xs, ys = zip(*(pose[:2] for pose in poses))
            w, h = self.viewport.resolution
            aspect = max(.25, w / max(1, h))
            span = max(110., max(ys) - min(ys) + 55., (max(xs) - min(xs) + 55.) / aspect)
            target = Gf.Vec3d((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, 0.)
            offset = Gf.Vec3d(0, 0, span * max(1.15, .75 * aspect))
            up = Gf.Vec3d.YAxis()
        elif self.mode in ('quay', 'yard'):
            quay = self.mode == 'quay'
            stops = self._station_stops(quay)
            target = sum(stops, Gf.Vec3d(0)) / len(stops)
            target += Gf.Vec3d(2, 4, 11) if quay else Gf.Vec3d(0, 0, 8)
            offset = Gf.Vec3d(-58, -92, 45) if quay else Gf.Vec3d(70, -44, 62)
            if not quay:
                radius = max((stop - target).GetLength() for stop in stops)
                offset *= max(1., radius / 43.)
            up = Gf.Vec3d.ZAxis()
        elif self.mode == 'route':
            target, offset = Gf.Vec3d(0, 0, 0), Gf.Vec3d(0, 0, 3600)
            up = Gf.Vec3d.YAxis()
        else:
            target = Gf.Vec3d(*job.car.pose[:3])
            offset = Gf.Vec3d(18, -27, 42)
            if job.phase == 1:
                target += Gf.Vec3d(5, 9, 12)
                offset = Gf.Vec3d(61, -37, 32)
            elif job.phase == 3:
                target += Gf.Vec3d(0, 0, 6)
                offset = Gf.Vec3d(33, -20, 16)
            up = Gf.Vec3d.ZAxis()
        with Usd.EditContext(self.stage, self.layer):
            self.transform.Set(Gf.Matrix4d().SetLookAt(target + offset, target, up).GetInverse())

    def _update(self, event):
        if not self.window.visible:
            if self.frame:
                self.frame.visible = False
            return
        if not self.job or self.failed:
            return
        try:
            if not self.paused and not self.finished:
                dt = min(.2, event.payload.get('dt', 0.)) * self.rate
                self.job.step(dt)
                if not self.fleet:
                    self.elapsed += dt
                self._refresh()
            if self.frame:
                self._pins()
        except Exception as exc:
            self._fail(exc)

    def _refresh(self, *, change_view=False):
        item = self._current()
        self.phase = item.phase
        self.finished = self.job.done if self.fleet else self.phase == 5
        if self.finished:
            self.play.enabled = False
            self.play.text = '已完成'
        # In route view, keep all three legs visible even during handoffs.
        itinerary = None
        if self.fleet and self.mode == 'route':
            if change_view or self._route is not item.legs:
                itinerary = [pose for i, leg in enumerate(item.legs)
                             for pose in (leg.samples[1:] if i else leg.samples)]
                self.overlay.show_route(itinerary)
                self._route = item.legs
                change_view = True
        else:
            route = item.car.route if self.phase in (0, 2, 4) else None
            if self._route is not route:
                self.overlay.show_route(route.samples if route else ())
                self._route = route
        if change_view or self.follow or self.mode == 'overview':
            self._camera(itinerary)
        telemetry = f'{item.car.speed * 3.6:.1f} km/h    本段剩余 {item.car.remaining:.0f} m'
        if self.phase == 0 and item.car.route is None and item.legs:
            telemetry = f'首段计划里程 {item.legs[0].length:.0f} m'
        self._refresh_details(item, telemetry)

    def _refresh_details(self, item, telemetry):
        if not self.fleet:
            self.status.text = f'{PHASES[self.phase]}    {self.elapsed:.0f} s\nWQ-40-01    →    {item.slot}'
            self.info.text = telemetry
            return
        jobs = self.job.jobs
        self.elapsed = self.job.elapsed
        landed = sum(j.phase >= 4 for j in jobs)
        parked = sum(j.phase == 5 for j in jobs)
        handling = sum(j.phase in (1, 3) for j in jobs)
        waiting = sum(bool(j.waiting or j.car.waiting) for j in jobs)
        self.status.text = (f'已落箱 {landed}/{len(jobs)}     已返场 {parked}/{len(jobs)}     {self.elapsed:.0f} s\n'
                            f'交接中 {handling}     等待 {waiting}     路权预约 {len(self.job.traffic.reservations)}')
        for (_, state), trip in zip(self.rows, jobs):
            if state.text != trip.status:
                state.text = state.tooltip = trip.status
                color = 0xFF6CCAF6 if trip.waiting or trip.car.waiting else 0xFFEADCC9
                state.style = {'color': color, 'font_size': 14}
        self.info.text = f'{item.key}    {item.box_id} → {item.slot}\n{item.status}\n{telemetry}'

    def _fail(self, exc):
        logging.exception('AIV discharge failed')
        self.failed = True
        if self.frame:
            self.frame.visible = False
        self.paused = True
        self.finished = True
        self.phase = 5
        self.play.enabled = False
        self.status.text = f'任务停止：{exc}'

    def close(self):
        self.task.cancel()
        self.sub = None
        if self.frame:
            self.frame.clear()
        if self.viewport and str(self.viewport.camera_path) == CAMERA:
            self.viewport.camera_path = self.original
        if self.job:
            self.job.close()
        if self.overlay:
            self.overlay.close()
        self.stage.GetSessionLayer().subLayerPaths.remove(self.layer.identifier)
        self.window.destroy()
