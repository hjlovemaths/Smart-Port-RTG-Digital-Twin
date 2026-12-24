"""Build the monitor's cab-over tractor and 13 m flatbed trim, in ENU metres.

Run with Kit Python. The production layer keeps the imported wheels, deck
and chassis. Articulation is applied to the shared parts at run time.
"""
from math import cos, pi, sin
from pathlib import Path

from pxr import Usd, UsdGeom
from waisi_truck_parts import Bodywork, paint
from truck_deck_layout import ROWS

OUTPUT = Path(__file__).resolve().parents[1]/'assets/waisi_otk.usdc'

def cab(body):
    # Raised shoulders, raked A pillars and an ivory aerodynamic roof cap.
    body.shell('Vermilion',(1.155,6.02,8.36,1.106,.135),(1.235,5.97,8.42,1.165,.15),
               (2.11,5.97,8.42,1.165,.15),(3.12,6.015,8.245,1.165,.18),
               (3.285,6.04,8.19,1.14,.205))
    body.shell('Seal',(3.242,6.02,8.235,1.16,.17),(3.285,6.02,8.24,1.16,.18))
    body.shell('Ivory',(3.28,5.995,8.265,1.182,.18),(3.355,6.,8.245,1.18,.19),
               (3.49,6.065,8.105,1.088,.205),(3.52,6.12,8.04,1.02,.21))
    # Raised hat sections on the roof. The centre stays flat for the live badge.
    for x in (6.31,6.49,6.67,7.57,7.75,7.92):
        body.box('Ivory',x,0,3.529,.058,1.71,.022)
    body.shell('Shade',(3.095,8.065,8.409,1.152,.085),(3.217,8.055,8.353,1.165,.09))
    body.box('Chrome',8.409,0,3.104,.016,2.1,.018)
    for y in (-.94,-.47,0.,.47,.94):
        body.box('Amber',8.38,y,3.187,.04,.113,.046)
    # Form the windshield and rubber surround from gently bowed strips.
    def screen(finish,z0,z1,w0,w1,depth):
        def ring(z,w):
            edge = 8.429-.173*(z-2.11)+depth
            arc = [(edge+.053*(1-(i/10)**2),w*i/10,z) for i in range(-10,11)]
            return arc+[(edge-.038,w,z),(edge-.038,-w,z)]
        body.loft(finish,[ring(z0,w0),ring(z1,w1)])
    screen('Seal',2.08,3.126,1.085,1.045,.005)
    screen('Glass',2.15,3.089,1.038,1.005,.018)
    screen('Shade',2.985,3.089,1.008,1.005,.024)
    for y in (-.64,.27):
        body.tube('Seal',(8.508,y-.18,2.09),(8.49,y+.12,2.245),.017)
        body.tube('Tyre',(8.492,y-.215,2.205),(8.48,y+.56,2.285),.019)
    # Deep radiator surround with two louvred intakes and a narrow chrome brow.
    body.panel('Seal',0,8.396,8.471,[(-.925,1.825),(.925,1.825),(.925,1.725),
                                      (.665,1.186),(-.665,1.186),(-.925,1.725)])
    for j in range(5):
        body.box('Iron',8.486,0,1.25+j*.106,.043,1.32+.095*j,.044)
    body.box('Chrome',8.485,0,1.813,.052,1.87,.042)
    body.box('Scarlet',8.432,0,1.965,.038,2.066,.035)
    body.panel('Chrome',0,8.50,8.535,[(-.145,1.68),(0,1.59),(.145,1.68),
                                       (.145,1.62),(0,1.525),(-.145,1.62)])
    # Recessed lower grille, steel bumper, skid strip and unnumbered plate.
    body.shell('Frame',(.38,7.82,8.445,1.05,.095),(.46,7.77,8.538,1.14,.113),
               (1.137,7.775,8.521,1.154,.115),(1.2,7.8,8.42,1.11,.12))
    body.shell('Scarlet',(.51,7.835,8.542,1.17,.13),(.665,7.835,8.575,1.174,.13))
    body.shell('Vermilion',(1.045,7.79,8.55,1.168,.135),(1.151,7.78,8.532,1.166,.13))
    body.panel('Seal',0,8.512,8.596,[(-.676,1.127),(.676,1.127),(.552,.544),(-.552,.544)])
    for i in range(4):
        body.box('Iron',8.598,0,.655+i*.115,.037,1.03+.051*i,.037)
    body.box('Aluminium',8.567,0,.474,.098,1.18,.058)
    body.box('Seal',8.606,0,.68,.042,.475,.175)
    body.box('Yellow',8.63,0,.68,.004,.432,.133)
    for s in (-1,1):
        body.box('Seal',8.541,s*.874,.864,.087,.444,.32)
        body.box('Chrome',8.591,s*.873,.855,.021,.399,.217)
        body.box('Shade',8.605,s*.873,.856,.014,.37,.19)
        for y in (.788,.91):
            body.tube('Lamp',(8.606,s*y,.86),(8.622,s*y,.86),.05,16)
        body.box('Lamp',8.615,s*.861,.951,.015,.321,.027)
        body.box('Amber',8.613,s*1.021,.859,.016,.045,.15)
        body.box('Lamp',8.555,s*.88,.592,.018,.182,.045)
        body.box('Seal',8.422,s*1.0,1.51,.046,.083,.29)
        for i in range(4):
            body.box('Scarlet',8.446,s*1.,1.405+i*.068,.021,.09,.02)
        side(body,s)
    body.box('Iron',6.5,0,.794,2.85,.84,.42)
    body.tube('Tyre',(6.584,-.93,.55),(6.584,.93,.55),.088)
    # Recess the fifth-wheel neck below the flatbed so it can swivel freely.
    for side_y in (-.394,.394):
        body.box('Frame',5.083,side_y,1.043,2.04,.144,.152)
        body.box('Iron',5.441,side_y,1.18,1.098,.166,.136)
    body.box('Iron',5.39,0,1.25,1.012,1.42,.044)
    for j in range(11):
        body.box('Aluminium',4.95+j*.087,0,1.28,.03,1.325,.025)
    body.box('Frame',4.593,0,1.326,.142,.596,.338)
    for i,finish in enumerate(('Yellow','Seal','Scarlet')):
        hose = [(4.61+.225*t, .17*(i-1)+.061*sin(t*4*pi),
                 1.43+.061*cos(t*4*pi)+.044*t) for t in (k/16 for k in range(97))]
        for start,end in zip(hose,hose[1:]):
            body.tube(finish,start,end,.018,6)
    body.box('Frame',5.961,0,1.645,.066,1.52,.595)
    body.box('Seal',5.999,0,2.67,.061,1.515,.59)
    body.box('Glass',5.958,0,2.675,.033,1.385,.51)
    for y in (-.62,-.31,0.,.31,.62):
        body.box('Scarlet',5.92,y,1.638,.019,.035,.525)


def side(body,s):
    def pane(finish,y0,y1,points):
        body.panel(finish,1,s*y0,s*y1,points)
    pane('Seal',1.16,1.176,[(6.52,2.11),(6.52,3.093),(8.033,3.093),
                            (8.193,2.135),(8.14,2.002),(7.285,2.002)])
    pane('Glass',1.175,1.183,[(6.584,2.168),(6.584,3.032),(7.798,3.032),
                              (7.895,2.057),(7.285,2.057)])
    pane('Shade',1.175,1.183,[(7.855,3.032),(7.987,3.032),(8.119,2.057),(7.95,2.057)])
    # Recessed door seams, two-tone belt and a low access handle.
    for x in (6.41,8.209):
        body.box('Scarlet',x,s*1.17,1.63,.022,.02,.762)
    body.box('Scarlet',6.41,s*1.17,2.61,.023,.02,1.206)
    body.box('Seal',6.674,s*1.178,1.873,.218,.034,.07)
    body.box('Chrome',6.666,s*1.198,1.888,.165,.015,.026)
    for z,h,finish in ((1.538,.102,'Ivory'),(1.448,.034,'Yellow')):
        pane(finish,1.164,1.172,[(6.122,z+.48),(6.122,z+.48+h),(7.23,z+h),
                                 (8.254,z+h),(8.254,z),(7.23,z)])
    for i in range(5):
        body.box('Scarlet',6.238,s*1.173,2.609+i*.088,.185,.026,.039)
    # Split mirror, upper and lower brackets, side indicator.
    for z in (2.285,2.942):
        body.tube('Seal',(8.006,s*1.12,z),(8.32,s*1.185,z),.027)
    body.box('Seal',8.317,s*1.179,2.608,.141,.127,.674)
    body.box('Vermilion',8.402,s*1.178,2.655,.043,.121,.496)
    for z,h in ((2.412,.17),(2.729,.388)):
        body.box('Chrome',8.243,s*1.178,z,.015,.111,h)
    body.box('Amber',8.426,s*1.177,2.485,.013,.11,.057)
    # The wheel physically steers under a separate flared arch.
    for j in range(16):
        t0,t1 = pi*j/16,pi*(j+1)/16
        def point(t,r):
            return 6.5844+r*cos(t),.55+r*sin(t)
        pane('Tyre',.69,1.203,[point(t0,.604),point(t0,.68),point(t1,.68),point(t1,.604)])
        pane('Scarlet',1.199,1.22,[point(t0,.642),point(t0,.68),point(t1,.68),point(t1,.642)])
    body.box('Tyre',5.941,s*.977,.374,.046,.4,.45)
    body.box('Vermilion',7.535,s*.923,.808,.54,.46,.746)
    body.box('Seal',7.532,s*1.155,.753,.483,.023,.623)
    for i in range(3):
        body.box('Aluminium',7.533,s*1.164,.464+.24*i,.471,.146,.044)
        for j in range(6):
            body.box('Tyre',7.355+j*.069,s*1.185,.489+.24*i,.027,.091,.008)
    # Side fuel tank, straps and toolbox behind the cab.
    body.tube('Aluminium',(3.88,s*.804,.761),(5.548,s*.804,.761),.333,24)
    for x in (3.979,4.56,5.43):
        body.tube('Frame',(x-.035,s*.804,.761),(x+.035,s*.804,.761),.345,24)
    body.box('Frame',5.708,s*.896,.75,.29,.481,.566)
    body.box('Aluminium',5.707,s*1.141,.836,.113,.02,.064)


def fittings(body,x,s):
    # Each cassette sits under its matching pair of deployable DeckLocks.
    # Pins and pull handles are recessed inside the original outer face.
    body.box('Frame',x,s*1.108,1.126,.255,.274,.076)
    body.box('Yellow',x,s*1.106,1.16,.244,.258,.012)
    body.box('Tyre',x,s*1.123,1.167,.21,.2,.006)
    body.box('Rail',x,s*1.185,.988,.237,.046,.19)
    body.tube('Aluminium',(x,s*1.186,.975),(x,s*1.22,.975),.054,12)
    body.tube('Yellow',(x,s*1.221,.975),(x,s*1.239,.975),.036,8)
    body.tube('Yellow',(x,s*1.231,.975),(x+.084,s*1.231,.872),.014)
    body.tube('Scarlet',(x+.062,s*1.231,.895),(x+.107,s*1.231,.84),.018)
    for dx in (-.096,.096):
        body.tube('Aluminium',(x+dx,s*.99,1.165),(x+dx,s*.99,1.176),.014,6)


def trailer(body):
    # DeckLocks sit at 1.181 m. Leave their bodies and mounting bolts
    # exposed above a recessed steel plate, even when the heads are stowed.
    x0 = -2.082043
    for i in range(10):
        x = x0+(i-4.5)*1.3
        body.box('Steel' if i%2 else 'Brushed',x,0,1.148,1.287,1.834,.014)
        # Keep cross members clear of the paired axles and fifth wheel.
        if -5.5<x<2.7:
            body.box('Frame',x-.64,0,1.015,.095,2.334,.162)
        for s in (-1,1):
            body.box('Iron',x,s*1.039,1.147,1.287,.217,.01)
            body.box('Iron',x,s*.672,1.155,1.287,.059,.004)
            for edge in (-.55,.55):
                body.tube('Aluminium',(x+edge,s*.672,1.155),(x+edge,s*.672,1.16),.017,6)
            # Triangular web stiffeners between transverse rails and side beams.
            xg = x-.64 if i else x-.48
            body.panel('Rail',1,s*1.16,s*1.187,[(xg-.137,1.073),(xg+.137,1.073),
                                                 (xg+.034,.916),(xg-.034,.916)])
    for s in (-1,1):
        body.box('Rail',x0,s*1.203,1.154,12.99,.092,.026)
        for station in ROWS:
            fittings(body,x0-station,s)
        body.box('Rail',-2.082,s*1.203,1.07,12.997,.086,.126)
        for i in range(26):
            body.box('Ivory' if i%2 else 'Stop',-8.335+.5*i,s*1.248,1.079,.458,.004,.061)
        for i in range(7):
            body.box('Amber',-8.181+2.*i,s*1.248,1.035,.087,.004,.036)
        for x in (-4.93,-2.34,.23,1.748):
            body.box('Frame',x,s*1.082,.78,.091,.111,.537)
        for z in (.52,.75):
            body.box('Aluminium',-1.589,s*1.152,z,6.86,.078,.09)
        # Tandem fender caps, side lips, mounting straps and outboard flaps.
        for axle in (-7.6156,-6.2156):
            body.box('Tyre',axle,s*.815,1.116,.68,.762,.022)
            for sign in (-1,1):
                outline = [(.315,1.127),(.613,.842),(.613,.752),(.28,1.096)]
                body.panel('Frame',1,s*.446,s*1.164,
                           [(axle+sign*x,z) for x,z in outline])
                body.tube('Iron',(axle+sign*.588,s*1.184,.812),
                          (axle+sign*.47,s*1.184,1.036),.021)
        for i in range(5):
            body.box('Iron',-8.236,s*.842,.42+i*.048,.078,.68,.018)
        body.box('Tyre',-8.245,s*.828,.407,.039,.737,.498)
        body.box('Frame',-8.541,s*.904,.815,.119,.626,.211)
        for j,color in enumerate(('Stop','Lamp','Amber')):
            body.box(color,-8.612,s*(.746+j*.162),.837,.023,.138,.113)
        body.box('Frame',-8.334,s*.667,.581,.136,.137,.714)
    body.box('Rail',-8.496,0,.321,.17,2.358,.15)
    body.box('Frame',-8.477,0,1.04,.19,2.41,.158)
    for s in (-1,1):
        body.box('Stop',-8.576,s*.834,1.038,.015,.674,.062)
        body.box('Ivory',-8.577,s*.298,1.038,.015,.331,.062)
        body.tube('Tyre',(-8.543,s*.508,.687),(-8.604,s*.508,.687),.075)
    for j in range(8):
        body.box('Stop' if j%2 else 'Ivory',-8.584,-.985+j*.28,.32,.012,.267,.076)
    body.box('Yellow',-8.607,0,.839,.025,.424,.135)


def build():
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageUpAxis(stage,UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage,1.)
    stage.SetDefaultPrim(UsdGeom.Xform.Define(stage,'/Truck').GetPrim())
    looks = paint(stage)
    for part,fn in (('Cab',cab),('Deck',trailer)):
        body = Bodywork()
        fn(body)
        body.write(stage,'/Truck/'+part,looks)
    if not stage.GetRootLayer().Export(OUTPUT.as_posix()):
        raise RuntimeError('Failed to export OTK bodywork')


if __name__=='__main__':
    build()
