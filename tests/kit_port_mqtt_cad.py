"""Run with the Kit USD Python libraries on PATH. No broker or renderer needed."""
import sys
from pathlib import Path
from types import SimpleNamespace

from pxr import Gf, Tf, Usd, UsdGeom, UsdShade

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'omniverse/scripts'), str(ROOT / 'services')]
from port_mqtt_layer import Layer, ROOT as MONITOR, monitor_key, vehicle_planes
from port_mqtt_view import MonitorView, OVERVIEW, CAMERA
from port_walk import WalkSurface
from port_mqtt_vehicle_frame import _touch


def verify():
    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi_monitor.usda'))
    layer = Layer(stage)
    kinds = dict(AIV='vehicle', ITK='vehicle', OTK='vehicle', RTG='rtg', QC='qc', ECH='rtg')
    rows = [dict(name='H'+str(i), model=m, kind=kinds[m], x=i*30., y=-100., yaw=0.,
                 length=14, good=True) for i,m in enumerate(['RTG','QC','OTK','ITK','AIV','ECH','OTK'])]
    rows.append(dict(rows[5],name='H707',x=210.,yaw=90.,good=False))
    layer.apply(rows)
    roots = {p.GetAttribute('smartPort:deviceId').Get():p for p in stage.GetPrimAtPath(MONITOR).GetChildren()}
    assert len(roots) == len(rows)
    models = [roots[r['name']].GetChild('CAD') for r in rows]
    assert all(p.IsInstance() for p in models)
    assert len({p.GetPrototype().GetPath() for p in models}) == 6
    assert models[2].GetPrototype() == models[6].GetPrototype()
    assert models[5].GetPrototype() == models[7].GetPrototype()
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(),['default','render'])
    for index, roof_x, roof_z in [(2,7.10,3.52),(3,6.43,3.225),(4,5.08,1.6502),(5,-.95,4.35)]:
        root = roots[rows[index]['name']]
        assert UsdGeom.Mesh(root.GetChild('Number')).GetDisplayColorPrimvar().GetInterpolation() == 'constant'
        plate = bounds.ComputeWorldBound(root.GetChild('Status')).ComputeAlignedRange()
        number = bounds.ComputeWorldBound(root.GetChild('Number')).ComputeAlignedRange()
        assert abs(plate.GetMidpoint()[0]-rows[index]['x']-roof_x) < .001
        assert abs(plate.GetMin()[2]-.06-roof_z)<.001
        assert 0 < number.GetMin()[2]-plate.GetMax()[2] < .005
        for axis in (0,1):
            assert plate.GetMin()[axis] <= number.GetMin()[axis] <= number.GetMax()[axis] <= plate.GetMax()[axis]
    for p in models[:6]:
        assert any(n.IsA(UsdGeom.Mesh) for n in Usd.PrimRange(p, Usd.TraverseInstanceProxies()))
    # The CAD prototype is shared. Telemetry plates, stencils and picks stay
    # on the individual handler, including when its source is the RTG feed.
    for i in (5,7):
        handler = roots[rows[i]['name']]
        assert not handler.GetChild('Part0') and not handler.GetChild('Part1')
        proxy = next(n for n in Usd.PrimRange(models[i],Usd.TraverseInstanceProxies()) if n.IsA(UsdGeom.Mesh))
        for part in (proxy,handler.GetChild('Number'),handler.GetChild('Status')):
            assert monitor_key(stage,str(part.GetPath())) == 'rtg/'+rows[i]['name']
        assert ('rtg',rows[i]['name']) not in layer.rigs
    def tint(name):
        return roots[name].GetChild('Status').GetAttribute('primvars:displayColor').Get()
    assert tint('H5') != tint('H707')
    ech = bounds.ComputeWorldBound(models[5]).ComputeAlignedRange()
    assert abs(ech.GetMin()[2]-.06)<.02 and 9.<ech.GetSize()[2]<11.,ech
    assert 6.0 < ech.GetSize()[1] < 7.0,ech
    plate = bounds.ComputeWorldBound(roots['H707'].GetChild('Status')).ComputeAlignedRange()
    assert abs(plate.GetMidpoint()[1]+100.95)<.001 and plate.GetSize()[0]<=1.35
    assert plate.GetSize()[1]<=.55
    # Test the wider spreader separately from the body after a 90° turn.
    actors = WalkSurface(layer)._actors(210.,-100.,0.)
    assert len(actors)==2
    def blocked(x,y):
        return any(_touch((x,y,1.,0.,.36,.36),body) for body in actors)
    assert blocked(210.,-102.) and blocked(207.,-96.55)
    assert not blocked(207.,-102.)
    cache = UsdGeom.XformCache()
    # Check the actual OTK vertices. Its imported USD extents differ from its wheel soles.
    box = Gf.Range3d()
    for part in Usd.PrimRange(models[2], Usd.TraverseInstanceProxies()):
        if part.IsA(UsdGeom.Mesh):
            m = cache.GetLocalToWorldTransform(part)
            for v in part.GetAttribute('points').Get():
                box.UnionWith(m.Transform(v))
    assert abs(box.GetMin()[2] - .06) < .002 and abs(box.GetMidpoint()[0]-60) < .01, box
    assert 17 < box.GetSize()[0] < 17.5 and abs(box.GetSize()[1]-2.5)<.01
    viewport = SimpleNamespace(camera_path=OVERVIEW)
    view = MonitorView(stage,viewport)
    rows[0].update(timestamp=1000,info={'sosWorkMode':'1'})
    view.update(rows, 'subscribed')
    for i in range(5):
        key = rows[i]['kind']+'/'+rows[i]['name']
        assert monitor_key(stage, str(models[i].GetPath())+'/Body/Mesh') == key
        assert monitor_key(stage, str(roots[rows[i]['name']].GetPath())+'/Number') == key
    assert monitor_key(stage,'/World/PortPopulation/Yards') is None
    assert view.detail('rtg/H0')['info']['sosWorkMode']=='1'
    assert view.detail('vehicle/H0') is None
    assert view.detail('rtg/H0')['tasks']['state']=='disabled'
    view.device_tasks = {}
    first = view.detail('rtg/H0')
    now = first['now']
    assert first['tasks']['state']=='loading' and view.task_requests(now/1000)==['rtg/H0']
    view.device_tasks['rtg/H0'] = dict(model='RTG', state='active', updated=now,
                                       items=[dict(id='T1', target='2C18')], count=1)
    assert view.detail('rtg/H0')['tasks']['items'][0]['id']=='T1'
    assert 'T1' not in repr(view.status())
    truck = dict(rows[3], timestamp=1000, info={'reportedLane':'2'}, number='3', source='nearest')
    streams = {'real_data/receipt/H3':dict(last=1200, gapMs=430, maxGapMs=3405, count=8),
               'real_data/receipt/H4':dict(last=1300, gapMs=150)}
    view.update([truck], 'subscribed', streams)
    detail = view.detail('vehicle/H3')
    assert detail['tasks']['state']=='loading'
    assert detail['directStream']==dict(last=1200, gapMs=430, maxGapMs=3405)
    assert detail['info']['reportedLane']=='2' and detail['number']=='3'
    assert 'vehicle/H3' in view.task_requests(now/1000+1.)
    view.update([dict(truck, info={'trackingState':'held'})], 'subscribed')
    assert view.status()['devices'][0][16]=='held'
    assert not view.select('vehicle/H3',truck_top=True)
    assert 'directStream' not in view.detail('vehicle/H3')
    assert view.detail('vehicle/H3')['tasks']==dict(state='stale')
    assert 'vehicle/H3' not in view.task_requests(now/1000+1.)
    view.update(rows, 'subscribed')
    rows[0]['info']['taskId']='T2'
    assert view.detail('rtg/H0')['tasks']==dict(state='loading')
    view.device_tasks['rtg/H0'].update(reported='T2', updated=now-13000)
    stale = view.detail('rtg/H0')
    assert stale['tasks']==dict(state='stale', updated=now-13000)
    assert not view.task_requests(stale['now']/1000+3.1)
    assert not view.select('vehicle/unavailable')
    assert not view.select('vehicle/H4',truck_top=True)
    assert view.select('vehicle/H2',truck_top=True)
    view.update([dict(rows[2],info={},timestamp=1000)],'subscribed')
    assert view.detail('vehicle/H2')['truckBounds']==view.truck_bounds
    assert view.transform.Get()[0][0]<-.999 and view.transform.Get()[2][2]>.999
    above=view.transform.Get().ExtractTranslation()
    view.update([dict(rows[2],info={},x=66.,timestamp=2000)],'subscribed')
    assert abs((view.transform.Get().ExtractTranslation()-above)[0]-6.)<.01
    assert view.select('vehicle/H2')
    view.update(rows,'subscribed')
    assert viewport.camera_path == CAMERA
    eye = view.transform.Get().ExtractTranslation()
    moved = [dict(r,x=r['x']+4) if r['name']=='H2' else r for r in rows]
    layer.apply(moved)
    view.update(moved, 'subscribed')
    assert abs((view.transform.Get().ExtractTranslation()-eye)[0]-4)<.01
    assert layer.moves['vehicle']==1
    last_pose = view.transform.Get()
    view.update([], 'waiting')
    assert view.detail('rtg/H0') is None
    assert viewport.camera_path == CAMERA and view.focus == 'vehicle/H2'
    assert view.transform.Get() == last_pose and not view.status()['devices']
    assert view.select('overview')
    view.update([], 'waiting')
    assert viewport.camera_path == OVERVIEW
    layer.apply([dict(rows[3],pin=True)])
    marker = roots['H3'].GetChild('Conflict')
    assert marker and marker.IsA(UsdGeom.Mesh) and not marker.IsA(UsdGeom.Cone)
    assert max(p[2] for p in marker.GetAttribute('points').Get())<.15
    assert monitor_key(stage,str(marker.GetPath()))=='vehicle/H3'
    assert UsdGeom.Imageable(roots['H3'].GetChild('CAD')).ComputeVisibility() == 'invisible'
    layer.apply([rows[3]])
    assert not roots['H3'].GetChild('Conflict')
    assert UsdGeom.Imageable(roots['H3'].GetChild('CAD')).ComputeVisibility() == 'inherited'
    layer.apply([])
    assert not stage.GetPrimAtPath(MONITOR).GetChildren()
    view.close()
    layer.close()
    assert not stage.GetRootLayer().dirty
    print('Verified 6 shared CAD templates, ECH roof numbers and footprint, OTK placement, live motion, camera and clean removal')


def verify_vehicle_frames():
    stage = Usd.Stage.CreateInMemory()
    layer = Layer(stage, cad=True, smooth=True)
    view = MonitorView(stage, SimpleNamespace(camera_path=OVERVIEW))
    key = ('vehicle','H7')
    def frame(now, x, yaw):
        rows = [dict(kind='vehicle', model='ITK', name='H7', x=x, y=0., yaw=yaw, length=16, good=True)]
        layer.apply(rows, now)
        view.update(rows, 'subscribed')

    frame(1., 0., 359.)
    pos, rot = layer.objects[key][:2]
    root = pos.GetAttr().GetPrim()
    assert view.select('vehicle/H7')
    frame(1.2, 2., 1.)
    layer.animate(1.3)
    view.tick()
    assert abs(pos.Get()[0]-1) < 1e-5 and abs(rot.Get()) < 1e-5
    assert abs(view.center.Get()[0]-1) < 1e-5
    layer.animate(1.5)
    assert pos.Get()[0] == 2 and rot.Get() == 1
    frame(1.6, 51., 180.)
    assert pos.Get()[0] == 51
    assert not view.select('overview',truck_top=True)
    assert view.select('vehicle/H7',truck_top=True)
    view.tick()
    assert view.truck_bounds[0] < .445 < view.truck_bounds[2]
    transform = view.transform.Get()
    assert transform[0][0] > .999 and transform[2][2] > .999
    assert abs(view.center.Get()[0]-51.-.055*78.) < 1e-4
    assert view.select('vehicle/H7')
    view.tick()
    assert view.truck_bounds is None
    layer.suspend_fleet(1.8)
    assert not layer.gantry_runs and not layer.travel and not layer.deferred
    assert UsdGeom.Imageable(root).ComputeVisibility() == 'invisible'
    frame(2., 53., 180.)
    assert pos.Get()[0] == 53 and UsdGeom.Imageable(root).ComputeVisibility() == 'inherited'
    layer.apply([], 2.2)
    layer.apply([], 18.)
    assert not root and not layer.hidden
    view.close()
    layer.close()
    print('Verified interpolated vehicle and camera, shortest yaw, jump, dropout and expiry')


def verify_offscreen_motion():
    stage = Usd.Stage.CreateInMemory()
    layer = Layer(stage, cad=False, smooth=True)
    key = 'vehicle','H7'
    def frame(now, x, camera_path=None):
        row = dict(kind='vehicle', model='ITK', name='H7', x=x, y=0., yaw=0., good=True)
        layer.apply([row], now, camera_path=camera_path)
        return row
    try:
        planes = vehicle_planes(SimpleNamespace(world_to_ndc=Gf.Matrix4d(1)))
        assert len(planes)==4 and not vehicle_planes(None)
        frame(1., 50.)
        row = frame(1.2, 52.)
        pos = layer.objects[key][0]
        layer.animate(1.3, planes)
        assert pos.Get()[0]==50. and abs(row['x']-51.)<1e-6 and key in layer.deferred
        # Following the vehicle or rotating the camera publishes its current
        # position immediately, even when the previous transform was skipped.
        layer.animate(1.31, planes, 'vehicle/H7')
        assert pos.Get()[0]==row['x'] and not layer.deferred
        layer.animate(1.32, planes)
        assert key in layer.deferred
        camera = Gf.Matrix4d(1).SetTranslate(Gf.Vec3d(-52.,0.,0.))
        layer.animate(1.33, vehicle_planes(SimpleNamespace(world_to_ndc=camera)))
        assert pos.Get()[0]==row['x'] and not layer.deferred
        layer.animate(1.34, planes)
        layer.animate(1.45, planes)
        assert pos.Get()[0]==52. and not layer.deferred
        row = frame(1.5, 53.)
        layer.animate(1.6, planes)
        assert key in layer.deferred
        frame(1.62, 54.)
        assert not layer.deferred and pos.Get()[0]==row['x']
        layer.animate(1.7, planes)
        assert key in layer.deferred
        due = layer.deferred[key][0]
        assert 1.7 <= due <= 1.90001
        row = frame(1.71, 55., '/World/TestCamera')
        assert key in layer.deferred
        layer.animate(1.925, planes)
        assert key not in layer.deferred and pos.Get()[0] == row['x']
        frame(1.93, 56.)
        layer.animate(2.0, planes)
        assert key in layer.deferred
        layer.apply([],2.01)
        assert key not in layer.deferred
        layer.apply([],18.)
        assert not layer.deferred
    finally:
        layer.close()


def verify_snapshot_batch():
    stage = Usd.Stage.CreateInMemory()
    layer = Layer(stage, cad=False)
    rows = [dict(kind='vehicle', model='ITK', name=str(i), x=i*30., y=0., yaw=0., good=True)
            for i in range(6)]
    layer.apply(rows)
    notices = []
    def changed(notice, sender):
        notices.append(list(notice.GetChangedInfoOnlyPaths()))
    listener = Tf.Notice.Register(Usd.Notice.ObjectsChanged, changed, stage)
    try:
        moved = [dict(row, y=3., yaw=90., good=False) for row in rows]
        layer.apply(moved)
        assert len(notices) == 1
        for pos, rot, _, colors, _ in layer.objects.values():
            assert pos.Get()[1] == 3. and rot.Get() == 90.
            assert all(color.Get()[0] == Gf.Vec3f(.58, .145, .018) for color in colors)
        layer.apply(moved)
        assert len(notices) == 1
    finally:
        listener.Revoke()
        layer.close()
    assert not stage.GetRootLayer().dirty


def verify_survey_boundaries(survey):
    """Compare indexed lookups to the full survey, including overlapping camera corridors."""
    guides = survey.guides['RTG']
    assert guides
    for _, origin, axis, limits in guides:
        for along in (limits[0]-12, limits[0], 0., limits[1], limits[1]+12):
            for cross in (-21.0001, -21., -20.9999, -5.5, 0., 5.5, 20.9999, 21., 21.0001):
                x = origin[0] + along*axis[0] - cross*axis[1]
                y = origin[1] + along*axis[1] + cross*axis[0]
                in_yard, tracks = False, []
                for site, o, a, bounds in guides:
                    dx, dy = x-o[0], y-o[1]
                    station = dx*a[0] + dy*a[1]
                    offset = abs(dy*a[0] - dx*a[1])
                    if offset < 21 and bounds[0]-12 <= station <= bounds[1]+12:
                        in_yard = True
                    if offset <= 5.5 and bounds[0] <= station <= bounds[1]:
                        tracks.append(site)
                truck = dict(kind='vehicle', x=9000., y=9000., display=dict(x=x, y=y))
                assert survey.register(truck).get('in_yard', False) == in_yard
                crane = survey.register(dict(kind='rtg', model='RTG', x=x, y=y))
                assert crane.get('site') == (tracks[0] if len(tracks)==1 else None)


def verify_waisi():
    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    original = stage.GetPrimAtPath('/World/SurveyYardRTGs/RTG_4C')
    assert original and original.GetAttribute('smartPort:deviceId').Get() == 'RTG_220'
    layer = Layer(stage)
    assert not stage.GetPrimAtPath('/World/SurveyYardRTGs').IsActive()
    assert not stage.GetPrimAtPath('/World/ImportedCranes').IsActive()
    assert stage.GetPrimAtPath('/World/PortPopulation/Yards').IsActive()
    assert stage.GetPrimAtPath('/World/WaisiEnvironment').IsActive()
    verify_survey_boundaries(layer.survey)
    guide = next(g for g in layer.survey.guides['RTG'] if g[0]=='Yard_3C')
    _, origin, axis, limits = guide
    raw = dict(kind='rtg',model='RTG',name='H220',good=True,yaw=328.,
               x=origin[0]-4.8*axis[1],y=origin[1]+4.8*axis[0])
    aligned = layer.survey.register(raw)
    assert abs(aligned['offset']-4.8)<.01 and abs(aligned['x']-origin[0])<.01
    assert 'offset' not in raw
    assert 'offset' not in layer.survey.register(dict(raw,x=3000))
    vehicle = dict(raw,kind='vehicle',model='OTK')
    assert layer.survey.register(vehicle) == dict(vehicle,in_yard=True)
    layer.apply([aligned])
    prim = stage.GetPrimAtPath(MONITOR).GetChildren()[0]
    assert prim.GetChild('CAD').IsInstance()
    assert UsdGeom.BBoxCache(Usd.TimeCode.Default(),['default','render']).ComputeWorldBound(
        prim.GetChild('CAD')).ComputeAlignedRange().GetSize()[2] > 20
    for side, suffix in ((1,'Front'),(-1,'Back')):
        mesh = prim.GetChild('BeamNumber'+suffix)
        points = mesh.GetAttribute('points').Get()
        assert all(abs(p[0]-side*3.512)<.001 and -12.1<p[1]*side<-8 and 19.17<p[2]<20.57
                   for p in points)
        assert Gf.Cross(points[1]-points[0],points[2]-points[0])[0]*side>0
    assert not prim.GetChild('Status')
    for site, bay in [('1K',88),('2L',2),('22',39),('15',1)]:
        _, o, a, limits = next(g for g in layer.survey.guides['RTG'] if g[0]=='Yard_'+site)
        lane, half, stations, allowance = layer.survey.yards['Yard_'+site]
        station = limits[0]-2.1 if site == '15' else stations[bay]
        cross = -half if site=='22' else 2.4 if site=='15' else lane
        sample = dict(raw,slot=site+f'{bay:02d}',x=o[0]+station*a[0]-cross*a[1],
                      y=o[1]+station*a[1]+cross*a[0])
        fixed = layer.survey.register(sample)
        assert fixed['site']=='Yard_'+site and abs(fixed['offset']-cross)<.001
        assert abs(fixed.get('end_adjust',0)-(2.1 if site=='15' else 0))<.001
        layer.apply([fixed])
        matrix = UsdGeom.XformCache().GetLocalToWorldTransform(prim)
        left = Gf.Vec3d(-a[1],a[0],0.)
        assert Gf.Dot(matrix.TransformDir(Gf.Vec3d(0,-1,0)),left)*lane>0
        for wheel in (-half,half):
            world = matrix.Transform(Gf.Vec3d(0,wheel,0))
            assert abs(abs(Gf.Dot(world-o,left))-half)<.001
        if site!='15':
            assert layer.survey.register(dict(sample,slot=site+'10')).get('pin')
            assert layer.survey.register(dict(sample,slot=None)).get('pin')
    unresolved = layer.survey.register(dict(raw,slot='1M64'))
    assert unresolved['issue']=='no_track' and unresolved['pin']
    layer.apply([unresolved])
    assert prim.GetChild('Status') and prim.GetChild('Conflict')
    assert prim.GetChild('Conflict').IsA(UsdGeom.Cone)
    assert UsdGeom.Imageable(prim.GetChild('BeamNumberFront')).ComputeVisibility()=='invisible'
    layer.apply([aligned])
    assert not prim.GetChild('Status') and not prim.GetChild('Conflict')
    assert UsdGeom.Imageable(prim.GetChild('BeamNumberBack')).ComputeVisibility()=='inherited'
    _, o, a, limits = next(g for g in layer.survey.guides['RTG'] if g[0]=='Yard_1C')
    narrow = layer.survey.register(dict(raw, slot='1C46', x=o[0], y=o[1]))
    assert narrow['template']=='RTG1C'
    for row, gauge in ((narrow,23.47),(aligned,24.15)):
        layer.apply([row])
        prim = stage.GetPrimAtPath(MONITOR).GetChildren()[0]
        tires = prim.GetChild('CAD').GetChild('Operating').GetChild('Tires')
        # Measure the actual contact patches after switching template in place.
        cache = UsdGeom.XformCache()
        transform = cache.GetLocalToWorldTransform(tires)*cache.GetLocalToWorldTransform(prim).GetInverse()
        tread = [transform.Transform(p)[1] for p in tires.GetAttribute('points').Get() if p[2]<.05]
        for sign in (-1,1):
            side = [v for v in tread if sign*v>0]
            assert abs(min(side)+max(side)-sign*gauge)<.001
    layer.close()
    assert stage.GetPrimAtPath('/World/SurveyYardRTGs/RTG_4C').IsActive()
    assert stage.GetPrimAtPath('/World/ImportedCranes/STS_01').IsActive()
    assert not stage.GetRootLayer().dirty
    print('Verified full Waisi, reversible fleet mask, 3C registration and live H220 CAD')


def verify_ech_assets():
    """Both viewer modes should have a grounded, pickable handler."""
    site = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi_monitor.usda'))
    for detailed in (True, False):
        layer = Layer(site,cad=detailed)
        sample = dict(name='H99J', model='ECH', kind='rtg', x=0., y=0., yaw=0., good=True)
        layer.apply([sample])
        parent, = site.GetPrimAtPath(MONITOR).GetChildren()
        cad = parent.GetChild('CAD')
        assert cad.IsInstance() and not parent.GetChild('Part0')
        assert parent.GetChild('Number') and parent.GetChild('Status')
        meshes = [UsdGeom.Mesh(p) for p in Usd.PrimRange(cad,Usd.TraverseInstanceProxies())
                  if p.IsA(UsdGeom.Mesh)]
        assert meshes and all(UsdShade.MaterialBindingAPI(m.GetPrim()).ComputeBoundMaterial()[0]
                              for m in meshes)
        for m in meshes:
            assert UsdGeom.Mesh.ValidateTopology(m.GetFaceVertexIndicesAttr().Get(),
                          m.GetFaceVertexCountsAttr().Get(),len(m.GetPointsAttr().Get()))[0]
        bbox = UsdGeom.BBoxCache(Usd.TimeCode.Default(),['default','render'])
        extent = bbox.ComputeWorldBound(cad).ComputeAlignedRange()
        assert abs(extent.GetMin()[2]-.06)<.002 and extent.GetMax()[2]<10.
        assert 6.3<extent.GetSize()[1]<6.5
        if detailed:
            for name in ('Cab','SideLift','RunningGear','Chassis','Mast'):
                assert cad.GetChild(name)
            assert bbox.ComputeWorldBound(cad.GetChild('SideLift')).ComputeAlignedRange().GetMin()[0]>2.5
        else:
            assert sum(len(m.GetFaceVertexIndicesAttr().Get()) for m in meshes)<3000
        layer.apply([dict(sample,x=12.,yaw=90.)])
        assert monitor_key(site,str(meshes[0].GetPath()))=='rtg/H99J'
        assert parent.GetAttribute('xformOp:rotateZ').Get()==90.
        layer.close()
        assert not site.GetPrimAtPath(MONITOR) and not site.GetRootLayer().dirty
    print('Verified detailed and lightweight ECH meshes, ground contact, materials and live transform')


if __name__ == '__main__':
    verify_ech_assets()
    verify()
    verify_vehicle_frames()
    verify_offscreen_motion()
    verify_snapshot_batch()
    verify_waisi()
