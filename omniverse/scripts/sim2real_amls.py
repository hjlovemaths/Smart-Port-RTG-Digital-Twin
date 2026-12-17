"""Simulation-only RTG landing controller and four contact switches."""

from math import cos, hypot, radians, sin

from sim2real_amls_policy import ACCEL, MAX_STEP, descent


# First-attempt fixtures, measured from the intended contact plane.
STOPS = {
    'jam': (.150, '导板卡住'),
    'guide': (.075, '压导板'),
    'lock': (.038, '压锁头'),
    'skew': (.120, '叠偏'),
}
CORNERS = ((1, -1), (1, 1), (-1, 1), (-1, -1))  # SurveySpreader C4, C5, C6, C7
LABELS = {
    'locate': ('定位目标', 'C3 正在复核地标和吊具四角'),
    'align': ('自动对位', '联动大车、小车与吊具旋转，复核四角偏差'),
    'lower': ('减速下降', '按净距和速度选择下降档位，接近箱顶时减速'),
    'seat': ('着箱确认', '复核四角接触、吊具位姿与落点'),
    'lift': ('起升复核', '检查闭锁状态与吊具离箱高度'),
    'stop': ('异常暂停', '本次着箱未通过，保持停止'),
    'recover': ('提起重试', '抬升至调整高度，重新检测目标'),
    'plan': ('规划完成', '目标与吊具已对齐，保持在接近高度'),
    'done': ('作业完成', '已通过四角接触和闭锁状态复核'),
}


def corner_errors(pose, target, feet):
    """Error at each physical hole, not just the spreader centre."""
    x, y, yaw = pose
    a, b = radians(yaw), radians(target[2])
    c, s = cos(a) - cos(b), sin(a) - sin(b)
    pitch = 5.9925 if feet == 40 else 2.9265
    return [hypot(x-target[0] + sx*1.1295*c - sy*pitch*s,
                  y-target[1] + sx*1.1295*s + sy*pitch*c) for sx, sy in CORNERS]


def _approach(now, target, travel):
    return now + max(-travel, min(travel, target-now))


class Exercise:
    """Only C3 observations can authorize the next motion.

    The test fixture supplies the physical socket centres to the simulated
    contact switches, never to the vision controller or its planner.
    """

    def __init__(self, task, area, operation, feet, tier, sample, attempts, sockets):
        self.task, self.area, self.pick = task, area, operation == 'pick'
        self.feet, self.tier = feet, tier
        self.sample, self.limit, self.sockets = sample, attempts, sockets
        self.attempt = 1
        self.attached = not self.pick
        self.contact = [False] * 4
        self.reason = ''
        self.history = []
        self.speed = self.stable = 0.
        self.gap = .54 if task == 'landing' and not self.pick else 1.32
        self.pose = (-.057, .049, -.42) if task == 'landing' else (-.217, .194, -1.45)
        self._frame = self._confirm = 0
        self._set('locate', 0, '开始识别目标')

    def _set(self, phase, stage, message):
        self.phase, self.stage, self.elapsed = phase, stage, 0.
        self.stable = self.speed = 0.
        self._confirm = 0
        self.history.append(message)
        self.history = self.history[-4:]

    @property
    def motion(self):
        return *self.pose, self.gap, self.attached, self.attempt

    @property
    def finished(self):
        return self.phase in ('plan', 'done') and self.elapsed >= 5.

    def _check(self, obs):
        dx, dy = [abs(a-b) for a, b in zip(obs.spreader[:2], obs.target[:2])]
        if self.area == 'yard':
            if self.tier == 1:
                return max(dx, dy) < .05
            return dx < .025 and dy < .035 and max(map(abs, obs.spreader[:2])) < .05
        return max(dx, dy) < .020

    def _near(self, obs):
        return self._check(obs) and max(corner_errors(obs.spreader, obs.target, self.feet)) <= .020

    def _fail(self, reason):
        self.reason = reason
        self._set('stop', 3, f'第 {self.attempt} 次 · {reason}')

    def _target(self, obs, dt, drift=0.):
        # C3 is calibrated to the gantry datum. The drive follows the
        # measured setpoint; the second tag set independently verifies it.
        ref = obs.target[0] + drift, obs.target[1], obs.target[2]
        self.pose = tuple(_approach(v, r, min(rate * dt, abs(r-v) * dt * 4.))
                          for v, r, rate in zip(self.pose, ref, (.148, .145, 1.7)))

    def _descend(self, obs, dt):
        fault = self.sample if self.attempt == 1 else 'normal'
        stop, reason = STOPS.get(fault, (0., ''))
        drift = .092 * min(1., max(0., (.49-self.gap)/.26)) if fault == 'skew' else 0.
        self._target(obs, dt, drift)
        # Net clearance comes from the hoist encoder. The photographic
        # spreader height and four-corner check independently gate contact.
        target_speed = descent(self.gap, self.speed)
        self.speed = _approach(self.speed, target_speed, ACCEL * dt)
        self.gap = max(stop, self.gap - self.speed * dt)
        if self.gap > stop:
            return
        if fault != 'normal' and fault != 'skew':
            self._fail(reason)
        elif fault != 'skew' and self.speed > .075:
            self._fail('接触速度过高')
        else:
            self._set('seat', 3, '减速到位，核对四角')

    def _seat(self, obs, fresh):
        if self.elapsed < .36 or not fresh:
            return
        # A GPU can still be delivering the descent after the simulated
        # hoist has stopped. Do not judge a stop using an earlier height.
        if abs(obs.height-self.gap) > .065:
            self._confirm = 0
            if self.elapsed > 12.:
                self._fail('高度复核超时')
            return
        if not self._near(obs):
            self._fail('叠偏')
            return
        if self.gap > .002:
            self._fail('未完全着箱')
            return
        self.contact = [error <= .020 for error in corner_errors(self.pose, self.sockets, self.feet)]
        if not all(self.contact):
            self._fail('四角未对齐')
            return
        self._confirm += 1
        if self._confirm < 3 or self.elapsed < 1.05:
            return
        self.attached = self.pick
        message = '四角着箱 · 已闭锁' if self.pick else '四角着箱 · 已开锁'
        if self.task == 'landing':
            self._set('done', 4, message)
        else:
            self._set('lift', 4, message)

    def step(self, interval, obs):
        dt = min(MAX_STEP, max(0., interval))
        if obs is None:
            # A missing corner, a delayed JPEG or occlusion cancels every
            # in-progress confirmation. No simulated motion on blind frames.
            self.speed = self.stable = 0.
            self._confirm = 0
            return
        fresh = obs.frame != self._frame
        self._frame = obs.frame
        self.elapsed += dt
        if self.phase == 'locate':
            self._confirm += int(fresh)
            if self.elapsed >= .68 and self._confirm >= 3:
                self._set('align', 1, '地标与吊具四角已定位')
        elif self.phase == 'align':
            self._target(obs, dt)
            if self._near(obs):
                self.stable += dt
                self._confirm += int(fresh)
            else:
                self.stable = self._confirm = 0
            if self.stable >= .45 and self._confirm >= 3:
                if self.task == 'plan':
                    self._set('plan', 1, '对位通过 · 保持高度')
                else:
                    self._set('lower', 2, f'第 {self.attempt} 次下降')
        elif self.phase == 'lower':
            self._descend(obs, dt)
        elif self.phase == 'seat':
            self._seat(obs, fresh)
        elif (self.phase == 'stop' and self.attempt < self.limit and self.elapsed >= 1.8
              and abs(obs.height-self.gap) <= .065):
            self._set('recover', 3, '停止下放，抬升复位')
        elif self.phase == 'recover':
            self.speed = _approach(self.speed, -.38, .55*dt)
            self.gap = min(.59, self.gap - self.speed * dt)
            if self.gap >= .59:
                self.attempt += 1
                self.reason = ''
                self.contact = [False]*4
                self._set('locate', 0, f'第 {self.attempt} 次 · 重新定位')
        elif self.phase == 'lift':
            self.speed = _approach(self.speed, -.48, .55*dt)
            self.gap = min(1.08, self.gap - self.speed * dt)
            if not self.pick and self.gap > .01:
                self.contact = [False]*4
            if self.gap >= 1.08:
                self.speed = 0.
                if fresh and obs.height > .98:
                    self._set('done', 4, '带箱起升完成' if self.pick else '空吊具起升完成')

    def report(self, frame, sensor_frame, obs, show_markers):
        phase, detail = LABELS[self.phase]
        status = 'running'
        dx = dy = yaw = target = center = None
        markers = []
        if obs is None:
            phase, detail, status = '等待定位', '等待 C3 识别完整地标和吊具，动作已暂停', 'waiting'
        else:
            dx, dy, yaw = [a-b for a, b in zip(obs.spreader, obs.target)]
            dx, dy, yaw = round(dx*1000, 1), round(dy*1000, 1), round(yaw, 2)
            target = [round(obs.target[0]*1000, 1), round(obs.target[1]*1000, 1), round(obs.target[2], 2)]
            if show_markers:
                markers, center = obs.markers, obs.center
            if self.phase in ('done', 'plan'):
                status = 'success'
                if self.phase == 'done':
                    phase = '着箱成功' if self.task == 'landing' else ('抓箱完成' if self.pick else '放箱完成')
                    detail = self.history[-1]
            elif self.phase in ('stop', 'recover'):
                status = 'retry' if self.attempt < self.limit else 'fault'
                if self.phase == 'stop':
                    detail = self.reason + ('，准备重新着箱' if status == 'retry' else '，已达尝试上限')
            elif self.phase == 'lift':
                phase = '带箱起升' if self.pick else '空吊具起升'
        return dict(frame=frame, sourceFrame=sensor_frame, phase=phase, detail=detail, status=status,
                    attempt=self.attempt, limit=self.limit, locked=self.attached, contact=list(self.contact),
                    x=dx, y=dy, yaw=yaw, gap=round(self.gap*1000), speed=round(self.speed, 2),
                    stage=self.stage, target=target, center=center, markers=markers,
                    reason=self.reason, history=list(self.history))
