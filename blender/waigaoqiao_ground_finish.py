"""Common concrete finish for parking, container yards, and pedestrian paving."""

CONCRETE = "9CA09F"
CONCRETE_ROUGHNESS = 0.84
PAVING_JOINT = "909493"


def linear_rgb(hex_color):
    srgb = (int(hex_color[i:i + 2], 16) / 255 for i in (0, 2, 4))
    return tuple(v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in srgb)
