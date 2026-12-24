"""Dedicated Sim2Real viewport lease for automated container handling."""

from sim2real_airs_stream import AirsStream, camera_tours
from sim2real_stream_gateway import StreamCommandError


# The view keeps the same exercise when only the last field changes.
FIELDS = ('task', 'area', 'operation', 'feet', 'tier', 'sample', 'attempts', 'run', 'camera')


def _open_view():
    from sim2real_amls_view import AmlsView
    return AmlsView()


class AmlsStream(AirsStream):
    def __init__(self, view_factory=None):
        super().__init__(view_factory or _open_view)

    @staticmethod
    @camera_tours
    def validate(data):
        if (isinstance(data, dict) and data.keys() == set(FIELDS)
                and data['task'] in ('plan', 'auto', 'landing')
                and data['area'] in ('yard', 'internal', 'external')
                and data['operation'] in ('pick', 'place')
                and type(data['feet']) is int and data['feet'] in (20, 40)
                and type(data['tier']) is int and 1 <= data['tier'] <= 4
                and data['sample'] in ('normal', 'jam', 'guide', 'lock', 'skew')
                and type(data['attempts']) is int and 1 <= data['attempts'] <= 3
                and type(data['run']) is int and 0 <= data['run'] < 2**31
                and data['camera'] in ('overview', 'C3', 'C4', 'C5', 'C6', 'C7', 'quad')):
            return data
        raise StreamCommandError('请选择有效的自动抓放箱任务、作业区域、箱位、工况、尝试次数和机位。')

    @staticmethod
    def _selection_for(payload):
        return tuple(payload[key] for key in FIELDS)
