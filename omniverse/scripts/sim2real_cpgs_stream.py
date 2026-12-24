"""A dedicated Sim2Real lease for the STS chassis guidance cameras."""

from sim2real_airs_stream import AirsStream, camera_tours
from sim2real_stream_gateway import StreamCommandError


WORK_LANES = (1, 2, 5, 6)  # The middle two lanes are reserved for through traffic.
MODES = ('auto', 'idle', 'standby', 'guiding', 'aligned', 'complete', 'fault')


def _open_view():
    from sim2real_cpgs_view import CpgsView
    return CpgsView()


class CpgsStream(AirsStream):
    def __init__(self, view_factory=None):
        super().__init__(view_factory or _open_view)

    @staticmethod
    @camera_tours
    def validate(data):
        if (isinstance(data, dict) and data.keys() - {'camera'} == {'lane', 'truck', 'slot', 'mode', 'run'}
                and data.get('camera', 'overhead') in ('overhead', 'driver')
                and type(data['lane']) is int and data['lane'] in WORK_LANES
                and data['truck'] in ('Y100', 'XK100') and data['slot'] in ('front', 'rear', '40')
                and data['mode'] in MODES and type(data['run']) is int and 0 <= data['run'] <= 2**31 - 1):
            return data
        raise StreamCommandError('请选择有效的岸桥作业车道、集卡、箱位和引导工况。')

    @staticmethod
    def _selection_for(payload):
        # Changing the run counter restarts an otherwise identical exercise.
        job = payload['lane'], payload['truck'], payload['slot'], payload['mode'], payload['run']
        return job + ('driver',) if payload.get('camera') == 'driver' else job

    def _video_revision(self):
        return self._view.video_frames

    def _video_size(self):
        return self._view.video_size

    def _result_for(self, revision, jpeg):
        # The overhead frame counter is independent of the display camera.
        # CpgsView clears results on job changes and expires stale readings.
        return self._view.recognition
