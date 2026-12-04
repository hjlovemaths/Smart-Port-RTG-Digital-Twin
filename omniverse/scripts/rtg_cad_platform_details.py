"""Surface details for the two maintenance landings on the native CAD trolley."""

from math import sqrt

from rtg05_cad_finishes import BLACK, BRUSHED, MACHINE, PANEL, STEEL


# Top of the two 10 mm CAD deck plates, in the assembly's Y-up millimetres.
DECK_Y = 20874.0


def tread_plate(deck, xmin, xmax, zmin, zmax):
    """Form a replacement wearing surface over an existing solid landing."""
    width, depth = xmax - xmin, zmax - zmin
    xc, zc = (xmin + xmax) / 2, (zmin + zmax) / 2
    deck.box("PlateBacking", MACHINE, (xc, DECK_Y + 1, zc), (width, 4, depth))
    deck.box("TreadPlates", STEEL, (xc, DECK_Y + 4.2, zc), (width - 8, 3, depth - 8))

    # Rolled, alternating lozenges. Their bevels catch the light on a close view.
    dx, dz = 77, 59
    columns, rows = int((width - 40) / dx), int((depth - 38) / dz)
    base, ridge = DECK_Y + 5.5, DECK_Y + 8.2
    points, faces = [], []
    for row in range(rows):
        z = zc + (row - (rows - 1) / 2) * dz
        for col in range(columns):
            x = xc + (col - (columns - 1) / 2) * dx
            direction = -1 if (row + col) % 2 else 1
            start = len(points)
            for u, v, h in ((-25, 0, base), (0, 6, base), (25, 0, base), (0, -6, base),
                            (-12, 0, ridge), (12, 0, ridge)):
                points.append((x + (u - direction * v) / sqrt(2), h,
                               z + (direction * u + v) / sqrt(2)))
            for face in ((0, 1, 4), (1, 5, 4), (1, 2, 5), (2, 3, 5),
                         (3, 4, 5), (3, 0, 4), (3, 2, 1, 0)):
                faces.append(tuple(start + i for i in face))
    deck.mesh("RaisedLozenges", STEEL, points, faces)


def access_hatch(deck):
    # Sited clear of the ladder cutout and the upper rope frame.
    xc, zc = 12125, 3502
    deck.box("HatchGasket", BLACK, (xc, DECK_Y + 2, zc), (646, 6, 868))
    left, right, near, far = xc - 316, xc + 316, zc - 425, zc + 425
    pull_z = near + 94
    lid, pocket_floor = DECK_Y + 16, DECK_Y + 5.5
    def ring(x0, x1, z0, z1, height):
        return [(x0, height, z0), (x0, height, z1), (x1, height, z1), (x1, height, z0)]
    outer = ring(left, right, near, far, lid)
    mouth = ring(xc - 92, xc + 92, pull_z - 33, pull_z + 33, lid)
    pocket = [(x, pocket_floor, z) for x, _, z in mouth]
    base = [(x, DECK_Y + 5, z) for x, _, z in outer]
    faces = []
    for i in range(4):
        j = (i + 1) % 4
        faces.extend(((i, j, 4+j, 4+i), (4+i, 4+j, 8+j, 8+i),
                      (j, i, 12+i, 12+j)))
    deck.mesh("InspectionCover", PANEL, outer + mouth + pocket + base, faces)
    deck.mesh("RecessedPullCup", MACHINE, pocket, [(0, 1, 2, 3)])
    deck.rod("RecessedPullBar", BRUSHED, (xc - 93, lid - 4.5, pull_z),
             (xc + 93, lid - 4.5, pull_z), 4.5)
    for x in (left + 82, right - 82):
        deck.box("HingeLeaves", STEEL, (x, lid + 1.3, far - 18), (91, 3, 40))
        deck.box("HingeLeaves", STEEL, (x, DECK_Y + 2.2, far + 21), (91, 5, 38))
        deck.box("HingeAnchors", STEEL, (x, DECK_Y + 9.5, far + 7), (26, 12, 10))
        deck.rod("HingePins", MACHINE, (x - 49, lid + 1.5, far + 2),
                 (x + 49, lid + 1.5, far + 2), 4)
        for lo, hi in ((-43, -18), (-15, 15), (18, 43)):
            deck.rod("HingeBarrels", BRUSHED, (x + lo, lid + 1.5, far + 2),
                     (x + hi, lid + 1.5, far + 2), 7.5)
        for px in (x - 29, x + 29):
            deck.rod("HingeFixings", MACHINE, (px, lid + 2.5, far - 21),
                     (px, lid + 5.5, far - 21), 4.2, sides=6)
    for x in (left + 27, right - 27):
        for z in (near + 27, zc):
            deck.rod("CoverFasteners", BRUSHED, (x, lid - .5, z), (x, lid + 3, z), 8, sides=6)


def cable_tray(deck):
    # The as-drawn RTG05 has parallel black cable runs. Keep the CAD version
    # outside the clear walking width and terminate both runs in deck-entry boxes.
    x0, x1, zc = 7078, 10685, 4578
    mid = (x0 + x1) / 2
    deck.box("CableTrayBed", STEEL, (mid, DECK_Y + 3, zc), (x1 - x0, 8, 76))
    for side in (-1, 1):
        deck.box("CableTrayLips", STEEL, (mid, DECK_Y + 15, zc + side * 36),
                 (x1 - x0, 24, 4))
    for offset in (-21, 0, 21):
        deck.rod("ServiceCables", BLACK, (x0, DECK_Y + 16, zc + offset),
                 (x1, DECK_Y + 16, zc + offset), 9, sides=10)
    for x in range(x0 + 260, x1 - 180, 520):
        deck.box("CableRetainers", BRUSHED, (x, DECK_Y + 26, zc), (18, 3.5, 71))
    for x in (x0, x1):
        deck.box("CableEntryBoxes", MACHINE, (x, DECK_Y + 29, zc), (102, 60, 94))
        deck.box("CableEntryCovers", STEEL, (x, DECK_Y + 60, zc), (108, 5, 101))


def add_platform_details(trolley):
    """Add CAD-frame accessories on the carried trolley, in assembly coordinates."""
    deck = trolley.group("TrolleyPlatform", "小车架检修平台", (9750, DECK_Y, 3600))
    # Each group of rectangles lies on native CAD faces. Preserve the 0.8 m
    # ladder opening near (11265, 4340) and the open central hoist.
    for i in range(2):
        for j in range(2):
            x, z = 7005 + i * 739, 2780 + j * 659
            tread_plate(deck, x, x + 728, z, z + 648)
    for i in range(5):
        x = 7005 + i * 736
        tread_plate(deck, x, x + 725, 4135, 4515)
    for i in range(4):
        x = 7020 + i * 673
        tread_plate(deck, x, x + 662, -1210, -560)
    access_hatch(deck)
    cable_tray(deck)
