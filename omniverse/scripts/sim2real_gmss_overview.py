"""Oblique forward views mounted on the RTG220, in local metres."""

from sim2real_gmss import TRACK


UP = (0., 0., 1.)


def optics(camera):
    """Look down the selected runway with the leading bogie in the foreground."""
    # The side-zone targets stand *beside* the wheel frame, behind the
    # leading bogie. Look forward from further aft, under the crossbeam.
    if camera == 'C23':
        # The outer walkway is only visible below the electrical room overhang.
        return (-11.7, -13.5, 7.5), (-12.5, .5, .6), UP, 70.
    if camera in ('C8', 'C9', 'C22'):
        return (-7.6, -5., 17.), (-10.5, 2., 0.), UP, 71.

    # Positive X is the power room, positive Y the cable-chain end.
    # Stay inboard of the wheels, just over the leading edge of the beam.
    side = 1 if camera in ('C20', 'C21') else -1
    direction = -1 if camera in ('C19', 'C20') else 1
    eye = (side * 7.5, direction * 5.7, 23.)
    aim = (side * TRACK / 2, direction * 11., 0.)
    return eye, aim, UP, 68.
