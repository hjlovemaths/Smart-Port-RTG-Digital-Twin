"""Static, illustrative freight district beyond the footprint of the Waisi survey."""

from math import cos, sin, tau
from random import Random


GROUND = -.6
SLAB = -.49
ROOFS = ("7B97A7", "8297A0", "A6B2B2", "B5B9B3", "637E93", "789AAB", "8A979C", "9E928A")
WALLS = ("ADADA5", "B6BDB9", "A5AAA7", "B9B5A9")


def warehouse(batch, rng, x, y, width, depth, detailed):
    """Long portal-frame sheds with folded roofs and recessed loading docks."""
    top = SLAB + rng.uniform(9, 16)
    roof = rng.choice(ROOFS)
    batch.box(rng.choice(WALLS), (x, y), SLAB, width, depth, top-SLAB)
    ridge = top + depth*.044
    half = depth/2
    ends = [(x+dx, y+dy, z) for dx in (-width/2, width/2)
            for dy, z in ((-half, top), (0, ridge), (half, top))]
    batch.faces(roof, ends, [(0, 3, 4, 1), (1, 4, 5, 2), (0, 1, 2), (5, 4, 3)])
    batch.box("BAC3BF", (x, y), ridge-.09, width, .94, .26)
    # Long clerestory strips and roof fans break up the view from the port overview.
    for side in (-1, 1):
        for row in (-.31, 0, .31):
            batch.box("BCC7C6", (x+row*width, y+side*.27*depth), top+.018*depth, width*.23, 1.7, .47)
        if detailed:
            for i in range(-1, 2):
                batch.box("69797D", (x+width*.33*i, y+side*3.3), ridge-.39, 2.6, 2., .98)
    batch.box("546975", (x, y+half), top-3.4, width*.98, .32, 1.62)
    batch.box("8A979C", (x, y+half+1.7), SLAB+5.7, width*.91, 4.4, .33)
    if not detailed:
        return
    docks = int(width / 8)
    for i in range(docks):
        cx = x + (i-(docks-1)/2)*7.15
        batch.box("525F65", (cx, y+half), SLAB+.55, 3.35, .34, 4.2)
        if rng.random() < .25:
            batch.box(rng.choice(("BDBDB5", "995C4D", "4C7486", "ADB8B7")),
                      (cx, y+half+7.6), SLAB+1., 2.5, 12., 2.72)
            batch.box("40484B", (cx, y+half+7.6), SLAB, 2.1, 9., 1.)


def silos(batch, rng, x, y, width, depth):
    """Galvanized grain bins grouped around a taller bucket elevator."""
    height = rng.uniform(18, 27)
    count = min(7, int((width-44)/21))
    for i in range(count):
        for side in (-1, 1):
            cx, cy = x + (i-(count-1)/2)*21, y+side*11
            n = 16
            points = [(cx+r*cos(tau*j/n), cy+r*sin(tau*j/n), z)
                      for z, r in ((SLAB, 9.4), (height, 9.4), (height+3., 1.25)) for j in range(n)]
            for ring, color in enumerate(("B3BAB5", "849299")):
                a = n*ring
                sides = [(a+j, a+(j+1)%n, a+n+(j+1)%n, a+n+j) for j in range(n)]
                batch.faces(color, points, sides)
    for dy in (-11, 11):
        batch.box("77858A", (x, y+dy), height+2.9, (count-1)*21+3, 3.1, 1.3)
    batch.box("A8AEAA", (x, y), SLAB, 11, 7.5, height+14)
    batch.box("667B85", (x, y), height+11, 12, 9, 3.6)
    batch.box("81969B", (x, y), height+4.1, 4, 25, 1.7)
    if depth > 135:
        warehouse(batch, rng, x, y-depth*.31, width*.72, depth*.23, False)


def skyline(batch, rng):
    # Small groups of office and residential blocks beyond the low-rise logistics belt.
    for col in range(-15, 16):
        x = col*330 + rng.uniform(-25, 25)
        for row in range(12):
            if (abs(x) < 3100 and row < 7) or rng.random() < .47:
                continue
            y = -180 - row*390 - rng.uniform(0, 177)
            neighborhood(batch, x, y, rng)


def neighborhood(batch, x, y, rng):
    batch.box("858F8A", (x+101, y+36), GROUND, 280, 145, .052)
    batch.box("737F7C", (x+101, y-46), GROUND, 321, 14, .04)
    for j in (0, 1):
        height = rng.uniform(28, 91)
        for i in range(rng.randint(2, 4)):
            p = (x + 69*i, y + j*75)
            w, d, h = rng.uniform(23, 48), rng.uniform(18, 38), height*rng.uniform(.63, 1.16)
            batch.box(rng.choice(("475762", "546371", "425260", "5A6975")), p, GROUND, w, d, h)
            batch.box("4B5966", p, GROUND+h, w*.53, d*.66, 4.)
            for floor in range(5, int(h-1), 7):
                batch.box("394F5F", (p[0], p[1]+d/2), floor, .93*w, .33, 2.7)


def logistics_park(batch, planting):
    rng = Random(1134)
    border = Random(1800)
    # Leave the surveyed peninsula and the bridge approaches completely clear.
    columns = (-2760, -2380, -1930, -1580, -1280, -985, -686, -381, -72, 319, 691,
               992, 1350, 1770, 2090, 2490, 2850)
    rows = (-2650, -2190, -1800, -1510, -1200, -905, -622, -350, -90, 170)
    for i, (x0, x1) in enumerate(zip(columns, columns[1:])):
        for j, (y0, y1) in enumerate(zip(rows, rows[1:])):
            if y1 > -905 and x0 < 691 and x1 > -985:
                continue
            x, y = (x0+x1)/2, (y0+y1)/2
            w, d = x1-x0, y1-y0
            near = -1600 < x < 1490 and y > -1600
            # Drainage and access roads run along the lot boundaries.
            batch.box("626D70", (x, y0), GROUND, w, 13., .055)
            batch.box("606A6F", (x0, y), GROUND, 12., d, .078)
            if j == 3 or i in (2, 12):
                batch.box("536A64", (x, y0+15), GROUND, w-16, 12., .04)
            for t in range(28, int(d)-14, 8 if near else 16):
                if border.random() > .17:
                    planting.append((x0+border.uniform(12, 17), y0+t, GROUND, border.uniform(.68, 1.26)))
            if j == len(rows)-2 or (j == 4 and -985 <= x0 < 691):
                batch.box("626D70", (x, y1), GROUND, w, 12., .055)
            if x1 in (2850, -985) and y > -905:
                batch.box("606A6F", (x1, y), GROUND, 12., d, .078)
            if rng.random() < .1:
                for _ in range(125):
                    planting.append((border.uniform(x0+24, x1-18), border.uniform(y0+27, y1-17),
                                     GROUND, border.uniform(.55, 1.35)))
                continue
            lots = 2 if rng.random() < .67 else 1
            for k in range(lots):
                span = (d-51)/lots
                cy = y0+27+span*(k+.5)
                cx = x + rng.uniform(-5, 5)
                width, depth = w-58, span-9
                batch.box(rng.choice(("8C938F", "8E9390", "939591")), (cx, cy), GROUND, width, depth, SLAB-GROUND)
                # A driveway links each loading court to the block perimeter.
                exit_y = y0+5 if k == 0 and lots == 2 else y1-5
                entry_y = cy + (depth*.5-1)*(1 if exit_y > cy else -1)
                batch.box("797F7F", (cx+width*.34, (exit_y+entry_y)/2), GROUND,
                          13, abs(exit_y-entry_y), .096)
                if (i, j, k) in ((5, 4, 0), (11, 7, 0), (3, 6, 0), (9, 2, 0), (1, 8, 0)):
                    silos(batch, rng, cx, cy, width, depth)
                    continue
                count = 2 if width > 280 and rng.random() < .55 else 1
                for n in range(count):
                    sx = cx + (n - (count-1)/2) * width/count
                    warehouse(batch, rng, sx, cy - .07*depth, width/count*rng.uniform(.62, .89),
                              min(115, depth*rng.uniform(.44, .65)), near)
                if near and depth > 145:
                    for t in range(int(width//16)):
                        if rng.random() < .24:
                            continue
                        batch.box(rng.choice(("ADB8B7", "6690A3", "975A4F", "556D76")),
                                  (cx - width*.45 + t*15.2, cy+depth*.4), SLAB, 12, 2.5, 2.6)
    # An irregular strip of coastal shelter trees beyond the outermost access road.
    for x0, x1 in ((-2800, -977), (741, 2740)):
        for x in range(x0, x1, 4):
            for _ in range(border.randint(1, 4)):
                planting.append((x+border.uniform(-2, 2), border.uniform(180, 218),
                                 GROUND, border.uniform(.42, 1.44)))
    skyline(batch, rng)
