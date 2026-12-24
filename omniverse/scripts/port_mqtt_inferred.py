"""Session-only translucent trucks inferred at an observed crane interchange.

These prims are never telemetry rows, docking candidates, or stock owners.
"""
import math
from dataclasses import dataclass

from pxr import Gf, Sdf, UsdGeom, UsdShade
from port_mqtt_truck_slots import SEATS, crane_task, short_seat, single
from port_mqtt_vehicle_frame import _body, _touch


@dataclass
class Observation:
    stamp: int
    location: tuple
    locked: object
    truck: str
    pose: tuple = ()
    evidence: int = 0
    basis: str = ''


def _direction(roads,x,y,yaw):
    """Use a local lane tangent for the illustration, not a reported heading."""
    from port_mqtt_lanes import CELL
    options = []
    for sx,sy,a,b,length,_,lane,_,_ in roads.cells.get((math.floor(x/CELL),math.floor(y/CELL)),()):
        t = (x-sx)*a+(y-sy)*b
        if not 0<=t<=length:
            continue
        distance = abs((y-sy)*a-(x-sx)*b)
        angle = math.degrees(math.atan2(b,a))%360.
        if distance<2. and abs(math.sin(math.radians(angle-yaw)))<.1:
            options.append((distance,angle))
    return min(options)[1] if options else yaw


def _contact(row,rig,now):
    """Use the raw PLC and a registered crane, never an eased deck pose."""
    from port_mqtt_quay import AXIS,CENTERS,local
    motion = row.get('motion') or {}
    info = row.get('info') or {}
    received = info.get('positionReceived',row.get('timestamp'))
    stamp = (row.get('plc') or {}).get('received')
    if (not rig or row.get('pin') or not row.get('site') or row.get('dockingBay')
            or motion.get('state')!='live' or motion.get('size_ft') not in (20,40,45)
            or motion.get('deck_vehicle') or info.get('positionConflict') or info.get('trackingState')
            or not stamp or not received or not 0<=now*1000-stamp<3000
            or not 0<=now*1000-received<8000
            or any(str(info.get(k))=='1' for k in ('mgRunning','gantryState','moveBayStatus'))):
        return
    c,s = math.cos(math.radians(row['yaw'])),math.sin(math.radians(row['yaw']))
    axes = rig.contact(motion)
    if not axes:
        return
    along,across,rail,_ = axes
    if row['kind']=='rtg':
        if (not row['site'].startswith('Yard_') or not rig.guide
                or abs(motion['trolley_m']-rig.guide[0][0])>1.05):
            return
        across = rig.guide[0][1]
    elif row['site']!='quay' or motion['trolley_m']>14.:
        return
    x,y = row['x']+c*along-s*across,row['y']+s*along+c*across
    if row['kind']=='qc':
        u,v = local(x,y)
        lane = min(CENTERS,key=lambda value:abs(value-v))
        if abs(lane-v)>1.45:
            return
        x,y = u*AXIS[0]-lane*AXIS[1],u*AXIS[1]+lane*AXIS[0]
    return x,y,rail+motion['hoist_m'],stamp


class InferredTrucks:
    def __init__(self,stage,root,library,clearance,ground):
        self.stage,self.root,self.library = stage,root,library
        self.clearance,self.ground = clearance,ground
        self.previous = {}
        self.last_seen = {}
        self.shown = {}
        self.requests = []
        self.material = None

    def _candidate(self,row,rig,vehicles,tasks,now):
        motion = row.get('motion') or {}
        motion.pop('inferred_truck',None)
        key = row['kind']+'/'+row['name']
        raw = (tasks or {}).get(key) or {}
        if motion.get('state')=='live' and motion.get('deck_vehicle'):
            if motion.get('display_size_ft')==20:
                # An occupied lane still needs the crane instruction to
                # resolve front versus rear. Never request an OTK endpoint.
                self.requests.append((raw.get('updated',0),key))
            return
        contact = _contact(row,rig,now)
        if not contact:
            return
        x,y,z,stamp = contact
        item = crane_task(row,tasks,now)
        if z<8.5 and (motion['size_ft']==20 or z<5.8):
            self.requests.append((raw.get('updated',0),key))
        if (not single(item) or item.get('size') not in (None,'',str(motion['size_ft']))
                or (not item and raw.get('state')=='active' and 0<=now-raw.get('updated',0)*.001<12.)):
            return
        if (row.get('lift') or {}).get('count')==2:
            return
        name = item.get('truck','')
        if name and name in vehicles:
            return
        known = self.last_seen.get(name)
        model = item.get('truckModel') or (known[1] if known else 'ITK')
        if model not in SEATS or (model=='OTK' and motion['size_ft']==45):
            return
        center,floor = SEATS[model]
        lift = motion['size_ft']
        if lift==20:
            center,_,_ = short_seat(model,job=item)
        elif lift==45 and model=='ITK':
            center -= .762
        near = abs(z-(self.ground+floor+2.591))<(.85 if known or item.get('truckModel') else 1.05)
        # A box at its working height on the trolley lane merits a bounded
        # task refresh. A queued instruction by itself never draws a truck.
        if not 2.7<=z<8.5:
            return
        candidate = Observation(stamp,(x,y),motion.get('locked'),name)
        old = self.previous.get(key)
        if old and (not 0<=stamp-old.stamp<=3000 or math.dist(old.location,(x,y))>1.25
                    or (old.truck and old.truck!=name)):
            old = None
        yaw = row['yaw']
        if known and abs(math.sin(math.radians(known[2]-yaw)))<.15:
            if math.cos(math.radians(known[2]-yaw))<0:
                yaw = (yaw+180.)%360.
        else:
            yaw = _direction(self.clearance.roads,x,y,yaw)
        angle = math.radians(yaw)
        px,py = x-center*math.cos(angle),y-center*math.sin(angle)
        pose = px,py,yaw
        if self.clearance.overlaps(*pose,*self.clearance.SIZE[model]):
            return
        fresh = old and stamp>old.stamp
        edge = fresh and old.locked is not None and candidate.locked is not None and old.locked!=candidate.locked
        landed = motion.get('landed') is True
        working = (bool(name) or str(row.get('info',{}).get('sosWorkStatus'))=='1'
                   or bool(motion.get('load')) or candidate.locked is True)
        if near and (edge or (landed and fresh and working) or (name and (fresh or landed))):
            candidate.pose = pose
            candidate.evidence = stamp
            candidate.basis = 'locks' if edge else 'task' if name else 'landed'
        elif old and old.pose and 0<=stamp-old.evidence<=6000:
            candidate.pose,candidate.evidence,candidate.basis = old.pose,old.evidence,old.basis
        return candidate,model

    def update(self,rows,rigs,tasks,now):
        self.requests = []
        vehicles = {r['name']:r for r in rows if r['kind']=='vehicle'}
        self.last_seen = {k:v for k,v in self.last_seen.items() if 0<=now-v[0]<90.}
        for name,v in vehicles.items():
            if not v.get('pin') and v.get('info',{}).get('trackingState')!='held':
                self.last_seen[name] = now,v['model'],v['yaw']
        observations,proposals = {},{}
        for row in rows:
            if row['model'] not in ('RTG','QC'):
                continue
            key = row['kind']+'/'+row['name']
            result = self._candidate(row,rigs.get((row['kind'],row['name'])),vehicles,tasks,now)
            if result:
                observation,model = result
                observations[key] = observation
                if observation.pose:
                    proposals[key] = row,model,observation
        self.previous = observations
        self.requests = [key for _,key in sorted(self.requests)]
        active = {}
        for key,(row,model,obs) in proposals.items():
            if obs.truck and sum(other.truck==obs.truck for _,_,other in proposals.values())>1:
                continue
            px,py,yaw = obs.pose
            body = _body(obs.pose,self.clearance.SIZE[model],{})
            # Check both the interpolated pose and the accepted observation.
            # The real model can be easing towards the station already.
            if any(_touch(body,_body((p['x'],p['y'],p['yaw']),self.clearance.SIZE[v['model']],v))
                   for v in vehicles.values() for p in (v,v.get('display'))
                   if p and abs(p['x']-px)<19 and abs(p['y']-py)<19):
                continue
            if any(k!=key and _touch(body,_body(o.pose,self.clearance.SIZE[m],{}))
                   for k,(_,m,o) in proposals.items()):
                continue
            if self.clearance.overlaps(*obs.pose,*self.clearance.SIZE[model]):
                continue
            row['motion']['inferred_truck'] = dict(model=model,basis=obs.basis,received=obs.evidence,
                                                  named=bool(obs.truck))
            active[key] = model,obs.pose
        self.draw(active)

    def draw(self,active):
        for key in self.shown.keys()-active.keys():
            self.stage.RemovePrim(self.path(key))
        for key,(model,pose) in active.items():
            if self.shown.get(key)==(model,pose):
                continue
            path = self.path(key)
            if key in self.shown and self.shown[key][0]!=model:
                self.stage.RemovePrim(path)
            if not self.stage.GetPrimAtPath(path):
                root = UsdGeom.Xform.Define(self.stage,path)
                root.AddTranslateOp()
                root.AddRotateZOp()
                root.GetPrim().CreateAttribute('smartPort:monitorKey',Sdf.ValueTypeNames.String).Set(key)
                root.GetPrim().CreateAttribute('smartPort:inferred',Sdf.ValueTypeNames.Bool).Set(True)
                root.GetPrim().SetDisplayName('推定集卡 · '+key.split('/')[1])
                body = self.stage.DefinePrim(path+'/Illustration')
                body.GetReferences().AddReference(self.library,'/'+model)
                body.SetInstanceable(True)
                if not self.material:
                    self.material = self._glass()
                UsdShade.MaterialBindingAPI.Apply(root.GetPrim()).Bind(
                    self.material,bindingStrength=UsdShade.Tokens.strongerThanDescendants)
            prim = self.stage.GetPrimAtPath(path)
            prim.GetAttribute('xformOp:translate').Set(Gf.Vec3d(pose[0],pose[1],self.ground))
            prim.GetAttribute('xformOp:rotateZ').Set(pose[2])
        self.shown = active
        if not active and self.material:
            self.stage.RemovePrim(self.material.GetPath())
            self.material = None

    def path(self,key):
        return self.root+'/Estimated_'+key.encode().hex()

    def _glass(self):
        path = self.root+'/InferredVehicleMaterial'
        material = UsdShade.Material.Define(self.stage,path)
        shader = UsdShade.Shader.Define(self.stage,path+'/Preview')
        shader.CreateIdAttr('UsdPreviewSurface')
        shader.CreateInput('diffuseColor',Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(.05,.72,.92))
        shader.CreateInput('emissiveColor',Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(.01,.12,.15))
        shader.CreateInput('opacity',Sdf.ValueTypeNames.Float).Set(.32)
        shader.CreateInput('roughness',Sdf.ValueTypeNames.Float).Set(.45)
        material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(),'surface')
        return material
