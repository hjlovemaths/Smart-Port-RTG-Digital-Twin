"""Real USD camera and geometry checks for the floating AIV wait counter."""

from pathlib import Path
import sys
from types import SimpleNamespace as NS

import numpy as np
import pytest

pytest.importorskip('pxr.Usd')
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))
from waisi_aiv_seconds import FloatingSeconds, _digits, _glyph


def _setup():
    stage = Usd.Stage.CreateInMemory()
    layer = Sdf.Layer.CreateAnonymous()
    stage.GetSessionLayer().subLayerPaths.insert(0, layer.identifier)
    cam = UsdGeom.Camera.Define(stage, '/Camera')
    cam.CreateClippingRangeAttr((.1, 5000.))
    cam.CreateHorizontalApertureAttr(36.)
    cam.CreateVerticalApertureAttr(20.25)
    cam.CreateFocalLengthAttr(34.)
    op = cam.AddTransformOp()

    def look(eye):
        op.Set(Gf.Matrix4d(1.).SetLookAt(Gf.Vec3d(*eye), Gf.Vec3d(0., 0., 3.), Gf.Vec3d.ZAxis()).GetInverse())

    look((0., -35., 11.))
    truck = dict(floor=Gf.Vec3d(0., 0., 2.12), heading=0.)
    trucks = NS(vehicles={'AIV01': truck}, short_slot_forward=lambda _: 3.05)
    inspector = NS(active={'AIV01': ()}, tracks={'AIV01': NS(reason='等待路权', wait_s=0.)},
                   scene=NS(trucks=trucks, loads={}))
    display = FloatingSeconds(stage, layer, '/World/Timers')
    viewport = NS(camera_path='/Camera', resolution=(1920, 1080))
    return stage, layer, look, inspector, viewport, display


def _vertices(stage):
    mesh = UsdGeom.Mesh.Get(stage, '/World/Timers/Digits')
    assert mesh.ComputeVisibility() == 'inherited'
    vertices = np.asarray(mesh.GetPointsAttr().Get())
    assert np.isfinite(vertices).all()
    indices = mesh.GetFaceVertexIndicesAttr().Get()
    assert len(indices) == sum(mesh.GetFaceVertexCountsAttr().Get())
    assert sorted(set(indices)) == list(range(len(vertices)))
    return vertices


def test_whole_seconds_without_padding_when_waiting_and_no_static_writes():
    stage, layer, _, inspector, vp, display = _setup()
    track = inspector.tracks['AIV01']
    original = stage.GetRootLayer().ExportToString()
    display.tick(inspector, vp)
    assert not stage.GetPrimAtPath('/World/Timers')
    for elapsed in (1., 2., 3., 65.7, 127., 1000.):
        track.wait_s = elapsed
        display.tick(inspector, vp)
        assert [text for text, _, _ in display._anchors(inspector)] == [str(int(elapsed))]
        _vertices(stage)
    snapshot = display.last
    track.wait_s = 1000.9
    display.tick(inspector, vp)
    assert display.last is snapshot
    track.reason = ''
    display.tick(inspector, vp)
    assert UsdGeom.Imageable(stage.GetPrimAtPath('/World/Timers')).ComputeVisibility() == 'invisible'
    assert original == stage.GetRootLayer().ExportToString()


def test_rotating_the_camera_keeps_digits_facing_viewer_and_above_load():
    stage, layer, look, inspector, vp, display = _setup()
    inspector.tracks['AIV01'].wait_s = 86.
    inspector.scene.loads['AIV01'] = 'BOX'
    for eye in [(0., -35., 11.), (36., 27., 46.), (-33., 63., 9.)]:
        look(eye)
        display.tick(inspector, vp)
        points = _vertices(stage)
        assert points[:,2].min() > 2.12 + 2.591
        assert np.allclose(points[:,0:2].mean(0), (6.1924, 0.), atol=.22)
        normal = UsdGeom.Camera.Get(stage, '/Camera').GetCamera().transform.GetRow3(2)
        assert np.ptp(points @ np.asarray(normal)) < .0001
        shadow = UsdGeom.Mesh.Get(stage, '/World/Timers/Outline')
        side = np.asarray(shadow.GetPointsAttr().Get())
        assert np.ptp(side @ np.asarray(normal)) > .014
    display.hide()
    assert display.last is None
    display.tick(inspector, vp)
    _vertices(stage)


def test_digits_follow_front_lamp_through_turns_and_load_changes():
    stage, _, _, inspector, vp, display = _setup()
    truck = inspector.scene.trucks.vehicles['AIV01']
    prim = truck['prim'] = UsdGeom.Xform.Define(stage, '/AIV').GetPrim()
    local = Gf.Vec3d(1., -5., -.24)
    prim.CreateAttribute('vehicle:beaconMountLocal', Sdf.ValueTypeNames.Double3).Set(local)
    prim.CreateAttribute('vehicle:rearBeaconMountLocal', Sdf.ValueTypeNames.Double3).Set(-local)
    inspector.tracks['AIV01'].wait_s = 328.
    for angle in (0, 33, 90, 180):
        pose = Gf.Matrix4d(1.).SetRotate(Gf.Rotation(Gf.Vec3d.ZAxis(), angle))
        truck['pose'] = pose.SetTranslateOnly(Gf.Vec3d(2., 1., 2.12))
        lamp = pose.Transform(local)
        for load in ({}, {'AIV01': 'BOX'}):
            inspector.scene.loads = load
            display.tick(inspector, vp)
            anchor, _, text, _ = display.last[-1][0]
            assert anchor[:2] == lamp[:2]
            assert text == '328' and anchor[2] > lamp[2] + (2.591 if load else 0.)


def test_shared_meshes_for_the_fleet_with_distance_and_overlap_culling():
    stage, layer, look, inspector, vp, display = _setup()
    look((0., -68., 109.))
    for i in range(50):
        k = f'AIV{i+1:02}'
        inspector.active[k] = ()
        inspector.tracks[k] = NS(reason='等待', wait_s=70.+i)
        p = ((i%25-12)*4.2, -10.+(i//25)*21., 2.12)
        inspector.scene.trucks.vehicles[k] = dict(floor=p, heading=0.)
    display.tick(inspector, vp)
    assert len(display.last[-1]) == 50
    assert len([p for p in stage.Traverse() if p.IsA(UsdGeom.Mesh)]) == 3
    inspector.scene.trucks.vehicles['AIV02'] = inspector.scene.trucks.vehicles['AIV01']
    display.tick(inspector, vp)
    assert len(display.last[-1]) == 49
    look((0., -500., 1500.))
    display.tick(inspector, vp)
    assert display.last is None


def test_number_clears_the_fleet_plate_in_a_trailing_view():
    stage, _, look, inspector, vp, display = _setup()
    look((-31., 0., 18.))
    inspector.tracks['AIV01'].wait_s = 61.3
    display.tick(inspector, vp)
    camera = UsdGeom.Camera.Get(stage, vp.camera_path).GetCamera().frustum
    matrix = camera.ComputeViewMatrix() * camera.ComputeProjectionMatrix()
    roof = matrix.Transform(Gf.Vec3d(6.85, 0., 2.12))
    assert min(matrix.Transform(Gf.Vec3d(*map(float, p)))[1] for p in _vertices(stage)) > roof[1]
    assert display.last[-1][0][2] == '61'


def test_pick_on_stroke_or_keyline_returns_visible_vehicle_only():
    stage, _, look, inspector, vp, display = _setup()
    inspector.tracks['AIV01'].wait_s = 79.
    inspector.active['AIV02'] = ()
    inspector.tracks['AIV02'] = NS(reason='等待', wait_s=79.)
    inspector.scene.trucks.vehicles['AIV02'] = dict(floor=(5., 0., 2.12), heading=0.)
    for eye in [(0., -35., 11.), (27., -47., 55.)]:
        look(eye)
        display.tick(inspector, vp)
        assert display.pick(None) is None
        for path in ('Digits', 'Outline', 'Halo'):
            points = UsdGeom.Mesh.Get(stage, '/World/Timers/' + path).GetPointsAttr().Get()
            for p in points:
                assert display.pick(p) == ('AIV01' if p[0] < 6.1924+2.5 else 'AIV02')
            assert display.pick((35., 6., 0.)) is None
    display.hide()
    assert display.pick(points[-1]) is None


def test_outline_light_tubes_use_continuous_closed_rings_and_no_interior_cards():
    for digit, expected_loops in zip('0123456789', (2, 1, 1, 1, 2, 1, 2, 1, 3, 2)):
        vertices, sizes = _digits(digit)
        assert len(sizes) == expected_loops
        for (xy, _), profile in zip(_glyph(digit), np.split(vertices, np.cumsum(sizes)[:-1], axis=1)):
            tangent = np.roll(xy, -1, axis=0) - xy
            edges = np.roll(profile, -1, axis=1) - profile
            # Every segment of every bevel, including tight corners, travels
            # in the original direction. A collapsed miter would flip a quad.
            assert np.all(np.sum(tangent * edges[:, :, :2], axis=2) > 0.)
            assert np.allclose(profile[:2, :, :2].mean(0), xy, atol=1.e-6)


def test_idle_preview_is_static_and_never_creates_a_real_hold():
    stage, _, _, inspector, vp, display = _setup()
    inspector.active.clear()
    inspector.tracks.clear()
    display.tick(inspector, vp, preview=('AIV01', 28))
    assert display.last[-1][0][2:] == ('28', 'AIV01')
    assert not inspector.active and not inspector.tracks
    _vertices(stage)
    for name, bands in [('Digits', 1), ('Outline', 5), ('Halo', 1)]:
        mesh = UsdGeom.Mesh.Get(stage, '/World/Timers/' + name)
        assert UsdGeom.PrimvarsAPI(mesh).GetPrimvar('doNotCastShadows').Get()
        points = mesh.GetPointsAttr().Get()
        indices = np.asarray(mesh.GetFaceVertexIndicesAttr().Get()).reshape(-1, 4)
        assert indices.min() >= 0 and indices.max() < len(points)
        assert len(indices) * (bands + 1) == len(points) * bands
        # Adjacent faces reuse both endpoints; every tube closes on itself.
        assert set(indices[:, 0]) == set(indices[:, 1])
        assert set(indices[:, 3]) == set(indices[:, 2])
        shader = UsdShade.Shader.Get(stage, '/World/Timers/' + name + '/Paint/Surface')
        color = shader.GetInput('emissiveColor').Get()
        assert color[2] > color[1] > color[0]
    assert 0. < shader.GetInput('opacity').Get() < .5
    display.tick(inspector, vp)
    assert display.last is None
