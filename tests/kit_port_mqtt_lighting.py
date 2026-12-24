"""Offline checks of the production quay and vehicle lights on the Waisi stage."""
import math
from pathlib import Path
import sys

from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdShade

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'omniverse/scripts'), str(ROOT/'services')]
from port_mqtt_layer import Layer, device_path
from port_mqtt_quay import AXIS, CENTERS, QUAY_YAW
from port_mqtt_vessels import vessel_session
from port_mqtt_waisi import mask_demo_fleet
from waisi_streetlights import set_streetlights


def fixture():
    # Three non-adjacent painted lanes, between the wheel assemblies of one QC.
    a, b = AXIS
    def pose(name, model, v, kind='vehicle', **extra):
        return dict(kind=kind, name=name, model=model, good=True, info={}, yaw=QUAY_YAW,
                    x=30*a-v*b, y=30*b+v*a, **extra)
    return [pose('H101', 'QC', 754.175, 'qc', site='quay'),
            pose('H321', 'ITK', CENTERS[0]), pose('OTK1', 'OTK', CENTERS[2]),
            pose('H859', 'AIV', CENTERS[4])]


def disks(root):
    return [p for p in Usd.PrimRange(root, Usd.TraverseInstanceProxies()) if p.IsA(UsdLux.DiskLight)]


def world(prim):
    return UsdGeom.XformCache().GetLocalToWorldTransform(prim)


def beam(light, mount):
    local = world(light) * world(mount).GetInverse()
    return local.ExtractTranslation(), local.TransformDir(-Gf.Vec3d.ZAxis()).GetNormalized()


def check_quay(root):
    rig = root.GetChild('WorkLights')
    lamps = disks(rig)
    assert len(lamps) == 4
    corners, covered = set(), set()
    for lamp in lamps:
        pos, direction = beam(lamp, root)
        x, y, z = pos
        assert abs(abs(x)-8.43) < .1 and abs(abs(y)-6.79) < .1 and abs(z-11.35) < .1
        assert direction[2] < 0 and direction[0]*x < 0
        corners.add((x > 0, y > 0))
        angle = UsdLux.ShapingAPI(lamp).GetShapingConeAngleAttr().Get()
        for lane in CENTERS:
            ray = Gf.Vec3d(0., lane-754.175, -.105) - pos
            if Gf.Dot(direction, ray.GetNormalized()) > math.cos(math.radians(angle)):
                covered.add(lane)
    assert len(corners) == 4 and covered == set(CENTERS)
    patch = rig.GetChild('GroundReturn')
    assert beam(patch, root)[1][2] > .9
    return lamps + [patch]


def check_vehicle(layer, row, root):
    tractor = root.GetChild('Tractor')
    mount = root if row['model'] == 'AIV' else tractor
    assert mount.GetChild('CAD').IsInstance()
    head = mount.GetChild('Headlights')
    tail = root.GetChild('Taillights')
    lamps = list(head.GetChild('Beams').GetChildren())
    assert len(lamps) == 2
    assert all(light.IsA(UsdLux.SphereLight) and UsdLux.SphereLight(light).GetTreatAsPointAttr().Get()
               for light in lamps)
    poses = [beam(p, mount) for p in lamps]
    assert poses[0][0][1] * poses[1][0][1] < 0
    assert all(d[0] > .8 and d[2] < 0 for _, d in poses)
    for lamp, (origin, direction) in zip(lamps, poses):
        # The centre of the dipped beam reaches the lane ahead of the bumper.
        assert 4. < (origin[2]+.06)*direction[0]/-direction[2] < 7.
        assert not UsdLux.ShadowAPI(lamp).GetShadowEnableAttr().Get()
    tip = {'ITK': 7.58, 'OTK': 8.62, 'AIV': 6.20}[row['model']]
    for rig, parent, end in ((head, mount, tip), (tail, root, -tip)):
        lens = rig.GetChild('Lenses')
        local = world(lens) * world(parent).GetInverse()
        points = [local.Transform(Gf.Vec3d(p)) for p in UsdGeom.Mesh(lens).GetPointsAttr().Get()]
        assert all(abs(p[0]-end) < .25 for p in points)
        assert min(p[1] for p in points) < -.5 and max(p[1] for p in points) > .5
        material = UsdShade.MaterialBindingAPI(lens).ComputeBoundMaterial()[0]
        color = material.ComputeSurfaceSource()[0].GetInput('emissiveColor').Get()
        assert color[0] > 0 and (color[0] > 2*color[1] if end < 0 else color[1] > 0)
    if tractor:
        before = world(lamps[0])
        with Usd.EditContext(layer.stage, layer.stage.GetSessionLayer()):
            layer.steering['vehicle', row['name']].write((15., 19., 17.))
        assert not Gf.IsClose(before, world(lamps[0]), 1e-5)
        for lamp, (pos, direction) in zip(lamps, poses):
            actual, axis = beam(lamp, tractor)
            assert Gf.IsClose(actual, pos, 1e-5) and Gf.IsClose(axis, direction, 1e-5)
    return lamps + [head.GetChild('Lenses'), tail.GetChild('Lenses')]


def verify():
    source = Sdf.Layer.FindOrOpen((ROOT/'omniverse/scenes/waisi.usda').as_posix())
    session = vessel_session()
    mask = mask_demo_fleet(session)
    stage = Usd.Stage.Open(source, session)
    assert not stage.GetPrimAtPath('/World/ImportedCranes').IsActive()
    layer = Layer(stage, smooth=True, fleet_mask=mask)
    templates = '/World/KitDaylight/MonitorLights'

    def frame(now, fraction, pin=False):
        with Usd.EditContext(stage, stage.GetSessionLayer()):
            set_streetlights(stage, fraction)
        rows = fixture()
        if pin:
            for row in rows:
                row['pin'] = True
        layer.apply(rows, now)
        assert all(bool(r.get('pin')) == pin for r in rows)
        return rows

    try:
        rows = frame(1., 1.)
        roots = [stage.GetPrimAtPath(device_path(r)) for r in rows]
        assert stage.GetPrimAtPath(templates) and all(r.GetChild('CAD').IsInstance() for r in roots)
        lights = check_quay(roots[0])
        for row, root in zip(rows[1:], roots[1:]):
            lights.extend(check_vehicle(layer, row, root))
        paths = [p.GetPath() for p in lights]
        def visible(path):
            p = stage.GetPrimAtPath(path)
            return bool(p) and UsdGeom.Imageable(p).ComputeVisibility() != 'invisible'
        def powers():
            return [stage.GetPrimAtPath(path).GetAttribute('inputs:intensity').Get()
                    if visible(path) else 0. for path in emitters]
        emitters = [p.GetPath() for p in lights if p.HasAPI(UsdLux.LightAPI)]
        assert len(emitters) == 11 and all(map(visible, paths))
        night = powers()
        with Usd.EditContext(stage, stage.GetSessionLayer()):
            camera = UsdGeom.Camera.Define(stage, '/World/LightingTestCamera')
            move = camera.AddTranslateOp()
            for height, expected in ((200., 0), (175., 0), (25., 3), (175., 3)):
                move.Set(Gf.Vec3d(rows[0]['x'], rows[0]['y'], height))
                layer.lighting.update(layer.objects, camera.GetPath())
                assert layer.lighting.summary(rows)['low_beam_pairs'] == expected
                assert sum(map(visible, emitters)) == 5 + 2*expected
                assert all(visible(p) for p in paths if p.name == 'Lenses')
            stage.RemovePrim(camera.GetPath())
        frame(2., .5)
        assert all(0 < dim < full for dim, full in zip(powers(), night))
        frame(3., 0.)
        assert not any(powers())
        frame(4., 1., pin=True)
        assert not any(map(visible, paths))
        frame(5., 1.)
        assert all(map(visible, paths)) and powers() == night
        layer.apply([], 6.)
        assert not any(map(visible, paths))
        layer.apply([], 22.)
        assert not any(stage.GetPrimAtPath(device_path(r)) for r in rows)
        assert not layer.lighting.beams
    finally:
        layer.close()
    assert not stage.GetPrimAtPath(templates) and not source.dirty
    assert stage.GetPrimAtPath('/World/ImportedCranes').IsActive()
    print('Verified QC lane coverage, steering, lens positions, dimming, pins and cleanup')


if __name__ == '__main__':
    verify()
