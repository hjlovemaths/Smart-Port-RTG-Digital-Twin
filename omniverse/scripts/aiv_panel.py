"""Native Kit control panel for the isolated Waisi AIV session."""
import asyncio
import logging

import omni.kit.app
import omni.ui as ui
import omni.usd
from omni.kit.viewport.utility import get_active_viewport_window
from pxr import Sdf

from aiv_dispatch import Dispatch
from aiv_network import snap_to_lane
from aiv_scene import AivScene, CAMERA, vehicle_key
from waigaoqiao_iecs_routes import SurveyRoads


ACCENT = 0xFF9CED41
MUTED = 0xFFBBA894
ACTIVE = 0xFF655224
NORMAL = 0xFF47392C


class AivPanel:
    def __init__(self, stage):
        self.stage = stage
        self.original_target = stage.GetEditTarget()
        # Kit also authors viewport camera adjustments while navigating.
        stage.SetEditTarget(stage.GetSessionLayer())
        self.app = omni.kit.app.get_app()
        self.context = omni.usd.get_context()
        self.scene = self.sim = self.frame = self.sub = None
        self.selected = 'AIV001'
        self.network = True
        self.follow = False
        self.rate = 1
        self.mode = None
        self.query = 0
        self.closed = False
        self.buttons = {}
        self.window = ui.Window('AIV 路径规划', width=380, height=590, visible=False,
                                dockPreference=ui.DockPreference.RIGHT)
        self.window.deferred_dock_in('Stage', ui.DockPolicy.CURRENT_WINDOW_IS_ACTIVE)
        with self.window.frame:
            with ui.ScrollingFrame(horizontal_scrollbar_policy=ui.ScrollBarPolicy.SCROLLBAR_ALWAYS_OFF):
                with ui.VStack(spacing=6, style={'margin': 10}):
                    ui.Label('外四码头    /    AIV 调度仿真', height=28, style={'font_size': 19})
                    self.message = ui.Label('加载实测路网和场景障碍物…', height=46,
                                            word_wrap=True, style={'color': ACCENT})
                    self.controls = ui.VStack(spacing=6, enabled=False)
                    with self.controls:
                        self._controls()
        self.task = asyncio.ensure_future(self._prepare())

    def _controls(self):
        with ui.HStack(height=30, spacing=5):
            for title, mode in (('全港', 'port'), ('停车场', 'lot'), ('跟车', 'follow'), ('路线', 'route')):
                ui.Button(title, clicked_fn=lambda m=mode: self._view(m))
        with ui.HStack(height=27, spacing=5):
            ui.Button('点选放大', clicked_fn=lambda: self._arm('zoom'))
            self.topology = ui.Button('隐藏路网', clicked_fn=self._network)
        with ui.HStack(height=20):
            for title, color in (('直行', 0xFFFFDC29), ('转向', 0xFFFF8BA9), ('方向', 0xFF38BFFF),
                                 ('路径', 0xFF87F022), ('封路', 0xFF3E37FF)):
                ui.Label(title, style={'color': color}, alignment=ui.Alignment.CENTER)
        ui.Line(height=5)
        self.summary = ui.Label('', height=22)
        for row in range(2):
            with ui.HStack(height=32, spacing=5):
                for n in range(1 + row * 5, 6 + row * 5):
                    key = f'AIV{n:03}'
                    self.buttons[key] = ui.Button(f'{n:02}', clicked_fn=lambda k=key: self._select(k))
        self.telemetry = ui.Label('', height=23, style={'font_size': 17})
        self.detail = ui.Label('', height=43, word_wrap=True, style={'color': 0xFFEADCC9})
        with ui.HStack(height=34, spacing=5):
            ui.Button('点选目的地', clicked_fn=lambda: self._arm('drive'), style={'background_color': ACTIVE})
            ui.Button('点选封路 / 解封', clicked_fn=lambda: self._arm('closure'))
            ui.Button('取消', width=56, clicked_fn=self._cancel)
        self.lanes = ui.Label('', height=23, style={'color': MUTED})
        ui.Line(height=5)
        with ui.HStack(height=30, spacing=5):
            ui.Button('十车演示', clicked_fn=lambda: self._reset(demo=True),
                      tooltip='清空当前任务并从停车场重新出发')
            self.pause = ui.Button('暂停', clicked_fn=self._pause)
            self.speed = ui.Button('1x', clicked_fn=self._speed)
            ui.Button('复位', clicked_fn=self._reset)
        ui.Label('点击车身或编号选车。选好视角后，点击「点选目的地」，再点青色直行线。右键取消。',
                 height=48, word_wrap=True, style={'color': MUTED})

    def show(self):
        self.window.visible = True
        self.window.focus()

    async def _prepare(self):
        try:
            await self.app.next_update_async()
            capture = SurveyRoads.capture_inputs(self.stage)
            while True:
                try:
                    for _ in range(80):
                        next(capture)
                except StopIteration as done:
                    sources = done.value
                    break
                await self.app.next_update_async()
            # The worker receives value arrays only, never a live USD stage.
            roads = await asyncio.get_running_loop().run_in_executor(
                None, lambda: SurveyRoads(None, sources=sources, avoid_fixtures=True))
            if self.closed or self.context.get_stage() != self.stage:
                return
            window = get_active_viewport_window()
            if window is None or window.viewport_api.stage != self.stage:
                raise RuntimeError('未找到外四场景视口')
            self.viewport = window.viewport_api
            self.original_camera = self.viewport.camera_path
            self.frame = window.get_frame('smartport.aiv.pick')
            with self.frame:
                self.surface = ui.Rectangle(style={'background_color': 0x01000000},
                                            opaque_for_mouse_events=True, mouse_pressed_fn=self._pick)
            self.frame.visible = False
            self.sim = Dispatch(roads)
            self.scene = AivScene(self.stage, roads, self.sim.homes)
            self.scene.sync(self.sim.vehicles, self.selected)
            self._view('lot')
            self._select(self.selected)
            self.controls.enabled = True
            self._refresh()
            self.sub = self.app.get_update_event_stream().create_subscription_to_pop(
                self._update, name='smartport.aiv.dispatch')
            print('[AIV] Ready', len(roads.lanes), len(self.sim.vehicles), flush=True)
        except Exception as exc:
            logging.exception('AIV setup failed')
            self.message.text = f'初始化失败：{exc}'

    def _network(self):
        self.network = not self.network
        self.scene.overlay.show_network(self.network)
        self.topology.text = '隐藏路网' if self.network else '显示路网'

    def _select(self, key):
        self._cancel()
        self.selected = key
        for k, button in self.buttons.items():
            button.style = {'background_color': ACTIVE if k == key else NORMAL}
        self.message.text = f'已选 {key}，可点选目的地或查看路线'

    def _view(self, mode):
        self.follow = mode == 'follow'
        car = self.sim.vehicles[self.selected]
        if mode == 'route' and not car.route:
            self.message.text = '当前车辆还没有路线'
            return
        if mode == 'port':
            poses = [(-935., -1017.), (974., 1009.)]
        elif mode == 'lot':
            poses = [*self.sim.homes.values(), (392., -643.), (208., -465.)]
        elif mode == 'route':
            poses = car.route.samples
        else:
            poses = (car.pose,)
        w, h = self.viewport.resolution
        self.scene.view(poses, w / max(1, h))
        if str(self.viewport.camera_path) != CAMERA:
            self.viewport.camera_path = Sdf.Path(CAMERA)

    def _cancel(self):
        self.query += 1
        self.mode = None
        self.frame.visible = False
        self.message.text = '已取消点选'

    def _arm(self, mode):
        self.query += 1
        self.mode = mode
        self.follow = False
        self.frame.visible = True
        if not self.network:
            self._network()
        self.message.text = {
            'drive': f'为 {self.selected} 点击直行车道',
            'closure': '点击车道切换通行状态，受影响的车辆将重新规划',
            'zoom': '点击要放大的区域，随后可以点选具体车道',
        }[mode]

    def _pick(self, x, y, button, *_):
        if not self.mode:
            return
        if button != 0:
            self._cancel()
            return
        surface = self.surface
        ndc = (2 * (x - surface.screen_position_x) / max(1., surface.computed_width) - 1.,
               1. - 2 * (y - surface.screen_position_y) / max(1., surface.computed_height))
        pixel, viewport = self.viewport.map_ndc_to_texture_pixel(ndc)
        if not viewport:
            return
        mode = self.mode
        self._cancel()
        token = self.query
        self.message.text = '正在读取目标位置…'

        def picked(path, point=None, *_):
            if self.closed or token != self.query or self.context.get_stage() != self.stage:
                return
            try:
                if not path or point is None:
                    raise ValueError('没有选中路面，请重新点选')
                if mode == 'zoom':
                    w, h = self.viewport.resolution
                    self.scene.view((point,), w / max(1, h), minimum=135.)
                    self.viewport.camera_path = Sdf.Path(CAMERA)
                    self.message.text = '已放大，可点选目的地或封路'
                elif mode == 'drive':
                    hit = self.sim.dispatch(self.selected, tuple(point[:2]))
                    self.message.text = f'{self.selected} 目标车道 {hit.lane}'
                else:
                    hit = snap_to_lane(self.sim.roads, *point[:2], straight_only=False, max_distance=2.)
                    if not hit:
                        raise ValueError('请靠近车道中心线点选')
                    self.sim.set_closed(self.sim.closed ^ {hit.lane})
                    self.scene.overlay.show_closed(self.sim.closed)
                    action = '封闭' if hit.lane in self.sim.closed else '开放'
                    self.message.text = f'已{action}车道 {hit.lane}'
            except ValueError as exc:
                self.message.text = str(exc)

        self.viewport.request_query(pixel, picked)

    def _pause(self):
        self.sim.paused = not self.sim.paused
        self.pause.text = '继续' if self.sim.paused else '暂停'

    def _speed(self):
        self.rate = {1: 2, 2: 4, 4: 1}[self.rate]
        self.speed.text = f'{self.rate}x'

    def _reset(self, demo=False):
        self._cancel()
        self.scene.overlay.show_closed(())
        self.pause.text = '暂停'
        if demo:
            self.sim.demo()
            self._view('lot')
            self.message.text = '十车出场，分两列驶向停车场西侧直行道'
        else:
            self.sim.reset()
            self._view('lot')
            self.message.text = '车辆已复位，封路已解除'

    def _refresh(self):
        sim = self.sim
        car, order = sim.vehicles[self.selected], sim.orders.get(self.selected)
        traffic = sim.traffic
        arrived = sum(v.arrived for v in sim.vehicles.values())
        waiting = sum(bool(v.waiting) for v in sim.vehicles.values())
        self.summary.text = f'到达 {arrived}    等待 {waiting}    路权预约 {len(traffic.reservations)}    循环等待 {len(traffic.deadlocks)}'
        self.telemetry.text = f'{self.selected}     {car.speed * 3.6:.1f} km/h     剩余 {car.remaining:.0f} m'
        status = '待命'
        if order:
            status = order.error or ('规划中' if order.job else car.waiting or ('已到达' if car.arrived else '行驶中'))
            status += f'    绕行 {order.detours} 次'
        self.detail.text = status
        self.lanes.text = f'封闭 {len(sim.closed)} 条车道     仿真时间 {sim.elapsed:.1f} s'

    def _update(self, event):
        if not self.window.visible:
            if self.mode:
                self._cancel()
            return
        try:
            selection = self.context.get_selection().get_selected_prim_paths()
            path = str(selection[-1]) if selection else ''
            if path != getattr(self, '_last_path', ''):
                self._last_path = path
                key = vehicle_key(path)
                if key in self.sim.vehicles:
                    self._select(key)
            self.sim.step(min(.2, event.payload.get('dt', 0.)) * self.rate)
            self.scene.sync(self.sim.vehicles, self.selected)
            if self.follow:
                self._view('follow')
            self._refresh()
        except Exception as exc:
            self.sub = None
            self.message.text = f'仿真中断：{exc}'
            logging.exception('AIV simulation failed')

    def close(self):
        self.closed = True
        self.sub = None
        self.task.cancel()
        if self.frame:
            self.frame.clear()
        if self.sim:
            self.sim.close()
        if self.scene:
            if str(self.viewport.camera_path) == CAMERA:
                self.viewport.camera_path = self.original_camera
            self.scene.close()
        self.stage.SetEditTarget(self.original_target)
        self.window.destroy()
