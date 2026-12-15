"""USD frame boundaries for the protocol workbench's shared RTG renderer."""
from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / name) for name in ('services', 'omniverse/scripts', 'blender',
                                             'omniverse/extensions/smartport.agent_panel')]


def test_rtg_anchors_and_instances_publish_together_and_skip_unchanged_axes():
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import Gf, Sdf, Tf, UsdGeom
    from waigaoqiao_iecs_edge_rtgs import EdgeYardInstances
    from waigaoqiao_iecs_yard import survey_yard_sites

    stage = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/waisi.usda'))
    sites = [site for site in survey_yard_sites(stage) if site.rig][:30]
    session = stage.GetSessionLayer()
    yard = EdgeYardInstances(stage, session, '/World/WaigaoqiaoEdgeFleet', iso20=True)
    paths = {f'RTG{i:02}': yard.mount(f'RTG{i:02}', site) for i, site in enumerate(sites, 1)}
    yard.ready()
    notices = []
    listener = Tf.Notice.Register(Usd.Notice.ObjectsChanged,
                                  lambda event, sender: notices.append(set(event.GetChangedInfoOnlyPaths())), stage)
    try:
        positions = yard.path.AppendProperty('positions')
        scales = yard.path.AppendProperty('scales')
        rotations = {yard.path.AppendProperty(name) for name in ('orientations', 'orientationsf')}
        anchors = {Sdf.Path(path).AppendProperty('xformOp:translate:edgeGantry') for path in paths.values()}
        for key in paths:
            yard.move_metres(key, 1., 0., 0., 0.)
        # The last sample of a crane in the frame owns both its anchor and its CAD.
        yard.move_metres('RTG01', -2., 0., 0., 0.)
        assert not notices
        yard.flush()
        assert notices == [anchors | {positions}]
        cache = UsdGeom.XformCache()
        for i, (key, path) in enumerate(paths.items()):
            prim = stage.GetPrimAtPath(path)
            value = prim.GetAttribute('xformOp:translate:edgeGantry').Get()
            assert value[1] == pytest.approx(sites[i].station + (-2. if key == 'RTG01' else 1.))
            world = cache.GetLocalToWorldTransform(prim).ExtractTranslation()
            assert Gf.IsClose(Gf.Vec3d(yard.positions[i * yard.part_count]), world, .0005)

        for axes, changed in (
                ((-2., 3., 0., 0.), {positions}),
                ((-2., 3., -4., 0.), {positions, scales}),
                ((-2., 3., -4., 90.), rotations),
                ((-2., 3., -4., 90.), set()),
                ((-2., 0., 0., 0.), rotations | {positions, scales})):
            notices.clear()
            yard.move_metres('RTG01', *axes)
            yard.flush()
            yard.flush()
            assert notices == ([changed] if changed else [])
    finally:
        listener.Revoke()
        session.subLayerPaths.remove(yard.layer.identifier)
