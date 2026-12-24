"""STS_08 overhead survey, in metres. Local +Y follows traffic, +X is to its right."""

# Transfer lanes 3 and 4 are through lanes, without a landing position.
LANE_X = {1: -10.29, 2: -6.79, 5: 6.79, 6: 10.29}
SLOT_Y = {'front': 3.066, 'rear': -3.066, '40': 0.}
DECK_Z = 1.296
MARK_Z = DECK_Z + 2.591 + .014
MARK_X = .84
HALF_PITCH = {'front': 2.9265, 'rear': 2.9265, '40': 5.9925}
# Keep the entire reflector on the roof, clear of the end rail.
MARK_Y = {slot: pitch - .20 for slot, pitch in HALF_PITCH.items()}
# The sign spans the cab width just behind the front edge of the roof.
CAB_Y = 8.55
CAB_Z = 2.09
CAB_HEIGHT = .43

EYE_Z = 26.
# The sensor still covers 27 m at the original chassis survey plane.
FOCAL = 36. * (EYE_Z - 1.32) / 27.
SPAN = 36. * (EYE_Z - MARK_Z) / FOCAL


def footprint(slot, along=0., across=0., cosine=1., sine=0.):
    """Normalized image corners of the selected load at the roof marker plane."""
    half = 6.096 if slot == '40' else 3.029
    outline = []
    for y, x in [(-half, -1.219), (half, -1.219), (half, 1.219), (-half, 1.219)]:
        outline.extend((.5 + (along + y * cosine + x * sine) / SPAN,
                        .5 + (across + x * cosine - y * sine) / (SPAN * 9 / 16)))
    return outline
