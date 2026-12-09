"""Lay out the six quay-crane lanes on the measured Waigaoqiao rails."""
from argparse import ArgumentParser
from dataclasses import dataclass
from math import floor
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

from build_waigaoqiao_ground import (
    ROAD_Z, MeshBatch, area, build_arrows, clip_side, east_north, lane_paint, quay_coordinates, strip,
)
from build_waigaoqiao_parking import paint


LAYER_NAME = 'Waigaoqiao_Quay_Lanes.usdc'
ROOT = '/World/QuayLaneMarkings'
RAILS = '/World/WaigaoqiaoProjectRails'
PAVEMENT = '/World/QuayWorkLanePavement'
DEFAULT_STAGE = Path(__file__).resolve().parents[2] / 'outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda'
LEGACY_MARKS = ('/World/WhiteMarkings', '/World/YellowMarkings')
LEGACY_ARROWS = '/World/DirectionalArrows'
PORT_ARROWS = '/World/PortDirectionalArrows'
LANE_WIDTH = 3.50
MEDIAN_WIDTH = 3.08
LINE_WIDTH = .13
RAIL_MARKING_TRIM = .20
ASPHALT_UV_PERIOD = 5.5  # Matches the existing road material's metre-based projection.
PAINT_Z = .067
# The surveyed transverse connections use the median and landside bands.
# Leave their swept approach corridors clear of longitudinal paint.
FEEDER_OPENINGS = ((-723., -706.), (-581., -501.), (-207., -154.),
                   (112., 180.), (474., 520.), (691., 703.))


@dataclass(frozen=True)
class QuayLaneLayout:
    span: tuple
    rail_cross: tuple
    centers: tuple
    edges: tuple
    handoff_across: float
    gaps: tuple
    painted_spans: tuple


def quay_lane_layout(stage):
    rails = UsdGeom.BasisCurves.Get(stage, RAILS)
    if not rails or list(rails.GetCurveVertexCountsAttr().Get()) != [2, 2]:
        raise ValueError('需要两条已测绘的岸桥轨道来布置六车道')
    transform = UsdGeom.XformCache().GetLocalToWorldTransform(rails.GetPrim())
    points = [quay_coordinates(transform.Transform(Gf.Vec3d(point))[:2])
              for point in rails.GetPointsAttr().Get()]
    courses = [points[:2], points[2:]]
    if any(abs(a[1] - b[1]) > .002 for a, b in courses):
        raise ValueError('现有岸桥轨道与码头轴线不平行')
    land, water = sorted(round((a[1] + b[1]) * .5, 3) for a, b in courses)
    start = round(max(min(p[0] for p in course) for course in courses), 3)
    finish = round(min(max(p[0] for p in course) for course in courses), 3)
    clearance = (water - land - 6 * LANE_WIDTH - MEDIAN_WIDTH) / 2
    rail_half_width = max(rails.GetWidthsAttr().Get() or (0.,)) / 2
    if clearance < rail_half_width + LINE_WIDTH / 2 or finish <= start:
        raise ValueError('岸桥轨距不足以在轨头之间布置六车道和中央分隔带')
    first_edge = water - clearance
    first_group_end = first_edge - 3 * LANE_WIDTH
    second_group_start = first_group_end - MEDIAN_WIDTH
    second_group_end = second_group_start - 3 * LANE_WIDTH
    centers = tuple(round(edge - (index + .5) * LANE_WIDTH, 3)
                    for edge in (first_edge, second_group_start) for index in range(3))
    handoff_across = centers[0]
    edges = tuple(round(edge, 3) for edge in (second_group_end, second_group_start,
                                             first_group_end, first_edge))
    gaps = tuple((max(start, low), min(finish, high)) for low, high in FEEDER_OPENINGS
                 if low < finish and high > start)
    sections = zip((start, *(high for _, high in gaps)), (*(low for low, _ in gaps), finish))
    painted = tuple((low, high) for low, high in sections if high > low)
    return QuayLaneLayout((start, finish), (land, water), centers, edges, handoff_across, gaps, painted)


def _rectangle(along, across):
    a, b = along
    c, d = across
    return [(a, c), (b, c), (b, d), (a, d)]


def _line(batch, along, cross, width):
    first, last = (east_north((x, cross)) for x in along)
    batch.polygon(strip(first, last, width), PAINT_Z)


def _white_lines(layout):
    batch = MeshBatch()
    for cross in (layout.edges[0], layout.edges[-1]):
        for span in layout.painted_spans:
            _line(batch, span, cross, LINE_WIDTH)
    pitch, dash = 8., 3.5
    for index in (0, 1, 3, 4):
        cross = (layout.centers[index] + layout.centers[index + 1]) * .5
        spans = (layout.span,) if index == 0 else layout.painted_spans
        for start, finish in spans:
            station = floor(start / pitch) * pitch
            while station < finish:
                a, b = max(start, station), min(finish, station + dash)
                if b - a >= .25:
                    _line(batch, (a, b), cross, LINE_WIDTH)
                station += pitch
    return batch


def _median_warning(layout):
    """Paint one hatched median between the two groups of three lanes."""
    batch = MeshBatch()
    lower, upper = layout.edges[1:3]
    pitch = 3.20
    for start, finish in layout.painted_spans:
        _line(batch, (start, finish), lower + LINE_WIDTH / 2, LINE_WIDTH)
        _line(batch, (start, finish), upper - LINE_WIDTH / 2, LINE_WIDTH)
        bounds = _rectangle((start, finish), (lower + LINE_WIDTH / 2, upper - LINE_WIDTH / 2))
        station = floor((start - MEDIAN_WIDTH) / pitch) * pitch
        while station < finish:
            stripe = strip((station, lower), (station + MEDIAN_WIDTH, upper), LINE_WIDTH)
            for a, b in zip(bounds, bounds[1:] + bounds[:1]):
                stripe = clip_side(stripe, a, b, keep_inside=True)
            batch.polygon([east_north(point) for point in stripe], PAINT_Z)
            station += pitch
    return batch


def _extend_pavement(stage, overlay, layout):
    # The Kit apron is already cut around the source asphalt polygons. Pave
    # just the concrete exposed under the new waterside lane, at road height.
    apron = UsdGeom.Mesh.Get(stage, '/World/MainlineQuay')
    road = stage.GetPrimAtPath('/World/QuaysideRoads')
    if not apron or not road:
        return
    transform = UsdGeom.XformCache().GetLocalToWorldTransform(apron.GetPrim())
    world_vertices = (transform.Transform(Gf.Vec3d(point)) for point in apron.GetPointsAttr().Get())
    vertices = [(*quay_coordinates(point[:2]), point[2]) for point in world_vertices]
    indices = list(apron.GetFaceVertexIndicesAttr().Get())
    waterside = layout.edges[-1]
    bounds = _rectangle(layout.span, (waterside - LANE_WIDTH, waterside + LINE_WIDTH))
    batch = MeshBatch()
    start = 0
    for count in apron.GetFaceVertexCountsAttr().Get():
        face = [vertices[i] for i in indices[start:start + count]]
        start += count
        if not face or any(abs(point[2] - .005) > .0001 for point in face):
            continue
        polygon = [point[:2] for point in face]
        for a, b in zip(bounds, bounds[1:] + bounds[:1]):
            polygon = clip_side(polygon, a, b, keep_inside=True)
            if not polygon:
                break
        batch.polygon([east_north(p) for p in polygon], ROAD_Z)
    pavement = batch.write(overlay, PAVEMENT, '424548')
    if pavement:
        prim = pavement.GetPrim()
        prim.CreateAttribute('userProperties:site_role', Sdf.ValueTypeNames.String, custom=True).Set('Roads')
        uv = UsdGeom.PrimvarsAPI(prim).CreatePrimvar('st', Sdf.ValueTypeNames.TexCoord2fArray, UsdGeom.Tokens.vertex)
        uv.Set(Vt.Vec2fArray([Gf.Vec2f(*(value / ASPHALT_UV_PERIOD for value in quay_coordinates(point[:2])))
                             for point in batch.points]))
        asphalt, _ = UsdShade.MaterialBindingAPI(road).ComputeBoundMaterial()
        if asphalt:
            UsdShade.MaterialBindingAPI.Apply(prim).Bind(asphalt)


def _outside(fragment, rectangle):
    for a, b in zip(rectangle, rectangle[1:] + rectangle[:1]):
        exterior = clip_side(fragment, a, b, keep_inside=False)
        if len(exterior) > 2 and abs(area([point[:2] for point in exterior])) > .00001:
            yield exterior
        fragment = clip_side(fragment, a, b, keep_inside=True)
        if not fragment:
            break


def _clip_legacy_mesh(src, overlay, rectangles):
    source = UsdGeom.Mesh(src)
    source_transform = UsdGeom.XformCache().GetLocalToWorldTransform(src)
    to_local = source_transform.GetInverse()
    world = [source_transform.Transform(Gf.Vec3d(point)) for point in source.GetPointsAttr().Get()]
    points = list(source.GetPointsAttr().Get())
    quay = [(*quay_coordinates(point[:2]), point[2]) for point in world]
    indices = list(source.GetFaceVertexIndicesAttr().Get())
    normals = list(source.GetNormalsAttr().Get())
    trimmed_counts, trimmed_indices, trimmed_normals = [], [], []
    start = 0
    changed = False
    for count in source.GetFaceVertexCountsAttr().Get():
        face = indices[start:start + count]
        face_normals = normals[start:start + count]
        start += count
        shape = [quay[i] for i in face]
        x, y, _ = zip(*shape)
        affected = [clip for clip in rectangles if min(x) < clip[2][0] and max(x) > clip[0][0]
                    and min(y) < clip[2][1] and max(y) > clip[0][1]]
        if not affected:
            trimmed_counts.append(count)
            trimmed_indices.extend(face)
            trimmed_normals.extend(face_normals)
            continue
        changed = True
        fragments = [shape]
        for clip in affected:
            fragments = [piece for fragment in fragments for piece in _outside(fragment, clip)]
        for fragment in fragments:
            trimmed_counts.append(len(fragment))
            trimmed_indices.extend(range(len(points), len(points) + len(fragment)))
            points.extend(Gf.Vec3f(to_local.Transform(Gf.Vec3d(*east_north(p[:2]), p[2]))) for p in fragment)
            trimmed_normals.extend([face_normals[0]] * len(fragment))
    if changed:
        mesh = UsdGeom.Mesh(overlay.OverridePrim(src.GetPath()))
        mesh.CreatePointsAttr(Vt.Vec3fArray(points))
        mesh.CreateFaceVertexCountsAttr(Vt.IntArray(trimmed_counts))
        mesh.CreateFaceVertexIndicesAttr(Vt.IntArray(trimmed_indices))
        mesh.CreateNormalsAttr(Vt.Vec3fArray(trimmed_normals))
        mesh.SetNormalsInterpolation(UsdGeom.Tokens.faceVarying)


def _quay_marking_bounds(layout):
    split = layout.centers[1]
    landside, waterside = layout.rail_cross
    rectangles = [_rectangle(layout.span, (split, waterside + RAIL_MARKING_TRIM))]
    rectangles.extend(_rectangle(span, (landside - RAIL_MARKING_TRIM, split)) for span in layout.painted_spans)
    return rectangles


def _trim_legacy_markings(stage, overlay, rectangles):
    # Retain original material/primvar opinions and source geometry in the feeder cuts.
    sources = {}
    for path in LEGACY_MARKS:
        prim = stage.GetPrimAtPath(path)
        if not prim:
            continue
        layer = next(spec.layer for spec in prim.GetPrimStack() if spec.specifier == Sdf.SpecifierDef)
        if layer.identifier not in sources:
            sources[layer.identifier] = Usd.Stage.Open(layer)
        _clip_legacy_mesh(sources[layer.identifier].GetPrimAtPath(path), overlay, rectangles)


def _replace_directional_arrows(stage, overlay, rectangles):
    def outside_quay_repaint(arrow):
        u, v = zip(*(quay_coordinates(point[:2]) for face in arrow.faces for point in face))
        # Omit the entire symbol at a repaint boundary instead of leaving a partial arrow.
        return all(max(u) <= lo[0] or min(u) >= hi[0] or max(v) <= lo[1] or min(v) >= hi[1]
                   for lo, _, hi, _ in rectangles)

    overlay.OverridePrim(LEGACY_ARROWS).SetActive(False)
    lines = (*LEGACY_MARKS, f'{ROOT}/WhiteLaneLines', f'{ROOT}/MedianWarning')
    paint_strokes = lane_paint(stage, lines, overlay)
    if build_arrows(overlay, path=PORT_ARROWS, include=outside_quay_repaint, paint=paint_strokes):
        arrows = overlay.GetPrimAtPath(PORT_ARROWS)
        UsdShade.MaterialBindingAPI.Apply(arrows).Bind(paint(overlay, f'{PORT_ARROWS}/Paint', 'E1E4D9'))


def build_quay_lanes(stage, output):
    """Export a portable layer for both the Kit build and one-off refreshes."""
    layout = quay_lane_layout(stage)
    overlay = Usd.Stage.CreateInMemory()
    world = UsdGeom.Xform.Define(overlay, '/World')
    overlay.SetDefaultPrim(world.GetPrim())
    UsdGeom.SetStageUpAxis(overlay, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(overlay, 1.)
    root = UsdGeom.Scope.Define(overlay, ROOT).GetPrim()
    root.CreateAttribute('smartPort:laneCenters', Sdf.ValueTypeNames.DoubleArray, custom=True).Set(layout.centers)
    root.CreateAttribute('smartPort:railCross', Sdf.ValueTypeNames.Double2, custom=True).Set(Gf.Vec2d(*layout.rail_cross))
    root.CreateAttribute('smartPort:longitudinalSpan', Sdf.ValueTypeNames.Double2, custom=True).Set(Gf.Vec2d(*layout.span))
    root.CreateAttribute('smartPort:paintedSpans', Sdf.ValueTypeNames.Double2Array, custom=True).Set(
        Vt.Vec2dArray([Gf.Vec2d(*span) for span in layout.painted_spans]))
    root.CreateAttribute('smartPort:laneWidth', Sdf.ValueTypeNames.Double, custom=True).Set(LANE_WIDTH)
    root.CreateAttribute('smartPort:medianWidth', Sdf.ValueTypeNames.Double, custom=True).Set(MEDIAN_WIDTH)
    root.CreateAttribute('smartPort:laneEdges', Sdf.ValueTypeNames.DoubleArray, custom=True).Set(Vt.DoubleArray(layout.edges))
    root.CreateAttribute('smartPort:handoffAcross', Sdf.ValueTypeNames.Double, custom=True).Set(layout.handoff_across)
    for name, batch, role, color in (('WhiteLaneLines', _white_lines(layout), 'QuayLaneWhite', 'DCDDD3'),
                                     ('MedianWarning', _median_warning(layout), 'QuayLaneYellow', 'DFBD35')):
        path = f'{ROOT}/{name}'
        prim = batch.write(overlay, path, color).GetPrim()
        prim.CreateAttribute('userProperties:site_role', Sdf.ValueTypeNames.String, custom=True).Set(role)
        UsdShade.MaterialBindingAPI.Apply(prim).Bind(paint(overlay, f'{path}/Paint', color))
    _extend_pavement(stage, overlay, layout)
    rectangles = _quay_marking_bounds(layout)
    _trim_legacy_markings(stage, overlay, rectangles)
    _replace_directional_arrows(stage, overlay, rectangles)
    if not overlay.GetRootLayer().Export(str(output)):
        raise OSError(output)
    return layout


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--stage', type=Path, default=DEFAULT_STAGE)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    print(build_quay_lanes(Usd.Stage.Open(str(args.stage)), args.output or args.stage.with_name(LAYER_NAME)))
