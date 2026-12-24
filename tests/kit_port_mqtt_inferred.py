"""Offline visual-only interchanges, no MQTT, control channel or real identities."""
from pxr import Usd, Sdf, UsdGeom, UsdShade, Gf

from kit_port_mqtt_vessels import ROOT
from port_mqtt_layer import Layer, monitor_key
from port_mqtt_vessels import vessel_session


def verify():
    root = Sdf.Layer.FindOrOpen((ROOT/'omniverse/scenes/waisi.usda').as_posix())
    stage = Usd.Stage.Open(root,vessel_session())
    layer = Layer(stage,smooth=True)
    from port_mqtt_quay import AXIS
    a,b = AXIS
    from port_mqtt_truck_slots import SEATS
    from truck_deck_layout import SHORT_SLOT_OFFSET
    rtg = dict(kind='rtg',model='RTG',name='H242',good=True,x=102.995,y=178.238,
               yaw=327.91011530636206,site='Yard_24',slot='2462',alignedBay=62)
    qc = dict(kind='qc',name='H105',model='QC',good=True,site='quay',x=40*a-754.175*b,
              y=40*b+754.175*a,yaw=331.6017)
    stamp = 100000
    inferred = layer.inferred

    def sample(which,*,trolley=None,height=4.06,landed=True,closed=True,working=True):
        is_qc = which is qc
        if is_qc:
            values = dict(SOP_MHSPREADERLOCKSEA=1 if closed else 2,SOP_MHSPREADERSIZESEA=20,
                          SOP_MHSPREADERLANDEDSEA=int(landed),SOP_MHOISTPOS=height*1000,
                          SOP_MTROLLEYPOS=31.7+747.385-754.175 if trolley is None else trolley)
        else:
            values = dict(ADDR_MTROLLEYPOS=46 if trolley is None else trolley,ADDR_MHOISTPOS=height*100,
                          ADDR_MH_SPR_LOCK_SEA=2 if closed else 1,ADDR_MH_SPR_SIZE_SEA=2,
                          ADDR_MH_SPR_LANDED_SEA=1 if landed else 2)
        return dict(which,info=dict(sosWorkStatus='1' if working else '0',mgRunning=0,positionReceived=stamp),
                    plc=dict(received=stamp,values=values))

    def run(rows,tasks=None,advance=400):
        nonlocal stamp
        layer.animate(stamp/1000)
        layer.apply(rows,stamp/1000,tasks or {})
        assert not layer.failed_rigs
        stamp += advance

    def job(crane,truck='X1',size='20',model='ITK'):
        return dict(model=crane['model'],state='active',updated=stamp,count=1,
                    items=[dict(stage='执行中',truck=truck,truckModel=model,size=size,deckSlot='rear')])

    def check(key,model):
        assert list(inferred.shown)==[key] and inferred.shown[key][0]==model
        path = inferred.path(key)
        shell = stage.GetPrimAtPath(path)
        assert shell.GetAttribute('smartPort:inferred').Get() and shell.GetChild('Illustration').IsInstance()
        part = next(p for p in Usd.PrimRange(shell,Usd.TraverseInstanceProxies()) if p.IsA(UsdGeom.Mesh))
        mat = UsdShade.MaterialBindingAPI(part).ComputeBoundMaterial()[0]
        assert mat and mat.GetPath()==inferred.material.GetPath()
        opacity = mat.GetPrim().GetChild('Preview').GetAttribute('inputs:opacity').Get()
        assert abs(opacity-.32)<.001
        assert monitor_key(stage,str(part.GetPath()))==key
        assert all(k[0]!='vehicle' or k in layer.hidden for k in layer.objects)
        assert not layer.trucks.loads and not layer.trucks.claims
        return shell

    # A repeated PLC message and a busy crane are not independent evidence.
    one = sample(rtg)
    run([one])
    run([one])
    assert not inferred.shown and 'rtg/H242' in inferred.requests
    second = sample(rtg)
    run([second])
    check('rtg/H242','ITK')
    assert second['motion']['inferred_truck']['basis']=='landed'
    assert not second['motion'].get('deck_vehicle')
    # A real truck arriving at this location immediately takes precedence.
    truck = dict(kind='vehicle',model='ITK',name='X1',good=True,x=97.852,y=171.852,
                 yaw=147.89,in_yard=True,info=dict(positionReceived=stamp,vehicleSpeed=0.))
    run([sample(rtg),truck])
    assert not inferred.shown and not stage.GetPrimAtPath(inferred.path('rtg/H242'))
    run([])
    for _ in range(3):
        run([sample(rtg,trolley=1503),sample(qc,trolley=59)])
        assert not inferred.shown
    for _ in range(3):
        run([sample(rtg,height=10.,landed=False),sample(qc,height=11.,landed=False)])
        assert not inferred.shown
    # A unique crane task names an absent vehicle. The selected rear
    # position must coincide with the QC contact, including in reverse.
    q = sample(qc,height=4.03)
    run([q],{'qc/H105':job(qc)})
    shell = check('qc/H105','ITK')
    assert q['motion']['inferred_truck']['named'] and not q['motion'].get('deck_vehicle')
    frame = UsdGeom.XformCache().GetLocalToWorldTransform(shell)
    deck = frame.Transform(Gf.Vec3d(SEATS['ITK'][0]-SHORT_SLOT_OFFSET,0.,0.))
    assert abs(deck[0]-q['motion']['contact_x'])<.01 and abs(deck[1]-q['motion']['contact_y'])<.01
    # No clone if the named truck already has a position elsewhere.
    run([sample(qc),dict(truck,info=dict(positionReceived=stamp,vehicleSpeed=2.))],
        {'qc/H105':job(qc)})
    assert not inferred.shown
    run([sample(qc),sample(rtg)],{'qc/H105':job(qc),'rtg/H242':job(rtg,size='40')})
    assert not inferred.shown
    run([])
    stale = sample(qc)
    run([stale],{'qc/H105':job(qc)},advance=3100)
    check('qc/H105','ITK')
    run([stale])
    assert not inferred.shown
    run([])
    layer.close()
    assert not root.dirty
    print('Inferred RTG / QC: real CAD, transparent binding, debounce, rear locks, duplicates and expiry passed')


if __name__=='__main__':
    verify()
