"""Bake hollow lower corner fittings into the shared Waisi stock prototypes.

Run with Kit Python after build_waisi_markings, or independently against its
published output. Only the twelve ISO meshes are needed, not the entire port.
"""

from pathlib import Path

import numpy as np
from pxr import Usd, UsdGeom, Vt

from build_waigaoqiao_survey_scale import CONTAINER_WIDTH_M, remove_casting_volume
from waigaoqiao_survey_spreader import CONTAINER_LENGTH, SIGNS, add_top_corner_castings
from waisi_roof_paint import coat_roof


SCENES = Path(__file__).resolve().parents[1] / 'scenes'
OUTPUT = SCENES / 'waisi_container_fittings.usdc'
MODELS = '/World/PortPopulation/Models'


def _trim(body, feet):
    """Cut the bottom plate, rails, door frame and side panels at all four corners."""
    donor = body.GetPointsAttr().Get()
    counts = np.asarray(body.GetFaceVertexCountsAttr().Get())
    indices = np.asarray(body.GetFaceVertexIndicesAttr().Get())
    colors = body.GetDisplayColorAttr().Get()
    starts = np.cumsum(np.r_[0, counts[:-1]])
    vertices = np.asarray(donor)[indices]
    low = np.minimum.reduceat(vertices, starts, axis=0)
    high = np.maximum.reduceat(vertices, starts, axis=0)
    x, y = CONTAINER_WIDTH_M / 2 - .162, CONTAINER_LENGTH[feet] / 2 - .178
    cut = ((low[:, 2] < .118) & (np.maximum(high[:, 0], -low[:, 0]) > x)
           & (np.maximum(high[:, 1], -low[:, 1]) > y))
    corners = [((2, -1, -.118), (0, sx, x), (1, sy, y)) for sx, sy in SIGNS]
    points, faces, sizes, paint = list(donor), [], [], []
    for i, (start, count, color) in enumerate(zip(starts, counts, colors, strict=True)):
        original = indices[start:start+count]
        if not cut[i]:
            faces.extend(original)
            sizes.append(int(count))
            paint.append(color)
            continue
        pieces = [[donor[int(j)] for j in original]]
        for planes in corners:
            pieces = [piece for face in pieces for piece in remove_casting_volume(face, planes)]
        for piece in pieces:
            # A rail flush with a clipping plane can leave a zero-width sliver.
            piece = list(dict.fromkeys(map(tuple, piece)))
            if len(piece) < 3 or np.linalg.norm(np.cross(np.subtract(piece[1], piece[0]),
                                                        np.subtract(piece[2], piece[0]))) < 1e-10:
                continue
            faces.extend(range(len(points), len(points) + len(piece)))
            points.extend(piece)
            sizes.append(len(piece))
            paint.append(color)
    retained, remapped = np.unique(faces, return_inverse=True)
    return [points[i] for i in retained], remapped.tolist(), sizes, paint


def _publish(stage, body, feet, fittings):
    points, indices, counts, colors = _trim(body, feet)
    # Rotate the hollow surveyed casting by 180° around Y. This keeps both
    # outward side openings and winding, with the slot on the contact plane.
    for part in fittings.GetChildren():
        casting = UsdGeom.Mesh(part)
        offset = len(points)
        indices.extend(i + offset for i in casting.GetFaceVertexIndicesAttr().Get())
        counts.extend(casting.GetFaceVertexCountsAttr().Get())
        colors.extend(casting.GetDisplayColorAttr().Get())
        points.extend((-x, y, -z) for x, y, z in casting.GetPointsAttr().Get())

    mesh = UsdGeom.Mesh.Define(stage, body.GetPath())
    vertices = Vt.Vec3fArray.FromNumpy(np.asarray(points, dtype=np.float32))
    mesh.CreatePointsAttr(vertices)
    mesh.CreateFaceVertexCountsAttr(counts)
    mesh.CreateFaceVertexIndicesAttr(indices)
    mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(vertices))
    mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
    mesh.CreateDisplayColorPrimvar(UsdGeom.Tokens.uniform).Set(colors)
    for name in ('Centers', 'WidthLengthM'):
        source = fittings.GetAttribute('smartPort:opening' + name)
        mesh.GetPrim().CreateAttribute('smartPort:lowerOpening' + name, source.GetTypeName()).Set(source.Get())
    # Clipping changed face and vertex indices. Rebind the same roof finish.
    coat_roof(mesh, feet)


def bake(markings=None):
    source = Usd.Stage.Open(markings or str(SCENES / 'waisi_markings.usdc'))
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1.)
    # Never draw the library itself at the port origin. Only instances render.
    stage.CreateClassPrim(MODELS)
    templates = Usd.Stage.CreateInMemory()
    for feet in (20, 40):
        fittings = add_top_corner_castings(templates, f'/ISO{feet}', feet, 0.)
        for body in source.GetPrimAtPath(MODELS).GetAllChildren():
            if body.GetName().startswith(f'C{feet}_'):
                _publish(stage, UsdGeom.Mesh(body), feet, fittings)
    if not stage.GetRootLayer().Export(str(OUTPUT)):
        raise RuntimeError(f'Cannot write {OUTPUT}')


if __name__ == '__main__':
    bake()
