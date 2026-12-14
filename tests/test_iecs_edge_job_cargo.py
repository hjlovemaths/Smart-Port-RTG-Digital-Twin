"""Verify the actual cargo vertices rather than the approximate display bounds."""

from pathlib import Path
import math
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / name) for name in ('services', 'omniverse/scripts', 'blender',
             'omniverse/extensions/smartport.agent_panel')]


def test_protocol_20ft_cargo_keeps_full_width_and_follows_the_front_seat():
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import Gf, UsdGeom
    from waigaoqiao_iecs_edge_jobs import EdgeJobScene
    from waigaoqiao_iecs_vehicles import SurveyFleet

    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    original = stage.GetRootLayer().ExportToString()
    scene = EdgeJobScene(stage)
    try:
        scene.trucks = SurveyFleet(stage, scene.layer, hide_original=False)
        for key in ('AIV27', 'EXT-001'):
            scene.trucks.spawn(key, (0, 0, 1), 0., instance_body=True)
            scene.show_load(key, None)
            assert key not in scene.boxes
            scene.show_load(key, 'IECS0000031')
            cargo = scene.boxes[key]
            for angle in (0., 1.2, -2.8):
                scene.trucks.move(key, (11, -35, 1.7), angle)
                forward = Gf.Vec3d(math.cos(angle), math.sin(angle), 0.)
                across = Gf.Vec3d(-forward[1], forward[0], 0.)
                center = scene.trucks.deck(key) + forward*scene.trucks.short_slot_forward('front')
                cache = UsdGeom.XformCache()
                points = []
                for part in Usd.PrimRange(cargo.GetPrim(), Usd.TraverseInstanceProxies()):
                    mesh = UsdGeom.Mesh(part)
                    if not mesh:
                        continue
                    refs = part.GetMetadata('references').GetAppliedItems()
                    source = stage.GetPrimAtPath(refs[0].primPath)
                    assert str(source.GetPath()).startswith('/World/PortPopulation/Models/C20_')
                    assert mesh.GetDisplayColorAttr().Get() == UsdGeom.Mesh(source).GetDisplayColorAttr().Get()
                    matrix = cache.GetLocalToWorldTransform(part)
                    points.extend(matrix.Transform(Gf.Vec3d(p))-center for p in mesh.GetPointsAttr().Get())
                assert points
                for axis, expected in ((forward, (-3.029, 3.029)), (across, (-1.219, 1.219)),
                                       (Gf.Vec3d.ZAxis(), (0., 2.591))):
                    coords = [p*axis for p in points]
                    assert (min(coords), max(coords)) == pytest.approx(expected, abs=.006)
            assert cargo.GetPrim().GetAttribute('iecs:container').Get() == 'IECS0000031'
            scene.show_load(key, None)
            assert cargo.ComputeVisibility() == UsdGeom.Tokens.invisible
        assert scene.boxes['AIV27'].GetPrim().GetPrototype() == scene.boxes['EXT-001'].GetPrim().GetPrototype()
    finally:
        scene.close()
    assert stage.GetRootLayer().ExportToString() == original
