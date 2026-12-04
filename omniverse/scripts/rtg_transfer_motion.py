"""Task-owned RTG motion and measured, continuous 20/40-foot telescoping."""
import math
from pxr import Gf,Sdf,Usd,UsdGeom,Vt
from ship_transfer_plan import box
from rtg_live_control import (
    GANTRY_PATH,TROLLEY_PATH,HOIST_PATH,ROPE_SYSTEM_PATH,
    SPREADER_TELESCOPE_TRAVEL_M,SPREADER_TELESCOPE_SPEED_M_S,
    SPREADER_LIVE_TELESCOPE_OP_SUFFIX,
)
from usd_motion_properties import attribute_spec
from yard_coordinate_mapping import VISUAL_YARD_LAYOUT_CENTER_X_M, YARD_COLUMN_CENTERS_X

PRIMARY_ROOT = GANTRY_PATH.rsplit('/', 1)[0]
YARD_OFFSETS = {
    number: center - VISUAL_YARD_LAYOUT_CENTER_X_M
    for number, center in enumerate(reversed(YARD_COLUMN_CENTERS_X), 1)
}


def rtg_id(number):
    return f'RTG_{number:02d}'


def rtg_path(number):
    return PRIMARY_ROOT if number == 5 else f'/World/PortAndRTG/{rtg_id(number)}'


def author_port_rtgs(stage):
    """Compose the fleet before Kit opens the port stage."""
    time = Usd.TimeCode(stage.GetStartTimeCode())
    cache = UsdGeom.XformCache(time)
    primary = stage.GetPrimAtPath(PRIMARY_ROOT)
    parent_inv = cache.GetLocalToWorldTransform(primary.GetParent()).GetInverse()
    base = UsdGeom.Xformable(primary).GetLocalTransformation(time)
    for number, shift in YARD_OFFSETS.items():
        if number == 5:
            continue
        path = rtg_path(number)
        crane = UsdGeom.Xform.Define(stage, path)
        crane.GetPrim().GetReferences().AddInternalReference(PRIMARY_ROOT)
        crane.GetPrim().SetInstanceable(False)
        # Yards 1 and 8 have no parked static crane to display between jobs.
        visibility = UsdGeom.Tokens.inherited if number in (1, 8) else UsdGeom.Tokens.invisible
        crane.CreateVisibilityAttr(visibility)
        _home_matrix(crane, base * tr(parent_inv.TransformDir(Gf.Vec3d(shift, 0, 0))))
        author_rtg_home_parts(stage, path, time)


def author_rtg_home_parts(stage, path, time):
    for axis in (GANTRY_PATH, TROLLEY_PATH, HOIST_PATH):
        member = UsdGeom.Xformable(stage.GetPrimAtPath(path + axis.removeprefix(PRIMARY_ROOT)))
        origin = UsdGeom.Xformable(stage.GetPrimAtPath(axis)).GetLocalTransformation(time)
        _home_matrix(member, origin)
    for side in ('FRONT', 'REAR'):
        telescope = HOIST_PATH + '/ANIM_CTRL_SPREADER_TELESCOPE_' + side
        member = UsdGeom.Xformable(stage.GetPrimAtPath(path + telescope.removeprefix(PRIMARY_ROOT)))
        origin = UsdGeom.Xformable(stage.GetPrimAtPath(telescope)).GetLocalTransformation(time)
        _home_matrix(member, origin)
        member.GetPrim().CreateAttribute(
            'xformOp:translate:' + SPREADER_LIVE_TELESCOPE_OP_SUFFIX, Sdf.ValueTypeNames.Double3
        ).Set(Gf.Vec3d(0))
    rope = UsdGeom.BasisCurves.Get(stage, path + ROPE_SYSTEM_PATH.removeprefix(PRIMARY_ROOT))
    rope.GetPointsAttr().Set(UsdGeom.BasisCurves.Get(stage, ROPE_SYSTEM_PATH).GetPointsAttr().Get(time))


def _home_matrix(xform, matrix):
    op = xform.AddTransformOp(UsdGeom.XformOp.PrecisionDouble, 'portHome')
    op.Set(matrix)
    xform.SetXformOpOrder([op])


def tr(v):return Gf.Matrix4d(1).SetTranslate(Gf.Vec3d(v))


def read_spreader_size_ft(stage):
    values=[]
    for side,sign in (('FRONT',1),('REAR',-1)):
        prim=stage.GetPrimAtPath(HOIST_PATH+'/ANIM_CTRL_SPREADER_TELESCOPE_'+side)
        if not prim:return None
        attr=prim.GetAttribute('xformOp:translate:'+SPREADER_LIVE_TELESCOPE_OP_SUFFIX)
        value=attr.Get() if attr else None
        offset=sign*value[1] if value is not None else 0.
        if not math.isfinite(offset) or not -.001<=offset<=SPREADER_TELESCOPE_TRAVEL_M+.001:return None
        values.append(offset)
    if abs(values[0]-values[1])>.001:return None
    return 40-20*(sum(values)/2)/SPREADER_TELESCOPE_TRAVEL_M


class SessionProperties:
    """Temporarily own specific strongest-session properties, restoring exactly.

    A task sublayer cannot override an xformOpOrder authored by manual control
    in the session root. Back up only owned properties, never the entire session.
    """
    def __init__(self,stage):
        self.stage=stage;self.root=stage.GetSessionLayer()
        self.backup=Sdf.Layer.CreateAnonymous('rtg_task_property_backup.usda')
        self.saved={};self.missing_prims=set()

    def claim(self,path,kind,variability=Sdf.VariabilityVarying):
        if path not in self.saved:
            present=self.root.GetPropertyAtPath(path) is not None
            self.saved[path]=present
            prim_path=path.GetPrimPath()
            if present:
                Sdf.CreatePrimInLayer(self.backup,prim_path)
                Sdf.CopySpec(self.root,path,self.backup,path)
            parent=prim_path
            while parent!=Sdf.Path.absoluteRootPath:
                if not self.root.GetPrimAtPath(parent):self.missing_prims.add(parent)
                parent=parent.GetParentPath()
        return attribute_spec(self.root,path,kind,variability)

    def close(self):
        with Sdf.ChangeBlock():
            for path,present in self.saved.items():
                if present:Sdf.CopySpec(self.backup,path,self.root,path)
                elif spec:=self.root.GetPropertyAtPath(path):spec.owner.RemoveProperty(spec)
            for path in sorted(self.missing_prims,key=lambda p:p.pathElementCount,reverse=True):
                spec=self.root.GetPrimAtPath(path)
                if spec and not spec.properties and not spec.nameChildren and set(spec.ListInfoKeys())<={'specifier'}:
                    edit=Sdf.BatchNamespaceEdit();edit.Add(path,Sdf.Path.emptyPath);self.root.Apply(edit)
        self.saved.clear();self.missing_prims.clear()


class VisualRTG:
    def __init__(self,stage,size_ft=20,*,root=PRIMARY_ROOT,x_offset=0.):
        if size_ft not in (20,40):raise ValueError('RTG吊具尺型须为20或40尺')
        self.stage=stage;self.properties=SessionProperties(stage);self.target_size_ft=size_ft
        self.root=root
        self.x_offset=x_offset
        self.gantry_path,self.trolley_path,self.hoist_path,self.rope_path=(
            root+path.removeprefix(PRIMARY_ROOT) for path in (GANTRY_PATH,TROLLEY_PATH,HOIST_PATH,ROPE_SYSTEM_PATH))
        self.ops=[];self.bases=[];self.directions=[];self.offset=[0.,0.,0.];self.goal=list(self.offset)
        self.telescopes=[];self.telescoping_offset=0.
        rig = stage.GetPrimAtPath(root)
        cad_extension = rig.GetAttribute('source:spreaderExtensionTravelM').Get() if rig else None
        self.spreader_rest_ft = 20 if cad_extension else 40
        self.spreader_travel_m = cad_extension or SPREADER_TELESCOPE_TRAVEL_M
        try:self.prepare()
        except Exception:self.close();raise

    def task_matrix(self,prim,base,live_name=None,live_value=None):
        xf=UsdGeom.Xformable(prim)
        op=xf.AddTransformOp(UsdGeom.XformOp.PrecisionDouble,'shipTransfer');op.Set(base)
        order=[op.GetOpName()]
        path=prim.GetPath()
        if live_name:
            live_spec=self.properties.claim(path.AppendProperty(live_name),Sdf.ValueTypeNames.Double3)
            live_spec.default=live_value
            order.append(live_name)
        xf.SetXformOpOrder([op])
        self.properties.claim(path.AppendProperty('xformOpOrder'),Sdf.ValueTypeNames.TokenArray,
                              Sdf.VariabilityUniform).default=Vt.TokenArray(order)
        target=self.stage.GetEditTarget()
        return target.GetLayer().GetAttributeAtPath(target.MapToSpecPath(op.GetAttr().GetPath()))

    def prepare(self):
        stage=self.stage
        target=stage.GetEditTarget();layer=target.GetLayer()
        defaults=[]
        start_time=stage.GetStartTimeCode()
        for p in Usd.PrimRange(stage.GetPrimAtPath(self.root)):
            for op in UsdGeom.Xformable(p).GetOrderedXformOps():
                a=op.GetAttr()
                if a.Get() is None and a.GetTimeSamples():
                    defaults.append((target.MapToSpecPath(a.GetPath()),a.GetTypeName(),a.GetVariability(),
                                     a.IsCustom(),a.Get(start_time)))
        # Read the composed state first, then publish the frozen defaults in one notice.
        with Sdf.ChangeBlock():
            for path,kind,variability,custom,value in defaults:
                attribute_spec(layer,path,kind,variability,custom).default=value
        cache=UsdGeom.XformCache()
        for path,axis in zip((self.gantry_path,self.trolley_path,self.hoist_path),((0,1,0),(1,0,0),(0,0,1))):
            prim=stage.GetPrimAtPath(path)
            self.directions.append(cache.GetLocalToWorldTransform(prim.GetParent()).TransformDir(Gf.Vec3d(axis)))
            base=UsdGeom.Xformable(prim).GetLocalTransformation()
            self.ops.append(self.task_matrix(prim,base));self.bases.append(base)
        values=[];live_name='xformOp:translate:'+SPREADER_LIVE_TELESCOPE_OP_SUFFIX
        for side,sign in (('FRONT',1),('REAR',-1)):
            if self.spreader_rest_ft == 20:
                sign = -sign
            prim=stage.GetPrimAtPath(self.hoist_path+'/ANIM_CTRL_SPREADER_TELESCOPE_'+side)
            current=prim.GetAttribute(live_name)
            value=Gf.Vec3d(current.Get()) if current and current.Get() is not None else Gf.Vec3d(0)
            offset=sign*value[1]
            if not math.isfinite(offset) or not -.001<=offset<=self.spreader_travel_m+.001:
                raise ValueError('当前RTG吊具伸缩状态无效，请先复位吊具')
            values.append(offset)
            base=Gf.Matrix4d(1)
            for old_op in UsdGeom.Xformable(prim).GetOrderedXformOps():
                if old_op.GetOpName()!=live_name:base=old_op.GetOpTransform(Usd.TimeCode.Default())*base
            self.task_matrix(prim,base,live_name,value)
            spec=self.properties.claim(prim.GetPath().AppendProperty(live_name),Sdf.ValueTypeNames.Double3)
            self.telescopes.append((prim,base,sign,live_name,spec))
        if abs(values[0]-values[1])>.001:raise ValueError('RTG吊具前后端伸缩不同步，拒绝取箱')
        self.telescoping_offset=sum(values)/2
        cache=UsdGeom.XformCache();feet=[]
        for p in Usd.PrimRange(stage.GetPrimAtPath(self.hoist_path)):
            if p.IsA(UsdGeom.Boundable) and 'RTG_SPREAD_REDRAW_red_corner_lock_foot_' in str(p.GetPath()):
                b=box(stage,p.GetPath());feet.append(Gf.Vec3d(b.GetMidpoint()[0],b.GetMidpoint()[1],b.GetMin()[2]))
        if len(feet)!=4:raise ValueError('RTG吊具四角锁点不完整，拒绝使用包围盒猜测吊点')
        self.local=cache.GetLocalToWorldTransform(stage.GetPrimAtPath(self.hoist_path)).GetInverse().Transform(sum(feet,Gf.Vec3d(0))/4)
        self.origin=self.contact();rope=UsdGeom.BasisCurves(stage.GetPrimAtPath(self.rope_path))
        points=rope.GetPointsAttr()
        self.rope_property=(points.GetPath(),points.GetTypeName())
        self.points=list(points.Get());self.lower=[];index=0
        for count in rope.GetCurveVertexCountsAttr().Get():
            self.lower.append(min(range(index,index+count),key=lambda i:self.points[i][2]));index+=count
        self.inverse=cache.GetLocalToWorldTransform(rope.GetPrim()).GetInverse()

    @property
    def current_size_ft(self):
        values=[]
        for prim,base,sign,name,_ in self.telescopes:
            value=prim.GetAttribute(name).Get()
            if value is None:return None
            values.append(sign*value[1])
        if len(values)!=2 or abs(values[0]-values[1])>.001:return None
        progress = (sum(values)/2) / self.spreader_travel_m
        return 20 + 20*progress if self.spreader_rest_ft == 20 else 40 - 20*progress

    @property
    def spreader_ready(self):
        size=self.current_size_ft
        if size is None or abs(size-self.target_size_ft)>1e-4:return False
        for prim,base,sign,name,_ in self.telescopes:
            value=prim.GetAttribute(name).Get()
            expected=tr(value)*base
            actual=UsdGeom.Xformable(prim).GetLocalTransformation()
            if actual!=expected and any(abs(actual[i][j]-expected[i][j])>1e-5
                                       for i in range(4) for j in range(4)):return False
        return True

    def tick_spreader(self,dt):
        target = 0. if self.target_size_ft == self.spreader_rest_ft else self.spreader_travel_m
        delta=target-self.telescoping_offset
        self.telescoping_offset+=max(-SPREADER_TELESCOPE_SPEED_M_S*dt,min(SPREADER_TELESCOPE_SPEED_M_S*dt,delta))
        with Sdf.ChangeBlock():
            for _,_,sign,_,spec in self.telescopes:
                spec.default=Gf.Vec3d(0,sign*self.telescoping_offset,0)
        return self.spreader_ready

    def contact(self):
        return UsdGeom.XformCache().GetLocalToWorldTransform(self.stage.GetPrimAtPath(self.hoist_path)).Transform(self.local)

    def command(self,point):
        if not (-6<=point[0]-self.x_offset<=8 and -.5<=point[1]<=505 and .1<=point[2]<=9):raise ValueError('RTG目标超出港区可视工作范围')
        delta=point-self.origin;goal=[Gf.Dot(delta,v)/Gf.Dot(v,v) for v in self.directions]
        if not (-12<=goal[1]<=12 and -9<=goal[2]<=2):raise ValueError('RTG目标超出原有可视行程限制')
        self.goal=goal

    def tick(self,dt):
        previous_hoist=self.offset[2]
        with Sdf.ChangeBlock():
            for i,speed in enumerate((8.,1.3,.8)):
                previous=self.offset[i]
                delta=self.goal[i]-previous
                self.offset[i]=previous+max(-speed*dt,min(speed*dt,delta))
                if self.offset[i]!=previous:
                    v=[0.,0.,0.];v[(1,0,2)[i]]=self.offset[i];self.ops[i].default=self.bases[i]*tr(v)
            if self.offset[2]!=previous_hoist:
                delta=self.inverse.TransformDir(self.directions[2]*self.offset[2]);points=list(self.points)
                for i in self.lower:points[i]=Gf.Vec3f(Gf.Vec3d(points[i])+delta)
                self.properties.claim(*self.rope_property).default=Vt.Vec3fArray(points)
        return all(abs(a-b)<1e-5 for a,b in zip(self.offset,self.goal))

    def close(self):self.properties.close()
