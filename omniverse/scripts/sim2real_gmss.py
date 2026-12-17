"""HIT 5.2–5.4 exercises. Percentages drive only the private RTG220 model."""

from math import atan2, cos, degrees, isfinite, radians, sin


NOMINAL_MM = 920.
RUN_LENGTH = 14.
TRACK = 24.15
FULL_SPEED = 2.0  # m/s, demonstration scale


def _valid(value):
    return value is not None and isfinite(value)


def _report(level, title, detail, speed=0., **fields):
    return dict(level=level, title=title, detail=detail, speed=round(speed, 2), **fields)


def rail(lasers):
    if not all(map(_valid, lasers)):
        return _report('unknown', '激光信号中断', '双端测距不完整，暂停行走。')
    outside = [side + ('过近' if value < 770 else '过远')
               for side, value in zip(('拖链侧', '非拖链侧'), lasers) if not 770 <= value <= 1070]
    if outside:
        return _report('danger', '滑触线距离异常', '、'.join(outside) + '，大车限速至 0%。')
    return _report('ok', '间距正常', '两端激光读数均在允许区间内。', 100.)


def collision(distance, kind, area, valid):
    def result(number, *args):
        return _report(*args, zone=number)

    if not valid or (kind is not None and not _valid(distance)):
        return result(0, 'unknown', '测量不完整', '等候有效的防撞测量，暂停行走。')
    if distance is None:
        return result(0, 'ok', '未发现障碍', '当前机位的防护区内未检测到目标。', 100.)
    if area != 'end':
        if kind == 'person' and distance <= (1. if area == 'outer' else 3.75):
            region = {'outer': '电气房外侧', 'strip': '跑道与车道之间', 'lane': '集卡车道内'}[area]
            return result(4 if area == 'outer' else 5, 'warn', '人员防护 · 缓停', region + '检测到人员，目标速度降至 0%。')
        return result(0, 'ok', '侧区通行', '目标未触发侧区人员防护。', 100.)
    if distance <= 4:
        return result(3, 'danger', '抱闸急停', '障碍物进入 4 m 内，停止仿真大车。')
    if distance <= 5:
        return result(2, 'warn', '近距制停', '在 5 m 至 4 m 之间，由 30% 减至停车。', 30 * (distance - 4))
    if distance <= 16:
        return result(1, 'warn', '分区减速', '接近障碍物，距目标 5 m 时降至 30%。', 30 + 70 * (distance - 5) / 11)
    return result(0, 'ok', '障碍物在区外', '目标距离超过 16 m。', 100.)


class Exercise:
    """Integrate wheel speeds between fresh observations, never across a sensor gap."""

    def __init__(self, task, camera, sample):
        self.task = task
        self.direction = -1 if camera in ('C19', 'C20', 'rear') else 1
        self.travel = self.offset = self.yaw = 0.
        self.steering = False
        if task == 'steer':
            self.offset = {'left': -.08, 'right': .08, 'center': .022, 'outside': .125, 'fault': .08}[sample]
            if sample in ('left', 'right'):
                self.yaw = self.direction * (.12 if self.offset > 0 else -.12)

    def _steer(self, vision, lasers, baseline):
        def result(*args, offset=None, heading=None, diff=0.):
            data = _report(*args, offset=offset, heading=heading)
            speed = data['speed']
            data['motors'] = [round(speed + diff, 2)] * 2 + [round(speed - diff, 2)] * 2
            return data

        if not all(map(_valid, lasers)):
            return result('unknown', '激光信号中断', '无法校验横偏与航向，停止纠偏。')
        front, rear = lasers
        lateral = (front + rear) / 2 - NOMINAL_MM
        heading = degrees(atan2(front - rear, baseline * 1000))
        pose = dict(offset=round(lateral, 2), heading=round(heading, 3))
        if abs(lateral) > 100.:
            return result('danger', '超出纠偏范围', '横偏超过 100 mm，停车等待复核。', **pose)
        if rail(lasers)['speed'] == 0:
            return result('danger', '滑触线距离异常', '激光读数超出允许区间，暂停行走。', **pose)
        if not _valid(vision) or abs(vision - lateral) > 45.:
            return result('unknown', '黄线校验未通过', '跑道线缺失或与激光读数不符，暂停行走。', **pose)

        # The two rangefinders provide the primary reference. Limit the
        # contribution of the distant, extrapolated runway edges.
        offset = .85 * lateral + .15 * vision
        pose['offset'] = round(offset, 2)
        if abs(offset) > 100.:
            return result('danger', '超出纠偏范围', '横偏超过 100 mm，停车等待复核。', **pose)
        if abs(offset) > 50.:
            self.steering = True
        elif abs(offset) < 5. and abs(heading) < .06:
            self.steering = False
        if not self.steering:
            return result('ok', '直线行走', '横偏在 ±50 mm 内，四台马达同速行走。', 100., **pose)

        # Look ahead 2.5 m. Limit the requested yaw so the leading and
        # trailing probes stay in range while the centre moves laterally.
        target = -self.direction * degrees(atan2(offset, 2500.))
        limit = min(1.1, degrees(atan2(140 - abs(lateral), baseline * 500)))
        rate = max(-.95, min(.95, 2.1 * (max(-limit, min(limit, target)) - heading)))
        diff = self.direction * radians(rate) * TRACK / (2 * FULL_SPEED) * 100
        return result('warn', '正在纠偏', '根据黄线与双端测距调节两侧马达，向跑道中心回正。',
                      80., diff=diff, **pose)

    def observe(self, observation):
        evidence = dict(observation)
        if self.task == 'steer':
            result = self._steer(evidence['vision'], evidence['lasers'], evidence.pop('baseline'))
        elif self.task == 'rail':
            result = rail(evidence['lasers'])
        else:
            result = collision(evidence['distance'], evidence['kind'], evidence['area'], evidence['valid'])
        if self.travel >= RUN_LENGTH and result['speed'] > 0:
            result.update(_report('ok', '本次行走完成', '已驶过 14 m，点击重新开始可再次演练。'))
            if self.task == 'steer':
                result['motors'] = [0.] * 4
        return dict({'lines': [], 'boxes': []}, **evidence, **result, travel=round(self.travel, 3))

    def advance(self, dt, report):
        if not report or not report['speed'] or self.travel >= RUN_LENGTH:
            return False
        dt = max(0., min(.1, dt))
        speed = FULL_SPEED * report['speed'] / 100
        dt = min(dt, (RUN_LENGTH - self.travel) / speed)
        if self.task == 'steer':
            left, _, right, _ = report['motors']
            dyaw = self.direction * degrees(FULL_SPEED * (left - right) / (TRACK * 100)) * dt
            course = radians(self.yaw + dyaw / 2)
            self.offset += self.direction * speed * sin(course) * dt
            self.yaw += dyaw
            speed *= cos(course)
        self.travel = min(RUN_LENGTH, self.travel + speed * dt)
        if RUN_LENGTH - self.travel < 1e-6:
            self.travel = RUN_LENGTH
        return dt > 0.
