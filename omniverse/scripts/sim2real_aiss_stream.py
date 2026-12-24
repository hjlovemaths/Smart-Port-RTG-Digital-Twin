"""RTG and STS safety exercises. No supplied images, poses or external streams."""

from sim2real_airs_stream import AirsStream, camera_tours
from sim2real_stream_gateway import StreamCommandError


CORNERS = ('C4', 'C5', 'C6', 'C7')
PEOPLE = ('C18', 'C21', 'C19', 'C20', 'C23', 'C8', 'C9', 'C22') + CORNERS


def _valid(task, camera, feet, sample):
    sides = ('C15', 'C16') if feet == 20 else ('C14', 'C17')
    if task == 'people':
        return feet == 20 and camera in PEOPLE and sample in ('walk', 'empty')
    if task == 'clearance':
        return (camera in sides and sample in ('normal', 'close')
                or camera in CORNERS and sample in ('aligned', 'offset', 'tight'))
    if task == 'lift':
        return camera in sides and sample in ('normal', 'caught')
    if task == 'adjacent':
        return feet == 20 and camera in CORNERS and sample in ('clear', 'overlap')
    if task == 'locks':
        return camera in sides and sample in ('none', 'one', 'two', 'three', 'four')
    if task == 'twin':
        return feet in (40, 45) and camera in ('C8', 'C9', 'C22', 'C1', 'C2') and sample in ('single', 'double')
    if task == 'pickup':
        return camera in ('C3', *CORNERS) and sample in ('place', 'jam', 'incomplete', 'pick', 'outside')
    if task == 'yard-lcps':
        return feet == 20 and camera in ('C1', 'C2', *CORNERS) and sample in ('row', 'bay', 'clear')
    if task == 'ship-lcps':
        return feet == 20 and camera == 'STS-104' and sample in ('low', 'bay', 'clear')
    return False


def _open_view():
    from sim2real_aiss_view import AissView
    return AissView()


class AissStream(AirsStream):
    """Separate lease, view IDs and capture lifecycle from the OCR workstation."""

    def __init__(self, view_factory=None):
        super().__init__(view_factory or _open_view)

    @staticmethod
    @camera_tours
    def validate(data):
        if (isinstance(data, dict) and data.keys() == {'task', 'camera', 'feet', 'sample'}
                and type(data['feet']) is int and data['feet'] in (20, 40, 45) and _valid(**data)):
            return data
        raise StreamCommandError('请选择匹配的安全感知功能、仿真工况、尺寸和相机。')
