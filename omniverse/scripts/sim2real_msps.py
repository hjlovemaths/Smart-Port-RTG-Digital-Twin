"""MSPS observation simulator for the Waisi RTG220, in metres and degrees.

The stage supplies reference poses. Bay markings, box corners, encoders and
ranges are simulated at the calibrated position-output level, without OCR or
hardware input. Noise scales below are scenario parameters, not specifications.
"""

from math import atan2, cos, degrees, hypot, isfinite, radians, sin, sqrt
from random import Random

from rtg_product_model import MOUNTS


ANTENNAS = {key: MOUNTS[key].point[:2] for key in ('RTK1', 'RTK2')}
DX, DY = (b - a for a, b in zip(ANTENNAS['RTK1'], ANTENNAS['RTK2']))
BASELINE = hypot(DX, DY)
RTK_SIGMA = .020
BAY_SIGMA, CORNER_SIGMA = .044, .031
RTK_YAW_SIGMA = degrees(sqrt(2) * RTK_SIGMA / BASELINE)
CORNER_YAW_SIGMA = .18


def _angle(value):
    return (value + 180.) % 360. - 180.


def _result(truth, fused, sources, limit=None, *, angular=False):
    error = _angle(fused - truth) if angular else fused - truth
    return dict(truth=truth, fused=fused, error=error, sources=sources,
                limit=limit, ok=None if limit is None else abs(error) <= limit)


def _axis(position, encoder, other, key, limit):
    # The range is a cross-check, independent of the absolute encoder.
    row = _result(position, encoder, {'encoder': encoder, key: other}, limit)
    row.update(checkError=other - encoder, checkOk=abs(other - encoder) <= limit)
    return row


def _rotate(x, y, heading):
    c, s = cos(radians(heading)), sin(radians(heading))
    return x*c - y*s, x*s + y*c


def _rtk(rng, along, across, heading):
    # The diagonal CAD baseline has an intrinsic angle even at zero yaw.
    observations = {}
    for key, (x, y) in ANTENNAS.items():
        dx, dy = _rotate(x, y, heading)
        observations[key] = dict(across=rng.gauss(across + dx, RTK_SIGMA),
                                 along=rng.gauss(along + dy, RTK_SIGMA))
    dx = observations['RTK2']['across'] - observations['RTK1']['across']
    dy = observations['RTK2']['along'] - observations['RTK1']['along']
    yaw = degrees(atan2(DX*dy - DY*dx, DX*dx + DY*dy))
    station, offset = {}, {}
    for key, (x, y) in ANTENNAS.items():
        dx, dy = _rotate(x, y, yaw)
        station[key] = observations[key]['along'] - dy
        offset[key] = observations[key]['across'] - dx
    return observations, station, offset, yaw


def _blend(primary, sigma, secondary, secondary_sigma, *, angular=False):
    """Inverse variance weighting. Missing satellite fixes contribute no weight."""
    if primary is None:
        return secondary
    delta = secondary - primary
    weight = sigma**2 / (sigma**2 + secondary_sigma**2)
    if angular:
        return _angle(primary + weight * _angle(delta))
    return primary + weight * delta


def sample(tick, *, gantry, trolley, hoist, offset=0., heading=0., bay=None, outage=False, vision=None):
    """Repeatable 100 ms sample. Heading is relative to the aligned gantry.

    RTK1/2 sources are reduced to the gantry origin. The antennas field keeps
    the original horizontal observations. An independent bay vision estimate
    may replace the simulated bay measurement in metres. Reference poses generate the
    observations and score errors, never fill missing satellite readings.
    """
    if type(tick) is not int or tick < 0 or not all(map(isfinite, (gantry, trolley, hoist, offset, heading))):
        raise ValueError('MSPS 需要非负整数采样序号和有限的场景坐标')
    rng = Random(tick)
    # Draw the non-satellite observations first to keep replays identical
    # when comparing the same tick with and without RTK lock.
    marks = dict(bay=rng.gauss(gantry, BAY_SIGMA), corner=rng.gauss(gantry, CORNER_SIGMA))
    if vision is not None:
        if not isfinite(vision):
            raise ValueError('贝位视觉定位值必须为有限数')
        marks['bay'] = vision
    auxiliary = _blend(marks['bay'], BAY_SIGMA, marks['corner'], CORNER_SIGMA)
    aux_sigma = BAY_SIGMA * CORNER_SIGMA / hypot(BAY_SIGMA, CORNER_SIGMA)
    corner_offset = rng.gauss(offset, CORNER_SIGMA)
    corner_yaw = _angle(rng.gauss(heading, CORNER_YAW_SIGMA))
    carriage = _axis(trolley, round(rng.gauss(trolley, .007), 3),
                     rng.gauss(trolley, .011), 'radar', .020)
    lift = _axis(hoist, round(rng.gauss(hoist, .018), 3), rng.gauss(hoist, .025), 'L5', .060)

    if outage:
        antennas = stations = offsets = dict.fromkeys(ANTENNAS)
        station = deviation = yaw = None
    else:
        antennas, stations, offsets, yaw = _rtk(rng, gantry, offset, heading)
        station, deviation = sum(stations.values()) / 2, sum(offsets.values()) / 2
    pair_sigma = RTK_SIGMA / sqrt(2)
    fused = _blend(station, pair_sigma, auxiliary, aux_sigma)
    across = _blend(deviation, pair_sigma, corner_offset, CORNER_SIGMA)
    angle = _blend(yaw, RTK_YAW_SIGMA, corner_yaw, CORNER_YAW_SIGMA, angular=True)
    return dict(
        tick=tick, simulated=True, outage=outage, coarse=outage, bay=bay,
        baseline=BASELINE, antennas=antennas,
        gantry=_result(gantry, fused, {**stations, **marks}, .050),
        assist=_result(gantry, auxiliary, marks, .050),
        offset=_result(offset, across, dict(offsets, corner=corner_offset)),
        heading=_result(heading, angle, dict(RTK=yaw, corner=corner_yaw), angular=True),
        trolley=carriage, hoist=lift,
    )
