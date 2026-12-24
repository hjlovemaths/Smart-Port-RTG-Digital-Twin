"""Measure a hinged door from the four calibrated spreader camera JPEGs.

The camera origins follow the spreader ends. All projections here are local
to an end beam; neither box length nor the simulated pose is a reader input.
"""

from functools import lru_cache
from io import BytesIO

import numpy as np
from PIL import Image

from sim2real_airs_camera import DECK, DOOR_ENDS, LANE, projection
from sim2real_airs_ocr import _crop


LIMIT = 3


def _project(camera, x, depth, angle):
    # Project points on the horizontal top lip. The two ends are related
    # by a half-turn about Z, not by mirroring a captured image.
    sign = 1 if DOOR_ENDS[camera] == 'left' else -1
    theta = np.deg2rad(angle)
    c, s = np.cos(theta), np.sin(theta)
    dx, dy = x - 1.128, depth - .032
    across = LANE + sign * (1.128 + c * dx - s * dy)
    along = sign * (.032 + s * dx + c * dy)
    points = np.stack((across, along, np.full_like(across, DECK + 2.48), np.ones_like(across)))
    uvw = np.einsum('ij,j...->i...', projection(camera), points)
    return uvw[:2] / uvw[2]


@lru_cache(maxsize=8)
def _profiles(camera, width, height):
    # Sample across the 33 mm trim, omitting both interruptions for the
    # locking rods. The first profile is the reference (stationary) leaf.
    x = np.r_[.05:.11:.012, .24:.55:.012, .68:1.08:.012]
    depths = np.array([-.013, -.009, .001, .012, .023, .034, .038])[:, None, None]
    angles = np.r_[0, 0:61][:, None]
    xs = np.where(np.arange(len(angles))[:, None] == 0, -x, x)
    u, v = _project(camera, xs, depths, angles)
    return (v * height).astype(np.intp), (u * width).astype(np.intp)


def _measure(image, camera):
    """Fit one rigid rotation to the bright strip and its two dark margins."""
    pixels = np.asarray(image.convert('L'))
    outer, a, b, mid, c, d, inner = pixels[_profiles(camera, *image.size)].astype(np.float32)
    contrast = (b + mid + c) / 3 - np.maximum(outer, inner)
    edges = (b + c - a - d) / 2
    # Clip specular highlights. A single bright corner or a crossing lane
    # stripe does not provide support along the length of both door leaves.
    strength = (np.clip(contrast, 0, 95) + np.clip(edges, 0, 95)).mean(axis=1) / 2
    peak = 1 + int(np.argmax(strength[1:]))
    for index in (0, peak):
        if strength[index] < 18 or (contrast[index] > 12).mean() < .5:
            return None
    return peak - 1


def _observe(camera, jpeg, frame):
    image = Image.open(BytesIO(jpeg))
    angle = _measure(image, camera)
    if angle is None:
        return None
    xs = np.array([.030, 1.094])
    line = _project(camera, xs, .012, angle)
    # Include the closed reference position and the gap in the bounding box.
    uv = np.concatenate((line, _project(camera, xs, .012, 0)), axis=1)
    x, y = np.maximum(uv.min(axis=1) - [.014, .024], 0.)
    w, h = np.minimum(uv.max(axis=1) + [.014, .024], 1.) - [x, y]
    box = [float(i) for i in (x, y, w, h)]
    # Give the evidence crop some surrounding context on either side.
    margin = max(.02, (h * image.height / image.width - w) / 2)
    crop = _crop(image, [x - margin, y, w + margin * 2, h])
    return dict(frame=frame, source=camera, direction=DOOR_ENDS[camera],
                angle=angle, box=box, line=line.T.ravel().tolist(), crop=crop)


def door_motion(elapsed, peak, cycle, stopped, confirmed):
    """Brake into the gate, swing about the hinge, release only a clear pass.

    An alarm latches the truck stop until a new scenario is selected. The
    hinge test continues independently so the operator can see live motion.
    """
    # Keep an open leaf ajar throughout the pass. Smaller manual settings
    # (including a deliberate closure) stay fixed at their selected angle.
    low = min(3., peak) if cycle else peak
    if elapsed < 2.5:
        return -2.8 * (1. - elapsed / 2.5) ** 2, low, 'approach'
    t = elapsed - 2.5
    if t < .4:
        return 0., low, 'settle'
    duration = 10. if peak and cycle else 5.
    if not stopped and confirmed and t > duration:
        if t > duration + 2.5:
            return -2.8, low, 'next'
        return 2.8 * ((t - duration) / 2.5) ** 2, low, 'depart'
    if low == peak:
        return 0., peak, 'inspect'
    # Three seconds out, hold for two, then ease back to the lower limit.
    phase = t % duration
    fraction = min(1., max(0., min(phase - 1., 9. - phase) / 3.))
    return 0., low + (peak - low) * fraction**2 * (3 - 2 * fraction), 'inspect'


class DoorReader:
    """Fuse only JPEGs delivered with this update; retain no prior observations."""

    def __init__(self, display, calibration=None):
        self.display = display
        self.calibration = calibration or {}

    def _observe(self, camera, jpeg, frame):
        observation = _observe(self.calibration.get(camera, camera), jpeg, frame)
        if observation:
            observation.update(source=camera, direction=DOOR_ENDS[camera])
        return observation

    def read(self, jpeg, frame, others=None):
        current = self._observe(self.display, jpeg, frame)
        seen = [current] if current else []
        for camera, image in (others or {}).items():
            if image:
                observation = self._observe(camera, image, frame)
                if observation:
                    seen.append(observation)
        if not seen:
            return dict(frame=frame, value='', source='', angle=None, direction='none', box=None, line=None,
                        alarm=False, code='', reason='未确认箱门位置，仿真集卡等待复核')
        # Prefer the selected, higher-rate image unless another corner alone
        # detected an opening beyond the limit. Never project a peer's line.
        source = next((obs for obs in seen if obs['angle'] > LIMIT), seen[0])
        angle = source['angle']
        alarm = angle > LIMIT
        reason = '开度超过 3°，仿真集卡已停止' if alarm else '开度未超过 3°'
        if source is not current:
            reason += '，可切至 ' + source['source'] + ' 复核'
        return dict(source, alarm=alarm, code='E201' if alarm else '',
                    value='异常打开' if alarm else '已打开' if angle else '已关闭', reason=reason,
                    box=current['box'] if current else None, line=current['line'] if current else None)
