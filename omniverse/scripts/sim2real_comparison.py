"""Measure stationary-trolley intervals up to each actual descent."""

from bisect import bisect_left
import math

from sim2real_physx_worker import GRAVITY


TRACE_HZ = 10


def _trace(frames, start, stop, wait):
    # Phase boundaries can fall between 30 Hz samples. Interpolate only the
    # display curve so both traces include the exact instant of braking to rest.
    times = [frame['time'] for frame in frames]
    if any(a >= b for a, b in zip(times, times[1:])):
        raise ValueError('对比轨迹时间必须递增。')

    def interpolate(at):
        right = bisect_left(times, at)
        if right == 0 or right == len(times):
            return frames[0 if right == 0 else -1]['sway']['y']
        left = right - 1
        weight = (at - times[left]) / (times[right] - times[left])
        y = frames[left]['sway']['y']
        return y + weight * (frames[right]['sway']['y'] - y)

    first = start - stop
    ticks = range(math.floor(first * TRACE_HZ) + 1, math.ceil(wait * TRACE_HZ))
    points = [[first, interpolate(start)]]
    for tick in ticks:
        relative = tick / TRACE_HZ
        if first + 1e-8 < relative < wait - 1e-8:
            points.append([relative, interpolate(stop + relative)])
    points.append([wait, interpolate(stop + wait)])
    return points


def _summarize(trajectory):
    frames = trajectory['frames']
    transfer = [f for f in frames if f['phase'] == 'transfer']
    parked = [f for f in frames if f['phase'] == 'settle']
    if not transfer or not parked or not frames[-1]['complete']:
        raise ValueError('对比需要完整的转运和停车观摆轨迹。')
    start = transfer[0]['time'] - transfer[0].get('phaseElapsed', 0.)
    stop = parked[0]['time'] - parked[0].get('phaseElapsed', 0.)
    descent = next((f for f in frames if f['time'] > parked[-1]['time']), None)
    if not descent or descent['phase'] not in ('dropLower', 'complete'):
        raise ValueError('缺少落箱起始时刻。')
    end = descent['time'] - descent.get('phaseElapsed', 0.)
    wait = end - stop
    if not (0 <= start < stop <= parked[-1]['time'] < end <= frames[-1]['time']):
        raise ValueError('对比轨迹的转运或停车观摆时间无效。')
    if 'sampleRate' in trajectory:
        step = 1 / trajectory['sampleRate']
        if parked[0]['time'] - stop >= step + 1e-8 or any(
            abs(b['time'] - a['time'] - step) > 1e-8 for a, b in zip(parked, parked[1:] + [descent])
        ):
            raise ValueError('停车观摆采样不完整，无法比较余摆。')
    signed_y = [f['sway']['y'] for f in parked]
    energy = math.fsum((f['sway']['y'] - f['staticOffsetY']) ** 2 for f in parked)
    return {
        'transferS': stop - start,
        'cycleS': frames[-1]['time'],
        'peakM': max(f['sway']['offset'] for f in transfer),
        'settlePeakM': max(f['sway']['offset'] for f in parked),
        'swingPpM': max(signed_y) - min(signed_y),
        'settleRmsM': math.sqrt(energy / len(parked)),
        'stopS': stop,
        'stopAmplitudeM': parked[0].get('landing', {}).get('amplitude'),
        'stopSpeedMps': parked[0].get('landing', {}).get('speed'),
        'stopErrorM': parked[0].get('landing', {}).get('error'),
        'waitS': wait,
        'landingS': end,
        'trace': _trace(frames, start, stop, wait),
    }


def summarize_comparison(trajectory, rope_length):
    """Compare signed trolley-axis motion and absolute horizontal deflection separately."""
    try:
        return {
            'off': _summarize(trajectory),
            'on': _summarize(trajectory['controlled']),
            'periodS': 2 * math.pi * math.sqrt(rope_length / GRAVITY),
        }
    except (KeyError, TypeError, IndexError, OverflowError) as error:
        raise ValueError('PhysX 未返回完整的防摇对比轨迹。') from error
