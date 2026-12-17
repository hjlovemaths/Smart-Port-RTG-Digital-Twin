"""100 ms position feedback loop for the private 4C MSPS exercise.

All commands act on a kinematic model. No PLC or port context is used.
"""

from collections import deque
from math import copysign

from sim2real_msps import sample


PERIOD = .1
# 015 / R03 is the pickup reference in the 4C stage. Positive X points to
# the power room, positive Y to bay 013. Z is the spreader contact height.
ROW_X = {r: .609885 + (r - 3) * 2.818 for r in range(2, 6)}
SPEED = {'gantry': 1.25, 'trolley': 1.65, 'hoist': .9}


class Exercise:
    def __init__(self, bay_camera):
        self.bay_camera = bay_camera
        self.axis = self.run = None
        self.errors = deque(maxlen=100)

    def configure(self, task, target, signal, paused, run):
        axis = 'gantry' if task == 'assist' else task
        reset = (axis, run) != (self.axis, self.run)
        if reset:
            self.pose = dict(gantry=0., trolley=ROW_X[3], hoist=13., offset=0., heading=0.)
            if axis == 'gantry':
                self.pose.update(gantry=self.bay_camera.centers[17 if target != 17 else 13], offset=.057, heading=-.24)
            elif axis == 'trolley':
                self.pose['trolley'] = ROW_X[2 if target >= 4 else 5]
            else:
                self.pose['hoist'] = 13.8 if target < 13 else 9.
            self.tick = 0
        if reset or self.target != target:
            self.aligned = False
            self.stable = 0
        if reset or self.task != task:
            self.errors.clear()
        self.axis, self.task, self.run = axis, task, run
        self.target, self.signal, self.paused = target, signal, paused
        self.goal = self.bay_camera.centers[target] if axis == 'gantry' else ROW_X[target] if axis == 'trolley' else float(target)
        self._observe()

    def _observe(self):
        bay, delta = self.bay_camera.read(self.pose['gantry'])
        if bay is None:
            raise ValueError('贝号标记超出 MSPS 仿真识别范围。')
        vision = self.bay_camera.centers[bay] + delta
        backup = self.signal == 'backup'
        result = sample(self.tick, **self.pose, bay=bay, vision=vision, outage=self.signal != 'fixed')
        if backup:
            # Only the back-up bay camera is powered in this exercise.
            for field in ('heading', 'offset', 'trolley', 'hoist'):
                result[field] = None
            for key in ('gantry', 'assist'):
                diff = vision - self.pose['gantry']
                result[key].update(fused=vision, error=diff, ok=abs(diff) <= .05, sources={'bay': vision})
        reading = result[self.task]
        self.remaining = self.goal - result[self.axis]['fused']
        if self.errors and self.errors[-1][0] == self.tick:
            self.errors.pop()
        self.errors.append((self.tick, round(reading['error'] * 1000, 2)))
        if backup:
            phase = 'backup'
        elif self.paused:
            phase = 'paused'
        elif self.aligned:
            phase = 'aligned'
        else:
            phase = 'fine' if abs(self.remaining) < .42 else 'travel'
        result.update(task=self.task, target=self.target, goal=self.goal, signal=self.signal,
                      phase=phase, remaining=self.remaining, bayDelta=delta,
                      errors=[e for _, e in self.errors])
        self.result = result

    def advance(self):
        if self.paused:
            return
        if not self.aligned and self.signal != 'backup':
            # Slow down near the goal. Require several consistent samples
            # before latching the stop so sensor noise cannot cause hunting.
            error = abs(self.remaining)
            fine = error < .42
            limit = self.result[self.axis]['limit']
            self.stable = self.stable + 1 if error < limit * .8 else 0
            self.aligned = self.stable >= 4
            if not self.aligned:
                step = min(SPEED[self.axis] * PERIOD, error * (.17 if fine else .28))
                self.pose[self.axis] += copysign(step, self.remaining)
                if self.axis == 'gantry':
                    self.pose['offset'] -= .09 * self.result['offset']['fused']
                    self.pose['heading'] -= .09 * self.result['heading']['fused']
        self.tick += 1
        self._observe()
