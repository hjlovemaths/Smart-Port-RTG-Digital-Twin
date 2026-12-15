"""Folding-end flat racks, shown with both end frames locked upright."""

from random import Random


TEAL = '117875'
EDGE = '198983'
WEB = '0D5B5B'
SHADE = '0A4143'
METAL = '899C9C'
PIN = 'BBC2B9'
AMBER = 'F3B635'
PLANKS = ('A87547', 'AB7746', 'BA8859', 'AA7B4E', 'AC8156', '99683F', 'BB925F')


def _chassis(m):
    span = m.end - .178
    # The two tunnels in the short rack interrupt the webs of both main rails.
    # No transverse floor beam may cross a tunnel.
    pockets = (-1.025, 1.025) if m.length < 7 else ()
    limits = [-span]
    for y in pockets:
        limits.extend((y - .2, y + .2))
        for z in (.129, .323):
            m.box('ForkPockets', WEB, (0, y, z), (2.399, .40, .024))
        for edge in (-.188, .188):
            m.box('ForkPockets', WEB, (0, y + edge, .226), (2.399, .024, .17))
    limits.append(span)

    for sign in (-1, 1):
        x = sign * 1.115
        for z in (.046, .408):
            m.box('Chassis', TEAL, (x, 0, z), (.186, span*2, .036), .005)
        for y in pockets:
            for z in (.0905, .3625):
                m.box('Chassis', WEB, (x, y, z), (.108, .40, .053))
            for z in (.129, .323):
                m.box('ForkPockets', AMBER, (sign*1.201, y, z), (.006, .401, .024))
            for edge in (-.188, .188):
                m.box('ForkPockets', AMBER, (sign*1.201, y+edge, .226), (.006, .024, .17))

        for a, b in zip(limits[::2], limits[1::2]):
            m.box('Chassis', WEB, (sign*1.142, (a+b)/2, .227), (.034, b-a, .326))
        # Flush number panel close to the door end, clear of lashing hardware.
        m.box('IdPlates', TEAL, (sign*1.179, -m.end+.977, .226), (.042, 1.132, .184), .006)
        for offset in (.428, 1.526):
            for z in (.155, .297):
                m.rod('IdPlates', PIN, (sign*1.198, -m.end+offset, z),
                      (sign*1.204, -m.end+offset, z), .006, 8)
        for y in (-span+.21, -span+1.38, span-.24):
            m.box('Chassis', TEAL, (sign*1.178, y, .227), (.04, .019, .326))

    count = round(2*span / .444)
    for i in range(1, count):
        y = (2*i/count - 1)*span
        if any(abs(y-p) < .253 for p in pockets):
            continue
        m.box('FloorBeams', WEB, (0, y, .265), (2.25, .074, .178))
        if y < -span+1.47 or y > span-.32:
            continue
        for sign in (-1, 1):
            m.box('Chassis', TEAL, (sign*1.178, y, .227), (.04, .017, .326))
            if i % 2 == 0 or pockets:
                dy = y-.136
                m.box('LashingEyes', SHADE, (sign*1.169, dy, .237), (.023, .126, .125), .006)
                m.ring('LashingEyes', METAL, (sign*1.186, dy, .225), (1, 0, 0), .046, .009, 16)
                m.box('LashingEyes', EDGE, (sign*1.19, dy, .27), (.036, .06, .032), .005)


def _deck(m):
    rng = Random(340 + int(m.length))
    span = m.end - .224
    for x in (-.3585, .3585):
        m.box('DeckStrips', WEB, (x, 0, .39), (.053, 2*span, .072), .002)
    for lo, hi in ((-1.02, -.386), (-.331, .331), (.386, 1.02)):
        pitch = (hi-lo)/4
        for i in range(4):
            x = lo + pitch*(i+.5)
            runs = 2 if m.length < 7 else 4
            ends = [-span] + [span*(2*k/runs-1) + rng.uniform(-.56,.56)
                              for k in range(1, runs)] + [span]
            for a, b in zip(ends, ends[1:]):
                m.box('Timber', rng.choice(PLANKS), (x, (a+b)/2, .3895),
                      (pitch-.0025, b-a-.003, .073), .0018)
                for y in (a+.057, b-.057):
                    m.rod('DeckFasteners', '5F5747', (x, y, .425), (x, y, .4275), .009, 8)


def _pressed_panel(m, sign):
    """Fold the lower end sheet. Its ribs remain visible from inside the rack."""
    profile = []
    for i in range(10):
        profile.extend([(-1.045 + i*.209 + dx, sign*(m.end-depth))
                        for dx, depth in ((0,.115), (.034,.115), (.061,.053),
                                          (.148,.053), (.175,.115))])
    profile.append((1.045, sign*(m.end-.115)))
    outline = profile + [(x, y-sign*.009) for x,y in reversed(profile)]
    if sign > 0:
        outline.reverse()
    points = [(x,y,z) for z in (.54, 1.284) for x,y in outline]
    n = len(outline)
    faces = [(i, (i+1)%n, n+(i+1)%n, n+i) for i in range(n)]
    # The sill and waist beam cover the horizontal cuts of the folded sheet.
    m.mesh('EndSheets', TEAL, points, faces)


def _gate(m, sign):
    def y(depth):
        return sign * (m.end - depth)

    _pressed_panel(m, sign)
    m.box('Sills', WEB, (0, y(.105), .224), (2.114, .210, .396), .009)
    m.box('Sills', TEAL, (0, y(.113), .484), (2.114, .222, .124), .006)
    # The upper rail has uninterrupted lettering areas on the outer face and crown.
    m.box('Headers', TEAL, (0, y(.089), 2.487), (2.114, .17, .186), .007)
    m.box('EndFrames', EDGE, (0, y(.102), 1.323), (2.114, .144, .092), .005)
    m.box('EndFrames', TEAL, (0, y(.089), 1.881), (.093, .137, 1.026), .005)
    m.box('EndFrames', EDGE, (0, y(.035), .91), (.080, .042, .73), .004)
    for side in (-1, 1):
        x = side*1.138
        m.box('EndFrames', TEAL, (x, y(.107), 1.548), (.161, .14, 1.85), .007)
        m.box('EndFrames', WEB, (side*1.019, y(.102), 1.472), (.073, .151, 1.849), .004)
        m.beam('Braces', TEAL, (side*.043, y(.098), 1.373),
               (side*1.013, y(.098), 2.386), .094, .109)
        for px, z in ((side*.113, 1.41), (side*.949, 2.35)):
            m.box('Gussets', WEB, (px, y(.042), z), (.137, .026, .11), .005)
            m.rod('Gussets', METAL, (px, y(.034), z), (px, y(.022), z), .013, 8)

        # Reinforced socket and through-pin at the fold line.
        m.box('Hinges', WEB, (x, y(.164), .373), (.156, .31, .51), .008)
        m.box('Hinges', EDGE, (x, y(.256), .241), (.154, .154, .422), .005)
        m.box('Hinges', TEAL, (x, y(.117), .64), (.142, .171, .254), .006)
        m.rod('Hinges', SHADE, (side*1.014, y(.154), .539),
              (side*1.209, y(.154), .539), .095, 20)
        m.rod('Hinges', METAL, (side*1.205, y(.154), .539),
              (side*1.215, y(.154), .539), .068, 20)
        m.rod('Hinges', PIN, (side*1.214, y(.154), .539),
              (side*1.219, y(.154), .539), .039, 8)
        m.box('Latches', SHADE, (x, y(.034), .78), (.106, .018, .262), .004)
        m.rod('Latches', METAL, (x, y(.035), .709), (x, y(.001), .709), .031, 12)
        m.rod('Latches', AMBER, (x, y(.014), .709), (x-side*.045, y(.014), .854), .012, 10)
        for z in (1.045, 2.18):
            m.box('Reflectors', AMBER, (x, y(.035), z), (.083, .01, .117), .002)
        # Visible from the long side above the hinge.
        m.box('Reflectors', AMBER, (side*1.217, y(.093), 1.05), (.004, .09, .126))


def build(m):
    _chassis(m)
    _deck(m)
    for sign in (-1, 1):
        _gate(m, sign)
