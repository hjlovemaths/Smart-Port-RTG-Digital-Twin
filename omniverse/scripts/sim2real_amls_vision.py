"""Calibrated four-point C3 measurements from the RTG220 MJPEG feed."""

from dataclasses import dataclass
from io import BytesIO
from math import atan2, degrees, hypot, radians, tan

import numpy as np
from PIL import Image


@dataclass(frozen=True)
class Calibration:
    feet: int
    fov: float
    distance: float
    target_z: float
    marker_z: float
    arm: float
    reach: float
    marker_arm: float
    floor_lines: bool = False


@dataclass(frozen=True)
class Measurement:
    frame: int
    target: tuple
    spreader: tuple
    height: float
    markers: list
    center: list


def _regions(counts, minimum, gap):
    idx = np.flatnonzero(counts >= minimum)
    if not idx.size:
        return
    for run in np.split(idx, np.flatnonzero(np.diff(idx) > gap) + 1):
        if len(run) >= 4:
            yield int(run[0]), int(run[-1]+1)


def _reflector(mask, size):
    """Select a filled patch, ignoring the fine ringing around JPEG edges."""
    found = []
    # Suspension cables can divide a patch into two strips. Measure the
    # common outline so that the remaining brighter half cannot bias yaw.
    gap = max(3, round(size * .58))
    for left, right in _regions(mask.sum(axis=0), max(3., size * .22), gap):
        if not .5 * size < right - left < 2.3 * size:
            continue
        strip = mask[:, left:right]
        for top, bottom in _regions(strip.sum(axis=1), max(3., size * .24), gap):
            if not .42 * size < bottom - top < 1.9 * size:
                continue
            patch = strip[top:bottom]
            if patch.mean() > .35:
                found.append((patch.sum(), (left+right)/2, (top+bottom)/2))
    return max(found)[1:] if found else None


def _painted_corner(region, ppm, sx, sy):
    # In shadow a yellow stripe may be just three pixels wide. Locate
    # its centre from the length of each scan line, independently for
    # the two strokes. JPEG colour bleed affects their edges unevenly.
    if region.sum() < max(12, .028 * ppm**2):
        return None
    point = []
    for axis, sign in ((0, sy), (1, sx)):
        counts = region.sum(axis=axis)
        stripe = np.flatnonzero(counts >= .22 * ppm)
        if len(stripe) < 2 or np.ptp(stripe) + 1 > .14 * ppm:
            return None
        center = float(np.average(stripe + .5, weights=counts[stripe]))
        # The other stroke must extend into this slot, not the next bay.
        along = (center - (np.arange(len(counts)) + .5)) * sign
        if not np.any((along > .23 * ppm) & (counts >= 2)):
            return None
        point.append(center)
    return point


def _measure(mask, focal, arm, reach, expected_ppm, size, fixed, floor_lines=False):
    # The cab is left (+Y), so image right is -Y and image down is -X.
    h, w = mask.shape
    pixels, world = [], []
    for sx, sy in ((-1, -1), (-1, 1), (1, 1), (1, -1)):
        if fixed:
            # The surveyed landing cell is fixed in the calibrated C3
            # frame. Keep painted RTG wheelsets out of the tag search.
            u = round(w/2 + sy * reach * expected_ppm)
            v = round(h/2 + sx * arm * expected_ppm)
            inner = round((.51 if floor_lines else .31) * expected_ppm)
            outer = round((.12 if floor_lines else .21) * expected_ppm)
            x0, y0 = max(0, u - (inner if sy > 0 else outer)), max(0, v - (inner if sx > 0 else outer))
            right = u + (outer if sy > 0 else inner)
            bottom = v + (outer if sx > 0 else inner)
            region = mask[y0:bottom, x0:right]
        else:
            x0, y0 = (0 if sy < 0 else w//2), (0 if sx < 0 else h//2)
            region = mask[y0:y0+h//2, x0:x0+w//2]
        if floor_lines:
            point = _painted_corner(region, expected_ppm, sx, sy)
        else:
            point = _reflector(region, expected_ppm * size)
        if point is None:
            return None
        pixels.append([x0 + point[0], y0 + point[1]])
        world.append([-sx * arm, -sy * reach])
    model = np.array(world)
    image = np.array(pixels)
    measured = ((w/2, h/2) - image)[:, ::-1]
    center = measured.mean(axis=0)
    measured -= center
    dot = float((model * measured).sum())
    cross = float(model[:, 0] @ measured[:, 1] - model[:, 1] @ measured[:, 0])
    length = hypot(dot, cross)
    if not length or dot / length < .99:
        return None
    scale = length / float((model * model).sum())
    c, s = dot / length, cross / length
    if fixed:
        if abs(scale - expected_ppm) > .035 * expected_ppm:
            return None
        scale = expected_ppm
    if np.max(np.linalg.norm(measured / scale - model @ [[c, s], [-s, c]], axis=1)) > .045:
        return None
    pose = (float(center[0] / scale), float(center[1] / scale), degrees(atan2(cross, dot)))
    return pose, focal / scale, (image / [w, h]).tolist()


def _pixels(jpeg):
    with Image.open(BytesIO(jpeg)) as rgb:
        w, h = rgb.size
        r, g, b = np.asarray(rgb, dtype=np.int16).transpose(2, 0, 1)
    return w, r, g, b


def _target(pixels, focal, calibration):
    _, r, g, b = pixels
    target_ppm = focal / (calibration.distance - calibration.target_z)
    if calibration.floor_lines:
        # Preserve dim yellow in the crane shadow. Shape and calibrated
        # spacing are checked independently at all four corners.
        mask = (g-b > 23) & (r-b > 26) & (g > 42)
    else:
        # Exclude the blue roof rails that touch the painted casting.
        mask = (g-r > 72) & (b-r > 72) & (g * 5 >= b * 4)
    return _measure(mask, focal, calibration.arm, calibration.reach, target_ppm, .20,
                    True, calibration.floor_lines)


def read_target(jpeg, calibration):
    pixels = _pixels(jpeg)
    focal = .5 * pixels[0] / tan(radians(calibration.fov / 2))
    return _target(pixels, focal, calibration)


def read(jpeg, frame, calibration, datum=None):
    """Track a fixed image-measured target and freshly observed spreader."""
    pixels = _pixels(jpeg)
    w, r, g, b = pixels
    focal = .5 * w / tan(radians(calibration.fov / 2))
    half = 6.096 if calibration.feet == 40 else 3.029
    if datum is None:
        datum = _target(pixels, focal, calibration)
    if not datum:
        return None
    # The spreader height is unknown. Its known tag spacings determine
    # the second plane's scale independently of the static survey targets.
    tool = _measure((r-g > 92) & (b-g > 92), focal, calibration.marker_arm, half-.10,
                    focal / (calibration.distance - calibration.marker_z - .65), .20, False)
    if not tool:
        return None
    pose, depth, corners = tool
    height = calibration.distance - calibration.marker_z - depth
    if not -.12 <= height <= 1.9:
        return None
    return Measurement(frame, datum[0], pose, height, datum[2] + corners,
                       np.mean(corners, axis=0).tolist())
