"""Kinematic STS_01 picking and measured contact against rendered cargo/trucks.

Ship structure slots are visual simulation boxes, not an inventory manifest.
"""
import math
import time
from pxr import Gf,Sdf,Tf,Usd,UsdGeom
from large_vessel_layout import SHIP
from rtg_driver_cargo import body_paths,bind_truck,members,truck_contact_bounds,world,write_world_transforms,TRUCK_OWNER,TRUCK,attr,ROOT as LIVE_ROOT,BODIES,MANUAL
from rtg_plc_contact import box_bounds,sweep_box
from rtg_plc_interaction import corners,rigid_pose
from ship_transfer_plan import PARK
from waigaoqiao_sts_operations import CARGO_ROOT, QUAY_PATH, VESSEL
from waigaoqiao_survey_spreader import LOCK_WIDTH
from rtg_cad_telescope import LOCK_PITCH

HELD='smartport:stsDriverHeldCargo'
SHIP_SLOTS=SHIP+'/StructureSlots'
QUAY_DECKS='/World/SMART_PORT_OFFSHORE_QUAY/Decks'

def cargo_bound(stage,prim,cache):
    """Measure a hidden Cube proxy or a visible ship box in world space."""
    if prim.IsA(UsdGeom.Cube):
        size=UsdGeom.Cube(prim).GetSizeAttr().Get()
        if size is None:return Gf.Range3d()
        return Gf.BBox3d(Gf.Range3d(Gf.Vec3d(-size/2),Gf.Vec3d(size/2)),world(prim)).ComputeAlignedRange()
    return cache.ComputeWorldBound(prim).ComputeAlignedRange()

class STSCargo:
    def __init__(self,stage,controller,contact_points,*,hoist_path=None):
        self.stage=stage;self.controller=controller;self.contact_points=contact_points
        self.hoist=stage.GetPrimAtPath(hoist_path or controller.path+'/Gantry/Trolley/Hoist')
        self.held=attr(self.hoist,HELD,'') or None;self.relative={};self.last_matrix=None
        self.site = bool(stage.GetPrimAtPath(CARGO_ROOT))
        self.slot_root = CARGO_ROOT if self.site else SHIP_SLOTS
        self.ship_path = VESSEL if self.site else SHIP
        self.frame = world(stage.GetPrimAtPath(CARGO_ROOT)) if self.site else Gf.Matrix4d(1)
        self.inverse_frame = self.frame.GetInverse()
        self.records={};self.decks={};self.truck_shapes=[];self.static_shapes=[];self.landing_shapes=[];self.last_refresh=-1e9;self.ship_world=None;self.local_bounds={}
        self.ship_bays=None;self.ship_records={};self.truck_geometry={};self.truck_contacts={}
        self.truck_pads = {}
        self.scan_center = None
        self.site_stock = None
        self.stock_shapes = []
        self.spreader_profile = None
        self.dirty=True;self.subscription=Tf.Notice.Register(Usd.Notice.ObjectsChanged,self.changed,stage)
        try:
            if self.held:self.capture(self.held)
            elif not self.site:
                self._fit_compact_spreader(self.controller.spreader_size_ft)
        except BaseException:self.close();raise

    def _fit_compact_spreader(self, size):
        fit = getattr(self.controller, 'configure_cargo_geometry', None)
        if fit:
            from yard_inventory_loader import (
                CONTAINER_LENGTH_20FT_Y_M, CONTAINER_LENGTH_40FT_Y_M, CONTAINER_WIDTH_X_M,
            )

            lengths = {20: CONTAINER_LENGTH_20FT_Y_M, 40: CONTAINER_LENGTH_40FT_Y_M}
            fit(lengths[size], CONTAINER_WIDTH_X_M)

    def changed(self,notice,sender):
        for path in (*notice.GetResyncedPaths(),*notice.GetChangedInfoOnlyPaths()):
            name=str(path.GetPrimPath())
            if name in ('/','/World') or (path.IsPrimPath() and self.slot_root.startswith(name+'/')):
                self.ship_bays=None;self.local_bounds.clear();self.dirty=True
            if name==self.slot_root or name.startswith(self.slot_root+'/'):
                if self.held and (name==self.held or name.startswith(self.held+'/')):continue
                parts=name[len(self.slot_root)+1:].split('/') if name != self.slot_root else []
                depth = 1 if self.site else 2
                if len(parts)>=depth:
                    slot=self.slot_root+'/'+ '/'.join(parts[:depth])
                    self.local_bounds.pop(slot,None)
                    # Truck-carried boxes are measured by the dynamic registry.
                    prim=self.stage.GetPrimAtPath(slot)
                    if path.IsPropertyPath() and path.name.startswith('xformOp:') and attr(prim,TRUCK_OWNER)==TRUCK:
                        continue
                else:self.local_bounds.clear()
                self.ship_bays=None;self.dirty=True
            quay = QUAY_PATH if self.site else QUAY_DECKS
            if name.startswith(quay) or quay.startswith(name+'/') or name.startswith(self.ship_path+'/Bridge'):
                self.dirty=True
            if self.site and (name == self.ship_path or name.startswith(self.ship_path + '/Model')):
                self.site_stock = None
                self.dirty = True
            for root in (TRUCK,PARK):
                if name==root and path.IsPropertyPath() and path.name.startswith(('xformOp:','visibility')):
                    continue
                if name in ('/',root) or name.startswith(root+'/') or (path.IsPrimPath() and root.startswith(name+'/')):
                    self.truck_geometry.pop(root,None);self.truck_contacts.pop(root,None)

    def close(self):
        if self.subscription:self.subscription.Revoke();self.subscription=None

    @property
    def locked(self):return bool(self.held)

    def capture(self,path):
        parts=members(self.stage,path)
        if not parts:raise ValueError('闭锁箱子已不存在，不能恢复操作')
        inverse=world(self.hoist).GetInverse()
        self.relative={str(p.GetPath()):world(p)*inverse for p in parts};self.last_matrix=None

    def _ship_bay_index(self,xforms):
        """Index slot origins in each bay so ship motion does not rebuild the index."""
        result=[]
        root=self.stage.GetPrimAtPath(self.slot_root)
        bays = ((root,) if self.site else root.GetChildren()) if root else ()
        for bay in bays:
            envelope=Gf.Range3d();slots=[];independent=[]
            for prim in bay.GetChildren():
                size=attr(prim,'ship:sizeFt')
                if size not in (20,40):continue
                local,reset=xforms.ComputeRelativeTransform(prim,bay)
                if reset:
                    independent.append((prim,size))
                else:
                    slots.append((prim,size))
                    envelope.UnionWith(local.ExtractTranslation())
            result.append((bay,envelope,slots,independent))
        return result

    def _near_ship_slots(self,centre,xforms):
        if self.ship_bays is None:self.ship_bays=self._ship_bay_index(xforms)
        for bay,envelope,slots,independent in self.ship_bays:
            yield from independent
            if not slots:continue
            bounds=Gf.BBox3d(envelope,xforms.GetLocalToWorldTransform(bay)).ComputeAlignedRange()
            lo,hi=bounds.GetMin(),bounds.GetMax()
            margin = 10 if self.site else 7.000001
            if all(lo[i]-margin<=centre[i]<=hi[i]+margin for i in (0,1)):
                yield from slots

    def _bound(self, prim, cache, *, transforms=None):
        if not self.site:
            return cargo_bound(self.stage, prim, cache)
        # Whole-prim USD bounds can already enclose a rotated world-axis box.
        # Transform each authored leaf extent directly into berth coordinates.
        result = Gf.Range3d()
        transforms = transforms or UsdGeom.XformCache()
        for part in Usd.PrimRange(prim, Usd.TraverseInstanceProxies()):
            if part.IsA(UsdGeom.Cube):
                half = UsdGeom.Cube(part).GetSizeAttr().Get() / 2
                extent = (Gf.Vec3d(-half), Gf.Vec3d(half))
            elif part.IsA(UsdGeom.Boundable):
                extent = UsdGeom.Boundable(part).GetExtentAttr().Get()
            else:
                continue
            if extent:
                bounds = Gf.Range3d(Gf.Vec3d(extent[0]), Gf.Vec3d(extent[1]))
                matrix = transforms.GetLocalToWorldTransform(part) * self.inverse_frame
                result.UnionWith(Gf.BBox3d(bounds, matrix).ComputeAlignedRange())
        return result

    def _site_surfaces(self, ship, cache):
        # The quay mesh is already rotated into the survey coordinates.
        # Measure its vertices in berth axes to avoid putting ground over water.
        quay = UsdGeom.Mesh.Get(self.stage, QUAY_PATH)
        if quay:
            transform = world(quay.GetPrim()) * self.inverse_frame
            bounds = box_bounds([transform.Transform(Gf.Vec3d(p)) for p in quay.GetPointsAttr().Get()])
            self.static_shapes.append(('quay:ground', bounds))
            self.landing_shapes.append(('quay:ground', bounds))
        hatches = ship.GetChild('Hatches')
        for hatch in hatches.GetChildren():
            for cover in hatch.GetChildren():
                if not cover.IsA(UsdGeom.Cube) or not cover.GetName().startswith('Cover'):
                    continue
                bound = self._bound(cover,cache)
                surface = (str(cover.GetPath())+':deck', (tuple(bound.GetMin()), tuple(bound.GetMax())))
                self.static_shapes.append(surface)
                self.landing_shapes.append(surface)
    def _site_stock_bounds(self, ship, cache):
        """Measure the visible ship inventory separately from the practice boxes."""
        model = ship.GetChild('Model')
        transforms = UsdGeom.XformCache()
        stock = []
        for bay in model.GetChildren() if model else ():
            for box in bay.GetChildren():
                if (attr(box, 'ship:sizeFt') not in (20, 40) or
                        UsdGeom.Imageable(box).ComputeVisibility() == UsdGeom.Tokens.invisible):
                    continue
                measured = self._bound(box, cache, transforms=transforms)
                if not measured.IsEmpty():
                    stock.append((str(box.GetPath()), (tuple(measured.GetMin()), tuple(measured.GetMax()))))
        return stock

    def _site_truck_pads(self, truck, transforms):
        """Measure the container seats in the moving trailer frame."""
        locks = truck.GetChild('DeckLocks')
        if locks and truck.GetAttribute('vehicle:shortSlotOffsetM').Get():
            from truck_deck_layout import ROWS, RAISED
            # Keep the existing 170 mm landing tolerance band around each
            # crossbar, including both inner rows and the shared outer rows.
            deck = transforms.GetLocalToWorldTransform(locks)
            rows = [((Gf.Matrix4d().SetTranslate(Gf.Vec3d(0., y, -.048)) * deck).GetInverse(),
                     Gf.Vec3d(1.24, .085, .048), 1.) for y in ROWS]
            return {20: rows, 40: [rows[i] for i in RAISED['ISO40']]}
        group = truck.GetChild('ContainerSeat')
        pads = {}
        for prim in group.GetChildren() if group else ():
            cube = UsdGeom.Cube(prim)
            if not cube:
                continue
            prefix = prim.GetName().split('_', 1)[0]
            if prefix not in ('ISO20','ISO40'):
                continue
            matrix = transforms.GetLocalToWorldTransform(prim)
            half = Gf.Vec3d(cube.GetSizeAttr().Get()/2)
            height_scale = matrix.TransformDir(Gf.Vec3d.ZAxis()).GetLength()
            pads.setdefault(int(prefix[3:]), []).append((matrix.GetInverse(), half, height_scale))
        return pads

    def _truck_supports(self, path, deck, point, size_ft):
        pads = self.truck_pads.get(path, {}).get(size_ft)
        if pads:
            for inverse,half,height_scale in pads:
                local = inverse.Transform(point)
                if (abs(local[0]) <= half[0] and abs(local[1]) <= half[1]
                        and -.002 <= (local[2]-half[2])*height_scale <= .045):
                    return True
            return False
        local=deck['pose'].GetInverse().Transform(point);sx,sy,sz=deck['size']
        return abs(local[0])<=sx/2+.015 and abs(local[1])<=sy/2+.015 and -.002<=local[2]-sz/2<=.045

    def refresh(self,force=False,now=None):
        now=time.monotonic() if now is None else now
        centre=sum(self.contact_points(),Gf.Vec3d(0))/4
        ship=self.stage.GetPrimAtPath(self.ship_path);ship_world=world(ship) if ship else None
        cache=UsdGeom.BBoxCache(Usd.TimeCode.Default(),['default','render']);xforms=UsdGeom.XformCache()
        moved = self.scan_center is not None and math.hypot(*(centre-self.scan_center)[:2]) > .75
        if force or self.dirty or moved or now-self.last_refresh>.3 or ship_world!=self.ship_world:
            self.ship_records={}
            for prim,size in self._near_ship_slots(centre,xforms):
                matrix=xforms.GetLocalToWorldTransform(prim)
                point=matrix.ExtractTranslation()
                margin = 10 if self.site else 7
                if abs(point[0]-centre[0])>margin or abs(point[1]-centre[1])>margin:continue
                if UsdGeom.Imageable(prim).ComputeVisibility()=='invisible':continue
                path=str(prim.GetPath())
                if self.site:
                    bound=self._bound(prim,cache)
                else:
                    local=self.local_bounds.get(path)
                    if local is None:
                        local=cache.ComputeUntransformedBound(prim).ComputeAlignedRange();self.local_bounds[path]=local
                    bound=Gf.BBox3d(local,matrix).ComputeAlignedRange()
                if not bound.IsEmpty():self.ship_records[path]=dict(path=path,bounds=(tuple(bound.GetMin()),tuple(bound.GetMax())),size_ft=size)
            if force or self.dirty or ship_world!=self.ship_world:
                self.static_shapes=[];self.landing_shapes=[]
                if self.site and ship:
                    self._site_surfaces(ship,cache)
                quay=self.stage.GetPrimAtPath(QUAY_DECKS)
                if quay:
                    for prim in quay.GetChildren():
                        if not prim.IsA(UsdGeom.Boundable):continue
                        b=cache.ComputeWorldBound(prim).ComputeAlignedRange()
                        if not b.IsEmpty():self.static_shapes.append(('quay:ground',(tuple(b.GetMin()),tuple(b.GetMax()))))
                bridge=self.stage.GetPrimAtPath(self.ship_path+'/Bridge')
                if bridge:
                    for prim in bridge.GetChildren():
                        if not prim.IsA(UsdGeom.Cube) or not prim.GetName().startswith(('Deckhouse','Accommodation','Overhang')):continue
                        b=self._bound(prim,cache)
                        if not b.IsEmpty():self.static_shapes.append(('ship:bridge',(tuple(b.GetMin()),tuple(b.GetMax()))))
            if self.site:
                if self.site_stock is None or ship_world != self.ship_world:
                    self.site_stock = self._site_stock_bounds(ship, cache) if ship else []
                local = self.inverse_frame.Transform(centre)
                self.stock_shapes = [
                    (path, bounds) for path, bounds in self.site_stock
                    if all(bounds[0][i] - 10. <= local[i] <= bounds[1][i] + 10. for i in (0, 1))
                ]
            self.last_refresh=now
            self.scan_center=centre
            self.ship_world=ship_world;self.dirty=False
        self.records=dict(self.ship_records)
        # The RTG handoff registry also contains boxes currently on the truck.
        for path in body_paths(self.stage):
            self.records.pop(path,None)
            prim=self.stage.GetPrimAtPath(path)
            if not prim or path==self.held:continue
            if UsdGeom.Imageable(prim).ComputeVisibility()=='invisible':
                model=self.stage.GetPrimAtPath(path+'_ImportedModel')
                if not model or UsdGeom.Imageable(model).ComputeVisibility()=='invisible':continue
            b=self._bound(prim,cache)
            if not b.IsEmpty():
                size=attr(prim,'ship:sizeFt') or attr(prim,'live:containerSizeFt')
                if size in (20,40):self.records[path]=dict(path=path,bounds=(tuple(b.GetMin()),tuple(b.GetMax())),size_ft=size)
        self.decks={};self.truck_shapes=[];self.truck_pads={}
        for path in (TRUCK,PARK):
            truck=self.stage.GetPrimAtPath(path)
            if not truck or UsdGeom.Imageable(truck).ComputeVisibility()=='invisible':continue
            if path not in self.truck_geometry:
                self.truck_geometry[path]=truck_contact_bounds(truck,include_body=True)
            deck,parts=self.truck_geometry[path]
            matrix=xforms.GetLocalToWorldTransform(truck)
            if self.site:
                self.truck_pads[path] = self._site_truck_pads(truck, xforms)
            cached=self.truck_contacts.get(path)
            if not cached or cached[0]!=matrix:
                shapes=[]
                for kind,local in parts:
                    bound=Gf.BBox3d(local.GetRange(),local.GetMatrix()*matrix*self.inverse_frame).ComputeAlignedRange()
                    if not bound.IsEmpty():shapes.append((path+':'+kind,(tuple(bound.GetMin()),tuple(bound.GetMax()))))
                cached=self.truck_contacts[path]=(matrix,shapes)
            self.truck_shapes.extend(cached[1])
            if not deck.IsEmpty():
                mid=deck.GetMidpoint();mid[2]=deck.GetMax()[2]
                centre=matrix.Transform(mid)-Gf.Vec3d(0,0,.075)
                size=tuple(matrix.TransformDir(Gf.Vec3d(*(deck.GetSize()[i] if j==i else 0 for j in range(3)))).GetLength() for i in range(2))+(.15,)
                self.decks[path]={'pose':rigid_pose(matrix,centre),'size':size}

    def lock(self,locked):
        if locked==self.locked:return
        self.update();self.refresh(True)
        points=[self.inverse_frame.Transform(point) for point in self.contact_points()]
        centre=sum(points,Gf.Vec3d(0))/4
        if locked:
            candidates=[]
            visible_boxes = [(r['path'], r['bounds']) for r in self.records.values()] + self.stock_shapes
            for record in self.records.values():
                lo,hi=record['bounds']
                if record['size_ft']!=self.controller.spreader_size_ft:continue
                if not all(lo[0]-.01<=p[0]<=hi[0]+.01 and lo[1]-.01<=p[1]<=hi[1]+.01 and abs(p[2]-hi[2])<=.025 for p in points):continue
                error=math.hypot(centre[0]-(lo[0]+hi[0])/2,centre[1]-(lo[1]+hi[1])/2)
                if error>.10:continue
                if self.site:
                    apertures = [Gf.Vec3d((lo[0]+hi[0])/2 + x*LOCK_WIDTH/2,
                                          (lo[1]+hi[1])/2 + y*LOCK_PITCH[record['size_ft']]/2,hi[2])
                                 for x in (-1,1) for y in (-1,1)]
                    if any(min((point-h).GetLength() for h in apertures) > .035 for point in points):continue
                if any(path != record['path'] and low[2] >= hi[2] - .002 and
                       all(min(high[i], hi[i]) - max(low[i], lo[i]) > .02 for i in (0, 1))
                       for path, (low, high) in visible_boxes):
                    continue
                candidates.append((error,record))
            if not candidates:raise ValueError('闭锁失败：请将匹配尺型的吊具四角对准同一只无遮挡箱子的箱顶')
            record=min(candidates,key=lambda x:x[0])[1];path=record['path']
            from rtg_live_control import HOIST_PATH
            if attr(self.stage.GetPrimAtPath(HOIST_PATH),'smartport:rtgDriverHeldCargo','')==path:
                raise ValueError('该箱子仍由RTG闭锁，请先落稳并开锁交接')
            owner=attr(self.stage.GetPrimAtPath(path),TRUCK_OWNER)
            self.check_truck(owner)
            self.capture(path)
            if visualize_lock := getattr(self.controller, 'set_spreader_lock', None):
                visualize_lock(True)
            with Usd.EditContext(self.stage,self.stage.GetSessionLayer()):
                registry = self.stage.GetPrimAtPath(LIVE_ROOT) or self.stage.DefinePrim(LIVE_ROOT,'Xform')
                rel=registry.CreateRelationship(BODIES)
                if Sdf.Path(path) not in rel.GetTargets():rel.AddTarget(path)
                for prim in members(self.stage,path):prim.CreateAttribute(MANUAL,Sdf.ValueTypeNames.Bool).Set(True)
                self.hoist.CreateAttribute(HELD,Sdf.ValueTypeNames.String).Set(path)
            bind_truck(self.stage,path,None);self.held=path
        else:
            prim=self.stage.GetPrimAtPath(self.held)
            cache=UsdGeom.BBoxCache(Usd.TimeCode.Default(),['default','render'])
            points = self._bottom_contacts(prim, cache)
            size = attr(prim,'ship:sizeFt') or attr(prim,'live:containerSizeFt')
            supports=[]
            below = [(r['path'],r['bounds']) for r in self.records.values() if r['path']!=self.held]
            below += self.stock_shapes + self.landing_shapes
            for point in points:
                hit=None
                for path,deck in self.decks.items():
                    if self._truck_supports(path, deck, point, size):
                        hit=path;break
                point = self.inverse_frame.Transform(point)
                for path,bounds in below if hit is None else ():
                    low,high=bounds
                    if low[0]-.015<=point[0]<=high[0]+.015 and low[1]-.015<=point[1]<=high[1]+.015 and -.002<=point[2]-high[2]<=.045:hit=path;break
                if hit is None:raise ValueError('开锁失败：箱子四个底部承重点须落在集卡、箱子或作业平台上')
                supports.append(hit)
            owners={path if path in self.decks else
                    attr(self.stage.GetPrimAtPath(path),TRUCK_OWNER) if path.startswith('/') and ':' not in path else None
                    for path in supports}
            owner=next(iter(owners)) if len(owners)==1 and None not in owners and '' not in owners else None
            self.check_truck(owner)
            if visualize_lock := getattr(self.controller, 'set_spreader_lock', None):
                visualize_lock(False)
            bind_truck(self.stage,self.held,owner)
            with Usd.EditContext(self.stage,self.stage.GetSessionLayer()):self.hoist.GetAttribute(HELD).Set('')
            self.held=None;self.relative={};self.last_matrix=None

    def _bottom_contacts(self, prim, cache):
        if self.site:
            bounds = self._bound(prim, cache)
            if bounds.IsEmpty():
                raise ValueError('闭锁箱子缺少有效几何')
            size = attr(prim,'ship:sizeFt') or attr(prim,'live:containerSizeFt')
            centre = bounds.GetMidpoint()
            return [self.frame.Transform(Gf.Vec3d(centre[0]+x*LOCK_WIDTH/2,
                                                   centre[1]+y*LOCK_PITCH[size]/2,
                                                   bounds.GetMin()[2]))
                    for x in (-1,1) for y in (-1,1)]
        if prim.IsA(UsdGeom.Cube):
            value=UsdGeom.Cube(prim).GetSizeAttr().Get()
            if value is None:raise ValueError('闭锁箱子缺少有效几何')
            bounds=Gf.Range3d(Gf.Vec3d(-value/2),Gf.Vec3d(value/2))
        else:
            bounds=cache.ComputeUntransformedBound(prim).ComputeAlignedRange()
        if bounds.IsEmpty():raise ValueError('闭锁箱子缺少有效几何')
        matrix=world(prim);lo,hi=bounds.GetMin(),bounds.GetMax()
        sx=matrix.TransformDir(Gf.Vec3d(1,0,0)).GetLength();sy=matrix.TransformDir(Gf.Vec3d(0,1,0)).GetLength()
        if sx<1e-9 or sy<1e-9:raise ValueError('闭锁箱子比例无效')
        return [matrix.Transform(Gf.Vec3d(x,y,lo[2])) for x in (lo[0]+.158/sx,hi[0]-.158/sx)
                for y in (lo[1]+.17/sy,hi[1]-.17/sy)]

    def _spreader_envelopes(self, points):
        spreader = getattr(self.controller, 'spreader', None)
        if not self.site or spreader is None:
            lo, hi = box_bounds(points)
            return {'body': (lo, (hi[0], hi[1], hi[2] + .12))}
        centre = sum(points, Gf.Vec3d(0)) / 4
        key = (self.controller.spreader_size_ft, spreader.travel, self.controller.guide_angle)
        if self.spreader_profile is None or self.spreader_profile[0] != key:
            # Separate the rigid frame above the seating plane from the
            # corner guides and lock heads that protrude below it.
            main = Gf.Range3d()
            lower = {}
            transforms = UsdGeom.XformCache()
            for prim in Usd.PrimRange(self.hoist, Usd.TraverseInstanceProxies()):
                if (not prim.IsA(UsdGeom.Boundable) or
                        UsdGeom.Imageable(prim).ComputeVisibility() == UsdGeom.Tokens.invisible):
                    continue
                if cube := UsdGeom.Cube(prim):
                    half = Gf.Vec3d(cube.GetSizeAttr().Get() / 2)
                    extent = (-half, half)
                else:
                    extent = UsdGeom.Boundable(prim).GetExtentAttr().Get()
                if not extent:
                    continue
                matrix = transforms.GetLocalToWorldTransform(prim) * self.inverse_frame
                part = Gf.BBox3d(Gf.Range3d(*map(Gf.Vec3d, extent)), matrix).ComputeAlignedRange()
                lo, hi = part.GetMin() - centre, part.GetMax() - centre
                if hi[2] > 0:
                    main.UnionWith(Gf.Range3d(Gf.Vec3d(lo[0], lo[1], max(0., lo[2])), hi))
                if lo[2] < -.001:
                    lower[str(prim.GetPath())] = (tuple(lo), (hi[0], hi[1], min(0., hi[2])))
            if main.IsEmpty():
                raise ValueError('CAD 吊具缺少有效碰撞几何')
            self.spreader_profile = (key, {'body': (tuple(main.GetMin()), tuple(main.GetMax())), **lower})
        return {
            name: tuple(tuple(p[i] + centre[i] for i in range(3)) for p in bounds)
            for name, bounds in self.spreader_profile[1].items()
        }

    def _engagement_target(self, points, delta):
        """Allow the pins and lower guides to seat at a matching pickup only."""
        if not self.site or self.held:
            return None
        size = self.controller.spreader_size_ft
        height = sum(point[2] for point in points) / len(points)
        matches = []
        for record in self.records.values():
            if record['size_ft'] != size:
                continue
            lo, hi = record['bounds']
            if hi[2] > height + .035:
                continue
            x, y = (lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2
            apertures = [(x + sx * LOCK_WIDTH / 2, y + sy * LOCK_PITCH[size] / 2)
                         for sx in (-1, 1) for sy in (-1, 1)]
            if all(any(math.hypot(p[0] - a, p[1] - b) <= .035 for a, b in apertures)
                   for point in points for p in (point, point + delta)):
                matches.append((abs(height - hi[2]), record['path']))
        return min(matches)[1] if matches else None

    def change_size(self,size):
        if self.locked:raise ValueError('请先落箱开锁，再切换20/40尺型')
        old=self.controller.spreader_size_ft
        if old==size:return
        self.refresh(True)
        before = self._spreader_envelopes([self.inverse_frame.Transform(p) for p in self.contact_points()])
        self.controller.set_spreader_size(size)
        try:
            if not self.site:
                self._fit_compact_spreader(size)
            after = self._spreader_envelopes([self.inverse_frame.Transform(p) for p in self.contact_points()])
            sweeps = [(before.get(name, bounds), bounds) for name, bounds in after.items()]
            obstacles=[record['bounds'] for record in self.records.values()]+[
                bounds for _,bounds in self.truck_shapes+self.static_shapes+self.stock_shapes]
            if any(sweep_box(start, end, bounds) is not None
                   for start, end in sweeps for bounds in obstacles):
                raise ValueError('吊具伸缩路径有障碍，请先升高或移开')
            for deck in self.decks.values():
                inverse=self.frame*deck['pose'].GetInverse();size=deck['size']
                def local(bounds):
                    return box_bounds([inverse.Transform(Gf.Vec3d(x,y,z)) for x in (bounds[0][0],bounds[1][0]) for y in (bounds[0][1],bounds[1][1]) for z in (bounds[0][2],bounds[1][2])])
                surface=(tuple(-size[i]/2 for i in range(3)),tuple(size[i]/2 for i in range(3)))
                if any(sweep_box(local(start), local(end), surface) is not None for start, end in sweeps):
                    raise ValueError('吊具伸缩路径有集卡，请先升高或移开')
        except BaseException:
            self.controller.set_spreader_size(old)
            if not self.site:
                self._fit_compact_spreader(old)
            raise

    def check_truck(self,path):
        if path==TRUCK:
            from truck_driver_runtime import active_driver
            driver=active_driver(self.stage)
            if driver and abs(driver.engine.speed)>.03:raise ValueError('请先让集卡停稳，再进行开锁或闭锁交接')

    def limit_move(self,delta,now):
        if delta.GetLength()<1e-10:return 1.,None
        self.refresh(now=now);points=[self.inverse_frame.Transform(p) for p in self.contact_points()]
        delta=self.inverse_frame.TransformDir(delta)
        shapes = [('吊具', bounds, name != 'body') for name, bounds in self._spreader_envelopes(points).items()]
        engagement = self._engagement_target(points, delta) if len(shapes) > 1 else None
        if self.held:
            prim=self.stage.GetPrimAtPath(self.held)
            bound=self._bound(prim,UsdGeom.BBoxCache(Usd.TimeCode.Default(),['default','render']))
            if bound.IsEmpty():raise ValueError('闭锁箱子几何不可用，岸桥已停止')
            shapes.append(('箱子',(tuple(bound.GetMin()),tuple(bound.GetMax())), False))
        obstacles=[(r['path'],r['bounds']) for r in self.records.values() if r['path']!=self.held]
        obstacles += self.truck_shapes + self.static_shapes + self.stock_shapes
        limit=1.;notice=None
        for label,start,lower in shapes:
            end=tuple(tuple(start[j][i]+delta[i] for i in range(3)) for j in (0,1))
            x0, y0, z0 = map(min, start[0], end[0])
            x1, y1, z1 = map(max, start[1], end[1])
            for path,bound in obstacles:
                lo, hi = bound
                if z1 < lo[2] or z0 > hi[2] or x1 < lo[0] or x0 > hi[0] or y1 < lo[1] or y0 > hi[1]:
                    continue
                if lower and path == engagement:
                    continue
                hit=sweep_box(start,end,bound)
                if hit is not None and hit<=limit:
                    limit=max(0.,hit);suffix={'cab':'集卡车头','body':'集卡车身','ground':'码头地面','bridge':'船舶建筑','deck':'船舶甲板'}.get(path.rsplit(':',1)[-1],'集装箱')
                    notice=label+'接触'+suffix+'，移动已停止'
            for path,deck in self.decks.items():
                inverse=self.frame*deck['pose'].GetInverse();size=deck['size']
                local=box_bounds([inverse.Transform(Gf.Vec3d(x,y,z)) for x in (start[0][0],start[1][0]) for y in (start[0][1],start[1][1]) for z in (start[0][2],start[1][2])])
                shift=inverse.TransformDir(delta)
                local_end=tuple(tuple(local[j][i]+shift[i] for i in range(3)) for j in (0,1))
                surface=(tuple(-size[i]/2 for i in range(3)),tuple(size[i]/2 for i in range(3)))
                hit=sweep_box(local,local_end,surface)
                if hit is not None and hit<=limit:limit=max(0.,hit);notice=label+'接触集卡承载面，移动已停止'
        return limit,notice

    def update(self):
        if not self.held:return
        matrix=world(self.hoist)
        if matrix==self.last_matrix:return
        placements=[]
        for path,relative in self.relative.items():
            prim=self.stage.GetPrimAtPath(path)
            if not prim:raise ValueError('闭锁箱子或外观已不存在，岸桥已停止')
            placements.append((prim,relative*matrix))
        write_world_transforms(self.stage,placements)
        self.last_matrix=matrix
