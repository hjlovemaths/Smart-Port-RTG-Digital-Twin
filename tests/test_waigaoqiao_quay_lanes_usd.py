"""Check the six painted quay lanes against the native rails and STS01 stop."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'omniverse/scripts'))


def test_painted_quay_lanes_fit_between_the_native_sts_rails():
    pytest.importorskip('pxr')
    from pxr import Gf, Usd, UsdGeom

    from build_waigaoqiao_ground import ROAD_Z, east_north, quay_coordinates
    from waigaoqiao_driving import SurveyPavement
    from waigaoqiao_iecs_vehicles import quay_deck

    stage = Usd.Stage.Open(str(ROOT / 'outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda'))
    markings = stage.GetPrimAtPath('/World/QuayLaneMarkings')
    centers = list(markings.GetAttribute('smartPort:laneCenters').Get())
    width = markings.GetAttribute('smartPort:laneWidth').Get()
    assert len(centers) == 6
    assert width == pytest.approx(3.50)
    median = markings.GetAttribute('smartPort:medianWidth').Get()
    assert median == pytest.approx(3.08)
    assert [a - b for a, b in zip(centers, centers[1:])] == pytest.approx([width, width, width + median, width, width])
    handoff = markings.GetAttribute('smartPort:handoffAcross').Get()
    assert handoff == pytest.approx(centers[0], abs=.002)
    assert handoff == pytest.approx(quay_coordinates(quay_deck(stage)[:2])[1], abs=.02)

    cache = UsdGeom.XformCache()
    rails = UsdGeom.BasisCurves.Get(stage, '/World/WaigaoqiaoProjectRails')
    transform = cache.GetLocalToWorldTransform(rails.GetPrim())
    rail_points = [quay_coordinates(transform.Transform(Gf.Vec3d(point))[:2])[1]
                   for point in rails.GetPointsAttr().Get()]
    land, sea = min(rail_points), max(rail_points)
    assert (land, sea) == pytest.approx((739.85, 768.50), abs=.002)
    for number in range(1, 17):
        crane = stage.GetPrimAtPath(f'/World/ImportedCranes/STS_{number:02d}')
        pose = cache.GetLocalToWorldTransform(crane)
        assert quay_coordinates(pose.ExtractTranslation()[:2])[1] == pytest.approx((land + sea) / 2, abs=.002)
        assert crane.GetAttribute('sts:trackGaugeMeters').Get() == pytest.approx(sea - land, abs=.002)
        assert pose.TransformDir(Gf.Vec3d.XAxis()).GetLength() == pytest.approx(.001 * (sea - land) / 35., abs=1e-7)
        spreader = crane.GetChild('HongKongSpreader').GetChild('spreader')
        spreader_scale = cache.GetLocalToWorldTransform(spreader).TransformDir(Gf.Vec3d.XAxis()).GetLength()
        assert spreader_scale == pytest.approx(.001, abs=1e-7)

    white = UsdGeom.Mesh(markings.GetChild('WhiteLaneLines'))
    assert not markings.GetChild('YellowHatches')
    assert white.GetFaceVertexCountsAttr().Get()
    white_to_world = cache.GetLocalToWorldTransform(white.GetPrim())
    points = [quay_coordinates(white_to_world.Transform(Gf.Vec3d(point))[:2])[1]
              for point in white.GetPointsAttr().Get()]
    rail_half_width = rails.GetWidthsAttr().Get()[0] / 2
    assert land + rail_half_width < min(points) < max(points) < sea - rail_half_width
    edges = list(markings.GetAttribute('smartPort:laneEdges').Get())
    assert edges[-1] - edges[0] == pytest.approx(6 * width + median)
    assert (sea - edges[-1]) == pytest.approx(edges[0] - land, abs=.002)
    for cross in (edges[0], edges[-1]):
        assert any(abs(point - (cross - .065)) < .002 for point in points)
        assert any(abs(point - (cross + .065)) < .002 for point in points)
    yellow = UsdGeom.Mesh(markings.GetChild('MedianWarning'))
    assert yellow.GetFaceVertexCountsAttr().Get()
    yellow_to_world = cache.GetLocalToWorldTransform(yellow.GetPrim())
    median_points = [quay_coordinates(yellow_to_world.Transform(Gf.Vec3d(point))[:2])[1]
                     for point in yellow.GetPointsAttr().Get()]
    assert min(median_points) == pytest.approx(edges[1], abs=.002)
    assert max(median_points) == pytest.approx(edges[2], abs=.002)

    # The entire first lane reaches the same paved road height as the handoff.
    point = east_north((-237., edges[-1] - .10))
    pavement = SurveyPavement(stage, targets=[point])
    assert pavement.height(*point) == pytest.approx(ROAD_Z)
