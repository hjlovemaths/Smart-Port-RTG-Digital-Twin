"""End-mounted refrigeration unit for the insulated 20 and 40 ft boxes."""
from math import cos, pi, sin, tau


def build(m):
    """Build in the +Y end bay, in metres. Depth is measured into the box."""
    white, pearl, edge = 'F0F0E6', 'DDDED6', 'B0B6B4'
    steel, alloy, ink = '88989E', 'C6CECD', '23323B'
    blue, teal = '17527A', '189AB2'
    copper, black = 'AB6E48', '121D24'

    def at(u, d, z):
        return (-u, m.end - d, z)

    def panel(group, color, u, z, width, height, front, back, bevel=0):
        m.box(group, color, at(u, (front+back)/2, z), (width, back-front, height), bevel)

    def pin(group, color, u, z, radius, front, back, n=12):
        m.rod(group, color, at(u, back, z), at(u, front, z), radius, n)

    # Deep shadow box and four enclosing rails. The raised perimeter sits just
    # inside the container's separate corner posts, header and sill.
    panel('Unit', pearl, 0, 1.292, 2.106, 2.328, .30, .419, .012)
    panel('Unit', ink, 0, 1.292, 2.020, 2.224, .278, .302)
    for s in (-1, 1):
        panel('Unit', white, s*1.011, 1.292, .084, 2.324, .012, .308, .008)
        panel('Unit', edge, s*.974, 1.292, .008, 2.254, .009, .028)
        for z in (.192, .69, 1.31, 1.95, 2.388):
            pin('Unit', steel, s*1.011, z, .014, .007, .016, 6)
    for z in (.176, 2.408):
        panel('Unit', white, 0, z, 1.942, .092, .014, .312, .008)
        for u in (-.874, -.474, .474, .874):
            pin('Unit', steel, u, z, .013, .008, .018, 6)
    panel('Unit', pearl, 0, .645, 1.944, .07, .031, .294, .006)
    panel('Unit', edge, 0, 1.899, 1.942, .044, .034, .295, .004)
    panel('Unit', pearl, .324, 1.277, .036, 1.202, .034, .291, .004)

    # Insulated upper access hatches with pressed panels, quarter-turn locks,
    # hinges and a split two-colour stripe.
    for s in (-1, 1):
        u = s*.48
        panel('Hatches', pearl, u, 2.14, .942, .421, .052, .29, .016)
        panel('Hatches', white, u, 2.144, .892, .376, .030, .069, .015)
        for offset, color, length in ((-.118, blue, .554), (.286, teal, .22)):
            panel('Hatches', color, u+offset, 2.264, length, .054, .027, .031)
        for dx in (-.349, .349):
            panel('Hatches', steel, u+dx, 1.957, .099, .034, .022, .052, .004)
            m.rod('Hatches', alloy, at(u+dx-.054, .023, 1.961),
                  at(u+dx+.054, .023, 1.961), .011, 8)
        pin('Hatches', steel, s*.114, 2.101, .048, .026, .035, 24)
        pin('Hatches', ink, s*.114, 2.101, .035, .023, .029, 20)
        panel('Hatches', alloy, s*.114, 2.101, .016, .052, .014, .028, .003)
        for dx in (-.195, 0, .195):
            panel('Hatches', pearl, u+dx, 2.105, .037, .17, .025, .036, .005)

    # Annular fan shroud. Its square outer flange leaves a real opening in
    # front of the rotor, so an oblique view sees the depth of the inlet.
    cu, cz = -.324, 1.278
    count = 48
    pts, quads = [], []
    for i in range(count):
        a = tau*i/count
        x, z = cos(a), sin(a)
        outer = .588 / max(abs(x), abs(z))
        for r, d in ((outer, .277), (outer, .078), (outer-.028, .052),
                     (.547, .052), (.508, .066), (.493, .094), (.493, .249)):
            pts.append(at(cu+r*x, d, cz+r*z))
        j, k = 7*i, 7*((i+1) % count)
        for band in range(6):
            quads.append((j+band, k+band, k+band+1, j+band+1))
    m.mesh('Shroud', white, pts, quads)
    pin('Rotor', black, cu, cz, .505, .248, .279, 48)
    pin('Rotor', steel, cu, cz, .125, .094, .248, 28)
    pin('Rotor', ink, cu, cz, .11, .084, .097, 28)
    pin('Rotor', alloy, cu, cz, .041, .077, .087, 16)
    # Solid curved vanes with a swept leading edge and decreasing pitch.
    for blade in range(7):
        pts, quads = [], []
        for i in range(6):
            t = i/5
            r = .106 + .361*t
            phase = blade*tau/7 + .47*t*t
            half = .32 - .125*t
            pitch = .039 - .017*t
            for sign, back in ((-1, 0.), (1, 0.), (1, .011), (-1, .011)):
                angle = phase + sign*half
                pts.append(at(cu+r*cos(angle), .151+sign*pitch+back, cz+r*sin(angle)))
            if i:
                for edge_id in range(4):
                    a = 4*(i-1) + edge_id
                    b = 4*(i-1) + (edge_id+1) % 4
                    quads.append((a, a+4, b+4, b))
        quads.extend(((0,1,2,3), (23,22,21,20)))
        m.mesh('Rotor', '455762', pts, quads)
    for i in range(8):
        a = (i+.5)*pi/4
        x, z = cos(a), sin(a)
        m.rod('FanGuard', steel, at(cu+.044*x, .040, cz+.044*z),
              at(cu+.522*x, .040, cz+.522*z), .007, 8)
        pin('FanGuard', steel, cu+.568*x, cz+.568*z, .015, .04, .055, 6)
    for r in (.049, .114, .180, .246, .312, .378, .444, .515):
        m.ring('FanGuard', alloy, at(cu, .03, cz), (0,1,0), r, .009 if r > .5 else .005, 40)

    # Condenser louvers and controller, on the viewer's right.
    panel('Louvers', pearl, .656, 1.512, .604, .706, .051, .286, .012)
    panel('Louvers', black, .656, 1.512, .542, .644, .048, .054)
    for i in range(13):
        z = 1.215 + i*.049
        panel('Louvers', steel, .656, z, .542, .027, .040, .084, .003)
        panel('Louvers', alloy, .656, z+.009, .542, .008, .036, .041)
    panel('Louvers', pearl, .656, 1.512, .020, .65, .027, .053, .004)
    panel('Controller', white, .656, .912, .604, .444, .043, .282, .012)
    panel('Controller', blue, .66, .921, .506, .324, .026, .052, .010)
    panel('Controller', ink, .594, .979, .309, .133, .021, .03, .004)
    panel('Controller', '568B80', .594, .979, .264, .084, .017, .024)
    for i in range(5):
        for j in range(2):
            panel('Controller', alloy if i < 4 else teal, .469+i*.061, .813+j*.055,
                  .044, .031, .016, .030, .004)
    pin('Controller', black, .834, .869, .054, .019, .032, 16)
    pin('Controller', 'D77339', .834, .869, .035, .012, .023, 16)
    for i, color in enumerate(('78B78B', 'F6B03B', '952F31')):
        pin('Controller', color, .78+i*.044, .98, .013, .016, .031, 10)

    # Recessed service bay, compressor, filter-drier and return pipe loops.
    panel('Service', black, 0, .415, 1.922, .375, .268, .283)
    for u in (-.436, .37):
        panel('Service', white, u, .418, .054, .39, .047, .274, .005)
    panel('Service', steel, -.689, .417, .438, .318, .078, .27, .009)
    for i in range(7):
        panel('Service', ink, -.689, .302+.038*i, .365, .015, .075, .080)
    m.rod('Service', '33454C', at(-.13,.154,.259), at(-.13,.154,.553), .108, 24)
    for z in (.28,.531):
        m.ring('Service', steel, at(-.13,.154,z), (0,0,1), .108, .008, 24)
    m.rod('Service', teal, at(.721,.164,.28), at(.721,.164,.54), .063, 14)
    for color, radius, route in (
        (copper, .015, [(-.128,.553), (-.128,.577), (.164,.577), (.214,.527),
                       (.214,.35), (.164,.30), (.087,.30), (.087,.374), (-.05,.374)]),
        (alloy, .019, [(-.29,.61), (-.29,.458), (-.252,.42), (-.216,.42)]),
        (copper, .014, [(.50,.615), (.50,.335), (.548,.287), (.616,.287),
                       (.616,.515), (.660,.559), (.721,.559), (.721,.526)]),
        (steel, .021, [(.86,.615), (.86,.348), (.815,.303), (.721,.303)]),
    ):
        nodes = [at(u, .11, z) for u,z in route]
        for a,b in zip(nodes, nodes[1:]):
            m.rod('Service', color, a, b, radius, 10)
    for z in (.31, .523):
        panel('Service', edge, 0, z, 1.936, .022, .029, .053, .004)
