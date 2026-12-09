"""Trace the published quay and yard arrows back to the raw IECS lane graph."""

from collections import defaultdict
from itertools import accumulate
from math import dist
from pathlib import Path
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "blender"))


@pytest.fixture(scope="module")
def lane_graph():
    from waigaoqiao_iecs import LocalENU, shapefile_features

    project = LocalENU(121.6457, 31.3348)
    physical = {}
    turns = defaultdict(set)
    for record, parts in shapefile_features(ROOT / "doc/map/iecs/lane_vector.shp"):
        if record["dummy"] == "1":
            turns[record["slnid"]].add(record["direction"])
        elif record["dummy"] == "2":
            start, end = (tuple(round(value, 2) for value in project(point))
                          for point in (parts[0][0], parts[0][-1]))
            physical[record["lvid"]] = ((start, end), record["elnid"])
    return physical, turns


@pytest.mark.parametrize(("scene", "arrow_path"), [
    ("outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda", "/World/PortDirectionalArrows"),
    ("omniverse/scenes/waigaoqiao_ground.usdc", "/World/WaigaoqiaoGround/Markings/DirectionalArrows"),
    ("omniverse/scenes/waigaoqiao_cad_review/waigaoqiao_survey_context.usdc",
     "/World/WaigaoqiaoGround/Markings/DirectionalArrows"),
])
def test_published_arrows_match_the_lane_graph(scene, arrow_path, lane_graph):
    Usd = pytest.importorskip("pxr.Usd")
    UsdGeom = pytest.importorskip("pxr.UsdGeom")
    Gf = pytest.importorskip("pxr.Gf")
    stage = Usd.Stage.Open(str(ROOT / scene))
    assert not stage.GetCompositionErrors()

    old_arrows = stage.GetPrimAtPath("/World/DirectionalArrows")
    assert not old_arrows or not old_arrows.IsActive() or (
        UsdGeom.Imageable(old_arrows).ComputeVisibility() == UsdGeom.Tokens.invisible
    )

    mesh = UsdGeom.Mesh.Get(stage, arrow_path)
    assert mesh and UsdGeom.Imageable(mesh).ComputeVisibility() != UsdGeom.Tokens.invisible
    prim = mesh.GetPrim()
    source_ids = list(prim.GetAttribute("iecs:sourceIds").Get())
    maneuvers = list(prim.GetAttribute("iecs:arrowManeuvers").Get())
    assert prim.GetAttribute("iecs:sourceLayer").Get() == "lane_vector.shp"
    assert len(set(source_ids)) == len(source_ids) == len(maneuvers) == prim.GetAttribute("iecs:arrowCount").Get()
    assert source_ids

    source_index = UsdGeom.PrimvarsAPI(prim).GetPrimvar("iecs:sourceIndex")
    assert source_index.GetInterpolation() == UsdGeom.Tokens.uniform
    face_to_source = source_index.ComputeFlattened()
    face_sizes = mesh.GetFaceVertexCountsAttr().Get()
    assert len(face_to_source) == len(face_sizes)
    assert set(face_to_source) == set(range(len(source_ids)))

    physical, turns = lane_graph
    by_endpoints = {endpoints: source_id for source_id, (endpoints, _) in physical.items()}
    transform = UsdGeom.XformCache().GetLocalToWorldTransform(prim)
    points = mesh.GetPointsAttr().Get()
    indices = mesh.GetFaceVertexIndicesAttr().Get()
    approach_positions = {}
    for source, start, stop in zip(face_to_source, accumulate(face_sizes, initial=0), accumulate(face_sizes)):
        if source in approach_positions:
            continue
        # The first quad is the common arrow stem, independent of the set of branches.
        corners = [transform.Transform(Gf.Vec3d(points[index])) for index in indices[start:stop]]
        approach_positions[source] = tuple(sum(point[axis] for point in corners) / len(corners) for axis in (0, 1))
    source_positions = dict(zip(source_ids, (approach_positions[i] for i in range(len(source_ids)))))

    for source_id, encoded in zip(source_ids, maneuvers):
        endpoints, terminal = physical[source_id]
        assert set(encoded.split(",")) == turns.get(terminal), source_id
        opposite = by_endpoints.get(endpoints[::-1])
        if opposite and opposite != source_id:
            assert encoded != "1", source_id
            if opposite in source_positions:
                assert dist(source_positions[source_id], source_positions[opposite]) >= 5., (source_id, opposite)
