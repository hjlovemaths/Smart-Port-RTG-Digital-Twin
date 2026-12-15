"""Visual 20 ft tank container, longitudinal Y axis, access end at -Y."""

from math import cos, pi, sin, tau


BLUE = '1654A1'
EDGE = '2A70BE'
NAVY = '123868'
JACKET = 'F2F2E9'
PLATE = 'FAFAF0'
STEEL = '939FA8'
SILVER = 'C8D0D0'
IRON = '485665'
SEAL = '23313F'
AMBER = 'F3AA26'
RED = 'C74328'

AXIS = 1.285
RADIUS = 1.077
SADDLE = 2.26


def _vessel(m):
    # Join both spun end caps to the barrel with a single continuous skin.
    # Using one vertex at each pole avoids zero-area faces at the end centres.
    n = 64
    points, faces = [], []
    profile = [(2.36 + .408 * sin(i*pi/16), RADIUS * cos(i*pi/16)) for i in range(8)]
    for y, r in [(-y, r) for y, r in reversed(profile)] + profile:
        points.extend((r*cos(k*tau/n), y, AXIS+r*sin(k*tau/n)) for k in range(n))
    last = len(points) - n
    for base in range(0, last, n):
        for i in range(n):
            a, b = base+i, base+(i+1) % n
            faces.append((a, a+n, b+n, b))
    for base, sign in ((0, -1), (last, 1)):
        pole = len(points)
        points.append((0, sign*2.768, AXIS))
        for i in range(n):
            a, b = base+i, base+(i+1) % n
            faces.append((pole, a, b) if sign < 0 else (pole, b, a))
    m.mesh('TankShell', JACKET, points, faces)

    for sign in (-1, 1):
        for pos in (.398, 1.362, SADDLE):
            # Cladding straps and a rolled edge around the heavier end hoops.
            y = sign*pos
            half = .053 if pos == SADDLE else .019
            r = RADIUS + (.014 if pos == SADDLE else .006)
            m.rod('RetainingBands', STEEL if pos == SADDLE else SILVER,
                  (0, y-half, AXIS), (0, y+half, AXIS), r, n)
            m.ring('RetainingBands', IRON if pos == SADDLE else STEEL,
                   (0, y+sign*half, AXIS), (0, 1, 0), r, .004, n)
            for side in (-1, 1):
                m.box('BandClasps', STEEL, (side*r, y, AXIS), (.018, 2*half+.009, .086), .003)
                for z in (AXIS-.023, AXIS+.023):
                    m.rod('BandClasps', IRON, (side*r, y, z), (side*(r+.014), y, z), .007, 6)


def _cage(m):
    # All rail ends meet the pads of the eight shared corner castings.
    for side in (-1, 1):
        x = side*1.137
        y = side*(m.end-.089)
        for z in (.061, m.height-.061):
            m.box('Cage', BLUE, (x, 0, z), (.126, m.length-.356, .114), .005)
            m.box('Cage', BLUE, (0, y, z), (m.width-.324, .138, .114), .005)
            for station in (-2.60, -.25, 2.60):
                m.box('Reflectors', AMBER, (side*1.201, station, z), (.003, .151, .032))
            for end_x in (-.91, .91):
                m.box('Reflectors', AMBER, (end_x, side*(m.end-.018), z), (.13, .004, .032))
        for sy in (-1, 1):
            post_y = sy*(m.end-.089)
            m.box('Cage', BLUE, (x, post_y, AXIS+.0105), (.148, .147, m.height-.236), .006)
            m.box('PostFlanges', EDGE, (side*1.211, post_y, 1.2955), (.006, .046, 2.31), .002)
            for z in (.297, 2.294):
                m.box('Reflectors', AMBER, (side*1.21, post_y, z), (.009, .063, .107), .002)
            for z, dz in ((.104, 1), (m.height-.104, -1)):
                # Recess the upper braces behind the stencil boards.
                inset = side*1.107 if dz < 0 else x
                reach = .345 if dz < 0 else .49
                m.beam('FrameBraces', BLUE, (inset, sy*2.88, z+.65*dz), (inset, sy*2.18, z), .082)
                m.beam('FrameBraces', NAVY, (side*1.09, post_y, z+reach*dz),
                       (side*.63, post_y, z), .078)
            # The steel saddle bears against the end strap, not the thin skin.
            m.beam('Cradle', BLUE, (x, sy*SADDLE, .112), (side*.688, sy*SADDLE, .492), .124)
            m.beam('Cradle', NAVY, (x, sy*SADDLE, .115), (side*1.021, sy*SADDLE, .92), .088)
            m.box('Cradle', EDGE, (side*1.098, sy*SADDLE, .146), (.176, .19, .073), .004)
        m.box('Cradle', BLUE, (0, side*SADDLE, .114), (2.206, .132, .122), .005)
        m.box('Cradle', IRON, (0, side*SADDLE, .188), (.625, .111, .045), .006)


def _walkway(m):
    # The ladder, open grating and central inspection well share a level landing.
    for x in (-.935, -.485):
        m.box('Walkway', IRON, (x, 0, 2.436), (.036, 5.836, .064), .003)
    for i in range(55):
        m.box('Grating', SILVER, (-.71, (i-27)*.104, 2.471), (.474, .079, .018))
    for y in (-SADDLE, -.60, .60, SADDLE):
        m.box('Walkway', STEEL, (0, y, 2.41), (2.255, .06, .048))
        for side in (-1, 1):
            m.box('Walkway', NAVY, (side*1.115, y, 2.462), (.067, .081, .122))
    for x in (-.905, -.515):
        m.rod('AccessLadder', SILVER, (x, -2.995, .11), (x, -2.995, 2.488), .019, 12)
        for z in (.118, 2.475):
            m.box('AccessLadder', STEEL, (x, -2.982, z), (.067, .07, .071), .006)
    for i in range(9):
        z = .255 + i*.254
        m.rod('AccessLadder', SILVER, (-.905, -2.995, z), (-.515, -2.995, z), .015, 10)
    for z in (.861, 1.83):
        m.box('AccessLadder', BLUE, (-.81, -2.932, z), (.643, .04, .045))
        for x in (-.905, -.515):
            m.box('AccessLadder', STEEL, (x, -2.963, z), (.038, .062, .04))

    m.box('InspectionDeck', STEEL, (.154, 0, 2.414), (1.24, 1.223, .04), .012)
    for x in (-.46, .768):
        m.box('InspectionDeck', IRON, (x, 0, 2.483), (.024, 1.25, .124), .004)
    for y in (-.612, .612):
        m.box('InspectionDeck', IRON, (.154, y, 2.483), (1.25, .024, .124), .004)
    for z1, z2, r, color in ((2.306, 2.46, .247, STEEL), (2.46, 2.482, .286, IRON),
                              (2.482, 2.493, .251, SEAL), (2.493, 2.531, .273, SILVER)):
        m.rod('Manway', color, (0, 0, z1), (0, 0, z2), r, 32)
    m.ring('Manway', STEEL, (0, 0, 2.529), (0, 0, 1), .211, .008, 32)
    for i in range(8):
        x, y = .263*cos(i*pi/4), .263*sin(i*pi/4)
        m.rod('Manway', IRON, (x,y,2.466), (x,y,2.55), .016, 6)
    for x in (-.123, .123):
        m.box('Manway', BLUE, (x, 0, 2.546), (.026, .268, .025), .004)
    for y in (-.231, .207):
        m.rod('TopFittings', STEEL, (.522, y, 2.186), (.522, y, 2.52), .066, 18)
        m.rod('TopFittings', AMBER, (.522, y, 2.52), (.522, y, 2.553), .086, 18)


def _outlet(m):
    # A recessed outlet with a capped flange and a red handwheel.
    for x in (-.352, .352):
        m.box('ValveGuard', BLUE, (x, -2.904, .391), (.043, .082, .552), .005)
    m.box('ValveGuard', BLUE, (0, -2.904, .664), (.746, .082, .046), .005)
    m.box('ValveGuard', NAVY, (0, -2.815, .134), (.686, .274, .044))
    for start, stop, r, color in ((2.46, 2.81, .114, STEEL), (2.677, 2.708, .169, IRON),
                                  (2.796, 2.857, .148, STEEL), (2.857, 2.928, .105, IRON),
                                  (2.928, 2.948, .119, SEAL), (2.948, 2.979, .111, SILVER)):
        m.rod('Outlet', color, (0, -start, .422), (0, -stop, .422), r, 24)
    for i in range(8):
        x, z = .126*cos(i*pi/4), .422+.126*sin(i*pi/4)
        m.rod('Outlet', IRON, (x,-2.854,z), (x,-2.873,z), .012, 6)
    m.rod('Outlet', STEEL, (.088,-2.812,.422), (.231,-2.812,.422), .04)
    m.rod('Outlet', IRON, (.23,-2.812,.422), (.23,-2.972,.422), .018)
    m.ring('Handwheel', RED, (.23,-2.971,.422), (0,1,0), .086, .011, 24)
    for i in range(3):
        m.rod('Handwheel', RED, (.23,-2.971,.422),
              (.23+.086*cos(i*tau/3),-2.971,.422+.086*sin(i*tau/3)), .007, 8)


def _signboards(m):
    # Flat, mechanically supported surfaces for the shared number stencils.
    for side in (-1, 1):
        for y in (-2.622, -1.868):
            m.box('SignMounts', NAVY, (side*1.148, y, 2.394), (.024,.04,.222))
        m.box('NumberPlates', PLATE, (side*1.166,-2.245,2.289), (.012,.962,.228), .003)
    for x in (.156,.972):
        m.box('SignMounts', BLUE, (x,-2.864,2.237), (.035,.024,.563))
    m.box('NumberPlates', PLATE, (.565,-2.878,1.955), (.962,.012,.228), .003)
    for x in (-.375,.375):
        m.box('SignMounts', NAVY, (x,-2.705,2.5), (.047,.445,.048))
    m.box('NumberPlates', PLATE, (0,-2.53,2.529), (.962,.228,.012), .003)


def build(m):
    _vessel(m)
    _cage(m)
    _walkway(m)
    _outlet(m)
    _signboards(m)
