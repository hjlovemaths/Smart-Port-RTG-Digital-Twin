"""Replay a low H105 lift with and without a usable ship structure, offline."""
from pxr import Gf, Sdf, Usd, UsdGeom

from kit_port_mqtt_vessels import ROOT, ship, slot
from port_mqtt_layer import Layer, device_path
from port_mqtt_vessels import C, S, FRONT, vessel_session


def replay():
    root = Sdf.Layer.FindOrOpen((ROOT/'omniverse/scenes/waisi.usda').as_posix())
    stage = Usd.Stage.Open(root, vessel_session())
    layer = Layer(stage, smooth=True)
    base = ship('TEST', -346., 770.78, 158.36, 22.5)
    base['info'].update(scheduleId='1',cranes=['H105'],vslDeckmaxtiers=5,vslDeckmaxrows=9)
    base['slots'] = [slot(21,1,82)]
    base['plannedSlots'] = [dict(slot(b,r,t),crane='H105') for b,r,t in [(26,4,86),(30,1,82)]]
    along = -346.+100.493-158.36*120/248
    qc = dict(kind='qc',model='QC',name='H105',good=True,yaw=331.6,
              x=C*along-S*754.175, y=S*along+C*754.175)
    encoder = FRONT+2+22.5/2-754.175+31.7-6.275
    stamp = 1000000

    def frame(lock=1, fresh=True, offset=0.):
        nonlocal stamp
        stamp += 500
        if fresh:
            base['info'].update(tasksUpdated=stamp,liftHints={'H105':dict(slot='260486',type='LOAD',size=40)})
        plc = dict(received=stamp, values=dict(
            SOP_MTROLLEYPOS=encoder,SOP_MHOISTPOS=10667,SOP_MHSPREADERLOCKSEA=lock,
            SOP_MHSPREADERLANDEDSEA=0,SOP_MHSPREADERSIZESEA=40)) if lock else None
        row = layer.survey.register(dict(qc,x=qc['x']+C*offset,y=qc['y']+S*offset,
                                         info=dict(positionReceived=stamp),plc=plc))
        layer.animate(stamp/1000)
        layer.apply([base,row],stamp/1000)
        assert not layer.failed_rigs
        assert row['motion']['state']==('live' if lock else 'held'), row['motion']
        return row['motion']

    # With no structure the same contact would hit the old radar/antenna.
    m = frame()
    deck = layer.vessels.cache[device_path(base)]
    assert not deck.fit and m['hoist_m']==10.667
    assert m.get('bridge_guard') and m['load_count']==1, (deck.local(m['contact_x'],m['contact_y']),m)
    guard = m['bridge_guard']
    assert m['display_z']>=guard['minimum'] and not deck.hidden
    box = next(iter(layer.stacks.held.values()))[0].GetAttr().GetPrim()
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(),['default','render']).ComputeWorldBound(box)
    assert bounds.ComputeAlignedRange().GetMin()[2] >= guard['top']+.199
    assert frame(None)['display_z']==m['display_z']
    release = frame(2)['last_release']
    assert release['kind']=='unmatched' and release['obstruction'] and not release['slots']
    assert not deck.placed and not deck.openings

    # A new call has 16 hold bays, followed by two deck-only bays.
    base['info']['scheduleId'] = '2'
    base['structure'] = [dict(bayNo=i,vesselRowDTOs=[
        dict(rowNo=r,tierNum=9 if i<33 else 4,vesselHNum=5 if i<33 else 0)
        for r in range(9)]) for i in range(1,36,2)]
    for _ in range(4):
        m = frame()
    deck = layer.vessels.cache[device_path(base)]
    assert not m.get('bridge_guard') and deck.fit.between==(31,33)
    u,v = deck.local(m['contact_x'],m['contact_y'])
    assert abs(v-deck.centers[26])<.65 and 26 in deck.fit.fitted, (u,v,deck.fit.fitted,deck.centers)
    assert 127 < deck.bridge_y < 128 and not deck.bridge_at(u,v,40)
    # Check the actual instanced roof and batched accessories, not just metadata.
    cad = deck.path+'/Body/CAD'
    roof = stage.GetPrimAtPath(cad+'/Bridge/BridgeRoof')
    world = UsdGeom.XformCache().GetLocalToWorldTransform(roof).Transform(Gf.Vec3d(0))
    assert abs(deck.local(world[0],world[1])[1]-deck.bridge_y)<1
    pts = UsdGeom.Mesh.Get(stage,cad+'/MarineDetails/Geometry/Enamel').GetPointsAttr().Get()
    high = [y*158.36/248 for x,y,z in pts if z>24]
    assert high and max(abs(y-deck.bridge_y) for y in high)<5

    boxes = stage.GetPrimAtPath(deck.path+'/Containers')
    for mode,normal,active in [('all',1,1),('active',0,1),('off',0,0),('all',1,1)]:
        layer.vessels.plan_mode = mode
        frame()
        assert base['info']['planRendered']==normal+active and base['info']['activePlans']==active
        for child,count,opacity in [('PlannedLoads',normal,.32),('ActiveLoads',active,.90)]:
            prim = stage.GetPrimAtPath(deck.path+'/'+child)
            assert bool(prim)==bool(count)
            if prim:
                assert abs(prim.GetAttribute('primvars:displayOpacity').Get()[0]-opacity)<.001
        assert boxes and list(deck.boxes)==[210182] and not deck.hidden
    base['info']['tasksUpdated'] -= 91000
    frame(fresh=False)
    assert base['info']['activePlans']==0 and base['info']['planRendered']==2
    assert not stage.GetPrimAtPath(deck.path+'/ActiveLoads')
    # Only the gantry moves during a PLC gap. The suspended box and CAD
    # must rise together when they enter the relocated bridge footprint.
    offset = deck.bridge_y-v
    held = frame(None,fresh=False,offset=offset)
    assert held['display_z']>m['display_z'] and held['bridge_guard']['ship']=='TEST', held
    tool = layer.rigs['qc','H105'].hoist
    xyz = UsdGeom.XformCache().GetLocalToWorldTransform(tool).Transform(Gf.Vec3d(0,0,-.05))
    assert Gf.IsClose(xyz,Gf.Vec3d(held['contact_x'],held['contact_y'],held['display_z']),.001)
    box = next(iter(layer.stacks.held.values()))[0].GetAttr().GetPrim()
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(),['default','render']).ComputeWorldBound(box)
    assert bounds.ComputeAlignedRange().GetMin()[2] >= held['bridge_guard']['top']+.199
    again = frame(None,fresh=False,offset=offset)
    assert again['display_z']==held['display_z'] and again['bridge_guard']==held['bridge_guard']
    assert len(layer.stacks.held)==1 and not deck.hidden
    layer.close()
    assert not root.dirty
    print('H105: fallback clearance, release, bridge geometry, bay fit and plan modes passed')


if __name__ == '__main__':
    replay()
