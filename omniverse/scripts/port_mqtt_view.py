"""Only the Kit update loop touches the viewport. HTTP selects a live key."""
import asyncio
import math
import time
from urllib.parse import urlsplit

from pxr import Gf, Sdf, Usd, UsdGeom
from port_mqtt_layer import device_path, monitor_key, GROUND, ROOF


CAMERA = '/World/ProductionMonitorCamera'
OVERVIEW = '/World/Port_Overview'


def _qc_contact(row):
    motion = row.get('motion') or {}
    if any(motion.get(k) is None for k in ('contact_x', 'contact_y', 'display_z')):
        return None
    # Follow the rendered contact, including alignment and held poses.
    delta = Gf.Vec3d(motion['contact_x']-row['x'], motion['contact_y']-row['y'], 0)
    return Gf.Rotation(Gf.Vec3d.ZAxis(), -row['yaw']).TransformDir(delta)


def _vehicle_speed(row):
    value = (row.get('info') or {}).get('vehicleSpeed')
    return abs(value) if isinstance(value, (int, float)) and math.isfinite(value) else None


def _cab_side(crane, rows):
    """Look along the working lane towards the nearest cab, in RTG axes."""
    a = math.radians(crane['yaw'])
    c, s = math.cos(a), math.sin(a)
    docked = (crane.get('motion') or {}).get('deck_vehicle')
    best = None
    for truck in rows:
        if truck['model'] not in ('ITK', 'OTK') or truck.get('pin') or truck.get('offSurface'):
            continue
        dx, dy = truck['x']-crane['x'], truck['y']-crane['y']
        along, across = c*dx+s*dy, c*dy-s*dx
        heading = math.cos(math.radians(truck['yaw']-crane['yaw']))
        # Both RTG templates put the surveyed lane at local Y=-8.4..-8.8 m.
        if abs(along) <= 18 and abs(across+8.6) <= 2 and abs(heading) > .85:
            candidate = (truck['name'] != docked, abs(along), 1 if heading > 0 else -1)
            if best is None or candidate < best:
                best = candidate
    return best[-1] if best else None


def _quay_offset(crane, rows):
    """Frame the working lane from the less obstructed side of a QC."""
    a = math.radians(crane['yaw'])
    c, s = math.cos(a), math.sin(a)
    gaps = {-1: math.inf, 1: math.inf}
    for other in rows:
        if (other['model'] != 'QC' or other['name'] == crane['name']
                or other.get('pin') or other.get('offSurface')):
            continue
        dx, dy = other['x']-crane['x'], other['y']-crane['y']
        if abs(c*dy-s*dx) < 15.:
            along = c*dx+s*dy
            side = -1 if along < 0 else 1
            gaps[side] = min(gaps[side], abs(along))
    # The original 3/4 view crosses the adjacent boom on tightly packed
    # berths. Prefer its usual side if clear. Face more directly inshore
    # when both sides are occupied, keeping the same subject distance.
    side = 1 if gaps[-1] < 105. and gaps[1] > gaps[-1] else -1
    along = min(.75, max(.08, (gaps[side]-18.)/105.))
    return Gf.Vec3d(side*along, math.sqrt(.75**2+.62**2-along**2), .23)


def _truck_offset(row, moving, clearance):
    # Leave space below the nearest bumper at 16:9, including the longer OTK.
    setback = 22.5 if row['model']=='OTK' else 21.
    along = -setback if moving else setback
    lateral = 6.7 if moving else -4.7
    aim = 1.9 if moving else -1.6
    a = math.radians(row['yaw'])
    c, s = math.cos(a), math.sin(a)

    def clear(x, y, dx, dy):
        # Test the corridor from the near bumper to the lens against the
        # same surveyed obstacles that constrain the displayed truck.
        angle = row['yaw']+math.degrees(math.atan2(dy,dx))
        length = math.hypot(dx,dy)/3
        for t in (.5, 5/6):
            u, v = x+dx*t, y+dy*t
            reason = clearance.reason(row['x']+c*u-s*v, row['y']+s*u+c*v, angle, length, .55)
            if reason in ('yard','overhang','building','rtg','qc','fixture'):
                return False
        return True

    for scale in (1., .6, .3, .12, 0., -.3, -.6, -1.):
        if clearance is None or clear(0, aim*scale, along, lateral*scale):
            return Gf.Vec3d(0, aim*scale, 0), Gf.Vec3d(along, lateral*scale, 3.7)
    # A vehicle can stop nose-in at a building. Keep the same end in view
    # from further to the side when no straight shot fits in front of it.
    sign = -1 if moving else 1
    for dy in (-16.*sign, 16.*sign):
        if clear(2*sign, 0, 9*sign, dy):
            return Gf.Vec3d(2*sign, 0, 0), Gf.Vec3d(9*sign, dy, 3.2)
    return Gf.Vec3d(0), Gf.Vec3d(along, 0, 3.7)


def _worker_offset(row, clearance):
    # At the monitor's 36 mm focal length, the worker fills ~1/6 of the
    # image height. Keep that framing when orbiting around an obstruction.
    reach, rise = 17.1, 6.2
    for degrees in (6, -6, 30, -30, 60, -60, 100, -100, 140, -140, 180):
        a = math.radians(degrees)
        dx, dy = math.sin(a), math.cos(a)
        if clearance and any(clearance.reason(row['x']+t*dx, row['y']+t*dy,
                                             90-degrees, 4.2, .45) in (
                'building', 'yard', 'overhang', 'fixture', 'rtg', 'qc')
                for t in (2.55, 6.75, 10.95, 15.15)):
            continue
        return Gf.Vec3d(reach*dx, reach*dy, rise)
    return Gf.Vec3d(0, 11., 9.)


def view_frame(row, tool=False, *, moving=None, rtg_side=-1, qc_offset=None, clearance=None):
    # Three-quarter views in equipment axes; forward is local +X.
    distance, target_z = {
        'QC': (147, 32), 'RTG': (49, 10.6), 'SHIP': (row.get('length',120.) * 1.35, 5),
        'ECH': (28, 4)
    }.get(row['model'], (24, 2.))
    target = Gf.Vec3d(row['x'], row['y'], target_z)
    rotation = Gf.Rotation(Gf.Vec3d.ZAxis(), row['yaw'])
    offset = Gf.Vec3d(.50, -.82, .46)
    if row['model'] == 'WORKER':
        target[2] = 1.46
        delta = _worker_offset(row, clearance)
        distance = delta.GetLength()
        offset = delta / distance
    elif row['model'] == 'SHIP':
        # Approach from the water side, clear of the row of quay cranes.
        info = row.get('info', {})
        side = -1 if info.get('vbtAbthdirect') == 'L' else 1
        if info.get('placement', '').startswith('背侧'):
            side *= -1
        offset = Gf.Vec3d(.31, side * .76, .61)
        target[2] = info.get('deckZ', 2.) + 3.
    elif row['model'] == 'RTG':
        offset = Gf.Vec3d(.96*rtg_side, -.26, .12)
    elif row['model'] in ROOF:
        # Keep the cab or trailer on the right, with the lane visible on the left.
        if moving is None:
            moving = (_vehicle_speed(row) or 0.) > .2
        aim, delta = _truck_offset(row, moving, clearance)
        target[2] = 2.5 if moving else 2.2
        target += rotation.TransformDir(aim)
        distance = delta.GetLength()
        offset = delta / distance
    elif row['model'] == 'QC':
        # From the water (+Y), the boom reaches left above the ship.
        offset = qc_offset if qc_offset is not None else Gf.Vec3d(-.75, .62, .23)
        target += rotation.TransformDir(Gf.Vec3d(0, 17, 0))
        m = row.get('motion') or {}
        contact = _qc_contact(row) if tool else None
        if contact is not None:
            target = Gf.Vec3d(m['contact_x'],m['contact_y'],m['display_z']-.5)
            distance = 24.
            offset = Gf.Vec3d(.28, -.84 if contact[1] > 0 else .84, .49)
    eye = target + rotation.TransformDir(offset * distance)
    return Gf.Matrix4d().SetLookAt(eye, target, Gf.Vec3d.ZAxis()).GetInverse(), target, distance


class MonitorView:
    def __init__(self, stage, viewport, clearance=None):
        self.stage, self.viewport = stage, viewport
        self.clearance = clearance
        self.rows = {}
        self.pending = None
        self.focus = ''
        self.capture_tool = None
        self.previous = None
        self.cab_side = None
        self.qc_offset = None
        self.last_motion = -math.inf
        self.motion_sample = None
        self.link = ''
        self.streams = {}
        self.yard = None
        self.yards = {}
        self.layouts = {}
        self.device_tasks = None
        self.workers = None
        self.worker_layer = None
        self.inspected = {}
        self.fps = 0
        self.p95_ms = 0
        self.plan_mode = 'all'
        self.transport = ''
        with Usd.EditContext(stage, stage.GetSessionLayer()):
            camera = UsdGeom.Camera.Define(stage, CAMERA)
            camera.CreateClippingRangeAttr(Gf.Vec2f(.15, 9000.))
            camera.CreateHorizontalApertureAttr(36.)
            camera.CreateVerticalApertureAttr(20.25)
            camera.CreateFocalLengthAttr(36.)
            self.transform = camera.AddTransformOp()
            attr = camera.GetPrim().CreateAttribute
            attr('omni:kit:cameraLock', Sdf.ValueTypeNames.Bool).Set(True)
            self.center = attr('smartport:navigationCenter', Sdf.ValueTypeNames.Vector3d)
            self.local = attr('smartport:navigationLocal', Sdf.ValueTypeNames.Vector3d)
            self.look = attr('omni:kit:centerOfInterest', Sdf.ValueTypeNames.Vector3d)
            self.target = attr('smartport:navigationTarget', Sdf.ValueTypeNames.String)
            self.radius = attr('smartport:navigationRadius', Sdf.ValueTypeNames.Double)

    def status(self, block=None):
        yard = self.yard
        if self.yards:
            focus = self.rows.get(self.focus, {}).get('site', '')
            if block not in self.yards and focus and focus.startswith('Yard_'):
                block = focus[5:]
            if block not in self.yards:
                block = (yard or {}).get('block')
            if block not in self.yards:
                block = min(self.yards)
            yard = dict(self.yards[block])
            layout = self.layouts.get(block, {})
            if layout.get('updated') == yard.get('updated'):
                yard.update(layout)
        return dict(link=self.link, focus=self.focus, transport=self.transport, streams=self.streams,
                    now=int(time.time()*1000),planMode=self.plan_mode,workers=self.workers,
                    yard=yard, yards=self.yards, fps=self.fps, frameP95Ms=self.p95_ms, devices=[
            (key, row['model'], row['name'], row['good'], row.get('site'), row.get('offset'),
             row.get('number'), row.get('shift'), row.get('spacing'), row.get('pin'), row.get('source'),
             row.get('slot'), 'off_surface' if row.get('offSurface') else row.get('issue'),
             row.get('end_adjust'), row.get('motion',{}).get('state'),
             row.get('info',{}).get('vslCnname'), row.get('info',{}).get('trackingState'))
            for key, row in self.rows.items()
        ])

    def task_requests(self, now):
        # The detail card refreshes once a second. Its short lease also
        # expires if the tab closes or the browser disconnects.
        self.inspected = {k:t for k,t in self.inspected.copy().items()
                          if k in self.rows and 0 <= now-t < 3.
                          and self.rows[k].get('info',{}).get('trackingState') != 'held'}
        return sorted(self.inspected, key=self.inspected.get, reverse=True)[:8]

    def _current_tasks(self, key, row, now):
        if row.get('info',{}).get('trackingState') == 'held':
            return dict(state='stale')
        if row['model'] not in ('RTG','QC','ITK','AIV'):
            return dict(state='unsupported')
        if self.device_tasks is None:
            return dict(state='disabled')
        self.inspected[key] = now/1000
        data = self.device_tasks.get(key)
        if not data or data.get('model') != row['model']:
            return dict(state='loading')
        reported = row['info'].get('taskId')
        if reported and data.get('reported') != reported:
            return dict(state='loading')
        if not 0 <= now-data['updated'] < 12000:
            return dict(state='stale', updated=data['updated'])
        return {k:data[k] for k in ('state','updated','count','items') if k in data}

    def detail(self, key):
        if self.worker_layer and key.startswith('worker/'):
            return self.worker_layer.detail(key, time.time())
        row = self.rows.get(key)
        if not row or 'info' not in row:
            return None
        fields = ('name','model','info','timestamp','plc','motion','site','slot','offset','pin','issue',
                  'number','source','shift','spacing','end_adjust','bridge','quay','yardHeading','yardGuard',
                  'inlandFix','quaySeparation','clearance','pinReason','obstacleGuard','offSurface','pathFilter','laneCorrection','poleStrip',
                  'alignedBay','gantryAdjustment','work_lane','deck_alignment','deck_load')
        result = dict(key=key, link=self.link, now=int(time.time()*1000),
                      **{k:row[k] for k in fields if k in row})
        if row['kind'] == 'vehicle':
            # Keep the raw receipt clock separate from the accepted position,
            # including when an older monitor fix is held during a direct gap.
            stream = self.streams.get('real_data/receipt/'+row['name'])
            if stream is not None:
                result['directStream'] = {k:stream[k] for k in ('last','gapMs','maxGapMs') if k in stream}
        if row['model'] == 'SHIP':
            tools = {}
            for name in row['info'].get('cranes',()):
                qc = self.rows.get('qc/'+name, {})
                motion = qc.get('motion',{})
                if (motion.get('state') == 'live' and
                        0 <= result['now'] - qc.get('plc',{}).get('received',0) < 3000):
                    tools[name] = {field:motion.get(field) for field in (
                        'display_size_ft','size_source','locked','landed','load','load_count','display_z',
                        'hatch_ship','last_release','bridge_guard')}
            result['spreaders'] = tools
        else:
            if row['model']=='QC':
                # Keep the bay visible on the crane card between lifts, even
                # when the latest PLC packet has no task or lock transition.
                for vessel in self.rows.values():
                    if vessel['kind']!='ship':
                        continue
                    info = vessel['info']
                    observations = [dict(h,ship=vessel['name']) for h in info.get('hatches',())
                                    if (h['crane'] or h.get('observer'))==row['name']]
                    if observations or row['name'] in info.get('cranes',()):
                        result.setdefault('hatches',[]).extend(observations)
            result['tasks'] = self._current_tasks(key, row, result['now'])
        return result

    def select(self, key):
        row = (self.worker_layer.camera_row(key, time.time())
               if self.worker_layer and key.startswith('worker/') else self.rows.get(key))
        if key != 'overview' and row is None:
            return False
        # Keep the accepted pose if the device expires before the next Kit tick.
        self.pending = key, row
        return True

    def update(self, rows, link, streams=None, broker='', yard=None):
        self.yard = yard
        self.link = link
        self.streams = streams or {}
        self.transport = ''
        if broker:
            endpoint = urlsplit(broker)
            self.transport = endpoint.scheme.upper()
            if endpoint.port:
                self.transport += f' {endpoint.port}'
        self.rows = {r['kind']+'/'+r['name']: r for r in rows}
        self.tick(new_snapshot=True)

    def _moving(self, row):
        now = time.monotonic()
        speed = _vehicle_speed(row)
        if speed is not None:
            if speed > .2:
                self.last_motion = now
        elif self.motion_sample:
            # Some feeds omit speed. Ignore sub-decimetre jitter and pose resets.
            x, y, stamp = self.motion_sample
            elapsed = now-stamp
            delta = math.hypot(row['x']-x, row['y']-y)
            if not row.get('positionReset') and .25 < delta <= 20*elapsed and elapsed < 3.:
                self.last_motion = now
        if not self.motion_sample or now-self.motion_sample[2] >= .5:
            self.motion_sample = row['x'], row['y'], now
        return now-self.last_motion < 1.5

    def tick(self, *, new_snapshot=False):
        request, self.pending = self.pending, None
        selected = None
        key = request[0] if request else self.focus
        if key.startswith('worker/'):
            selected = self.worker_layer.camera_row(key, time.time()) if self.worker_layer else None
            if not selected:
                if self.focus == key:
                    self.focus = ''
                return
        if request is not None:
            self.focus = key
            if selected is None:
                selected = request[1]
            self.previous = None
            self.cab_side = self.qc_offset = self.motion_sample = None
            self.last_motion = -math.inf
            if self.focus == 'overview':
                self.focus = ''
                self.viewport.camera_path = OVERVIEW
                return
        elif self.focus and str(self.viewport.camera_path) != CAMERA:
            # Once a gesture takes over, ViewportNavigation.tick follows the
            # same prim with the user's orbit, zoom and pan. Don't overwrite it.
            active = self.stage.GetPrimAtPath(str(self.viewport.camera_path))
            if (active and str(active.GetPath()) == '/World/SmartPortWebCamera' and
                    active.GetAttribute('smartport:navigationTarget').Get() == self.target.Get()):
                return
            self.focus = ''
            return
        # Missing telemetry does not cancel a user's follow request. Keep the
        # last camera transform, without advertising stale data as a live row.
        row = self.rows.get(self.focus, selected)
        if row is not None and not row.get('offSurface'):
            # Pick once per selection. Passing trucks cannot flip a moving shot.
            if row['model']=='RTG' and self.cab_side is None and (request or new_snapshot):
                self.cab_side = _cab_side(row, self.rows.values()) or -1
            if row['model']=='QC' and self.qc_offset is None:
                self.qc_offset = _quay_offset(row, self.rows.values())
            moving = self._moving(row) if row['model'] in ROOF else None
            pose_key = tuple(row.get(k) for k in ('x','y','yaw','length','model')) + (
                row.get('info', {}).get('deckZ'), moving, self.cab_side)
            tool = self.capture_tool == self.focus
            if tool:
                pose_key += tuple(row.get('motion',{}).get(k) for k in ('contact_x','contact_y','display_z','trolley_m'))
            if pose_key != self.previous:
                matrix, center, distance = view_frame(row, tool, moving=moving, rtg_side=self.cab_side or -1,
                                                      qc_offset=self.qc_offset, clearance=self.clearance)
                with Usd.EditContext(self.stage, self.stage.GetSessionLayer()), Sdf.ChangeBlock():
                    self.center.Set(center)
                    self.look.Set(center)
                    if moving is not None or self.previous is None or pose_key[3:] != self.previous[3:]:
                        worker = row['kind'] == 'worker'
                        self.target.Set(row['path'] if worker else device_path(row))
                        # A first gesture can arrive after the target prim has expired.
                        origin = Gf.Vec3d(row['x'], row['y'], .08 if worker else GROUND[row['kind']])
                        self.local.Set(Gf.Rotation(Gf.Vec3d.ZAxis(), -row['yaw']).TransformDir(center-origin))
                        self.radius.Set(distance*.4)
                    self.transform.Set(matrix)
                self.previous = pose_key
            if request:
                self.viewport.camera_path = CAMERA

    def close(self):
        if str(self.viewport.camera_path) == CAMERA:
            self.viewport.camera_path = OVERVIEW
        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
            self.stage.RemovePrim(CAMERA)


async def check_viewport_hit(view, key, app):
    """Exercise the actual Kit render query at known CAD surface points."""
    row = view.rows.get(key)
    if not row:
        return None
    model = row['model']
    contact = _qc_contact(row) if model == 'QC' and view.capture_tool == key else None
    if model == 'RTG':
        points = [(3.5,-10.5,19.87), (3.5,0,19.87), (3.5,-12.,14)]
    elif contact is not None:
        m = row.get('motion',{})
        points = [(contact[0],contact[1],m['display_z']+dz) for dz in (-1.3,-2.1,.4)]
    elif model == 'QC':
        points = [(0,-10.51,40.66), (0,-10.71,30.05), (0,0,68.2)]
    elif model == 'SHIP':
        deck = row['info']['deckZ']
        side = -1 if row['info'].get('vbtAbthdirect') == 'L' else 1
        if row['info'].get('placement', '').startswith('背侧'):
            side *= -1
        edge = side * .495 * row['info']['shipWidthUsed']
        points = [(0, 0, deck), (.23*row['length'], 0, deck),
                  (-.17*row['length'], 0, deck+4), (.10*row['length'], edge, deck-1.8),
                  (-.25*row['length'], edge, deck-1.8)]
    elif model in ROOF:
        x,z,_ = ROOF[model]
        points = [(x,0,z+.01),(x-.65,.4,z-.2),(0,1.,1.)]
    else:
        return None
    viewport = view.viewport
    width,height = viewport.resolution
    tested = []
    for local in points:
        if view.focus != key:
            break
        prim = view.stage.GetPrimAtPath(device_path(row))
        if not prim:
            break
        pose = UsdGeom.XformCache().GetLocalToWorldTransform(prim)
        ndc = viewport.world_to_ndc.Transform(pose.Transform(Gf.Vec3d(*local)))
        pixel = (int((1+ndc[0])*width/2),int((1-ndc[1])*height/2))
        if not (0<=pixel[0]<width and 0<=pixel[1]<height):
            continue
        hits = []
        viewport.request_query(pixel, lambda path, *_, results=hits: results.append(str(path)))
        for _ in range(30):
            await app.next_update_async()
            if hits:
                break
        path = hits[0] if hits else ''
        found = monitor_key(view.stage, path)
        tested.append(dict(pixel=pixel, hit=path, matched=found==key))
        if found == key and '/CAD' in path:
            break
    return dict(model=model, key=key, hits=tested, has_detail='info' in view.rows.get(key, {}))


async def capture_views(view, folder, rtgs=''):
    """Opt-in local render check; never save the stage or raw MQTT packets."""
    import json
    from omni.kit.viewport.utility import capture_viewport_to_file
    import omni.kit.app
    app = omni.kit.app.get_app()
    if rtgs == 'roam':
        # Run only on an explicitly armed, one-shot local renderer test.
        from port_roam_check import capture_roaming
        return await capture_roaming(view,folder,app,capture_viewport_to_file)
    if rtgs == 'current':
        # Opt-in render checks from a manually framed camera. Only consume
        # a request in this session, without changing the follow target.
        request = folder/'capture-current'
        while True:
            await asyncio.sleep(.5)
            if request.is_file():
                request.unlink()
                for _ in range(3):
                    await app.next_update_async()
                await capture_viewport_to_file(view.viewport, str(folder/'current.png')).wait_for_result()
    await asyncio.sleep(6)
    checks = []
    captured = None
    single = rtgs in ('ship','bridge','quay','lift')
    try:
        targets = [name for name in rtgs.split(',') if name.startswith('H') and name[1:].isdigit()]
        models = ['RTG', 'QC'] if rtgs == 'motion' else targets or ['RTG', 'QC', 'ITK', 'AIV', 'OTK']
        if single:
            models = ['SHIP' if rtgs == 'ship' else rtgs]
            for _ in range(180 if rtgs == 'lift' else 110):
                if view.focus or view.pending:
                    return
                if rtgs == 'lift':
                    candidates = [(r['name'] in ('H103','H104','H105'), m['display_z'], k)
                                  for k,r in view.rows.items() if r['model']=='QC'
                                  for m in (r.get('motion',{}),) if m.get('state')=='live'
                                  and m.get('display_size_ft') and m.get('display_z',0)>6
                                  and m.get('load') and m.get('locked')]
                elif rtgs == 'quay':
                    candidates = [(r.get('number')=='1', r['name']=='H406', r.get('shift',0), k)
                                  for k,r in view.rows.items() if r.get('quay') and r['model']=='ITK'
                                  and not r.get('pin') and r.get('info',{}).get('trackingState') != 'aligning']
                elif rtgs == 'bridge':
                    candidates = [(r['bridge']=='经三路引桥', r.get('shift',0), k)
                                  for k,r in view.rows.items() if r.get('bridge') and r['model']=='ITK'
                                  and not r.get('pin') and 530 < .4756*r['x']+.8797*r['y'] < 648]
                else:
                    candidates = [(bool(r['info'].get('cranes')), r['info']['deckRendered'], k)
                                  for k,r in view.rows.items() if r['model']=='SHIP'
                                  and r.get('info', {}).get('deckRendered') and r.get('structure')]
                if candidates:
                    break
                await asyncio.sleep(1)
        for model in models + ([] if single else ['overview']):
            key = next((k for k,r in view.rows.items() if r['model']==model and r['good'] and not r.get('pin')), None)
            if single and candidates:
                key = max(candidates)[-1]
                if rtgs == 'lift':
                    view.capture_tool = key
            if model in targets:
                key = next((kind+'/'+model for kind in ('rtg','vehicle','qc')
                            if kind+'/'+model in view.rows), None)
            if model == 'RTG' and 'rtg/H220' in view.rows:
                key = 'rtg/H220'
            if rtgs == 'motion' and model in ('RTG','QC'):
                active = [k for k,r in view.rows.items() if r['model']==model and
                          r.get('motion', {}).get('state') == 'live']
                if active and key not in active:
                    key = active[0]
            if model == 'ITK' and 'vehicle/H403' in view.rows:
                key = 'vehicle/H403'
            if model == 'overview':
                key = 'overview'
            if not key:
                key = next((k for k,r in view.rows.items() if r['model']==model), None)
            if not key or not view.select(key):
                continue
            captured = key
            await asyncio.sleep(.6)
            for _ in range(12):
                await app.next_update_async()
            await capture_viewport_to_file(view.viewport, str(folder/(model+'.png'))).wait_for_result()
            if model != 'overview':
                hit = await check_viewport_hit(view, key, app)
                if hit and rtgs == 'lift':
                    m = view.rows.get(key,{}).get('motion',{})
                    hit['lift'] = {k:m.get(k) for k in ('locked','display_size_ft','load','load_count','display_z')}
                checks.append(hit)
                (folder/'picks.json').write_text(json.dumps(checks), encoding='utf8')
    finally:
        view.capture_tool = None
        if not single or (captured and view.focus == captured and not view.pending):
            view.select('overview')
