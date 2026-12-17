"""Open and closed box bodies, with the same door tooling as the Waisi fleet."""
import numpy as np

from waisi_container_doors import door_geometry
from . import flat_rack, paint, reefer, tank
from .geometry import Model, linear

# Exterior, rolled sections, highlights and printed type suffix.
PALETTES = {
    'dry':       ('255C86', '174469', '377DA0', 'G1'),
    'reefer':    ('F0F1EB', 'CCD3D1', 'F8F8F3', 'R1'),
    'dangerous': ('B33C2C', '872925', 'CA4B30', 'G1'),
    'open_top':  ('E77C2F', 'B65421', 'F69A3F', 'U1'),
}
CASTING_LENGTH = .178


def corrugation(m, color, span, count, side=0):
    """Single folded panel. Back of the same sheet is visible through the open top."""
    profile = [(0.,0.),(.35,0.),(.51,.044),(.84,.044)]
    fold = [(-span/2 + span*(i+u)/count, d) for i in range(count) for u,d in profile]
    fold.append((span/2,0.))
    points, faces = [], []
    for pos, depth in fold:
        for z in (.17,2.42):
            if side:
                points.append((side*(1.198-depth), pos, z))
            else:
                points.append((pos,m.end-.052-depth,z))
        i = len(points)-4
        if i >= 0:
            face = (i,i+2,i+3,i+1)
            faces.append(face if side==1 else face[::-1])
    m.mesh('FoldedSheet',color,points,faces)


def underframe(m, rail, bright, opened):
    # Leave actual through pockets in the short chassis.
    # End each longitudinal beam flush with the 178 mm casting. Extending
    # even into the rear wall can expose the beam through the underside.
    limit = m.end - CASTING_LENGTH
    stops = [(-limit, limit)]
    if m.feet == 20:
        stops = [(-limit,-1.172),(-.878,.878),(1.172,limit)]
        for y in (-1.025,1.025):
            for sign in (-1,1):
                m.box('ForkTunnels','292F30',(0,y+sign*.145,.113),(2.391,.009,.13))
                m.box('ForkTunnels','434C4C',(0,y,.113+sign*.06),(2.391,.286,.012))
                for x in (-1.2,1.2):
                    m.box('ForkTunnels',bright,(x,y+sign*.154,.112),(.022,.034,.17),.003)
                    m.box('ForkTunnels',bright,(x,y,.112+sign*.074),(.022,.29,.022),.003)
    for s in (-1,1):
        x = s*1.15
        for lo,hi in stops:
            m.box('Chassis',rail,(x,(lo+hi)/2,.112),(.114,hi-lo,.182),.006)
        for z in (.034,.189):
            m.box('Chassis',rail,(x,0,z),(.12,2*limit,.034),.004)
    for y in np.linspace(-m.end+.22,m.end-.22,m.feet//2+3):
        if m.feet==40 or abs(abs(y)-1.025)>.205:
            m.box('Chassis','383E42',(0,y,.098),(2.212,.097,.125),.004)
    m.box('Base','453D34',(0,0,.171),(2.311,m.length-.242,.05))
    if opened:
        for s in (-1,1):
            m.box('KickPlates',rail,(s*1.152,0,.21),(.094,m.length-.286,.101),.004)
        for i in range(12):
            x = (i-5.5)*.193
            wood = ('98623D','B17F51','B88257','AF7949','C78E58')[i%5]
            m.box('Deck',wood,(x,0,.211),(.192,m.length-.27,.033),.003)
            for y in (-m.end+.23,0,m.end-.23):
                m.rod('DeckBolts','604F3A',(x,y,.227),(x,y,.229),.011,8)


def insulated(m, s, color):
    x = s*1.153
    m.box('Insulation',color,(x,0,1.286),(.088,m.length-.298,2.206),.008)
    for y in np.linspace(-m.end+.31,m.end-.31,m.feet//2):
        m.box('Insulation','D8DCD6',(s*1.198,y,1.286),(.004,.008,2.17))
    for z,h,tint in ((.365,.125,'15587D'),(.474,.045,'1D9FB7')):
        m.box('Livery',tint,(s*1.201,0,z),(.009,m.length-.366,h),.003)
    right = (0,s,0)
    paint.snowflake(m, (s,0,0), (s*1.208,-s*1.253,1.526),right,.461,'178FAB')
    label = paint.Plane(m,'ColdChain',(s*1.203,s*.482,1.527),right)
    paint.reefer_wordmark(label)
    label.label('COLD CHAIN',-.49,-.418,.159,'157D95')


def box_body(m, kind, number):
    color, rail, bright, suffix = PALETTES[kind]
    cold, opened = kind=='reefer', kind=='open_top'
    underframe(m,rail,bright,opened)
    m.colored('Doors', *door_geometry(m.end,linear(color)))
    paint.door(m,number,('22' if m.feet==20 else '42')+suffix,cold)
    for s in (-1,1):
        # Corner posts and end rails meet the open apertures of the fittings.
        for end in (-1,1):
            y = end*(m.end-(.091 if end>0 else .117))
            m.box('Posts',rail,(s*1.135,y,1.297),
                  (.149,.171 if end>0 else .123,2.362),.009)
            m.box('Posts',color,(s*1.212,y,1.297),(.011,.079,2.315),.004)
        m.box('CantRails',rail,(s*1.156,0,2.451),(.111,m.length-.343,.209),.008)
        m.box('CantRails',bright,(s*1.164,0,2.541),(.101,m.length-.354,.041),.005)
        if cold:
            insulated(m,s,color)
        else:
            corrugation(m,color,m.length-.331,20 if m.feet==20 else 41,s)
        if opened:
            m.box('Coaming',bright,(s*1.112,0,2.543),(.076,m.length-2*CASTING_LENGTH,.056),.007)
            for y in np.linspace(-m.end+.38,m.end-.38,m.feet//2+1):
                m.ring('Lashing','63625B',(s*1.199,y,2.287),(1,0,0),.041,.009,16)
                m.box('Lashing','646461',(s*1.196,y,2.33),(.034,.039,.06),.003)
                m.ring('DeckEyes','63625B',(s*1.128,y,.272),(1,0,0),.04,.009,16)
                m.box('DeckEyes',rail,(s*1.136,y,.246),(.062,.065,.041),.004)
    for z in (.081,2.51):
        m.box('EndRails',rail,(0,m.end-.085,z),(2.138,.152,.151),.006)
    if cold:
        reefer.build(m)
    else:
        corrugation(m,color,2.26,8)
        # Lower & upper folded hems close the gap to the end corrugation.
        for z in (.171,2.418):
            m.box('EndRails',rail,(0,m.end-.087,z),(2.217,.119,.061),.005)
    if opened:
        m.box('RemovableHeader',color,(0,-m.end+.127,2.563),(2.102,.204,.045),.005)
        roof = (0,-m.end+.127,2.588)
    else:
        # The sheet spans the end rails only between the two castings.
        m.box('TopSheet',color,(0,0,2.503),(2.272,m.length-2*CASTING_LENGTH,.084),.004)
        for side in (-1, 1):
            m.box('TopSheet',color,(0,side*(m.end-.144),2.503),(2.114,.074,.084),.004)
        for y in np.linspace(-m.end+.959,m.end-.38,14 if m.feet==20 else 31):
            m.box('TopSheet',color,(0,y,2.553),(2.114,.123,.047),.019)
        roof = (0,-m.end+(.6 if m.feet==20 else .78),2.548)
    paint.id_line(m,number,roof,up=paint.ALONG,dark=cold)
    paint.id_line(m,number,(1.214,m.end-1.04,2.438),paint.ALONG,dark=cold)
    m.box('NumberBand',color,(-1.187,-m.end+.488,1.564),(.029,.155,1.555),.004)
    paint.id_line(m,number,(-1.204,-m.end+.488,1.564),(0,-1,0),dark=cold,vertical=True)
    if kind=='dangerous':
        paint.hazard(m)


def build(kind, feet, number):
    m = Model(feet)
    if kind=='tank':
        if feet != 20:
            raise ValueError('Tank uses the 20 ft frame')
        tank.build(m)
        paint.id_line(m,number,(.565,-2.886,1.955),dark=True)
        paint.id_line(m,number,(0,-2.53,2.537),up=paint.ALONG,dark=True)
        for s in (-1,1):
            paint.id_line(m,number,(s*1.174,-2.245,2.289),(0,s,0),dark=True)
    elif kind=='flat_rack':
        flat_rack.build(m)
        paint.id_line(m,number,(0,-m.end+.002,2.487))
        paint.id_line(m,number,(0,-m.end+.089,2.582),up=paint.ALONG)
        for s in (-1,1):
            paint.id_line(m,number,(s*1.202,-m.end+.977,.226),(0,s,0))
    else:
        box_body(m,kind,number)
    m.fittings()
    return m
