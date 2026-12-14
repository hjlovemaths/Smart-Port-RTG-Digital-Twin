from types import SimpleNamespace
from pathlib import Path
import json
import sys

import pytest
from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))
import sim2real_stream_gateway as stream


class View:
    def __init__(self):
        self.stage = object()
        self.jpeg_frame = None
        self.error = ''
        self.frames = 0
        self.closed = False
        self.camera = 'overview'

    def set_time_code(self, frame):
        self.frame = frame

    def tick(self):
        self.frames += 1
        self.jpeg_frame = b'first native image'

    def set_camera(self, camera):
        self.camera = camera

    def stats(self):
        return {'resolution': (960, 600), 'target_fps': 12}

    def close(self):
        self.closed = True


class Simulation:
    def __init__(self, stage, set_time_code):
        self.status = 'ready'
        self.set_time_code = set_time_code
        self.closed = False

    def tick(self, dt):
        self.set_time_code(dt)

    def state(self):
        return {'status': self.status, 'message': ''}

    def command(self, payload):
        self.status = 'solving' if payload['action'] == 'run' else 'ready'

    def close(self):
        self.closed = True


def test_native_stream_has_single_controller_and_releases_resources_after_idle(monkeypatch):
    elapsed = SimpleNamespace(now=100.)
    monkeypatch.setattr(stream, 'time', SimpleNamespace(monotonic=lambda: elapsed.now, time=lambda: elapsed.now))
    operator = {'role': 'sim2real', 'expires': 200.}
    observer = {'role': 'admin', 'expires': 400.}
    gateway = stream.Sim2RealStream(View, Simulation)

    assert gateway.state_for('second')['status'] == 'closed'
    assert gateway.command('first', operator, {'action': 'open'})['controller']
    assert gateway.running()
    gateway.tick()
    assert gateway.state_for('second')['streamReady']
    revision, jpeg = gateway.frame_for('second')
    assert jpeg == b'first native image'
    gateway.tick()
    assert gateway.frame_for('second') == (revision, jpeg)
    assert not gateway.command('second', observer, {'action': 'open'})['controller']
    with pytest.raises(stream.StreamCommandError, match='另一个会话'):
        gateway.command('second', observer, {'action': 'run', 'parameters': {}})

    gateway.command('first', operator, {'action': 'camera', 'camera': 'sway'})
    assert gateway.state_for('second')['camera'] == 'sway'
    assert gateway.command('first', operator, {'action': 'run', 'parameters': {}})['status'] == 'solving'
    # A failed solve leaves the last native scene accessible to all authorized viewers.
    gateway._simulation.status = 'error'
    gateway.tick()
    assert gateway.running() and gateway.state_for('second')['streamReady']

    operator['expires'] = 0
    assert gateway.command('second', observer, {'action': 'open'})['controller']
    view, simulation = gateway._view, gateway._simulation
    elapsed.now += stream.VIEW_IDLE_SECONDS + 1
    gateway.tick()
    assert view.closed and simulation.closed
    assert not gateway.running()
    assert gateway.frame_for('second')[1] is None


@pytest.mark.asyncio
async def test_stream_commands_accept_only_fixed_gantry_parameters_and_bounded_body():
    def request(content):
        async def receive():
            return {'type': 'http.request', 'body': content, 'more_body': False}

        return Request({'type': 'http', 'method': 'POST', 'headers': []}, receive)

    command = {'action': 'run', 'parameters': {'massKg': 18000, 'ropeLengthM': 10, 'trolleySpeedMps': 1.5}}
    assert await stream.read_command(request(json.dumps(command).encode())) == command
    for data in (
        {'action': 'run', 'parameters': {'gantrySpeedMps': 2.3}},
        {'action': 'run', 'layout': {'fixedGantry': False}, 'parameters': {}},
        {'action': 'camera', 'camera': '/World/CustomCamera'},
    ):
        with pytest.raises(stream.StreamCommandError):
            await stream.read_command(request(json.dumps(data).encode()))
    with pytest.raises(stream.StreamCommandError) as failure:
        await stream.read_command(request(b' ' * 4097))
    assert failure.value.status == 413
