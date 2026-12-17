"""Offline tabular Q-learning for the simulated AMLS vertical approach only."""

from bisect import bisect_right
from math import isfinite


ACCEL = .55
MAX_STEP = .12
ACTIONS = (.04, .09, .18, .33, .52)
SPEEDS = (0., *ACTIONS)
MIDPOINTS = (.02, .065, .135, .255, .425)
GAPS = (.020, .035, .069, .088, .150, .210, .310, .440, .680, 1.55)

# Rows are gap bands, columns are measured speed bands. Each entry indexes
# ACTIONS. Frozen after training, so entering a viewport costs no training time.
POLICY = (
    (0, 0, 0, 0, 1, 3),
    (0, 0, 0, 0, 1, 3),
    (1, 1, 1, 1, 1, 3),
    (1, 1, 1, 1, 1, 3),
    (2, 2, 2, 2, 2, 3),
    (2, 2, 2, 2, 2, 3),
    (2, 2, 3, 3, 3, 3),
    (2, 2, 3, 3, 3, 3),
    (2, 2, 3, 3, 4, 4),
    (2, 2, 3, 3, 4, 4),
)


def _state(gap, speed):
    return min(len(GAPS)-1, bisect_right(GAPS, gap)), bisect_right(MIDPOINTS, speed)


def descent(gap, speed):
    """Positive target m/s. The simulator limits acceleration and tests contact."""
    if not isfinite(gap) or not isfinite(speed) or gap <= 0 or speed < 0:
        return 0.
    band, level = _state(gap, speed)
    action = POLICY[band][level]
    # Reserve a full update interval plus braking distance to creep speed.
    # Demand maximum braking if the measured approach has already run ahead.
    creep = ACTIONS[0]
    if speed**2 - creep**2 > 2 * ACCEL * gap:
        return creep
    while action:
        target = ACTIONS[action]
        if target * MAX_STEP + (target**2 - creep**2) / (2 * ACCEL) <= gap:
            break
        action -= 1
    return ACTIONS[action]


def train(seed=1701, epochs=1100):
    """Rebuild the policy by sampling all state/action pairs in a 1-D simulator.

    A training transition holds a speed command over several control ticks.
    Integrate a constant acceleration ramp followed by constant velocity.
    At runtime the policy can change its choice on every tick.
    """
    from random import Random

    rng = Random(seed)
    q = [[[0.] * len(ACTIONS) for _ in SPEEDS] for _ in GAPS]
    for epoch in range(epochs):
        rate = .13 / (1 + .008 * epoch)
        for band, rows in enumerate(q):
            for speed, values in zip(SPEEDS, rows):
                gap = rng.uniform(GAPS[band-1] if band else 0., GAPS[band])
                dt = rng.uniform(.22, .34)
                for i, target in enumerate(ACTIONS):
                    v = speed + max(-ACCEL * dt, min(ACCEL * dt, target-speed))
                    remaining = gap - v * dt + .5 * (v-speed) * abs(v-speed) / ACCEL
                    # Trade time against energy, abrupt commands and speed near
                    # contact. A hard simulated touchdown ends the trajectory.
                    cost = 1 + 2.9*v*v + .70*(target-speed)**2 + .15*v*v/(gap+.015)
                    reward = -dt * cost
                    if remaining > 0:
                        next_band, next_level = _state(remaining, v)
                        reward += .99 * max(q[next_band][next_level])
                    elif v > .07:
                        reward -= 8.
                    values[i] += rate * (reward - values[i])

    # Take the largest monotone policy no faster than the greedy choices.
    # While braking, decreasing clearance and speed cannot trigger a speed-up.
    greedy = [[max(range(len(ACTIONS)), key=row.__getitem__) for row in rows] for rows in q]
    return tuple(tuple(min(min(row[level:]) for row in greedy[band:])
                       for level in range(len(SPEEDS))) for band in range(len(GAPS)))


if __name__ == '__main__':
    from pprint import pprint

    pprint(train())
