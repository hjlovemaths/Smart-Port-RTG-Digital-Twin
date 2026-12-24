"""Shared vehicle mesh batches, in metres, with one material per finish."""
from collections import defaultdict
from math import cos, pi, sin

from pxr import Gf, Sdf, UsdGeom, UsdShade


# sRGB paint, roughness, metallic. Dark glazing avoids a transparent shell
# in the low-cost shared vehicle instances.
FINISH = {
    'Vermilion': ('E33B24',.24,.24), 'Scarlet': ('B72116',.31,.24),
    'Ivory': ('F2F0E5',.31,.12), 'Seal': ('101821',.56,.05),
    'Glass': ('29485E',.13,.36), 'Shade': ('172D40',.2,.22),
    'Chrome': ('D3DFE5',.2,.82), 'Aluminium': ('97A6B0',.39,.62),
    'Iron': ('40505E',.54,.42), 'Frame': ('243341',.47,.43),
    'Tyre': ('25292C',.81,.03), 'Amber': ('FFAD32',.3,.12),
    'Lamp': ('EDF9FF',.18,.15), 'Stop': ('ED3327',.25,.08),
    'Yellow': ('FFCF45',.42,.1), 'Rail': ('244A68',.37,.44),
    'Steel': ('6B7982',.56,.53), 'Brushed': ('7C878B',.58,.48),
}


def paint(stage, finishes=FINISH):
    looks = {}
    for name,(hex_color,rough,metal) in finishes.items():
        srgb = [c/255. for c in bytes.fromhex(hex_color)]
        linear = Gf.Vec3f(*(c/12.92 if c<=.04045 else ((c+.055)/1.055)**2.4 for c in srgb))
        path = '/Truck/Looks/'+name
        mat = UsdShade.Material.Define(stage,path)
        shader = UsdShade.Shader.Define(stage,path+'/Surface')
        shader.CreateIdAttr('UsdPreviewSurface')
        shader.CreateInput('diffuseColor', Sdf.ValueTypeNames.Color3f).Set(linear)
        shader.CreateInput('roughness', Sdf.ValueTypeNames.Float).Set(rough)
        shader.CreateInput('metallic', Sdf.ValueTypeNames.Float).Set(metal)
        if name in ('Lamp','Amber','Stop'):
            shader.CreateInput('emissiveColor', Sdf.ValueTypeNames.Color3f).Set(.26*linear)
        mat.CreateSurfaceOutput().ConnectToSource(shader.CreateOutput('surface',Sdf.ValueTypeNames.Token))
        looks[name] = mat,Gf.Vec3f(*srgb)
    return looks


class Bodywork:
    """One mesh per finish for each independently moving part."""
    def __init__(self):
        self.meshes = defaultdict(lambda: ([],[]))

    def loft(self, finish, sections):
        points,faces = self.meshes[finish]
        n = len(sections[0])
        start = len(points)
        faces.append(list(reversed(range(start,start+n))))
        for i,ring in enumerate(sections):
            j = len(points)
            points.extend(ring)
            if i:
                for v in range(n):
                    a,b = j+v,j+(v+1)%n
                    faces.append((a-n,b-n,b,a))
        faces.append(list(range(j,j+n)))

    def shell(self, finish, *profiles, center_y=0.):
        # Height, back and front planes, half-width and corner radius.
        sections = []
        for z,x0,x1,w,r in profiles:
            sections.append([(x+r*cos(a),center_y+y+r*sin(a),z)
                             for i,(x,y) in enumerate(((x1-r,w-r),(x0+r,w-r),
                                                       (x0+r,-w+r),(x1-r,-w+r)))
                             for a in ((i+j/5)*pi*.5 for j in range(6))])
        self.loft(finish,sections)

    def box(self, finish, x,y,z, length,width,height):
        self.loft(finish,[[(x+i*length/2,y+j*width/2,z+k*height/2)
                           for i,j in ((-1,-1),(1,-1),(1,1),(-1,1))] for k in (-1,1)])

    def panel(self, finish, axis, low, high, points):
        # Extrude a planar outline along X (grille) or Y (door furniture).
        area = sum(u*t-v*s for (u,v),(s,t) in zip(points,points[1:]+points[:1]))
        if (area<0) != (axis==1):
            points = points[::-1]
        self.loft(finish,[[(d,u,v) if axis==0 else (u,d,v) for u,v in points]
                          for d in sorted((low,high))])

    def tube(self, finish, start, end, radius, count=10):
        a,b = Gf.Vec3d(*start),Gf.Vec3d(*end)
        direction = (b-a).GetNormalized()
        base = Gf.Vec3d.ZAxis() if abs(direction[2])<.92 else Gf.Vec3d.XAxis()
        u = Gf.Cross(direction,base).GetNormalized()
        v = Gf.Cross(direction,u)
        self.loft(finish,[[tuple(center+radius*(u*cos(2*pi*i/count)+v*sin(2*pi*i/count)))
                           for i in range(count)] for center in (a,b)])

    def write(self,stage,path,looks):
        UsdGeom.Xform.Define(stage,path)
        for name,(points,faces) in self.meshes.items():
            mat,color = looks[name]
            mesh = UsdGeom.Mesh.Define(stage,path+'/'+name)
            mesh.CreatePointsAttr(points)
            mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(mesh.GetPointsAttr().Get()))
            mesh.CreateFaceVertexCountsAttr([len(f) for f in faces])
            mesh.CreateFaceVertexIndicesAttr([i for f in faces for i in f])
            mesh.CreateSubdivisionSchemeAttr('none')
            mesh.CreateDisplayColorPrimvar().Set([color])
            UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(mat)
