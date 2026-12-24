"""GMSS accepts exercise selection only. Measurements belong to a private RTX view."""

from sim2real_airs_stream import AirsStream, camera_tours
from sim2real_stream_gateway import StreamCommandError


ENDS = ('C18', 'C19', 'C20', 'C21')
CASES = {
    'steer': dict.fromkeys(ENDS, ('right', 'left', 'center', 'outside', 'fault')),
    'collision': {
        **dict.fromkeys(ENDS, ('walk', 'box', 'sudden', 'clear')),
        **dict.fromkeys(('C8', 'C9', 'C22'), ('walk', 'strip', 'clear')),
        'C23': ('walk', 'clear'),
    },
    'rail': dict.fromkeys(('front', 'rear'), ('normal', 'near', 'far', 'skew', 'fault')),
}
FIELDS = ('task', 'camera', 'sample', 'run')


def _open_view():
    from sim2real_gmss_view import GmssView
    return GmssView()


class GmssStream(AirsStream):
    view_label = '大车行走安全视口'

    def __init__(self, view_factory=None):
        super().__init__(view_factory or _open_view)

    @staticmethod
    @camera_tours
    def validate(data):
        if (isinstance(data, dict) and data.keys() - {'view'} == set(FIELDS)
                and isinstance(data['task'], str) and isinstance(data['camera'], str)
                and data['sample'] in CASES.get(data['task'], {}).get(data['camera'], ())
                and (data.get('view', 'sensor') == 'sensor'
                     or data['view'] == 'overview' and data['task'] in ('steer', 'collision'))
                and type(data['run']) is int and 0 <= data['run'] < 2**31):
            return data
        raise StreamCommandError('请选择有效的大车行走功能、机位和仿真工况。')

    @staticmethod
    def _selection_for(payload):
        exercise = tuple(payload[key] for key in FIELDS)
        return exercise + ('overview',) if payload.get('view') == 'overview' else exercise

    def _result_for(self, revision, jpeg):
        if self._selection[-1] != 'overview':
            return super()._result_for(revision, jpeg)
        # The two cameras have independent frame numbers. The sensor owns
        # freshness checks and its pixel coordinates only fit its own image.
        result = self._view.recognition if jpeg else None
        return dict(result, boxes=[], lines=[]) if result else None
