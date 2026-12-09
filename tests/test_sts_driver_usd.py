"""STS operator cameras and controls on the composed port stage."""
import builtins,math,sys,time,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from pxr import Gf,Sdf,Usd,UsdGeom
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'omniverse/scripts'))
sys.path.insert(0,str(ROOT/'omniverse/extensions/smartport.agent_panel'))
from role_viewport import private_stage
from sts_driver_runtime import STSDriver,active_sts_driver,CAMERA,TROLLEY,HOIST

class View:
    def __init__(self,stage):self.stage=private_stage(stage);self.closed=False;self.camera_path=''
    def tick(self):pass
    def ready(self):return not self.closed
    def stats(self):return {}
    def close(self):self.closed=True

class STSDriverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.base=Usd.Stage.Open(str(ROOT/'omniverse/scenes/smart_port.usda'))
    def setUp(self):
        self.stage=Usd.Stage.Open(self.base.GetRootLayer(),Sdf.Layer.CreateAnonymous())
        # These cases pin the legacy driver geometry and compact cargo layout.
        # The surveyed cases below drive the visible replacement CAD crane.
        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
            UsdGeom.Imageable.Get(self.stage, "/World/ImportedCranes/STS_01").MakeInvisible()
            UsdGeom.Imageable.Get(self.stage, "/World/STSControls/STS_01").MakeVisible()
        self.now=[0.];self.session={'expires':time.time()+1000};self.view=View(self.stage)
        self.driver=STSDriver(self.stage,'owner',self.session,lambda:self.now[0],self.view)
    def tearDown(self):
        self.driver.close()
        pool=getattr(builtins,'_smart_port_sts_controller_pool',None)
        if pool and pool['stage']==self.stage:
            for controller in pool['controllers'].values():controller.close()
            builtins._smart_port_sts_controller_pool=None
    def step(self,**payload):
        self.now[0]+=.1;self.driver.command('owner',payload);self.driver.tick(.1)
    def camera_matrix(self):return UsdGeom.XformCache().GetLocalToWorldTransform(self.view.stage.GetPrimAtPath(CAMERA))
    def ship_box(self,gap=.20,size_ft=20):
        from large_vessel_layout import SHIP
        d=self.driver;d.controller.set_spreader_size(size_ft)
        centre=d.contact();size=Gf.Vec3d(1.369287,2.597,.949853) if size_ft==20 else Gf.Vec3d(1.306287,5.15,.904353)
        path=SHIP+'/StructureSlots/DriverTestBay/L009999'
        with Usd.EditContext(self.stage,self.stage.GetSessionLayer()):
            slot=UsdGeom.Xform.Define(self.stage,path);slot.SetResetXformStack(True)
            slot.AddTranslateOp().Set(centre-Gf.Vec3d(0,0,size[2]/2+gap))
            slot.GetPrim().CreateAttribute('ship:sizeFt',Sdf.ValueTypeNames.Int).Set(size_ft)
            cube=UsdGeom.Cube.Define(self.stage,path+'/Geometry');cube.CreateSizeAttr(1);cube.AddScaleOp().Set(size)
        return slot,size,centre[2]-gap
    def test_private_under_spreader_camera_and_fov(self):
        self.step(view='under')
        for _ in range(5):self.step()
        m=self.camera_matrix();eye=m.ExtractTranslation()
        self.assertFalse(self.stage.GetPrimAtPath(CAMERA))
        self.assertLess((m.TransformDir(Gf.Vec3d(0,0,-1))-Gf.Vec3d(0,0,-1)).GetLength(),1e-7)
        trolley=UsdGeom.XformCache().GetLocalToWorldTransform(self.stage.GetPrimAtPath(TROLLEY))
        across=trolley.TransformDir(Gf.Vec3d(1,0,0)).GetNormalized()
        self.assertLess((m.TransformDir(Gf.Vec3d(0,1,0))-across).GetLength(),1e-7)
        right=m.TransformDir(Gf.Vec3d(1,0,0))
        up=m.TransformDir(Gf.Vec3d(0,1,0))
        root=UsdGeom.XformCache().GetLocalToWorldTransform(self.stage.GetPrimAtPath(self.driver.controller.path))
        gantry=UsdGeom.XformCache().GetLocalToWorldTransform(self.stage.GetPrimAtPath(self.driver.controller.path+'/Gantry'))
        self.assertLess(Gf.Dot(root.TransformDir(Gf.Vec3d(-1,0,0)),up),0)
        self.assertGreater(Gf.Dot(gantry.TransformDir(Gf.Vec3d(0,-1,0)),right),0)
        contact=self.driver.contact()
        self.step(hoist=1)
        self.assertLess((self.camera_matrix().ExtractTranslation()-eye-(self.driver.contact()-contact)).GetLength(),1e-6)
        self.step(trolley=1);self.assertGreater((self.camera_matrix().ExtractTranslation()-eye).GetLength(),.01)
        for view in ('under','side','end','oblique'):
            for fov in (90,70,40,10):
                self.step(view=view,fov=fov)
                focal=self.driver.camera.GetFocalLengthAttr().Get()
                self.assertAlmostEqual(math.degrees(2*math.atan(36/(2*focal))),fov,places=4)
        self.step(view='oblique')
        for _ in range(5):self.step()
        camera=self.camera_matrix()
        direction=camera.TransformDir(Gf.Vec3d(0,0,-1))
        self.assertAlmostEqual(direction[2],-math.sqrt(.5),places=6)
        expected=(self.driver.contact()-camera.ExtractTranslation()).GetNormalized()
        self.assertLess((direction-expected).GetLength(),1e-7)
        eye=camera.ExtractTranslation();contact=self.driver.contact()
        self.step(hoist=1,trolley=1)
        self.assertLess((self.camera_matrix().ExtractTranslation()-eye-(self.driver.contact()-contact)).GetLength(),1e-6)

    def test_view_switch_moves_between_under_mount_and_fixed_orbit(self):
        d=self.driver
        self.step(view='under',fov=30)
        for _ in range(5):self.step()
        under_radius=(self.camera_matrix().ExtractTranslation()-d.contact()).GetLength()
        orbit_radius=d._camera_radius
        focal=d.camera.GetFocalLengthAttr().Get()
        for view in ('side','end','oblique','under','side'):
            before=self.camera_matrix()
            d.command('owner',{'view':view})
            self.assertTrue(Gf.IsClose(before,self.camera_matrix(),1e-8))
            for _ in range(5):
                self.step(view=view)
                matrix=self.camera_matrix()
                self.assertEqual(d.camera.GetFocalLengthAttr().Get(),focal)
                direction=matrix.TransformDir(Gf.Vec3d(0,0,-1))
                self.assertLess((direction-(d.contact()-matrix.ExtractTranslation()).GetNormalized()).GetLength(),1e-7)
            expected = under_radius if view == 'under' else orbit_radius
            self.assertAlmostEqual((matrix.ExtractTranslation()-d.contact()).GetLength(), expected, places=6)
    def test_axes_limits_deadman_owner_and_size(self):
        d=self.driver;before=dict(d.controller.state)
        self.step(gantry=1,trolley=1,hoist=1)
        for axis in ('gantry','trolley','hoist'):self.assertGreater(d.controller.state[axis],before[axis])
        self.step(size_ft=20);self.assertEqual(d.controller.spreader_size_ft,20)
        d.command('owner',{'seq':100,'brake':True});d.command('owner',{'seq':99,'hoist':1});self.assertEqual(d.axes['hoist'],0)
        d.command('owner',{'seq':101,'hoist':1});self.now[0]+=.5;position=d.controller.state['hoist'];d.tick(.1)
        self.assertEqual(d.controller.state['hoist'],position)
        for data in ({'hoist':float('nan')},{'fov':9},{'fov':91},{'size_ft':30},{'lock':True}):
            with self.assertRaises(ValueError):d.command('owner',data)
        with self.assertRaises(ValueError):d.command('other',{})
        with self.assertRaises(ValueError):STSDriver(self.stage,'other',self.session,view=self.view)
        self.session['driver_released']=True;d.tick(.1)
        self.assertIsNone(active_sts_driver());self.assertTrue(self.view.closed)
    def test_manual_sts_ownership_does_not_stop_other_drivers(self):
        from smartport.agent_panel.scene_runtime import SceneRuntime
        runtime=SceneRuntime(ROOT);runtime.bind(self.stage)
        with self.assertRaises(ValueError):runtime._guard_manual('sts','STS_01',allow_truck_driver=True)
        runtime._guard_manual('rtg',allow_truck_driver=True,allow_rtg_driver=True)
        runtime.close()

    def test_ship_box_contact_pick_and_unsupported_unlock(self):
        from rtg_driver_cargo import world
        d=self.driver;slot,size,roof=self.ship_box();path=str(slot.GetPath())
        for _ in range(4):self.step(hoist=-1)
        self.assertGreaterEqual(d.contact()[2],roof-1e-5)
        self.assertIn('接触集装箱',d.state()['notice'])
        self.step(lock=True);self.assertEqual(d.cargo.held,path)
        before=world(slot.GetPrim());self.step(hoist=1)
        self.assertGreater(world(slot.GetPrim()).ExtractTranslation()[2],before.ExtractTranslation()[2])
        with self.assertRaisesRegex(ValueError,'承重点'):d.command('owner',{'lock':False})
        with self.assertRaisesRegex(ValueError,'落箱开锁'):d.command('owner',{'size_ft':40})
        self.assertTrue(d.cargo.locked)

    def test_lock_rejects_wrong_size_misalignment_and_covered_box(self):
        from large_vessel_layout import SHIP
        d=self.driver;slot,size,_=self.ship_box(0);prim=slot.GetPrim()
        with Usd.EditContext(self.stage,self.stage.GetSessionLayer()):
            prim.GetAttribute('ship:sizeFt').Set(40)
        with self.assertRaisesRegex(ValueError,'尺型'):d.command('owner',{'lock':True})
        with Usd.EditContext(self.stage,self.stage.GetSessionLayer()):
            prim.GetAttribute('ship:sizeFt').Set(20)
            origin=prim.GetAttribute('xformOp:translate').Get()
            prim.GetAttribute('xformOp:translate').Set(origin+Gf.Vec3d(.12,0,0))
        with self.assertRaises(ValueError):d.command('owner',{'lock':True})
        with Usd.EditContext(self.stage,self.stage.GetSessionLayer()):
            prim.GetAttribute('xformOp:translate').Set(origin)
            cover=UsdGeom.Xform.Define(self.stage,SHIP+'/StructureSlots/DriverTestBay/L009998');cover.SetResetXformStack(True)
            cover.AddTranslateOp().Set(origin+Gf.Vec3d(0,0,size[2]))
            cover.GetPrim().CreateAttribute('ship:sizeFt',Sdf.ValueTypeNames.Int).Set(20)
            cube=UsdGeom.Cube.Define(self.stage,str(cover.GetPath())+'/Geometry');cube.CreateSizeAttr(1);cube.AddScaleOp().Set(size)
        with self.assertRaises(ValueError):d.command('owner',{'lock':True})
        self.assertFalse(d.cargo.locked)

    def test_ship_geometry_cache_is_invalidated_when_box_changes(self):
        slot,size,_=self.ship_box(0);cargo=self.driver.cargo;path=str(slot.GetPath())
        cargo.refresh(True);old=cargo.records[path]['bounds'];self.assertIn(path,cargo.local_bounds)
        with Usd.EditContext(self.stage,self.stage.GetSessionLayer()):
            self.stage.GetPrimAtPath(path+'/Geometry').GetAttribute('xformOp:scale').Set(Gf.Vec3d(size[0]*1.5,size[1],size[2]))
        self.assertTrue(cargo.dirty)
        cargo.refresh(now=cargo.last_refresh)
        new=cargo.records[path]['bounds']
        self.assertGreater(new[1][0]-new[0][0],old[1][0]-old[0][0]+.5)

    def test_40ft_box_cannot_unlock_on_partial_truck_support(self):
        from rtg_driver_cargo import TRUCK,world
        d=self.driver;slot,size,_=self.ship_box(0,40);self.step(lock=True)
        centre=world(slot.GetPrim()).ExtractTranslation()
        deck={'pose':Gf.Matrix4d(1).SetTranslate(centre+Gf.Vec3d(0,.30,-size[2]/2-.075)),
              'size':(1.03,5.185,.15)}
        def only_partial(*args,**kwargs):d.cargo.decks={TRUCK:deck};d.cargo.records={}
        with patch.object(d.cargo,'refresh',only_partial):
            with self.assertRaisesRegex(ValueError,'承重点'):d.command('owner',{'lock':False})
        self.assertTrue(d.cargo.locked)

    def test_tilted_box_cannot_unlock_when_only_two_corners_are_supported(self):
        from rtg_driver_cargo import TRUCK,world,write_world
        d=self.driver;slot,size,_=self.ship_box(0);self.step(lock=True);prim=slot.GetPrim()
        original=world(prim);centre=original.ExtractTranslation()
        turn=Gf.Matrix4d(1).SetTranslate(-centre)*Gf.Matrix4d(1).SetRotate(Gf.Rotation(Gf.Vec3d(0,1,0),5))*Gf.Matrix4d(1).SetTranslate(centre)
        write_world(self.stage,prim,original*turn);d.cargo.capture(str(prim.GetPath()))
        bounds=UsdGeom.BBoxCache(Usd.TimeCode.Default(),['default','render']).ComputeWorldBound(prim).ComputeAlignedRange()
        deck={'pose':Gf.Matrix4d(1).SetTranslate(Gf.Vec3d(centre[0],centre[1],bounds.GetMin()[2]-.075)),
              'size':(2.,5.185,.15)}
        def only_deck(*args,**kwargs):d.cargo.decks={TRUCK:deck};d.cargo.records={}
        with patch.object(d.cargo,'refresh',only_deck):
            with self.assertRaisesRegex(ValueError,'承重点'):d.command('owner',{'lock':False})
        self.assertTrue(d.cargo.locked)

    def test_carried_box_stops_at_neighbour_and_can_move_away(self):
        from large_vessel_layout import SHIP
        from rtg_driver_cargo import world
        d=self.driver;slot,size,_=self.ship_box(0);self.step(lock=True)
        gantry=UsdGeom.XformCache().GetLocalToWorldTransform(self.stage.GetPrimAtPath(d.controller.path+'/Gantry'))
        direction=gantry.TransformDir(Gf.Vec3d(0,-1,0)).GetNormalized()
        centre=world(slot.GetPrim()).ExtractTranslation();path=SHIP+'/StructureSlots/DriverTestBay/L009998'
        with Usd.EditContext(self.stage,self.stage.GetSessionLayer()):
            obstacle=UsdGeom.Xform.Define(self.stage,path);obstacle.SetResetXformStack(True)
            obstacle.AddTranslateOp().Set(centre+direction*(size[0]+.05))
            obstacle.GetPrim().CreateAttribute('ship:sizeFt',Sdf.ValueTypeNames.Int).Set(20)
            cube=UsdGeom.Cube.Define(self.stage,path+'/Geometry');cube.CreateSizeAttr(1);cube.AddScaleOp().Set(size)
        for _ in range(3):self.step(trolley=1)
        self.assertIn('箱子接触集装箱',d.state()['notice'])
        before=d.controller.state['trolley'];self.step(trolley=-1)
        self.assertLess(d.controller.state['trolley'],before)

    def test_suspended_box_survives_sts_logout_and_blocks_automatic_takeover(self):
        from rtg_driver_cargo import world
        from smartport.agent_panel.scene_runtime import SceneRuntime
        slot,_,_=self.ship_box(0);self.step(lock=True);self.step(hoist=1)
        before=world(slot.GetPrim());self.driver.close()
        runtime=SceneRuntime(ROOT);runtime.bind(self.stage)
        with self.assertRaisesRegex(ValueError,'闭锁'):runtime._guard_manual('sts','STS_01',allow_truck_driver=True)
        self.view=View(self.stage);self.driver=STSDriver(self.stage,'owner',self.session,lambda:self.now[0],self.view)
        self.assertTrue(self.driver.cargo.locked);self.step(hoist=1)
        self.assertGreater(world(slot.GetPrim()).ExtractTranslation()[2],before.ExtractTranslation()[2])
        runtime.close()

    def test_carried_box_stops_at_quay_ground(self):
        d=self.driver;slot,size,_=self.ship_box(0);self.step(lock=True)
        gantry=UsdGeom.XformCache().GetLocalToWorldTransform(self.stage.GetPrimAtPath(d.controller.path+'/Gantry'))
        direction=gantry.TransformDir(Gf.Vec3d(0,-1,0))
        d.controller.state['trolley']+=(-238-d.contact()[0])/direction[0]
        scale=gantry.TransformDir(Gf.Vec3d(0,0,1))[2]
        d.controller.state['hoist']+=(.18+size[2]+.10-d.contact()[2])/scale
        d.controller.targets=dict(d.controller.state);d.controller._apply();d.cargo.update()
        for _ in range(3):self.step(hoist=-1)
        b=UsdGeom.BBoxCache(Usd.TimeCode.Default(),['default','render']).ComputeWorldBound(slot.GetPrim()).ComputeAlignedRange()
        self.assertIn('码头地面',d.state()['notice']);self.assertGreaterEqual(b.GetMin()[2],.18-1e-5)

    def test_real_ship_structure_box_can_be_aligned_and_locked(self):
        from large_vessel_layout import SHIP
        from ship_transfer_plan import solve
        from rtg_driver_cargo import world
        d=self.driver;d.controller.set_spreader_size(20)
        group=self.stage.GetPrimAtPath(SHIP+'/StructureSlots/Bay05_D')
        candidates=[];cache=UsdGeom.BBoxCache(Usd.TimeCode.Default(),['default','render'])
        for prim in group.GetChildren():
            if prim.GetAttribute('ship:sizeFt').Get()!=20:continue
            b=cache.ComputeWorldBound(prim).ComputeAlignedRange();target=Gf.Vec3d(b.GetMidpoint()[0],b.GetMidpoint()[1],b.GetMax()[2])
            try:pose=solve(self.stage,d.controller,target)
            except ValueError:continue
            candidates.append((prim.GetAttribute('ship:tier').Get(),prim,pose))
        self.assertTrue(candidates,'STS_01 must be able to reach a real ship structure slot')
        for _,prim,pose in sorted(candidates,key=lambda x:x[0],reverse=True):
            d.controller.state.update(pose);d.controller.targets=dict(d.controller.state);d.controller._apply()
            try:self.step(lock=True);break
            except ValueError:continue
        self.assertEqual(d.cargo.held,str(prim.GetPath()))
        before=world(prim);self.step(hoist=1)
        self.assertGreater(world(prim).ExtractTranslation()[2],before.ExtractTranslation()[2])

    def test_sts_can_lift_rtg_truck_cargo_with_hidden_cube_proxy(self):
        from rtg_driver_cargo import BODIES,TRUCK,TRUCK_OWNER,MANUAL,world
        d=self.driver;d.controller.set_spreader_size(20);point=d.contact()
        size=Gf.Vec3d(1.306287,2.475,.904353);centre=point-Gf.Vec3d(0,0,size[2]/2)
        path='/World/LiveContainers/STSReceiverTest'
        with Usd.EditContext(self.stage,self.stage.GetSessionLayer()):
            cube=UsdGeom.Cube.Define(self.stage,path);cube.CreateSizeAttr(1);cube.AddTranslateOp().Set(centre);cube.AddScaleOp().Set(size)
            prim=cube.GetPrim();prim.CreateAttribute('live:row',Sdf.ValueTypeNames.Int).Set(1)
            prim.CreateAttribute('live:containerSizeFt',Sdf.ValueTypeNames.Int).Set(20)
            prim.CreateAttribute(TRUCK_OWNER,Sdf.ValueTypeNames.String).Set(TRUCK)
            prim.CreateAttribute(MANUAL,Sdf.ValueTypeNames.Bool).Set(True)
            UsdGeom.Imageable(prim).CreateVisibilityAttr().Set('invisible')
            model=UsdGeom.Xform.Define(self.stage,path+'_ImportedModel');model.AddTransformOp().Set(world(prim))
            UsdGeom.Cube.Define(self.stage,str(model.GetPath())+'/Mesh').CreateSizeAttr(1)
            self.stage.GetPrimAtPath('/World/LiveContainers').CreateRelationship(BODIES).AddTarget(path)
        d.cargo.refresh(True);self.assertIn(path,d.cargo.records)
        self.step(lock=True);before=world(prim);self.step(hoist=1)
        self.assertGreater(world(prim).ExtractTranslation()[2],before.ExtractTranslation()[2])

    def test_load_stops_on_cab_and_deck_then_transfers_to_truck(self):self.check_truck_handoff(20)

    def test_40ft_box_can_land_and_transfer_to_truck(self):self.check_truck_handoff(40)

    def check_truck_handoff(self,size_ft):
        from rtg_driver_cargo import world,TRUCK,TRUCK_OWNER,attr
        from truck_driver_runtime import TruckDriver
        d=self.driver;slot,size,_=self.ship_box(0,size_ft);self.step(lock=True)
        gantry=UsdGeom.XformCache().GetLocalToWorldTransform(self.stage.GetPrimAtPath(d.controller.path+'/Gantry'))
        direction=gantry.TransformDir(Gf.Vec3d(0,-1,0))
        d.controller.state['trolley']+=(-238-d.contact()[0])/direction[0]
        d.controller.targets=dict(d.controller.state);d.controller._apply();d.cargo.update()
        truck_view=View(self.stage);truck_view.camera_path='/Admin'
        truck=TruckDriver(self.stage,truck_view,'truck',{'expires':time.time()+1000},lambda:self.now[0],cab_stage=truck_view.stage)
        truck.private_view=truck_view;truck.engine.heading=math.pi/2
        try:
            with Usd.EditContext(self.stage,truck.layer):truck.apply()
            cab=next(p for p in Usd.PrimRange(truck.truck,Usd.TraverseInstanceProxies())
                     if p.IsA(UsdGeom.Boundable) and 'white_cab_body' in p.GetName())
            def bounds(prim):return UsdGeom.BBoxCache(Usd.TimeCode.Default(),['default','render']).ComputeWorldBound(prim).ComputeAlignedRange()
            centre=world(slot.GetPrim()).ExtractTranslation();cab_centre=bounds(cab).GetMidpoint()
            truck.engine.x+=centre[0]-cab_centre[0];truck.engine.y+=centre[1]-cab_centre[1]
            with Usd.EditContext(self.stage,truck.layer):truck.apply()
            def move_above(z):
                c=d.controller;gantry=UsdGeom.XformCache().GetLocalToWorldTransform(self.stage.GetPrimAtPath(c.path+'/Gantry'))
                scale=gantry.TransformDir(Gf.Vec3d(0,0,1))[2]
                c.state['hoist']+=(z-d.contact()[2])/scale;c.targets=dict(c.state);c._apply();d.cargo.update()
            move_above(bounds(cab).GetMax()[2]+size[2]+.10)
            for _ in range(3):self.step(hoist=-1)
            self.assertIn('车头',d.state()['notice'])
            self.assertGreaterEqual(bounds(slot.GetPrim()).GetMin()[2],bounds(cab).GetMax()[2]-1e-5)
            self.assertTrue(any(str(slot.GetPath()) in path for _,path in truck.world.near(truck.engine.x,truck.engine.y)),
                            'a suspended box near the cab must remain a truck obstacle')
            move_above(bounds(cab).GetMax()[2]+size[2]+2)
            d.cargo.refresh(True);deck=d.cargo.decks[TRUCK];deck_centre=deck['pose'].ExtractTranslation();point=d.contact()
            truck.engine.x+=point[0]-deck_centre[0];truck.engine.y+=point[1]-deck_centre[1]
            with Usd.EditContext(self.stage,truck.layer):truck.apply()
            d.cargo.refresh(True);deck=d.cargo.decks[TRUCK]
            move_above(deck['pose'].ExtractTranslation()[2]+deck['size'][2]/2+size[2]+.10)
            for _ in range(3):self.step(hoist=-1)
            self.assertIn('集卡承载面',d.state()['notice'])
            truck.engine.speed=.3
            with self.assertRaisesRegex(ValueError,'停稳'):d.command('owner',{'lock':False})
            self.assertEqual(truck.engine.speed,.3);truck.engine.stop()
            self.step(lock=False);self.assertEqual(attr(slot.GetPrim(),TRUCK_OWNER),TRUCK)
            from rtg_driver_cargo import DriverCargo
            from rtg_live_control import RTGController
            rtg_cargo=DriverCargo(self.stage,RTGController(self.stage));rtg_cargo.refresh_contacts()
            self.assertIn(str(slot.GetPath()),rtg_cargo.geometry.records)
            self.assertEqual(rtg_cargo.geometry.records[str(slot.GetPath())]['size_ft'],size_ft)
            relative=world(slot.GetPrim())*world(truck.truck).GetInverse()
            d.close();truck.engine.y-=1
            with Usd.EditContext(self.stage,truck.layer):truck.apply()
            self.assertTrue(Gf.IsClose(world(slot.GetPrim()),relative*world(truck.truck),1e-6))
            self.assertFalse(any(str(slot.GetPath()) in path for _,path in truck.world.near(truck.engine.x,truck.engine.y)))
            if size_ft==20:
                from rtg_driver_runtime import RTGDriver
                rtg=RTGDriver(self.stage,'rtg',{'expires':time.time()+1000},lambda:self.now[0],View(self.stage))
                try:
                    rtg.controller.set_spreader_size(size_ft,smooth=False)
                    rtg.controller.set_positions_safe(gantry_m=10,trolley_m=6,hoist_m=8)
                    rtg.cargo.refresh_contacts();deck=rtg.cargo.geometry.decks[TRUCK]
                    foot=sum(rtg.cargo.geometry._foot_points(),Gf.Vec3d(0))/4
                    deck_centre=deck['pose'].ExtractTranslation()
                    truck.engine.x+=foot[0]-deck_centre[0];truck.engine.y+=foot[1]-deck_centre[1]
                    with Usd.EditContext(self.stage,truck.layer):truck.apply()
                    box=bounds(slot.GetPrim());target=Gf.Vec3d(box.GetMidpoint()[0],box.GetMidpoint()[1],box.GetMax()[2])
                    methods=(rtg.controller.set_gantry_safe,rtg.controller.set_trolley_safe,rtg.controller.set_hoist_safe)
                    for axis,component in ((0,1),(1,0),(2,2)):
                        pos=rtg.controller.get_positions()[axis];point=sum(rtg.cargo.geometry._foot_points(),Gf.Vec3d(0))/4
                        methods[axis](pos+.1);probe=sum(rtg.cargo.geometry._foot_points(),Gf.Vec3d(0))/4
                        methods[axis](pos+(target[component]-point[component])*.1/(probe[component]-point[component]))
                    pos=rtg.controller.get_positions()[1];point=sum(rtg.cargo.geometry._foot_points(),Gf.Vec3d(0))/4
                    rtg.controller.set_trolley_safe(pos+.1);probe=sum(rtg.cargo.geometry._foot_points(),Gf.Vec3d(0))/4
                    rtg.controller.set_trolley_safe(pos+.01*.1/(probe[0]-point[0]))
                    rtg.command('rtg',{'lock':True});self.assertEqual(rtg.cargo.held,str(slot.GetPath()))
                    self.now[0]+=.1;rtg.command('rtg',{'hoist':1});rtg.tick(.1)
                    for _ in range(2):
                        self.now[0]+=.1;rtg.command('rtg',{'hoist':-1});rtg.tick(.1)
                    self.assertIn('集卡承载面',rtg.state()['notice'])
                    rtg.command('rtg',{'lock':False});self.assertFalse(rtg.cargo.locked)
                finally:rtg.close()
                # Return the loaded truck to the quay and pick the same
                # session-owned ship box back up with STS.
                truck.engine.x=-238;truck.engine.y=23
                with Usd.EditContext(self.stage,truck.layer):truck.apply()
                view=View(self.stage);self.driver=STSDriver(self.stage,'owner',self.session,lambda:self.now[0],view)
                from ship_transfer_plan import solve
                box=bounds(slot.GetPrim());point=Gf.Vec3d(box.GetMidpoint()[0],box.GetMidpoint()[1],box.GetMax()[2])
                pose=solve(self.stage,self.driver.controller,point)
                self.driver.controller.state.update(pose);self.driver.controller.targets=dict(self.driver.controller.state);self.driver.controller._apply()
                truck.engine.speed=.3
                with self.assertRaisesRegex(ValueError,'停稳'):self.driver.command('owner',{'lock':True})
                self.assertEqual(truck.engine.speed,.3);truck.engine.stop()
                self.driver.command('owner',{'lock':True})
                self.assertEqual(self.driver.cargo.held,str(slot.GetPath()))
        finally:truck.close()
    def test_all_three_operators_move_and_sts_release_is_scoped(self):
        from rtg_driver_runtime import RTGDriver,active_rtg_driver
        from truck_driver_runtime import TruckDriver,active_driver
        rtg=RTGDriver(self.stage,'rtg',{'expires':time.time()+1000},lambda:self.now[0],View(self.stage))
        truck_view=View(self.stage);truck_view.camera_path='/Admin'
        truck=TruckDriver(self.stage,truck_view,'truck',{'expires':time.time()+1000},lambda:self.now[0],cab_stage=truck_view.stage)
        truck.private_view=truck_view
        try:
            g=self.driver.controller.state['gantry'];r=rtg.controller.get_positions()[0];x=truck.engine.x
            for _ in range(5):
                self.now[0]+=.1
                self.driver.command('owner',{'gantry':1});rtg.command('rtg',{'gantry':1});truck.command('truck',{'throttle':1})
                self.driver.tick(.1);rtg.tick(.1);truck.tick(.1)
            self.assertGreater(self.driver.controller.state['gantry'],g)
            self.assertGreater(rtg.controller.get_positions()[0],r)
            self.assertLess(truck.engine.x,x)
            self.assertFalse(truck.world_dirty)
            self.driver.close();self.assertIs(active_rtg_driver(),rtg);self.assertIs(active_driver(),truck)
            from sts_driver_runtime import execute_sts_driver
            from smartport.agent_panel.scene_runtime import SceneRuntime
            runtime=SceneRuntime(ROOT);runtime.bind(self.stage);panel=SimpleNamespace(_runtime=runtime)
            with patch('role_viewport.DriverViewport',lambda stage,*args:View(stage)):
                execute_sts_driver(panel,self.stage,'acquire','owner',self.session,{})
            self.driver=active_sts_driver();self.assertIsNotNone(self.driver)
            self.assertIs(active_rtg_driver(),rtg);self.assertIs(active_driver(),truck)
            self.driver.close();runtime.close()
            x=truck.engine.x;self.now[0]+=.1;truck.command('truck',{'throttle':1});truck.tick(.1)
            self.assertLess(truck.engine.x,x)
        finally:rtg.close();truck.close()

class WaigaoqiaoSTSDriverTests(unittest.TestCase):
    def test_trolley_view_follows_frame_and_fits_both_spreader_sizes(self):
        stage = Usd.Stage.Open(str(ROOT / 'outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda'))
        driver = STSDriver(stage, 'sts', {'expires': time.time() + 60}, view=View(stage))
        self.addCleanup(driver.controller.close)
        self.addCleanup(driver.close)
        self.assertEqual(driver.view, 'trolley')
        camera = driver.camera.GetCamera(Usd.TimeCode.Default())
        eye = camera.transform.ExtractTranslation()
        self.assertTrue(Gf.IsClose(camera.transform.TransformDir(-Gf.Vec3d.ZAxis()), -Gf.Vec3d.ZAxis(), 1e-7))
        self.assertAlmostEqual(camera.GetFieldOfView(Gf.Camera.FOVVertical), 90., places=4)
        trolley = stage.GetPrimAtPath(driver.trolley_path)
        box = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render'])
        self.assertGreater(box.ComputeWorldBound(trolley).ComputeAlignedRange().GetMin()[2], eye[2])
        controller = driver.controller
        for size in (20, 40):
            with self.subTest(size=size):
                controller.set_spreader_size(size)
                controller.command(hoist=controller.limits['hoist'][1])
                controller.tick(60.)
                driver.apply_camera()
                camera = driver.camera.GetCamera(Usd.TimeCode.Default())
                self.assertTrue(Gf.IsClose(camera.transform.ExtractTranslation(), eye, 1e-7))
                box.Clear()
                for part in Usd.PrimRange(driver.cargo.hoist, Usd.TraverseInstanceProxies()):
                    if not part.IsA(UsdGeom.Boundable) or UsdGeom.Imageable(part).ComputeVisibility() == 'invisible':
                        continue
                    extent = box.ComputeWorldBound(part)
                    if not extent.GetRange().IsEmpty():
                        for corner in range(8):
                            point = extent.GetMatrix().Transform(extent.GetRange().GetCorner(corner))
                            self.assertTrue(camera.frustum.Intersects(point), str(part.GetPath()))
        controller.command(trolley=4., gantry=-2.)
        controller.tick(60.)
        driver.apply_camera()
        moved = driver.camera_op.Get().ExtractTranslation()
        self.assertGreater((moved - eye).GetLength(), 4.)
        self.assertAlmostEqual(moved[2], eye[2], places=6)

    def test_cad_spreader_stops_on_neighbouring_visible_ship_boxes(self):
        from waigaoqiao_sts_operations import VESSEL

        stage = Usd.Stage.Open(str(ROOT / "outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda"))
        driver = STSDriver(stage, "sts", {"expires": time.time() + 60}, view=View(stage))
        self.addCleanup(driver.controller.close)
        self.addCleanup(driver.close)
        cargo = driver.cargo
        controller = driver.controller
        cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
        boxes = [stage.GetPrimAtPath(f"{VESSEL}/Model/Bay18/{name}") for name in ("R00_T86", "R02_T86")]
        bounds = [cargo._bound(box, cache) for box in boxes]
        target = (bounds[0].GetMidpoint() + bounds[1].GetMidpoint()) / 2
        roof = max(box.GetMax()[2] for box in bounds)
        target[2] = roof + .60
        controller.set_spreader_size(40)
        controller.command(**controller.cargo_pose(cargo.frame.Transform(target)))
        controller.tick(100.)
        for _ in range(15):
            driver.command("sts", {"hoist": -1})
            driver.tick(.1)

        self.assertIn("吊具接触集装箱", driver.state()["notice"])
        points = [cargo.inverse_frame.Transform(p) for p in driver.contact_points()]
        spreader_bounds = cargo._spreader_envelopes(points)
        for box in bounds:
            lo, hi = box.GetMin(), box.GetMax()
            for low, high in spreader_bounds.values():
                if all(min(hi[i], high[i]) > max(lo[i], low[i]) for i in (0, 1)):
                    self.assertGreaterEqual(low[2], hi[2] - 1e-5)
        stopped = controller.state["hoist"]
        self.assertLess(stopped, cargo.frame.Transform(target)[2])
        driver.command("sts", {"hoist": 1})
        driver.tick(.1)
        self.assertGreater(controller.state["hoist"], stopped)

    def test_cad_under_camera_sits_below_the_frame_and_looks_down(self):
        from smartport.agent_panel.imported_sts import travel_directions

        stage = Usd.Stage.Open(str(ROOT / "outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda"))
        now = [0.]
        driver = STSDriver(stage, "sts", {"expires": time.time() + 60}, lambda: now[0], view=View(stage))
        self.addCleanup(driver.controller.close)
        self.addCleanup(driver.close)
        self.assertEqual(driver.state()["fov"], 90.)
        driver.command("sts", {"view": "under", "fov": 90.})
        now[0] += .5
        driver.apply_camera()
        camera = driver.camera_op.Get()
        across = travel_directions(UsdGeom.XformCache().GetLocalToWorldTransform(driver.cad))[1]
        across = Gf.Vec3d(across[0], across[1], 0.).GetNormalized()
        previous_up = Gf.Vec3d(across[1], -across[0], 0.)
        self.assertTrue(Gf.IsClose(camera.TransformDir(Gf.Vec3d.XAxis()), previous_up, 1e-7))
        self.assertTrue(Gf.IsClose(camera.TransformDir(Gf.Vec3d.YAxis()), across, 1e-7))
        self.assertTrue(Gf.IsClose(camera.TransformDir(-Gf.Vec3d.ZAxis()), -Gf.Vec3d.ZAxis(), 1e-7))
        self.assertTrue(Gf.IsClose((camera.ExtractTranslation() - driver.contact()).GetNormalized(),
                                   Gf.Vec3d.ZAxis(), 1e-7))
        self.assertAlmostEqual(math.degrees(2 * math.atan(36 / (2 * driver.camera.GetFocalLengthAttr().Get()))),
                               90., places=4)
        for size in (20, 40):
            with self.subTest(size=size):
                driver.controller.set_spreader_size(size)
                driver.apply_camera()
                eye = driver.camera_op.Get().ExtractTranslation()
                roof = driver.contact()
                self.assertTrue(Gf.IsClose(eye, roof + Gf.Vec3d(0, 0, .24), 1e-7))
                self.assertGreater(eye[2] - roof[2], driver.camera.GetClippingRangeAttr().Get()[0])
                cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
                solids = []
                for part in Usd.PrimRange(driver.cargo.hoist, Usd.TraverseInstanceProxies()):
                    if not part.IsA(UsdGeom.Boundable) or UsdGeom.Imageable(part).ComputeVisibility() == "invisible":
                        continue
                    extent = cache.ComputeWorldBound(part).ComputeAlignedRange()
                    if all(extent.GetMin()[i] <= eye[i] <= extent.GetMax()[i] for i in (0, 1)):
                        solids.append(extent.GetMin()[2])
                self.assertTrue(solids)
                self.assertGreater(min(solids), eye[2])

    def test_cad_driver_can_reenter_after_release_and_only_admin_stop_requires_recovery(self):
        from smartport.agent_panel import sim_workbench
        from smartport.agent_panel.scene_runtime import SceneRuntime
        from sts_driver_runtime import execute_sts_driver

        stage = Usd.Stage.Open(str(ROOT / "outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda"))
        runtime = SceneRuntime(ROOT)
        runtime.bind(stage)
        self.addCleanup(runtime.close)
        panel = SimpleNamespace(_runtime=runtime)
        session = {"expires": time.time() + 1000.}

        def drive(action, **payload):
            return execute_sts_driver(panel, stage, action, "sts", session, payload)

        with patch("role_viewport.DriverViewport", lambda stage, *args: View(stage)):
            self.assertEqual(drive("acquire")["status"], "driving")
            controller = active_sts_driver(stage).controller
            drive("release")
            self.assertFalse(controller.stopped)
            self.assertEqual(drive("acquire")["status"], "driving")
            driver = active_sts_driver(stage)
            self.addCleanup(driver.close)
            drive("input", trolley=1.)
            runtime.stop_equipment({"equipment": "sts", "crane_id": "STS_01"})
            held = dict(controller.state)
            driver.tick(.1)
            self.assertEqual(controller.state, held)
            with self.assertRaisesRegex(ValueError, "恢复驾驶"):
                drive("input", trolley=1.)
            drive("release")
            with self.assertRaisesRegex(ValueError, "恢复驾驶"):
                drive("acquire")
            recovered = sim_workbench.command(runtime, {"equipment": "sts01", "action": "resume_sts"})
            self.assertFalse(recovered["stopped"])
            self.assertEqual(controller.targets, held)
            self.assertEqual(drive("acquire")["status"], "driving")
            self.addCleanup(active_sts_driver(stage).close)

    def test_sts01_transfers_40ft_box_to_surveyed_quay_truck(self):
        from rtg_driver_cargo import TRUCK, TRUCK_OWNER, attr, world
        from truck_driver_runtime import TruckDriver
        from waigaoqiao_iecs_vehicles import quay_deck
        from waigaoqiao_sts_operations import CARGO_ROOT

        kit = ROOT / "outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda"
        stage = Usd.Stage.Open(str(kit))
        session = {"expires":time.time()+1000}
        driver = STSDriver(stage, "sts", session, view=View(stage))
        self.addCleanup(driver.controller.close)
        self.addCleanup(driver.close)
        view = View(stage)
        truck = TruckDriver(stage,view,"truck",session,cab_stage=view.stage,collision_enabled=False)
        self.addCleanup(truck.close)
        frame = driver.cargo.frame
        axis = frame.TransformDir(Gf.Vec3d.YAxis())
        truck.engine.heading = math.atan2(axis[1],axis[0])
        with Usd.EditContext(stage,truck.layer):
            truck.apply()
        driver.cargo.refresh(True)
        stop = quay_deck(stage)
        centre = driver.cargo.decks[TRUCK]["pose"].ExtractTranslation()
        truck.engine.x += stop[0]-centre[0]
        truck.engine.y += stop[1]-centre[1]
        with Usd.EditContext(stage,truck.layer):
            truck.apply()
        driver.cargo.refresh(True)

        controller = driver.controller
        controller.set_spreader_size(40)
        cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(),["default","render"])
        box = stage.GetPrimAtPath(CARGO_ROOT+"/ISO_40ft")
        bounds = driver.cargo._bound(box,cache)
        pick = bounds.GetMidpoint()
        pick[2] = bounds.GetMax()[2]
        def place_spreader(point):
            controller.command(**controller.cargo_pose(point))
            controller.tick(100.)
            driver.cargo.update()

        place_spreader(frame.Transform(pick))
        driver.command("sts",{"lock":True})
        controller.tick(1.)
        deck = driver.cargo.decks[TRUCK]
        stop[2] = deck["pose"].ExtractTranslation()[2]+deck["size"][2]/2+bounds.GetSize()[2]
        place_spreader(stop+Gf.Vec3d(0,0,.15))
        for _ in range(4):
            driver.command("sts",{"hoist":-1})
            driver.tick(.1)
        self.assertAlmostEqual(driver.contact()[2],stop[2],places=6)
        truck.engine.speed = .3
        with self.assertRaisesRegex(ValueError,"停稳"):
            driver.command("sts",{"lock":False})
        truck.engine.stop()
        driver.command("sts",{"lock":False})
        self.assertEqual(attr(box,TRUCK_OWNER),TRUCK)
        before = world(box).ExtractTranslation()
        truck.engine.x += .25
        with Usd.EditContext(stage,truck.layer):
            truck.apply()
        self.assertTrue(Gf.IsClose(world(box).ExtractTranslation()-before,Gf.Vec3d(.25,0,0),1e-7))

    def test_sts08_axes_follow_surveyed_quay(self):
        from smartport.agent_panel.imported_sts import Controller
        from waigaoqiao_sts_operations import VESSEL

        kit = ROOT / "outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda"
        stage = Usd.Stage.Open(str(kit))
        frame = UsdGeom.XformCache().GetLocalToWorldTransform(stage.GetPrimAtPath(VESSEL))
        crane = Controller(stage, "STS_08")
        self.addCleanup(crane.close)
        start = crane.cargo_contact()
        target = start + frame.TransformDir(Gf.Vec3d(-.9,.6,-.5))
        axes = crane.cargo_pose(target)
        crane.command(**axes)
        for _ in range(10):
            crane.tick(.1)
        self.assertTrue(Gf.IsClose(crane.cargo_contact(), target, 1e-7))

    def test_berth_one_locks_and_lands_both_iso_sizes(self):
        from rtg_driver_cargo import world
        from waigaoqiao_sts_operations import CARGO_ROOT

        kit = ROOT / "outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda"
        stage = Usd.Stage.Open(str(kit))
        self.assertFalse(stage.GetCompositionErrors())
        view = View(stage)
        driver = STSDriver(stage, "owner", {"expires": time.time()+1000}, view=view)
        self.addCleanup(driver.controller.close)
        self.addCleanup(driver.close)
        cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default","render"])
        controller = driver.controller
        for size in (40,20):
            with self.subTest(size=size):
                box = stage.GetPrimAtPath(f"{CARGO_ROOT}/ISO_{size}ft")
                controller.set_spreader_size(size)
                bounds = driver.cargo._bound(box,cache)
                target = bounds.GetMidpoint()
                target[2] = bounds.GetMax()[2]
                start = world(box)
                approach = driver.cargo.frame.Transform(target + Gf.Vec3d(0, 0, .24))
                controller.command(**controller.cargo_pose(approach))
                controller.tick(100.)
                for _ in range(6):
                    driver.command("owner", {"hoist": -1})
                    driver.tick(.1)
                self.assertAlmostEqual(driver.cargo.inverse_frame.Transform(driver.contact())[2], target[2], places=5)
                driver.command("owner", {"lock":True})
                controller.tick(1.)
                self.assertEqual(driver.cargo.held,str(box.GetPath()))
                driver.command("owner", {"hoist":1})
                driver.tick(.1)
                self.assertGreater(world(box).ExtractTranslation()[2],start.ExtractTranslation()[2])
                with self.assertRaisesRegex(ValueError,"开锁失败"):
                    driver.command("owner", {"lock":False})
                driver.command("owner", {"hoist":-1})
                driver.tick(.1)
                driver.command("owner", {"lock":False})
                controller.tick(1.)
                self.assertTrue(Gf.IsClose(world(box),start,1e-7))


if __name__=='__main__':unittest.main()
