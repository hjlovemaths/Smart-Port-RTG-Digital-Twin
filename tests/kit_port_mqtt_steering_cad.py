"""Offline checks for the Waisi truck parts and their shared USD geometry."""
from collections import defaultdict
import math
from pathlib import Path
import sys

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'omniverse/scripts'))
from port_mqtt_steering_cad import mount


LIBRARY = (ROOT/'omniverse/scenes/waisi_monitor_cad.usda').as_posix()
WHEELS = ('/Tractor/LeftWheel/CAD', '/Tractor/RightWheel/CAD', '/Tractor/DriveAxle/CAD',
          '/TrailerFrontAxle/CAD', '/TrailerRearAxle/CAD')
PARTS = ('/CAD', '/Tractor/CAD', *WHEELS)


def _surface(root):
    """Compare total surface by material, including any split MAN triangles."""
    areas = defaultdict(float)
    cache = UsdGeom.XformCache()
    for prim in Usd.PrimRange(root, Usd.TraverseInstanceProxies()):
        if not prim.IsA(UsdGeom.Mesh):
            continue
        mesh = UsdGeom.Mesh(prim)
        matrix = cache.GetLocalToWorldTransform(prim)
        points = [matrix.Transform(Gf.Vec3d(p)) for p in mesh.GetPointsAttr().Get()]
        counts = mesh.GetFaceVertexCountsAttr().Get()
        indices = mesh.GetFaceVertexIndicesAttr().Get()
        assert sum(counts) == len(indices)
        for pv in UsdGeom.PrimvarsAPI(prim).GetPrimvars():
            if pv.HasValue():
                expected = {'vertex':len(points), 'faceVarying':len(indices),
                            'uniform':len(counts), 'constant':1}
                assert len(pv.ComputeFlattened()) == expected[pv.GetInterpolation()], pv.GetName()
        subsets = UsdGeom.Subset.GetAllGeomSubsets(mesh)
        material = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()[0]
        labels = [material.GetPrim().GetName() if material else None]*len(counts)
        for subset in subsets:
            name = UsdShade.MaterialBindingAPI(subset.GetPrim()).ComputeBoundMaterial()[0].GetPrim().GetName()
            for index in subset.GetIndicesAttr().Get():
                labels[index] = name
        assert all(labels), prim.GetPath()
        start = 0
        for count, name in zip(counts, labels):
            first = points[indices[start]]
            for j in range(start+2,start+count):
                cross = Gf.Cross(points[indices[j-1]]-first, points[indices[j]]-first)
                areas[name] += cross.GetLength()*.5
            start += count
    return areas


def _check(stage, source, model, hitch, axle, lateral, height):
    path = '/Fleet/'+model
    peer = path+'2'
    for name in (path, peer):
        UsdGeom.Xform.Define(stage, name)
    rig = mount(stage,path,LIBRARY,model)
    mount(stage,peer,LIBRARY,model)
    for suffix in PARTS:
        cad = stage.GetPrimAtPath(path+suffix)
        other = stage.GetPrimAtPath(peer+suffix)
        assert cad.IsInstance() and other.IsInstance() and cad.GetPrototype() == other.GetPrototype()
    original = _surface(source.GetPrimAtPath('/'+model))
    assembled = _surface(stage.GetPrimAtPath(path))
    assert original.keys() == assembled.keys()
    for material, area in original.items():
        assert math.isclose(assembled[material],area,rel_tol=1e-5,abs_tol=1e-6), (
            model, material, area, assembled[material])

    deck = ('/CAD/Body/DeckLocks' if model=='ITK' else
            '/CAD/Body/truck/tn__aaa0ab9/tn___41_w4ktl2mu5WkSaVr1/Mesh')
    def world(suffix, name=path):
        return UsdGeom.XformCache().GetLocalToWorldTransform(stage.GetPrimAtPath(name+suffix))

    base = world(deck)
    pin = Gf.Vec3d(hitch,0,0)
    for sign in (1,-1,0):
        cab = sign*20.
        angles = (sign*24., sign*19.) if sign > 0 else (sign*19.,sign*24.)
        with Sdf.ChangeBlock():
            rig.set_angles(cab,*angles)
        tractor = world('/Tractor')
        assert Gf.IsClose(tractor.Transform(pin),pin,1e-6)
        assert world(deck)==base
        assert world('/Tractor',peer)==Gf.Matrix4d(1)
        assert math.isclose(math.degrees(math.atan2(tractor[0][1],tractor[0][0])),cab,abs_tol=1e-5)
        if model=='ITK':
            # The front bolster and loaded 40/45 ft corners end at x=4.67.
            # Measure the cab and steps high enough to sweep that envelope.
            cab_body = stage.GetPrimAtPath(path+'/Tractor/CAD/Cab')
            pts = [tractor.Transform(Gf.Vec3d(p)) for part in cab_body.GetChildren()
                   for p in part.GetAttribute('points').Get() if p[0]>4.5 and p[2]>1.11]
            assert min(p[0] for p in pts)>4.77
        for side, y, steer in zip(('LeftWheel','RightWheel'),lateral,angles):
            xf = world('/Tractor/'+side)
            center = Gf.Vec3d(axle,y,height)
            assert Gf.IsClose(xf.Transform(center),tractor.Transform(center),1e-5)
            assert math.isclose(math.degrees(math.atan2(xf[0][1],xf[0][0])),cab+steer,abs_tol=1e-5)
            # Check the wheel vertices themselves, independently of the pivot.
            wheel = stage.GetPrimAtPath(path+'/Tractor/'+side+'/CAD')
            tire = next(p for p in Usd.PrimRange(wheel,Usd.TraverseInstanceProxies())
                        if p.IsA(UsdGeom.Mesh) and p.GetName() in ('Tire','Mesh'))
            tr = UsdGeom.XformCache().GetLocalToWorldTransform(tire)*xf.GetInverse()
            box = Gf.Range3d()
            for p in tire.GetAttribute('points').Get():
                box.UnionWith(tr.Transform(Gf.Vec3d(p)))
            assert abs(box.GetMin()[2]) < .001
            assert Gf.IsClose(xf.Transform(box.GetMidpoint()),tractor.Transform(center),.001)
    assert world('/Tractor') == Gf.Matrix4d(1)
    _roll(stage, path, peer, rig, model, axle, hitch, lateral, height, world)


def _roll(stage, path, peer, rig, model, axle, hitch, lateral, radius, world):
    stations = (axle, axle, hitch, *({'ITK':(-5.11, -6.71), 'OTK':(-6.2156, -7.6156)}[model]))
    quarter = math.pi*radius/2
    markers = []
    for i, (suffix, station) in enumerate(zip(WHEELS, stations)):
        root = stage.GetPrimAtPath(path+suffix)
        wheel = list(Usd.PrimRange(root, Usd.TraverseInstanceProxies()))
        tires = [p for p in wheel if p.IsA(UsdGeom.Mesh) and p.GetName() in ('Tire', 'Mesh')]
        assert len(tires) == (1 if i < 2 or model == 'ITK' else 4)
        stripes = [p for p in wheel if p.GetName().startswith('Witness')]
        assert len(stripes) == (1 if i < 2 else 2)
        assert all(UsdShade.MaterialBindingAPI(p).ComputeBoundMaterial()[0] for p in stripes)
        for tire in tires:
            xf = UsdGeom.XformCache().GetLocalToWorldTransform(tire)
            points = [xf.Transform(Gf.Vec3d(v)) for v in tire.GetAttribute('points').Get()]
            # Test the tyre contact independently of the authored pivot.
            bottom = min(points,key=lambda v:v[2])
            assert abs(bottom[2]) < .001 and abs(bottom[0]-station) < .014
            markers.append((tire, xf.GetInverse().Transform(bottom), bottom, station, i))

    with Sdf.ChangeBlock():
        rig.roll(quarter, quarter/2)
    for tire, local, before, station, i in markers:
        angle = math.pi/2 if i < 3 else math.pi/4
        # Forward travel rotates the bottom contact towards -X about local Y.
        dx, dz = before[0]-station, before[2]-radius
        expected = Gf.Vec3d(station+dx*math.cos(angle)+dz*math.sin(angle), before[1],
                             radius-dx*math.sin(angle)+dz*math.cos(angle))
        actual = UsdGeom.XformCache().GetLocalToWorldTransform(tire).Transform(local)
        assert Gf.IsClose(actual, expected, 1e-5)
    forward = [world(s) for s in WHEELS]
    assert all(world(s,peer) == Gf.Matrix4d(1) for s in WHEELS)
    rig.roll(0.,0.)
    assert [world(s) for s in WHEELS] == forward
    rig.roll(-quarter,-quarter/2)
    assert all(Gf.IsClose(world(s), Gf.Matrix4d(1), 1e-6) for s in WHEELS)

    # A left turn: both steered wheels spin about their yawed axles.
    rig.set_angles(12.,25.,20.)
    before = [world(s) for s in WHEELS]
    rig.roll(quarter,0.)
    for i, y in enumerate(lateral):
        center = Gf.Vec3d(axle,y,radius)
        frame = world(WHEELS[i])
        assert Gf.IsClose(frame.Transform(center),before[i].Transform(center),1e-5)
        assert Gf.IsClose(frame.TransformDir(Gf.Vec3d.YAxis()),
                          before[i].TransformDir(Gf.Vec3d.YAxis()),1e-5)
    assert 0 < rig.phase[0] < rig.phase[1] < 180
    assert [world(s) for s in WHEELS[3:]] == before[3:]


def _production_visibility():
    from port_mqtt_layer import Layer, device_path
    from port_mqtt_vessels import vessel_session
    source = Sdf.Layer.FindOrOpen((ROOT/'omniverse/scenes/waisi.usda').as_posix())
    stage = Usd.Stage.Open(source,vessel_session())
    layer = Layer(stage,smooth=True)
    for i, model in enumerate(('ITK','OTK')):
        now = 100.+i*20.
        key = 'vehicle',model
        row = dict(kind='vehicle',model=model,name=model,good=True,x=382.612,y=-303.398,
                   yaw=147.92,info=dict(vehicleSpeed=5.,positionSource='real_data'))
        path = device_path(row)
        for pin in (False,True,False):
            now += .2
            layer.apply([dict(row,pin=pin,timestamp=round(now*1000))],now)
            assert key in layer.steering
            assert bool(stage.GetPrimAtPath(path+'/Conflict')) == pin
            for suffix in (*PARTS,'/Number','/Status'):
                prim = stage.GetPrimAtPath(path+suffix)
                assert (UsdGeom.Imageable(prim).ComputeVisibility()=='invisible') == pin, (model,pin,suffix)
        layer.apply([],now+.2)
        assert key in layer.hidden
        layer.apply([],now+16.)
        assert key not in layer.steering and not stage.GetPrimAtPath(path)
    layer.close()
    assert not source.dirty


def verify():
    source = Usd.Stage.Open(LIBRARY)
    stage = Usd.Stage.CreateInMemory()
    with Usd.EditContext(stage,stage.GetSessionLayer()):
        _check(stage,source,'ITK',2.60,6.74,(1.049,-1.049),.530)
        _check(stage,source,'OTK',2.9844,6.5844,(.97907,-.99593),.550)
        stage.RemovePrim('/Fleet')
        assert not stage.GetPrototypes()
        assert set(stage.GetUsedLayers()) == {stage.GetRootLayer(),stage.GetSessionLayer()}
    assert not stage.GetRootLayer().dirty and not source.GetRootLayer().dirty
    _production_visibility()
    print('ITK / OTK: materials, locks, flatbed, shared parts, steering, rolling, contact, visibility and expiry passed')


if __name__=='__main__':
    verify()
