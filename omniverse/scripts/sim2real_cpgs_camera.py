"""STS_08 overhead survey, in metres. Local +Y follows traffic, +X is to its right."""

# Transfer lanes 3 and 4 are through lanes, without a landing position.
LANE_X = {1: -10.29, 2: -6.79, 5: 6.79, 6: 10.29}
SLOT_Y = {'front': 3.066, 'rear': -3.066, '40': 0.}
MARK_Z = 1.32
MARK_X = .84
HALF_PITCH = {'front': 2.9265, 'rear': 2.9265, '40': 5.9925}
# The sign spans the cab width just behind the front edge of the roof.
CAB_Y = 8.55
CAB_Z = 2.09
CAB_HEIGHT = .43

EYE_Z = 26.
SPAN = 27.
FOCAL = 36. * (EYE_Z - MARK_Z) / SPAN


def footprint(slot, along=0., across=0., cosine=1., sine=0.):
    """Normalized image corners of the selected load position at deck height."""
    half = 6.096 if slot == '40' else 3.029
    outline = []
    for y, x in [(-half, -1.219), (half, -1.219), (half, 1.219), (-half, 1.219)]:
        outline.extend((.5 + (along + y * cosine + x * sine) / SPAN,
                        .5 + (across + x * cosine - y * sine) / (SPAN * 9 / 16)))
    return outline
