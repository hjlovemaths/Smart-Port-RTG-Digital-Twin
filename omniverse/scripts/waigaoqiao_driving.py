"""Pavement and container footprints for the surveyed Waigaoqiao stage."""
import math
from collections import defaultdict

from pxr import Gf, Usd, UsdGeom
from waigaoqiao_operations import contains

SITE = '/World/PortMapData'
PAVEMENT = {'Landside', 'MainlineQuay', 'Approaches', 'Roads', 'MappedBaySurfaces'}
CELL = 32.


class SurveyPavement:
    """Use the horizontal deck faces so diagonal bridges end at real edges."""

    def __init__(self, stage):
        self.cells = defaultdict(list)
        self.bounds = []
        cache = UsdGeom.XformCache()
        for prim in stage.GetPrimAtPath('/World').GetChildren():
            if not prim.IsA(UsdGeom.Mesh) or prim.GetAttribute('userProperties:site_role').Get() not in PAVEMENT:
                continue
            mesh = UsdGeom.Mesh(prim)
            matrix = cache.GetLocalToWorldTransform(prim)
            vertices = [tuple(matrix.Transform(Gf.Vec3d(p))) for p in mesh.GetPointsAttr().Get()]
            # Copy Vt topology once. Slicing Vt arrays in the face loop repeatedly
            # copies their backing storage on this densely tessellated stage.
            indices = list(mesh.GetFaceVertexIndicesAttr().Get())
            cursor = 0
            for count in list(mesh.GetFaceVertexCountsAttr().Get()):
                face = [vertices[i] for i in indices[cursor:cursor + count]]
                cursor += count
                z = face[0][2]
                if z < -.06 or any(abs(p[2] - z) > .0001 for p in face[1:]):
                    continue
                polygon = tuple((x, y) for x, y, _ in face)
                xs, ys = zip(*polygon)
                xmin, ymin, xmax, ymax = min(xs), min(ys), max(xs), max(ys)
                if xmax - xmin < 1e-6 or ymax - ymin < 1e-6:
                    continue
                self.bounds.append((xmin, ymin, xmax, ymax))
                entry = (xmin, ymin, xmax, ymax, polygon, z)
                for x in range(math.floor(xmin/CELL), math.floor(xmax/CELL) + 1):
                    for y in range(math.floor(ymin/CELL), math.floor(ymax/CELL) + 1):
                        self.cells[x, y].append(entry)
        if not self.bounds:
            raise ValueError('外高桥场景缺少已测绘的码头和引桥路面')

    def height(self, x, y):
        return max((z for xmin, ymin, xmax, ymax, polygon, z
                    in self.cells.get((math.floor(x/CELL), math.floor(y/CELL)), ())
                    if xmin <= x <= xmax and ymin <= y <= ymax and contains((x, y), polygon)),
                   default=None)


def yard_boxes(prim):
    """Get the bottom-tier obstacle rectangles and their local heading."""
    instancer = UsdGeom.PointInstancer(prim)
    ids = instancer.GetIdsAttr().Get()
    if not ids:
        return
    positions = instancer.GetPositionsAttr().Get()
    indices = instancer.GetProtoIndicesAttr().Get()
    mask = instancer.ComputeMaskAtTime(Usd.TimeCode.Default())
    matrix = UsdGeom.XformCache().GetLocalToWorldTransform(prim)
    axis = matrix.TransformDir(Gf.Vec3d.YAxis())
    angle = math.atan2(axis[1], axis[0])
    c, s = abs(math.cos(angle)), abs(math.sin(angle))
    prototypes = instancer.GetPrototypesRel().GetTargets()
    lengths = [12.192 if p.name.startswith('C40_') else 6.058 for p in prototypes]
    for i, (position, index, identity) in enumerate(zip(positions, indices, ids)):
        if identity % 10 != 1 or (mask and not mask[i]):
            continue
        width, length = 2.438 / 2, lengths[index] / 2
        x, y, _ = matrix.Transform(Gf.Vec3d(*position))
        dx, dy = length*c + width*s, length*s + width*c
        yield ((x-dx, y-dy, x+dx, y+dy, (x, y, length, width, angle)), f'{prim.GetPath()}#{identity}')
