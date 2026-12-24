"""Offline simulated plate numbers. No MQTT access, image cache or USD export."""
from pathlib import Path
import sys

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'omniverse/scripts'))
from port_mqtt_layer import Layer, device_path, monitor_key
from port_mqtt_plate import add_plate, _glyph, _PROVINCES
from port_mqtt_vessels import vessel_session


def verify_shapes():
    stage = Usd.Stage.CreateInMemory()
    with Usd.EditContext(stage,stage.GetSessionLayer()):
        for name in ('TEST','OTK','H2','沪A***45','沪123456','沪A123','沪A1234567',None):
            assert not add_plate(stage,'/Blank',name)
            assert not stage.GetPrimAtPath('/Blank')
        a = add_plate(stage,'/A','沪A12345')
        misses = _glyph.cache_info().misses
        b = add_plate(stage,'/B','沪ａ·１２３４５')
        assert _glyph.cache_info().misses == misses
        assert a.GetPointsAttr().Get() == b.GetPointsAttr().Get()
        c = add_plate(stage,'/C','沪AD12345')
        assert a.GetPointsAttr().Get() != c.GetPointsAttr().Get()
        for mesh in (a,c):
            prim = mesh.GetPrim()
            assert not prim.IsInstance() and not prim.IsInstanceProxy()
            mat = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()[0]
            assert mat and mat.ComputeSurfaceSource()[0]
            assert max(mesh.GetDisplayColorPrimvar().Get()[0]) < .05
            lo,hi = mesh.GetExtentAttr().Get()
            assert Gf.IsClose((hi+lo)*.5,Gf.Vec3f(8.633,0,.68),1e-5)
            assert .37 < hi[1]-lo[1] <= .4 and .095 < hi[2]-lo[2] <= .106
            pts = mesh.GetPointsAttr().Get()
            assert set(mesh.GetFaceVertexCountsAttr().Get()) == {4}
            assert list(mesh.GetFaceVertexIndicesAttr().Get()) == list(range(len(pts)))
            for i in range(0,len(pts),4):
                assert Gf.Cross(pts[i+1]-pts[i],pts[i+2]-pts[i])[0] > 0.
        assert '沪A12345' not in stage.GetSessionLayer().ExportToString()
    assert not stage.GetRootLayer().dirty
    chars = _PROVINCES+'挂ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'
    assert len(_PROVINCES) == 31
    assert all(_glyph(c) for c in chars)
    assert len({_glyph(c) for c in _PROVINCES}) == 31


def verify_tractor():
    source = Sdf.Layer.FindOrOpen((ROOT/'omniverse/scenes/waisi.usda').as_posix())
    stage = Usd.Stage.Open(source,vessel_session())
    layer = Layer(stage,smooth=True)
    truck = dict(name='沪A12345',kind='vehicle',model='OTK',good=True,
                 x=382.612,y=-303.398,yaw=147.92,timestamp=100000,
                 info=dict(vehicleSpeed=0.,positionSource='monitor_realMsg'))
    peer = dict(truck,name='苏BD12345', x=382.612+33.893, y=-303.398-21.243)
    layer.apply([truck,peer],100.)
    roots = [device_path(v)+'/Tractor/' for v in (truck,peer)]
    first,second = [stage.GetPrimAtPath(p+'LicensePlate') for p in roots]
    assert first.GetAttribute('points').Get() != second.GetAttribute('points').Get()
    assert monitor_key(stage,str(first.GetPath())) == 'vehicle/'+truck['name']
    body,other = [stage.GetPrimAtPath(p+'CAD') for p in roots]
    assert body.IsInstance() and body.GetPrototype()==other.GetPrototype()
    backing = stage.GetPrimAtPath(roots[0]+'CAD/Bodywork/Cab/Yellow')
    backing_points = [p for p in backing.GetAttribute('points').Get() if p[0] > 8.63]
    assert len(backing_points)==4
    center = sum((Gf.Vec3d(p) for p in backing_points),Gf.Vec3d(0.))*.25
    rig = layer.steering['vehicle',truck['name']]
    for angle in (0.,18.,-18.):
        with Usd.EditContext(stage,stage.GetSessionLayer()):
            rig.write((angle,angle,angle))
        cache = UsdGeom.XformCache()
        face = cache.GetLocalToWorldTransform(backing)
        ink = cache.GetLocalToWorldTransform(first)
        actual = ink.Transform(Gf.Vec3d(8.633,0.,.68))
        expected = face.Transform(center+Gf.Vec3d(.001,0.,0.))
        assert Gf.IsClose(actual,expected,.00001)
    layer.apply([dict(truck,pin=True)],101.)
    assert UsdGeom.Imageable(first).ComputeVisibility()=='invisible'
    layer.close()
    assert not first and not second and not source.dirty


if __name__ == '__main__':
    verify_shapes()
    verify_tractor()
    print('OTK: glyphs, 7/8 positions, blank IDs, backing, steering, privacy and cleanup passed')
