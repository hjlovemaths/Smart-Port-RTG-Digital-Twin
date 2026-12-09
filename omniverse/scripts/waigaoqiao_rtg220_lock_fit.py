"""Fit the live RTG_220 CAD twistlock noses to ISO container top openings."""

from pxr import Gf, UsdGeom, UsdShade, Vt

from waigaoqiao_lock_heads import PIN_EXTENSION
from waigaoqiao_survey_spreader import corner_centers


SHANK_HEIGHT_M = .060
HEAD_SEAT_M = .012
SHANK_SUBSET = 'rtg_spreader_twistlock_shank'
# Keep the lowered head inside the rounded 63.5 x 124 mm opening.
HEAD_CLEARANCE_SCALE = .88


def fit_lock_heads(mesh, points, feet, datum):
    """Return one fitted CAD endpoint while preserving topology and upper attachments."""
    subset = mesh.GetPrim().GetChild('rtg_spreader_twistlock_red')
    lock_faces = set(subset.GetAttribute('indices').Get())
    shanks = mesh.GetPrim().GetChild(SHANK_SUBSET)
    if shanks:
        lock_faces.update(shanks.GetAttribute('indices').Get())
    vertex_indices = mesh.GetFaceVertexIndicesAttr().Get()
    lock_vertices = set()
    offset = 0
    for face, count in enumerate(mesh.GetFaceVertexCountsAttr().Get()):
        if face in lock_faces:
            lock_vertices.update(vertex_indices[offset:offset + count])
        offset += count

    centers = [Gf.Vec3d(datum) + center for center in corner_centers(feet)]
    corners = [[] for _ in centers]
    for index in lock_vertices:
        point = points[index]
        corner = int(point[0] > datum[0]) + 2 * int(point[1] > datum[1])
        corners[corner].append(index)

    fitted = Vt.Vec3fArray(points)
    for target, indices in zip(centers, corners):
        bounds = Gf.Range3d()
        for index in indices:
            bounds.UnionWith(Gf.Vec3d(points[index]))
        if bounds.IsEmpty():
            raise ValueError('RTG_220 CAD twistlock geometry is missing a corner')
        center = bounds.GetMidpoint()
        top = bounds.GetMax()[2]
        for index in indices:
            point = points[index]
            # Blend the fitted head back to the unchanged top of its shank.
            weight = min(1., (top - point[2]) / SHANK_HEIGHT_M)
            fitted[index] = Gf.Vec3f(
                point[0] + weight * (target[0] + HEAD_CLEARANCE_SCALE * (point[0] - center[0]) - point[0]),
                point[1] + weight * (target[1] + HEAD_CLEARANCE_SCALE * (point[1] - center[1]) - point[1]),
                point[2] - weight * (PIN_EXTENSION + HEAD_SEAT_M),
            )
    return fitted


def separate_lock_shanks(mesh, points, datum):
    """Keep the red material on the recessed heads and use steel on the exposed stems."""
    prim = mesh.GetPrim()
    heads = UsdGeom.Subset(prim.GetChild('rtg_spreader_twistlock_red'))
    original = set(heads.GetIndicesAttr().Get())
    indices = mesh.GetFaceVertexIndicesAttr().Get()
    head_faces, shank_faces = [], []
    start = 0
    for face, count in enumerate(mesh.GetFaceVertexCountsAttr().Get()):
        if face in original:
            # Stem faces reach the 105 mm CAD shoulder. The head faces all sit below the roof.
            faces = shank_faces if any(points[i][2] > datum[2] for i in indices[start:start + count]) else head_faces
            faces.append(face)
        start += count
    if not head_faces or not shank_faces:
        raise ValueError('RTG_220 CAD twistlock head and shank cannot be separated')
    steel = prim.GetChild('rtg_spreader_telescopic_inner_steel')
    material, _ = UsdShade.MaterialBindingAPI(steel).ComputeBoundMaterial()
    shanks = UsdGeom.Subset.CreateGeomSubset(mesh, SHANK_SUBSET, UsdGeom.Tokens.face, shank_faces,
                                           heads.GetFamilyNameAttr().Get())
    UsdShade.MaterialBindingAPI.Apply(shanks.GetPrim()).Bind(material)
    heads.GetIndicesAttr().Set(head_faces)
