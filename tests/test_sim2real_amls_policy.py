"""Deterministic training and closed-loop descent checks for the AMLS exercise."""

from math import inf, nan
from pathlib import Path
from random import Random
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))

from sim2real_amls_policy import ACTIONS, POLICY, descent, train


def simulate(gap, tick, speed=0.):
    """Use the same acceleration-limited actuator as the private Kit exercise."""
    elapsed, commands = 0., []
    while gap > 0:
        assert elapsed < 7, 'descent stalled'
        dt = tick()
        target = descent(gap, speed)
        assert target in ACTIONS
        if not commands or commands[-1] != target:
            commands.append(target)
        speed += min(.55*dt, max(-.55*dt, target-speed))
        gap -= speed * dt
        elapsed += dt
    assert speed <= .07
    return elapsed, commands


def test_offline_policy_matches_frozen_actions():
    assert train() == POLICY


@pytest.mark.parametrize('dt', [.03, .04, .05, .07, .08, .10, .12])
def test_cruise_then_predictive_braking_and_creep(dt):
    elapsed, commands = simulate(1.3, lambda: dt)
    assert 4 <= elapsed <= 6
    assert commands == [.18, .33, .52, .33, .18, .09, .04]
    elapsed, commands = simulate(.45, lambda: dt)
    assert 2 <= elapsed <= 3 + dt
    assert commands[-1] == .04


def test_jitter_and_restarts_during_descent():
    rng = Random(4091)
    for _ in range(240):
        gap = rng.uniform(.001, 1.55)
        # Start at rest or from a feasible moving state after re-acquisition.
        speed = rng.uniform(0., min(.52, (2*.55*gap)**.5))
        simulate(gap, lambda: rng.uniform(.03, .12), speed)


def test_feedback_and_invalid_readings():
    assert descent(1., 0.) < descent(1., .33)
    assert descent(.1, .52) == .04
    for gap, speed in [(nan, .1), (inf, .2), (.3, nan), (.3, inf), (0, .04), (-.01, 0), (1, -.2)]:
        assert descent(gap, speed) == 0.
