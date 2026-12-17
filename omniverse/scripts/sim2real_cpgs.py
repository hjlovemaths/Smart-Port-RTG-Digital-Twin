"""Quay truck exercise. Only image observations authorize an aligned indication."""

from math import cos, pi


SLOT_NAME = {'front': '前20尺箱', 'rear': '后20尺箱', '40': '40尺箱'}
POSITION_CM = 5.
ANGLE_DEG = .5
SETTLE = .45


def panel(lane, vehicle, slot, state):
    prefix = f'{lane}车道'
    return {
        'idle': ('远控作业无关人员禁入', 'white', 'off'),
        'standby': ('远控系统待机请注意安全', 'white', 'off'),
        'guiding': (f'{prefix}{vehicle}{SLOT_NAME[slot]}引导中', 'red', 'green'),
        'aligned': (f'{prefix}引导到位{vehicle}请勿移动', 'orange', 'red'),
        'complete': (f'{prefix}作业完成{vehicle}请驶离', 'green', 'green'),
        'fault': ('故障暂停作业', 'red', 'red'),
    }[state]


def _ease(t):
    return .5 - .5 * cos(pi * min(1., max(0., t)))


def _drive(y):
    # A small steering correction and a residual offset after braking.
    return y, .01 + .022 * max(0., -y), .09 + 1.18 * min(1., max(0., -y / 2))


def approach(mode, seconds):
    """Scene input only. No pose or scripted success is sent to the reader."""
    if mode in ('standby', 'idle'):
        return -28., 0., 0.
    if mode == 'fault':
        return _drive(-1.4)
    if mode == 'guiding':
        return _drive(-4.8 + 4.45 * _ease(seconds / 7.))
    if mode == 'aligned':
        return _drive(-1.3 + 1.288 * _ease(seconds / 1.8))
    if mode == 'complete':
        return _drive(-.012)
    # The automatic pass deliberately overshoots by 40 cm before reversing.
    t = max(0., seconds - 3.2)
    if t < 4.8:
        return _drive(-26. + 4. * t)
    if t < 8.4:
        return _drive(.4 - (8.4 - t)**2 * 2 / 3.6)
    return _drive(.4 - .412 * _ease((t - 8.9) / 2.1))


def _correction(observation):
    distance, lateral, yaw = (observation[key] for key in ('longitudinal', 'lateral', 'yaw'))
    if abs(distance) > POSITION_CM:
        direction = '前进' if distance > 0 else '后退'
        return f'{direction} {abs(distance):.0f} cm'
    if abs(lateral) > POSITION_CM:
        return '向左调整' if lateral > 0 else '向右调整'
    if abs(yaw) > ANGLE_DEG:
        return '顺时针调整' if yaw > 0 else '逆时针调整'
    return ''


class Guidance:
    """The service and completion events are simulated, the pose is measured."""

    def __init__(self, lane, truck, slot, mode):
        self.lane, self.assigned, self.slot, self.mode = lane, truck, slot, mode
        self.aligned_at = self.completed_at = self._settling = self._seen = None
        self._count = 0

    def position(self, seconds):
        if self.mode == 'auto' and self.completed_at is not None:
            t = max(0., seconds - self.completed_at - 1.8)
            return _drive(-.012 + (t*t if t < 2.5 else 5.*t - 6.25))
        return approach(self.mode, seconds)

    def finished(self, seconds):
        return self.mode == 'auto' and self.completed_at is not None and seconds - self.completed_at > 9.

    def _clear_alignment(self):
        self._settling = self.aligned_at = None
        self._count = 0

    def _decision(self, data, seconds):
        if self.mode == 'fault':
            return 'fault', '暂停作业'
        if self.mode == 'standby' or self.mode == 'auto' and seconds < 1.8:
            return 'standby', '岸桥待机'
        if self.mode == 'idle':
            return 'idle', '等待车辆'
        if self.completed_at is not None:
            # The plate will go out of view during departure. The release
            # applies exclusively to the previously verified truck.
            return 'complete', '请驶离'
        if not data['vehicle'] or data['longitudinal'] is None:
            self._clear_alignment()
            if self._seen is not None:
                return 'fault', '定位丢失'
            return 'idle', '等待车辆' if data['longitudinal'] is None else '核对车号'
        if data['vehicle'] != self.assigned:
            self._clear_alignment()
            return 'fault', '车号不符'
        if self._seen is not None and seconds - self._seen > .7:
            self._clear_alignment()
        self._seen = seconds
        instruction = _correction(data)
        if instruction:
            self._clear_alignment()
            return 'guiding', instruction
        # Do not flash 'aligned' as a vehicle passes through the target.
        if self._settling is None:
            self._settling = seconds
        self._count += 1
        if self._count < 3 or seconds - self._settling < SETTLE:
            return 'guiding', '停车确认中'
        if self.aligned_at is None:
            self.aligned_at = seconds
        if self.mode == 'complete' or self.mode == 'auto' and seconds - self.aligned_at >= 4.:
            self.completed_at = seconds
            return 'complete', '请驶离'
        return 'aligned', '请勿移动'

    def update(self, data, seconds):
        state, instruction = self._decision(data, seconds)
        text, color, light = panel(self.lane, self.assigned, self.slot, state)
        if state == 'guiding' and not instruction.startswith(('前进', '后退')):
            light = 'red'
        return dict(data, state=state, text=text, color=color, light=light, instruction=instruction)
