"""Only the Kit update loop touches the viewport. HTTP selects a live key."""
import asyncio
import math
import time
from urllib.parse import urlsplit

from pxr import Gf, Sdf, Usd, UsdGeom
from port_mqtt_layer import CAB_BADGES, device_path, monitor_key, GROUND, ROOF
from port_hdt import TrackHistory, truck_road
from port_hdt_replay import TaskReplay
from port_hdt_eta_scene import ArrivalOverlay
from port_hdt_fleet import VehicleFleet
from port_hdt_quay import quay_directory, yard_crane_directory
from port_vessel_catalog import ship_card
from port_mqtt_hud import DEFAULT_LABELS


CAMERA = '/World/ProductionMonitorCamera'
BAY_CAMERA = '/World/ProductionBayCamera'
YARD_CAMERA = '/World/ProductionYardCamera'
HOME_CAMERA = '/World/ProductionOverviewCamera'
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


def truck_frame(row, aspect):
    """Follow the cab to the left, keeping the truck above the shift timeline."""
    angle = math.radians(row['yaw'])
    right = Gf.Vec3d(-math.cos(angle), -math.sin(angle), 0.)
    up = Gf.Cross(Gf.Vec3d.ZAxis(), right)
    distance = max(78., 33.*aspect)
    center = Gf.Vec3d(row['x'], row['y'], 2.)
    aim = center + right*(.055*distance) - up*(.1*distance/aspect)
    matrix = Gf.Matrix4d().SetLookAt(aim+Gf.Vec3d.ZAxis()*distance, aim, up).GetInverse()
    dx, dy = 10./distance, 2.5*aspect/distance
    return matrix, aim, distance, [.445-dx, .4-dy, .445+dx, .4+dy]


# Extremities in the normalized /QC/Gantry/CAD frame, in metres. The
# mast is narrow and the boom ends are high above the wheel assemblies.
# Projecting one solid cuboid would include large empty areas above and
# below both ends of the boom, especially from the water.
_QC_PROFILE = tuple(
    Gf.Vec3d(x,y,z)
    for half_width,land,sea,low,high in (
        (10.75,-14.87,14.87,0.,3.),       # wheels
        (10.57,-14.87,14.87,11.,45.),     # portal and service platforms
        (9.,-36.54,74.12,39.95,45.05),    # backreach and boom
        (7.86,-25.44,-15.79,44.63,49.55), # machinery house
        (6.19,13.77,14.88,54.8,54.9),     # tower shoulders
        (3.39,9.6,19.93,62.1,65.84),     # mast head
    )
    for x in (-half_width,half_width) for y in (land,sea) for z in (low,high)
)


def _qc_bounds(row, camera, resolution):
    """Fit only the selected gantry in the streamed video, with a 6 px margin."""
    w,h = resolution
    camera.verticalAperture = camera.horizontalAperture*h/w
    frustum = camera.frustum
    model = Gf.Matrix4d(1.).SetRotate(Gf.Rotation(Gf.Vec3d.ZAxis(),row['yaw']))
    model.SetTranslateOnly(Gf.Vec3d(row['x'],row['y'],GROUND['qc']))
    projection = model*frustum.ComputeViewMatrix()*frustum.ComputeProjectionMatrix()
    xs,ys,_ = zip(*(projection.Transform(p) for p in _QC_PROFILE))
    return [.5+.5*min(xs)-6/w, .5-.5*max(ys)-6/h,
            .5+.5*max(xs)+6/w, .5-.5*min(ys)+6/h]


def crane_frame(row, aspect):
    """Look straight down, reserving space for the task strip and right panel."""
    angle = math.radians(row['yaw'])
    up = Gf.Vec3d(-math.sin(angle), math.cos(angle), 0.)
    right = Gf.Vec3d(math.cos(angle), math.sin(angle), 0.)
    if up[1] < 0:
        up, right = -up, -right
    # Enclose both the wheel assemblies and the roof at their respective depths.
    if row['model']=='RTG':
        height,half_x,half_y,offset = 24.,9.,16.,0.
        distance = height+max(76.*aspect,58.)
    else:
        height,half_x,half_y,offset = 66.,15.,67.,19.
        distance = height+max(288.*aspect,160.)
    center = Gf.Vec3d(row['x'],row['y'],0.)+up*offset
    mid = distance-height*.5
    aim = center+right*(.055*mid)-up*(.145*mid/aspect)
    matrix = Gf.Matrix4d().SetLookAt(aim+Gf.Vec3d.ZAxis()*distance,aim,up).GetInverse()
    bounds = []
    for z in (0.,height):
        span = distance-z
        x = .5-.055*mid/span
        y = .5-.145*mid/span
        bounds.append((x-half_x/span,y-half_y*aspect/span,x+half_x/span,y+half_y*aspect/span))
    rect = [min(a,b) if i<2 else max(a,b) for i,(a,b) in enumerate(zip(*bounds))]
    return matrix, aim, distance, rect


def _oblique_frame(row, aspect, pose):
    """Fit the equipment envelope clear of the task strip and side card.

    The camera and the HTML selection corners are computed from exactly the
    same transform. All dimensions are in the local, yaw-aligned CAD frame.
    """
    model=row['model']
    if model in ROOF:
        from port_yard_clearance import YardClearance
        length,width=YardClearance.SIZE[model]
        # Include the load when present. Avoid framing an empty deck at the
        # height of a container just because a task has been assigned.
        loaded=row.get('deck_load') or str(row.get('info',{}).get('withContainer')) in ('1','Y')
        height=max(ROOF[model][1]+.25, (5.1 if model=='AIV' else 4.8) if loaded else 0.)
        local=Gf.Vec3d(0.,0.,height*.5)
        half=Gf.Vec3d(length*.5,width*.5,height*.5)
    elif model=='RTG':
        local,half=Gf.Vec3d(0.,0.,12.),Gf.Vec3d(9.,16.,12.)
    elif model=='ECH':
        local,half=Gf.Vec3d(.35,0.,5.),Gf.Vec3d(3.66,3.25,5.)
    else:
        local,half=Gf.Vec3d(0.,19.,33.),Gf.Vec3d(15.,67.,33.)
    z=Gf.Vec3d.ZAxis()
    rotation=Gf.Rotation(z,row['yaw'])
    center=Gf.Vec3d(row['x'],row['y'],0.)+rotation.TransformDir(local)
    # Preserve the working side chosen by the live camera (including reverse
    # travel). Raise it to see the sides and the top at the same time.
    back=pose.TransformDir(z)
    pitch=math.radians(29. if model in ROOF else 32.)
    back=Gf.Vec3d(back[0],back[1],0.).GetNormalized()*math.cos(pitch)+z*math.sin(pitch)
    right=Gf.Cross(z,back).GetNormalized()
    up=Gf.Cross(back,right)
    corners=[]
    for a in (-half[0],half[0]):
        for b in (-half[1],half[1]):
            for c in (-half[2],half[2]):
                p=rotation.TransformDir(Gf.Vec3d(a,b,c))
                corners.append((Gf.Dot(p,right),Gf.Dot(p,up),Gf.Dot(p,back)))
    # 36 mm lens on a 36 mm gate. Shift the projected centre to (43%,36%).
    distance=max(max(abs(x)/.29,abs(y)*aspect/.195)+abs(d)*1.85 for x,y,d in corners)
    distance=max(distance,27.)
    aim=center+right*(.07*distance)-up*(.14*distance/aspect)
    matrix=Gf.Matrix4d().SetLookAt(aim+back*distance,aim,z).GetInverse()
    xy=[(.5+(x-.07*distance)/(distance-d),.5-(aspect*y+.14*distance)/(distance-d))
        for x,y,d in corners]
    xs,ys=zip(*xy)
    return matrix,aim,distance,[min(xs)-.012,min(ys)-.017,max(xs)+.012,max(ys)+.017]


def _small_device_top(row):
    # Personnel and empty handlers have no crane or truck frame.
    distance={'WORKER':18.,'ECH':28.}.get(row['model'],48.)
    aim=Gf.Vec3d(row['x'],row['y'],1.)
    return Gf.Matrix4d().SetLookAt(aim+Gf.Vec3d.ZAxis()*distance,aim,Gf.Vec3d.YAxis()).GetInverse(),aim,distance


def _ship_span(row):
    # At 36 mm focal length the horizontal span equals the height above deck.
    return max(275., row['length']*3.2, (row.get('info') or {}).get('shipWidthUsed',6.)*10.)


def _berth_card(row):
    # The browser can place the centred selection before the next detail poll.
    card=ship_card(row)
    span=_ship_span(row)
    card['frame']=[row['length']/span, (row.get('info') or {}).get('shipWidthUsed',6.)/span]
    return card


def ship_frame(row):
    # Preserve the quay's left/right order even when two ships face opposite ways.
    angle = math.radians(row['yaw'])
    up = Gf.Vec3d(-math.sin(angle), math.cos(angle), 0.)
    if up[1] < 0:
        up = -up
    info = row.get('info', {})
    center = Gf.Vec3d(row['x'], row['y'], info.get('deckZ', 10.))
    # At 36 mm focal length the horizontal span equals the height above deck.
    # Include neighbouring berths, and stay above the crane superstructures.
    distance = _ship_span(row)
    eye = center + Gf.Vec3d.ZAxis() * distance
    return Gf.Matrix4d().SetLookAt(eye, center, up).GetInverse(), center, distance


def ship_bounds(rows, matrix):
    """Normalised video rectangles of visible decks in the berth camera."""
    result = {}
    for key, row in rows.items():
        if row['model'] != 'SHIP' or row.get('offSurface'):
            continue
        info = row.get('info', {})
        angle = math.radians(row['yaw'])
        c, s = math.cos(angle), math.sin(angle)
        length, width = row['length'] / 2, info.get('shipWidthUsed', 6.) / 2
        points = []
        for u, v in ((length,width), (length,-width), (-length,width), (-length,-width)):
            x, y, _, w = Gf.Vec4d(row['x']+c*u-s*v, row['y']+s*u+c*v, info.get('deckZ', 10.), 1.) * matrix
            if w > 0:
                points.append((.5+.5*x/w, .5-.5*y/w))
        if len(points) == 4:
            xs, ys = zip(*points)
            if max(xs) > 0 and min(xs) < 1 and max(ys) > 0 and min(ys) < 1:
                result[key] = (min(xs), min(ys), max(xs), max(ys))
    return result


def view_frame(row, tool=False, *, moving=None, rtg_side=-1, qc_offset=None, clearance=None, eta=False):
    # Three-quarter views in equipment axes; forward is local +X.
    distance, target_z = {
        'QC': (147, 32), 'RTG': (49, 10.6), 'SHIP': (row.get('length',120.) * 1.35, 5),
        'ECH': (28, 4.8)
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
    elif row['model'] in ROOF and eta:
        # Frame the truck below the road ahead, leaving room for the task strip.
        target += rotation.TransformDir(Gf.Vec3d(3.,-1.,-3.8))
        delta=Gf.Vec3d(-43.,-27.,19.8)
        distance=delta.GetLength()
        offset=delta/distance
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
        if row.get('pin'):
            target[2] = 4.8
            distance = 52.
        # From the water (+Y), the boom reaches left above the ship.
        offset = qc_offset if qc_offset is not None else Gf.Vec3d(-.75, .62, .23)
        if not row.get('pin'):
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
        self.device_view = None
        self.ship_top = False
        self.crane_top = False
        self.crane_bounds = None
        self.truck_top = False
        self.truck_bounds = None
        self.qc_roster = {}
        self.rtg_roster = []
        self.ship_overlay = None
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
        self.fences = None
        self.show_fences = True
        self.worker_layer = None
        self.history = TrackHistory()
        self.replay = TaskReplay(self)
        self.arrival = ArrivalOverlay(self)
        self.fleet = VehicleFleet()
        self.hud = None
        self.label_kinds = DEFAULT_LABELS
        self.layer_limit = 9
        self.highlight = None
        self.yard_lights = None
        self.roam = None
        self.yard_frame = None
        self._applied_mark = None
        self._bay_frame = None
        self._return_view = None
        self.stacks = None
        self.inspected = {}
        self.fps = 0
        self.p95_ms = 0
        self.plan_mode = 'all'
        self.transport = ''
        self._created_world_over = not stage.GetSessionLayer().GetPrimAtPath('/World')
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

    def bay_section(self, slot):
        section = self.stacks.bay_section(slot)
        if section:
            section['updated'] = self.layouts.get(section['block'], {}).get('updated')
        return section

    def show_overview(self, plan=False):
        if self.stacks and self.stacks.yards:
            self._frame_yard(None, (0., 0., 1., 1.), overview=True,mode='top' if plan else 'oblique')
        else:
            self.viewport.camera_path = OVERVIEW

    def _frame_yard(self, yard, rect, bay=None, box=None, *, overview=False, mode='top', targets=()):
        """Frame the selected yards in the unoccluded part of the video."""
        all_yards = self.stacks.yards
        reference = yard or next(iter(all_yards.values()))
        a,b,c,d = reference.perimeter()
        right = (b-a).GetNormalized()
        if right[0 if abs(right[0]) > abs(right[1]) else 1] < 0:
            right = -right
        vertical = Gf.Vec3d.ZAxis()
        up = Gf.Cross(vertical, right)
        w, h = getattr(self.viewport, 'resolution', None) or (1920, 1080)
        aspect = w/h if w and h else 16/9
        left,top,width,height = rect
        plan = mode=='top'
        path = HOME_CAMERA if overview else BAY_CAMERA if bay is not None else YARD_CAMERA
        focal = 36.
        shift_x = shift_y = 0.
        if yard and mode=='oblique':
            # Look down the rows from the lower left of the plan. The truck
            # lane alternates sides, so it cannot be used as screen right.
            corners = []
            if bay is not None:
                corners = yard.bay_envelope([box] if box else yard.bay_boxes(bay))
                center = (sum(corners,Gf.Vec3d())/len(corners) if corners else
                          (yard.at(bay,1)+yard.at(bay,6))*.5 + vertical*2.)
            else:
                length = (b-a).GetLength()
                center = (a+b+c+d)*.25 - right*max(0.,length*.5-33.) + vertical*5.
            # Keep the eye in the aisle even on mirrored blocks with only
            # 24 m between their centre lines. Fit the panel by changing the
            # lens, never by backing the camera into the next stack.
            pitch = math.radians(7.)
            forward = (right*.85+up*.53).GetNormalized()*math.cos(pitch)-vertical*math.sin(pitch)
            lateral = 13.2+Gf.Dot(center-(a+c)*.5,up)
            eye = center-right*21.2-up*lateral+vertical*max(3.2,9.+yard.ground-center[2])
            distance = (eye-center).GetLength()
            screen_right = Gf.Cross(forward,vertical).GetNormalized()
            screen_up = Gf.Cross(screen_right,forward)
            depth = Gf.Dot(center-eye,forward)
            span = max(35./width,13.*aspect/height)
            if corners:
                # Fit the entire occupied bay inside the clear video rectangle.
                # A short row in the foreground can project beyond a taller
                # row at the back. Use the perspective depth of every corner.
                cx = Gf.Dot(center-eye,screen_right)
                cy = Gf.Dot(center-eye,screen_up)
                span = 0.
                for p in corners:
                    ray = p-eye
                    scale = depth/Gf.Dot(ray,forward)
                    dx = Gf.Dot(ray,screen_right)*scale-cx
                    dy = Gf.Dot(ray,screen_up)*scale-cy
                    span = max(span, 2.22*(abs(dx)+.35)/width,
                               2.22*(abs(dy)+.6)*aspect/height)
            focal = 36.*depth/span
            shift_x = Gf.Dot(center-eye,screen_right)/span
            shift_y = Gf.Dot(center-eye,screen_up)/span
            up = vertical
        elif bay is not None:
            first,last = yard.at(bay,1),yard.at(bay,6)
            center = (first+last)*.5
            if box:
                center = Gf.Vec3d(box.x,box.y,box.top)
            across = max(22., box.length*2.6) if box else 48.
            depth = 14. if box else (last-first).GetLength()+6.
            span = max(across/width,depth*aspect/height)
            distance = span+60.
            eye = center+vertical*distance
        else:
            yards = [yard] if yard else [all_yards[key] for key in sorted(targets or all_yards)]
            points = [p for item in yards for p in item.perimeter()]
            x = [Gf.Dot(p,right) for p in points]
            y = [Gf.Dot(p,up) for p in points]
            center = right*((min(x)+max(x))*.5) + up*((min(y)+max(y))*.5)
            across, depth = max(x)-min(x), max(y)-min(y)
            if overview:
                # Keep the outer roads in frame and the nearest row above the statistics dock.
                center += up*(depth*.015) - right*(across*.03)
                distance = span = max(across*1.45, depth*aspect*1.5)
                pitch = math.radians(90. if plan else 76.)
                eye = center + distance*(vertical*math.sin(pitch) - up*math.cos(pitch))
            elif plan:
                # Reserve space for signs at both ends and the adjacent aisles.
                span = max((across+40.)*1.05/width, max(depth+18.,depth*1.08)*aspect/height)
                distance = span+60.
                eye = center+vertical*distance
            else:
                # Include all enabled categories, their signs and the tops of
                # the stacks. The nearest corners need extra perspective room.
                pitch = math.radians(43.)
                forward = up*math.cos(pitch)-vertical*math.sin(pitch)
                screen_up = up*math.sin(pitch)+vertical*math.cos(pitch)
                center += vertical*11.
                distance = 0.
                for p in points:
                    for z in (0.,26.):
                        delta = p+vertical*z-center
                        extent = max((abs(Gf.Dot(delta,right))+20.)/width,
                                     (abs(Gf.Dot(delta,screen_up))+12.)*aspect/height)
                        distance = max(distance,2.15*extent-Gf.Dot(delta,forward))
                span = distance
                eye = center-forward*distance
                up = vertical
        # The manual navigation controller reconstructs the initial viewing
        # axis from this pivot and adopts the same off-centre lens.
        aim = eye+forward*depth if yard and mode=='oblique' else center
        pose = Gf.Matrix4d().SetLookAt(eye,aim,up).GetInverse()
        # USD orthographic gate dimensions are expressed in tenths of a world unit.
        gate = span*10. if plan else 36.
        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
            camera = UsdGeom.Camera.Define(self.stage, path)
            camera.CreateProjectionAttr().Set('orthographic' if plan else 'perspective')
            camera.CreateHorizontalApertureAttr().Set(gate)
            camera.CreateVerticalApertureAttr().Set(gate/aspect)
            camera.CreateFocalLengthAttr().Set(focal)
            camera.CreateHorizontalApertureOffsetAttr().Set((.5-left-width*.5+shift_x)*gate)
            camera.CreateVerticalApertureOffsetAttr().Set(((top+height*.5-.5)/aspect+shift_y)*gate)
            camera.CreateClippingRangeAttr().Set(Gf.Vec2f(.15, max(9000.,distance*2.)))
            UsdGeom.Xformable(camera).MakeMatrixXform().Set(pose)
            attr = camera.GetPrim().CreateAttribute
            attr('omni:kit:cameraLock', Sdf.ValueTypeNames.Bool).Set(True)
            attr('smartport:navigationCenter', Sdf.ValueTypeNames.Vector3d).Set(aim)
            attr('omni:kit:centerOfInterest', Sdf.ValueTypeNames.Vector3d).Set(aim)
            attr('smartport:navigationRadius', Sdf.ValueTypeNames.Double).Set(span*.45)
            attr('smartport:navigationPanRadius', Sdf.ValueTypeNames.Double).Set(1600. if bay is None else 0.)
        self.focus, self.ship_overlay = '', None
        self.viewport.camera_path = path


    def _frame_bay(self, yard, bay, rect, height, aspect, box):
        """Aim at the selected box and fit the six rows clear of the inspector."""
        first, last = yard.at(bay, 1), yard.at(bay, 6)
        up = Gf.Vec3d.ZAxis()
        across = (last-first).GetNormalized()
        along = Gf.Cross(up, across)
        forward = (along+across*.24-up*.59).GetNormalized()
        right = Gf.Cross(forward,up).GetNormalized()
        vertical = Gf.Cross(right,forward)
        center = (Gf.Vec3d(box.x,box.y,box.bottom+box.height*.5) if box else
                  (first+last)*.5 + up*(height*.5))
        left, top, width, available = rect
        # Keep the same neighbours in the frame when filtering rows.
        # Each corner has a different depth in this oblique view.
        corners = [p for n in yard.cutaway for p in yard.bay_envelope(
            b for b in yard.bay_boxes(n) if b.slot%10 <= yard.level_limit)]
        for edge in (first-across*1.25,last+across*1.25):
            for depth in (-6.86,6.86):
                for z in (0.,height):
                    corners.append(edge+along*depth+up*z)
        distance = 0.
        for corner in corners:
            delta = corner-center
            span = max(abs(Gf.Dot(delta,right))/width, abs(Gf.Dot(delta,vertical))*aspect/available)
            distance = max(distance,2.5*1.12*span-Gf.Dot(delta,forward))
        matrix = Gf.Matrix4d().SetLookAt(center-forward*distance, center, up).GetInverse()
        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
            camera = UsdGeom.Camera.Define(self.stage, BAY_CAMERA)
            camera.CreateProjectionAttr().Set('perspective')
            camera.CreateHorizontalApertureAttr().Set(36.)
            camera.CreateVerticalApertureAttr().Set(36./aspect)
            camera.CreateFocalLengthAttr().Set(45.)
            camera.CreateHorizontalApertureOffsetAttr().Set((.5-left-width*.5)*36.)
            camera.CreateVerticalApertureOffsetAttr().Set((top+available*.5-.5)*36./aspect)
            camera.CreateClippingRangeAttr().Set(Gf.Vec2f(.15,9000.))
            UsdGeom.Xformable(camera).MakeMatrixXform().Set(matrix)
            attr = camera.GetPrim().CreateAttribute
            attr('omni:kit:cameraLock', Sdf.ValueTypeNames.Bool).Set(True)
            attr('smartport:navigationCenter', Sdf.ValueTypeNames.Vector3d).Set(center)
            attr('omni:kit:centerOfInterest', Sdf.ValueTypeNames.Vector3d).Set(center)
            attr('smartport:navigationRadius', Sdf.ValueTypeNames.Double).Set(distance*.4)
        self.viewport.camera_path = BAY_CAMERA

    def _end_bay(self):
        if self.stacks and self.stacks.focus_yard is not None:
            self.stacks.show_bay()
        if self._return_view is None:
            return
        path, key = self._return_view
        if str(self.viewport.camera_path) == BAY_CAMERA:
            self.viewport.camera_path = path if path and self.stage.GetPrimAtPath(path) else OVERVIEW
            if key in self.rows and not self.pending:
                self.focus, self.previous = key, None
        self._bay_frame = self._return_view = None

    def update_bay_view(self):
        """Kit thread only. A manual camera change takes precedence until the next pick."""
        if not self.stacks:
            return
        self.stacks.show_levels(self.layer_limit)
        frame = self.yard_frame
        if frame:
            self.yard_frame = None
            self._end_bay()
            mode,targets = frame[2:] if len(frame)>2 else ('top',())
            self._frame_yard(self.stacks.yards.get(frame[0]),frame[1],mode=mode,targets=targets)
        mark = self.highlight
        # An Agent search follows this identity, never a replacement in its slot.
        if mark and len(mark)>5 and mark[5] and self.stacks.stock_number(mark[1])!=mark[5]:
            self.highlight = mark = None
        if mark and time.monotonic() >= mark[2]:
            mark = None
        lights = self.yard_lights
        angle = mark[4] if mark and len(mark)>4 else False
        overhead = angle is True
        oblique = angle in ('oblique','obliqueBox')
        rect = mark[3] if mark and len(mark) > 3 else None
        now = time.monotonic()
        if lights and (now >= lights[3] or (lights[0] and lights[0].get('expires',math.inf)<=time.time())):
            lights = None
        lane = lights[4] if lights and len(lights)>4 and mark and lights[2]==mark[1][:2] else 0
        if lights and (not rect or overhead or oblique or lane):
            self.stacks.outline_yards(lights[1], lights[2], signs=lights[5] if len(lights)>5 else ())
            self.stacks.animate_yard_marks(str(self.viewport.camera_path),now)
        else:
            self.stacks.outline_yards()
        if mark is None and self._applied_mark is None:
            return
        slot = mark[1] if mark else None
        path = str(self.viewport.camera_path)
        manual = mark is self._applied_mark and path!=BAY_CAMERA and (
            lane or path=='/World/SmartPortWebCamera' or path==getattr(self.roam,'path',None))
        if slot and (not rect or manual):
            # Orbit, pan and zoom take ownership of the camera only. Retain
            # the stock, neighbourhood and selection until an explicit change.
            yard = self.stacks.yards.get(slot[:2])
            bay = int(slot[2:4])
            if yard and bay in yard.bays:
                # A free-camera pick has no closeUp flag. Follow the actual
                # angle, with hysteresis so a small movement cannot flap modes.
                camera = UsdGeom.Camera.Get(self.stage,path) if path else None
                if camera:
                    pose = camera.ComputeLocalToWorldTransform(Usd.TimeCode.Default())
                    vertical = pose.TransformDir(Gf.Vec3d.ZAxis()).GetNormalized()[2]
                    overhead = vertical > (.985 if yard.overhead else .996)
                code = int(slot[2:]) if len(slot)==6 else None
                self.stacks.show_bay(yard,bay,code,overhead=overhead,lane=lane)
            else:
                self._end_bay()
        elif rect and (mark is not self._applied_mark or path == BAY_CAMERA):
            yard = self.stacks.yards.get(slot[:2])
            bay = int(slot[2:4])
            if yard and bay in yard.bays:
                if path != BAY_CAMERA:
                    self._return_view = path, self.focus
                    self._bay_frame = None
                self.focus = ''
                code = int(slot[2:]) if len(slot)==6 else None
                box = yard.boxes.get(code) if code not in yard.hidden else None
                self.stacks.show_bay(yard, bay, code, overhead=overhead, lane=lane)
                w, h = getattr(self.viewport, 'resolution', None) or (1920, 1080)
                aspect = w/h if w and h else 16/9
                height = None if overhead else max(8., max((b.top-yard.ground for b in yard.bay_boxes(bay)), default=0.))
                # Inventory refreshes replace Box objects even when the camera
                # target and the projected neighbourhood have not moved.
                target = (box.x,box.y,box.bottom,box.top,box.length) if box else None
                if oblique and (angle!='obliqueBox' or not box):
                    box = None
                    target = tuple(yard.bay_envelope(yard.bay_boxes(bay)))
                frame = (yard, bay, rect, height, aspect, target, angle,
                         None if overhead or oblique else self.stacks.context_shape)
                if frame != self._bay_frame:
                    if overhead or oblique:
                        self._frame_yard(yard, rect, bay, box,mode='oblique' if oblique else 'top')
                    else:
                        self._frame_bay(yard, bay, rect, height, aspect, box)
                    self._bay_frame = frame
            else:
                self._end_bay()
        else:
            self._end_bay()
        self._applied_mark = mark
        self.stacks.highlight(slot if slot and len(slot)==6 else None)

    def quay_directory(self):
        return quay_directory(self.rows,self.qc_roster,self.device_tasks,self.link,int(time.time()*1000))

    def status(self, block=None):
        replay = self.replay.summary()
        if replay:
            return dict(link='replay',replay=replay,focus=replay['key'],now=int(time.time()*1000),
                        devices=[(replay['key'],replay['model'],replay['machine'],True)],streams={},yards={})
        mark = self.highlight
        section = (self.bay_section(mark[1]) if self.stacks and mark and
                   time.monotonic() < mark[2] else None)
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
        ships = {key:_berth_card(row) for key,row in self.rows.items() if row['model']=='SHIP'}
        rtgs = yard_crane_directory(self.rows,self.rtg_roster,self.device_tasks,self.link,int(time.time()*1000))
        areas = set(self.yards) | set(getattr(self.stacks,'yards',{}))
        return dict(link=self.link, focus=self.focus, transport=self.transport, streams=self.streams, ships=ships,
                    yardCranes=list(rtgs.values()), rtgDirectory=bool(self.rtg_roster), rtgAreas=sorted(areas),
                    quayCranes=list(self.quay_directory().values()), qcDirectory=bool(self.qc_roster),
                    labelKinds=sorted(self.label_kinds) if self.hud else None,
                    fences=dict(self.fences,enabled=self.show_fences) if self.fences is not None else None,
                    layers=self.layer_limit if self.stacks else None, baySection=section,
                    now=int(time.time()*1000),planMode=self.plan_mode,workers=self.workers,
                    fleet=self.fleet.snapshot, yard=yard, yards=self.yards, fps=self.fps, frameP95Ms=self.p95_ms, devices=[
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
        return {k:data[k] for k in ('state','updated','count','items','pending','pendingCount') if k in data}

    def detail(self, key):
        replay = self.replay.summary()
        if replay:
            return dict(key=key,link='replay',replay=replay,now=int(time.time()*1000))
        if self.worker_layer and key.startswith('worker/'):
            return self.worker_layer.detail(key, time.time())
        row = self.rows.get(key)
        if not row or 'info' not in row:
            return None
        fields = ('name','model','info','timestamp','plc','motion','site','slot','offset','pin','issue',
                  'number','source','shift','spacing','end_adjust','bridge','quay','yardHeading','yardGuard',
                  'inlandFix','quaySeparation','clearance','pinReason','obstacleGuard','offSurface','railOverrun','railOffset','pathFilter','laneCorrection','poleStrip',
                  'alignedBay','gantryAdjustment','work_lane','deck_alignment','deck_load')
        result = dict(key=key, link=self.link, now=int(time.time()*1000),
                      **{k:row[k] for k in fields if k in row})
        if row['kind'] == 'vehicle':
            result['vehicle'] = next((v for v in (self.fleet.snapshot or {}).get('vehicles', ())
                                      if v['key']==key), None)
            if not row.get('offSurface') and row.get('info',{}).get('trackingState') not in ('held','stale','pending'):
                result['position'] = dict(x=row['x'], y=row['y'], heading=(90-row['yaw']) % 360)
                result['road'] = truck_road(row)
                if key==self.focus and self.truck_bounds:
                    result['truckBounds'] = self.truck_bounds
            # Keep the raw receipt clock separate from the accepted position,
            # including when an older monitor fix is held during a direct gap.
            stream = self.streams.get('real_data/receipt/'+row['name'])
            if stream is not None:
                result['directStream'] = {k:stream[k] for k in ('last','gapMs','maxGapMs') if k in stream}
        if row['model'] == 'SHIP':
            result['layoutVersion'] = row.get('layoutVersion')
            overlay = self.ship_overlay
            if overlay and overlay[0] == key:
                result['shipBounds'] = overlay[1]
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
                result['quay'] = self.quay_directory().get(key)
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
            if row['model'] in ('RTG','QC'):
                if key==self.focus and self.crane_bounds:
                    result[row['kind']+'Bounds'] = self.crane_bounds
                result['sample'] = dict(self.history.metrics.get(key,{}))
                if row['model']=='RTG':
                    result['rtg'] = yard_crane_directory({key:row},(),self.device_tasks,self.link,result['now'])[key]
                    site = str(row.get('site') or '').removeprefix('Yard_')
                    bay = str(result['rtg']['bay'] or '').lstrip('0')
                    layout = self.layouts.get(site,{})
                    entry = self.yards.get(site,{})
                    if site and bay and entry.get('updated') and entry.get('updated') == layout.get('updated') and not entry.get('failed'):
                        lanes = next((v for b,v in layout.get('bays',{}).items() if b.lstrip('0')==bay),None)
                        if lanes is not None:
                            result['section'] = dict(block=site,bay=bay,lanes=lanes,updated=layout['updated'])
                nearby = []
                for vehicle,truck in self.rows.items():
                    if truck.get('kind')!='vehicle' or truck.get('offSurface'):
                        continue
                    duration = self.history.metrics.get(vehicle,{}).get('waiting',0)
                    if duration < 30 or truck.get('info',{}).get('trackingState') == 'held':
                        continue
                    distance = math.hypot(truck['x']-row['x'],truck['y']-row['y'])
                    if distance <= 65:
                        nearby.append(dict(key=vehicle,name=truck['name'],distance=round(distance,1),
                                           seconds=round(duration),lane=truck.get('work_lane')))
                result['nearby'] = sorted(nearby,key=lambda v:-v['seconds'])
        return result

    def select(self, key, *, ship_top=False, qc_top=False, rtg_top=False, truck_top=False, device_view=None):
        row = (self.worker_layer.camera_row(key, time.time())
               if self.worker_layer and key.startswith('worker/') else self.rows.get(key))
        if device_view not in (None,'top','oblique'):
            return False
        if ship_top and (not row or row['model'] != 'SHIP'):
            return False
        if qc_top and (not row or row['model'] != 'QC'):
            return False
        if rtg_top and (not row or row['model'] != 'RTG'):
            return False
        if truck_top and (not row or row['model'] not in ('ITK','OTK') or
                          row.get('info',{}).get('trackingState') in ('held','stale','pending')):
            return False
        if key != 'overview' and (row is None or row.get('offSurface')):
            return False
        model = row['model'] if row else None
        if device_view and model in ROOF and row.get('info',{}).get('trackingState') in ('held','stale','pending'):
            return False
        # Keep the accepted pose if the device expires before the next Kit tick.
        self.highlight = None
        self.yard_frame = None
        top = device_view=='top'
        self.pending = (key, row, ship_top or (top and model=='SHIP'),
                        qc_top or rtg_top or (top and model in ('RTG','QC')),
                        truck_top or (top and model in ROOF), device_view)
        return True

    def update(self, rows, link, streams=None, broker='', yard=None, *, vehicle_roster=None):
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
        self.fleet.update(self.rows, vehicle_roster, self.device_tasks, link, time.time())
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
        if self.replay.active:
            if not self.pending:
                return
            self.replay.release()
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
            self.device_view = request[5]
            self.ship_top = request[2]
            self.crane_top = request[3]
            self.truck_top = request[4]
            self.truck_bounds = None
            self.crane_bounds = None
            self.ship_overlay = None
            self.focus = key
            if selected is None:
                selected = request[1]
            self.previous = None
            self.cab_side = self.qc_offset = self.motion_sample = None
            self.last_motion = -math.inf
            if self.focus == 'overview':
                self.focus = ''
                self.show_overview(self.device_view=='top')
                return
        elif self.focus and str(self.viewport.camera_path) != CAMERA:
            self.crane_bounds = None
            self.truck_bounds = None
            self.ship_overlay = None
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
            eta = self.arrival.active==self.focus
            pose_key = tuple(row.get(k) for k in ('x','y','yaw','length','model')) + (
                row.get('info', {}).get('deckZ'), moving, self.cab_side, eta)
            tool = self.capture_tool == self.focus
            if tool:
                pose_key += tuple(row.get('motion',{}).get(k) for k in ('contact_x','contact_y','display_z','trolley_m'))
            if self.ship_top:
                pose_key += (row.get('info', {}).get('shipWidthUsed'),)
            if self.crane_top or self.truck_top or self.device_view:
                pose_key += (bool(row.get('deck_load')),str(row.get('info',{}).get('withContainer')),)
                w,h = getattr(self.viewport,'resolution',None) or (1920,1080)
                if not w or not h:
                    w,h = 1920,1080
                aspect = w/h
                pose_key += (w,h)
            if pose_key != self.previous:
                if self.truck_top:
                    matrix, center, distance, self.truck_bounds = truck_frame(row, aspect)
                elif self.crane_top:
                    matrix, center, distance, self.crane_bounds = crane_frame(row,aspect)
                elif self.ship_top:
                    matrix, center, distance = ship_frame(row)
                elif self.device_view=='top':
                    matrix, center, distance = _small_device_top(row)
                else:
                    self.truck_bounds = None
                    matrix, center, distance = view_frame(row, tool, moving=moving, rtg_side=self.cab_side or -1,
                                                          qc_offset=self.qc_offset, clearance=self.clearance,eta=eta)
                    if self.device_view=='oblique' and not tool and not row.get('pin') and (
                            row['model'] in CAB_BADGES or row['model'] in ('RTG','QC')):
                        matrix,center,distance,bounds=_oblique_frame(row,aspect,matrix)
                        if row['model'] in ROOF:
                            self.truck_bounds=bounds
                        elif row['model'] in ('RTG','QC'):
                            self.crane_bounds=bounds
                if self.device_view or request:
                    camera=UsdGeom.Camera.Get(self.stage,CAMERA)
                    plan=self.device_view=='top' and not self.ship_top
                    with Usd.EditContext(self.stage,self.stage.GetSessionLayer()):
                        projection='orthographic' if plan else 'perspective'
                        gate=10.*distance if plan else 36.
                        for attr,value in ((camera.GetProjectionAttr(),projection),
                                           (camera.GetHorizontalApertureAttr(),gate),
                                           (camera.GetVerticalApertureAttr(),gate/aspect if plan else 20.25)):
                            if attr.Get()!=value:
                                attr.Set(value)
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
                if row['model']=='QC' and (self.crane_top or self.device_view=='oblique'):
                    camera = UsdGeom.Camera.Get(self.stage,CAMERA).GetCamera(Usd.TimeCode.Default())
                    self.crane_bounds = None if row.get('pin') or tool else _qc_bounds(row,camera,(w,h))
                self.previous = pose_key
            if request:
                self.viewport.camera_path = CAMERA
            if self.ship_top and (request or new_snapshot or not self.ship_overlay):
                # Kit's published world_to_ndc can still describe the previous
                # vessel. Use the transform authored in this tick instead.
                camera = UsdGeom.Camera.Get(self.stage, CAMERA).GetCamera(Usd.TimeCode.Default())
                w,h = getattr(self.viewport,'resolution',None) or (1920,1080)
                if w and h:
                    camera.verticalAperture = camera.horizontalAperture*h/w
                frustum = camera.frustum
                bounds = ship_bounds(self.rows, frustum.ComputeViewMatrix()*frustum.ComputeProjectionMatrix())
                rect = bounds.get(self.focus)
                self.ship_overlay = (self.focus, bounds) if rect and (
                    abs(rect[0]+rect[2]-1) < .01 and abs(rect[1]+rect[3]-1) < .01) else None

    def close(self):
        self.arrival.close()
        self.replay.close()
        if self.hud:
            self.hud.close()
            self.hud = None
        if str(self.viewport.camera_path) in (CAMERA, BAY_CAMERA, YARD_CAMERA, HOME_CAMERA):
            self.viewport.camera_path = OVERVIEW
        self._end_bay()
        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
            self.stage.RemovePrim(CAMERA)
            if self.stage.GetPrimAtPath(HOME_CAMERA):
                self.stage.RemovePrim(HOME_CAMERA)
            if self.stage.GetPrimAtPath(YARD_CAMERA):
                self.stage.RemovePrim(YARD_CAMERA)
            if self.stage.GetPrimAtPath(BAY_CAMERA):
                self.stage.RemovePrim(BAY_CAMERA)
            session = self.stage.GetSessionLayer()
            world = session.GetPrimAtPath('/World')
            if self._created_world_over and world and world.isInert:
                session.ScheduleRemoveIfInert(world)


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
    elif model in CAB_BADGES:
        x,z,_ = CAB_BADGES[model]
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
