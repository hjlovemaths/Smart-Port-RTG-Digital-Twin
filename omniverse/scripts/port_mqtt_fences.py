"""Temporary, read-only IECS boundaries in the production viewport."""
import math
from pathlib import Path
import traceback

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt


TEXTURE = Path(__file__).resolve().parents[1] / 'assets/ui/geofence.png'
PERIOD = 8.0
PITCH = 8.0
MAX_AGE = 90.0
BOTTOM, TOP = .12, 2.55
RAIL_WIDTH, RAIL_HEIGHT = .15, .105


def geometry(rings):
    """Continuous UVs in metres, including corners and the wrap back to vertex 0."""
    walls, feet, coords = [], [], []
    for points in rings:
        edges = list(zip(points, points[1:]+points[:1]))
        # Face the warning outwards regardless of the provider's winding.
        if sum(x*v-y*u for (x,y),(u,v) in edges)<0:
            edges = [(b,a) for a,b in reversed(edges)]
        perimeter = sum(math.dist(a,b) for a,b in edges)
        repeats = max(1,round(perimeter/PITCH))
        distance = 0.
        for (x,y),(u,v) in edges:
            length = math.hypot(u-x,v-y)
            if length<1e-6:
                continue
            a = distance*repeats/perimeter
            distance += length
            b = distance*repeats/perimeter
            walls.extend(((x,y,BOTTOM),(u,v,BOTTOM),(u,v,TOP),(x,y,TOP)))
            coords.extend(((a,0.),(b,0.),(b,1.),(a,1.)))
            # Extend each end by half the width to close the corners.
            dx,dy = RAIL_WIDTH*.5*(u-x)/length,RAIL_WIDTH*.5*(v-y)/length
            feet.extend(((x-dx+dy,y-dy-dx,BOTTOM),(u+dx+dy,v+dy-dx,BOTTOM),
                         (u+dx-dy,v+dy+dx,BOTTOM),(x-dx-dy,y-dy+dx,BOTTOM)))
    return walls, feet, coords


def _mesh(stage,path,points):
    mesh = UsdGeom.Mesh.Define(stage,path)
    verts = Vt.Vec3fArray(points)
    mesh.CreatePointsAttr(verts)
    mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(verts))
    mesh.CreateFaceVertexCountsAttr([4]*(len(points)//4))
    mesh.CreateFaceVertexIndicesAttr(Vt.IntArray(range(len(points))))
    mesh.CreateDoubleSidedAttr(True)
    mesh.CreateSubdivisionSchemeAttr('none')
    mesh.CreateDisplayColorAttr([(1.,.015,.012)])
    UsdGeom.PrimvarsAPI(mesh).CreatePrimvar('doNotCastShadows',Sdf.ValueTypeNames.Bool).Set(True)
    mat = UsdShade.Material.Define(stage,path+'/Light')
    shader = UsdShade.Shader.Define(stage,path+'/Light/Surface')
    shader.CreateIdAttr('UsdPreviewSurface')
    shader.CreateInput('diffuseColor',Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(.25,.009,.002))
    shader.CreateInput('roughness',Sdf.ValueTypeNames.Float).Set(.94)
    mat.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(),'surface')
    UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(mat)
    return mesh,shader


def _rail(stage,path,footprint,z):
    """A fixed red rail with horizontal and vertical faces at every segment."""
    points = []
    for i in range(0,len(footprint),4):
        low = [(x,y,z) for x,y,_ in footprint[i:i+4]]
        high = [(x,y,z+RAIL_HEIGHT) for x,y,_ in low]
        points.extend(high)
        points.extend(reversed(low))
        for j in range(4):
            points.extend((low[j-1],low[j],high[j],high[j-1]))
    _,shader = _mesh(stage,path,points)
    shader.CreateInput('emissiveColor',Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(3.6,.026,.016))


def _curtain(stage,path,points):
    mesh,shader = _mesh(stage,path,points)
    uv = UsdGeom.PrimvarsAPI(mesh).CreatePrimvar('st',Sdf.ValueTypeNames.TexCoord2fArray,'vertex')
    reader = UsdShade.Shader.Define(stage,path+'/Light/UV')
    reader.CreateIdAttr('UsdPrimvarReader_float2')
    reader.CreateInput('varname',Sdf.ValueTypeNames.Token).Set('st')
    reader.CreateOutput('result',Sdf.ValueTypeNames.Float2)
    image = UsdShade.Shader.Define(stage,path+'/Light/Warning')
    image.CreateIdAttr('UsdUVTexture')
    image.CreateInput('file',Sdf.ValueTypeNames.Asset).Set(Sdf.AssetPath(TEXTURE.as_posix()))
    image.CreateInput('sourceColorSpace',Sdf.ValueTypeNames.Token).Set('sRGB')
    image.CreateInput('wrapS',Sdf.ValueTypeNames.Token).Set('repeat')
    image.CreateInput('wrapT',Sdf.ValueTypeNames.Token).Set('clamp')
    image.CreateInput('scale',Sdf.ValueTypeNames.Float4).Set(Gf.Vec4f(2.1,2.1,2.1,1.))
    image.CreateInput('st',Sdf.ValueTypeNames.Float2).ConnectToSource(reader.ConnectableAPI(),'result')
    image.CreateOutput('rgb',Sdf.ValueTypeNames.Float3)
    image.CreateOutput('a',Sdf.ValueTypeNames.Float)
    # Keep the lettering legible in both direct sun and night lighting.
    shader.GetInput('diffuseColor').ConnectToSource(image.ConnectableAPI(),'rgb')
    shader.CreateInput('emissiveColor',Sdf.ValueTypeNames.Color3f).ConnectToSource(image.ConnectableAPI(),'rgb')
    shader.CreateInput('opacity',Sdf.ValueTypeNames.Float).ConnectToSource(image.ConnectableAPI(),'a')
    return uv


class FenceLayer:
    """One scrolling curtain between two stationary, continuous light rails."""
    def __init__(self,stage,root):
        self.stage = stage
        self.root = root+'/Fences'
        self.summary = None
        self._rings = []
        self._version = None
        self._next = self._last = 0.
        self._uv = None
        self._frame = None
        self._retry = 0.

    def _replace(self,rings):
        if rings==self._rings:
            return
        with Usd.EditContext(self.stage,self.stage.GetSessionLayer()):
            self._uv = self._frame = None
            self._rings = []
            if self.stage.GetPrimAtPath(self.root):
                self.stage.RemovePrim(self.root)
            if not rings:
                return
            import numpy as np
            walls,feet,coords = geometry(rings)
            UsdGeom.Xform.Define(self.stage,self.root)
            _rail(self.stage,self.root+'/Foot',feet,BOTTOM)
            _rail(self.stage,self.root+'/Top',feet,TOP-RAIL_HEIGHT)
            self._uv = _curtain(self.stage,self.root+'/Curtain',walls)
            segments = np.asarray(walls).reshape(-1,4,3)
            self._starts = segments[:,0,:2]
            self._edges = segments[:,1,:2]-self._starts
            self._base = np.array(coords,dtype=np.float32)
            self._scroll = self._base.copy()
            self._rings = rings

    def suspend(self):
        self._version = None
        self._replace([])
        self.summary = None

    def tick(self,snapshot,now,enabled=True,*,camera_path=None):
        # Keep a bad optional overlay from interrupting equipment updates.
        if now<self._retry:
            return
        try:
            self._update(snapshot,now,enabled,camera_path)
        except Exception:
            traceback.print_exc()
            self._retry = now+30
            self._version = self._uv = None
            self._rings = []
            self.summary = dict(state='invalid',active=0)
            with Usd.EditContext(self.stage,self.stage.GetSessionLayer()):
                self.stage.RemovePrim(self.root)

    def _update(self,snapshot,now,enabled,camera_path):
        data = snapshot.get('fences')
        if not data:
            if self._version is not None:
                self.suspend()
            return
        updated = data['updated']
        stale = bool(updated and not 0<=now-updated<MAX_AGE) or now-snapshot['updated']>=8
        state = 'stale' if stale else data['state']
        version = (updated,state,enabled)
        if version!=self._version or now>=self._next or now<self._last:
            self._version = version
            self._next = math.inf
            active = []
            if updated and not stale:
                for item in data['items']:
                    if now<item['start']:
                        self._next = min(self._next,item['start'])
                    elif now<=item['end']:
                        active.append(item)
                        self._next = min(self._next,math.nextafter(item['end'],math.inf))
            self._replace([ring for item in active for ring in item['rings']] if enabled else [])
            self.summary = dict(state=state,updated=updated,total=data['total'],
                                rejected=data['rejected'],active=len(active))
        self._last = now
        # Absolute phase avoids drift on high-FPS streams and after skipped frames.
        frame = int(now*24)
        if self._uv is not None and self._frame!=frame:
            self._scroll[:,0] = self._base[:,0]+(now%PERIOD)/PERIOD
            # The curtain is double-sided. Reverse only the back-facing
            # segments so that an observer inside never reads mirrored text.
            camera = UsdGeom.Camera.Get(self.stage,camera_path) if camera_path else None
            if camera:
                pose = camera.ComputeLocalToWorldTransform(Usd.TimeCode.Default())
                if camera.GetProjectionAttr().Get()==UsdGeom.Tokens.orthographic:
                    dx,dy,_ = pose.TransformDir(Gf.Vec3d.ZAxis())
                else:
                    x,y,_ = pose.ExtractTranslation()
                    dx,dy = x-self._starts[:,0],y-self._starts[:,1]
                back = self._edges[:,0]*dy > self._edges[:,1]*dx
                self._scroll.reshape(-1,4,2)[back,:,0] *= -1
            with Usd.EditContext(self.stage,self.stage.GetSessionLayer()):
                self._uv.Set(Vt.Vec2fArray.FromNumpy(self._scroll))
            self._frame = frame
