"""Fixed AIRS pinhole calibration shared by the renderer and the pixel reader."""

from math import radians, tan

import numpy as np


LANE = -8.758731
DECK = 1.229
# C22 sees the upper stencil at roof height, behind the cab along +Y travel.
# Use the same fixed optical centre and orientation for both C22 tasks.
ROOF_Z = DECK + 2.590
# AIRS print coordinates in metres, measured from the door end and floor.
SIDE_FROM_DOOR = 1.30
SIDE_INK_X = 1.230
SIDE_PRINT_SIZE = .16
SIDE_HEIGHT = 2.22
RACK_HEIGHT = .226
NUMBER_OFFSET = -2.5  # character pitches left of the number + ISO plate centre
# Retain the horizontal character spacing while fitting the 116 mm header.
ROOF_PRINT_SIZE = .125
ROOF_PRINT_HEIGHT = .096
ROOF_ZONE = 3.15


def roof_mount(sample, stretch=1.):
    """Centre and depth of the C22 print strip, measured from the door end."""
    # The ordinary door header spans 30–146 mm and stretches with a 45 ft body.
    return {'flat_rack': (.089, .156), 'tank': (.499, .164),
            'open_top': (.127, .164)}.get(sample, (.088 * stretch, .116 * stretch))


# Spreader plan view, with the truck driving towards image right. Each
# corner has its own calibration relative to its telescoping end beam.
DOOR_ENDS = {'C4': 'left', 'C5': 'right', 'C6': 'right', 'C7': 'left'}
DOOR_SIDES = {'C4': 1, 'C5': 1, 'C6': -1, 'C7': -1}
# Product labels look from the electrical room towards the power room.
# The existing image readers index their calibrated crops from the other end.
# Keep crop geometry and image analysis together, translating only at selection.
PRODUCT_TO_CROP = {
    'C1': 'C2', 'C2': 'C1',
    'C4': 'C6', 'C5': 'C7', 'C6': 'C4', 'C7': 'C5',
    'C14': 'C17', 'C15': 'C16', 'C16': 'C15', 'C17': 'C14',
}
CROP_TO_PRODUCT = {crop: product for product, crop in PRODUCT_TO_CROP.items()}
# Adapt HIT mounting locations to the Waisi rig (metres, +Y along the truck).
# C8/C9 use the roof-reading crop of the high leg cameras. C22 looks down
# from the inner edge of the platform, clear of the electrical room.
CAMERAS = {
    'C8':  ((-6.39, 4.595, 19.102), 29.),
    'C9':  ((-10.6, -4.595, 19.102), 25.),
    'C22': ((-10.75, 0., 9.97), 49.),
    'C11': ((-11.625, 2.30, 3.895), 105.7),
    'C12': ((-11.641, -2.30, 3.960), 92.),
    'C13': ((-11.931, -5.76, 4.393), 86.),
}


def optics(camera, half_length=0.):
    if camera in DOOR_ENDS:
        end = -1 if DOOR_ENDS[camera] == 'left' else 1
        side = DOOR_SIDES[camera]
        position = (LANE + side * .89, end * (half_length + .48), ROOF_Z + 2.04)
        aim = (LANE + side * .18, end * (half_length - .05), ROOF_Z)
        # Rectilinear 16:9 crop preserves the 62 degree vertical field.
        up, fov = (-1., 0., 0.), 94.
    else:
        position, fov = CAMERAS[camera]
        if camera in ('C8', 'C9', 'C22'):
            aim, up = (LANE, 4.695, 2.0145), (0., 1., 0.)
        else:
            aim, up = (LANE - 1.23, position[1], DECK + 1.48), (0., 0., 1.)
    back = np.subtract(position, aim)
    back /= np.linalg.norm(back)
    right = np.cross(up, back)
    right /= np.linalg.norm(right)
    # USD uses row vectors. Camera forward is local -Z.
    view = np.eye(4)
    view[:3, :3] = np.stack((right, np.cross(back, right), back)).T
    view[3, :3] = -np.array(position) @ view[:3, :3]
    return view, 18 / tan(radians(fov / 2))


def projection(camera):
    """Map a local 3D point to homogeneous (u, v, w) in relative image units."""
    view, focal = optics(camera)
    return np.array([[focal / 36, 0, -.5], [0, -focal / 20.25, -.5], [0, 0, -1]]) @ view.T[:3]
