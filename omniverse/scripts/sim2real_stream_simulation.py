"""Play a native RTG220 trajectory in one independently managed USD context."""

import asyncio
import logging
import math

from pxr import Gf, Sdf, Usd

from sim2real_comparison import summarize_comparison
from sim2real_physx_process import Sim2RealError, available, isaac_root, solve
from sim2real_physx_worker import DEFAULTS, PHASES, Geometry, read_parameters
from sim2real_stage_motion import BASE, RIG, ROOT, get_layout, make_motion_layer


LOGGER = logging.getLogger(__name__)
ATTACHED_PHASES = {'pickRaise', 'transfer', 'settle', 'dropLower', 'release'}
PARAMETER_LABELS = {
    'massKg': '箱重', 'ropeLengthM': '转运绳长', 'ropeDamping': '绳索阻尼',
    'windSpeedMps': '风速', 'windDirectionDeg': '风向', 'gantrySpeedMps': '大车速度',
    'trolleySpeedMps': '小车速度', 'hoistSpeedMps': '吊具速度',
    'trolleyAccelMps2': '小车加速度', 'gustMps': '阵风幅值', 'sensorDelayMs': '传感器延迟',
}


def _solve_replays(install, request):
    """Build detached layers off-thread. Never access the live viewport from here."""
    trajectory = solve(install, request)
    base = Usd.Stage.Open(str(BASE))
    if base is None or get_layout(base) != request['layout']:
        raise ValueError('当前抓箱场景与原始箱位和车道不一致。')
    if not request['compare']:
        return {request['antiSway']: make_motion_layer(base, trajectory)}, None
    comparison = summarize_comparison(trajectory, request['parameters']['ropeLengthM'])
    layers = {False: make_motion_layer(base, trajectory),
              True: make_motion_layer(base, trajectory['controlled'])}
    return layers, comparison


class Simulation:
    """Run PhysX asynchronously, then advance only the supplied viewport's USD time."""

    def __init__(self, stage, set_time_callback):
        self.stage = stage
        self._set_time_code = set_time_callback
        self._layout = get_layout(stage)
        self._fps = stage.GetTimeCodesPerSecond()
        self._start_code = stage.GetStartTimeCode()
        self._end_code = stage.GetEndTimeCode()
        self._session = stage.GetSessionLayer()
        self._original_range = (self._session.startTimeCode if self._session.HasStartTimeCode() else None,
                                self._session.endTimeCode if self._session.HasEndTimeCode() else None)
        self._parameters = read_parameters({})
        self._layer = None
        self._layers = {}
        self._comparison = None
        self._anti_sway = self._auto_next = False
        self._job = None
        self._request = None
        self._status = 'ready'
        self._message = ''
        self._current_time = self._peak_sway = 0.0
        self._seek(0.0)

    @property
    def _duration(self):
        return max(0.0, (self._end_code - self._start_code) / self._fps)

    @property
    def _frame(self):
        return self._start_code + self._current_time * self._fps

    def _attribute(self, path, name):
        prim = self.stage.GetPrimAtPath(path)
        return prim.GetAttribute(name) if prim else None

    def _seek(self, seconds):
        previous = self._frame
        frame = self._start_code + seconds * self._fps
        self._set_time_code(frame)
        self._current_time = seconds
        sway = self._attribute(ROOT, 'sim2real:swayOffset')
        if sway:
            interval = Gf.Interval(min(previous, frame), frame)
            values = (sway.Get(sample) or 0.0 for sample in sway.GetTimeSamplesInInterval(interval))
            self._peak_sway = max(self._peak_sway, sway.Get(frame) or 0.0, max(values, default=0.0))

    def state(self):
        frame = self._frame
        root = self.stage.GetPrimAtPath(ROOT)

        def sample(name, fallback):
            attribute = root.GetAttribute(f'sim2real:{name}')
            value = attribute.Get(frame) if attribute else None
            return fallback if value is None else value

        phase = str(sample('phase', 'pickLower'))
        rope_length = sample('ropeLength', self._parameters['ropeLengthM'])
        trolley = self._attribute(RIG + '/Trolley', 'xformOp:translate:sim2real')
        spreader = self._attribute(RIG + '/Spreader', 'xformOp:translate:sim2real')
        anchor_offset = trolley.Get(frame) if trolley else None
        rope_end_offset = spreader.Get(frame) if spreader else None
        sway_x = sway_y = trolley_velocity = hoist_velocity = 0.0
        if anchor_offset is not None and rope_end_offset is not None:
            # CAD world-local X represents trolley motion. Solver X is the fixed gantry axis.
            sway_x, sway_y = (rope_end_offset[i] - anchor_offset[i] for i in (1, 0))
        if phase not in {'settle', 'complete'} and self._current_time > 0 and self._current_time < self._duration:
            left, right = max(self._start_code, frame - 0.5), min(self._end_code, frame + 0.5)
            elapsed = (right - left) / self._fps
            if trolley and elapsed > 0 and anchor_offset is not None:
                trolley_velocity = (trolley.Get(right)[0] - trolley.Get(left)[0]) / elapsed
            rope = root.GetAttribute('sim2real:ropeLength')
            if rope and elapsed > 0:
                hoist_velocity = (rope.Get(left) - rope.Get(right)) / elapsed
        return {
            'status': self._status, 'message': self._message, 'engine': 'PhysX', 'fixedGantry': True,
            'capabilities': {'antiSway': True}, 'antiSway': self._anti_sway, 'comparison': self._comparison,
            'time': self._current_time, 'duration': self._duration, 'peakSway': self._peak_sway,
            'phase': phase, 'phaseLabel': PHASES.get(phase, phase), 'attached': phase in ATTACHED_PHASES,
            'ropeLength': rope_length,
            'landing': {key: sample('landing:' + key, None)
                        for key in ('amplitude', 'speed', 'error', 'stableS')},
            'sway': {'x': sway_x, 'y': sway_y, 'offset': sample('swayOffset', 0.0), 'angleDeg': sample('swayAngle', 0.0)},
            'velocity': {'gantry': 0.0, 'trolley': trolley_velocity, 'hoist': hoist_velocity},
            'parameters': dict(self._parameters),
        }

    def command(self, payload):
        if self._status == 'closed':
            raise Sim2RealError('抓箱场景已关闭。', 409)
        if not isinstance(payload, dict):
            raise ValueError('仿真指令须为 JSON 对象。')
        action = payload.get('action')
        if action in ('run', 'compare'):
            allowed = {'action', 'parameters'} if action == 'compare' else {'action', 'parameters', 'antiSway'}
            if payload.keys() - allowed or type(payload.get('antiSway', False)) is not bool:
                raise ValueError('请选择有效的防摇模式。')
            self._start_solve(payload.get('parameters', {}), payload.get('antiSway', False), action == 'compare')
        elif action == 'replay':
            if (payload.keys() != {'action', 'antiSway', 'fromStop'}
                    or type(payload['antiSway']) is not bool or type(payload['fromStop']) is not bool):
                raise ValueError('请选择有效的对比回放模式。')
            if self._status == 'solving':
                raise Sim2RealError('PhysX 正在求解，请等待轨迹生成。', 409)
            if self._comparison is None:
                raise Sim2RealError('请先求解防摇对比轨迹。', 409)
            self._play_take(payload['antiSway'], payload['fromStop'])
        elif action in ('play', 'resume'):
            if self._status == 'solving':
                raise Sim2RealError('PhysX 正在求解，请等待轨迹生成。', 409)
            if self._duration <= 0:
                raise Sim2RealError('请先求解抓放轨迹。', 409)
            if self._current_time >= self._duration:
                self._reset()
            self._status, self._message = 'playing', ''
        elif action == 'pause':
            if self._status == 'playing':
                self._status = 'paused'
        elif action == 'reset':
            self._request = None
            self._reset()
        else:
            raise ValueError('请选择有效的抓箱仿真指令。')
        return self.state()

    def _reset(self):
        self._auto_next = False
        self._peak_sway = 0.0
        self._seek(0.0)
        self._status, self._message = 'ready', ''

    def _start_solve(self, updates, anti_sway, compare):
        self._collect_job()
        if self._job is not None:
            raise Sim2RealError('PhysX 正在求解，请稍后再试。', 409)
        if not isinstance(updates, dict) or updates.keys() - DEFAULTS.keys() or 'gantrySpeedMps' in updates:
            raise ValueError('仿真参数须为已支持的数值字段。')
        for key, value in updates.items():
            _, minimum, maximum = DEFAULTS[key]
            if type(value) not in (int, float) or not minimum <= value <= maximum:
                raise ValueError(f'{PARAMETER_LABELS[key]}请输入 {minimum:g}–{maximum:g}。')
        parameters = read_parameters({**self._parameters, **updates})
        try:
            Geometry.read(self._layout, parameters)
        except ValueError as error:
            if str(error) == 'travel rope length leaves insufficient clearance over the pickup or dropoff':
                raise ValueError('转运绳长过大，箱底无法越过箱位。请缩短转运绳长。') from error
            raise
        install = isaac_root()
        if not available(install):
            raise Sim2RealError('本机 Isaac Sim 运行环境未就绪。', 503)
        self._request = {'parameters': parameters, 'layout': self._layout, 'antiSway': anti_sway, 'compare': compare}
        self._job = asyncio.ensure_future(asyncio.to_thread(_solve_replays, install, self._request))
        self._auto_next = False
        self._status = 'solving'
        self._message = 'PhysX 正在计算两组防摇对比轨迹。' if compare else 'PhysX 正在计算抓放轨迹。'

    def _collect_job(self):
        if self._job is None or not self._job.done():
            return False
        job, self._job = self._job, None
        request, self._request = self._request, None
        try:
            layers, comparison = job.result()
            if request is None:
                return False
            if get_layout(self.stage) != request['layout']:
                raise ValueError('求解期间抓箱场景已变化，请重新求解。')
            self._layers, self._comparison = layers, comparison
            self._parameters = request['parameters']
            self._play_take(request['antiSway'])
            self._auto_next = request['compare']
        except asyncio.CancelledError:
            pass
        except (Sim2RealError, ValueError) as error:
            if request is not None:
                self._status, self._message = 'error', str(error)
        except Exception:
            if request is not None:
                LOGGER.exception('Could not install the Sim2Real stream replay')
                self._status, self._message = 'error', '未能载入抓箱轨迹，请查看应用控制台。'
        return True

    def _play_take(self, anti_sway, from_stop=False):
        layer = self._layers[anti_sway]
        if layer is not self._layer:
            self._replace_layer(layer)
        self._anti_sway = anti_sway
        self._auto_next = False
        self._current_time = self._peak_sway = 0.0
        start = max(0., self._comparison['on' if anti_sway else 'off']['stopS'] - 2.) if from_stop else 0.
        self._seek(start)
        self._status, self._message = 'playing', ''

    def _replace_layer(self, layer):
        with Sdf.ChangeBlock():
            self._session.subLayerPaths.insert(0, layer.identifier)
            if self._layer is not None and self._layer.identifier in self._session.subLayerPaths:
                self._session.subLayerPaths.remove(self._layer.identifier)
            # Only stage-level metadata controls the independent viewport's playback range.
            self._session.startTimeCode = layer.startTimeCode
            self._session.endTimeCode = layer.endTimeCode
        self._layer = layer
        self._start_code, self._end_code = layer.startTimeCode, layer.endTimeCode

    def tick(self, dt):
        if self._status == 'closed' or self._collect_job() or self._status != 'playing':
            return
        if not math.isfinite(dt) or dt <= 0:
            return
        self._seek(min(self._duration, self._current_time + dt))
        if self._current_time >= self._duration:
            if self._auto_next:
                self._play_take(True)
            else:
                self._status = 'complete'

    def close(self):
        if self._status == 'closed':
            return
        self._status = 'closed'
        if self._job is not None:
            if self._job.done():
                if not self._job.cancelled():
                    self._job.exception()
            else:
                self._job.cancel()
            self._job = self._request = None
        self._layers.clear()
        self._comparison = None
        if self._layer is None:
            return
        start, end = self._original_range
        with Sdf.ChangeBlock():
            if self._layer.identifier in self._session.subLayerPaths:
                self._session.subLayerPaths.remove(self._layer.identifier)
            if self._session.HasStartTimeCode() and self._session.startTimeCode == self._layer.startTimeCode:
                if start is None:
                    self._session.ClearStartTimeCode()
                else:
                    self._session.startTimeCode = start
            if self._session.HasEndTimeCode() and self._session.endTimeCode == self._layer.endTimeCode:
                if end is None:
                    self._session.ClearEndTimeCode()
                else:
                    self._session.endTimeCode = end
        self._layer = None
