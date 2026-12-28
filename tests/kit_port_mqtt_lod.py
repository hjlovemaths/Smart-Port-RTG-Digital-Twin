"""Run with Kit USD Python against the actual Waisi assets. No MQTT or live Kit."""
from pathlib import Path
import sys
from types import SimpleNamespace

from pxr import Gf, Sdf, Tf, Usd, UsdGeom, UsdShade

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'omniverse/scripts'))
from port_mqtt_layer import Layer, device_path, monitor_key
from port_mqtt_lod import PortLod
from port_mqtt_vessels import vessel_session
from port_mqtt_waisi import mask_demo_fleet
from waisi_wear import configure_wear


def _check_palette(stage, yard):
    targets = yard.inst.GetPrototypesRel().GetTargets()
    assert len(targets) == 24 and len(yard.names) == 12
    for i, target in enumerate(targets[:12]):
        assert target.name == yard.names[i]
        source = UsdGeom.Mesh.Get(stage, target)
        distant = UsdGeom.Mesh.Get(stage, targets[i+12])
        assert targets[i+12].name == target.name+'_Distant'
        points = distant.GetPointsAttr().Get()
        sizes = distant.GetFaceVertexCountsAttr().Get()
        assert list(distant.GetFaceVertexIndicesAttr().Get()) == list(range(len(points)))
        assert sum(sizes) == len(points) < len(source.GetPointsAttr().Get())/10
        assert UsdGeom.PointBased.ComputeExtent(points) == source.GetExtentAttr().Get()
        assert distant.GetDisplayColorPrimvar().GetInterpolation() == 'uniform'
        assert len(distant.GetDisplayColorAttr().Get()) == len(sizes)
        assert distant.GetDisplayColorAttr().Get()[5] == source.GetDisplayColorAttr().Get()[0]
        assert len(UsdGeom.PrimvarsAPI(distant).GetPrimvar('st').Get()) == len(points)
        assert {s.GetPrim().GetName() for s in UsdGeom.Subset.GetAllGeomSubsets(distant)} == {
            'PaintedRoof', 'AgedSides'}
        bound = set()
        for subset in UsdGeom.Subset.GetAllGeomSubsets(distant):
            faces = set(subset.GetIndicesAttr().Get())
            assert 0 <= min(faces) <= max(faces) < len(sizes)
            assert not bound.intersection(faces)
            bound.update(faces)
            assert UsdShade.MaterialBindingAPI(subset.GetPrim()).ComputeBoundMaterial()[0]


def verify():
    root = Sdf.Layer.FindOrOpen((ROOT/'omniverse/scenes/waisi.usda').as_posix())
    session = vessel_session()
    mask = mask_demo_fleet(session)
    stage = Usd.Stage.Open(root, session)
    layer = Layer(stage, smooth=True, fleet_mask=mask, high_rate=True)
    lod = PortLod(stage)
    view = SimpleNamespace(camera_path='/World/TestRoam', resolution=(1920,1080))
    yard = layer.stacks.yards['4C']
    truck = dict(kind='vehicle',model='ITK',name='T01',good=True,
                 x=382.612,y=-303.398,yaw=147.92,info=dict(vehicleSpeed=0.))
    layer.apply([truck], 100.)
    vehicle = stage.GetPrimAtPath(device_path(truck))
    hardware = UsdGeom.Imageable(vehicle.GetChild('LiveDeckLocks'))
    assert hardware and hardware.ComputeVisibility() == 'inherited'
    with Usd.EditContext(stage, session):
        camera = UsdGeom.Camera.Define(stage, view.camera_path)
        camera.CreateHorizontalApertureAttr(36.)
        focal = camera.CreateFocalLengthAttr(36.)
        pose = camera.AddTranslateOp()
    x, y, _ = yard.at(18, 3)
    def move(t, z, focus=''):
        with Usd.EditContext(stage, session):
            pose.Set(Gf.Vec3d(x, y, z))
        lod.update(view, layer, focus, t)
    try:
        initial_layers = list(session.subLayerPaths)
        original = {k: (v.inst.GetIdsAttr().Get(), v.inst.GetProtoIndicesAttr().Get())
                    for k,v in layer.stacks.yards.items()}
        lod.prepare(layer)
        lod.prepare(layer)
        configure_wear(stage)
        _check_palette(stage, yard)
        move(0., 2000.)
        assert 0 < lod.summary()['distant_yards'] < len(original) and lod.summary()['pending']
        for i in range(1, 32):
            move(i/30, 2000.)
        assert lod.summary()['distant_yards'] == len(original) == 81
        assert not lod.summary()['pending']
        assert hardware.ComputeVisibility() == 'invisible'
        assert UsdGeom.Imageable(vehicle.GetChild('CAD')).ComputeVisibility() == 'inherited'
        assert monitor_key(stage, str(vehicle.GetPath())+'/CAD') == 'vehicle/T01'
        for k, v in layer.stacks.yards.items():
            assert v.inst.GetIdsAttr().Get() == original[k][0]
            assert v.inst.GetProtoIndicesAttr().Get() == original[k][1]+12
        move(1.1, 2000., 'vehicle/T01')
        assert hardware.ComputeVisibility() == 'inherited'
        # The publisher must keep the current drawing tier across a stock
        # refresh. Lifted geometry must remain the detailed original mesh.
        layer.stacks.sync('4C', [dict(bay=18,row=3,level=1,containerSize='45',id='A'),
                                 dict(bay=23,row=2,level=1,containerSize='20',id='B')])
        box = yard.boxes[1831]
        assert yard.inst.GetProtoIndicesAttr().Get()[0] == box.proto+12
        assert yard.inst.GetScalesAttr().Get()[0][1] > 1.
        assert layer.stacks.take(box)
        layer.stacks.carry(box, box.x, box.y, box.yaw, 15., 'rtg/H220')
        load = layer.stacks.held[box][0].GetAttr().GetPrim()
        assert len(load.GetChild('CAD').GetAttribute('points').Get()) == 4953
        assert list(yard.inst.GetInvisibleIdsAttr().Get()) == [box.slot]
        changes = []
        def watch(notice, sender):
            changes.extend(p for p in notice.GetResyncedPaths() if p.IsPrimPath() and
                           p.HasPrefix('/World/PortPopulation/Yards'))
        listener = Tf.Notice.Register(Usd.Notice.ObjectsChanged, watch, stage)
        move(2., 1.7)
        assert not yard.lod_offset and list(yard.inst.GetInvisibleIdsAttr().Get()) == [box.slot]
        assert yard.inst.GetProtoIndicesAttr().Get()[0] == box.proto
        move(3., 310.)
        assert not yard.lod_offset  # hysteresis
        move(4., 2000.)
        for i in range(32):
            move(4.+i/30, 2000.)
        assert yard.lod_offset
        move(6., 310.)
        assert yard.lod_offset
        with Usd.EditContext(stage, session):
            focal.Set(90.)
        move(6.01, 310.)
        assert not yard.lod_offset  # zoom promotes immediately
        with Usd.EditContext(stage, session):
            focal.Set(36.)
        for i in range(36):
            move(7.+i/30, 500.)
        move(8.3, 455.)
        assert lod.summary()['prefetched'] > 0
        assert not changes, changes[:5]
        listener.Revoke()
        layer.stacks.restore(box)
        assert not yard.inst.GetInvisibleIdsAttr().Get()
        lod.update(None, layer, '', 9.)
        assert not lod.summary()['distant_yards'] and hardware.ComputeVisibility() == 'inherited'
        move(10.,2000.)
        lod.close()
        assert list(session.subLayerPaths) == initial_layers
        assert len(yard.inst.GetPrototypesRel().GetTargets()) == 12
        assert list(yard.inst.GetProtoIndicesAttr().Get()) == [b.proto for b in yard.boxes.values()]
        assert hardware.ComputeVisibility() == 'inherited'
    finally:
        lod.close()
        layer.close()
    assert not root.dirty
    print('Waisi: 81 yard cells, paint, prefetch, held loads, focus, zoom and restoration verified')


if __name__ == '__main__':
    verify()
