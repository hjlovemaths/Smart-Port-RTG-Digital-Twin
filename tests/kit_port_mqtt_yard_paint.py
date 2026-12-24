"""Offline Waisi regression for the painted lanes between neighbouring RTG tracks."""
import math
from pathlib import Path
import sys

from pxr import Gf, Usd, UsdGeom

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'omniverse/scripts'), str(ROOT/'blender')]
from port_mqtt_yard_paint import ARROWS, WHITE, install
from port_mqtt_clearance import PortClearance
from port_mqtt_layer import _yard_clearance
from waigaoqiao_iecs import LocalENU, shapefile_features


def lamp_islands(stage):
    """Independently locate the full-length strips using the rendered lamp bases."""
    cache = UsdGeom.XformCache()
    centers = []
    for lamp in stage.GetPrimAtPath('/World/WaigaoqiaoReferenceFacilities/Lighting/Yard').GetChildren():
        footing = lamp.GetChild('Footing')
        if footing and UsdGeom.Imageable(footing).ComputeVisibility() != 'invisible':
            world = cache.GetLocalToWorldTransform(footing)
            vertices = [world.Transform(Gf.Vec3d(p)) for p in footing.GetAttribute('points').Get()]
            centers.append(tuple((min(a)+max(a))/2 for a in zip(*vertices))[:2])
    project = LocalENU(121.6457, 31.3348)
    lanes = {}
    for row, parts in shapefile_features(ROOT/'doc/map/iecs/lane_vector.shp'):
        if row['lv_fc'] != '3' or row['dummy'] != '2' or len(parts) != 1 or len(parts[0]) != 2:
            continue
        (x, y), (u, v) = map(project, parts[0])
        length = math.hypot(u-x, v-y)
        a, b = (u-x)/length, (v-y)/length
        if any(0 < (px-x)*a+(py-y)*b < length and abs((py-y)*a-(px-x)*b) < .5
               for px, py in centers):
            assert row['num'] == '2'
            lanes[row['lvid']] = x, y, a, b, length
    assert len(lanes) == 36
    return lanes


def faces(prim):
    counts = prim.GetAttribute('faceVertexCounts').Get()
    indices = prim.GetAttribute('faceVertexIndices').Get()
    start = 0
    for count in counts:
        yield tuple(indices[start:start+count])
        start += count
    assert start == len(indices)


def arrows(prim):
    ids = prim.GetAttribute('iecs:sourceIds').Get()
    turns = prim.GetAttribute('iecs:arrowManeuvers').Get()
    index = prim.GetAttribute('primvars:iecs:sourceIndex').Get()
    assert len(ids) == len(turns) == prim.GetAttribute('iecs:arrowCount').Get()
    assert set(index) == set(range(len(ids)))
    return [(ids[i], turns[i], f) for i, f in zip(index, faces(prim), strict=True)]


def verify():
    stage = Usd.Stage.Open((ROOT/'omniverse/scenes/waisi.usda').as_posix())
    session = stage.GetSessionLayer()
    original = session.ExportToString()
    lanes = lamp_islands(stage)
    closed = PortClearance(stage, _yard_clearance()).medians.lane_ids
    assert closed == set(lanes)
    paint = stage.GetPrimAtPath(ARROWS)
    white = stage.GetPrimAtPath(WHITE)
    previous_arrows = arrows(paint)
    previous_lines = list(faces(white))
    normals = white.GetAttribute('normals').Get()
    points = white.GetAttribute('points').Get()
    tracks = [p for p in stage.GetPrimAtPath('/World').GetChildren()
              if p.GetName().endswith('_RTGTireMarkings') or p.GetName() == 'YellowMarkings']
    assert len(tracks) == 82
    overlay = install(stage, closed)
    try:
        assert arrows(paint) == [item for item in previous_arrows if item[0] not in lanes]
        assert len(previous_arrows) - len(arrows(paint)) == 306
        # No yellow safety markings or RTG tracks may receive opinions.
        assert all(not overlay.layer.GetPrimAtPath(p.GetPath()) for p in tracks)
        kept = list(faces(white))
        dropped = set(previous_lines)-set(kept)
        assert len(dropped) == len(previous_lines)-len(kept) == 72
        assert white.GetAttribute('points').Get() == points
        assert UsdGeom.Mesh(white).GetNormalsInterpolation() == 'faceVarying'
        start, expected = 0, []
        for face in previous_lines:
            if face not in dropped:
                expected.extend(normals[start:start+len(face)])
            start += len(face)
        assert list(white.GetAttribute('normals').Get()) == expected
        # Each omitted face must be one of exactly two parallel strokes
        # about 4.09 m from a lamp row, covering its full length.
        removed = set()
        for face in dropped:
            assert len(face) == 4
            for lane, (x, y, a, b, length) in lanes.items():
                offsets = [(points[j][0]-x, points[j][1]-y) for j in face]
                station = [dx*a+dy*b for dx, dy in offsets]
                cross = [dy*a-dx*b for dx, dy in offsets]
                if (abs(min(station)) < .01 and abs(max(station)-length) < .01
                        and all(4. < abs(k) < 4.2 for k in cross)):
                    removed.add((lane, cross[0] > 0))
        assert removed == {(lane, side) for lane in lanes for side in (False, True)}
        assert not stage.GetCompositionErrors()
    finally:
        overlay.close()
    assert arrows(paint) == previous_arrows and list(faces(white)) == previous_lines
    assert session.ExportToString() == original and not stage.GetRootLayer().dirty
    print('Verified 36 lamp islands, 72 inner white lines, unchanged RTG tracks and reversible paint')


if __name__ == '__main__':
    verify()
