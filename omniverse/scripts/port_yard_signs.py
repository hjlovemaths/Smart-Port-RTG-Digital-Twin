"""Temporary, camera-facing yard category signs and pulsing pavement lights."""
import math

from pxr import Gf, Sdf, UsdGeom, UsdShade, Vt


# Paths in the same 24-unit icon grid and bit order as zoneIcons in the
# web client. Only the eight-bit category mask crosses the HTTP boundary.
ICONS = {
    'box': ((3,7,12,2,21,7,21,17,12,22,3,17,3,7), (3,7,12,12,21,7), (12,12,12,22), (7.5,4.5,16.5,9.5)),
    'inbound': ((12,2,12,14), (7,9,12,14,17,9), (4,14,2,17,2,21,22,21,22,17,20,14), (2,17,7,17,8,19,16,19,17,17,22,17)),
    'outbound': ((12,14,12,2), (7,7,12,2,17,7), (4,14,2,17,2,21,22,21,22,17,20,14), (2,17,7,17,8,19,16,19,17,17,22,17)),
    'transit': ((2,8,21,8), (16,3,21,8,16,13), (22,16,3,16), (8,11,3,16,8,21)),
    'reefer': ((12,2,12,22), (4,7,20,17), (4,17,20,7), (9,3,12,6,15,3), (9,21,12,18,15,21), (4,10,7,9,6,6), (20,14,17,15,18,18), (6,18,7,15,4,14), (20,10,17,9,18,6)),
    'shared': ((8,6,16,6,16,18,8,18,8,6), (5,4,2,4,2,20,5,20), (19,4,22,4,22,20,19,20)),
    'large': ((2,10,2,3,9,3), (15,3,22,3,22,10), (2,14,2,21,9,21), (15,21,22,21,22,14), (6,12,18,12), (9,9,6,12,9,15), (15,9,18,12,15,15)),
    'danger': ((12,2,22,12,12,22,2,12,12,2), (12,7,12,13), (12,16,12,16.2)),
}
CYCLE = 3.6
# Match the card's sRGB --meter colours in smartport-hdt.css. The USD
# shader expects linear RGB. Multiplying a single vector preserves its hue.
BLUE, GREEN, RED = '75baff', '46ddbf', 'ff8c8b'
PALETTE = (BLUE, GREEN, BLUE, GREEN, BLUE, GREEN, BLUE, RED)


def linear(rgb):
    return Gf.Vec3f(*[((v/255.+.055)/1.055)**2.4 for v in bytes.fromhex(rgb)])


def yard_colors(mask):
    return tuple(dict.fromkeys(c for i,c in enumerate(PALETTE) if mask & (1<<i)))


# Conservative clear depths (m) from each end stripe to the road mesh
# across rows 3 and 4 on Waisi. Some cross streets run at an angle.
APRON_DEPTH = {
    '1G': 3.4, '1H': 3.2, '3B': 4.5, '3C': 4.3, '3D': 4.1,
    '3E': 4., '3F': 4.5, '3H': 4.4, '45': 3.5, '46': 3.3,
    '47': 3.3, 'N8': 3.3, 'N9': 2.95,
}
HALO = 1.55


def _mesh(stage, path, faces, color, emission, opacity=1.):
    mesh=UsdGeom.Mesh.Define(stage,path)
    vertices=Vt.Vec3fArray([pt for face in faces for pt in face])
    mesh.CreatePointsAttr(vertices)
    mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(vertices))
    mesh.CreateFaceVertexIndicesAttr(Vt.IntArray(range(len(vertices))))
    mesh.CreateFaceVertexCountsAttr([len(face) for face in faces])
    mesh.CreateSubdivisionSchemeAttr('none')
    mesh.CreateDoubleSidedAttr(True)
    mesh.CreateDisplayColorAttr([color])
    mesh.CreateDisplayOpacityAttr([opacity])
    UsdGeom.PrimvarsAPI(mesh).CreatePrimvar('doNotCastShadows',Sdf.ValueTypeNames.Bool).Set(True)
    mat=UsdShade.Material.Define(stage,path+'/Paint')
    shader=UsdShade.Shader.Define(stage,path+'/Paint/Surface')
    shader.CreateIdAttr('UsdPreviewSurface')
    shader.CreateInput('diffuseColor',Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*color)*.22)
    shader.CreateInput('emissiveColor',Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*color)*emission)
    shader.CreateInput('opacity',Sdf.ValueTypeNames.Float).Set(opacity)
    mat.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(),'surface')
    UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(mat)
    return shader


def _strokes(lines,width,z):
    strokes=[]
    for line in lines:
        for (x,y),(u,v) in zip(line,line[1:]):
            length=math.hypot(u-x,v-y)
            dx,dy=width*(y-v)/length,width*(u-x)/length
            strokes.append([(x+dx,y+dy,z),(x-dx,y-dy,z),(u-dx,v-dy,z),(u+dx,v+dy,z)])
        for x,y in line:
            strokes.append([(x+width*math.cos(i*math.pi/4),y+width*math.sin(i*math.pi/4),z) for i in range(8)])
    return strokes


def _glyph(stage,path,name,pulse):
    """Only the luminous strokes and their translucent fringe have geometry."""
    UsdGeom.Xform.Define(stage,path)
    lines=[[(x-12,12-y) for x,y in zip(flat[::2],flat[1::2])] for flat in ICONS[name]]
    color=linear(PALETTE[tuple(ICONS).index(name)])
    core=_mesh(stage,path+'/Icon',_strokes(lines,.84,0.),color,.85)
    fringe=_mesh(stage,path+'/Glow',_strokes(lines,HALO,-.1),color,.42,.24)
    pulse.add(core,color,.52,1.15)
    pulse.add(fringe,color,.06,.94)
    return max(math.hypot(x,y) for line in lines for x,y in line)+HALO


def _apron(yard):
    # Leave room for the 0.82 m wide selection stripe and a small gap.
    inner,outer=.51,APRON_DEPTH.get(yard.block,4.65)-.06
    return (outer+inner)*.5,(outer-inner)*.5


def anchors(yard):
    """Use measured row centres even when the row order is reversed."""
    a,b,_,_=yard.perimeter()
    axis=(b-a).GetNormalized()
    middle=(yard.lanes[3]+yard.lanes[4])*.5
    offset=yard.matrix.TransformDir(Gf.Vec3d(middle-yard.inverse.Transform(a)[0],0.,2.28))
    distance,_=_apron(yard)
    return a+offset-axis*distance,b+offset+axis*distance


def _clear_number(stage,block,yard):
    """Offset the baked ground number only in the temporary display layer."""
    panel=stage.GetPrimAtPath('/World/Yard_'+block+'_YardCodePanel')
    code=stage.GetPrimAtPath('/World/Yard_'+block+'_YardCode')
    if not panel or not code or any(UsdGeom.Xformable(p).GetOrderedXformOps() for p in (panel,code)):
        return ()
    points=UsdGeom.Mesh(panel).GetPointsAttr().Get()
    if not points:
        return ()
    local=[yard.inverse.Transform(Gf.Vec3d(p)) for p in points]
    current=sum(local,Gf.Vec3d())/len(local)
    mid=(yard.lanes[3]+yard.lanes[4])*.5
    side=1 if current[0]>=mid-.01 else -1
    # Fit the whole panel between the end stripe and the road, including
    # narrow aprons. Transform the lettering and its panel as one unit.
    end=min(anchors(yard),key=lambda p:abs(yard.inverse.Transform(p)[1]-current[1]))
    target=yard.inverse.Transform(end)
    target[0]+=side*2.1*abs(yard.lanes[3]-yard.lanes[4])
    _,radius=_apron(yard)
    scale=min(1.,radius/max(abs(p[1]-current[1]) for p in local))
    transform=Gf.Matrix4d(1.).SetScale(Gf.Vec3d(scale,scale,1.))
    shift=yard.matrix.Transform(target)-transform.Transform(yard.matrix.Transform(current))
    transform.SetTranslateOnly(Gf.Vec3d(shift[0],shift[1],0.))
    for prim in (panel,code):
        UsdGeom.Xformable(prim).AddTransformOp(opSuffix='yardSign').Set(transform)
    return panel,code


class YardSigns:
    """Share each pictogram across the two ends of every matching block."""
    def __init__(self,stage,path,yards,masks,pulse):
        self.stage=stage
        self.inst=UsdGeom.PointInstancer.Define(stage,path)
        names,indices,sizes=[],[],[]
        positions=[]
        self.numbers=[]
        self.groups=[]
        used={}
        for block,mask in masks:
            types=[n for n in range(len(ICONS)) if mask&(1<<n)]
            yard=yards[block]
            if not types:
                continue
            across=yard.matrix.TransformDir(Gf.Vec3d.XAxis()).GetNormalized()
            self.numbers.extend(_clear_number(stage,block,yard))
            # Keep even and odd groups symmetric and inside the two central rows.
            pitch=2.*abs(yard.lanes[4]-yard.lanes[3])/len(types)
            _,max_radius=_apron(yard)
            for center in anchors(yard):
                if len(types)>1:
                    self.groups.append((len(positions),center,across,pitch,len(types)))
                for i,n in enumerate(types):
                    if n not in used:
                        name=tuple(ICONS)[n]
                        names.append(path+'/'+name)
                        used[n]=len(names)-1,_glyph(stage,names[-1],name,pulse)
                    index,radius=used[n]
                    indices.append(index)
                    sizes.append(Gf.Vec3f(min(max_radius,pitch*.44)/radius))
                    positions.append(Gf.Vec3f(center+across*((i-(len(types)-1)/2)*pitch)))
        self.inst.GetPrototypesRel().SetTargets(names)
        self.inst.CreateProtoIndicesAttr(indices)
        self.inst.CreateScalesAttr(sizes)
        self.positions=self.inst.CreatePositionsAttr(Vt.Vec3fArray(positions))
        self.count=len(positions)
        self.rotations=self.inst.CreateOrientationsAttr()
        self.last=None

    def restore_numbers(self):
        for prim in self.numbers:
            if prim:
                prim.RemoveProperty('xformOp:transform:yardSign')
                prim.RemoveProperty('xformOpOrder')

    def orient(self,camera):
        prim=self.stage.GetPrimAtPath(camera) if camera else None
        rot=(UsdGeom.XformCache().GetLocalToWorldTransform(prim).ExtractRotationQuat()
             if prim else Gf.Quatd(1.))
        if self.last is not None and abs(Gf.Dot(self.last,rot))>.999999:
            return
        # Tilt the line of icons around its fixed midpoint so a shallow
        # viewing angle cannot project multiple categories onto one another.
        positions=self.positions.Get() if self.groups else None
        up=Gf.Vec3d.ZAxis()
        normal=rot.Transform(up)
        for first,center,across,pitch,count in self.groups:
            direction=across*normal[2]-up*Gf.Dot(across,normal)
            axis=direction.GetNormalized() if direction.GetLength()>1e-5 else across
            for i in range(count):
                positions[first+i]=Gf.Vec3f(center+axis*((i-(count-1)/2)*pitch))
        with Sdf.ChangeBlock():
            if positions is not None:
                self.positions.Set(positions)
            self.rotations.Set(Vt.QuathArray([Gf.Quath(rot)]*self.count))
        self.last=rot


class YardPulse:
    """Animate only shared material inputs, never the box instances or lanes."""
    def __init__(self):
        self.channels=[]
        self.next_tick=0.
        self.steady=False

    def add(self,shader,color,low=.12,high=1.12):
        self.channels.append((shader.GetInput('diffuseColor'),shader.GetInput('emissiveColor'),
                              Gf.Vec3f(*color),low,high))

    def update(self,now,*,steady=False):
        if not self.channels or now<self.next_tick:
            return
        self.next_tick=now+1./30
        if self.steady and steady:
            return
        self.steady=steady
        glow=.5 if steady else .5-.5*math.cos(math.tau*(now%CYCLE)/CYCLE)
        with Sdf.ChangeBlock():
            for diffuse,emissive,color,low,high in self.channels:
                diffuse.Set(color*(.06+.12*glow))
                emissive.Set(color*(low+(high-low)*glow))
