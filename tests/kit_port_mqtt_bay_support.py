"""Session-only regression for a single bow cell and seven long fore bays."""
from pxr import Gf, Sdf, Usd, UsdGeom

from kit_port_mqtt_vessels import ROOT, ship, slot
from port_mqtt_layer import Layer, device_path
from port_mqtt_vessels import C, S, ANGLE, HALF_LENGTH, vessel_session


def fixture():
    row = ship('TEST',-144.,771.,169.,27.2,'R')
    row['info'].update(scheduleId='1',cranes=['H104','H105'],vslDeckmaxrows=11,
                       vslDeckmaxtiers=9,vslHatchmaxtiers=5)
    row['structure'] = [dict(bayNo=i,vesselRowDTOs=[
        dict(rowNo=r,tierNum=13,vesselHNum=5 if i<31 else 0)
        for r in range(7 if i==1 else 9 if i<31 else 11)]) for i in range(1,36,2)]
    row['slots'] = [slot(bay,r,t) for bay in (4,8,12,16,20,24,28,31,33,35)
                    for r in range(9) for t in (82,84,86,88)]
    row['slots'] += [slot(24,2,t) for t in (2,4,6,8)]
    return row


def verify(row=None):
    root = Sdf.Layer.FindOrOpen((ROOT/'omniverse/scenes/waisi.usda').as_posix())
    stage = Usd.Stage.Open(root,vessel_session())
    layer = Layer(stage,smooth=True,high_rate=True)
    vessel = row or fixture()
    now = 1000.
    layer.apply([vessel],now)
    deck = layer.vessels.cache[device_path(vessel)]
    assert deck.fit.between==(29,31)
    assert deck.centers[28]<deck.bridge_y<deck.centers[31]
    assert set(range(4,29,4)) <= deck.pairs and 26 not in deck.pairs
    assert abs(deck.centers[27]+deck.centers[29]-2*deck.centers[28])<1.e-6
    def inst(child):
        return UsdGeom.PointInstancer.Get(stage,deck.path+child)
    covers = inst('/Body/Hatches')
    stock = inst('/Containers')
    labels = stage.GetPrimAtPath(deck.path+'/Body/LiveBayNumbers')
    numbers = list(labels.GetAttribute('smartPort:bays').Get())
    assert numbers == [1,4,8,12,16,20,24,28,31,33,35], numbers
    enamel = UsdGeom.Mesh.Get(stage,deck.path+'/Body/CAD/MarineDetails/Geometry/Enamel')
    ids = enamel.GetFaceVertexIndicesAttr().Get()
    points = enamel.GetPointsAttr().Get()
    assert len(enamel.GetDisplayColorAttr().Get())==len(enamel.GetFaceVertexCountsAttr().Get())
    assert not any(abs(abs(x)-20.277-(z-7.49)*.03037)<.0001 and abs(z-7.49)<.41
                   for x,y,z in (points[i] for i in ids))

    def check_support():
        # Read actual instancer geometry. Do not use the support index under test.
        hidden = set(covers.GetInvisibleIdsAttr().Get() or ())
        cut = set(stock.GetInvisibleIdsAttr().Get() or ())
        scale = UsdGeom.Xformable(covers.GetPrim().GetParent()).GetLocalTransformation()
        plates = []
        for i,p,s in zip(covers.GetIdsAttr().Get(),covers.GetPositionsAttr().Get(),covers.GetScalesAttr().Get()):
            if i not in hidden:
                cx,cy,_ = scale.Transform(Gf.Vec3d(p))
                w,l,_ = scale.TransformDir(Gf.Vec3d(s))
                plates.append((cx,cy,w/2,l/2))
        checked = 0
        for code,p in zip(stock.GetIdsAttr().Get(),stock.GetPositionsAttr().Get()):
            size = deck.boxes[code][3]
            if code in cut or size!=40:
                continue
            for end in (-1,1):
                for side in (-1,1):
                    x = p[0]+side*1.13
                    y = p[1]+end*(HALF_LENGTH[size]-.104)
                    assert any(abs(x-cx)<w and abs(y-cy)<l for cx,cy,w,l in plates), (code,x,y)
                    checked += 1
        assert checked>0
        return checked

    total = check_support()
    box = deck.boxes[280082]
    footprint = box[0],box[1],box[3]
    deck.record_hatch(footprint,dict(name='H105',plc=dict(received=999000)),'entry')
    assert deck.counts['protectedPanels']==2 and not covers.GetInvisibleIdsAttr().Get()
    assert check_support()==total
    deck.opening('H105',footprint)
    assert len(covers.GetInvisibleIdsAttr().Get())==2
    assert 280082 in stock.GetInvisibleIdsAttr().Get() and 240082 not in stock.GetInvisibleIdsAttr().Get()
    assert check_support()<total
    deck.opening('H105',None)
    assert check_support()==total
    print('Deck/hold, verified 40 ft corners, labels:',len(deck.boxes),len(deck.below),total,numbers)

    def sample(crane,u,v,size,z,lock,landed):
        nonlocal now
        now += .4
        stamp = int(now*1000)
        wx = vessel['x']+deck.c*(deck.origin-v)-deck.s*u
        wy = vessel['y']+deck.s*(deck.origin-v)+deck.c*u
        station = C*wx+S*wy+.1228
        reading = C*wy-S*wx-754.175+31.7
        row = dict(kind='qc',name=crane,model='QC',good=True,site='quay',
                   x=C*station-S*754.175,y=S*station+C*754.175,yaw=ANGLE,
                   info=dict(positionReceived=stamp),plc=dict(received=stamp,values=dict(
                   SOP_MTROLLEYPOS=reading,SOP_MHOISTPOS=z*1000,SOP_MHSPREADERSIZESEA=size,
                   SOP_MHSPREADERLOCKSEA=lock,SOP_MHSPREADERLANDEDSEA=int(landed))))
        layer.animate(now)
        layer.apply([vessel,row],now)
        assert not layer.failed_rigs
        rig = layer.rigs['qc',crane]
        motion = row['motion']
        assert abs(motion['encoder_m']-reading)<.0001 and rig.suspension_error_mm()<.01
        tip = UsdGeom.XformCache().GetLocalToWorldTransform(rig.hoist).Transform(Gf.Vec3d(0.,0.,-.05))
        bay = motion['bay_guide']['bay']
        assert abs(deck.local(tip[0],tip[1])[1]-deck.centers[bay])<.001, (tip,motion)
        return motion

    for z,lock in ((12.91,2),(7.09,2),(7.09,1),(10.42,1)):
        m = sample('H104',-4.62,136.34,20,z,lock,z==7.09)
        assert m['bay_guide']['bay']==31
    for z,lock in ((19.575,1),(4.,1),(-7.677,1),(-7.677,2),(-2.856,2),(-2.09,2),(.328,2)):
        m = sample('H105',3.25,94.14,40,z,lock,z==-7.677)
        assert m['bay_guide']['bay']==24
        if lock==2:
            assert not m.get('alignment') and not m['load_slots']
        check_support()
    assert not any(h['bay']==26 for h in deck.counts['hatches'])
    print('H104 bay 31 and H105 bay 24: actual contact and upper suspension within 1 mm')
    layer.close()
    assert not root.dirty


if __name__=='__main__':
    verify()
