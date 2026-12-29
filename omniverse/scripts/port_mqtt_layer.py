"""Read-only Waisi telemetry, with session-only, shared CAD instances."""
import asyncio
from collections import Counter
import json
import math
import os
import re
from pathlib import Path
import sys
import time
import traceback

from pxr import Gf, Sdf, Usd, UsdGeom
from waigaoqiao_pavement_font import GLYPHS, lettering, text_width
from port_mqtt_waisi import Survey
from port_mqtt_motion import feedback, GantryRun
from port_mqtt_vehicle_motion import VehicleMotion
from port_mqtt_vehicle_frame import include_load, yard_hit
from port_mqtt_steering import TruckRig, steer_fleet
from port_mqtt_clearance import PortClearance
from port_mqtt_spreader import SpreaderDrive
from port_vessel_catalog import VesselCatalog

ROOT = '/World/ProductionMonitor'
COLORS = {'rtg': (.04, .9, .38), 'qc': (.12, .48, 1.), 'vehicle': (.02, .88, 1.),
          'ship': (.78, .22, 1.)}
UNCERTAIN = (1., .43, .025)
LIBRARY = Path(__file__).resolve().parents[1] / 'scenes/waisi_monitor_cad.usda'
HEIGHT = {'RTG': 22.3, 'QC': 66.}
# Centre X, surface Z and usable width (metres) on the normalized CAD models.
# ITK clears the beacon, OTK fits between the roof ribs,
# and the AIV uses its recessed nose panel between the two deck locks.
ROOF = {'ITK': (6.43, 3.225, 1.42), 'OTK': (7.10, 3.52, 1.64),
        'AIV': (5.08, 1.6502, 1.54)}
# Empty handlers use the RTG feed, but have a cab roof and run on pavement.
# Keep them out of the road-vehicle steering and gantry PLC dispatch tables.
CAB_BADGES = {**ROOF, 'ECH': (-.95, 4.35, 1.30)}
GROUND = {'rtg': .112, 'qc': .105, 'vehicle': .06, 'ship': 0.}
# Keep the reusable geometry only. Position, contact and PLC state expire
# immediately, including when an entire monitor shard drops out together.
_REUSE_SECONDS = 15.


def _yard_type():
    """Use the monitor's exact survey and vehicle dimensions in Kit too."""
    root = Path(__file__).resolve().parents[2]
    for folder in (root/'services',root/'blender'):
        if str(folder) not in sys.path:
            sys.path.append(str(folder))
    from port_yard_clearance import YardClearance
    return YardClearance


def _yard_clearance():
    yard_type = _yard_type()
    from waigaoqiao_iecs import LocalENU
    return yard_type.load(Path(__file__).resolve().parents[2],LocalENU(121.6457,31.3348))


def device_path(row):
    return ROOT + '/' + row['kind'] + '_' + row['name'].encode().hex()


def monitor_key(stage, path):
    """Resolve a hit on a live instance, a child mesh, a name or a warning pin."""
    if path.startswith('/World/ProductionLoads/'):
        root = stage.GetPrimAtPath('/'.join(path.split('/')[:4]))
        if root and root.HasAttribute('smartPort:monitorKey'):
            return root.GetAttribute('smartPort:monitorKey').Get()
        return None
    if not path.startswith(ROOT + '/'):
        return None
    depth = 5 if path.startswith(ROOT + '/Workers/') else 4
    root = stage.GetPrimAtPath('/'.join(path.split('/')[:depth]))
    if root:
        return root.GetAttribute('smartPort:monitorKey').Get()


def quay_numbers(stage, path, name):
    """Mount the number on both outer walls of the QC machinery house."""
    if not name or not all(c in GLYPHS for c in name):
        return
    height = min(2.55, 7.6 / text_width(name, 1.))
    glyphs = list(lettering(name, height))
    # Normalized /QC/Gantry/CAD, wall Z=44.633..48.548 m. The sign backs
    # meet the wall and the two reading axes face opposite directions.
    for side, y, suffix in ((1, -15.7984, 'Front'), (-1, -25.433, 'Back')):
        plate = UsdGeom.Cube.Define(stage, path+'/Plate'+suffix)
        plate.CreateSizeAttr(1.)
        plate.AddTranslateOp().Set(Gf.Vec3d(0, y+side*.025, 46.6))
        plate.AddScaleOp().Set(Gf.Vec3f(8.6, .05, 3.25))
        plate.CreateDisplayColorAttr([(1., .66, .045)])
        points = [(-side*u, y+side*.058, 46.6+v) for quad in glyphs for u,v in quad]
        mesh = UsdGeom.Mesh.Define(stage, path+'/Number'+suffix)
        mesh.CreatePointsAttr(points)
        mesh.CreateFaceVertexCountsAttr([4]*(len(points)//4))
        mesh.CreateFaceVertexIndicesAttr(list(range(len(points))))
        mesh.CreateSubdivisionSchemeAttr('none')
        mesh.CreateDisplayColorPrimvar(UsdGeom.Tokens.uniform).Set([(.012,.019,.033)]*len(glyphs))


def badge(stage, path, row, *, uniform=False):
    """Keep telemetry colour and equipment numbers outside the shared CAD."""
    model, name = row['model'], row['name']
    roof = CAB_BADGES.get(model)
    if roof:
        x, surface, width = roof
        z, depth = surface + .004, .008
    else:
        x, width = 0., 6.
        z, depth = HEIGHT[model] + width * .22, .075
    plate = UsdGeom.Cube.Define(stage, path+'/Status')
    plate.CreateSizeAttr(1.)
    offset = .377 if model=='ITK' else 0.
    plate.AddTranslateOp().Set(Gf.Vec3d(x, offset, z))
    if roof:
        plate.AddRotateZOp().Set(90.)
    plate.AddScaleOp().Set(Gf.Vec3f(width, width*.36, depth))
    # Only the roof stencil is shared. The front plate belongs to the tractor.
    if model == 'OTK':
        name = '0TK'  # The pavement stencil uses a common outline for O and 0.
    if 0 < len(name) <= 6 and all(c in GLYPHS for c in name):
        height = min(.23, 1./len(name)) * width
        points = [(x-v,u+offset,z+.007) if roof else (u,v,z+.05)
                  for quad in lettering(name, height) for u,v in quad]
        ink = (.93,.96,.99) if model in ('ITK','OTK') else (.012,.019,.033)
        def stencil(suffix, vertices):
            label = UsdGeom.Mesh.Define(stage, path+suffix)
            label.CreatePointsAttr(vertices)
            label.CreateFaceVertexCountsAttr([4]*(len(vertices)//4))
            label.CreateFaceVertexIndicesAttr(list(range(len(vertices))))
            label.CreateDoubleSidedAttr(True)
            label.CreateSubdivisionSchemeAttr('none')
            if uniform:
                label.CreateDisplayColorPrimvar(UsdGeom.Tokens.uniform).Set([ink]*(len(vertices)//4))
            else:
                label.CreateDisplayColorPrimvar(UsdGeom.Tokens.constant).Set([ink])
        stencil('/Number',points)
        if model == 'ITK':
            height = min(.147,.586/text_width(name,1.))
            points = [(7.601,u,.769+v) for quad in lettering(name,height) for u,v in quad]
            stencil('/FleetNumber',points)
    return plate.CreateDisplayColorAttr()


def vehicle_marker(stage, path, model):
    """Leave a low, pickable footprint when a second body cannot fit."""
    sizes = _yard_type().SIZE
    length,width = sizes.get(model,sizes['VEHICLE'])
    hx,hy = length*.5+.12,width*.5+.14
    points = []
    # Keep the middle empty so the other vehicle and road paint are visible.
    for sx in (-1,1):
        for sy in (-1,1):
            for x0,x1,y0,y1 in ((hx-1.45,hx,hy-.12,hy),(hx-.12,hx,hy-.72,hy-.12)):
                points.extend((sx*x,sy*y,.105) for x,y in ((x0,y0),(x1,y0),(x1,y1),(x0,y1)))
    mesh = UsdGeom.Mesh.Define(stage,path)
    mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
    mesh.CreateDoubleSidedAttr(True)
    mesh.CreatePointsAttr(points)
    mesh.CreateFaceVertexCountsAttr([4]*8)
    mesh.CreateFaceVertexIndicesAttr(list(range(len(points))))
    mesh.CreateDisplayColorPrimvar(UsdGeom.Tokens.uniform).Set([UNCERTAIN]*8)
    mesh.CreateExtentAttr([(-hx,-hy,.105),(hx,hy,.105)])


def beam_numbers(stage, path, name, narrow=False):
    """Paint the left end of each outward-facing RTG bridge girder."""
    if not name or len(name) > 10 or not all(c in GLYPHS for c in name):
        return
    # Both CAD fascias are at X=+/-3.5, Z=19.17..20.57 m. Reverse the
    # reading axis on the far side, keeping the letters upright and flush.
    height = min(1.06, 4.4 / text_width(name, 1.))
    center = (-11.66 if narrow else -12.0) + text_width(name, height)/2
    glyphs = list(lettering(name, height))
    for side, suffix in ((1, 'Front'), (-1, 'Back')):
        points = [(side*3.512, side*(center+u), 19.87+v) for quad in glyphs for u,v in quad]
        mesh = UsdGeom.Mesh.Define(stage, path+'/BeamNumber'+suffix)
        mesh.CreatePointsAttr(points)
        mesh.CreateFaceVertexCountsAttr([4]*(len(points)//4))
        mesh.CreateFaceVertexIndicesAttr(list(range(len(points))))
        mesh.CreateSubdivisionSchemeAttr('none')
        mesh.CreateDisplayColorPrimvar(UsdGeom.Tokens.uniform).Set([(1., 1., 1.)]*len(glyphs))


def boxes(kind):
    # unit-length vessel line is stretched to the reported berth endpoints
    if kind == 'ship':
        return [(0, 0, 10, 1, 6, 3)]
    if kind == 'vehicle':
        return [(0, 0, 1.65, 13, 2.8, 2.6), (5, 0, 3.5, 3, 2.8, 1.2)]
    span, height, width = (23, 25, 10) if kind == 'rtg' else (32, 53, 24)
    parts = [(x, y, height/2, 2, 2, height)
             for x in (-width/2,width/2) for y in (-span/2,span/2)]
    parts.extend([(0, y, height, width+2, 2, 3) for y in (-span/2,span/2)])
    parts.extend([(x, 0, height+2, 2, span+3, 3) for x in (-width/2,width/2)])
    return parts


def vehicle_planes(viewport):
    """Clip-space side planes expanded 25 m for trailers, headlights and shadows."""
    try:
        # Gf uses row vectors. The four inside tests are w +/- x,y >= 0.
        # Skip depth clipping to err on the side of drawing a vehicle.
        matrix = viewport.world_to_ndc
        w = matrix.GetColumn(3)
        planes = []
        for column in (0, 1):
            v = matrix.GetColumn(column)
            for a,b,c,d in (w+v, w-v):
                length = math.hypot(a,b,c)
                if not length:
                    return ()
                # Signed distances in metres allow larger bounds for cranes.
                planes.append((a/length,b/length,d/length + 25.))
        return planes
    except (AttributeError, RuntimeError, TypeError):
        # No render product during viewport replacement.
        return ()


def vehicle_pixel_scale(viewport):
    """Coefficients for metres per pixel at the near end of a vehicle."""
    try:
        matrix = viewport.world_to_ndc
        x, y, z, _ = matrix.GetColumn(1)
        _, height = viewport.resolution
        # The NDC Y axis spans two units. Allow ten metres towards the
        # lens to cover the full rig when approaching or zooming in.
        a, b, c, d = matrix.GetColumn(3)
        scale = math.hypot(x, y, z) * height * .5
        if scale > 0 and all(map(math.isfinite, (a, b, c, d, scale))):
            return a/scale, b/scale, (d - 10.*math.hypot(a,b,c))/scale
    except (AttributeError, RuntimeError, TypeError, ValueError):
        pass
    return None


class Layer:
    def __init__(self, stage, cad=True, smooth=False, *, fleet_mask=None, high_rate=False):
        self.stage = stage
        self.cad = cad
        self.smooth = smooth
        self.high_rate = high_rate
        self.drives = {}
        self.gantry_runs = {}
        self.stacks = None
        self.trucks = None
        self.lighting = None
        self.inferred = None
        self.work_lanes = None
        self.hidden = {}
        self.objects = {}
        self.moves = Counter()
        self.rigs = {}
        self.steering = {}
        self.static_trucks = set()
        self.deferred = {}
        self.axis_changes = Counter()
        self.qc_edges = {}
        self.failed_rigs = set()
        if stage.GetPrimAtPath(ROOT):
            raise RuntimeError('Monitor layer already present')
        with Usd.EditContext(stage, stage.GetSessionLayer()):
            UsdGeom.Xform.Define(stage, ROOT)
        self.survey = Survey(stage, fleet_mask)
        self.yard = _yard_clearance() if smooth and self.survey.mask else None
        self.clearance = PortClearance(stage,self.yard) if self.yard else None
        if self.clearance:
            self.survey.surface = self.clearance.surface
        self.yard_paint = None
        if self.clearance and self.clearance.medians.lane_ids:
            from port_mqtt_yard_paint import install
            self.yard_paint = install(stage,self.clearance.medians.lane_ids)
        self.travel = VehicleMotion(self.clearance)
        self.vessels = None
        if self.cad and self.survey.mask:
            from port_mqtt_vessels import VesselFleet
            self.vessels = VesselFleet(stage)
        if self.smooth and self.cad and self.survey.mask:
            from port_mqtt_stacks import YardStacks
            from port_mqtt_truck_cargo import TruckDecks
            from port_mqtt_truck_lanes import WorkLanes
            from port_mqtt_inferred import InferredTrucks
            if high_rate:
                from port_mqtt_qc_motion import warm_quay_tools
                try:
                    warm_quay_tools(LIBRARY)
                except Exception:
                    # Keep lazy mounting available for alternate CAD libraries.
                    traceback.print_exc()
            self.stacks = YardStacks(stage, high_rate=high_rate)
            self.clearance.stock = self.stacks
            self.trucks = TruckDecks(self.stacks,GROUND['vehicle'],self.clearance)
            self.work_lanes = WorkLanes(self.survey)
            self.inferred = InferredTrucks(stage,ROOT,LIBRARY.as_posix(),self.clearance,GROUND['vehicle'],
                                           reuse_seconds=_REUSE_SECONDS if high_rate else 0.)
            if stage.GetPrimAtPath('/World/KitDaylight'):
                from port_mqtt_lighting import FleetLighting
                with Usd.EditContext(stage, stage.GetSessionLayer()):
                    self.lighting = FleetLighting(stage)

    def create(self, row):
        kind = row['kind']
        path = device_path(row)
        root = UsdGeom.Xform.Define(self.stage, path)
        ops = root.AddTranslateOp(), root.AddRotateZOp(), root.AddScaleOp()
        model = row['model']
        prim = root.GetPrim()
        prim.SetDisplayName(model+' '+row['name'])
        prim.CreateAttribute('smartPort:deviceId', Sdf.ValueTypeNames.String).Set(row['name'])
        prim.CreateAttribute('smartPort:monitorKey', Sdf.ValueTypeNames.String).Set(kind+'/'+row['name'])
        prim.CreateAttribute('smartPort:equipmentType', Sdf.ValueTypeNames.Token).Set(model)
        colors = []
        parts = boxes(kind)
        if kind == 'ship' and self.vessels:
            parts = []
        elif kind == 'ship' and self.survey.mask:
            parts = [(0, 0, .25, 1, 1, .3)]
        if self.cad and (model in HEIGHT or model in CAB_BADGES):
            body = UsdGeom.Xform.Define(self.stage, path+'/CAD').GetPrim()
            template = row.get('template', model)
            key = kind, row['name']
            if model == 'RTG' and key not in self.failed_rigs:
                try:
                    from port_mqtt_rtg_motion import RtgMotion
                    self.rigs[key] = RtgMotion(body, LIBRARY.as_posix(), '/'+template)
                except Exception:
                    # Remove any partially mounted tool before falling back to static CAD.
                    traceback.print_exc()
                    self.failed_rigs.add(key)
                    self.stage.RemovePrim(path+'/RTGTool')
                    self.stage.RemovePrim(path+'/CAD')
                    body = UsdGeom.Xform.Define(self.stage, path+'/CAD').GetPrim()
            if model == 'RTG':
                beam_numbers(self.stage, path, row['name'], template == 'RTG1C')
            elif model == 'QC':
                quay_numbers(self.stage, path, row['name'])
            else:
                colors.append(badge(self.stage, path, row, uniform=self.smooth))
            if self.trucks and model in ('ITK','OTK') and model not in self.static_trucks:
                try:
                    self.steering[key] = TruckRig(self.stage, path, LIBRARY.as_posix(), model,
                                                  live_locks=self.high_rate)
                except Exception:
                    # A changed CAD hierarchy must not interrupt production monitoring.
                    traceback.print_exc()
                    self.static_trucks.add(model)
                    self.stage.RemovePrim(path+'/Tractor')
                    self.stage.RemovePrim(path+'/LiveDeckLocks')
                    self.stage.RemovePrim(path+'/TrailerFrontAxle')
                    self.stage.RemovePrim(path+'/TrailerRearAxle')
                    self.stage.RemovePrim(path+'/CAD')
                    body = UsdGeom.Xform.Define(self.stage, path+'/CAD').GetPrim()
            if key not in self.steering and (model != 'RTG' or key in self.failed_rigs):
                body.GetReferences().AddReference(LIBRARY.as_posix(), '/'+template)
                if model == 'QC':
                    from port_mqtt_qc_motion import mount_wires
                    mount_wires(body)
                body.SetInstanceable(True)
            if model == 'OTK':
                from port_mqtt_plate import add_plate
                parent = path+'/Tractor' if key in self.steering else path
                add_plate(self.stage,parent+'/LicensePlate',row['name'])
            if self.lighting:
                self.lighting.attach(key, path, model, key in self.steering)
            parts = []
        elif model == 'ECH':
            body = UsdGeom.Xform.Define(self.stage, path+'/CAD').GetPrim()
            asset = LIBRARY.parents[1]/'assets/waisi_ech_light.usdc'
            body.GetReferences().AddReference(asset.as_posix(), '/ECH')
            body.SetInstanceable(True)
            colors.append(badge(self.stage, path, row, uniform=self.smooth))
            parts = []
        elif model == 'UNKNOWN':
            parts = [(0,0,1.6,6,3,3), (2.7,0,5,.6,3,10)]
        for i, (x,y,z,w,d,h) in enumerate(parts):
            cube = UsdGeom.Cube.Define(self.stage, path+'/Part'+str(i))
            cube.CreateSizeAttr(1.)
            cube.AddTranslateOp().Set(Gf.Vec3d(x,y,z))
            cube.AddScaleOp().Set(Gf.Vec3f(w,d,h))
            colors.append(cube.CreateDisplayColorAttr())
        return (*ops, colors, {})

    def apply_motion(self, key, row, now, previous, writes):
        motion = feedback(row, now)
        row.pop('motion', None)
        if motion:
            row['motion'] = motion
        if key in self.failed_rigs:
            if motion:
                motion['state'] = 'error'
            return
        if not self.cad:
            if motion:
                motion['state'] = 'marker'
            return
        drive = motion if motion and motion['state'] == 'ready' else None
        # In the production layer a parked rig is mounted at rest. Only a
        # previously driven rig has a held pose, load or reset to process.
        if not drive and (key not in self.rigs or (self.stacks and key not in self.drives)):
            return
        start = len(writes)
        try:
            if key not in self.rigs:
                from port_mqtt_qc_motion import QCMotion
                self.rigs[key] = QCMotion(self.stage.GetPrimAtPath(device_path(row)+'/CAD'),
                                          high_rate=self.high_rate)
            if drive and self.stacks and key not in self.drives:
                self.drives[key] = SpreaderDrive(self.rigs[key], self.stacks,
                                                self.vessels if row['model']=='QC' else None,
                                                self.trucks)
            if motion is None and key in self.drives and self.drives[key].hold(row, now):
                return
            qc = self.rigs[key] if drive and row['model']=='QC' else None
            if qc:
                old_lock = qc.locked if qc.axes is not None else None
                start_qc = time.perf_counter()
            active = (self.drives[key].accept(row, drive, now, writes) if key in self.drives
                      else self.rigs[key].update(drive))
            if active and qc and old_lock is not None and qc.locked!=old_lock:
                self.qc_edges[key[1]] = dict(at=now, locked=qc.locked,
                    handling_ms=round((time.perf_counter()-start_qc)*1000,3))
            if drive and row.get('motion') is motion:
                motion['state'] = 'live' if active else 'limits'
                before = previous.get('motion') or {}
                if active and before.get('state') == 'live':
                    for axis in ('trolley_m', 'hoist_m', 'locked'):
                        if (motion[axis] is not None and before[axis] is not None
                                and motion[axis] != before[axis]):
                            self.axis_changes[row['model']+'_'+axis] += 1
        except Exception:
            # A missing or incompatible CAD part must not stop the fleet.
            del writes[start:]
            traceback.print_exc()
            self.failed_rigs.add(key)
            self.remove(key)
            self.objects[key] = self.create(row)
            if motion:
                motion['state'] = 'error'

    def _plan_gantries(self, rows, now):
        runs = {}
        for row in rows:
            if row['model'] != 'RTG':
                continue
            key = row['kind'], row['name']
            if key not in self.objects or key in self.hidden:
                continue
            previous = self.objects[key][-1]
            prior = self.gantry_runs.get(key)
            run = GantryRun.plan(previous, row, now, prior[0] if prior else None)
            if run:
                runs[key] = run, row
                row['_gantry_from'] = previous['x'], previous['y']
        self.gantry_runs = runs

    def suspend_fleet(self, now):
        """Use the normal dropout path once; no interpolation across a replay."""
        self.gantry_runs.clear()
        self.survey.gantries.clear()
        self.deferred.clear()
        self.apply([], now)

    def animate(self, now, planes=(), focus='', pixel_scale=None):
        """Use the same display pose for the model and the follow camera."""
        writes = []
        self.deferred_tools = 0
        finished = []
        for key, (run, row) in self.gantry_runs.items():
            x, y = run.sample(now)
            pos, _, _, _, prev = self.objects[key]
            row['x'] = prev['x'] = x
            row['y'] = prev['y'] = y
            writes.append((pos, Gf.Vec3d(x, y, GROUND['rtg'])))
            if (x, y) == run.target:
                finished.append(key)
        gantry_writes = len(writes)
        for key, drive in list(self.drives.items()):
            if drive.moving or (key in self.gantry_runs and drive.row is not None):
                start = len(writes)
                try:
                    # Vehicle planes already include 25 m. Allow 45 m for
                    # a yard crane and 160 m for the full waterside reach.
                    row = drive.row
                    extra = 135. if drive.quay else 20.
                    following = focus == '/'.join(key)
                    outside = (planes and not following and
                               any(a*row['x']+b*row['y']+d < -extra for a,b,d in planes))
                    drive.step(now, writes, defer_geometry=outside,
                               pixel_scale=None if following or outside else pixel_scale)
                    self.deferred_tools += drive.pending_draw is not None
                except Exception:
                    del writes[start:]
                    traceback.print_exc()
                    self.failed_rigs.add(key)
                    drive.reset()
                    self.rigs[key].update(None)
        for key in finished:
            del self.gantry_runs[key]
        self.tool_writes = len(writes) - gantry_writes
        if not self.travel and not writes:
            return
        # Resolve references and geometry before entering the change block.
        # Send one USD change notice for the fleet instead of one per axis.
        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()), Sdf.ChangeBlock():
            for attr, value in writes:
                attr.Set(value)
            self._write_vehicles(self.travel.step(now), planes, focus, now, pixel_scale)
            if self.steering:
                steer_fleet(self.steering,self.objects,self.hidden,now,self.clearance,
                            deferred=self.deferred)

    def _write_vehicles(self, poses, planes=(), focus='', now=0., pixel_scale=None):
        for key, row, x, y, yaw in poses:
            pos, rot, _, _, prev = self.objects[key]
            pending = self.deferred.get(key)
            moving = self.travel.moving(key) and focus != 'vehicle/'+key[1]
            outside = moving and planes and any(a*x + b*y + d < 0. for a,b,d in planes)
            before = pending[1:] if pending else (prev['x'],prev['y'],prev['yaw'])
            mpp = pixel_scale[0]*x + pixel_scale[1]*y + pixel_scale[2] if moving and pixel_scale else 0.
            rig = self.steering.get(key)
            if rig:
                # At eight pixels per metre the tyre mark is under one pixel.
                rig.defer_roll = bool(outside or mpp > .125)
            # In a wide shot, accumulate subpixel translations against the
            # last *published* pose. Never defer a visible turn or a stop.
            tiny = (mpp > .25 and yaw == before[2] and (not rig or not rig.motion.angles[0])
                    and math.hypot(x-before[0], y-before[1]) < .35*mpp)
            if (outside or tiny) and (not pending or now < pending[0]):
                if not pending:
                    # Stagger distant trucks over the 200 ms telemetry period
                    # instead of flushing every cab and wheel on the same frame.
                    offset = (hash(key) % 20) * .01
                    due = (math.floor((now-offset)*5.)+1)*.2 + offset
                    self.deferred[key] = due, prev['x'], prev['y'], prev['yaw']
            else:
                if (x,y) != before[:2]:
                    pos.Set(Gf.Vec3d(x, y, GROUND['vehicle']))
                if yaw != before[2]:
                    rot.Set(yaw)
                self.deferred.pop(key, None)
            row['x'] = prev['x'] = x
            row['y'] = prev['y'] = y
            row['yaw'] = prev['yaw'] = yaw

    def apply(self, rows, now=None, tasks=None, *, camera_path=None):
        now = time.time() if now is None else now
        # The monitor keeps rejected fixes for inspection, but all consumers
        # of the rendered fleet (including suspended loads) see an expired QC.
        rows = [r for r in rows if not (r['model']=='QC' and r.get('offSurface'))]
        self.qc_edges.clear()
        seen = set()
        writes = []
        if self.vessels:
            self.vessels.align(rows, self.rigs, now)
            # Build this tick's deck index before its cranes, regardless of
            # the order in which the MQTT device records arrived.
            from port_mqtt_qc_cargo import attach_hints
            attach_hints(rows, now)
            rows = sorted(rows, key=lambda r: {'ship':0,'vehicle':2}.get(r['kind'],1))
        if self.trucks:
            self.work_lanes.apply(rows,tasks,now)
        if self.smooth:
            self._plan_gantries(rows, now)
        if self.clearance:
            self.clearance.protect(rows,now)
        if self.trucks:
            self.trucks.begin(rows,now,tasks)
        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
            for row in rows:
                kind = row['kind']
                key = kind, row['name']
                if key in self.gantry_runs:
                    row['x'], row['y'] = row.pop('_gantry_from')
                if kind=='vehicle' and self.yard and not row.get('pin'):
                    if self.trucks:
                        include_load(row,self.yard.SIZE[row['model']],self.trucks.visible_load(row))
                    # Verify the final pose after both task and deck alignment.
                    if yard_hit(self.clearance,row,(row['x'],row['y'],row['yaw'])):
                        reason = self.clearance.reason(row['x'],row['y'],row['yaw'],*self.yard.SIZE[row['model']])
                        row.update(pin=True,pinReason=reason or 'overhang')
                        if reason=='yard':
                            row['yardGuard']='blocked'
                        if reason=='water' or not reason:
                            row['offSurface']=True
                    elif row.get('work_lane') and row.get('yardGuard')=='blocked':
                        row.pop('yardGuard')
                seen.add(key)
                if key in self.objects and any(self.objects[key][-1].get(k) != row.get(k)
                                               for k in ('model', 'template')):
                    self.remove(key)
                if key not in self.objects:
                    self.objects[key] = self.create(row)
                pos, rot, scale, colors, prev = self.objects[key]
                if kind == 'ship' and self.vessels:
                    self.vessels.sync(str(pos.GetAttr().GetPrim().GetPath()), row)
                restored = key in self.hidden
                if restored:
                    self.hidden.pop(key)
                    if kind in ('rtg', 'qc'):
                        prev.pop('motion', None)
                if prev and math.hypot(row['x']-prev['x'],row['y']-prev['y']) > .05:
                    self.moves[kind] += 1
                if self.smooth and kind == 'vehicle':
                    if self.trucks:
                        if not (self.high_rate and row.get('pin')):
                            self.trucks.render(row,pos.GetAttr().GetPrim())
                        if ((row.get('deck_alignment') and not row['deck_alignment'].get('departing'))
                                or (row.get('work_lane') and not prev.get('work_lane'))
                                or (row.get('inlandFix') and not prev.get('inlandFix'))
                                or row.get('_longitudinal')!=prev.get('_longitudinal')):
                            self.travel.pop(key,None)
                    self.travel.push(key, row, prev, now)
                    if key in self.steering and not self.travel.moving(key):
                        self.steering[key].defer_roll = False
                # A continuous offscreen run already has an independent USD
                # deadline. Jumps, stops and reappearances publish immediately.
                dirty = restored or (key in self.deferred and (
                    not camera_path or not self.travel.moving(key)))
                if dirty:
                    self.deferred.pop(key, None)
                if not dirty and row == prev and row['model'] not in HEIGHT:
                    continue
                if row['model'] in HEIGHT:
                    self.apply_motion(key, row, now, prev, writes)
                    pos, rot, scale, colors, prev = self.objects[key]
                    if kind=='qc' and self.clearance and key in self.drives:
                        drive = self.drives[key]
                        target = drive.quay.target
                        if drive.quay.station:
                            self.clearance.reserve_quay_alignment(row,drive.quay.station[2])
                        if target and drive.rig.axes:
                            angle = math.radians(row['yaw'])
                            offset = ((target['x']-row['x'])*math.cos(angle)
                                      +(target['y']-row['y'])*math.sin(angle)-drive.rig.contact_x)
                            self.clearance.reserve_quay_alignment(row,offset)
                if restored or bool(row.get('offSurface'))!=bool(prev.get('offSurface')):
                    visibility = UsdGeom.Imageable(pos.GetAttr().GetPrim()).GetVisibilityAttr()
                    writes.append((visibility, 'invisible' if row.get('offSurface') else 'inherited'))
                if dirty or (prev.get('x'),prev.get('y')) != (row['x'],row['y']):
                    ground = GROUND['vehicle'] if row['model']=='ECH' else GROUND[kind]
                    writes.append((pos, Gf.Vec3d(row['x'], row['y'], ground)))
                if dirty or prev.get('yaw') != row['yaw']:
                    writes.append((rot, row['yaw']))
                if bool(row.get('pin')) != bool(prev.get('pin')):
                    prim = pos.GetAttr().GetPrim()
                    hide = bool(row.get('pin'))
                    reuse = self.high_rate and kind == 'vehicle'
                    for child in prim.GetChildren():
                        if reuse:
                            hidden = hide != (child.GetName() == 'Conflict')
                            writes.append((UsdGeom.Imageable(child).GetVisibilityAttr(),
                                           'invisible' if hidden else 'inherited'))
                        else:
                            UsdGeom.Imageable(child).CreateVisibilityAttr().Set('invisible' if hide else 'inherited')
                    if row.get('pin') and kind=='vehicle':
                        if not prim.GetChild('Conflict'):
                            vehicle_marker(self.stage,prim.GetPath().AppendChild('Conflict'),row['model'])
                    elif row.get('pin'):
                        pin = UsdGeom.Cone.Define(self.stage, prim.GetPath().AppendChild('Conflict'))
                        pin.CreateRadiusAttr(.85)
                        pin.CreateHeightAttr(2.)
                        pin.CreateDisplayColorAttr([UNCERTAIN])
                        if row['model'] == 'RTG':
                            pin.AddTranslateOp().Set(Gf.Vec3d(0,0,21.6))
                            pin.AddRotateXOp().Set(180.)
                            badge(self.stage, str(prim.GetPath()), row, uniform=self.smooth).Set([Gf.Vec3f(*UNCERTAIN)])
                        else:
                            pin.AddTranslateOp().Set(Gf.Vec3d(0,0,4.8))
                    elif not reuse and prim.GetChild('Conflict'):
                        self.stage.RemovePrim(prim.GetPath().AppendChild('Conflict'))
                        if row['model'] == 'RTG':
                            for child in ('Number', 'Status'):
                                self.stage.RemovePrim(prim.GetPath().AppendChild(child))
                if kind == 'ship' and not self.vessels and row['length'] != prev.get('length'):
                    writes.append((scale, Gf.Vec3f(row['length'], 1, 1)))
                if row['good'] != prev.get('good'):
                    tint = COLORS[kind] if row['good'] else UNCERTAIN
                    if row['model'] in ('ITK','OTK'):
                        tint = (.024,.16,.23) if row['good'] else (.58,.145,.018)
                    for color in colors:
                        writes.append((color, [Gf.Vec3f(*tint)]))
                prev.clear()
                prev.update(row)
            for key in self.objects.keys() - seen:
                # Rebuilding a whole shard of articulated cranes in one frame
                # also churns Hydra's shared instancers. Hide the roots in the
                # same value batch as the other poses, without keeping a load.
                keep = self.smooth and key[0] in ('vehicle', 'rtg', 'qc')
                if self.high_rate and key[0] == 'ship' and self.vessels:
                    keep = key in self.hidden or self.vessels.hide_idle(
                        self.objects[key][0].GetAttr().GetPrim().GetPath())
                if keep:
                    if key not in self.hidden:
                        root = self.objects[key][0].GetAttr().GetPrim()
                        writes.append((UsdGeom.Imageable(root).GetVisibilityAttr(), 'invisible'))
                        self.hidden[key] = now
                        self.deferred.pop(key, None)
                        self.travel.pop(key, None)
                        drive = self.drives.pop(key, None)
                        if drive:
                            drive.reset()
                            self.rigs[key].update(None, writes)
                    if now-self.hidden[key] < _REUSE_SECONDS:
                        continue
                self.remove(key)

            # Flush value edits together only after all prim creation,
            # removal, variant selection and scene queries are complete.
            if writes or self.travel or self.steering:
                with Sdf.ChangeBlock():
                    for attr, value in writes:
                        attr.Set(value)
                    self._write_vehicles(self.travel.settle())
                    steer_fleet(self.steering,self.objects,self.hidden,now,self.clearance,
                                snapshot=True,deferred=self.deferred)
            if self.inferred:
                self.inferred.update(rows,self.rigs,tasks,now)
            if self.lighting:
                self.lighting.update(self.objects, camera_path)
        if self.vessels:
            self.vessels.update_water()

    def remove(self, key):
        self.gantry_runs.pop(key, None)
        self.deferred.pop(key, None)
        self.hidden.pop(key, None)
        if key[0]=='vehicle' and self.trucks:
            self.trucks.forget(key[1])
            self.work_lanes.stops.pop(key[1],None)
        self.travel.pop(key, None)
        if key in self.drives:
            self.drives.pop(key).reset()
        self.rigs.pop(key, None)
        self.steering.pop(key, None)
        if self.lighting:
            self.lighting.beams.pop(key, None)
        path = self.objects.pop(key)[0].GetAttr().GetPrim().GetPath()
        if key[0] == 'ship' and self.vessels:
            self.vessels.forget(path)
        self.stage.RemovePrim(path)

    def close(self):
        self.drives.clear()
        if self.yard_paint:
            self.yard_paint.close()
        if self.stacks:
            self.stacks.close()
        if self.vessels:
            self.vessels.close()
        self.rigs.clear()
        self.steering.clear()
        self.survey.close()
        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
            self.stage.RemovePrim(ROOT)
            if self.lighting:
                self.lighting.close()


def _stock_plates(data):
    """Read only this snapshot's short-lived mapping. Never add names to status()."""
    name, size = data.get('plates'), data.get('plateBytes')
    if (not isinstance(name, str) or not re.fullmatch(r'spyard_[0-9a-f]{32}', name)
            or type(size) is not int or not 0 < size <= 1024*1024):
        return
    from multiprocessing.shared_memory import SharedMemory
    try:
        memory = SharedMemory(name=name)
        try:
            numbers = json.loads(bytes(memory.buf[:size]))
        finally:
            memory.close()
    except (OSError, ValueError):
        return
    if isinstance(numbers, dict):
        owners = numbers.get('owners')
        for row in data['rows']:
            number = numbers.get(row.get('id'))
            if isinstance(number, str) and re.fullmatch('[A-Z]{4}[0-9]{7}', number):
                row['number'] = number
                owner = owners.get(row.get('id')) if isinstance(owners, dict) else None
                if isinstance(owner, str) and 0 < len(owner) <= 32:
                    row['ownerCode'] = owner


class YardCatalog:
    """Apply at most one new layout per snapshot; never perform network I/O in Kit."""
    def __init__(self, folder, stacks):
        self.folder = folder
        self.stacks = stacks
        self.layouts = {}
        self.summary = {}

    def update(self, yards):
        self.summary = {}
        pending = None
        for block, entry in yards.items():
            if not re.fullmatch(r'[A-Za-z0-9_-]{1,16}', block):
                continue
            self.summary[block] = dict(entry)
            loaded = self.layouts.get(block, {})
            if entry.get('updated') and loaded.get('updated') != entry['updated']:
                if pending is None:
                    pending = block
            elif loaded:
                self.summary[block]['mapped'] = loaded.get('mapped')
        if pending is None:
            return
        block = pending
        entry = self.summary[block]
        try:
            data = json.loads((self.folder/f'yard_{block}.json').read_bytes())
            if data['block'] != block or data['updated'] != entry['updated']:
                return
            bays = {}
            for r in data['rows']:
                bays.setdefault(r['bay'], {}).setdefault(r['row'], []).append(r['level'])
            if self.stacks:
                _stock_plates(data)
            count = self.stacks.sync(block, data['rows']) if self.stacks else None
            self.layouts[block] = dict(updated=data['updated'], mapped=count, bays=bays)
            entry['mapped'] = count
        except Exception:
            # One malformed block must not stop the cameras or PLC loop.
            traceback.print_exc()
            self.layouts[block] = dict(updated=entry['updated'], mapped=None, error=True)


def _close_optional(controller):
    if controller is not None:
        try:
            controller.close()
        except Exception:
            traceback.print_exc()


async def follow(context, folder, target_fps=30, *, fleet_mask=None):
    import omni.kit.app
    from omni.services.core import main
    from omni.kit.viewport.utility import get_active_viewport
    from port_mqtt_view import MonitorView, capture_views
    from port_mqtt_snapshot import SnapshotReader
    from port_mqtt_workers import WorkerLayer
    from port_mqtt_fences import FenceLayer
    server = main.get_app()
    view = capture = roam = lod = None
    next_hud_attempt = 0.
    folder = Path(folder)
    stage = context.get_stage()
    layer = None
    last = 0
    app = omni.kit.app.get_app()
    initial_focus = os.environ.get('SMARTPORT_MONITOR_FOCUS', '')
    reader = SnapshotReader(folder)
    snap, rows = {}, []
    next_frame = 0
    previous_tick = None
    period = 1. / target_fps
    timings = Counter()
    intervals = []
    wheel_phases = {}
    last_qc_edges = {}
    pending_qc_edges = ()
    isolated = resuming = False
    try:
        reader.start()
        layer = Layer(stage, cad=os.environ.get('SMARTPORT_MONITOR_CAD') == '1', smooth=True,
                      fleet_mask=fleet_mask, high_rate=target_fps >= 60)
        catalog = YardCatalog(folder, layer.stacks)
        workers = WorkerLayer(stage, ROOT, layer.clearance.surface if layer.clearance else None)
        fences = FenceLayer(stage, ROOT)
        vessels = VesselCatalog(folder)
        viewport = get_active_viewport()
        if viewport:
            if stage.GetRootLayer().identifier.endswith('waisi_monitor.usda'):
                viewport.camera_path = '/World/Port_Overview'
            view = MonitorView(stage, viewport, layer.clearance)
            view.stacks = layer.stacks
            if view.stacks and view.stacks.yards:
                view.show_overview()
            view.report_folder = None
            view.worker_layer = workers
            if (Path(stage.GetRootLayer().realPath).name.casefold() == 'waisi.usda'
                    and layer.clearance and layer.stacks and os.environ.get('SMARTPORT_MONITOR_CAD') == '1'):
                # Optional camera and detail controllers must never stop live poses.
                try:
                    from port_roam import PortRoam
                    view.roam = roam = PortRoam(view, layer)
                except Exception:
                    traceback.print_exc()
                # Keep the experimental material/prototype switches opt-in
                # until RTX soak tests cover weather changes on this GPU.
                if os.environ.get('SMARTPORT_MONITOR_LOD') == '1' and not (folder/'disable-lod').exists():
                    try:
                        from port_mqtt_lod import PortLod
                        lod = PortLod(stage)
                        lod.prepare(layer)
                    except Exception:
                        traceback.print_exc()
                        _close_optional(lod)
                        lod = None
            server.state.port_monitor = view
            if os.environ.get('SMARTPORT_MONITOR_CAPTURE') == '1':
                capture = asyncio.ensure_future(capture_views(
                    view, folder, os.environ.get('SMARTPORT_MONITOR_CAPTURE_RTG', '')))
        while context.get_stage() == stage:
            await app.next_update_async()
            if reader.stopped:
                break
            clock = time.perf_counter()
            if previous_tick is not None:
                interval = (clock-previous_tick)*1000
                # Associate each effective load change with the update
                # interval that included it, even across a report boundary.
                for name,event in pending_qc_edges:
                    last_qc_edges[name] = dict(event,frame_ms=round(interval,2))
                pending_qc_edges = ()
                intervals.append(interval)
                timings['peak_frame_ms'] = max(timings['peak_frame_ms'], interval)
                if interval > 50.:
                    timings['slow_frames'] += 1
            previous_tick = clock
            if clock + .001 < next_frame:
                continue
            # Keep the stream's cadence through small variations in Kit
            # update times. Never run a burst of catch-up poses after a stall.
            next_frame = max(next_frame + period, clock + .5*period) if next_frame else clock + period
            now = time.time()
            # Handle stop/seek/lease expiry even when the live world is parked.
            if view:
                try:
                    view.replay.tick()
                except Exception:
                    traceback.print_exc()
                    view.replay.release()
            if view and view.replay.active:
                if not isolated:
                    isolated = True
                    reader.pause()
                    view.arrival.close()
                    layer.suspend_fleet(now)
                    fences.suspend()
                    workers.update(None,now,False)
                    view.history.interrupt()
                    view.inspected.clear()
                    intervals.clear()
                    timings.clear()
                    wheel_phases.clear()
                    last = 0.
                if view.hud:
                    try:
                        view.hud.update(view,now)
                    except Exception:
                        traceback.print_exc()
                        _close_optional(view.hud)
                        view.hud = None
                if now-last >= 1:
                    # The adapter watches this heartbeat. No live task or
                    # cargo queries, fleet statistics, LOD or scene sampling.
                    report = dict(updated=now,link='replay',replay=view.replay.summary(),
                                  stage=Path(stage.GetRootLayer().realPath).name,
                                  task_requests=[],cargo_request=None)
                    (folder/'kit.json').write_text(json.dumps(report),encoding='utf8')
                    intervals.clear()
                    last = now
                continue
            if isolated:
                isolated = False
                reader.resume()
                resuming = True
                rows = []
                previous_tick = None
                intervals.clear()
                timings.clear()
                last = 0.
            # Never feed the last pre-replay poses back into time-series history.
            update = reader.poll(clock,now,False) if resuming else None
            if resuming and update is None:
                continue
            resuming = False
            planes = vehicle_planes(viewport) if target_fps >= 60 and view and not view.pending else ()
            focus = (roam.focus if roam else '') or (view.focus if view else '')
            layer.animate(now, planes, focus,
                          vehicle_pixel_scale(viewport) if planes else None)
            timings['deferred_poses'] += len(layer.deferred)
            timings['deferred_tools'] += layer.deferred_tools
            timings['gantry_steps'] += len(layer.gantry_runs)
            timings['tool_writes'] += layer.tool_writes
            timings['steps'] += 1
            end_pose = time.perf_counter()
            timings['pose_ms'] += (end_pose-clock)*1000
            now = time.time()
            if update is None:
                update = reader.poll(clock, now, bool(rows))
            if update is not None:
                snap, fresh, read_ms = update
                timings['read_ms'] += read_ms
                timings['reader_background'] = 1
                start_survey = time.perf_counter()
                catalog.update(snap.get('yards', {}) if fresh else {})
                rows = [layer.survey.register(r.copy(), clock, stock=layer.stacks, sample_time=now)
                        for r in snap.get('devices', [])] if fresh else []
                if layer.vessels:
                    vessels.update(rows, now, allow_hold=fresh and snap.get('link') == 'subscribed',
                                   vessel_status=snap.get('vesselStatus'))
                    if view:
                        layer.vessels.plan_mode = view.plan_mode
                start_apply = time.perf_counter()
                timings['survey_ms'] += (start_apply-start_survey)*1000
                layer.apply(rows, now, snap.get('deviceTasks') if fresh else None,
                            camera_path=viewport.camera_path if viewport else None)
                pending_qc_edges = tuple(layer.qc_edges.items())
                workers.update(snap.get('workers'), now, fresh)
                timings['snapshots'] += 1
                timings['apply_ms'] += (time.perf_counter()-start_apply)*1000
                if view:
                    view.yards, view.layouts = catalog.summary, catalog.layouts
                    view.device_tasks = snap.get('deviceTasks') if fresh else None
                    view.qc_roster = snap.get('qcRoster', {}) if fresh else {}
                    view.rtg_roster = snap.get('rtgRoster', []) if fresh else []
                    view.report_folder = folder if fresh and snap.get('agentReports') else None
                    view.workers = workers.summary
                    view.update(rows, snap.get('link') if rows else 'waiting',
                                snap.get('streams', {}) if fresh else {}, snap.get('broker', ''),
                                snap.get('yard') if fresh else None,
                                vehicle_roster=snap.get('vehicleRoster') if fresh else None)
                    if initial_focus and rows:
                        if not view.focus and not view.pending:
                            view.select(initial_focus)
                        initial_focus = ''
            elif view and (view.focus or view.pending):
                view.tick()
            fences.tick(snap,now,view is None or view.show_fences,
                        camera_path=viewport.camera_path if viewport else None)
            if view:
                view.fences = fences.summary
            if roam:
                start = time.perf_counter()
                try:
                    roam.tick()
                except Exception:
                    traceback.print_exc()
                    _close_optional(roam)
                    view.roam = roam = None
                timings['roam_ms'] += (time.perf_counter()-start)*1000
            if view:
                try:
                    view.arrival.tick()
                except Exception:
                    traceback.print_exc()
                    view.arrival.close()
                try:
                    view.update_bay_view()
                except Exception:
                    traceback.print_exc()
                if not view.hud and clock >= next_hud_attempt:
                    next_hud_attempt = clock + 10.
                    try:
                        from omni.kit.viewport.utility import get_active_viewport_window
                        from port_mqtt_hud import ViewportLabels
                        window = get_active_viewport_window()
                        if window:
                            view.hud = ViewportLabels(window.get_frame('smartport.waisi.labels'))
                    except Exception:
                        traceback.print_exc()
                if view.hud:
                    try:
                        view.hud.update(view, now)
                    except Exception:
                        traceback.print_exc()
                        _close_optional(view.hud)
                        view.hud = None
                try:
                    view.history.sample(view.rows, now, view.device_tasks)
                except Exception:
                    traceback.print_exc()
            if lod:
                start = time.perf_counter()
                try:
                    lod.update(viewport, layer, (roam.focus if roam else '') or view.focus, clock)
                except Exception:
                    traceback.print_exc()
                    _close_optional(lod)
                    lod = None
                timings['lod_ms'] += (time.perf_counter()-start)*1000
            timings['peak_update_ms'] = max(timings['peak_update_ms'], (time.perf_counter()-clock)*1000)
            if now-last >= 1:
                dlss = None
                if intervals:
                    timings['frames'] = len(intervals)
                    timings['frame_ms'] = sum(intervals)/len(intervals)
                    timings['p95_frame_ms'] = sorted(intervals)[math.ceil(.95*len(intervals))-1]
                    intervals.clear()
                if view:
                    view.fps = round(float(getattr(viewport, 'fps', 0) or 0), 1)
                    view.p95_ms = round(timings['p95_frame_ms'], 1)
                    path = viewport.render_product_path
                    product = stage.GetPrimAtPath(path) if path else None
                    if product:
                        dlss = product.GetAttribute('omni:rtx:post:dlss:execMode').Get()
                requests = view.task_requests(now) if view else []
                if layer.work_lanes:
                    requests = layer.work_lanes.task_requests(requests)
                if layer.inferred:
                    requests = (requests+[k for k in layer.inferred.requests if k not in requests][:2])[:8]
                cargo_request = layer.trucks.cargo_request(requests,now) if layer.trucks and view and view.device_tasks is not None else None
                if cargo_request:
                    requests.append(cargo_request)
                phases = {key:tuple(rig.cad.phase) for key,rig in layer.steering.items() if key not in layer.hidden}
                rolling = sum(key in wheel_phases and wheel_phases[key]!=phase for key,phase in phases.items())
                wheel_phases = phases
                report = dict(updated=now, block=snap.get('yardMode') or (snap.get('yard') or {}).get('block'), link=snap.get('link'), batches=snap.get('batches'),
                              viewport_fps=view.fps if view else None, target_fps=target_fps, dlss=dlss,
                              interpolated=len(layer.travel),
                              lighting=layer.lighting.summary(rows) if layer.lighting else None,
                              lane_corrections=Counter(r['laneCorrection']['kind'] for r in rows if r.get('laneCorrection')),
                              closed_yard_lanes=len(layer.clearance.medians.lane_ids) if layer.clearance else 0,
                              pole_strips=Counter(r['poleStrip']['kind'] for r in rows if r.get('poleStrip')),
                              articulated_trucks=len(phases), rolling_trucks=rolling,
                              static_truck_models=sorted(layer.static_trucks),
                              task_requests=requests, cargo_request=cargo_request,
                              inferred_trucks={r['name']:r['motion']['inferred_truck'] for r in rows
                                               if r.get('motion',{}).get('inferred_truck')},
                              vehicle_guards=Counter(r.get('obstacleGuard',{}).get('reason') or r.get('pinReason')
                                                     for r in rows if r['kind']=='vehicle' and
                                                     (r.get('obstacleGuard') or r.get('pinReason'))),
                              vehicle_filters=Counter(r['pathFilter'] for r in rows if r.get('pathFilter')),
                              work_lanes={r['name']:r['work_lane'] for r in rows if r.get('work_lane')},
                              yards=catalog.summary, vessels=vessels.summary(rows),
                              carries=Counter(r['motion']['load'] for r in rows if r.get('motion',{}).get('load')),
                              truck_loads={r['name']:r['deck_load'] for r in rows if r.get('deck_load')},
                              qc_spreaders={r['name']:{k:r['motion'].get(k) for k in (
                                  'state','hold_reason','size_ft','display_size_ft','locked','landed','load','load_count',
                                  'load_ship','load_slots','display_z','constrained','deck_contact','hatch_ship','last_release',
                                  'contact_x','contact_y','alignment','deck_vehicle','deck_shift','deck_lane','deck_basis',
                                  'deck_residual_m','deck_height_offset_m','deck_slot','deck_slot_source','bridge_guard','bay_guide')}
                                  for r in rows if r['model']=='QC' and r.get('motion')},
                              rtg_spreaders={r['name']:{k:r['motion'].get(k) for k in (
                                  'state','display_size_ft','locked','landed','load','load_origin','display_z',
                                  'aligned_row','travel','yard_release','deck_vehicle','deck_shift','deck_slot','deck_slot_source')}
                                  for r in rows if r['model']=='RTG' and r.get('motion')},
                              constrained=sum(bool(r.get('motion',{}).get('constrained')) for r in rows),
                              timings={k:round(v, 2) for k,v in timings.items()},
                              broker=snap.get('broker'), streams=snap.get('streams'),
                              positions=Counter('held' if r['info'].get('trackingState') == 'held'
                                                else r['info']['positionSource'] for r in rows
                                                if r.get('info', {}).get('positionSource')),
                              registered=Counter(r['model'] for r in rows if 'site' in r), lanes=snap.get('lanes'),
                              qc_rejected={r['name']:dict(reason=r['issue'],overrun=r['railOverrun'],
                                           offset=r['railOffset'],hidden=r['offSurface'])
                                           for r in rows if r['model']=='QC' and 'railOverrun' in r},
                              viewport_labels=len(view.hud.hits) if view and view.hud else None,
                              rtg_markers=Counter(r['issue'] for r in rows if r.get('issue')),
                              rtg_poses={r['name']:dict(x=round(r['x'],3), y=round(r['y'],3),
                                  site=r['site'], source=r['info']['positionSource'],
                                  adjustment=r['gantryAdjustment'], aligned_bay=r.get('alignedBay'),
                                  aligned_row=r.get('motion',{}).get('aligned_row'),
                                  row_adjustment_m=r.get('motion',{}).get('row_adjustment_m'))
                                  for r in rows if 'gantryAdjustment' in r},
                              plc=Counter(r['model'] for r in rows if r.get('plc')),
                              motion=Counter(r['model']+'_'+r['motion']['state'] for r in rows if r.get('motion')),
                              axis_changes=layer.axis_changes, rig_errors=len(layer.failed_rigs),
                              last_qc_edges=last_qc_edges,
                              stage=Path(stage.GetRootLayer().realPath).name,
                              models=Counter(r['model'] for r in rows), focus=view.focus if view else None,
                              cad_instances=sum(bool(cad.IsInstance() or (cad.GetChild('Gantry') and
                                                     cad.GetChild('Gantry').IsInstance()))
                                                for p in stage.GetPrimAtPath(ROOT).GetChildren()
                                                if (cad := p.GetChild('CAD'))),
                              objects=Counter(r['kind'] for r in rows), moves=layer.moves,
                              uncertain=Counter(r['kind'] for r in rows if not r['good']),
                              prim_count=len(stage.GetPrimAtPath(ROOT).GetChildren()))
                if workers.summary is not None:
                    report['workers'] = workers.summary
                if fences.summary is not None:
                    report['fences'] = fences.summary
                report['qc_suspension_mm'] = {name:rig.suspension_error_mm()
                    for (kind,name),rig in layer.rigs.items()
                    if kind=='qc' and (kind,name) not in layer.hidden and rig.axes is not None}
                if roam:
                    report['roam'] = dict(mode=roam.mode or 'off', speed_mps=round(roam.speed,2),
                                          blocked=roam.blocked, focus=roam.focus)
                if lod:
                    report['lod'] = lod.summary()
                (folder/'kit.json').write_text(json.dumps(report), encoding='utf8')
                timings.clear()
                last = now
    except Exception:
        traceback.print_exc()
        (folder/'error.txt').write_text(traceback.format_exc(), encoding='utf8')
    finally:
        reader.close()
        if capture and not capture.done():
            capture.cancel()
        if (folder/'quit-kit').exists():
            # Kit owns this anonymous session. Avoid rebuilding the entire
            # parked CAD fleet during shutdown just to dispose it again.
            app.post_uncancellable_quit(0)
            return
        server.state.port_monitor = None
        _close_optional(roam)
        _close_optional(lod)
        if view:
            view.close()
        if layer:
            layer.close()
        (folder/'stop').touch()
