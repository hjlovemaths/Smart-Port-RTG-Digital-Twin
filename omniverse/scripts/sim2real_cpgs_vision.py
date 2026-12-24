"""Recover truck identity and trailer pose from a calibrated overhead JPEG.

Input is limited to video and the requested loading position. In particular,
neither the selected truck number nor its simulated transform enters here.
"""

from io import BytesIO
from math import atan2, degrees, hypot

import numpy as np
from PIL import Image

from sim2real_airs_ocr import DIGITS, HEIGHT, LETTERS, PITCH, STEP, _classify, _rectify
from sim2real_cpgs_camera import (CAB_HEIGHT, CAB_Y, CAB_Z, EYE_Z, MARK_X, MARK_Y, MARK_Z,
                                   SLOT_Y, SPAN, footprint)


def _blobs(mask, ppm):
    """Centroids of isolated, filled reflector patches in one half lane."""
    # Chroma ringing around the opposite-colour foil can leave isolated
    # pixels on otherwise empty rows and columns of a compressed frame.
    columns = np.flatnonzero(mask.sum(axis=0) >= .07 * ppm)
    if not columns.size:
        return
    for run in np.split(columns, np.flatnonzero(np.diff(columns) > 2) + 1):
        left, right = run[0], run[-1] + 1
        if not .21 * ppm < right - left < .48 * ppm:
            continue
        strip = mask[:, left:right]
        rows = strip.sum(axis=1) >= .08 * ppm
        v, u = np.nonzero(strip & rows[:, None])
        if not len(v):
            continue
        if .12 * ppm < np.ptp(v) < .37 * ppm and .033 * ppm**2 < len(v) < .14 * ppm**2:
            yield (float(left + u.mean() + .5), float(v.mean() + .5))


def _ends(mask, ppm):
    mid, origin = mask.shape[0] // 2, mask.shape[1] / 2
    upper = list(_blobs(mask[:mid], ppm))
    for u, v in _blobs(mask[mid:], ppm):
        for a, b in upper:
            if abs(u - a) < .16 * ppm and abs((mid + v - b) / ppm - 2 * MARK_X) < .07:
                yield np.array([[(a-origin)/ppm, (b-mid)/ppm], [(u-origin)/ppm, v/ppm]])


def _pose(image, slot):
    """Fit a rigid transform to all four corners and reject inconsistent geometry."""
    w, h = image.size
    ppm = w / SPAN
    band = round(1.65 * ppm)
    roi = image.crop((0, h//2 - band, w, h//2 + band))
    r, g, b = np.asarray(roi, dtype=np.int16).transpose(2, 0, 1)
    # Painted lane stripes under STS shadows can have a blue-green bias
    # of 50 levels. The two reflective foils stay strongly saturated.
    rear = list(_ends((r - g > 90) & (b - g > 90), ppm))
    if not rear:
        return None
    pitch = MARK_Y[slot]
    model = np.array([[-pitch, -MARK_X], [-pitch, MARK_X], [pitch, -MARK_X], [pitch, MARK_X]])
    candidates = []
    # The blue roof ridges also have a low red channel under direct light.
    # Only the cyan foil has two similarly bright green and blue channels.
    for front in _ends((g - r > 90) & (b - r > 90) & (abs(g - b) < 35), ppm):
        for back in rear:
            actual = np.vstack((back, front))
            along, across = actual.mean(axis=0)
            actual -= (along, across)
            # The image Y axis points down, so a positive yaw raises the cab.
            dot = float(np.sum(actual * model))
            cross = float(model[:, 1] @ actual[:, 0] - model[:, 0] @ actual[:, 1])
            length = hypot(dot, cross)
            if not length or dot / length < .99:
                continue
            c, s = dot / length, cross / length
            residual = actual - model @ [[c, -s], [s, c]]
            if np.max(np.linalg.norm(residual, axis=1)) < .055:
                candidates.append((float(along), float(across), c, s))
    return candidates[0] if len(candidates) == 1 else None


def _roof_id(image, slot, along, across, c, s):
    # Rectify the higher cab plane separately. Fit both four- and five-
    # character stencils without looking at the job's assigned vehicle ID.
    arm = CAB_Y - SLOT_Y[slot]
    span = SPAN * (EYE_Z - CAB_Z) / (EYE_Z - MARK_Z)
    origin = (.5 + (along + c * arm) / span, .5 + (across - s * arm) / (span * 9/16))
    scale = CAB_HEIGHT * STEP / PITCH / span
    # Text advances to the driver's right (+X). Down the rectified
    # character rows points towards the trailer (-Y), including cab yaw.
    basis = np.array([[s, -c], [c * 16/9, s * 16/9]]) * scale
    w, h = 5 * PITCH + 8, HEIGHT + 8
    matrix = np.eye(3)
    matrix[:2, :2] = basis
    matrix[:2, 2] = origin - basis @ [w / 2, h / 2]
    tile = _rectify(image.convert('L'), matrix, (w, h))
    best = '', 0.
    for n in (4, 5):
        centers = [w//2 - (n-1)*PITCH//2 + i * PITCH for i in range(n)]
        for dy in (3, 4, 5):
            for dx in (-1, 0, 1):
                text, score = _classify(tile[dy:dy+HEIGHT], [x+dx for x in centers],
                                        [LETTERS] * (n-3) + [DIGITS] * 3)
                if score > best[1]:
                    best = text, score
    return best[0] if best[1] >= .58 else ''


def read(jpeg, frame, slot):
    with Image.open(BytesIO(jpeg)) as image:
        pose = _pose(image, slot)
        result = dict(frame=frame, target=footprint(slot), polygon=None, center=None,
                      longitudinal=None, lateral=None, yaw=None, vehicle='')
        if pose is None:
            return result
        along, across, c, s = pose
        return dict(result, polygon=footprint(slot, *pose),
                    center=[.5 + along / SPAN, .5 + across / (SPAN * 9/16)],
                    longitudinal=round(-along * 100, 1), lateral=round(across * 100, 1),
                    yaw=round(degrees(atan2(s, c)), 2), vehicle=_roof_id(image, slot, *pose))
