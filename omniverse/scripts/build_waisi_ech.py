"""Build the Waisi empty-container handler with Kit's USD Python.

The Z-up metre frame is centred on the original telemetry anchor. Travel is
along +X. The unloaded attachment is shown in its 20 ft transport position.
Meshes are batched by finish within each assembly, with no external textures.
"""
from collections import defaultdict
from math import cos, sin, tan, pi, tau, radians
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt
from waigaoqiao_pavement_font import lettering

OUTPUT = Path(__file__).resolve().parents[1]/'assets/waisi_ech.usdc'
V = Gf.Vec3d
X, Y, Z = V.XAxis(), V.YAxis(), V.ZAxis()
SIDES = (-1, 1)

# sRGB paint chips, metalness and roughness. The smoked exterior glazing
# stays opaque for stable sorting in the streamed RTX view.
PAINT = {
    'Ochre': ('f5a31b', .24, .29), 'Gold': ('ffc139', .19, .28),
    'Apron': ('bf5c0d', .26, .38), 'Enamel': ('e5ebe9', .26, .3),
    'Iron': ('303c47', .55, .33), 'Edge': ('515f6c', .58, .29),
    'Steel': ('94a4ad', .78, .28), 'Chrome': ('d2dee4', .87, .19),
    'Charcoal': ('192128', .21, .47), 'Gasket': ('10181f', .08, .52),
    'Glass': ('214159', .35, .115), 'Mirror': ('83adbe', .76, .13),
    'Tyre': ('252b30', .0, .67), 'Tread': ('303539', .0, .74),
    'Signal': ('e43b20', .22, .26), 'Amber': ('ff7909', .15, .24),
    'Lens': ('e9faff', .34, .18), 'Reflector': ('fff6dc', .22, .33),
}


def material(stage, name):
    chip, metal, rough = PAINT[name]
    color = Gf.Vec3f(*[((c/255+.055)/1.055)**2.4 for c in bytes.fromhex(chip)])
    path = '/ECH/Looks/'+name
    mat = UsdShade.Material.Define(stage, path)
    shader = UsdShade.Shader.Define(stage, path+'/Surface')
    shader.CreateIdAttr('UsdPreviewSurface')
    shader.CreateInput('diffuseColor', Sdf.ValueTypeNames.Color3f).Set(color)
    shader.CreateInput('metallic', Sdf.ValueTypeNames.Float).Set(metal)
    shader.CreateInput('roughness', Sdf.ValueTypeNames.Float).Set(rough)
    if name in ('Lens', 'Amber', 'Signal'):
        shader.CreateInput('emissiveColor', Sdf.ValueTypeNames.Color3f).Set(color*.17)
    mat.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), 'surface')
    return mat, color


class Assembly:
    """A set of indexed hard-surface meshes with outward winding."""
    def __init__(self):
        self.batches = defaultdict(lambda: ([], [], []))

    def add(self, paint, points, faces):
        vertices, counts, indices = self.batches[paint]
        start = len(vertices)
        vertices.extend(points)
        for face in faces:
            counts.append(len(face))
            indices.extend(start+i for i in face)

    def skin(self, paint, rings, caps=True):
        n = len(rings[0])
        faces = []
        for j in range(len(rings)-1):
            for i in range(n):
                a, b = j*n+i, j*n+(i+1)%n
                faces.append((a, b, b+n, a+n))
        if caps:
            faces.extend((range(n-1,-1,-1), range(n*(len(rings)-1), n*len(rings))))
        self.add(paint, [p for ring in rings for p in ring], faces)

    def box(self, paint, center, size, bevel=0., *, axes=(X,Y,Z), radius=None):
        """Rounded plan corners with eased top and bottom shoulders."""
        p = V(*center)
        u,v,w = axes
        a,b,c = [d*.5 for d in size]
        bevel = min(bevel, .85*min(a,b,c))
        r = min(.93*min(a,b), radius if radius else bevel*1.2)
        if not r:
            plan = [p+u*(a*i)+v*(b*j) for i,j in ((1,1),(-1,1),(-1,-1),(1,-1))]
            self.skin(paint, [[q+w*z for q in plan] for z in (-c,c)])
            return
        steps = 5 if r>.1 else 2
        arc = [(p+u*(i*(a-r))+v*(j*(b-r)), u*cos(t)+v*sin(t))
               for h,(i,j) in enumerate(((1,1),(-1,1),(-1,-1),(1,-1)))
               for k in range(steps+1) for t in [(h+k/steps)*pi/2]]
        sections = [(-c,r-bevel),(-c+bevel,r),(c-bevel,r),(c,r-bevel)] if bevel else [(-c,r),(c,r)]
        self.skin(paint, [[base+d*rad+w*z for base,d in arc] for z,rad in sections])

    def turned(self, paint, center, axis, profile, sides=24, caps=True):
        w = V(*axis).GetNormalized()
        u = Gf.Cross(w, Z if abs(w[2])<.95 else Y).GetNormalized()
        v = Gf.Cross(w,u)
        dirs = [u*cos(i*tau/sides)+v*sin(i*tau/sides) for i in range(sides)]
        p = V(*center)
        self.skin(paint, [[p+w*depth+d*r for d in dirs] for depth,r in profile], caps)

    def rod(self, paint, a, b, r, n=12):
        a,b = V(*a),V(*b)
        self.turned(paint,a,b-a,[(0.,r),((b-a).GetLength(),r)],n)

    def tube(self, paint, points, r, n=10):
        for a,b in zip(points,points[1:]):
            self.rod(paint,a,b,r,n)

    def panel(self, paint, points, normal):
        points = [V(*p) for p in points]
        if Gf.Dot(Gf.Cross(points[1]-points[0],points[2]-points[0]),normal)<0:
            points.reverse()
        self.add(paint,points,[range(len(points))])

    def stencil(self, text, center, right, height, paint='Enamel'):
        for quad in lettering(text,height):
            self.panel(paint,[V(*center)+right*u+Z*v for u,v in quad],Gf.Cross(right,Z))

    def write(self, stage, path, looks):
        UsdGeom.Xform.Define(stage,path)
        for paint,(points,counts,indices) in self.batches.items():
            mesh = UsdGeom.Mesh.Define(stage,path+'/'+paint)
            verts = Vt.Vec3fArray([Gf.Vec3f(p) for p in points])
            mesh.CreatePointsAttr(verts)
            mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(verts))
            mesh.CreateFaceVertexCountsAttr(counts)
            mesh.CreateFaceVertexIndicesAttr(indices)
            mesh.CreateSubdivisionSchemeAttr('none')
            mat, color = looks[paint]
            mesh.CreateDisplayColorAttr([color])
            mesh.GetDisplayColorPrimvar().SetInterpolation('constant')
            UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(mat)


def wheel(part, x, y, radius, outer):
    side = 1 if y>0 else -1
    axis = Y*side
    center = V(x,y,radius)
    r = radius-.018
    profile = [(-.216,.41),(-.23,.48),(-.226,r-.108),(-.19,r-.026),(-.132,r),
               (.132,r),(.19,r-.026),(.226,r-.108),(.23,.48),(.216,.41)]
    part.turned('Tyre',center,axis,profile,48)
    # Alternating lugs run across the crown and down the shoulder.
    for i in range(32):
        for half in SIDES:
            t = (i+.16*half)*tau/32
            radial = V(sin(t),0,cos(t))
            tangent = Gf.Cross(axis,radial)
            pitch = .26*half
            part.box('Tread',center+radial*(r-.012)+axis*(half*.091),
                     (.111,.18,.054),axes=(tangent*cos(pitch)+axis*sin(pitch),
                     axis*cos(pitch)-tangent*sin(pitch),radial))
    if not outer:
        return
    for bead in (.49,r-.102):
        part.turned('Tread',center,axis,[(.224,bead-.012),(.235,bead),(.224,bead+.012)],40,False)
    part.turned('Steel',center,axis,[(.212,.437),(.24,.441),(.248,.422),(.245,.395),(.187,.38)],40)
    part.turned('Iron',center,axis,[(.182,.372),(.222,.375)],40)
    part.turned('Enamel',center,axis,[(.216,.35),(.235,.327),(.249,.284),(.252,.224)],40)
    part.turned('Ochre',center,axis,[(.245,.187),(.274,.187),(.314,.14),(.319,.121)],28)
    part.turned('Iron',center,axis,[(.317,.089),(.326,.086)],24)
    for i in range(10):
        ray = V(sin(tau*i/10),0,cos(tau*i/10))
        part.turned('Charcoal',center+ray*.225,axis,[(.247,.035),(.26,.035)],10)
        part.turned('Steel',center+ray*.225,axis,[(.258,.023),(.282,.023)],6)
        part.turned('Charcoal',center+ray*.307,axis,[(.228,.029),(.245,.029)],12)


def running_gear(part):
    for x,r in ((-1.98,.708),(1.56,.788)):
        part.rod('Charcoal',(x,-1.38,r),(x,1.38,r),.21,20)
        for s in SIDES:
            wheel(part,x,s*(1.34 if x<0 else 1.455),r,True)
            if x>0:
                wheel(part,x,s*.972,r,False)
            # Rolled mudguard in the XZ plane.
            y = s*(1.31 if x<0 else 1.20)
            depth = .69 if x<0 else 1.05
            for a,b in ((-64,-33),(-33,-16),(-16,16),(16,33),(33,64)):
                t = radians((a+b)/2)
                normal = V(sin(t),0,cos(t))
                length = 2*(r+.116)*tan(radians((b-a)/2))
                part.box('Iron',V(x,y,r)+normal*(r+.116),(length+.02,depth,.066),
                         axes=(Gf.Cross(Y,normal),Y,normal))
            part.box('Gasket',(x-r-.138,y,.67),(.045,depth*.93,.72))


def stripes(part, p, right, count, height, pitch, paint='Charcoal'):
    """Diagonal safety paint on a flat vertical panel."""
    for i in range(count):
        start = (i-count/2)*pitch
        part.panel(paint, [V(*p)+right*(start+u*pitch)+Z*(v*height)
                           for u,v in ((0,-.5),(.51,-.5),(1,.5),(.49,.5))],Gf.Cross(right,Z))


def body(part):
    b, rod = part.box, part.rod
    b('Charcoal',(-.12,0,.805),(5.55,1.56,.87),.07)
    b('Iron',(-.25,0,1.40),(5.04,2.08,.54),.055)
    b('Apron',(-.18,0,1.785),(4.97,2.91,.14),.02)
    b('Ochre',(-.25,0,1.91),(4.95,3.12,.22),.038,radius=.13)
    b('Charcoal',(-.48,0,2.043),(4.09,2.81,.06),.015)
    # Cast rear ballast with recessed cooling grille and tow pin.
    b('Iron',(-2.914,0,1.11),(.41,2.91,1.10),.072,radius=.19)
    b('Ochre',(-2.50,0,1.98),(1.29,3.07,.91),.092,radius=.32)
    b('Gold',(-2.475,0,2.412),(1.14,2.91,.095),.022,radius=.26)
    b('Gasket',(-3.147,0,1.984),(.054,1.81,.586),.018)
    for i in range(9):
        b('Edge',(-3.182,0,1.745+.059*i),(.049,1.695,.022))
    for j in (-.58,0,.58):
        b('Iron',(-3.209,j,1.98),(.026,.028,.53))
    b('Charcoal',(-3.126,0,.987),(.047,2.52,.46),.012)
    b('Gold',(-3.153,0,.973),(.02,2.45,.177))
    stripes(part,(-3.165,0,.973),-Y,12,.174,.196)
    for s in SIDES:
        b('Steel',(-3.179,0,.61+s*.114),(.21,.31,.056),.012)
        b('Charcoal',(-3.151,s*1.104,1.97),(.058,.33,.38),.018)
        b('Signal',(-3.19,s*1.104,2.035),(.032,.259,.125),.008)
        b('Amber',(-3.19,s*1.104,1.88),(.032,.259,.085),.008)
        b('Reflector',(-3.13,s*.94,1.339),(.028,.48,.076))
        # Side service panels, non-slip deck, perforated access steps.
        b('Iron',(-.145,s*1.16,1.212),(1.585,.56,1.115),.058)
        b('Ochre',(.276,s*1.46,1.23),(.78,.14,1.018),.035)
        b('Charcoal',(.282,s*1.539,1.217),(.628,.021,.78),.008)
        for i in range(9):
            b('Edge',(.28,s*1.565,.897+i*.078),(.549,.047,.032))
        b('Iron',(-.646,s*1.424,1.154),(.79,.08,1.36),.021)
        for j in range(5):
            z = .48+j*.325
            b('Charcoal',(-.64,s*1.563,z),(.77,.331,.072),.014)
            b('Steel',(-.64,s*1.722,z),(.74,.023,.043))
            for n in range(7):
                b('Edge',(-.93+n*.097,s*1.58,z+.04),(.042,.23,.014))
        for x,post in ((-1.02,-1.16),(-.25,-.12)):
            b('Ochre',(x,s*1.565,1.15),(.047,.27,1.47),.01)
            part.tube('Gold',[(x,s*1.53,1.88),(x,s*1.59,2.19),
                              (x,s*1.59,2.81),(x,s*1.54,2.913),(post,s*1.355,2.913)],.029)
        # Guards flank the boarding gap. Mount feet sit on the edge rail.
        for a,e in [(-2.28,-1.16),(-.12,.93)]:
            h = 2.97
            part.tube('Gold',[(a,s*1.355,2.02),(a,s*1.355,h-.091),(a+.09,s*1.355,h),
                             (e-.09,s*1.355,h),(e,s*1.355,h-.091),(e,s*1.355,2.02)],.026)
            rod('Gold',(a,s*1.355,2.58),(e,s*1.355,2.58),.02)
            for x in (a,e):
                b('Edge',(x,s*1.355,2.085),(.092,.085,.134),.011)
        b('Charcoal',(-2.405,s*1.54,2.19),(.626,.023,.236))
        part.stencil('ECH',(-2.405,s*1.554,2.19),-s*X,.151)
        for x in (-2.682,-2.128):
            rod('Steel',(x,s*1.549,2.19),(x,s*1.561,2.19),.016,8)
        for x in (-1.55,1.42):
            b('Gasket',(x,s*1.565,1.91),(.77,.019,.135))
            for j in range(4):
                b('Reflector' if j%2 else 'Signal',(x-.263+j*.175,s*1.58,1.91),(.165,.018,.088))
        b('Iron',(1.02,s*1.227,2.097),(1.97,.34,.042))
        for i in range(16):
            b('Edge',(.20+i*.111,s*1.227,2.122),(.048,.235,.013))
    rod('Iron',(-3.213,0,.407),(-3.213,0,.812),.054,18)
    # Engine cover, radiator grilles, intake stack and heat shield.
    b('Ochre',(.813,0,2.258),(1.625,1.61,.406),.049,radius=.125)
    b('Iron',(.794,0,2.474),(1.39,1.34,.038),.009)
    for i in range(12):
        b('Edge',(.189+i*.109,0,2.5),(.041,1.181,.018))
    for s in SIDES:
        b('Gasket',(.843,s*.804,2.27),(1.31,.024,.246))
        for i in range(8):
            b('Edge',(.31+.152*i,s*.825,2.27),(.036,.018,.233))
    part.turned('Charcoal',(-1.965,.969,0),Z,[(2.35,.128),(2.86,.128),(2.92,.087),(4.474,.087)],18)
    rod('Steel',(-1.965,.969,2.75),(-1.965,.969,3.98),.136,20)
    for j in range(9):
        z=2.84+.129*j
        rod('Iron',(-1.965,.969,z),(-1.965,.969,z+.039),.138,20)
    part.tube('Iron',[(-1.965,.969,4.42),(-2.011,.969,4.53),(-2.208,.969,4.619)],.091,18)
    # Extinguisher and retaining straps on the access side.
    part.turned('Signal',(-1.55,-1.033,0),Z,[(2.10,.107),(2.125,.123),(2.61,.123),(2.692,.066)],18)
    for z in (2.19,2.56):
        rod('Iron',(-1.55,-1.033,z),(-1.55,-1.033,z+.041),.13,18)
    rod('Charcoal',(-1.55,-1.033,2.68),(-1.55,-1.033,2.77),.046)
    b('Signal',(-1.503,-1.033,2.769),(.222,.055,.039))
    b('Reflector',(-1.55,-1.156,2.40),(.125,.013,.144))


def cab(part):
    b,rod = part.box,part.rod
    b('Iron',(-.895,0,2.206),(1.955,1.765,.262),.066,radius=.14)
    b('Enamel',(-.895,0,2.415),(1.909,1.688,.253),.034,radius=.093)
    # Black reveals are built into the shell, so no clear sorting is needed.
    profile = [(-1.83,2.50),(-.017,2.50),(.122,3.92),(.046,4.18),(-1.75,4.18)]
    part.skin('Gasket',[[V(x,y,z) for x,z in profile] for y in (.821,-.821)])
    b('Charcoal',(-.905,0,4.169),(2.092,1.867,.103),.032,radius=.081)
    b('Enamel',(-.916,0,4.284),(2.12,1.92,.132),.035,radius=.131)
    b('Iron',(-.224,0,4.356),(.422,1.487,.033),.011)
    b('Glass',(-.224,0,4.383),(.365,1.401,.027),.008)
    for i in range(5):
        b('Edge',(-.228,-.599+.30*i,4.414),(.55,.031,.037))
    # Two windshields, bonded side glazing and the door surround.
    for s in SIDES:
        for layout in ([(-1.752,2.635),(-1.414,2.63),(-1.414,4.069),(-1.677,4.069)],
                       [(-1.343,3.009),(-.264,2.915),(-.264,4.061),(-1.343,4.061)],
                       [(-1.343,2.96),(-1.343,2.61),(-.264,2.61),(-.264,2.864)],
                       [(-.20,2.599),(-.089,2.599),(.048,3.917),(-.012,4.072),(-.20,4.072)]):
            part.panel('Glass',[(x,s*.825,z) for x,z in layout],s*Y)
        for x in (-1.384,-.234):
            b('Iron',(x,s*.831,3.341),(.035,.031,1.578))
        for z in (2.78,3.82):
            b('Steel',(-1.376,s*.857,z),(.049,.043,.113))
        b('Charcoal',(-.372,s*.864,2.905),(.195,.057,.077),.017)
        b('Steel',(-.376,s*.898,2.923),(.14,.014,.021))
        b('Enamel',(-1.786,s*.821,3.363),(.055,.069,1.634),axes=(X,Y,Z))
        # Front corners carry mirrors and independently housed flood lamps.
        part.tube('Charcoal',[(.015,s*.774,4.101),(.196,s*1.114,4.101),(.196,s*1.114,3.853)],.022)
        b('Charcoal',(.198,s*1.122,3.73),(.101,.206,.358),.031)
        b('Mirror',(.139,s*1.122,3.73),(.022,.172,.301),.009)
        for x in (-1.89,.083):
            b('Iron',(x,s*.702,4.431),(.166,.241,.145),.021)
            b('Lens',(x+(.084 if x>0 else -.084),s*.702,4.437),(.018,.189,.093),.006)
    # Keep the whole glazing plane outside the sloping reveal, even at
    # the top edge. Intersecting it produces a black triangle in RTX.
    def windscreen(z):
        return -.017+.139*(z-2.50)/1.42
    part.panel('Glass',[(windscreen(z)+.008,y,z) for y,z in
                        [(-.73,2.609),(.73,2.609),(.73,3.917),(-.73,3.917)]],X)
    part.panel('Glass',[(-1.83+(z-2.50)*.047-.006,y,z) for y,z in
                        [(-.73,2.7),(.73,2.7),(.73,4.075),(-.73,4.075)]],-X)
    for s in SIDES:
        # Pantograph arms park clear of the centre of the windshield.
        rod('Iron',(-.03,s*.266,2.583),(.039,s*.266,2.583),.042)
        rod('Charcoal',(.026,s*.266,2.583),(.10,s*.474,3.279),.015)
        rod('Gasket',(.049,s*.435,2.784),(.15,s*.513,3.774),.019)
    x,y = -1.631,-.612
    part.turned('Charcoal',(x,y,0),Z,[(4.35,.101),(4.45,.09)],18)
    part.turned('Amber',(x,y,0),Z,[(4.45,.078),(4.56,.067),(4.59,.048)],18)
    b('Enamel',(-1.623,.161,4.415),(.402,1.00,.138),.038)
    for n in range(6):
        b('Iron',(-1.76+n*.054,.16,4.486),(.026,.79,.015))
    rod('Charcoal',(-1.779,.824,4.345),(-1.92,.824,4.958),.012,8)


def mast(part):
    b,rod = part.box,part.rod
    # Separate nesting channel sections, inner slides, tilt cylinders and
    # two lift rams. The open centre gives the cab a sight line to the locks.
    for s in SIDES:
        y = s*1.017
        b('Iron',(2.278,y,5.112),(.37,.168,8.906),.021)
        for x in (2.075,2.497):
            b('Edge',(x,y,5.112),(.09,.346,8.915),.013)
        b('Charcoal',(2.286,s*.805,5.57),(.289,.137,8.01),.018)
        b('Steel',(2.47,s*.797,5.55),(.095,.145,7.93),.013)
        b('Iron',(2.538,s*.771,5.622),(.061,.262,7.996),.009)
        b('Chrome',(2.571,s*.814,5.556),(.013,.042,7.754))
        b('Gasket',(2.297,s*1.102,5.391),(.205,.011,6.99))
        b('Ochre',(2.289,s*1.114,7.196),(.149,.015,2.95))
        for k in range(3):
            b('Reflector',(2.288,s*1.125,8.45-.13*k),(.149,.016,.065))
        # Tilt pivots on both the frame and upright.
        b('Iron',(2.104,s*1.111,1.183),(.69,.342,.746),.073)
        for x,z in ((2.251,1.214),(2.232,3.454),(.485,1.96)):
            axis = Y*s
            part.turned('Edge',(x,s*1.046,z),axis,[(0,.186),(.282,.186),(.302,.16)],20)
            part.turned('Steel',(x,s*1.345,z),axis,[(0,.094),(.032,.102)],16)
        rod('Chrome',(.49,s*1.205,1.96),(2.23,s*1.205,3.452),.063,16)
        rod('Ochre',(.493,s*1.205,1.96),(1.50,s*1.205,2.825),.119,18)
        rod('Iron',(1.43,s*1.205,2.76),(1.55,s*1.205,2.86),.133,18)
        part.turned('Iron',(2.225,s*.544,0),Z,[(1.169,.142),(5.311,.142),(5.341,.124)],20)
        for z in (1.32,2.4,4.91,5.294):
            rod('Edge',(2.225,s*.544,z),(2.225,s*.544,z+.1),.156,18)
        rod('Chrome',(2.225,s*.544,5.37),(2.225,s*.544,9.34),.091,20)
        # Chain sheave, pin and split keeper.
        part.turned('Charcoal',(2.372,s*.826,9.472),s*Y,
                    [(-.114,.295),(-.064,.295),(-.056,.256),(.058,.256),(.064,.295),(.104,.295)],32)
        rod('Steel',(2.372,s*.508,9.472),(2.372,s*1.24,9.472),.087,18)
        b('Iron',(2.366,s*1.044,9.417),(.395,.126,.627),.033)
        rod('Gold',(2.372,s*1.238,9.472),(2.372,s*1.265,9.472),.062,12)
        for x,low in ((2.112,1.475),(2.631,3.214)):
            b('Gasket',(x,s*.826,(9.48+low)/2),(.045,.094,9.48-low))
            for j in (-1,1):
                b('Edge',(x,s*.826+j*.044,(9.48+low)/2),(.049,.018,9.48-low))
        for k in range(2):
            x,y0 = 2.375+k*.081,s*.322
            # Hoses return over the crown to the sliding side-shift plate.
            line = [(1.255,y0,2.374),(1.687,y0,2.762),(x,y0,3.196),(x,y0,8.874)]
            line += [(x+.182-.182*cos(pi*j/10),y0,8.874+.182*sin(pi*j/10)) for j in range(1,11)]
            line += [(x+.364,y0,3.43),(2.967,y0,3.036)]
            part.tube('Gasket',line,.026,8)
        for k in range(4):
            z=1.826+2.326*k
            b('Edge',(2.296,s*1.107,z),(.278,.049,.166),.01)
            for x in (2.22,2.37):
                rod('Steel',(x,s*1.13,z),(x,s*1.159,z),.031,6)
        # Inspection plates and tilt-stop decals at eye level.
        b('Enamel',(2.279,s*1.118,2.721),(.158,.014,.26))
        for j in range(4):
            b('Charcoal',(2.275,s*1.126,2.632+j*.035),(.115,.007,.011))
        b('Signal',(2.278,s*1.127,2.808),(.146,.009,.048))
        b('Gold',(2.233,s*1.15,3.727),(.271,.125,.148),.018)
        for j in range(2):
            rod('Steel',(2.158+j*.149,s*1.209,3.729),(2.158+j*.149,s*1.223,3.729),.022,6)
        # High and low working lamps with black housings and guard bars.
        for z in (3.98,8.932):
            b('Iron',(2.298,s*1.234,z),(.207,.321,.245),.023)
            b('Lens',(2.407,s*1.257,z),(.025,.224,.135),.009)
            for x in (-1,1):
                b('Charcoal',(2.424,s*1.257+x*.051,z),(.012,.013,.161))
    for z in (1.229, 9.274):
        b('Iron',(2.158,0,z),(.268,2.173,.327),.023)
        b('Edge',(2.158,0,z+.18),(.384,2.186,.067),.012)
    b('Iron',(2.417,0,8.777),(.206,1.686,.274),.016)
    b('Gold',(2.512,0,8.796),(.02,1.197,.097))
    b('Charcoal',(2.659,0,1.059),(.165,2.519,.314),.023)


def spreader(part):
    b,rod = part.box,part.rod
    # A side-lift attachment rather than a fork. Two corner heads, one
    # at each end of the beam, engage the upper side apertures of an empty.
    for s in SIDES:
        y=s*.974
        b('Iron',(2.773,y,2.824),(.309,.398,1.456),.033)
        for z in (2.232,3.416):
            rod('Edge',(2.705,s*.731,z),(2.705,s*1.222,z),.141,22)
            rod('Steel',(2.705,s*1.217,z),(2.705,s*1.261,z),.074,12)
        b('Ochre',(3.072,s*1.008,2.775),(.323,.267,1.224),.025)
        for z in (2.324,3.216):
            rod('Steel',(2.942,s*1.011,z),(3.295,s*1.011,z),.084,18)
        # Short lower stabilisers with resilient contact pads.
        b('Iron',(3.245,s*1.202,1.877),(.294,.24,1.238),.02)
        b('Charcoal',(3.479,s*1.202,1.405),(.225,.36,.279),.03)
        b('Edge',(3.644,s*1.202,1.422),(.129,.353,.334),.023)
        b('Gold',(3.219,s*2.289,2.804),(.401,1.407,.43),.027)
        b('Iron',(3.217,s*1.697,2.815),(.531,.127,.632),.021)
        # Extension cylinder, cap and tie rod.
        rod('Iron',(3.198,s*.366,3.179),(3.198,s*1.528,3.179),.089,18)
        rod('Chrome',(3.198,s*1.523,3.179),(3.198,s*2.839,3.179),.043,14)
        for yy in (1.474,2.634):
            b('Iron',(3.202,s*yy,3.079),(.158,.091,.307),.012)
        b('Ochre',(3.379,s*2.925,2.815),(.765,.446,.816),.038)
        b('Gold',(3.571,s*2.925,3.19),(.784,.495,.143),.023)
        b('Iron',(3.772,s*2.925,2.772),(.146,.341,.527),.02)
        b('Charcoal',(3.866,s*2.925,2.738),(.074,.241,.308),.011)
        rod('Chrome',(3.849,s*2.925,2.725),(3.954,s*2.925,2.725),.069,14)
        b('Steel',(3.955,s*2.925,2.727),(.071,.086,.181),.018)
        b('Iron',(3.32,s*2.925,2.383),(.334,.32,.176),.023)
        rod('Charcoal',(3.391,s*3.125,2.772),(3.391,s*3.185,2.772),.136,18)
        rod('Steel',(3.391,s*3.164,2.772),(3.391,s*3.204,2.772),.089,10)
        b('Reflector',(3.57,s*3.176,3.197),(.617,.019,.078))
        for x in (3.36,3.57,3.78):
            b('Signal',(x,s*3.188,3.197),(.102,.009,.078))
        b('Amber',(3.542,s*2.925,3.314),(.178,.174,.111),.021)
        for x in (3.198,3.289):
            line = [(x,s*(.716-.513*cos(pi*j/12)),3.108+.285*sin(pi*j/12)) for j in range(13)]
            part.tube('Gasket',line,.024)
            for y in (.203,1.229):
                rod('Steel',(x,s*y,3.107),(x,s*y,3.198),.037,6)
    b('Iron',(2.982,0,2.849),(.357,2.645,.952),.03)
    b('Ochre',(3.247,0,2.816),(.517,3.316,.574),.028)
    for z in (2.528,3.088):
        b('Gold',(3.265,0,z),(.571,3.34,.057),.011)
    b('Charcoal',(3.513,0,2.821),(.024,1.08,.348))
    part.stencil('ECH',(3.528,0,2.82),Y,.236)
    for s in SIDES:
        stripes(part,(3.507,s*1.075,2.816),Y,5,.358,.201)
        for j in range(4):
            y = s*(1.894+j*.181)
            b('Reflector' if j%2 else 'Signal',(3.425,y,2.845),(.02,.169,.082))
    for z in (1.435,2.24):
        b('Iron',(3.195,0,z),(.156,2.54,.151),.019)
    rod('Steel',(3.312,-.955,2.257),(3.312,.955,2.257),.067,16)


def lightweight(part):
    """Low-poly silhouette for the optional ground-only marker view."""
    b = part.box
    b('Iron',(-.28,0,1.12),(5.32,1.82,1.2))
    b('Ochre',(-2.47,0,1.95),(1.38,3.05,.84))
    b('Ochre',(-.34,0,1.82),(5.11,3.08,.34))
    b('Iron',(-.33,0,1.18),(1.30,2.97,1.07))
    b('Glass',(-.95,0,3.11),(1.86,1.68,2.19))
    b('Enamel',(-.95,0,4.275),(2.09,1.92,.15))
    for s in SIDES:
        for x in (-1.98,1.56):
            part.rod('Tyre',(x,s*.89,.77),(x,s*1.68,.77),.77,12)
            part.rod('Steel',(x,s*1.68,.77),(x,s*1.72,.77),.39,12)
        b('Iron',(2.26,s*.95,5.12),(.49,.44,9.20))
        b('Steel',(2.22,s*.58,5.55),(.18,.18,7.65))
        b('Iron',(3.21,s*1.20,1.88),(.27,.24,1.23))
        b('Ochre',(3.35,s*2.92,2.82),(.81,.52,.79))
    b('Iron',(2.25,0,9.45),(.42,2.17,.41))
    b('Iron',(2.94,0,2.74),(.97,2.44,.74))
    b('Gold',(3.37,0,2.84),(.44,5.88,.52))


def build():
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageMetersPerUnit(stage,1.)
    UsdGeom.SetStageUpAxis(stage,UsdGeom.Tokens.z)
    root = UsdGeom.Xform.Define(stage,'/ECH').GetPrim()
    stage.SetDefaultPrim(root)
    root.SetDisplayName('Empty Container Handler')
    UsdGeom.Scope.Define(stage,'/ECH/Looks')
    looks = {k:material(stage,k) for k in PAINT}
    for name, construct in [('RunningGear',running_gear),('Chassis',body),('Cab',cab),
                            ('Mast',mast),('SideLift',spreader)]:
        part = Assembly()
        construct(part)
        part.write(stage,'/ECH/'+name,looks)
    if not stage.GetRootLayer().Export(OUTPUT.as_posix()):
        raise OSError(OUTPUT)
    print('Built', OUTPUT, OUTPUT.stat().st_size, 'bytes')
    for child in list(root.GetChildren()):
        if child.GetName()!='Looks':
            stage.RemovePrim(child.GetPath())
    marker = Assembly()
    lightweight(marker)
    marker.write(stage,'/ECH/Body',looks)
    for paint in looks.keys()-marker.batches.keys():
        stage.RemovePrim('/ECH/Looks/'+paint)
    low = OUTPUT.with_name('waisi_ech_light.usdc')
    if not stage.GetRootLayer().Export(low.as_posix()):
        raise OSError(low)
    print('Built', low, low.stat().st_size, 'bytes')


if __name__=='__main__':
    build()
