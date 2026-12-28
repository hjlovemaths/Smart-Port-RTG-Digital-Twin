"""Offline checks of streamed Waisi poses with Kit's USD libraries and no broker."""
from pathlib import Path
from types import SimpleNamespace
import math
import sys

from pxr import Gf, Sdf, Tf, Usd, UsdGeom, UsdShade

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'omniverse/scripts'))
from port_mqtt_layer import Layer, LIBRARY, device_path, vehicle_pixel_scale
from port_mqtt_qc_motion import QCMotion, mount_wires
from port_mqtt_view import MonitorView, OVERVIEW
from port_mqtt_steering_cad import mount, select_deck_locks
from port_mqtt_truck_slots import SEATS
from port_mqtt_vessels import vessel_session
from port_mqtt_waisi import mask_demo_fleet
from truck_deck_layout import RAISED, ROWS
from kit_port_mqtt_vessels import ship, slot


def check_decks():
    stage = Usd.Stage.CreateInMemory()
    for model in ('ITK', 'OTK'):
        truck = UsdGeom.Xform.Define(stage, '/'+model).GetPrim()
        cad = mount(stage, '/'+model, LIBRARY, model, live_locks=True)
        deck = truck.GetChild('CAD')
        prototype = deck.GetPrototype()
        locks = UsdGeom.PointInstancer(truck.GetChild('LiveDeckLocks'))
        targets = locks.GetPrototypesRel().GetTargets()
        assert [stage.GetPrimAtPath(p).GetAttribute('vehicle:raised').Get() for p in targets] == [False, True]
        assert not any(p.GetName() == 'Socket' for p in Usd.PrimRange(deck, Usd.TraverseInstanceProxies()))
        frame = UsdGeom.Xformable(locks).GetLocalTransformation()
        center, floor = SEATS[model]
        for station, point in zip(ROWS, locks.GetPositionsAttr().Get(), strict=True):
            assert Gf.IsClose(frame.Transform(Gf.Vec3d(point)), Gf.Vec3d(center-station, 0, floor), 1.e-5)
        resyncs = []
        def watch(notice, sender):
            resyncs.extend(p for p in notice.GetResyncedPaths() if p.IsPrimPath())
        listener = Tf.Notice.Register(Usd.Notice.ObjectsChanged, watch, stage)
        for mode in ('ISO20Front', 'ISO20Rear', 'ISO20Twin', 'ISO40'):
            assert select_deck_locks(truck, mode)
            assert tuple(i for i, v in enumerate(locks.GetProtoIndicesAttr().Get()) if v) == RAISED[mode]
            assert prototype == deck.GetPrototype()
        # Distant rolls continue accumulating, including after a reversal.
        cad.roll(1., 2., publish=False)
        cad.roll(-.2, -.5, publish=False)
        assert cad.pending_roll and not any(op.Get() for op in cad.rolls)
        cad.roll(0., 0.)
        assert not cad.pending_roll and all(abs(op.Get()-a)<1.e-4 for op,a in zip(cad.rolls, cad.phase))
        listener.Revoke()
        assert not resyncs


def check_quay_switches():
    stage = Usd.Stage.CreateInMemory()
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        def mount_crane(path, high_rate):
            cad = UsdGeom.Xform.Define(stage, path).GetPrim()
            cad.GetReferences().AddReference(LIBRARY.as_posix(), '/QC')
            mount_wires(cad)
            cad.SetInstanceable(True)
            rig = QCMotion(cad, high_rate=high_rate)
            assert rig.update(dict(trolley_m=0., hoist_m=12.))
            return rig
        regular = mount_crane('/Regular', False)
        live = mount_crane('/Live', True)
        assert UsdShade.MaterialBindingAPI(live.rails.GetPrim()).ComputeBoundMaterial()[0]
        resyncs = []
        def watch(notice, sender):
            resyncs.extend(p for p in notice.GetResyncedPaths() if p.IsPrimPath() and p.HasPrefix('/Live'))
        listener = Tf.Notice.Register(Usd.Notice.ObjectsChanged, watch, stage)
        for size in (20, 40, 45, 40, 20):
            for locked in (True, False):
                frame = dict(trolley_m=3., hoist_m=6., size_ft=size, locked=locked)
                assert live.update(frame) and regular.update(frame)
                for attr in ('points', 'primvars:normals', 'extent'):
                    source = regular.hoist.GetChild('CAD').GetAttribute(attr)
                    assert source.Get() == live.hoist.GetChild('CAD').GetAttribute(attr).Get()
                geom = UsdGeom.Mesh(live.hoist.GetChild('CAD'))
                assert geom.GetNormalsInterpolation() == 'vertex'
                assert geom.GetNormalsAttr().Get() == geom.GetPrim().GetAttribute('primvars:normals').Get()
                assert len(geom.GetNormalsAttr().Get()) == len(geom.GetPointsAttr().Get())
                assert (live.rails_visible.Get() == 'inherited') == (size != 20)
                if size != 20:
                    source = regular.hoist.GetChild('ExtensionRails')
                    assert live.rails.GetPointsAttr().Get() == source.GetAttribute('points').Get()
        listener.Revoke()
        assert not resyncs


def check_cranes():
    source = Sdf.Layer.FindOrOpen((ROOT/'omniverse/scenes/waisi.usda').as_posix())
    session = vessel_session()
    mask = mask_demo_fleet(session)
    stage = Usd.Stage.Open(source, session)
    layer = Layer(stage, smooth=True, fleet_mask=mask, high_rate=True)
    view = MonitorView(stage, SimpleNamespace(camera_path=OVERVIEW), layer.clearance)
    site, (x, y), (a, b), _ = layer.survey._rtg_by_site['Yard_4C']
    key = 'rtg', 'H220'
    base = dict(kind='rtg', model='RTG', name='H220', good=True, site=site,
                yaw=math.degrees(math.atan2(b,a)), info={'mgRunning':'1'})
    def fix(now, delta=0., hoist=1500):
        return dict(base, x=x+a*delta, y=y+b*delta, timestamp=int(now*1000),
                    plc=dict(received=int(now*1000), values=dict(
                        ADDR_MTROLLEYPOS=42, ADDR_MHOISTPOS=hoist, ADDR_MH_SPR_LOCK_SEA=1,
                        ADDR_MH_SPR_LANDED_SEA=2, ADDR_MH_SPR_SIZE_SEA=2)))
    def apply(now, rows):
        layer.animate(now)
        layer.apply(rows, now)
        view.update(rows, 'subscribed')
        assert not layer.failed_rigs
    apply(1., [fix(1.)])
    assert view.select('rtg/H220')
    row = fix(1.2, .6)
    apply(1.2, [row])
    rig = layer.rigs[key]
    root = stage.GetPrimAtPath(device_path(row))
    assert key in layer.gantry_runs
    for i in range(1, 10):
        layer.animate(1.2 + i*.05)
        view.tick()
        expected = Gf.Vec3d(x+.6*a*i/9, y+.6*b*i/9, .112)
        assert Gf.IsClose(layer.objects[key][0].Get(), expected, 1.e-5)
        assert abs(view.center.Get()[0]-expected[0]) < 1.e-5
        assert abs(view.center.Get()[1]-expected[1]) < 1.e-5
    # A short feed gap expires the drive immediately but retains the
    # instance, with no old payload, selection row or trajectory on return.
    apply(1.7, [])
    assert key not in layer.drives and not layer.gantry_runs and key in layer.hidden
    assert UsdGeom.Imageable(root).ComputeVisibility() == 'invisible' and not view.rows
    apply(2.2, [dict(base, x=x, y=y)])
    assert layer.rigs[key] is rig and key not in layer.drives
    assert UsdGeom.Imageable(root).ComputeVisibility() == 'inherited' and rig.last == (0., 0., False)
    apply(2.5, [fix(2.5)])
    apply(2.7, [fix(2.7, hoist=1490)])
    layer.animate(2.75, pixel_scale=(0.,0.,1.))
    assert layer.deferred_tools == 1
    layer.animate(2.76, focus='rtg/H220', pixel_scale=(0.,0.,1.))
    assert not layer.deferred_tools
    apply(3., [])
    apply(18.1, [])
    assert not root and key not in layer.rigs
    # H103 has a nearby neighbour on its usual camera side. Frame from
    # the other side and never flip the shot on a neighbour dropout.
    qc = dict(kind='qc', model='QC', name='H103', x=0., y=0., yaw=0., good=True)
    view.update([qc, dict(qc, name='H102', x=-54.)], 'subscribed')
    assert view.select('qc/H103')
    view.tick()
    eye = view.transform.Get().ExtractTranslation()
    assert eye[0] > 0. and eye[1] > 0.
    view.update([dict(qc,x=1.)], 'subscribed')
    assert Gf.IsClose(view.transform.Get().ExtractTranslation()-eye, Gf.Vec3d(1,0,0), 1.e-6)
    check_markers(layer)
    check_ship_recovery(layer)
    view.close()
    layer.close()
    assert not source.dirty


def check_ship_recovery(layer):
    def vessel(call, with_box=True):
        record = ship('S01')
        record['info']['scheduleId'] = call
        record['slots'] = [slot(3, 0, 82)] if with_box else []
        return record
    fleet = layer.vessels
    row = vessel('A')
    path = device_path(row)
    layer.apply([row], 41.)
    deck = fleet.cache[path]
    body = layer.stage.GetPrimAtPath(path + '/Vessel/Body/CAD')
    assert body.IsInstance() and len(deck.boxes) == 1
    layer.apply([], 42.)
    assert path not in fleet.cache and not fleet.water.last
    assert UsdGeom.Imageable(body).ComputeVisibility() == 'invisible'
    layer.apply([vessel('A')], 43.)
    assert fleet.cache[path] is deck and UsdGeom.Imageable(body).ComputeVisibility() == 'inherited'
    layer.apply([], 44.)
    layer.apply([vessel('B', False)], 45.)
    assert fleet.cache[path] is not deck and not fleet.cache[path].boxes
    layer.apply([], 46.)
    layer.apply([], 61.)
    assert not fleet.cache and not fleet.dormant and not layer.stage.GetPrimAtPath(path)


def check_markers(layer):
    truck = dict(kind='vehicle', model='ITK', name='T', good=True, x=382.612,
                 y=-303.398, yaw=147.92, info=dict(vehicleSpeed=0.))
    path = device_path(truck)
    for i, pin in enumerate((False, True, False, True, False)):
        layer.apply([dict(truck, pin=pin)], 20.+i*.2)
        root = layer.stage.GetPrimAtPath(path)
        for part in ('CAD', 'Tractor', 'LiveDeckLocks', 'Status', 'Number'):
            assert (UsdGeom.Imageable(root.GetChild(part)).ComputeVisibility() == 'invisible') == pin
        if i == 1:
            marker = root.GetChild('Conflict')
        if i:
            assert marker and (UsdGeom.Imageable(marker).ComputeVisibility() == 'inherited') == pin
    assert not layer.static_trucks
    inferred = layer.inferred
    with Usd.EditContext(layer.stage, layer.stage.GetSessionLayer()):
        sample = {'rtg/H220': ('ITK', (100., 120., 0.))}
        inferred.draw(sample, 21.)
        ghost = layer.stage.GetPrimAtPath(inferred.path('rtg/H220'))
        inferred.draw({}, 22.)
        assert not inferred.shown and UsdGeom.Imageable(ghost).ComputeVisibility() == 'invisible'
        inferred.draw(sample, 23.)
        assert UsdGeom.Imageable(ghost).ComputeVisibility() == 'inherited'
        inferred.draw({}, 24.)
        inferred.draw({}, 39.)
        assert not ghost and not inferred.hidden


def check_screen_motion():
    stage = Usd.Stage.CreateInMemory()
    layer = Layer(stage, cad=False, smooth=True)
    assert vehicle_pixel_scale(None) is None
    key = 'vehicle', 'H1'
    row = dict(kind='vehicle', model='ITK', name=key[1], x=0., y=0., yaw=0., good=True)
    layer.apply([row], 1.)
    moved = dict(row, x=1.)
    layer.apply([moved], 1.2)
    layer.animate(1.22, pixel_scale=(0.,0.,1.))
    op = layer.objects[key][0]
    assert 0. < moved['x'] < .35 and key in layer.deferred and op.Get()[0] == 0.
    layer.animate(1.23, pixel_scale=(0.,0.,.02))
    assert not layer.deferred and op.Get()[0] == moved['x']
    layer.animate(1.25, pixel_scale=(0.,0.,1.))
    layer.animate(1.26, focus='vehicle/H1', pixel_scale=(0.,0.,1.))
    assert not layer.deferred and op.Get()[0] == moved['x']
    layer.animate(1.5, pixel_scale=(0.,0.,1.))
    assert op.Get()[0] == 1.
    layer.close()


if __name__ == '__main__':
    check_decks()
    check_quay_switches()
    check_screen_motion()
    check_cranes()
    print('Verified lock rows, wheel phase, projection, crane expiry, travel and follow cameras')
