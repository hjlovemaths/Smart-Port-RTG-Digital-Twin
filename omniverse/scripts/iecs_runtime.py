"""IECS native Kit console, HTTP command interface and session-only scene adapter.

Execute in Kit Script Editor: exec(open(PATH, encoding='utf-8').read())
Simulation stock is separate from yard_inventory.live.json; handling is a visual
lift/transfer, not PLC feedback or original crane joint actuation.
"""
import builtins
import json
import math
import queue
import sys
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import importlib.util

PROJECT = Path(__file__).resolve().parents[2]
for _name in ('iecs_collision','iecs_inventory'):
    if _name not in sys.modules:
        _s=importlib.util.spec_from_file_location(_name,PROJECT/'services'/(_name+'.py'))
        _m=importlib.util.module_from_spec(_s);sys.modules[_name]=_m
        try:_s.loader.exec_module(_m)
        except Exception:
            sys.modules.pop(_name,None)
            raise
if str(PROJECT/'services') not in sys.path:sys.path.insert(0,str(PROJECT/'services'))
# Kit may keep an older launcher and directory cache while the stage is open.
# Resolve sibling helpers by absolute path even when that launcher missed them.
for _name in ('iecs_scene_checks','iecs_quay_clearance'):
    if _name not in sys.modules:
        _spec=importlib.util.spec_from_file_location(_name,Path(__file__).with_name(_name+'.py'))
        _module=importlib.util.module_from_spec(_spec)
        sys.modules[_spec.name]=_module
        try:_spec.loader.exec_module(_module)
        except Exception:
            sys.modules.pop(_spec.name,None)
            raise
from iecs_core import IECS, FLOWS, PortDispatch
from iecs_geometry import TRAILER_DECK_Z,QUAY_PICKUP_LANE_X,YARD_PAD_Z,CONTAINER_40_SIZE,truck_load_point
from iecs_geometry import FRONT_20FT_LOAD_FORWARD,YARD_TRUCK_RAIL_Z,front_20ft_load_forward
import build_parked_yard_trucks as truck_markings

# A new demo can start while Kit still holds the previous demo's mesh helpers.
truck_markings=importlib.reload(truck_markings)

FLOW_LABELS = {'unload':'Ship to Yard', 'load':'Yard to Ship',
               'gate_in':'Gate In / Drop Box', 'gate_out':'Gate Out / Pick Box',
               'transfer':'Yard Transfer'}
STEP_LABELS = ['Drive to Pickup','Pickup / Handover','Loaded Transport',
               'Drop / Handover','Return / Exit','Completed']
MAX_PORT_SIM_FRAME_DT = 1 / 20


def require_rtg06_available(stage):
    module = sys.modules.get('rtg06_driver_runtime')
    if module and module.active_rtg06_driver(stage):
        raise ValueError('ITK06 正在驾驶 RTG06，请退出驾驶后再派发涉及 6 号堆场的作业。')


def ship_demo_slots(stage, *, use_cad=True):
    """Choose a reachable top 6.6 structural box, with legacy scene support."""
    from pxr import Gf, UsdGeom
    from iecs_port import crane_prim, is_cad_crane
    from iecs_ship_pickup import BOX, SHIP, quay_clear_height
    from ship_transfer_plan import box, crane_state, solve
    from ship_structure_data import read_structure
    if not stage.GetPrimAtPath(SHIP+'/StructureSlots'):
        return ([BOX] if stage.GetPrimAtPath(BOX) else []),40
    prim = crane_prim(stage, 'STS_01') if use_cad else stage.GetPrimAtPath('/World/STSControls/STS_01')
    if not prim:return [],20
    cad = is_cad_crane(prim)
    if cad:
        from smartport.agent_panel import imported_sts
        reach = lambda point: imported_sts.pose(stage, prim, point)
    else:
        crane = crane_state(stage, prim)
        reach = lambda point: solve(stage, crane, point)
    tops={}
    for slot in read_structure()['slots']:
        if slot['zone']=='D':
            key=slot['bay'],slot['row']
            if key not in tops or slot['tier']>tops[key]['tier']:tops[key]=slot
    candidates=[]
    for slot in tops.values():
        path=SHIP+f"/StructureSlots/Bay{slot['bay']:02d}_D/L{slot['location']}"
        model=stage.GetPrimAtPath(path)
        if not model or UsdGeom.Imageable(model).ComputeVisibility()=='invisible':continue
        bounds=box(stage,path);center=bounds.GetMidpoint()
        if abs(center[1]-prim.GetAttribute('sts:homeY').Get())>45.:continue
        top=Gf.Vec3d(center[0],center[1],bounds.GetMax()[2])
        deck=Gf.Vec3d(QUAY_PICKUP_LANE_X,center[1],YARD_TRUCK_RAIL_Z+bounds.GetSize()[2])
        clear=quay_clear_height(top[2],deck[2],bounds.GetSize()[2],cad=cad)
        try:
            for point in (top,deck,Gf.Vec3d(top[0],top[1],clear),Gf.Vec3d(deck[0],deck[1],clear)):
                reach(point)
        except ValueError:continue
        candidates.append((abs(center[1]-prim.GetAttribute('sts:homeY').Get()),-center[0],path))
    return [item[2] for item in sorted(candidates)],20


class Runtime:
    def __init__(self,stage,port=48730,with_ui=True,subscribe=True,db_path=None,
                 external_config=None,external_guard=None,edge=False,edge_config=None):
        from pxr import Gf,Sdf,Usd,UsdGeom
        from waigaoqiao_iecs_runtime import survey_layout
        if survey_layout(stage):
            raise ValueError('外高桥使用 1C46 交接仿真，请通过 IECS 启动入口加载。')
        self.Gf,self.Usd,self.UsdGeom=Gf,Usd,UsdGeom
        self.stage=stage;self.closed=False;self.commands=queue.Queue();self.last_error=''
        self.external=None
        self.order_evidence=None
        from iecs_scene_checks import inspect_scene
        self.scene_report=inspect_scene(stage)
        self.pickups={};self.ship_bindings={}
        self.yard_drops={}
        from iecs_ship_pickup import bounds
        self.ship_slots,self.size_ft=ship_demo_slots(stage,use_cad=not (external_config or edge))
        self.ship_box=next(iter(self.ship_slots),None)
        self.ship_home=list(bounds(stage,self.ship_box).GetMidpoint()) if self.ship_box else None
        self.visual_rtg=None;self.shared_sts=None;self.held_sea=None
        self.port_rtgs={};self.port_sts={};self.port_active=False
        from iecs_port import FULL_CRANES, PORT_YARD_OFFSETS, VESSELS, crane_prim, rtg_path
        self.full_port_available=bool(stage.GetPrimAtPath(VESSELS['berth_04'])
            and all(stage.GetPrimAtPath(rtg_path(yard)) for yard in PORT_YARD_OFFSETS)
            and all(crane_prim(stage, name) for name in FULL_CRANES))
        self.port_held_ships=set()
        self.port_available=bool(stage.GetPrimAtPath('/World/PortDemoYards/Yard_08') and
                                 stage.GetPrimAtPath('/World/PortAndRTG/RTG_08') and
                                 stage.GetPrimAtPath('/World/PortAndRTG/SMART_PORT_LARGE_CONTAINER_SHIP/DispatchCargo'))
        self.snapshot_lock=threading.Lock();self.cached={};self.models={};self.last_ui=0
        self.last_publish=0
        self.vehicle_visuals={}
        self.cargo_visuals={}
        self.handling_visuals={}
        self.pose_ops={}
        self._transform_updates=None
        self.last_marker_refresh=0
        self.layer=Sdf.Layer.CreateAnonymous('iecs_demo.usda')
        self.rtg_layer=Sdf.Layer.CreateAnonymous('iecs_rtg_motion.usda')
        parking_centres = {}
        transforms = UsdGeom.XformCache()
        for number in range(1, 21):
            identity = f'ITT-{number:03d}'
            path = self.vehicle_path(identity)
            truck = stage.GetPrimAtPath(path)
            if not truck:
                raise ValueError('请先加载 parked_yard_trucks.usda：' + path)
            xform = UsdGeom.Xformable(truck)
            if xform and xform.GetOrderedXformOps():
                x, y, _ = transforms.GetLocalToWorldTransform(truck).ExtractTranslation()
                parking_centres[identity] = (x, y)
        (PROJECT/'outputs/iecs').mkdir(parents=True,exist_ok=True)
        database='external.sqlite3' if external_config or edge else 'iecs.sqlite3'
        from yard_extension_layout import EXTENSION_ROOT
        expansion=stage.GetPrimAtPath(EXTENSION_ROOT)
        shift=expansion.GetAttribute('yard:parkingShiftX').Get() if expansion else 0.
        self.engine=IECS(db_path or PROJECT/'outputs/iecs'/database,parking_shift=shift or 0.,
                         parking_centres=parking_centres)
        self.waterfront_poses={}
        self.engine.transfer_adapter=self.real_ship_transfer
        from iecs_collision import swept_conflict
        from iecs_quay_clearance import quay_route_obstacle
        self.engine.motion_guard=lambda v,end,heading:swept_conflict(v,end,heading,self.engine.vehicles.values())
        self.engine.quay_clearance=lambda path,cargo:quay_route_obstacle(self.stage,path,cargo)
        self.stage.GetSessionLayer().subLayerPaths.insert(0,self.layer.identifier)
        self.server=None;self.subscription=None;self.window=None
        try:
            if not external_config and not edge:
                self.register_waterfront_trucks()
            if edge:
                from iecs_edge_device import load_edge_config
                from iecs_edge_dispatch import EdgeDispatch
                self.external=EdgeDispatch(self, edge_config or load_edge_config(), external_guard)
            elif external_config:
                from iecs_external import ExternalDispatch
                self.external=ExternalDispatch(self,external_config,external_guard)
            if self.external:
                self.engine.step_gate=self.external.step_gate
            if port is not None:self.start_http(port)
            if with_ui:self.make_ui()
            if subscribe:
                import omni.kit.app
                from iecs_order_evidence import OrderEvidenceRecorder
                self.order_evidence=OrderEvidenceRecorder(PROJECT)
                # Update the truck USD transforms before the Agent camera follows them.
                self.subscription=omni.kit.app.get_app().get_update_event_stream().create_subscription_to_pop(
                    self.on_update,order=-10,name='IECS scheduler')
                import omni.timeline
                omni.timeline.get_timeline_interface().pause()
            self.apply_scene();self.publish()
        except Exception:
            self.close();raise

    def publish(self):
        snapshot=self.engine.snapshot()
        snapshot.update(error=self.last_error,mixed_pending=self.mixed_pending,
                        scene_checks=self.scene_report,size_ft=self.size_ft,
                        ship_demo_available=self.ship_box is not None,
                        port_available=self.port_available and not self.external,
                        full_port_available=self.full_port_available and not self.external and len(self.engine.vehicles)>=26)
        if snapshot['port_available']:
            from iecs_port import FULL_CRANES, VESSELS, crane_prim
            cranes_by_vessel={path:[] for path in VESSELS.values()}
            for crane in FULL_CRANES:
                if prim:=crane_prim(self.stage,crane):
                    path=prim.GetAttribute('sts:servingVessel').Get()
                    if path in cranes_by_vessel:cranes_by_vessel[path].append(crane)
            snapshot['port_vessels']=[
                {'id':key,'name':f'{index} 号泊位货船','path':path,'cranes':cranes_by_vessel[path]}
                for index,(key,path) in enumerate(VESSELS.items(),1) if self.stage.GetPrimAtPath(path)
            ]
        if self.port_active:
            from iecs_port import FULL_CRANES, PORT_YARD_OFFSETS, rtg_id
            snapshot['port_equipment']={
                name:self.engine.equipment.get(name)
                for name in (*FULL_CRANES, *(rtg_id(number) for number in PORT_YARD_OFFSETS))
            }
        if self.external:
            snapshot.update(mode='external',external=self.external.snapshot())
        with self.snapshot_lock:
            self.cached=snapshot
        self.last_publish=time.monotonic()

    def clear_scene_layer(self):
        self.layer.Clear()
        self.vehicle_visuals.clear()
        self.cargo_visuals.clear()
        self.handling_visuals.clear()
        self.pose_ops.clear()

    @property
    def mixed_pending(self):
        return [o['flow'] for o in self.engine.orders.values() if o.get('mixed') and o['status']=='queued']

    def reserve_ship_slot(self,order,loading=False,path=None):
        from large_vessel_layout import SHIP
        used={o.get('ship_slot') for o in self.engine.orders.values()}
        if path is not None:
            if path not in self.ship_slots or path in used:
                raise ValueError('指定船箱位不可用')
        else:
            path=next((p for p in self.ship_slots if p not in used),None)
        if path is None and loading and self.size_ft==40:
            used_for_loading=any(o['flow']=='load' and o.get('ship_slot') for o in self.engine.orders.values())
            if not used_for_loading and any(o['flow']=='unload' and o['status']=='completed' for o in self.engine.orders.values()):
                path=self.ship_box
        if path is None:raise ValueError('无空闲可达的船上演示箱位，请复位后重试')
        sea=getattr(builtins,'_smart_port_sea_motion',None)
        if sea and not sea.closed and sea.stage==self.stage and SHIP not in sea.held:
            sea.hold(SHIP);self.held_sea=sea
        order['ship_slot']=path
        return path

    def release_ship(self):
        from large_vessel_layout import SHIP
        if self.held_sea and not self.held_sea.closed:self.held_sea.release(SHIP)
        self.held_sea=None
        sea=getattr(builtins,'_smart_port_sea_motion',None)
        if sea and not sea.closed and sea.stage==self.stage:
            for path in self.port_held_ships:sea.release(path)
        self.port_held_ships.clear()

    def hold_port_ships(self):
        sea=getattr(builtins,'_smart_port_sea_motion',None)
        if not sea or sea.closed or sea.stage!=self.stage:return
        from iecs_port import VESSELS
        for path in VESSELS.values():
            if path in sea.ships and path not in sea.held:
                sea.hold(path)
                self.port_held_ships.add(path)

    def recent_history(self, before=None):
        clause='WHERE id<?' if before is not None else ''
        rows=self.engine.db.execute(
            f'SELECT id,time,kind,payload FROM events {clause} ORDER BY id DESC LIMIT 30',
            (before,) if before is not None else ())
        return [{'id':i,'time':t,'kind':kind,'payload':json.loads(payload)} for i,t,kind,payload in rows]

    def yard_slot(self,block,bay):
        from build_live_containers import container_center_y_for_bay
        from iecs_core import yard
        if self.size_ft!=20:return yard(block,bay)
        from iecs_geometry import TRUCK_LANE_X,YARD_ROW_ONE_X
        y=container_center_y_for_bay(block,bay,20)
        return {'id':f'{block}{bay:03d}/R1/T1','kind':'yard','block':block,'bay':bay,
                'point':[YARD_ROW_ONE_X,y,.57],'stop':[TRUCK_LANE_X,y,.085]}

    def start_http(self,port):
        runtime=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def answer(self,code,data):
                payload=json.dumps(data,ensure_ascii=False).encode()
                self.send_response(code);self.send_header('Content-Type','application/json; charset=utf-8')
                self.send_header('Content-Length',str(len(payload)));self.end_headers();self.wfile.write(payload)
            def do_GET(self):
                if self.path not in ('/state','/health'):return self.answer(404,{'error':'not found'})
                with runtime.snapshot_lock:snapshot=dict(runtime.cached)
                self.answer(200,snapshot if self.path=='/state' else {'name':'IECS','ready':not runtime.closed})
            def do_POST(self):
                if self.path!='/command':return self.answer(404,{'error':'not found'})
                try:
                    n=int(self.headers.get('Content-Length','0'))
                    if not 0<n<=8192:raise ValueError('invalid body size')
                    command=json.loads(self.rfile.read(n))
                    if not isinstance(command,dict):raise ValueError('command must be object')
                    runtime.commands.put(command)
                    self.answer(202,{'queued':True,'request_id':command.get('request_id')})
                except (ValueError,TypeError) as e:self.answer(400,{'error':str(e)})
        self.server=ThreadingHTTPServer(('127.0.0.1',port),Handler)
        self.server.daemon_threads=True
        threading.Thread(target=self.server.serve_forever,name='IECS HTTP',daemon=True).start()

    def enqueue(self,action,**kwargs):self.commands.put({'action':action,**kwargs})

    def make_ui(self):
        import omni.ui as ui
        self.window=ui.Window('IECS - Fleet and Container Dispatch',width=760,height=680)
        with self.window.frame:
            with ui.VStack(spacing=8):
                ui.Label('IECS  |  Automated Standard Workflows',height=30)
                ui.Label('20 Internal Trucks | External Trucks | Slot Reservations | Road Mutex',height=24)
                ui.Label('Port Simulation: 8 RTGs, 7 quay cranes' if self.port_available
                         else 'Ship / Yard: STS_01 and primary RTG',height=24)
                with ui.HStack(height=32,spacing=4):
                    for flow in ('unload','load','gate_in'):
                        ui.Button(FLOW_LABELS[flow],clicked_fn=lambda f=flow:self.enqueue('submit',flow=f,port=self.port_available))
                with ui.HStack(height=32,spacing=4):
                    for flow in ('gate_out','transfer'):
                        ui.Button(FLOW_LABELS[flow],clicked_fn=lambda f=flow:self.enqueue('submit',flow=f,port=self.port_available))
                    action = 'port_full' if self.full_port_available else 'port_batch' if self.port_available else 'mixed'
                    ui.Button('Full Port (28 Orders)' if self.full_port_available else 'Port Workload' if self.port_available else 'Mixed Workload',
                              clicked_fn=lambda:self.enqueue(action))
                with ui.HStack(height=32,spacing=4):
                    ui.Button('Pause',clicked_fn=lambda:self.enqueue('pause'))
                    ui.Button('Resume',clicked_fn=lambda:self.enqueue('resume'))
                    ui.Button('Reset Demo',clicked_fn=lambda:self.enqueue('reset'))
                    ui.Button('Focus Task',clicked_fn=self.focus)
                with ui.HStack(height=28,spacing=4):
                    ui.Button('Check Scene',clicked_fn=lambda:self.enqueue('check_scene'))
                    ui.Label('Resume checks scene consistency; Reset Demo restores original models.')
                with ui.HStack(height=28):
                    ui.Label('Speed',width=80)
                    for speed in (1,5,10,20):
                        ui.Button(f'{speed}×',clicked_fn=lambda s=speed:self.enqueue('speed',value=s))
                self.summary=ui.Label('',height=45,word_wrap=True)
                with ui.ScrollingFrame():
                    self.details=ui.Label('',word_wrap=True,alignment=ui.Alignment.LEFT_TOP)

    def focus(self):
        try:
            import omni.usd
            import omni.kit.viewport.utility as viewport
            orders=[o for o in self.engine.orders.values() if o['vehicle'] and o['status']=='running']
            path=self.vehicle_path(orders[0]['vehicle']) if orders else '/World/ParkedYardTrucks'
            omni.usd.get_context().get_selection().set_selected_prim_paths([path],False)
            viewport.frame_viewport_selection(viewport.get_active_viewport())
        except Exception as e:self.last_error=str(e)

    def register_waterfront_trucks(self):
        from iecs_core import rounded_path
        from iecs_geometry import GROUND_Z

        cache=self.UsdGeom.XformCache()
        for number in range(21,27):
            identity=f'ITT-{number:03d}'
            prim=self.stage.GetPrimAtPath(self.vehicle_path(identity))
            if not prim or not prim.HasAttribute('vehicle:deckSize'):
                continue
            base=cache.GetLocalToWorldTransform(prim)
            anchor=base.Transform(prim.GetAttribute('vehicle:mapAnchor').Get())
            forward=base.TransformDir(self.Gf.Vec3d(-1,0,0))
            heading=math.degrees(math.atan2(forward[0],-forward[1]))
            home=[anchor[0],anchor[1],GROUND_Z]
            north_x=119.85+self.engine.parking_shift
            merge_y=home[1]+(north_x-home[0])*forward[1]/forward[0]
            spur=rounded_path([home,[north_x,merge_y,GROUND_Z],[north_x,merge_y+8,GROUND_Z]],radius=5.)
            self.engine.vehicles[identity]=dict(
                id=identity,number=str(number),home=home,position=home[:],heading=heading,home_heading=heading,
                status='idle',order=None,load=None,parking_exit=spur,deck_z=anchor[2],
                deck_size=list(prim.GetAttribute('vehicle:deckSize').Get()),
                body_size=list(prim.GetAttribute('vehicle:bodySize').Get()),
            )
            self.waterfront_poses[identity]=base

    def vehicle_path(self,vid):
        if vid.startswith('ITT'):
            n=int(vid[-3:])
            if 21<=n<=26:return f'/World/WaterfrontCadTrucks/Truck_{n:02d}'
            return f'/World/ParkedYardTrucks/Group{1 if n<=10 else 2}_Bay{(n-1)%10+1:02d}'
        return '/World/IECS/ExternalTrucks/'+vid.replace('-','_')

    @contextmanager
    def _batch_transforms(self):
        from pxr import Sdf

        updates=[]
        self._transform_updates=updates
        try:
            yield
        finally:
            self._transform_updates=None
            if updates:
                # Define new properties through USD first. The change block
                # only writes existing Sdf defaults and never queries the stage.
                with Sdf.ChangeBlock():
                    for spec,value in updates:spec.default=value

    def _write_transform(self,op,value):
        if self._transform_updates is not None:
            spec=self.layer.GetAttributeAtPath(op.GetAttr().GetPath())
            if spec is not None and spec.default is not None:
                self._transform_updates.append((spec,value))
                return
        op.Set(value)

    def pose_waterfront_truck(self, path, vehicle):
        Gf=self.Gf
        xf=self.UsdGeom.Xformable(self.stage.GetPrimAtPath(path))
        op=xf.GetOrderedXformOps()
        if len(op)!=1 or op[0].GetOpName()!='xformOp:transform:iecsTruck':
            op=[xf.AddTransformOp(opSuffix='iecsTruck')]
            xf.SetXformOpOrder(op)
        base=self.waterfront_poses[vehicle['id']]
        if vehicle['position']==vehicle['home'] and vehicle['heading']==vehicle['home_heading']:
            self._write_transform(op[0],base)
            return
        delta=Gf.Matrix4d(1).SetTranslate(-Gf.Vec3d(*vehicle['home']))
        delta*=Gf.Matrix4d(1).SetRotate(Gf.Rotation(Gf.Vec3d(0,0,1),vehicle['heading']-vehicle['home_heading']))
        delta*=Gf.Matrix4d(1).SetTranslate(Gf.Vec3d(*vehicle['position']))
        self._write_transform(op[0],base*delta)

    def pose(self,path,position,heading=0,scale=None):
        position=tuple(position)
        scale=tuple(scale) if scale is not None else None
        cached=self.pose_ops.get(path)
        if cached is None or (scale is None)!=(cached[3] is None):
            xf=self.UsdGeom.Xformable(self.stage.GetPrimAtPath(path))
            if not xf:xf=self.UsdGeom.Xform.Define(self.stage,path)
            attrs={op.GetOpName():op for op in xf.GetOrderedXformOps()}
            ops=[attrs.get('xformOp:translate') or xf.AddTranslateOp(),
                 attrs.get('xformOp:rotateZ') or xf.AddRotateZOp()]
            if scale is not None:ops.append(attrs.get('xformOp:scale') or xf.AddScaleOp())
            xf.SetXformOpOrder(ops)
            previous_position=previous_heading=previous_scale=None
        else:
            ops,previous_position,previous_heading,previous_scale=cached
        if position!=previous_position:self._write_transform(ops[0],self.Gf.Vec3d(*position))
        if heading!=previous_heading:self._write_transform(ops[1],heading)
        if scale!=previous_scale:self._write_transform(ops[2],self.Gf.Vec3f(*scale))
        self.pose_ops[path]=(ops,position,heading,scale)

    def update_truck_marker(self,v,hidden,now,*,pose_changed=True,visibility_changed=True,color_changed=True):
        path='/World/IECS/TruckMarkers/'+v['id'].replace('-','_')
        marker=self.stage.GetPrimAtPath(path)
        if not marker:
            if hidden:return
            marker=self.UsdGeom.Xform.Define(self.stage,path).GetPrim()
            lamp_scale=.75
            cab_y,roof_z=-2.29,1.06
            mount=self.UsdGeom.Cube.Define(self.stage,path+'/Mount')
            mount.CreateSizeAttr(2)
            mount.AddTranslateOp().Set(self.Gf.Vec3d(0.,cab_y,roof_z+.016*lamp_scale))
            mount.AddScaleOp().Set(self.Gf.Vec3f(.41,.105,.016)*lamp_scale)
            mount.CreateDisplayColorAttr([self.Gf.Vec3f(.12,.14,.16)])

            lens=self.UsdGeom.Mesh.Define(self.stage,path+'/Lens')
            # Fit the tapered light behind the painted fleet number.
            lens.CreatePointsAttr([
                self.Gf.Vec3f(x*lamp_scale,cab_y+y*lamp_scale,roof_z+h*lamp_scale)
                for w,d,h in ((.39,.10,.032),(.31,.076,.19))
                for x,y in ((-w,-d),(w,-d),(w,d),(-w,d))
            ])
            lens.CreateFaceVertexCountsAttr([4]*5)
            lens.CreateFaceVertexIndicesAttr([0,1,5,4, 1,2,6,5, 2,3,7,6, 3,0,4,7, 4,5,6,7])
            lens.CreateSubdivisionSchemeAttr('none')
            lens.CreateDisplayOpacityAttr([.80])
        if visibility_changed:
            self.UsdGeom.Imageable(marker).CreateVisibilityAttr().Set('invisible' if hidden else 'inherited')
        if not hidden and pose_changed:
            base=v['position'][:];base[2]-=.14
            self.pose(path,base,v['heading'],(1,1.22,1))
        if not hidden and color_changed:
            order=self.engine.orders.get(v['order'])
            color=self.Gf.Vec3f(.47,.47,.47)
            if order:
                waiting=self.engine.paused or v['status']=='waiting_gate' or bool(order['wait_reason'])
                color=self.Gf.Vec3f(1.,.59,.13) if waiting else self.Gf.Vec3f(.12,.92,.78)
                period=1.8 if waiting else 1.2
                pulse=(1-math.cos(math.tau*now/period))/2
                color*=.65+.35*pulse
            lens=self.UsdGeom.Mesh.Get(self.stage,path+'/Lens')
            lens.CreateDisplayColorAttr().Set([color])

    def apply_scene(self, *, incremental=False):
        from pxr import Sdf
        from iecs_collision import swept_conflict
        if not incremental:
            # Explicit refreshes also repair scene edits made outside our tick.
            self.vehicle_visuals.clear()
            self.cargo_visuals.clear()
            self.handling_visuals.clear()
            self.pose_ops.clear()
        vehicles=self.engine.vehicles.values()
        waiting=next((v for v in vehicles if v['status']=='waiting_gate'),None)
        # The simulator has one shared entry pose. Show the lead empty truck
        # only once that pose is clear, so the two outside rigs never overlap.
        waiting_visible=waiting and not waiting['load'] and not swept_conflict(
            waiting,waiting['position'],waiting['heading'],vehicles)
        now=time.monotonic()
        refresh_lights=now-self.last_marker_refresh>=.1
        if refresh_lights:self.last_marker_refresh=now
        with self.Usd.EditContext(self.stage,self.layer), self._batch_transforms():
            for v in vehicles:
                identity=v['id']
                hidden=v['status']=='departed' or (
                    v['status']=='waiting_gate' and not (waiting_visible and v is waiting))
                order=self.engine.orders.get(v['order'])
                light=(v['order'],bool(order and (self.engine.paused or order['wait_reason'] or
                                                  v['status']=='waiting_gate')))
                pose=(tuple(v['position']),v['heading'],hidden)
                previous=self.vehicle_visuals.get(identity)
                pose_changed=previous is None or pose!=previous[0]
                visibility_changed=previous is None or hidden!=previous[0][2]
                if identity in self.waterfront_poses:
                    if pose_changed:self.pose_waterfront_truck(self.vehicle_path(identity),v)
                    self.vehicle_visuals[identity]=(pose,light)
                    continue
                if pose_changed:
                    path=self.vehicle_path(identity)
                    if identity.startswith('EXT') and not self.stage.GetPrimAtPath(path):
                        prim=self.UsdGeom.Xform.Define(self.stage,path).GetPrim()
                        prim.GetReferences().AddReference(str(PROJECT/'omniverse/assets/resource/truck/RTG_Model_Lane_Truck.usdc'),'/root')
                        self.stage.OverridePrim(path+'/env_light').SetActive(False)
                        truck_markings.add_roof_digits(self.stage,path+'/RoofNumber',v['number'])
                    base=v['position'][:];base[2]-=.14
                    self.pose(path,base,v['heading'],(1,1.22,1))
                    if visibility_changed:
                        self.UsdGeom.Imageable(self.stage.GetPrimAtPath(path)).CreateVisibilityAttr().Set(
                            'invisible' if hidden else 'inherited')
                    if identity.startswith('ITT'):
                        label=f'/World/ParkedTruckNumbers/Truck{int(v["number"]):02d}'
                        if self.stage.GetPrimAtPath(label):self.pose(label,base,v['heading'],(1,1.22,1))
                light_changed=previous is None or light!=previous[1]
                if not self.external and (pose_changed or light_changed or (order and refresh_lights)):
                    self.update_truck_marker(v,hidden,now,pose_changed=pose_changed,
                        visibility_changed=visibility_changed,color_changed=visibility_changed or light_changed or refresh_lights)
                if pose_changed or light_changed:self.vehicle_visuals[identity]=(pose,light)
            cargo_orders={o['container']:o for o in self.engine.orders.values()}
            for c in self.engine.containers.values():
                pickup=self.ship_bindings.get(c['id'])
                o=cargo_orders.get(c['id'])
                move_source=bool(pickup and (o['flow']=='load' or o['step']>=2))
                signature=(pickup,tuple(c['position']),c['heading'],c['location'],c['owner'],
                           c['version'],bool(c.get('waiting_gate')),move_source)
                previous=self.cargo_visuals.get(c['id'])
                if signature==previous:continue
                if pickup:
                    if previous is None or pickup is not previous[0]:
                        # Hide the source and its textured details once per binding.
                        source=self.stage.GetPrimAtPath(pickup.box_path)
                        self.UsdGeom.Imageable(source).MakeInvisible()
                        for detail in source.GetParent().GetChildren():
                            if detail.GetName().startswith(source.GetName()+'_'):
                                self.UsdGeom.Imageable(detail).MakeInvisible()
                    self.apply_container_visual(c,pickup,metadata_changed=previous is None or
                                                pickup is not previous[0] or signature[3:7]!=previous[3:7])
                    if move_source:
                        pickup.set_box_world(self.Gf.Vec3d(*c['position']),c['heading'])
                    self.cargo_visuals[c['id']]=signature
                    continue
                path='/World/IECS/Containers/'+c['id'].replace('-','_')
                if not self.stage.GetPrimAtPath(path):
                    box=self.UsdGeom.Cube.Define(self.stage,path);box.CreateSizeAttr(1)
                    box.CreateDisplayColorAttr([self.Gf.Vec3f(.92,.48,.12)])
                    box.GetPrim().CreateAttribute('iecs:containerId',Sdf.ValueTypeNames.String).Set(c['id'])
                self.pose(path,c['position'],c['heading'],(1.05,5.2,.9))
                self.UsdGeom.Imageable(self.stage.GetPrimAtPath(path)).CreateVisibilityAttr().Set(
                    'invisible' if c['location'].startswith('EXIT/') else 'inherited')
                prim=self.stage.GetPrimAtPath(path)
                prim.CreateAttribute('iecs:location',Sdf.ValueTypeNames.String).Set(c['location'])
                self.cargo_visuals[c['id']]=signature
            for o in self.engine.orders.values():
                c=self.engine.containers[o['container']]
                visible=c['location'].startswith('SPREADER/') and not o.get('source_prim')
                signature=(tuple(c['position']),c['heading']) if visible else None
                if o['id'] in self.handling_visuals and self.handling_visuals[o['id']]==signature:continue
                path='/World/IECS/Handling/'+o['id'].replace('-','_')
                if not self.stage.GetPrimAtPath(path):
                    marker=self.UsdGeom.Cube.Define(self.stage,path);marker.CreateSizeAttr(1)
                    marker.CreateDisplayColorAttr([self.Gf.Vec3f(.95,.8,.08)])
                if visible:
                    point=c['position'][:];point[2]+=.55
                    self.pose(path,point,c['heading'],(1.1,5.25,.12))
                self.UsdGeom.Imageable(self.stage.GetPrimAtPath(path)).CreateVisibilityAttr().Set(
                    'inherited' if visible else 'invisible')
                self.handling_visuals[o['id']]=signature

    def apply_container_visual(self,c,pickup,*,metadata_changed=True):
        path='/World/IECS/CargoVisuals/'+c['id'].replace('-','_')
        if not self.stage.GetPrimAtPath(path):
            metadata_changed=True
            self.UsdGeom.Xform.Define(self.stage,path)
            original=self.UsdGeom.BBoxCache(self.Usd.TimeCode.Default(),['default','render']).ComputeWorldBound(
                self.stage.GetPrimAtPath(pickup.box_path)).ComputeAlignedBox().GetSize()
            width=min(original[0],original[1]);length=max(original[0],original[1])
            c['visual_size']=[float(width),float(length),float(pickup.height)]
            c['source_prim']=pickup.box_path
            c['visual_prim']=path
            c['visual_asset']='Yard_Container_20ft.usda'
            model=self.UsdGeom.Xform.Define(self.stage,path+'/Asset').GetPrim()
            model.GetReferences().AddReference(str(PROJECT/'omniverse/assets/resource/container/Yard_Container_20ft.usda'),'/Yard20Container')
            box=self.UsdGeom.BBoxCache(self.Usd.TimeCode.Default(),['default','render']).ComputeWorldBound(model).ComputeAlignedBox()
            size=box.GetSize();center=box.GetMidpoint()
            if min(size)<=0:raise ValueError('Detailed yard container asset is unavailable')
            scale=self.Gf.Vec3f(width/size[0],length/size[1],pickup.height/size[2])
            self.pose(str(model.GetPath()),[-center[i]*scale[i] for i in range(3)],scale=scale)
            self.UsdGeom.Imageable(self.stage.GetPrimAtPath(path+'/Asset/R01_T01_Container')).CreateVisibilityAttr().Set('inherited')
        self.pose(path,c['position'],c['heading'])
        if not metadata_changed:return
        from pxr import Sdf
        entity=self.stage.GetPrimAtPath(path)
        for key,value in (('containerId',c['id']),('sourcePrim',c['source_prim']),
                          ('location',c['location']),('owner',c['owner'] or ''),('asset',c['visual_asset'])):
            entity.CreateAttribute('iecs:'+key,Sdf.ValueTypeNames.String).Set(value)
        entity.CreateAttribute('iecs:version',Sdf.ValueTypeNames.Int).Set(c['version'])
        self.UsdGeom.Imageable(self.stage.GetPrimAtPath(path)).CreateVisibilityAttr().Set(
            'invisible' if c['location'].startswith('EXIT/') or c.get('waiting_gate') else 'inherited')

    def prepare_ship_order(self,oid,source_path=None):
        from iecs_ship_pickup import ShipPickup,bounds
        o=self.engine.orders[oid];c=self.engine.containers[o['container']]
        path=self.reserve_ship_slot(o,path=source_path)
        deck_top = TRAILER_DECK_Z
        if source_path is not None:
            from transfer_truck_geometry import truck_loading
            vehicle = self.engine.vehicles[o['requested_vehicle']]
            length = bounds(self.stage,path).GetSize()[1]
            _, pivot, offset = truck_loading(self.stage,20,length,self.vehicle_path(vehicle['id']))
            deck_top = pivot[2]
            # Trucks face -X at their parking bays. The stop positions below
            # are approached along -Y, with the front lock point at the lift line.
            c['load_forward_m'] = vehicle['position'][0]-(pivot[0]+offset)
        elif self.size_ft==20:
            box_size=bounds(self.stage,path).GetSize()
            c['load_forward_m']=front_20ft_load_forward(max(box_size[0],box_size[1]))
            deck_top=YARD_TRUCK_RAIL_Z
        pickup=ShipPickup(self.stage,self.layer,path,size_ft=self.size_ft,defer_sts=True)
        forward=c.get('load_forward_m',0.)
        stop=[QUAY_PICKUP_LANE_X,float(pickup.source[1])+forward,.085]
        self.engine.reserved.pop(o['source']['id'],None)
        o['source'].update(id=path,point=list(pickup.source),stop=stop)
        self.engine.reserved[path]=oid
        o['source_prim']=path
        c.update(position=list(pickup.source),location=path,carry_height=deck_top+pickup.height/2,size_ft=self.size_ft)
        o['target']['point'][2]=.12+pickup.height/2
        if source_path is None:
            self.select_free_yard_slot(o,pickup.height)
            # The truck approaches both cranes along -Y. Keep the box on the lift line.
            o['target']['stop'][1]+=forward
        self.pickups[oid]=pickup;self.ship_bindings[c['id']]=pickup
        self.engine.event('ship_demo_box_bound',order=oid,source=path,size_ft=self.size_ft)

    def occupied_yard_bounds(self,exclude=None):
        from yard_inventory_loader import PRIMARY_DEMO_YARD_ROOT

        cache=self.UsdGeom.BBoxCache(self.Usd.TimeCode.Default(),['default','render'])
        occupied=[]
        # Source meshes are hidden during transport. Include authoritative
        # ledger positions so a previously delivered box is not overwritten.
        for c in self.engine.containers.values():
            if c['id']==exclude or c['owner'] or c['location'].startswith('EXIT/'):continue
            size=c.get('visual_size',CONTAINER_40_SIZE)
            center=self.Gf.Vec3d(*c['position']);half=self.Gf.Vec3d(*(v/2 for v in size))
            occupied.append(self.Gf.Range3d(center-half,center+half))
        yard_roots = ('/World/LiveContainers/', PRIMARY_DEMO_YARD_ROOT + '/')
        for p in self.stage.Traverse():
            if str(p.GetPath()).startswith(yard_roots) and p.GetName().endswith('_Container'):
                if self.UsdGeom.Imageable(p).ComputeVisibility()!='invisible':
                    box=cache.ComputeWorldBound(p).ComputeAlignedRange()
                    if not box.IsEmpty():occupied.append(box)
        return occupied

    def free_yard_slots(self,height,order=None):
        occupied=self.occupied_yard_bounds(order['container'] if order else None)
        used_blocks=self.planned_yard_blocks(order)
        for block in sorted(('3C','2C','1C','4C'),key=lambda block:block in used_blocks):
            for bay in range(1 if self.size_ft==20 else 2,42 if block=='4C' else 92,2):
                candidate=self.yard_slot(block,bay);candidate['point'][2]=.12+height/2
                center=candidate['point'];half=(.7,1.32 if self.size_ft==20 else 2.64,height/2)
                if any(all(b.GetMin()[i]<center[i]+half[i]-.01 and b.GetMax()[i]>center[i]-half[i]+.01 for i in range(3)) for b in occupied):continue
                if candidate['id'] in self.engine.reserved and (not order or self.engine.reserved[candidate['id']]!=order['id']):continue
                yield candidate

    def select_free_yard_slot(self,o,height):
        candidate=next(self.free_yard_slots(height,o),None)
        if candidate:
            self.engine.reserved.pop(o['target']['id'],None);o['target']=candidate
            self.engine.reserved[candidate['id']]=o['id'];return
        raise ValueError('No free ground-level RTG slot available')

    def planned_yard_blocks(self,exclude):
        return {slot['block'] for order in self.engine.orders.values() if order is not exclude and order['status']!='completed'
                for slot in (order['source'],order['target']) if slot['kind']=='yard'}

    def prepare_load_order(self,oid,yard_only=False):
        from iecs_ship_pickup import ShipPickup,bounds
        import re
        cache=self.UsdGeom.BBoxCache(self.Usd.TimeCode.Default(),['default','render'])
        stock=[]
        for p in self.stage.Traverse():
            match=re.search(r'/Bay_([1234]C)_(\d+)/R01_T(\d+)_Container$',str(p.GetPath()))
            if not match or self.UsdGeom.Imageable(p).ComputeVisibility()=='invisible':continue
            b=cache.ComputeWorldBound(p).ComputeAlignedBox()
            size=p.GetAttribute('live:containerSizeFt').Get()
            if abs(b.GetMidpoint()[0]-6.433333)>.2 or size!=self.size_ft:continue
            stock.append((p,match,b))
        owned_stacks={o['source']['id'].rsplit('_T',1)[0] for o in self.engine.orders.values()
                      if o['status']!='completed' and o['source']['id'].startswith('/')}
        tops=[item for item in stock if str(item[0].GetPath()).rsplit('_T',1)[0] not in owned_stacks and not any(
            abs(other[2].GetMidpoint()[0]-item[2].GetMidpoint()[0])<.2
            and abs(other[2].GetMidpoint()[1]-item[2].GetMidpoint()[1])<.2
            and other[2].GetMax()[2]>item[2].GetMax()[2]+.01 for other in stock)]
        if not tops:raise ValueError(f'找不到可抓取的第 1 排 {self.size_ft} 尺堆场演示箱')
        o=self.engine.orders[oid];c=self.engine.containers[o['container']]
        used_blocks=self.planned_yard_blocks(o)
        p,match,b=min(tops,key=lambda item:(item[1][1] in used_blocks,item[2].GetMax()[2],str(item[0].GetPath())))
        slot=self.reserve_ship_slot(o,loading=True) if not yard_only else None
        pickup=ShipPickup(self.stage,self.layer,str(p.GetPath()),defer_pick=True,size_ft=self.size_ft,defer_sts=True)
        source=self.yard_slot(match[1],int(match[2]))
        source.update(id=str(p.GetPath()),point=list(b.GetMidpoint()))
        source['stop']=[-3.75,float(b.GetMidpoint()[1]),.085]
        target=source['point'][:]
        if not yard_only:
            support=bounds(self.stage,slot)
            target=list(support.GetMidpoint());target[2]=support.GetMax()[2]+pickup.height/2
            if self.size_ft==20:
                target=list(support.GetMidpoint())
                target[2]+=(pickup.height-support.GetSize()[2])/2
            elif any(order['flow']=='unload' and order['status']=='completed' for order in self.engine.orders.values()):
                target=self.ship_home[:]
        stop=[-238.15,target[1],.085]
        for loc in (o['source'],o['target']):self.engine.reserved.pop(loc['id'],None)
        o['source']=source;o['target']={'id':slot or ('IECS/YARD/'+oid),'kind':'quay','point':target,'stop':stop}
        o['source_prim']=str(p.GetPath())
        for loc in (o['source'],o['target']):self.engine.reserved[loc['id']]=oid
        c.update(position=source['point'][:],location=source['id'],carry_height=.685+pickup.height/2,size_ft=self.size_ft)
        c['production_id']=p.GetAttribute('live:containerId').Get()
        self.pickups[oid]=pickup;self.ship_bindings[c['id']]=pickup
        self.engine.event('real_yard_box_bound',order=oid,source=str(p.GetPath()))

    def bind_incoming(self,o,c,size):
        from iecs_ship_pickup import ShipPickup
        root='/World/IECS/IncomingCargo/'+o['id'].replace('-','_')
        path=root+'/Container'
        with self.Usd.EditContext(self.stage,self.layer):
            wrapper=self.UsdGeom.Xform.Define(self.stage,root)
            prim=self.UsdGeom.Xform.Define(self.stage,path).GetPrim()
            asset=PROJECT/'omniverse/assets/resource/container/Yard_Container_20ft.usda'
            prim.GetReferences().AddReference(str(asset),'/Yard20Container')
            measured=self.UsdGeom.BBoxCache(self.Usd.TimeCode.Default(),['default','render']).ComputeWorldBound(prim).ComputeAlignedBox().GetSize()
            if min(measured)<=0:raise ValueError('Incoming cargo has invalid geometry bounds')
            desired=(CONTAINER_40_SIZE[0],2.475,CONTAINER_40_SIZE[2]) if size==20 else CONTAINER_40_SIZE
            wrapper.AddScaleOp().Set(self.Gf.Vec3f(*(desired[i]/measured[i] for i in range(3))))
        pickup=ShipPickup(self.stage,self.layer,path,defer_pick=True,size_ft=size,defer_sts=True,
                          animate_source=not o.get('port'))
        carry_height=YARD_TRUCK_RAIL_Z+pickup.height/2
        c.update(carry_height=carry_height,position=[*o['source']['stop'][:2],carry_height],size_ft=size,waiting_gate=True)
        pickup.set_box_world(self.Gf.Vec3d(*c['position']))
        o['source_prim']=path
        self.pickups[o['id']]=pickup
        self.ship_bindings[c['id']]=pickup

    def prepare_ground_order(self,oid):
        o=self.engine.orders[oid];c=self.engine.containers[o['container']]
        if o['flow'] in ('gate_in','transfer') and self.size_ft==20:
            c['load_forward_m']=FRONT_20FT_LOAD_FORWARD
        if o['flow']=='gate_in':
            self.bind_incoming(o,c,self.size_ft)
        else:
            # Reuse the accessible real-yard stock selector. No box is spawned.
            self.prepare_load_order(oid,yard_only=True)
        if o['flow']=='gate_out':
            c['carry_height']=YARD_TRUCK_RAIL_Z+self.pickups[oid].height/2
            self.engine.reserved.pop(o['target']['id'],None)
            o['target']=self.engine.gate_location(self.engine.sequence,outbound=True)
            self.engine.reserved[o['target']['id']]=oid
        else:
            self.select_free_yard_slot(o,self.pickups[oid].height)
            # The cab faces -Y at the RTG. Stop upstream by the load offset
            # so the forward-mounted box still stops on the bay's lift line.
            forward=c.get('load_forward_m',0.)
            o['target']['stop'][1]+=forward
            if o['flow']=='transfer' and forward:
                o['source']['stop'][1]+=forward
                c['carry_height']=YARD_TRUCK_RAIL_Z+self.pickups[oid].height/2

    def ground_transfer(self,o,v,pick,dt):
        pickup=self.pickups[o['id']];c=self.engine.containers[o['container']]
        key=(o['id'],pick)
        if key not in self.yard_drops:
            target={'point':truck_load_point(v,c)} if pick else o['target']
            location=o['source'] if pick else o['target']
            self.yard_drops[key]=self.create_yard_drop(pickup,v,c,target,location)
        rig=self.yard_drops[key];done=rig.step(dt)
        if rig.attached:
            eq=(o['source'] if pick else o['target']).get('equipment','RTG')
            c.update(position=list(rig.contact()-self.Gf.Vec3d(0,0,pickup.height/2)),location='SPREADER/'+eq,owner=eq,heading=0.)
        elif rig.phase=='RTG unlock and raise' or done:
            c.update(position=rig.target-self.Gf.Vec3d(0,0,pickup.height/2),heading=0.)
            c['position']=list(c['position'])
        o['step_name']=rig.phase;return done

    def real_ship_transfer(self,o,v,pick,dt):
        location=o['source'] if pick else o['target']
        if o['flow'] in ('gate_in','gate_out','transfer') or (o.get('port') and location['kind']=='yard'):
            return self.ground_transfer(o,v,pick,dt)
        crane=location.get('equipment','STS_01')
        pickup=self.pickups[o['id']]
        if o['flow']=='load':
            c=self.engine.containers[o['container']]
            if pick:
                if o['id'] not in self.yard_drops:
                    target={'point':[v['position'][0],v['position'][1],c['carry_height']]}
                    self.yard_drops[o['id']]=self.create_yard_drop(pickup,v,c,target)
                rig=self.yard_drops[o['id']];done=rig.step(dt)
                if rig.attached:
                    c.update(position=list(rig.contact()-self.Gf.Vec3d(0,0,pickup.height/2)),location='SPREADER/RTG',owner='RTG',heading=0.)
                elif rig.phase=='RTG unlock and raise' or done:
                    c.update(position=[v['position'][0],v['position'][1],c['carry_height']],heading=v['heading'])
                o['step_name']=rig.phase;return done
            if not pickup.configured:
                pickup.bind_sts(self.sts_motion(crane,port=o.get('port')))
                if self.size_ft==20 and not o.get('port'):
                    with self.Usd.EditContext(self.stage,self.layer):
                        self.UsdGeom.Imageable(self.stage.GetPrimAtPath(o['ship_slot'])).MakeInvisible()
                truck_center=truck_load_point(v,c) if o.get('port') else v['position']
                deck_top = c['carry_height'] - pickup.height / 2 if o.get('port') else .685
                pickup.configure_loading(truck_center,o['target']['point'],deck_top=deck_top)
            done=pickup.step(dt)
            if pickup.attached:
                c.update(position=list(pickup.contact()-self.Gf.Vec3d(0,0,pickup.height/2)),location='SPREADER/'+crane,owner=crane,heading=0.)
            elif pickup.phase=='Unlocked - raise spreader' or done:
                c.update(position=o['target']['point'][:],heading=0.)
            o['step_name']=pickup.phase;return done
        if not pick:
            c=self.engine.containers[o['container']]
            if o['id'] not in self.yard_drops:
                self.yard_drops[o['id']]=self.create_yard_drop(pickup,v,c,o['target'])
            rig=self.yard_drops[o['id']];finished=rig.step(dt)
            if rig.attached:
                c.update(position=list(rig.contact()-self.Gf.Vec3d(0,0,pickup.height/2)),location='SPREADER/RTG',owner='RTG',heading=0.)
            elif rig.phase=='RTG unlock and raise' or finished:
                c.update(position=o['target']['point'][:],heading=0.)
            o['step_name']=rig.phase
            return finished
        c=self.engine.containers[o['container']]
        if not pickup.configured:
            pickup.bind_sts(self.sts_motion(crane,port=o.get('port')),prepare_pick=True)
            pickup.configure(truck_load_point(v,c),c['carry_height']-pickup.height/2)
        finished=pickup.step(dt)
        if pickup.attached:
            c.update(position=list(pickup.contact()-self.Gf.Vec3d(0,0,pickup.height/2)),
                     location='SPREADER/'+crane,owner=crane)
        elif finished or pickup.phase=='Unlocked - raise spreader':
            c.update(position=truck_load_point(v,c),location=v['id'],owner=v['id'],heading=v['heading'])
        o['step_name']=pickup.phase
        return finished

    def sts_motion(self,crane='STS_01',*,port=False,attach=True):
        from iecs_port import crane_prim, is_cad_crane, set_port_motion_limits

        if port:
            if crane not in self.port_sts:
                if is_cad_crane(crane_prim(self.stage, crane)):
                    from smartport.agent_panel.imported_sts import Controller
                    motion=Controller(self.stage,crane,port=True)
                else:
                    from sts_control import STSController
                    motion=STSController(self.stage,crane,attach=attach)
                    set_port_motion_limits(motion)
                self.port_sts[crane]=motion
            return self.port_sts[crane]
        if self.shared_sts is None:
            if not self.external and is_cad_crane(crane_prim(self.stage, 'STS_01')):
                from smartport.agent_panel.imported_sts import Controller
                self.shared_sts = Controller(self.stage, 'STS_01', port=True)
            else:
                from sts_control import STSController
                self.shared_sts=STSController(self.stage,'STS_01')
        return self.shared_sts

    def port_rtg_motion(self,number,size_ft):
        from iecs_port import PORT_YARD_OFFSETS, rtg_path
        from rtg_transfer_motion import VisualRTG

        if number == 6:
            require_rtg06_available(self.stage)
        if number not in self.port_rtgs:
            root=rtg_path(number)
            prim=self.stage.GetPrimAtPath(root)
            if prim.IsInstance():
                with self.Usd.EditContext(self.stage,self.layer):
                    prim.SetInstanceable(False)
            with self.Usd.EditContext(self.stage,self.rtg_layer):
                self.port_rtgs[number]=VisualRTG(self.stage,size_ft,root=root,x_offset=PORT_YARD_OFFSETS[number])
        return self.port_rtgs[number]

    def prepare_port_batch_motion(self):
        """Compose the basic batch's moving equipment while its trucks are parked."""
        from pxr import Sdf
        from iecs_port import LEGACY_CRANES, YARD_OFFSETS, rtg_path

        sts_layers=[self.sts_motion(crane,port=True,attach=False).layer.identifier for crane in LEGACY_CRANES]
        instance_paths=[path for number in YARD_OFFSETS if self.stage.GetPrimAtPath(path:=rtg_path(number)).IsInstance()]
        session=self.stage.GetSessionLayer()
        with Sdf.ChangeBlock():
            layers = [self.rtg_layer.identifier, *reversed(sts_layers), *session.subLayerPaths]
            session.subLayerPaths = list(dict.fromkeys(layers))
            for path in instance_paths:
                Sdf.CreatePrimInLayer(self.layer,path).instanceable=False
        for number in YARD_OFFSETS:
            self.port_rtg_motion(number,20)

    def create_yard_drop(self,pickup,vehicle,cargo,target,location=None):
        YardDrop=pickup.load_sibling('iecs_yard_drop').YardDrop
        layers=self.stage.GetSessionLayer().subLayerPaths
        if self.rtg_layer.identifier not in layers:
            layers.insert(0,self.rtg_layer.identifier)
        number=location.get('yard') if location else None
        if number:
            motion=self.port_rtg_motion(number,cargo['size_ft'])
            motion.target_size_ft=cargo['size_ft']
            return YardDrop(self.stage,self.rtg_layer,pickup,vehicle,cargo,target,motion=motion)
        if self.size_ft==20 and self.visual_rtg is None:
            from rtg_transfer_motion import VisualRTG
            with self.Usd.EditContext(self.stage,self.rtg_layer):
                self.visual_rtg=VisualRTG(self.stage,20)
        return YardDrop(self.stage,self.rtg_layer,pickup,vehicle,cargo,target,motion=self.visual_rtg)

    def release_crane_motion(self):
        # Release both the session-root overrides and their task-layer transforms.
        # Container placement and order history live separately from crane motion.
        if self.visual_rtg:
            self.visual_rtg.close()
            self.visual_rtg=None
        for motion in self.port_rtgs.values():motion.close()
        self.port_rtgs.clear()
        layers=self.stage.GetSessionLayer().subLayerPaths
        if self.rtg_layer.identifier in layers:
            layers.remove(self.rtg_layer.identifier)
            self.rtg_layer.Clear()
        if self.shared_sts:
            self.shared_sts.close()
            self.shared_sts=None
        if self.port_sts:
            session=self.stage.GetSessionLayer()
            owned={motion.layer.identifier for motion in self.port_sts.values()}
            session.subLayerPaths=[path for path in session.subLayerPaths if path not in owned]
            for motion in self.port_sts.values():motion.close()
        self.port_sts.clear()

    def process(self,cmd):
        action=cmd.get('action')
        if self.external and action not in ('pause','resume','speed','check_scene','inventory_preview'):
            raise ValueError('当前由真实 IECS 派单，请通过联调工作台操作')
        if action=='submit':
            truck_number=cmd.get('truck_number')
            vehicle_id=f'ITT-{truck_number:03d}' if truck_number is not None else None
            if vehicle_id and (vehicle_id not in self.engine.vehicles or cmd.get('flow') not in ('unload','load','transfer')):
                raise ValueError('请为卸船入场、堆场装船或场内转栈指定已登记的集卡')
            if cmd.get('port') or vehicle_id in self.waterfront_poses:
                self.submit_port_order(cmd.get('flow'),cmd.get('request_id'),
                                       vehicle_id=vehicle_id,
                                       **{key:cmd[key] for key in ('source_yard','target_yard','crane','lane','size_ft','vessel') if key in cmd})
            else:
                if self.port_active:raise ValueError('请先复位本轮全港仿真')
                self.submit_order(cmd.get('flow'),cmd.get('request_id'),vehicle_id=vehicle_id)
        elif action=='port_full':
            self.submit_full_port()
        elif action=='port_batch':
            if self.engine.orders:raise ValueError('请先复位当前仿真再发布全港联动任务')
            require_rtg06_available(self.stage)
            try:
                for number in range(1,8):
                    self.submit_port_order('unload',target_yard=number,crane=f'STS_{number:02d}',lane=1+(number-1)%5)
                self.submit_port_order('transfer',source_yard=8,target_yard=1)
                self.prepare_port_batch_motion()
            except Exception:
                self.process({'action':'reset'})
                raise
        elif action=='mixed':
            if self.engine.orders:raise ValueError('Reset Demo before Mixed Workload.')
            try:
                for flow in ('unload','load','gate_in','gate_out','transfer'):
                    self.process({'action':'submit','flow':flow})
                    self.engine.orders[f'IECS-{self.engine.sequence:05d}']['mixed']=True
                self.engine.checkpoint()
            except Exception:
                self.process({'action':'reset'})
                raise
        elif action=='reset':
            self.engine.control('reset')
            for pickup in self.pickups.values():pickup.close()
            self.pickups.clear();self.ship_bindings.clear()
            self.yard_drops.clear()
            self.release_crane_motion()
            self.release_ship()
            self.port_active=False
            # Clear only our anonymous opinions. Source inventory is untouched.
            self.clear_scene_layer();self.models.clear()
        elif action=='check_scene':
            self.check_scene()
        elif action=='inventory_preview':
            self.inventory_preview()
        elif action=='resume':
            report=self.check_scene()
            if not report['ok']:raise ValueError('Resume blocked: '+report['errors'][0])
            self.engine.control('resume')
        else:self.engine.control(action,cmd.get('value'))
        self.last_error=''

    def submit_full_port(self):
        from iecs_port import FULL_CRANES
        vehicles = [f'ITT-{number:03d}' for number in range(1, 27)]
        if not self.full_port_available or any(vehicle not in self.engine.vehicles for vehicle in vehicles):
            raise ValueError('全港演示需要 24 片堆场、16 台岸桥和 26 台集卡')
        if self.engine.orders:
            raise ValueError('请先复位当前仿真再发布全港联动任务')
        require_rtg06_available(self.stage)
        try:
            for number, crane in enumerate(FULL_CRANES, 1):
                # Lane 1 runs too close to the last crane's support at the end turn.
                lane = 2 if crane == 'STS_16' else 1 + (number - 1) % 5
                self.submit_port_order('unload', target_yard=number, crane=crane,
                                       vehicle_id=vehicles[number-1], lane=lane)
            for index, source in enumerate((*range(17, 25), 17, 18), 16):
                self.submit_port_order('transfer', source_yard=source, target_yard=index-15,
                                       vehicle_id=vehicles[index])
            for source, target in ((19, 11), (20, 12)):
                self.submit_port_order('transfer', source_yard=source, target_yard=target,
                                       vehicle_id=vehicles[target-1])
            self.engine.port_dispatch = PortDispatch(
                self.engine.orders.values(), self.engine.vehicles, self.engine.parking_shift,
                quay_clearance=self.engine.quay_clearance)
            # Three active trucks gave the shortest full-port benchmark runs.
            self.engine.max_active_trucks = 3
            self.engine.checkpoint()
            self.publish()
        except Exception:
            self.process({'action':'reset'})
            self.apply_scene()
            raise

    def submit_port_order(self,flow,request_id=None,*,source_yard=None,target_yard=None,
                          crane=None,lane=None,size_ft=20,vehicle_id=None,vessel=None):
        if self.external or not self.port_available:
            raise ValueError('当前场景未加载八场港区仿真')
        if not self.port_active and self.engine.orders:
            raise ValueError('请先复位当前仿真再切换全港调度')
        if request_id:
            existing=next((o for o in self.engine.orders.values() if o['request_id']==request_id),None)
            if existing:return existing['id']
        from iecs_port import CRANES, FULL_CRANES, LEGACY_CRANES, VESSELS, PortPlanner, YARD_OFFSETS, PORT_YARD_OFFSETS, crane_prim, install_fleet
        from iecs_ship_pickup import ShipPickup

        if flow not in FLOWS or size_ft not in (20,40) or (lane is not None and lane not in range(1,6)):
            raise ValueError('无效的全港仿真流程、箱型或岸边车道')
        if vehicle_id and (vehicle_id not in self.engine.vehicles or flow in ('gate_in','gate_out')):
            raise ValueError('请为场内运输指定已登记的集卡')
        vehicle=self.engine.vehicles.get(vehicle_id)
        planner=PortPlanner(self.stage,self.engine,vehicle)
        default_yard=self.engine.sequence%len(YARD_OFFSETS)+1
        source_yard=default_yard if source_yard is None else source_yard
        target_yard=(source_yard%len(YARD_OFFSETS)+1 if flow=='transfer' else default_yard) if target_yard is None else target_yard
        yards = PORT_YARD_OFFSETS if self.full_port_available else YARD_OFFSETS
        cranes = FULL_CRANES if self.full_port_available else CRANES
        if source_yard not in yards or target_yard not in yards or (crane and crane not in cranes):
            raise ValueError('所选场号或岸桥未配置在当前港区场景中')
        if ((source_yard == 6 and flow in ('load','gate_out','transfer'))
                or (target_yard == 6 and flow in ('unload','gate_in','transfer'))):
            require_rtg06_available(self.stage)
        if vessel and (vessel not in VESSELS or flow not in ('load','unload')):
            raise ValueError('货船选项用于卸船入场或堆场装船')
        candidates=(crane,) if crane else (LEGACY_CRANES[self.engine.sequence%len(LEGACY_CRANES)],)
        if vessel:
            candidates=tuple(name for name in ((crane,) if crane else cranes)
                             if (prim:=crane_prim(self.stage,name)) and
                             prim.GetAttribute('sts:servingVessel').Get()==VESSELS[vessel])
            if not candidates:raise ValueError('所选岸桥不服务该货船')
        first=not self.port_active
        try:
            if first:
                self.hold_port_ships()
                install_fleet(self.stage,self.layer)
            for candidate in candidates:
                try:
                    source,target,path,length=planner.order(flow,source_yard,target_yard,candidate,lane,size_ft)
                except ValueError as error:
                    last_error=error
                else:
                    break
            else:
                raise last_error
        except Exception:
            if first:
                self.release_ship()
                self.clear_scene_layer()
                self.apply_scene()
            raise
        oid=self.engine.submit(flow,request_id,source=source,target=target,size_ft=size_ft,vehicle_id=vehicle_id)
        order=self.engine.orders[oid]
        cargo=self.engine.containers[order['container']]
        order['port']=True
        if any(location.get('vessel')==VESSELS['berth_03'] for location in (source,target)):
            order['dispatch_group']='berth_03'
        if any(location.get('vessel')==VESSELS['berth_04'] for location in (source,target)):
            order['dispatch_group']='berth_04'
        try:
            if size_ft==20:cargo['load_forward_m']=planner.load_forward(size_ft,length)
            if path:
                pickup=ShipPickup(self.stage,self.layer,path,defer_pick=True,size_ft=size_ft,defer_sts=True,
                                  animate_source=False)
                self.pickups[oid]=pickup
                self.ship_bindings[cargo['id']]=pickup
                deck_z=vehicle['deck_z'] if planner.vehicle else (TRAILER_DECK_Z if flow=='load' else YARD_TRUCK_RAIL_Z)
                cargo['carry_height']=deck_z+pickup.height/2
                order['source_prim']=path
            else:
                self.bind_incoming(order,cargo,size_ft)
            self.apply_scene(incremental=True)
        except Exception as exc:
            self.discard_order(oid,exc)
            if first:
                self.clear_scene_layer()
                self.apply_scene()
            raise
        if first:
            self.engine.max_active_trucks=len(YARD_OFFSETS)
        self.port_active=True
        self.engine.event('order_prepared',order=oid,source=source['id'],target=target['id'])
        self.engine.checkpoint()
        return oid

    def discard_order(self,oid,error):
        order=self.engine.orders.pop(oid)
        self.engine.containers.pop(order['container'],None)
        pickup=self.pickups.pop(oid,None)
        if pickup:pickup.close()
        self.ship_bindings.pop(order['container'],None)
        for key in [key for key,owner in self.engine.reserved.items() if owner==oid]:
            self.engine.reserved.pop(key)
        if not self.engine.orders:self.release_ship()
        self.engine.event('order_rejected',order=oid,error=str(error))
        self.engine.checkpoint()

    def submit_order(self,flow,request_id=None,*,source_path=None,container_id=None,vehicle_id=None):
        if self.port_active:raise ValueError('请先复位本轮全港仿真')
        if request_id:
            existing=next((o for o in self.engine.orders.values() if o.get('request_id')==request_id),None)
            if existing:return existing['id']
        oid=self.engine.submit(flow,request_id,container_id=container_id,vehicle_id=vehicle_id)
        try:
            if flow=='unload':self.prepare_ship_order(oid,source_path)
            elif flow=='load':self.prepare_load_order(oid)
            else:self.prepare_ground_order(oid)
            order = self.engine.orders[oid]
            self.engine.event('order_prepared', order=oid, source=order['source']['id'],
                              target=order['target']['id'] if not self.external else None)
            self.engine.checkpoint()
            return oid
        except Exception as exc:
            self.discard_order(oid,exc)
            raise

    def check_scene(self):
        from iecs_scene_checks import inspect_scene
        self.scene_report=inspect_scene(self.stage,list(self.engine.containers.values()),list(self.engine.vehicles.values()))
        return self.scene_report

    def inventory_preview(self):
        if self.port_active:
            moves=[]
            for order in self.engine.orders.values():
                if order['status']!='completed':continue
                locations={key:order[key] for key in ('source','target') if order[key]['kind']=='yard'}
                if locations:moves.append({'order':order['id'],'container':order['container'],**locations})
            return {'mode':'port_simulation','production_write':False,'yard_moves':moves}
        from iecs_inventory import project_inventory
        return project_inventory(PROJECT/'omniverse/data/yard_inventory.live.json',
                                 list(self.engine.orders.values()),list(self.engine.containers.values()))

    def on_update(self,event):
        if self.closed:return
        try:
            import omni.usd
            if omni.usd.get_context().get_stage()!=self.stage:
                self.close();return
            processed=False
            for _ in range(100):
                try:cmd=self.commands.get_nowait()
                except queue.Empty:break
                processed=True
                try:self.process(cmd)
                except Exception as e:
                    self.last_error=str(e);self.engine.event('command_rejected',error=str(e),command=cmd)
            dt=float(event.payload.get('dt',1/60))
            if self.port_active:
                # After a long render stall, move through the remaining route on
                # subsequent frames instead of jumping by the elapsed wall time.
                dt=min(dt,MAX_PORT_SIM_FRAME_DT)
            self.advance(dt,publish_now=processed)
            if self.window and time.monotonic()-self.last_ui>.25:
                self.check_scene();self.publish()
                self.last_ui=time.monotonic();self.render_ui()
        except Exception as e:
            if self.external:self.external.fail(str(e))
            self.last_error=str(e);self.engine.paused=True;self.publish()
            if self.window:self.render_ui()

    def advance(self,dt,*,publish_now=True):
        if self.external:self.external.poll()
        self.engine.tick(dt)
        if not self.external and all(order['status']=='completed' for order in self.engine.orders.values()):
            self.release_crane_motion()
        self.apply_scene(incremental=not self.external)
        if self.external:self.external.observe()
        if self.order_evidence:
            try:
                self.order_evidence.update(self)
            except Exception as exc:
                print(f'[IECS evidence] Recording stopped: {exc}',flush=True)
                self.order_evidence.close()
                self.order_evidence=None
        if publish_now or self.external or time.monotonic()-self.last_publish>=.1:
            self.publish()

    def render_ui(self):
        s=self.cached;orders=s['orders']
        error=self.last_error if self.last_error.isascii() else 'Command rejected. See /state error for details.'
        self.summary.text=f"Time {s['simulation_time']:.1f}s | {s['speed']}x | {'Paused' if s['paused'] else 'Running'} | Completed {sum(o['status']=='completed' for o in orders)}/{len(orders)}\n{error}"
        rows=['Order / Workflow / Vehicle / Step / Wait Reason']
        if not self.scene_report['ok']:rows+=['Scene checks:']+self.scene_report['errors'][:6]
        if self.mixed_pending:rows+=['Next: '+' -> '.join(FLOW_LABELS[f] for f in self.mixed_pending)]
        for o in orders:
            wait=o['wait_reason']
            if wait:
                wait=wait if wait.startswith('Collision wait:') else 'Waiting for Vehicle' if o['status']=='queued' else 'Waiting for Road' if '道路' in wait else 'Waiting for Equipment'
            step='Queued' if o['status']=='queued' else STEP_LABELS[min(o['step'],5)]
            if o.get('source_prim') and o['step'] in (1,3):step=o['step_name']
            rows.append(f"{o['id']}  {FLOW_LABELS[o['flow']]}  {o['vehicle'] or 'Unassigned'}  {step}  {wait}")
        rows+=['','Vehicle / Status / Container']
        rows += [f"{v['id']}  {v['status']}  {v['load'] or 'Empty'}" for v in s['vehicles']]
        rows += ['','Recent Events']
        for event in s['events'][-8:]:
            elapsed=f"  {event['elapsed_s']:.1f}s elapsed, {event['wait_s']:.1f}s waiting" if 'elapsed_s' in event else ''
            rows.append(f"{event['time']:.1f}  {event['kind']}  {event.get('order','')}{elapsed}")
        self.details.text='\n'.join(rows)

    def close(self):
        if self.closed:return
        self.closed=True;self.subscription=None
        if self.order_evidence:self.order_evidence.close()
        if self.external:self.external.close()
        for pickup in self.pickups.values():pickup.close()
        self.release_crane_motion()
        self.release_ship()
        if self.server:self.server.shutdown();self.server.server_close()
        if self.layer.identifier in self.stage.GetSessionLayer().subLayerPaths:
            paths=list(self.stage.GetSessionLayer().subLayerPaths);paths.remove(self.layer.identifier)
            self.stage.GetSessionLayer().subLayerPaths=paths
        if self.window:self.window.visible=False
        self.engine.close()


def start_iecs():
    import omni.usd
    from waigaoqiao_iecs_runtime import survey_layout
    stage=omni.usd.get_context().get_stage()
    if survey_layout(stage):
        from iecs_launch import launch
        return launch(stage=stage)
    old=getattr(builtins,'_iecs_runtime',None)
    if old:old.close()
    if not stage:raise ValueError('请先打开 smart_port.usda')
    runtime=Runtime(stage);builtins._iecs_runtime=runtime
    runtime.render_ui();return runtime


if __name__=='__main__':start_iecs()
