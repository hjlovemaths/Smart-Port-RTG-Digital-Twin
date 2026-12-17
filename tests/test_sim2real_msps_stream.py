"""Exercise MSPS feedback, power modes and per-session video without Kit."""

from pathlib import Path
import sys
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))

from sim2real_msps_motion import Exercise
from sim2real_msps_stream import MspsStream
from sim2real_stream_gateway import StreamCommandError


START = dict(task='gantry', target=15, signal='fixed', paused=False, run=0, camera='auto')


class CameraStub:
    """Isolate the controller from OpenUSD. The real camera has a scene test."""
    centers = {13: 6.5, 15: 0., 17: -6.5}

    def read(self, y):
        nearest = min(self.centers, key=lambda n: abs(y - self.centers[n]))
        return nearest, y - self.centers[nearest]


@pytest.mark.parametrize('signal', ['delay', 'lost'])
def test_degraded_gantry_hands_off_without_restarting_or_advancing_pause(signal):
    sim = Exercise(CameraStub())
    sim.configure('gantry', 15, 'fixed', False, 0)
    for _ in range(10):
        sim.advance()
    before = sim.pose.copy()
    sim.configure('gantry', 15, signal, True, 0)
    sim.advance()
    pose = sim.result
    assert pose['phase'] == 'paused' and pose['tick'] == 10 and sim.pose == before
    assert pose['signal'] == signal and pose['coarse']
    assert pose['gantry']['fused'] == pose['assist']['fused']
    assert all(v is None for v in pose['antennas'].values())
    assert len(pose['errors']) == 11
    sim.configure('gantry', 15, 'fixed', False, 0)
    sim.advance()
    assert not sim.result['coarse'] and sim.result['antennas']['RTK1']
    assert sim.tick == 11 and sim.pose['gantry'] > before['gantry']


def test_power_loss_keeps_only_bay_camera_and_stops_drive_until_restored():
    sim = Exercise(CameraStub())
    sim.configure('assist', 13, 'fixed', False, 1)
    sim.advance()
    before = sim.pose.copy()
    sim.configure('assist', 13, 'backup', False, 1)
    sim.advance()
    pose = sim.result
    assert pose['phase'] == 'backup' and sim.pose == before and not sim.aligned
    assert all(pose[key] is None for key in ('heading', 'offset', 'trolley', 'hoist'))
    for key in ('gantry', 'assist'):
        assert pose[key]['sources'] == {'bay': pose[key]['fused']}
        assert pose[key]['fused'] == pytest.approx(before['gantry'], abs=.012)
    sim.configure('assist', 13, 'fixed', False, 1)
    sim.advance()
    assert sim.pose['gantry'] > before['gantry'] and sim.result['heading'] is not None


@pytest.mark.parametrize('task,target,signal', [
    ('gantry', 13, 'fixed'), ('assist', 17, 'lost'), ('trolley', 2, 'fixed'), ('hoist', 13, 'fixed'),
])
def test_fine_approach_stops_inside_target_and_holds_despite_noise(task, target, signal):
    sim = Exercise(CameraStub())
    sim.configure(task, target, signal, False, 0)
    phases = set()
    for _ in range(200):
        sim.advance()
        phases.add(sim.result['phase'])
        if sim.aligned:
            break
    assert {'travel', 'fine', 'aligned'} <= phases
    assert abs(sim.pose[sim.axis] - sim.goal) <= sim.result[task]['limit']
    stopped = sim.pose.copy()
    for _ in range(105):
        sim.advance()
    assert sim.pose == stopped and len(sim.result['errors']) == 100
    sim.configure(task, target, signal, False, 1)
    assert not sim.aligned and sim.tick == 0 and len(sim.result['errors']) == 1


def test_invalid_combinations_and_client_supplied_measurements_are_rejected():
    for override in (dict(task='hoist', target=9, signal='lost'), dict(task='trolley', target=2, camera='antenna'),
                     dict(target=14), dict(run=True), dict(paused=1), dict(position={'phase': 'aligned'})):
        with pytest.raises(StreamCommandError) as caught:
            MspsStream.validate(dict(START, **override))
        assert caught.value.status == 400


class View:
    resolution = (1600, 900)
    frames = 0
    error = None
    closed = False

    def select(self, *selection):
        self.camera = selection[-1]

    def tick(self):
        self.frames += 1
        self.jpeg_frame = self.camera.encode()
        self.position = dict(frame=self.frames, camera=self.camera)

    def stats(self):
        return {'capture_fps': 20}

    def close(self):
        self.closed = True


def test_only_active_owner_can_read_frames_and_switch_retires_previous_video_and_pose():
    view = View()
    stream = MspsStream(lambda: view)
    session = dict(role='sim2real', expires=time.time() + 60)
    for invalid in (dict(session, role='product'), dict(session, expires=0)):
        with pytest.raises(StreamCommandError) as caught:
            stream.command('owner', invalid, START)
        assert caught.value.status == 401
    first = stream.command('owner', session, START)
    old = first['viewId']
    assert not first['streamReady'] and first['position'] is None
    stream.tick()
    assert stream.frame_for('owner', old) == (1, b'auto')
    assert stream.frame_for('another', old) == (None, None)
    with pytest.raises(StreamCommandError) as caught:
        stream.command('another', session, START)
    assert caught.value.status == 409
    switch = dict(START, camera='antenna')
    pending = stream.command('owner', session, switch)
    assert pending['viewId'] != old and not stream.matches('owner', old)
    assert not pending['streamReady'] and pending['position'] is None
    stream.tick()
    live = stream.command('owner', session, switch)
    assert live['position'] == dict(frame=live['frame'], camera='antenna')
    assert stream.frame_for('owner', pending['viewId']) == (2, b'antenna')
    session['expires'] = 0
    stream.tick()
    assert view.closed and not stream.matches('owner', pending['viewId'])
