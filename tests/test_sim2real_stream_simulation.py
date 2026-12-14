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
                       'ropeLength': 10.5, 'sway': {'offset': 0, 'angleDeg': 0}})
    return {'engine': 'PhysX', 'frames': frames}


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
