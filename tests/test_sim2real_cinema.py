"""Exercise the MJPEG handoff with an in-memory lens and separate capture/reader ticks."""

from pathlib import Path
import sys
import time

import pytest

pytest.importorskip('pxr.Usd')
pytest.importorskip('starlette')
from pxr import Gf, Usd, UsdGeom

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))
from sim2real_airs_stream import AirsStream, StreamCommandError
from sim2real_aiss_stream import AissStream
from sim2real_amls_stream import AmlsStream
from sim2real_cinema import CameraTour, DURATION, ORBIT_END, PATH, Shot, Sim2RealStreamView
from sim2real_cpgs_stream import CpgsStream
from sim2real_gmss_stream import GmssStream


TRUCK = dict(task='truck', camera='C8', feet=20)
STEER = dict(task='steer', camera='C18', sample='right', run=1)
HANDLE = dict(task='auto', area='internal', operation='pick', feet=20, tier=1,
              sample='normal', attempts=1, run=0, camera='C3')


@pytest.mark.parametrize('stream,selection', [
    (AirsStream, TRUCK), (GmssStream, STEER),
    (AissStream, dict(task='pickup', camera='C4', feet=20, sample='pick')),
    (AmlsStream, HANDLE),
    (CpgsStream, dict(lane=2, truck='Y100', slot='front', mode='auto', camera='overhead', run=0)),
])
def test_tour_only_accepts_playback_id(stream, selection):
    assert stream.validate(dict(selection, tour=1))['tour'] == 1
    for value in (True, None, -1, 0, 2**31, '1', {}, [1]):
        with pytest.raises(StreamCommandError):
            stream.validate(dict(selection, tour=value))
    with pytest.raises(StreamCommandError):
        stream.validate(dict(selection, tour=1, pose=[1, 2, 3]))
    with pytest.raises(StreamCommandError):
        GmssStream.validate(dict(STEER, view='overview', tour=1))
    for camera in ('overview', 'quad'):
        with pytest.raises(StreamCommandError):
            AmlsStream.validate(dict(HANDLE, camera=camera, tour=1))


class Feed:
    resolution = (1600, 900)
    frames = reads = 0
    recognition = jpeg_frame = None
    error = ''

    def __init__(self):
        self.stage = Usd.Stage.CreateInMemory()
        self.stage.SetEditTarget(self.stage.GetSessionLayer())
        UsdGeom.Xform.Define(self.stage, '/World/Sim2Real/RTG220')
        self._lens = UsdGeom.Camera.Define(self.stage, '/World/Sim2Real/Cameras/Test')
        self._pose = self._lens.MakeMatrixXform()

    def select(self, task, camera, feet, sample):
        self._pose.Set(Gf.Matrix4d(1).SetTranslate((0., 0., 12.)))
        self._lens.CreateFocalLengthAttr().Set(22.)
        self._reset_feed(camera)

    def _reset_feed(self, camera):
        self._camera = camera
        self.jpeg_frame = None

    def cinema_setup(self, path):
        return Shot(self, (24, 41, 18), (0, 0, 12), (5, 3, 12), (0, 0, 9), '测试')

    def capture(self, *, capture_time):
        self.frames += 1
        self.jpeg_frame = b'cinema'

    def tick(self):
        assert not self.stage.GetPrimAtPath(PATH)
        assert self._pose.Get().ExtractTranslation() == (0., 0., 12.)
        assert self._lens.GetFocalLengthAttr().Get() == 22.
        self.reads += 1
        if self.reads == 1:
            return  # Simulate sensor settling.
        self.frames += 1
        self.jpeg_frame = b'sensor'
        self.recognition = {'frame': self.frames}

    def stats(self):
        return {'capture_fps': 15}

    def close(self):
        assert not self.stage.GetPrimAtPath(PATH)


def test_tour_holds_medium_until_sensor_handoff(monkeypatch):
    monkeypatch.setattr(Sim2RealStreamView, 'tick', Feed.capture)
    feed = Feed()
    feed.select('truck', 'C8', 20, 'dry')
    tour = CameraTour(feed)
    phases = []
    for frame in range(100):
        if tour.tick(frame / 15.):
            break
        phase = tour.state()['phase']
        if not phases or phases[-1] != phase:
            phases.append(phase)
        if tour.layer and tour.seconds >= ORBIT_END:
            assert Gf.IsClose(feed._pose.Get().ExtractTranslation(), Gf.Vec3d(*tour.shot.medium), 1e-6)
            assert feed._lens.GetFocalLengthAttr().Get() == pytest.approx(tour.path.sample(ORBIT_END)[1])
    assert phases == ['wide', 'medium', 'handoff']
    assert DURATION <= tour.seconds < DURATION + .12
    assert feed.jpeg_frame == b'sensor'


def test_skip_holds_exterior_until_fresh_sensor_frame_and_replay_is_isolated(monkeypatch):
    monkeypatch.setattr(Sim2RealStreamView, 'tick', Feed.capture)
    stream = AirsStream(Feed)
    login = dict(role='sim2real', expires=time.time()+120)

    def send(**changes):
        return stream.command('session', login, dict(TRUCK, **changes))

    first = send(tour=1)['viewId']
    stream.tick()
    housing = stream._view.stage.GetPrimAtPath(PATH + '/Devices/C8')
    assert {part.GetName() for part in housing.GetChildren()} == {'Body', 'Mount', 'Arm'}
    assert housing.GetChild('Body').IsInstance() and housing.GetChild('Mount').IsInstance()
    assert send(tour=1)['tour']['phase'] == 'wide'
    assert stream._view.reads == 0
    assert send()['tour']['phase'] == 'handoff'
    stream.tick()
    assert stream.frame_for('session', first) == (1, b'cinema')
    assert send()['recognition'] is None
    stream.tick()
    assert send()['recognition'] == {'frame': 2}
    assert stream.frame_for('session', first) == (2, b'sensor')
    replay = send(tour=2)
    assert replay['viewId'] != first and replay['recognition'] is None
    assert stream.frame_for('session', first) == (None, None)
    assert send(camera='C9', tour=3)['viewId'] != replay['viewId']
    assert not stream._view.stage.GetPrimAtPath(PATH + '/Devices/C8')
    assert stream._view.stage.GetPrimAtPath(PATH + '/Devices/C9')
    stream.close()
