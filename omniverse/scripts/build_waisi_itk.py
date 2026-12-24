"""Build the production yard tractor. +X forward, +Y driver's side, Z up."""
from math import cos, pi, sin, tau
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom
from port_mqtt_steering import FRONT, HITCH, REAR, TRACK
from port_mqtt_truck_slots import SEATS
from truck_deck_layout import RAISED, ROWS
from waisi_truck_parts import Bodywork, FINISH, paint

OUTPUT = Path(__file__).resolve().parents[1]/'assets/waisi_itk.usdc'
COLORS = {**FINISH, 'Gold': ('FFB51B',.31,.24), 'Ochre': ('DE7907',.34,.29),
          'Navy': ('17334D',.38,.39), 'Blue': ('166690',.36,.33),
          'Tire': ('24272B',.86,.04), 'Hub': ('CEDEE3',.32,.6)}
CENTER, HEIGHT = SEATS['ITK']
AXLE = FRONT['ITK']
DRIVE = HITCH['ITK']
HALF = TRACK['ITK']/2
TANDEM = (REAR['ITK']-.8, REAR['ITK']+.8)


def wheel(body,x,s,dual=False):
    # Radial profile of a tyre and its rolled steel rim, about local Y.
    def cylinder(color,y0,y1,r,n=24):
        body.tube(color,(x,s*y0,.53),(x,s*y1,.53),r,n)

    for y in ((HALF,.675) if dual else (HALF,)):
        profile = [(-.181,.415),(-.17,.48),(-.13,.528),(-.11,.53),
                   (.11,.53),(.13,.528),(.17,.48),(.181,.415)]
        body.loft('Tire',[[(x+r*cos(tau*j/32),s*y+d,.53-r*sin(tau*j/32))
                            for j in range(32)] for d,r in profile])
    cylinder('Tyre',1.228,1.235,.388,32)
    cylinder('Hub',1.235,1.247,.336,32)
    cylinder('Iron',1.247,1.25,.303,32)
    cylinder('Aluminium',1.25,1.261,.277,32)
    cylinder('Frame',1.26,1.272,.158)
    cylinder('Gold',1.272,1.294,.095)
    for j in range(10):
        for rad,depth,r,finish in ((.218,1.262,.038,'Seal'),(.132,1.282,.016,'Chrome')):
            t = tau*j/10
            u,v = x+rad*cos(t),.53+rad*sin(t)
            body.tube(finish,(u,s*(depth-.013),v),(u,s*depth,v),r,8)


def cab(body):
    # Compact left-side cab above the front axle. The right-hand service
    # pod is kept low for visibility into the working lane.
    body.shell('Navy',(1.126,5.316,7.412,1.14,.09),(1.24,5.32,7.459,1.196,.105),
               (1.43,5.35,7.44,1.197,.12))
    body.shell('Gold',(1.418,5.39,7.439,.777,.11),(1.99,5.39,7.435,.777,.11),
               (2.995,5.435,7.297,.777,.126),(3.116,5.47,7.25,.766,.13),center_y=.377)
    body.shell('Seal',(3.047,5.36,7.386,.838,.11),(3.119,5.36,7.39,.838,.105),center_y=.377)
    body.shell('Ivory',(3.11,5.35,7.416,.852,.11),(3.18,5.37,7.41,.852,.12),
               (3.225,5.43,7.322,.79,.119),center_y=.377)
    for x in (5.64,5.77,5.9,6.96,7.09):
        body.box('Ivory',x,.377,3.234,.045,1.27,.019)
    # Recessed windscreen with black rubber surround and upper tint.
    for mat,w,z0,z1,d in [('Seal',.715,1.816,3.033,.012),('Glass',.662,1.886,2.99,.027),
                          ('Shade',.66,2.881,2.99,.033)]:
        def fx(z):
            return 7.438-.135*(z-1.99)+d
        body.panel(mat,1,.377-w,.377+w,[(fx(z0)-.06,z0),(fx(z0),z0),
                                        (fx(z1),z1),(fx(z1)-.06,z1)])
    body.tube('Seal',(7.50,.427,1.848),(7.443,.74,2.16),.021)
    body.tube('Seal',(7.464,.96,2.064),(7.434,.116,2.227),.018)
    body.box('Navy',7.435,.38,1.667,.047,1.295,.235)
    for z in (1.585,1.648,1.711):
        body.box('Iron',7.464,.375,z,.017,1.17,.026)
    # Back window and two large side windows with quarter lights.
    body.box('Seal',5.39,.38,2.49,.071,1.23,.951)
    body.box('Shade',5.343,.38,2.49,.027,1.12,.844)
    for s in (-1,1):
        y = .377+s*.777
        for color,d,inset in [('Seal',.012,0.),('Glass',.023,.054)]:
            body.panel(color,1,y,y+s*d,[(5.545+inset,2.011+inset),(6.18,2.011+inset),
                      (6.39,1.856+inset),(7.29-inset,1.856+inset),
                      (7.133-inset,3.005-inset),(5.545+inset,3.005-inset)])
        body.box('Seal',6.165,y+s*.025,2.51,.061,.02,.973)
        body.box('Ochre',6.16,y+s*.016,1.717,.018,.011,.575)
        body.box('Navy',6.33,y+s*.026,1.745,.199,.037,.058)
        body.box('Chrome',6.34,y+s*.049,1.752,.139,.014,.016)
        body.box('Ivory',6.446,y+s*.009,1.542,1.809,.018,.084)
        body.box('Blue',6.446,y+s*.009,1.473,1.809,.018,.041)
        body.box('Amber',7.212,y+s*.018,1.639,.135,.029,.052)
    # Mirror stalks, work lamps, beacon and a shielded vertical exhaust.
    for y in (-1.181,1.181):
        for z in (2.272,2.788):
            body.tube('Seal',(7.04,max(-.326,min(y,1.12)),z+.08),(7.358,y,z),.021)
        body.box('Navy',7.35,y,2.53,.118,.176,.581)
        body.box('Chrome',7.285,y,2.53,.016,.142,.511)
        body.box('Gold',7.42,y,2.55,.028,.161,.303)
        body.box('Amber',7.437,y,2.445,.011,.158,.05)
    for y in (-.25,1.005):
        body.box('Iron',7.419,y,3.092,.093,.185,.089)
        body.box('Lamp',7.473,y,3.09,.021,.151,.057)
    body.tube('Seal',(5.622,.919,3.225),(5.622,.919,3.285),.119,20)
    body.tube('Amber',(5.622,.919,3.285),(5.622,.919,3.432),.092,20)
    body.tube('Yellow',(5.622,.919,3.337),(5.622,.919,3.373),.095,20)
    body.tube('Iron',(5.563,-.678,1.39),(5.563,-.678,3.28),.08,16)
    body.tube('Aluminium',(5.563,-.678,1.6),(5.563,-.678,2.81),.115,16)
    for i in range(11):
        z = 1.705+.096*i
        body.tube('Frame',(5.563,-.678,z),(5.563,-.678,z+.034),.118,16)
    body.shell('Gold',(1.42,5.77,7.42,.354,.068),(1.988,5.77,7.42,.354,.068),
               (2.065,5.806,7.345,.33,.081),center_y=-.794)
    body.box('Seal',7.428,-.794,1.732,.027,.538,.43)
    body.box('Navy',6.502,-1.155,1.717,1.135,.03,.357)
    for i in range(6):
        body.box('Steel',7.455,-.794,1.555+.065*i,.043,.50,.027)
        body.box('Iron',6.494,-1.178,1.574+.055*i,1.054,.027,.02)
    # Raised driver's access platform and anti-slip steps behind the arch.
    for i in range(3):
        x,z=5.75,.449+.262*i
        body.box('Frame',x,.948,z,.591,.528,.09)
        body.box('Yellow',x,1.229,z,.593,.045,.058)
        for j in range(6):
            body.box('Aluminium',5.54+.086*j,1.06,z+.053,.041,.266,.012)
    for x in (5.534,6.002):
        body.tube('Gold',(x,1.242,1.168),(x,1.242,1.994),.026)
        for z in (1.168,1.994):
            body.tube('Gold',(x,1.135,z),(x,1.242,z),.026)


def tractor(body):
    cab(body)
    for x in (AXLE,DRIVE):
        body.tube('Tyre',(x,-1.04,.53),(x,1.04,.53),.102)
    for s in (-1,1):
        wheel(body,DRIVE,s,True)
        body.box('Frame',4.793,s*.341,.75,5.28,.164,.341)
        body.box('Navy',4.424,s*.829,.75,1.876,.675,.613)
        for i in range(3):
            x=3.832+.589*i
            body.box('Blue',x,s*1.174,.756,.561,.03,.503)
            body.box('Chrome',x,s*1.204,.9,.139,.031,.032)
            body.box('Ivory',x,s*1.198,.586,.526,.012,.035)
        # Mudguards have a separate swept opening for the steering wheels.
        for axle in (AXLE,DRIVE):
            for j in range(14):
                t0,t1=pi*j/14,pi*(j+1)/14
                def at(t,r):
                    return axle+r*cos(t),.53+r*sin(t)
                body.panel('Navy',1,s*.617,s*1.257,
                           [at(t0,.582),at(t0,.648),at(t1,.648),at(t1,.582)])
            body.box('Tyre',axle-.618,s*1.,.372,.051,.476,.385)
        body.box('Navy',7.422,s*.897,.812,.176,.71,.658)
        body.box('Seal',7.52,s*.922,.914,.051,.557,.28)
        body.box('Lamp',7.558,s*.915,.962,.048,.388,.088)
        body.box('Amber',7.569,s*1.153,.924,.039,.055,.181)
        for y in (.811,.969):
            body.tube('Chrome',(7.519,s*y,.836),(7.558,s*y,.836),.061,12)
            body.tube('Lamp',(7.558,s*y,.836),(7.571,s*y,.836),.046,12)
        body.box('Gold',7.521,s*.919,.582,.144,.635,.181)
        for i in range(3):
            y=s*(.648+.209*i)
            body.panel('Seal',0,7.592,7.596,[(y,.496),(y+s*.097,.496),
                                             (y+s*.19,.667),(y+s*.093,.667)])
    body.box('Iron',7.41,0,.761,.209,1.27,.706)
    body.box('Seal',7.536,0,.789,.062,1.064,.51)
    for i in range(4):
        body.box('Frame',7.573,0,.613+i*.115,.042,1.017,.059)
    body.box('Aluminium',7.449,0,.432,.217,2.452,.084)
    # A second number board is readable from the lane-level camera.
    body.box('Aluminium',7.587,0,.769,.018,.669,.226)
    body.box('Navy',7.597,0,.769,.005,.647,.202)
    body.tube('Frame',(DRIVE,0,.86),(DRIVE,0,1.192),.354,28)
    body.tube('Steel',(DRIVE,0,1.192),(DRIVE,0,1.224),.47,28)


def chassis(body):
    # A skeletal gooseneck leaves daylight between the longitudinal I-beams.
    body.box('Iron',DRIVE,0,1.252,.926,1.04,.056)
    body.tube('Steel',(DRIVE,0,1.276),(DRIVE,0,1.315),.228,24)
    for i in range(6):
        x=DRIVE-.382+.153*i
        body.box('Steel',x,-.849,1.321,.088,.493,.029)
    for s in (-1,1):
        for xa,xb,z in ((-7.54,1.49,1.088),(1.49,4.666,1.228)):
            x=(xa+xb)/2
            body.box('Blue',x,s*.522,(z+1.34)*.5,xb-xa,.082,1.34-z)
            for h in (z,1.338):
                body.box('Navy',x,s*.522,h,xb-xa,.224,.039)
        for x in TANDEM:
            wheel(body,x,s,True)
            body.box('Navy',x,s*.875,1.109,1.294,.815,.055)
            body.box('Frame',x,s*.453,.819,.374,.148,.548)
        body.box('Tyre',-7.349,s*.899,.491,.065,.723,.823)
        for x in (-4.165,-1.47,.932):
            body.box('Frame',x,s*.883,.833,.115,.105,.805)
        for z in (.49,.737):
            body.box('Aluminium',-1.57,s*.96,z,5.433,.08,.104)
            for j in range(5):
                body.box('Navy',-3.755+j*1.09,s*1.008,z,.984,.021,.048)
        # Narrow continuous rubbing strips, reflective tape and side lamps.
        body.box('Blue',CENTER,s*1.238,1.286,12.167,.077,.134)
        for j in range(24):
            body.box('Ivory' if j%2 else 'Stop',CENTER-5.75+j*.5,s*1.281,1.296,.451,.016,.052)
        for j in range(7):
            body.box('Amber',CENTER-5.81+j*1.939,s*1.284,1.239,.097,.027,.046)
        for station in ROWS:
            x=CENTER-station
            body.box('Navy',x,s*.88,1.278,.208,.658,.145)
            body.box('Gold',x,s*1.117,1.336,.243,.267,.034)
            body.tube('Yellow',(x,s*1.205,1.197),(x,s*1.269,1.197),.039)
            body.tube('Scarlet',(x,s*1.26,1.19),(x+.084,s*1.26,1.103),.021)
        for x in (-6.014,-3.067,.186,1.933,3.27):
            body.box('Blue',x,s*.882,1.285,.107,.69,.127)
            body.panel('Iron',1,s*1.18,s*1.202,[(x-.226,1.299),(x+.226,1.299),(x,1.163)])
        body.box('Frame',-7.481,s*.85,.882,.197,.764,.268)
        for j,finish in enumerate(('Stop','Stop','Lamp','Amber')):
            y=s*(.598+j*.17)
            body.tube(finish,(-7.578,y,.891),(-7.599,y,.891),.071,12)
        body.box('Iron',-7.342,s*.564,.693,.122,.106,.673)
    for x in TANDEM:
        body.tube('Seal',(x,-1.105,.53),(x,1.105,.53),.096)
    for x in (-7.437,-5.9,-4.358,-2.982,-1.43,.131,1.632,3.19,4.551):
        body.box('Navy',x,0,1.286,.163,1.108,.136)
    body.box('Navy',-7.453,0,1.172,.212,2.523,.122)
    body.box('Gold',-7.471,0,.365,.132,2.435,.131)
    for j in range(6):
        body.box('Tyre',-7.541,j*.405-1.009,.367,.017,.191,.091)


def build():
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageUpAxis(stage,UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage,1.)
    root = UsdGeom.Xform.Define(stage,'/Truck').GetPrim()
    stage.SetDefaultPrim(root)
    looks = paint(stage,COLORS)
    for name in ('Cab','Deck','LeftWheel','RightWheel'):
        body = Bodywork()
        if name=='Cab':
            tractor(body)
        elif name=='Deck':
            chassis(body)
        else:
            wheel(body,AXLE,1 if name=='LeftWheel' else -1)
        body.write(stage,'/Truck/'+name,looks)
    # Keep the same local datum as the handoff code. Each shared lock pair
    # faces -Y; the truck faces +X. Select the configuration per instance.
    locks = UsdGeom.Xform.Define(stage,'/Truck/Body/DeckLocks')
    locks.AddTranslateOp().Set(Gf.Vec3d(CENTER,0.,HEIGHT))
    locks.AddRotateZOp().Set(90.)
    variants = root.GetVariantSets().AddVariantSet('deckLocks')
    fittings = (OUTPUT.parents[1]/'scenes/waisi_vehicle_fittings.usdc').as_posix()
    for name,active in RAISED.items():
        variants.AddVariant(name)
        variants.SetVariantSelection(name)
        with variants.GetVariantEditContext():
            labels = ('Front','Rear') if len(active)==2 else ('Front','FrontInner','RearInner','Rear')
            raised = dict(zip(active,labels))
            for j,station in enumerate(ROWS):
                label = raised.get(j,f'Stowed/Row{j+1}')
                part = UsdGeom.Xform.Define(stage,locks.GetPath().AppendPath(label))
                variant = 'Pair' if j in raised else 'StowedPair'
                part.GetPrim().GetReferences().AddReference(fittings,'/DeckLockAssets/'+variant)
                part.AddTranslateOp().Set(Gf.Vec3d(0.,station,0.))
    variants.SetVariantSelection('ISO40')
    # Resolve the source when composing in memory, store only a relative link.
    result = Sdf.Layer.CreateAnonymous()
    result.TransferContent(stage.GetRootLayer())
    result.UpdateExternalReference(fittings,'../scenes/waisi_vehicle_fittings.usdc')
    if not result.Export(OUTPUT.as_posix()):
        raise RuntimeError('Failed to export ITK geometry')


if __name__=='__main__':
    build()
