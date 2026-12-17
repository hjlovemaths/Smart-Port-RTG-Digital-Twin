"""Simple condensed stencil lettering as mesh faces for pavement markings."""

from math import hypot


# Monoline strokes in a 4-by-7 lettering grid. Closed paths repeat their start.
GLYPHS = {
    "0": (((1, 0), (3, 0), (4, 1), (4, 6), (3, 7), (1, 7), (0, 6), (0, 1), (1, 0)),),
    "1": (((2, 0), (2, 7)), ((0.65, 5.7), (2, 7)), ((0.5, 0), (3.5, 0))),
    "2": (((0, 5.8), (0.9, 7), (3, 7), (4, 6), (4, 4.8), (0, 1.2), (0, 0), (4, 0)),),
    "3": (((0, 6.2), (1, 7), (3, 7), (4, 6), (4, 4.6), (3, 3.5), (1.5, 3.5)),
          ((3, 3.5), (4, 2.6), (4, 1), (3, 0), (1, 0), (0, 0.8))),
    "4": (((3, 0), (3, 7)), ((3, 7), (0, 2.3), (4, 2.3))),
    "5": (((4, 7), (0, 7), (0, 3.8), (3, 3.8), (4, 2.8), (4, 1), (3, 0), (1, 0), (0, 0.8)),),
    "6": (((4, 6.2), (3, 7), (1, 7), (0, 5.8), (0, 1), (1, 0), (3, 0),
           (4, 1), (4, 2.8), (3, 3.8), (0, 3.8)),),
    "7": (((0, 7), (4, 7), (4, 6.2), (1.4, 0)),),
    "8": (((1, 3.5), (0, 4.5), (0, 6), (1, 7), (3, 7), (4, 6), (4, 4.5), (3, 3.5),
           (4, 2.5), (4, 1), (3, 0), (1, 0), (0, 1), (0, 2.5), (1, 3.5), (3, 3.5)),),
    "9": (((4, 3.3), (1, 3.3), (0, 4.3), (0, 6), (1, 7), (3, 7), (4, 6),
           (4, 1), (3, 0), (1, 0), (0, 0.8)),),
    "A": (((0, 0), (0, 4.7), (2, 7), (4, 4.7), (4, 0)), ((0, 2.7), (4, 2.7))),
    "B": (((0, 0), (0, 7), (3, 7), (4, 6), (4, 4.5), (3, 3.5), (0, 3.5)),
          ((3, 3.5), (4, 2.5), (4, 1), (3, 0), (0, 0))),
    "C": (((4, 6), (3, 7), (1, 7), (0, 6), (0, 1), (1, 0), (3, 0), (4, 1)),),
    "D": (((0, 0), (0, 7), (2.5, 7), (4, 5.5), (4, 1.5), (2.5, 0), (0, 0)),),
    "E": (((4, 7), (0, 7), (0, 0), (4, 0)), ((0, 3.5), (3.2, 3.5))),
    "F": (((4, 7), (0, 7), (0, 0)), ((0, 3.5), (3.2, 3.5))),
    "G": (((4, 6), (3, 7), (1, 7), (0, 6), (0, 1), (1, 0), (3, 0), (4, 1), (4, 3.4), (2.1, 3.4)),),
    "H": (((0, 0), (0, 7)), ((4, 0), (4, 7)), ((0, 3.5), (4, 3.5))),
    "I": (((0.5, 7), (3.5, 7)), ((2, 7), (2, 0)), ((0.5, 0), (3.5, 0))),
    "J": (((4, 7), (4, 1), (3, 0), (1, 0), (0, 1), (0, 2.1)),),
    "K": (((0, 0), (0, 7)), ((4, 7), (0, 3.5), (4, 0))),
    "L": (((0, 7), (0, 0), (4, 0)),),
    "M": (((0, 0), (0, 7), (2, 3.4), (4, 7), (4, 0)),),
    "N": (((0, 0), (0, 7), (4, 0), (4, 7)),),
    "P": (((0, 0), (0, 7), (3, 7), (4, 6), (4, 4.5), (3, 3.5), (0, 3.5)),),
    "Q": (((1, 0), (3, 0), (4, 1), (4, 6), (3, 7), (1, 7), (0, 6), (0, 1), (1, 0)),
          ((2.5, 2), (4, 0))),
    "R": (((0, 0), (0, 7), (3, 7), (4, 6), (4, 4.5), (3, 3.5), (0, 3.5)), ((2.6, 3.5), (4, 0))),
    "S": (((4, 6.2), (3, 7), (1, 7), (0, 6), (0, 4.8), (4, 2.2), (4, 1), (3, 0), (1, 0), (0, 0.8)),),
    "T": (((0, 7), (4, 7)), ((2, 7), (2, 0))),
    "U": (((0, 7), (0, 1), (1, 0), (3, 0), (4, 1), (4, 7)),),
    "V": (((0, 7), (2, 0), (4, 7)),),
    "W": (((0, 7), (0, 0), (2, 3.6), (4, 0), (4, 7)),),
    "X": (((0, 7), (4, 0)), ((4, 7), (0, 0))),
    "Y": (((0, 7), (2, 3.5), (4, 7)), ((2, 3.5), (2, 0))),
}

STROKE = 0.76
GRID_HEIGHT = 7 + STROKE
GRID_WIDTH = 4 + STROKE
CHARACTER_ADVANCE = 5.75


def text_width(text: str, height: float) -> float:
    """Return the nominal stencil extent, including inter-character spacing."""
    return (GRID_WIDTH + CHARACTER_ADVANCE * (len(text) - 1)) * height / GRID_HEIGHT


def stroke_quads(path):
    normals = []
    for (x, y), (nx, ny) in zip(path, path[1:]):
        length = hypot(nx - x, ny - y)
        normals.append(((y - ny) / length, (nx - x) / length))
    closed = path[0] == path[-1]
    sides = []
    for index, (x, y) in enumerate(path):
        before = normals[index - 1] if index or closed else normals[0]
        after = normals[index] if index < len(normals) else (normals[0] if closed else normals[-1])
        factor = STROKE / (2 * max(0.9, 1 + before[0] * after[0] + before[1] * after[1]))
        ox, oy = (before[0] + after[0]) * factor, (before[1] + after[1]) * factor
        sides.append(((x + ox, y + oy), (x - ox, y - oy)))
    return [(left, right, next_right, next_left)
            for (left, right), (next_left, next_right) in zip(sides, sides[1:])]


def lettering(text: str, height: float):
    """Return planar, centered quads for the given alphanumeric stencil text."""
    scale = height / GRID_HEIGHT
    left = -(len(text) - 1) * CHARACTER_ADVANCE / 2 - 2
    for index, character in enumerate(text):
        origin = left + index * CHARACTER_ADVANCE
        for stroke in GLYPHS[character]:
            for quad in stroke_quads(stroke):
                yield [((x + origin) * scale, (y - 3.5) * scale) for x, y in quad]
