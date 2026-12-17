"""Read the original Waisi 4C lane numbers with a rectified USD mask camera."""

from math import ceil, isfinite

import numpy as np

from waigaoqiao_pavement_font import lettering


LABELS = '/World/OtherSingleBayLabels_Yard_4C'
MAP = '/World/PortMapData/Yard_4C'
TARGETS = (13, 15, 17)
VIEW_WIDTH = 8.  # metres, including a complete word at either side of a bay transition
SCALE = 200     # pixels per metre at the marking plane
_HALF = round(VIEW_WIDTH * SCALE / 2)
_HEIGHT = 140


def _source(stage):
    """Compose the missing lane label mesh at its original world transform.

    The grab crop lacks the number prim. Reference only that mesh and its
    material, outside the tiled Yard subtree. Never paint into either asset.
    """
    from pxr import Gf, Usd, UsdGeom, UsdShade
    from sim2real_stage_motion import ROOT, SCENE

    mask = Usd.StagePopulationMask()
    for path in (LABELS, MAP):
        mask.Add(path)
    source = Usd.Stage.OpenMasked(SCENE.with_name('waisi.usda').as_posix(), mask)
    label = source.GetPrimAtPath(LABELS)
    if not label or UsdGeom.Imageable(label).ComputeVisibility() == 'invisible':
        raise ValueError('外四 4C 车道侧贝号缺失或不可见。')
    paint, = label.GetRelationship('material:binding').GetTargets()
    mask.Add(paint)
    source.SetPopulationMask(mask)
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        material = UsdShade.Material.Define(stage, paint)
        material.GetPrim().GetReferences().AddReference(source.GetPrimAtPath(paint).GetPrimStack()[0].layer.realPath, paint)
        mesh = UsdGeom.Mesh.Define(stage, LABELS)
        UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(material)
        mesh.GetPrim().GetReferences().AddReference(label.GetPrimStack()[0].layer.realPath, LABELS)

    site = UsdGeom.XformCache().GetLocalToWorldTransform(stage.GetPrimAtPath(ROOT)).GetInverse()
    record = source.GetPrimAtPath(MAP)
    centers = {number: site.Transform(Gf.Vec3d(*xy, 0))[1] for number, xy in zip(
        record.GetAttribute('iecs:bayNumbers').Get(), record.GetAttribute('iecs:bayCentersENU').Get()
    ) if number in TARGETS}
    if centers.keys() != set(TARGETS):
        raise ValueError('外四 4C 贝位标定数据不完整。')
    return mesh, site, centers


def _raster(quads, height, width):
    """Fill the projected stroke polygons using pixel-centre scanlines."""
    mask = np.zeros((height, width), dtype=bool)
    for vertices in quads:
        edges = list(zip(vertices, vertices[1:] + vertices[:1]))
        rows = [ceil(v - .5) for v, _ in vertices]
        for i in range(max(0, min(rows)), min(height, max(rows))):
            row = i + .5
            hits = [ceil(c + (d - c) * (row - a) / (b - a) - .5)
                    for (a, c), (b, d) in edges if (a <= row < b or b <= row < a)]
            if hits:
                mask[i, max(0, min(hits)):max(0, max(hits))] = True
    return mask


def _template(number):
    # The two-digit font is used only by the classifier. A narrow leading
    # '1' shifts the ink's centre away from the surveyed text origin.
    faces = np.asarray(list(lettering(f'{number:02}', 1.)))
    low, high = faces.min(axis=(0, 1)), faces.max(axis=(0, 1))
    bias = float((low[0] + high[0]) / (2 * (high[1] - low[1])))
    uv = (faces - low) / (high - low)
    return _raster((uv[:, :, ::-1] * (80, 100)).tolist(), 80, 100), bias


def _detect(image, templates):
    """Read the nearest complete word. No pose or surveyed ID enters OCR."""
    pixels = np.flatnonzero(image.any(axis=0))
    if not pixels.size:
        return None, None
    groups = np.split(pixels, np.flatnonzero(np.diff(pixels) > .18 * SCALE) + 1)
    hits = []
    for group in groups:
        left, right = int(group[0]), int(group[-1]) + 1
        if not left or right == image.shape[1]:
            continue
        word = image[:, left:right]
        rows = np.flatnonzero(word.any(axis=1))
        height = int(rows[-1] - rows[0]) + 1
        if not .31 * SCALE < height < .45 * SCALE or not 1.1 * height < right - left < 1.5 * height:
            continue
        ys = rows[0] + ((np.arange(80) + .5) * height / 80).astype(int)
        xs = ((np.arange(100) + .5) * (right - left) / 100).astype(int)
        sample = word[np.ix_(ys, xs)]
        score, number, bias = max((np.count_nonzero(sample & ref) / np.count_nonzero(sample | ref), n, offset)
                                  for n, (ref, offset) in templates.items())
        if score >= .72:
            delta = ((left + right) / 2 - bias * height - image.shape[1] / 2) / SCALE
            hits.append((abs(delta), number, delta))
    return min(hits)[1:] if hits else (None, None)


class BayCamera:
    """Project the static lane once, then sample the moving camera footprint."""

    def __init__(self, stage):
        from pxr import UsdGeom

        mesh, site, self.centers = _source(stage)
        transform = np.asarray(UsdGeom.XformCache().GetLocalToWorldTransform(mesh.GetPrim()) * site)
        points = np.asarray(mesh.GetPointsAttr().Get()) @ transform[:3, :3] + transform[3, :3]
        indices = np.asarray(mesh.GetFaceVertexIndicesAttr().Get())
        counts = np.asarray(mesh.GetFaceVertexCountsAttr().Get())
        self.x = float((points[:, 0].min() + points[:, 0].max()) / 2)
        self.z = float(points[:, 2].mean())
        self.origin = ceil((max(map(abs, self.centers.values())) + VIEW_WIDTH / 2 + .5) * SCALE)
        coords = np.column_stack((_HEIGHT / 2 + (points[:, 0] - self.x) * SCALE,
                                  self.origin - points[:, 1] * SCALE))
        faces = np.split(coords[indices], np.cumsum(counts)[:-1])
        self.strip = _raster([f.tolist() for f in faces if 0 <= f[0, 1] < 2 * self.origin],
                             _HEIGHT, 2 * self.origin)
        self.templates = {n: _template(n) for n in self.centers}

    def read(self, y):
        if not isfinite(y):
            return None, None
        column = self.origin - round(y * SCALE)
        if not _HALF <= column <= self.strip.shape[1] - _HALF:
            return None, None
        return _detect(self.strip[:, column - _HALF:column + _HALF], self.templates)
