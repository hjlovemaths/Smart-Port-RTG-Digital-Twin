"""Ship-box pickup by the selected quay crane and spreader."""
import builtins
from pxr import Gf,Usd,UsdGeom
from sts_control import STSController
from sts_unload_task import UnloadTask,SHIP,BOX,bounds,translate


CAD_TRANSIT_Z = 24.0  # Box-top elevation clears the CAD portal's low transverse girders.


def quay_clear_height(pick_z, place_z, height, *, cad):
    clearance = max(pick_z, place_z) + height + 1.5
    return max(clearance, CAD_TRANSIT_Z) if cad else clearance


class ShipPickup(UnloadTask):
    def __init__(self,stage,layer,box_path=BOX,defer_pick=False,size_ft=40,defer_sts=False,*,animate_source=True):
        self.stage=stage;self.layer=layer;self.box_path=box_path
        self.c=None;self.owns_controller=not defer_sts;self.size_ft=size_ft
        self.closed=False;self.phase='Ready';self.held_sea=None
        self.attached=False;self.finished=False;self.configured=False
        self.allow_place=None
        self.animate_source=animate_source
        box=bounds(stage,box_path)
        self.source=box.GetMidpoint();self.height=box.GetSize()[2]
        size = box.GetSize()
        self.width, self.length = sorted((size[0], size[1]))
        self.cad = False
        # heading is absolute (long side along Y at zero), not an extra
        # rotation on top of the source asset's inherited orientation.
        self.source_heading=90. if box.GetSize()[0]>box.GetSize()[1] else 0.
        self.pick=Gf.Vec3d(self.source[0],self.source[1],box.GetMax()[2])
        if not defer_sts:
            self.bind_sts(STSController(stage,'STS_01'),prepare_pick=not defer_pick)
            self.home=dict(self.c.state);self.home_size=self.c.spreader_size_ft
            sea=getattr(builtins,'_smart_port_sea_motion',None)
            if sea and not sea.closed and sea.stage==stage:
                sea.hold(SHIP);self.held_sea=sea
        if animate_source:
            with Usd.EditContext(stage,layer):
                stage.OverridePrim(SHIP).SetInstanceable(False)
                xf=UsdGeom.Xformable(stage.GetPrimAtPath(box_path))
                self.box_op=xf.AddTransformOp(UsdGeom.XformOp.PrecisionDouble,'iecsShipPickup')
                xf.SetXformOpOrder([self.box_op]+[op for op in xf.GetOrderedXformOps() if op!=self.box_op])
                self.box_op.Set(Gf.Matrix4d(1))
                self.parent_inv=UsdGeom.XformCache().GetLocalToWorldTransform(stage.GetPrimAtPath(box_path).GetParent()).GetInverse()
        if self.c:self.c.hold()

    def bind_sts(self,controller,prepare_pick=False):
        self.c=controller
        self.c.set_spreader_size(self.size_ft)
        self.cad = hasattr(controller, 'cargo_pose')
        fit_cargo = getattr(controller, 'configure_cargo_geometry', None)
        if self.cad and fit_cargo and self.width < 2.0 and self.length < (4.0 if self.size_ft == 20 else 8.0):
            # The legacy port has scaled 20-ft and 40-ft demonstration boxes.
            fit_cargo(self.length, self.width)
        self.clear_z=max(self.pick[2]+self.height+1.5,self.contact()[2])
        if prepare_pick:
            self.pick_pose=self.pose(self.pick)
            self.pick_high=self.pose(Gf.Vec3d(self.pick[0],self.pick[1],self.clear_z))

    def configure(self,truck_center,deck_top):
        self.place=Gf.Vec3d(truck_center[0],truck_center[1],deck_top+self.height)
        if self.cad:
            self.clear_z = quay_clear_height(self.pick[2], self.place[2], self.height, cad=True)
            self.pick_high = self.pose(Gf.Vec3d(self.pick[0], self.pick[1], self.clear_z))
        self.place_pose=self.pose(self.place)
        self.place_high=self.pose(Gf.Vec3d(self.place[0],self.place[1],self.clear_z))
        self.phase='Raise clear';self.c.command(hoist=self.pick_high['hoist'])
        self.configured=True

    def contact(self):
        if hasattr(self.c, 'cargo_contact'):
            return self.c.cargo_contact()
        return super().contact()

    def pose(self, point):
        if hasattr(self.c, 'cargo_pose'):
            return self.c.cargo_pose(point)
        return super().pose(point)

    def configure_loading(self,truck_center,ship_center,*,deck_top=.685):
        self.loading=True
        self.pick=Gf.Vec3d(truck_center[0],truck_center[1],deck_top+self.height)
        self.place=Gf.Vec3d(*ship_center)+Gf.Vec3d(0,0,self.height/2)
        self.clear_z=quay_clear_height(self.pick[2],self.place[2],self.height,cad=self.cad)
        self.pick_pose=self.pose(self.pick);self.place_pose=self.pose(self.place)
        self.pick_high=self.pose(Gf.Vec3d(self.pick[0],self.pick[1],self.clear_z))
        self.place_high=self.pose(Gf.Vec3d(self.place[0],self.place[1],self.clear_z))
        self.phase='Raise clear';self.c.command(hoist=self.pick_high['hoist'])
        self.configured=True

    def set_box_world(self,center,heading=0.):
        if not self.animate_source:return
        # All motion opinions must be authored in the same stronger session layer.
        with Usd.EditContext(self.stage,self.layer):
            super().set_box_world(center,heading-self.source_heading)

    def move_box(self):
        # Port orders use a separate cargo visual and sample its contact after stepping.
        if self.animate_source:
            super().move_box()

    def step(self,dt):
        # Controller clamps each tick to 0.1; substep to preserve speed multipliers.
        remaining=dt
        while remaining>1e-8:
            step=min(.05,remaining);remaining-=step
            self.c.tick(step)
            if self.attached:self.move_box()
            if any(abs(self.c.state[a]-v)>.0001 for a,v in self.c.targets.items()):continue
            if self.phase=='Raise clear':self.go('Align with loaded truck' if getattr(self,'loading',False) else 'Align with ship box',self.pick_high)
            elif self.phase in ('Align with ship box','Align with loaded truck'):self.go('Lower to box',self.pick_pose)
            elif self.phase=='Lower to box':
                self.attached=True;self.move_box()
                if set_lock:=getattr(self.c,'set_spreader_lock',None):
                    set_lock(True)
                    self.phase='Raising corner guides'
                else:self.go('Locked - lift box',self.pick_high)
            elif self.phase=='Raising corner guides':
                if not self.c.guides_moving:self.go('Locked - lift box',self.pick_high)
            elif self.phase=='Locked - lift box':self.go('Transfer to ship' if getattr(self,'loading',False) else 'Transfer to truck',self.place_high)
            elif self.phase in ('Transfer to truck','Transfer to ship'):
                if self.allow_place is not None and not self.allow_place():
                    self.phase='Waiting for IECS landing permission'
                    return False
                self.go('Lower onto ship' if getattr(self,'loading',False) else 'Lower onto trailer',self.place_pose)
            elif self.phase=='Waiting for IECS landing permission':
                if not self.allow_place():return False
                self.go('Lower onto trailer',self.place_pose)
            elif self.phase in ('Lower onto trailer','Lower onto ship'):
                self.move_box();self.attached=False
                if set_lock:=getattr(self.c,'set_spreader_lock',None):
                    set_lock(False)
                    self.phase='Lowering corner guides'
                else:self.go('Unlocked - raise spreader',self.place_high)
            elif self.phase=='Lowering corner guides':
                if not self.c.guides_moving:self.go('Unlocked - raise spreader',self.place_high)
            elif self.phase=='Unlocked - raise spreader':self.finished=True;return True
        return self.finished

    def close(self):
        if self.closed:return
        self.closed=True
        if self.c and self.owns_controller:self.c.close()
        if self.held_sea and not self.held_sea.closed:self.held_sea.release(SHIP)
