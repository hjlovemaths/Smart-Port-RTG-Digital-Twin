"""AIRS shot blocking in the RTG220 bay frame, before the vehicle starts moving."""

from rtg_product_catalog import DEVICES
from rtg_product_model import MOUNTS
from sim2real_airs_camera import CAMERAS, DECK, DOOR_ENDS, LANE, ROOF_Z
from sim2real_airs_scene import C22_DOOR_STOP_Y, displacement
from sim2real_cinema import Shot, beam_medium
from sim2real_cinema_rig import place_hoist


_LOCATIONS = {device['id']: device['location'] for device in DEVICES}
# Wide eye and medium eye, in the same frame as Product.
_FIXED = {
    'C8': ((-16, 38, 17), beam_medium('C8')),
    'C9': ((-1, -41, 17), beam_medium('C9')),
    'C22': ((-11, -41, 14), (-6, -6, 13)),
    'C11': ((-6, 42, 10), (-10.2, 6, 4.8)),
    'C12': ((-5, -42, 8), (-10.2, -6, 4.8)),
    'C13': ((-13, -42, 16), (-10, -10, 5)),
}


def shot(feed, lane, task, camera):
    if camera in DOOR_ENDS:
        half = lane.half_length
        height = ROOF_Z + 1.48
        place_hoist(lane.stage, (LANE, 0., height), half)
        x, y, _ = MOUNTS[camera].point
        side = -1 if x < 0 else 1
        end = -1 if y < 0 else 1
        wide = (-9.5 + side * 1.6, end * 42, 16)
        medium = (LANE + side * 2., end * (half + 4.3), 8.5)
        subject = (LANE + side * .18, end * (half - .05), ROOF_Z)
    else:
        wide, medium = _FIXED[camera]
        # Use the initial approach position of the printed target. The
        # final optical axis remains the calibrated one from optics().
        offset = displacement(2.)
        if task == 'truck':
            subject = (LANE, 4.695 + offset, 2.0145)
        elif camera == 'C22':
            subject = (LANE, C22_DOOR_STOP_Y + .088 + offset, ROOF_Z)
        else:
            height = .226 if lane.model[0] == 'flat_rack' else 2.22
            if lane.model[0] == 'flat_rack' and camera in ('C12', 'C13'):
                medium = (medium[0], medium[1] - 2.5, medium[2])
            subject = (LANE - 1.23, CAMERAS[camera][0][1] + offset, DECK + height)
    return Shot(feed=feed, wide=wide, target=(-3., 0., 10.4), medium=medium,
                subject=subject, mount=_LOCATIONS[camera], half=lane.half_length, fov=68.,
                frame_both=camera in ('C8', 'C9'))
