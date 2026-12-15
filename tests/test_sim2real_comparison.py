import math
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))
from sim2real_comparison import summarize_comparison


def take(amplitude, stop):
    frames = []
    # Both peaks fall between the 10 Hz samples sent to the chart.
    for i in range(-90, 211):
        phase = 'transfer' if i < 0 else 'settle' if i < 210 else 'complete'
        y = 0.2 + amplitude * {-89: 2., 1: -1., 2: 1.}.get(i, 0.)
        frames.append({'time': stop + i / 30, 'phase': phase, 'complete': i == 210,
                       'staticOffsetY': 0.2, 'sway': {'y': y, 'offset': math.hypot(0.3, y)}})
    return {'frames': frames, 'sampleRate': 30}


def test_compare_uses_full_resolution_horizontal_peaks_and_signed_residuals():
    result = summarize_comparison({**take(0.6, 8), 'controlled': take(0.1, 10)}, 10.5)
    assert result['periodS'] == pytest.approx(2 * math.pi * math.sqrt(10.5 / 9.81))
    for key, amplitude, stop in [('off', 0.6, 8), ('on', 0.1, 10)]:
        summary = result[key]
        assert summary['stopS'] == stop and summary['transferS'] == 3 and summary['cycleS'] == stop + 7
        assert summary['peakM'] == pytest.approx(math.hypot(0.3, 0.2 + 2 * amplitude))
        assert summary['settlePeakM'] == pytest.approx(math.hypot(0.3, 0.2 + amplitude))
        assert summary['swingPpM'] == pytest.approx(2 * amplitude)
        assert summary['settleRmsM'] == pytest.approx(amplitude * math.sqrt(2 / 210))
        trace = summary['trace']
        assert len(trace) == 101 and trace[30] == [0, 0.2]
        assert trace[0] == [-3, 0.2] and trace[-1] == [7, 0.2]
        assert max(y for _, y in trace) == pytest.approx(0.2)


def test_compare_interpolates_phase_boundaries_and_preserves_sign():
    result = take(0.4, 10)
    for frame in result['frames']:
        frame['phaseElapsed'] = 1 / 120
        frame['sway']['y'] = frame['time'] - 11
    summary = summarize_comparison({**result, 'controlled': result}, 9)['on']
    assert summary['stopS'] == pytest.approx(10 - 1 / 120)
    assert summary['trace'][30] == pytest.approx([0, -1 - 1 / 120])


def test_separate_wait_windows_end_at_descent_without_padding():
    off, on = take(.6, 8), take(.1, 10)
    for frame in on['frames'][99:-1]:
        frame['phase'] = 'dropLower'
    result = summarize_comparison({**off, 'controlled': on}, 7.5)
    assert result['off']['waitS'] == 7
    assert result['on']['waitS'] == pytest.approx(.3)
    assert result['on']['trace'][-1][0] == pytest.approx(.3)
    assert result['on']['landingS'] == pytest.approx(10.3)


def test_compare_requires_both_takes_and_steady_wind_offset():
    with pytest.raises(ValueError):
        summarize_comparison(take(1, 10), 10)
    controlled = take(0.1, 11)
    controlled['frames'][91].pop('staticOffsetY')
    with pytest.raises(ValueError):
        summarize_comparison({**take(1, 10), 'controlled': controlled}, 10)
    del controlled['frames'][91]
    with pytest.raises(ValueError, match='采样不完整'):
        summarize_comparison({**take(1, 10), 'controlled': controlled}, 10)
