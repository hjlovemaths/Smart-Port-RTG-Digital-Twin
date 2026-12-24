"""Nested slides inferred from the closed 20 ft SolidWorks spreader, in native mm."""

from collections import Counter
from pxr import Gf, Sdf, UsdGeom, UsdShade, Vt

from rtg05_cad_finishes import finish_uvs
from truck_deck_layout import LOCK_PITCH


# Negative/positive signs are the CAD assembly X axis. Opposite grooves share
# two stationary twin-slot guide housings. The real CAD has four outer members.
SLIDE_SIDES = {"Mesh_65": -1, "Mesh_76": -1, "Mesh_87": 1, "Mesh_98": 1}
EXTENSION_TRAVEL_M = (LOCK_PITCH[40] - LOCK_PITCH[20]) / 2
FIXED_GUIDES = {"Mesh_20", "Mesh_22", "Mesh_23", "Mesh_24", "Mesh_25", "Mesh_26",
                "tn__13_kVX1ybY1", "tn__14_kVX1ybY1"}


def spreader_side(name, box):
    if name in SLIDE_SIDES:
        return SLIDE_SIDES[name]
    if name in FIXED_GUIDES or box.GetMin()[1] >= 11100:
        return 0
    x = box.GetMidpoint()[0]
    return -1 if x < 7950 else 1 if x > 11550 else 0


def clip(polygon, axis, boundary, sign):
    """Clip one CAD polygon against one transverse bore wall."""
    result = []
    for a,b in zip(polygon[-1:] + polygon[:-1], polygon):
        da = (a[axis] - boundary) * sign
        db = (b[axis] - boundary) * sign
        if da * db < 0:
            result.append(a + (b-a)*(da/(da-db)))
        if db >= 0:
            result.append(b)
    return result


def bore_geometry(src, limits):
    points = [Gf.Vec3d(p) for p in src.GetPointsAttr().Get()]
    face_indices = src.GetFaceVertexIndicesAttr().Get()
    lookup, verts, faces = {}, [], []
    def vertex(point):
        key = tuple(round(v, 5) for v in point)
        if key not in lookup:
            lookup[key] = len(verts)
            verts.append(Gf.Vec3f(point))
        return lookup[key]

    def emit(poly):
        if len(poly) < 3:
            return
        ids = list(dict.fromkeys(vertex(p) for p in poly))
        if len(ids) >= 3:
            faces.append(ids)

    walls = ((0,limits[0],1), (0,limits[1],-1), (1,limits[2],1), (1,limits[3],-1))
    start = 0
    for count in src.GetFaceVertexCountsAttr().Get():
        poly = [points[i] for i in face_indices[start:start+count]]
        start += count
        if any(all((p[a]-v)*s <= 0 for p in poly) for a,v,s in walls):
            emit(poly)
            continue
        for axis, boundary, sign in walls:
            emit(clip(poly, axis, boundary, -sign))
            poly = clip(poly, axis, boundary, sign)
            if len(poly) < 3:
                break
    # Extrude each lip edge to its throat directly from the clipped CAD cap.
    # Both ends meet at the local mid-plane, including any CAD cap triangulation.
    edges = Counter(tuple(sorted((a,b))) for f in faces for a,b in zip(f,f[1:]+f[:1]))
    surface = list(faces)
    for f in surface:
        for a,b in zip(f,f[1:]+f[:1]):
            if edges[tuple(sorted((a,b)))] != 1:
                continue
            p,q = verts[a],verts[b]
            if (abs(p[2]) > 2800 and p[2]*q[2] > 0
                    and any(abs(p[axis]-value) < .001 and abs(q[axis]-value) < .001
                            for axis,value,_ in walls)):
                emit([q,p,Gf.Vec3f(p[0],p[1],0),Gf.Vec3f(q[0],q[1],0)])
    return verts, [len(face) for face in faces], [i for face in faces for i in face]


def set_mesh(mesh, points, counts, indices):
    mesh.CreatePointsAttr(Vt.Vec3fArray(points))
    mesh.CreateFaceVertexCountsAttr(counts)
    mesh.CreateFaceVertexIndicesAttr(indices)
    mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(mesh.GetPointsAttr().Get()))
    mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
    # The cap triangulation changes when boring a mouth through the solid CAD.
    # Discard obsolete corner-indexed arrays, rebuild the steel finish on its faces.
    for key in ("primvars:normals", "primvars:normals:indices", "primvars:st", "primvars:st:indices"):
        attr = mesh.GetPrim().GetAttribute(key)
        if attr:
            attr.Block()
    finish_uvs(mesh, mesh.GetPrim())


def author_slide_pair(source, outer, inner):
    """Author a bored CAD sleeve and an inset copy on the opposite head.

    The four source extrusion profiles have two opposed rib orientations. The
    regular section is 113.5 x 442.5 mm. The 78 x 390 mm bore is offset away
    from the two formed ribs, and its inner stock clears all walls by 2 mm.
    """
    side = SLIDE_SIDES[source.GetName()]
    limits = (-49., 29., -195., 195.) if side < 0 else (-29., 49., -195., 195.)
    src = UsdGeom.Mesh(source)
    mesh = UsdGeom.Mesh(outer)
    material = UsdShade.MaterialBindingAPI(outer).ComputeBoundMaterial()[0]
    verts, counts, ids = bore_geometry(src, limits)
    set_mesh(mesh, verts, counts, ids)

    original = src.GetPointsAttr().Get()
    bounds = UsdGeom.PointBased.ComputeExtent(original)
    lo, hi = bounds
    # Keep a 4 mm end stop inside the closed sleeve. The head-side end of
    # the inner section retains the source's real engagement with its crosshead.
    end0 = lo[2] + (4 if side < 0 else 0)
    end1 = hi[2] - (4 if side > 0 else 0)
    low = (limits[0]+2, limits[2]+2, end0)
    high = (limits[1]-2, limits[3]-2, end1)
    fitted = [Gf.Vec3f(*(low[k]+(high[k]-low[k])*(p[k]-lo[k])/(hi[k]-lo[k]) for k in range(3))) for p in original]
    child = UsdGeom.Mesh(inner)
    set_mesh(child, fitted, src.GetFaceVertexCountsAttr().Get(), src.GetFaceVertexIndicesAttr().Get())
    color = src.GetDisplayColorAttr().Get()
    if color:
        child.CreateDisplayColorAttr(color)
    if material:
        UsdShade.MaterialBindingAPI.Apply(inner).Bind(material)
    inner.SetDisplayName("Supplementary telescopic inner rail")
    for p, role in ((outer,"outerSleeve"),(inner,"innerRail")):
        p.CreateAttribute("smartPort:slideRole", Sdf.ValueTypeNames.Token).Set(role)
        p.CreateAttribute("smartPort:slideSource", Sdf.ValueTypeNames.Token).Set(source.GetName())
        p.CreateAttribute("smartPort:slideSourceSide", Sdf.ValueTypeNames.Int).Set(side if p==outer else -side)
    inner.CreateAttribute("smartPort:modelBasis", Sdf.ValueTypeNames.String).Set(
        "Inferred mating rail from native 20 ft CAD section and two 40 ft crosshead positions")

