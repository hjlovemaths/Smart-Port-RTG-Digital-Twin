"""The MSPS video and its measurements share one authenticated Kit session."""

from sim2real_airs_stream import AirsStream
from sim2real_stream_gateway import StreamCommandError


FIELDS = ('task', 'target', 'signal', 'paused', 'run', 'camera')
TARGETS = {'gantry': (13, 15, 17), 'assist': (13, 15, 17), 'trolley': (2, 3, 4, 5), 'hoist': (9, 11, 13)}


def _open_view():
    from sim2real_msps_view import MspsView
    return MspsView()


class MspsStream(AirsStream):
    view_label = '多源融合定位视口'

    def __init__(self, view_factory=None):
        super().__init__(view_factory or _open_view)

    @staticmethod
    def validate(data):
        if (isinstance(data, dict) and data.keys() == set(FIELDS)
                and isinstance(data['task'], str) and type(data['target']) is int
                and data['target'] in TARGETS.get(data['task'], ())
                and data['signal'] in ('fixed', 'delay', 'lost', 'backup')
                and (data['task'] in ('gantry', 'assist') or data['signal'] == 'fixed')
                and type(data['paused']) is bool and type(data['run']) is int and 0 <= data['run'] < 2**31
                and (data['camera'] in ('auto', 'overview')
                     or data['camera'] == 'antenna' and data['task'] == 'gantry')):
            return data
        raise StreamCommandError('请选择有效的定位任务、目标、信号工况和视角。')

    @staticmethod
    def _selection_for(payload):
        return tuple(payload[key] for key in FIELDS)

    def _result_for(self, revision, jpeg):
        return self._view.position if jpeg else None

    def command(self, token, session, payload):
        state = super().command(token, session, payload)
        state['position'] = state.pop('recognition')
        return state
