"""Remove arrows and white lane strokes on the live yard's lamp islands."""
import math
from pathlib import Path

from pxr import Gf, Sdf, UsdGeom

MAP = Path(__file__).resolve().parents[2]/'doc/map/iecs'
ARROWS = '/World/PortDirectionalArrows'
WHITE = '/World/WhiteMarkings'


def _islands(lane_ids):
    from waigaoqiao_iecs import LocalENU, shapefile_features

    # Lane 2 on a yard road shares its two white strokes with lanes 1 and 3.
    # Match the divider IDs, leaving their outer edges and RTG tracks intact.
    lanes, boundaries = set(), set()
    for row, _ in shapefile_features(MAP/'lane_vector.shp'):
        if (row['lvid'] in lane_ids and row['lv_fc'] == '3' and
                row['dummy'] == '2' and row['num'] == '2'):
            lanes.add(row['lvid'])
            boundaries.update((row['lldid'], row['rldid']))
    project = LocalENU(121.6457, 31.3348)
    lines = []
    for row, parts in shapefile_features(MAP/'lane_divider.shp'):
        if (row['ldid'] in boundaries and row['logical'] == '1' and row['color'] == '1'
                and len(parts) == 1 and len(parts[0]) == 2):
            lines.append(tuple(project(p) for p in parts[0]))
    return lanes, lines


def _set(spec, attr, value):
    Sdf.AttributeSpec(spec, attr.GetName(), attr.GetTypeName(), attr.GetVariability(),
                      attr.IsCustom()).default = value


def _filter_faces(layer, mesh, counts, indices, keep):
    # Retain the point buffer and material bindings. The Blender-exported
    # white strokes carry a normal per corner, including at trimmed junctions.
    spec = Sdf.CreatePrimInLayer(layer, mesh.GetPath())
    corners = []
    start = 0
    for size, retain in zip(counts, keep):
        if retain:
            corners.extend(range(start, start+size))
        start += size
    _set(spec, mesh.GetFaceVertexCountsAttr(), [n for n, ok in zip(counts, keep) if ok])
    _set(spec, mesh.GetFaceVertexIndicesAttr(), [indices[i] for i in corners])
    normals = mesh.GetNormalsAttr().Get()
    if normals and mesh.GetNormalsInterpolation() == UsdGeom.Tokens.faceVarying:
        _set(spec, mesh.GetNormalsAttr(), [normals[i] for i in corners])
    return spec


def _arrows(layer, mesh, lanes):
    prim = mesh.GetPrim()
    ids = prim.GetAttribute('iecs:sourceIds').Get()
    index = prim.GetAttribute('primvars:iecs:sourceIndex').Get()
    turns = prim.GetAttribute('iecs:arrowManeuvers').Get()
    counts = mesh.GetFaceVertexCountsAttr().Get()
    if not ids or not index or not turns or len(turns) != len(ids) or len(index) != len(counts):
        return
    retained = [i for i, lane in enumerate(ids) if lane not in lanes]
    if len(retained) == len(ids):
        return
    remap = {old:new for new, old in enumerate(retained)}
    spec = _filter_faces(layer, mesh, counts, mesh.GetFaceVertexIndicesAttr().Get(),
                         [i in remap for i in index])
    _set(spec, prim.GetAttribute('iecs:sourceIds'), [ids[i] for i in retained])
    _set(spec, prim.GetAttribute('iecs:arrowCount'), len(retained))
    _set(spec, prim.GetAttribute('iecs:arrowManeuvers'), [turns[i] for i in retained])
    _set(spec, prim.GetAttribute('primvars:iecs:sourceIndex'), [remap[i] for i in index if i in remap])


def _white(layer, mesh, lines):
    # WhiteMarkings no longer has source IDs. Require both end midpoints of
    # the actual quad to match a surveyed stroke within one centimetre.
    matrix = UsdGeom.XformCache().GetLocalToWorldTransform(mesh.GetPrim())
    points = mesh.GetPointsAttr().Get()
    indices = mesh.GetFaceVertexIndicesAttr().Get()
    counts = mesh.GetFaceVertexCountsAttr().Get()
    ends = lines + [(b, a) for a, b in lines]
    keep = [True]*len(counts)
    start = 0
    for i, size in enumerate(counts):
        if size == 4:
            a, b, c, d = (matrix.Transform(Gf.Vec3d(points[j])) for j in indices[start:start+4])
            if (b-a).GetLength() > (d-a).GetLength():
                a, b, c, d = b, c, d, a
            first, last = ((a+b)*.5)[:2], ((c+d)*.5)[:2]
            if any(math.dist(first, u) < .01 and math.dist(last, v) < .01 for u, v in ends):
                keep[i] = False
        start += size
    if not all(keep):
        _filter_faces(layer, mesh, counts, indices, keep)


class _Paint:
    def __init__(self, stage, layer):
        self.session = stage.GetSessionLayer()
        self.layer = layer
        if not layer.empty:
            self.session.subLayerPaths.insert(0, layer.identifier)

    def close(self):
        if self.layer.identifier in self.session.subLayerPaths:
            self.session.subLayerPaths.remove(self.layer.identifier)


def install(stage, lane_ids):
    """Publish the two corrected meshes together, in a detachable session layer."""
    layer = Sdf.Layer.CreateAnonymous('waisi-yard-paint.usda')
    if lane_ids:
        lanes, lines = _islands(lane_ids)
        arrows, white = UsdGeom.Mesh.Get(stage, ARROWS), UsdGeom.Mesh.Get(stage, WHITE)
        if arrows and lanes:
            _arrows(layer, arrows, lanes)
        if white and lines:
            _white(layer, white, lines)
    return _Paint(stage, layer)
