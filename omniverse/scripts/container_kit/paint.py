"""Vector paint for the kit. All lettering stays editable and travels with the USD."""
from math import cos, sin, tau
import numpy as np

from port_container_markings import stencils
from waigaoqiao_pavement_font import CHARACTER_ADVANCE, GRID_HEIGHT, lettering

LIGHT, DARK = 'FBF8E8', '122432'
UP, RIGHT, ALONG = (0,0,1), (1,0,0), (0,1,0)


class Plane:
    """A print surface with outward-facing right-handed local axes."""
    def __init__(self, model, group, center, right, up=UP):
        self.m, self.group = model, group
        self.center, self.axes = np.array(center), np.array([right, up, np.cross(right, up)])

    def polygon(self, color, coords, depth=0.):
        points = np.array([(x,y,depth) for x,y in coords]) @ self.axes + self.center
        self.m.mesh(self.group, color, points, [range(len(points))])

    def rect(self, color, x, y, width, height, depth=0.):
        self.polygon(color, [(x+u*width/2,y+v*height/2) for u,v in
                             ((-1,-1),(1,-1),(1,1),(-1,1))], depth)

    def label(self, value, x, y, height, color, scale=1., depth=0.):
        advance = CHARACTER_ADVANCE * height / GRID_HEIGHT
        for i,char in enumerate(value.replace('O','0')):
            cx = x + scale*advance*(i-(len(value)-1)/2)
            if char == ' ':
                continue
            if char == 'N':
                # The acute joins of the monoline font pinch off at a distance.
                for sign in (-1,1):
                    self.rect(color,cx+sign*.254*height*scale,y,.10*height*scale,height,depth)
                self.polygon(color,[(cx+u*height*scale,y+v*height) for u,v in
                                   ((-.204,.5),(-.204,.285),(.204,-.5),(.204,-.285))],depth)
            else:
                for quad in lettering(char,height):
                    self.polygon(color,[(cx+u*scale,y+v) for u,v in quad],depth)


def id_line(m, number, center, right=RIGHT, up=UP, dark=False, vertical=False):
    # The individual letters follow the door's owner, serial and check-digit
    # widths. Projected ink height matches the existing Waisi decal atlas.
    grid = stencils(m.feet)[:-4].reshape(4,11,4,3)
    template = grid[0]
    target = Plane(m, 'ContainerNumber', center, right, up)
    color = DARK if dark else LIGHT
    for i, char in enumerate(number):
        x = 0 if vertical else template[i,:,0].mean() - .67
        y = (5-i)*.126 if vertical else 0
        w = np.ptp(template[i,:,0])
        last = i == 10
        h = .085 if last else .101
        target.label(char, x, y, h, color, w*1.13/h)
        if last:
            for sign in (-1,1):
                target.rect(color, x+sign*.033, y, .004, .115)
                target.rect(color, x, y+sign*.0555, .062, .004)


def door(m, number, code, dark):
    y = -m.end + .059
    id_line(m, number, (.67, y, 1.997), dark=dark)
    p = Plane(m, 'DoorPrint', (0,y,0), RIGHT)
    ink = DARK if dark else LIGHT
    p.label(code,.80,1.835,.103,ink)
    # An illustrative data panel, aligned between the door's outer rods.
    p.rect(LIGHT, -.398, 1.943, .342, .341)
    p.label('SP', -.398, 1.974, .116, DARK, depth=.001)
    p.label('SMART', -.398, 1.868, .038, DARK, depth=.001)
    p.label('PORT', -.398, 1.822, .033, DARK, depth=.001)
    p.rect('B1B8B6', -.854, 1.12, .182, .238)
    p.label('CSC', -.854, 1.195, .031, DARK, depth=.001)
    for i in range(5):
        p.rect(DARK, -.854, 1.14-i*.024, .125, .007, .001)
    for i, key in enumerate(('GROSS', 'TARE', 'NET', 'CAP')):
        z = 1.457 - i*.156
        p.label(key, .389, z, .044, ink)
        for j in range(2):
            p.rect(ink, .807, z-.033*j, .251-.055*j, .012)
    if code.endswith('R1'):
        snowflake(m, (0,-1,0), (-.4,y,1.224), RIGHT, .136, '1470AB')
    else:
        for scale, color in ((1., DARK), (.83,'FBC62A')):
            p.polygon(color, [(-.4+scale*x, 1.23+scale*z)
                              for x,z in ((-.129,-.096),(.129,-.096),(0,.137))], .002*(1-scale))
        p.label('I',-.4,1.22,.078,DARK,.44,.001)


def snowflake(m, normal, center, right, radius, color):
    # Six sectors meet at the centre, with no overlapping paint at the forks.
    half = .05
    root = half * (3**.5)
    for i in range(6):
        angle = tau*i/6
        u = np.array(right)*cos(angle) + np.array(UP)*sin(angle)
        v = np.cross(normal, u)
        arm = Plane(m, 'ColdChain', center, u, v)
        arm.polygon(color, [(0,0),(root*radius,-half*radius),(root*radius,half*radius)])
        arm.rect(color, .5*(1+root)*radius, 0, (1-root)*radius, 2*half*radius)
        for s in (-1,1):
            branch = [(x*radius,y*radius*s) for x,y in
                      ((.49,half),(.64,half),(.85,.26),(.78,.33))]
            arm.polygon(color,branch[::s])


def reefer_wordmark(label):
    """Stencil in separate, edge-sharing strokes for close views of the livery."""
    color = '15587D'
    for i,letter in enumerate('REEFER'):
        x = (i-2.5)*.371
        label.rect(color,x-.126,0,.051,.49)
        if letter == 'R':
            label.rect(color,x-.009,.2195,.183,.051)
            label.rect(color,x-.009,0,.183,.051)
            for z,sign in ((.2195,1),(0,-1)):
                pts = [(x+u,z+v*sign) for u,v in
                       ((.0825,-.0255),(.1005,-.0505),(.1515,-.0505),(.0825,.0255))]
                label.polygon(color,pts[::sign])
            label.rect(color,x+.126,.10975,.051,.1185)
            label.polygon(color,[(x+.021,-.0255),(x+.092,-.245),
                                 (x+.151,-.245),(x+.079,-.0255)])
        else:
            label.rect(color,x+.0255,.2195,.252,.051)
            label.rect(color,x+.0025,0,.206,.051)
            if letter == 'E':
                label.rect(color,x+.0255,-.2195,.252,.051)


def placard(m, center, right, span):
    """Schematic diamond with contrasting keyline and flame silhouette."""
    p = Plane(m, 'HazardPlacards', center, right)
    for i, (frac,color) in enumerate(((1.,DARK),(.96,LIGHT),(.88,'C72421'),(.84,LIGHT),(.81,'D6281E'))):
        r = span*frac/2
        p.polygon(color, [(0,-r),(r,0),(0,r),(-r,0)], i*.00045)
    flame = [(-.118,.076),(-.092,.153),(-.071,.067),(-.044,.146),(-.056,.245),
             (.004,.193),(.034,.146),(.046,.099),(.081,.166),(.114,.079),(.107,.012),
             (.064,-.044),(0,-.06),(-.062,-.046),(-.11,0)]
    for a,b in zip(flame, flame[1:]+flame[:1]):
        p.polygon(LIGHT, [(span*x,span*y) for x,y in ((-.016,.018),b,a)],.0024)
    p.polygon('D6281E', [(-.046*span,-.06*span),(.04*span,-.06*span),(.008*span,.062*span)],.0029)
    p.rect(LIGHT,0,-.081*span,.235*span,.016*span,.0026)
    p.label('3',0,-.251*span,.131*span,LIGHT,depth=.0029)


def hazard(m):
    for s in (-1, 1):
        for y in ((-m.end+1.14, m.end-2.08) if m.feet==40 else (-m.end+1.14,)):
            # A bracket spanning the outer crests of the corrugated sheet.
            m.box('SignMounts','AC3927',(s*1.199,y,1.417),(.021,.63,.63),.005)
            placard(m, (s*1.211, y,1.417), (0,s,0), .595)
        p = Plane(m,'WarningBands',(s*1.214,m.end-1.03,1.21),(0,s,0))
        m.box('SignMounts','56251F',(s*1.198,m.end-1.03,1.21),(.022,.76,.378),.006)
        p.rect('F39A31',0,0,.708,.324)
        p.rect(DARK,0,0,.708,.014,.001)
        p.label('DG',0,.08,.107,DARK,depth=.001)
        p.label('CARGO',0,-.08,.093,DARK,depth=.001)
    placard(m, (-.853,-m.end+.053,1.855),RIGHT,.394)
    m.box('SignMounts','AD3827',(0,m.end-.047,1.38),(.65,.018,.65),.003)
    placard(m,(0,m.end-.036,1.38),(-1,0,0),.606)
