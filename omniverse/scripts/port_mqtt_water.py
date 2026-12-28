"""Cut the surveyed estuary triangles only inside live hulls, in the session."""
from pxr import Gf, Sdf, UsdGeom, Vt


# Counter-clockwise liner inside the waterline of the Waisi hull template.
# The first cover is narrower, following the taper toward the bow.
LINER = ((-14.,12.),(14.,12.),(18.5,20.),(19.45,28.),(19.45,223.),
         (18.6,232.),(-18.6,232.),(-19.45,223.),(-19.45,28.),(-18.5,20.))


def open_hull(template):
    """Remove the placeholder waterline cap. Keep every exterior side face."""
    mesh = UsdGeom.Mesh(template.GetChild('Hull').GetChild('ContinuousTopsides'))
    vertices = mesh.GetPointsAttr().Get()
    ids = mesh.GetFaceVertexIndicesAttr().Get()
    offset,counts,indices = 0,[],[]
    for n in mesh.GetFaceVertexCountsAttr().Get():
        face = ids[offset:offset+n]
        offset += n
        if all(abs(vertices[i][2]+.15)<.001 for i in face):
            continue
        counts.append(n)
        indices.extend(face)
    normals = mesh.GetNormalsAttr().Get()
    per_vertex = (normals and len(normals) == len(vertices)
                  and mesh.GetNormalsInterpolation() == UsdGeom.Tokens.vertex)
    with Sdf.ChangeBlock():
        mesh.GetFaceVertexCountsAttr().Set(counts)
        mesh.GetFaceVertexIndicesAttr().Set(indices)
        if per_vertex:
            # On repopulation Fabric expects a normal at each remaining
            # face corner. Preserve the smooth hull's original directions.
            mesh.GetNormalsAttr().Set(Vt.Vec3fArray([normals[i] for i in indices]))
            mesh.SetNormalsInterpolation(UsdGeom.Tokens.faceVarying)
    # The replacement lower hull can extend to the measured tier capacity.
    template.GetChild('Hull').GetChild('UnderwaterBody').SetActive(False)


def mount_liner(stage, path, width, length, top, floor, source):
    """Build a steel tank top, inner sides, framing and the submerged hull.

    Local Z is relative to the waterline. The liner extends above the water
    cut along its entire boundary, including the tapered ends.
    """
    sx,sy = width/40.6,length/248
    hull = UsdGeom.Mesh.Define(stage,path+'/LowerHull')
    hull.GetPrim().GetReferences().AddInternalReference(source+'/Hull/UnderwaterBody')
    sz = max(top/9.525,(.8-floor)/12.8)
    hull.AddTranslateOp().Set(Gf.Vec3d(0,0,.15*(sz-top/9.525)))
    hull.AddScaleOp().Set(Gf.Vec3f(sx,sy,sz))
    hull.GetPrim().SetInstanceable(True)
    rim = [(x*sx,y*sy) for x,y in LINER]
    points,counts,colors = [],[],[]

    def face(vertices,color):
        points.extend(vertices)
        counts.append(len(vertices))
        colors.append(color)

    face([(x,y,floor) for x,y in rim],(.27,.32,.33))
    for i,(x,y) in enumerate(rim):
        a,b = rim[i-1]
        face([(x,y,floor),(a,b,floor),(a,b,top-.18),(x,y,top-.18)],(.37,.43,.45))
    # Floor plate seams and wall stiffeners give a visible depth reference.
    for i in range(29,223,6):
        y = i*sy
        w = 19.45*sx
        face([(-w,y,floor+.01),(w,y,floor+.01),(w,y+.06,floor+.01),
              (-w,y+.06,floor+.01)],(.085,.12,.13))
        for sign in (-1,1):
            x = sign*(w-.045)
            face([(x,y-.07,floor),(x,y+.07,floor),(x,y+.07,top-.23),
                  (x,y-.07,top-.23)],(.16,.21,.23))
    mesh = UsdGeom.Mesh.Define(stage,path+'/HoldLiner')
    mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
    mesh.CreateDoubleSidedAttr(True)
    mesh.CreatePointsAttr(points)
    mesh.CreateFaceVertexCountsAttr(counts)
    mesh.CreateFaceVertexIndicesAttr(list(range(len(points))))
    mesh.CreateDisplayColorPrimvar(UsdGeom.Tokens.uniform).Set(colors)
    mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(mesh.GetPointsAttr().Get()))


def hull_polygon(deck):
    sx = deck.row['info']['shipWidthUsed']/40.6
    sy = deck.row['length']/248
    return [(deck.row['x']+deck.c*(deck.origin-v*sy)-deck.s*u*sx,
             deck.row['y']+deck.s*(deck.origin-v*sy)+deck.c*u*sx) for u,v in LINER]


def _subtract(poly, edges):
    """Partition a convex face into exterior pieces, carrying XYZ and UV."""
    outside = []
    remainder = poly
    for x,y,dx,dy in edges:
        distances = [dx*(p[1]-y)-dy*(p[0]-x) for p in remainder]
        if max(distances)<=0:
            return [poly]
        if min(distances)>=0:
            continue
        keep,cut = [],[]
        for i,p in enumerate(remainder):
            d,e = distances[i-1],distances[i]
            if (d<0<e) or (d>0>e):
                t = d/(d-e)
                mid = tuple(a+(b-a)*t for a,b in zip(remainder[i-1],p))
                keep.append(mid)
                cut.append(mid)
            if e<=0:
                keep.append(p)
            if e>=0:
                cut.append(p)
        outside.append(keep)
        remainder = cut
    return outside


def _clip(polys, hull):
    edges = [(x,y,hull[i][0]-x,hull[i][1]-y) for i,(x,y) in enumerate(hull[-1:]+hull[:-1])]
    xs,ys = zip(*hull)
    left,right,low,high = min(xs),max(xs),min(ys),max(ys)
    for poly in polys:
        if (all(p[0]<=left for p in poly) or all(p[0]>=right for p in poly)
                or all(p[1]<=low for p in poly) or all(p[1]>=high for p in poly)):
            yield poly
        else:
            yield from _subtract(poly,edges)


class WaterCut:
    """Always rebuild from the uncut source. A vessel move never leaves a hole."""
    def __init__(self, stage):
        self.sources = []
        self.last = ()
        for path in ('/World/Water','/World/WGQ_Distant_Estuary'):
            mesh = UsdGeom.Mesh.Get(stage,path)
            if not mesh or UsdGeom.XformCache().GetLocalToWorldTransform(mesh.GetPrim())!=Gf.Matrix4d(1):
                continue
            uv = UsdGeom.PrimvarsAPI(mesh).GetPrimvar('st')
            if not uv or not uv.IsIndexed() or uv.GetInterpolation()!='faceVarying':
                continue
            pts,ids = mesh.GetPointsAttr().Get(),mesh.GetFaceVertexIndicesAttr().Get()
            if not pts or not ids or any(n!=3 for n in mesh.GetFaceVertexCountsAttr().Get()):
                continue
            if any(abs(p[2]+5.4)>.001 for p in pts):
                continue
            corners = [(*pts[i],*st) for i,st in zip(ids,uv.ComputeFlattened())]
            self.sources.append((mesh,uv,[corners[i:i+3] for i in range(0,len(corners),3)]))

    def update(self, decks):
        hulls = tuple(hull_polygon(d) for d in decks if d.covers)
        if hulls==self.last:
            return
        for mesh,uv,source in self.sources:
            polys = source
            for hull in hulls:
                polys = list(_clip(polys,hull))
            attrs = (mesh.GetPointsAttr(),mesh.GetFaceVertexCountsAttr(),mesh.GetFaceVertexIndicesAttr(),
                     mesh.GetNormalsAttr(),uv.GetAttr(),uv.GetIndicesAttr())
            if polys==source:
                if self.last:
                    for attr in attrs:
                        attr.Clear()
                continue
            points,indices = [],[]
            for poly in polys:
                start = len(points)
                points.extend(poly)
                for j in range(1,len(poly)-1):
                    indices.extend((start,start+j,start+j+1))
            ids = Vt.IntArray(indices)
            data = (Vt.Vec3fArray([Gf.Vec3f(*p[:3]) for p in points]),Vt.IntArray(len(ids)//3,3),
                    ids,Vt.Vec3fArray(len(ids),Gf.Vec3f.ZAxis()),
                    Vt.Vec2fArray([Gf.Vec2f(*p[3:]) for p in points]),ids)
            with Sdf.ChangeBlock():
                for attr,value in zip(attrs,data):
                    attr.Set(value)
        self.last = hulls
