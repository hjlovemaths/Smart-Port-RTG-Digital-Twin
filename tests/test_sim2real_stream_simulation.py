import asyncio
import sys
import threading
from pathlib import Path

import pytest

pytest.importorskip('pxr')
from pxr import Sdf, Usd

SCRIPTS = Path(__file__).resolve().parents[1] / 'omniverse' / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import sim2real_stream_simulation as stream
from sim2real_stage_motion import RIG, SCENE, get_layout


@pytest.fixture
def stage():
    return Usd.Stage.Open(str(SCENE))


def test_baked_native_play_pause_replay_and_peak(stage):
    seen = []
    simulation = stream.Simulation(stage, seen.append)
    ready = simulation.state()
    assert ready['status'] == 'ready' and ready['engine'] == 'PhysX'
    assert ready['phase'] == 'pickLower' and ready['duration'] > 30
    simulation.command({'action': 'play'})
    simulation.tick(1.25)
    assert seen[-1] == pytest.approx(37.5)
    assert simulation.command({'action': 'pause'})['status'] == 'paused'
    simulation.tick(5)
    assert seen[-1] == pytest.approx(37.5)
    simulation.command({'action': 'play'})
    simulation.tick(100)
    complete = simulation.state()
    assert complete['status'] == complete['phase'] == 'complete'
    assert complete['time'] == pytest.approx(complete['duration'])
    assert complete['peakSway'] > 1.0 and complete['velocity']['gantry'] == 0.0
    replay = simulation.command({'action': 'play'})
    assert replay['time'] == 0 and replay['peakSway'] == 0
    assert replay['status'] == 'playing' and seen[-1] == 0


def fixed_trajectory(layout):
    frames = []
    for time, position, phase in ((0, layout['pickup'], 'pickLower'), (60, layout['dropoff'], 'complete')):
        center = {**position, 'z': position['z'] + layout['container']['height'] / 2}
        frames.append({'time': time, 'phase': phase, 'complete': phase == 'complete',
                       'velocity': {'gantry': 0}, 'anchor': {**position, 'z': layout['anchorHeight']},
                       'ropeEnd': {**position, 'z': layout['anchorHeight'] - 10.5}, 'container': center,
                       'ropeLength': 10.5, 'sway': {'x': 0, 'y': 0, 'offset': 0, 'angleDeg': 0}})
    return {'engine': 'PhysX', 'frames': frames}


def comparison_trajectory(layout):
    def take(stop, residual):
        first, last = fixed_trajectory(layout)['frames']
        last['time'] = stop + 15
        frames = [first]
        for i in range(-90, 211):
            phase = 'transfer' if i < 0 else 'settle' if i < 210 else 'dropLower'
            y = residual if i % 2 else -residual
            frames.append({**last, 'time': stop + i / 30, 'phase': phase, 'complete': False,
                           'ropeEnd': {**last['ropeEnd'], 'y': last['ropeEnd']['y'] + y},
                           'staticOffsetY': 0., 'sway': {'offset': abs(y), 'y': y, 'angleDeg': abs(y) * 5}})
        frames.append(last)
        return {'engine': 'PhysX', 'sampleRate': 30, 'frames': frames}

    return {**take(20, 0.9), 'controlled': take(23, 0.1)}


def test_compare_builds_both_layers_once_auto_advances_and_replays_from_each_stop(stage, monkeypatch):
    calls = []
    main_thread = threading.get_ident()

    def solve(_install, request):
        calls.append(request)
        assert threading.get_ident() != main_thread
        return comparison_trajectory(request['layout'])

    make_layer = stream.make_motion_layer

    def build(base, trajectory):
        assert base != stage and threading.get_ident() != main_thread
        return make_layer(base, trajectory)

    monkeypatch.setattr(stream, 'make_motion_layer', build)
    monkeypatch.setattr(stream, 'available', lambda _: True)
    monkeypatch.setattr(stream, 'solve', solve)

    async def run():
        session = stage.GetSessionLayer()
        previous = Sdf.Layer.CreateAnonymous('unrelated.usda')
        session.subLayerPaths.append(previous.identifier)
        original = stage.GetRootLayer().ExportToString()
        seen = []
        simulation = stream.Simulation(stage, seen.append)
        assert simulation.state()['capabilities']['antiSway']
        replay = {'action': 'replay', 'fromStop': True, 'antiSway': True}
        with pytest.raises(stream.Sim2RealError) as failure:
            simulation.command(replay)
        assert failure.value.status == 409
        queued = simulation.command({'action': 'compare', 'parameters': {'massKg': 19000}})
        assert queued['status'] == 'solving' and queued['comparison'] is None
        with pytest.raises(stream.Sim2RealError):
            simulation.command(replay)
        await simulation._job
        simulation.tick(0)
        off = simulation.state()
        assert len(calls) == 1 and calls[0]['compare'] and not calls[0]['antiSway']
        assert calls[0]['parameters']['massKg'] == 19000
        assert off['status'] == 'playing' and not off['antiSway'] and off['time'] == 0 and off['duration'] == 35
        assert off['comparison']['off']['settlePeakM'] == 0.9
        assert off['comparison']['on']['settlePeakM'] == 0.1
        off_id = session.subLayerPaths[0]
        simulation.tick(20)
        assert simulation.state()['sway']['y'] == pytest.approx(-0.9)
        simulation.command({'action': 'pause'})
        simulation.tick(99)
        assert simulation.state()['time'] == 20
        simulation.command({'action': 'play'})
        simulation.tick(15)
        on = simulation.state()
        assert on['status'] == 'playing' and on['antiSway'] and on['duration'] == 38
        assert on['peakSway'] == on['time'] == 0
        on_id = session.subLayerPaths[0]
        assert on_id != off_id and len(session.subLayerPaths) == 2
        simulation.tick(38)
        assert simulation.state()['status'] == 'complete'
        assert simulation.command(replay)['time'] == 21
        assert seen[-1] == 21 * 30
        simulation.tick(2)
        assert simulation.state()['sway']['y'] == pytest.approx(-0.1)
        assert simulation.command({**replay, 'antiSway': False})['time'] == 18
        assert list(session.subLayerPaths) == [off_id, previous.identifier]
        assert session.endTimeCode == 35 * 30
        simulation.tick(60)
        assert not simulation.state()['antiSway'] and simulation.state()['status'] == 'complete'
        simulation.command({'action': 'reset'})
        assert simulation.command({**replay, 'fromStop': False})['time'] == 0
        assert list(session.subLayerPaths) == [on_id, previous.identifier] and len(calls) == 1
        simulation.close()
        assert list(session.subLayerPaths) == [previous.identifier]
        assert not session.HasStartTimeCode() and not session.HasEndTimeCode()
        assert stage.GetRootLayer().ExportToString() == original

    asyncio.run(run())


def test_failed_comparison_preserves_active_take_and_single_runs_support_both_modes(stage, monkeypatch):
    requests = []

    def solve(_install, request):
        requests.append(request)
        return fixed_trajectory(request['layout'])

    monkeypatch.setattr(stream, 'available', lambda _: True)
    monkeypatch.setattr(stream, 'solve', solve)

    async def run():
        simulation = stream.Simulation(stage, lambda _: None)
        simulation.command({'action': 'run', 'antiSway': True, 'parameters': {'massKg': 21000}})
        await simulation._job
        simulation.tick(0)
        assert requests[-1]['antiSway'] and not requests[-1]['compare']
        assert simulation.state()['antiSway'] and simulation.state()['comparison'] is None
        simulation.tick(5)
        layer_id = stage.GetSessionLayer().subLayerPaths[0]
        simulation.command({'action': 'compare', 'parameters': {'massKg': 18000}})
        with pytest.raises(ValueError):
            await simulation._job
        simulation.tick(0)
        state = simulation.state()
        assert state['status'] == 'error' and state['antiSway'] and state['time'] == 5
        assert state['parameters']['massKg'] == 21000 and stage.GetSessionLayer().subLayerPaths[0] == layer_id
        simulation.command({'action': 'run', 'parameters': {}})
        await simulation._job
        simulation.tick(0)
        assert not requests[-1]['antiSway'] and not requests[-1]['compare'] and not simulation.state()['antiSway']
        simulation.close()

    asyncio.run(run())


def test_run_solves_off_thread_and_restores_only_its_session_opinions(stage, monkeypatch):
    session = stage.GetSessionLayer()
    other_layer = Sdf.Layer.CreateAnonymous('other_session_opinions.usda')
    session.subLayerPaths.append(other_layer.identifier)
    session.endTimeCode = 1300
    stage.SetEditTarget(session)
    root_before = stage.GetRootLayer().ExportToString()
    layout = get_layout(stage)
    gate = threading.Event()
    main_thread = threading.get_ident()

    def solve(_installation, request):
        assert threading.get_ident() != main_thread
        assert request['layout'] == layout
        assert request['parameters']['massKg'] == 18000
        assert gate.wait(2)
        return fixed_trajectory(request['layout'])

    monkeypatch.setattr(stream, 'available', lambda _: True)
    monkeypatch.setattr(stream, 'solve', solve)

    async def run():
        times = []
        simulation = stream.Simulation(stage, times.append)
        simulation.command({'action': 'play'})
        simulation.tick(2)
        queued = simulation.command({'action': 'run', 'parameters': {'massKg': 18000}})
        assert queued['status'] == 'solving' and queued['time'] == 2 and times[-1] == 60
        gate.set()
        await simulation._job
        simulation.tick(0)
        playback = simulation.state()
        assert playback['status'] == 'playing' and playback['time'] == 0
        assert playback['duration'] == 60 and playback['parameters']['massKg'] == 18000
        assert session.endTimeCode == 1800
        assert stage.GetEditTarget().GetLayer() == session
        assert len(session.subLayerPaths) == 2 and session.subLayerPaths[1] == other_layer.identifier
        simulation.tick(60)
        assert simulation.state()['status'] == 'complete' and times[-1] == 1800
        assert simulation.state()['velocity']['gantry'] == 0
        assert not stage.GetPrimAtPath(RIG).GetAttribute('xformOp:translate:sim2real')
        simulation.close()
        assert list(session.subLayerPaths) == [other_layer.identifier] and session.endTimeCode == 1300
        assert stage.GetRootLayer().ExportToString() == root_before

    asyncio.run(run())


def test_failed_solve_keeps_current_frame_and_validates_fixed_gantry_wind(stage, monkeypatch):
    def solve(*_):
        raise stream.Sim2RealError('测试 PhysX 失败', 502)

    monkeypatch.setattr(stream, 'available', lambda _: True)
    monkeypatch.setattr(stream, 'solve', solve)

    async def run():
        times = []
        simulation = stream.Simulation(stage, times.append)
        simulation.command({'action': 'play'})
        simulation.tick(1)
        with pytest.raises(ValueError, match='稳态偏移'):
            simulation.command({'action': 'run', 'parameters': {'windSpeedMps': 25, 'windDirectionDeg': 0}})
        assert simulation.state()['time'] == 1
        simulation.command({'action': 'run'})
        with pytest.raises(stream.Sim2RealError):
            await simulation._job
        simulation.tick(0)
        state = simulation.state()
        assert state['status'] == 'error' and state['message'] == '测试 PhysX 失败'
        assert state['time'] == 1 and times[-1] == 30
        assert not stage.GetSessionLayer().subLayerPaths
        assert simulation.command({'action': 'reset'})['status'] == 'ready'
        simulation.close()

    asyncio.run(run())


def test_reset_discards_pending_solve_without_queueing_another_worker(stage, monkeypatch):
    gate = threading.Event()

    def solve(_installation, request):
        assert gate.wait(2)
        return fixed_trajectory(request['layout'])

    monkeypatch.setattr(stream, 'available', lambda _: True)
    monkeypatch.setattr(stream, 'solve', solve)

    async def run():
        times = []
        simulation = stream.Simulation(stage, times.append)
        simulation.command({'action': 'run'})
        assert simulation.command({'action': 'reset'})['status'] == 'ready'
        try:
            with pytest.raises(stream.Sim2RealError) as error:
                simulation.command({'action': 'run'})
            assert error.value.status == 409
        finally:
            gate.set()
        await simulation._job
        simulation.tick(0)
        assert simulation.state()['status'] == 'ready' and times == [0, 0]
        assert not stage.GetSessionLayer().subLayerPaths
        simulation.close()

    asyncio.run(run())
