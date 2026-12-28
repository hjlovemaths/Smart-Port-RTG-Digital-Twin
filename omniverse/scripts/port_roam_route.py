"""Camera poses for the Waisi monitor, in metres and clockwise degrees from north."""
from dataclasses import dataclass
import math

from pxr import Gf, UsdGeom


def clamp(value, low, high):
    return min(high, max(low, value))


def turn(start, end):
    return (end-start+180.) % 360. - 180.


@dataclass(frozen=True)
class Pose:
    eye: Gf.Vec3d
    yaw: float
    pitch: float
    distance: float
    focal: float

    @classmethod
    def read(cls, stage, path):
        camera = UsdGeom.Camera.Get(stage, path)
        if not camera:
            raise ValueError('港区相机尚未就绪')
        prim = camera.GetPrim()
        matrix = UsdGeom.XformCache().GetLocalToWorldTransform(prim)
        eye = matrix.ExtractTranslation()
        direction = -matrix.TransformDir(Gf.Vec3d.ZAxis()).GetNormalized()
        yaw = math.degrees(math.atan2(direction[0], direction[1]))
        pitch = math.degrees(math.asin(clamp(direction[2], -1., 1.)))
        if abs(pitch) > 89.9:
            right = matrix.TransformDir(Gf.Vec3d.XAxis())
            yaw = math.degrees(math.atan2(-right[1], right[0]))
        center = prim.GetAttribute('omni:kit:centerOfInterest').Get()
        if center is None:
            center = prim.GetAttribute('smartport:navigationCenter').Get()
        distance = (eye-center).GetLength() if center is not None else max(25., eye[2])
        # Use one 36 mm gate even when the authored overview uses a 0.36 gate.
        focal = 36. * camera.GetFocalLengthAttr().Get()/max(.001, camera.GetHorizontalApertureAttr().Get())
        return cls(eye, yaw, clamp(pitch,-89.9,89.9), max(1.,distance), clamp(focal,12.,120.))

    @classmethod
    def looking(cls, eye, target, focal=30.):
        delta = target-eye
        return cls(eye, math.degrees(math.atan2(delta[0], delta[1])),
                   math.degrees(math.atan2(delta[2], math.hypot(*delta[:2]))),
                   delta.GetLength(), focal)

    def forward(self):
        a, b = math.radians(self.yaw), math.radians(self.pitch)
        return Gf.Vec3d(math.sin(a)*math.cos(b), math.cos(a)*math.cos(b), math.sin(b))

    def center(self):
        return self.eye + self.forward()*self.distance

    def blend(self, other, fraction):
        if fraction >= 1.:
            return other
        u = 1.-fraction
        return Pose(self.eye*u + other.eye*fraction, self.yaw+fraction*turn(self.yaw,other.yaw),
                    self.pitch*u+other.pitch*fraction, self.distance*u+other.distance*fraction,
                    self.focal*u+other.focal*fraction)


class Flight:
    """Climb out over the port before traversing it, then ease into the new pose."""

    def __init__(self, pose, destination):
        self.start = pose
        self.destination = destination
        self.bearing = pose.yaw + turn(pose.yaw,destination.yaw)
        self.elapsed = 0.
        length = (pose.eye-destination.eye).GetLength()
        self.duration = clamp(1.4 + math.sqrt(length)*.135, 1.6, 8.)
        self.apex = max(pose.eye[2], destination.eye[2], min(310., 100.+length*.18))

    def step(self, dt, destination=None):
        if destination is not None:
            self.destination = destination
            # A turning truck can cross the +/-180 degree boundary while
            # the camera approaches it. Keep the same continuous arc.
            self.bearing += turn(self.bearing,destination.yaw)
        self.elapsed += dt
        t = min(1., self.elapsed/self.duration)
        if t >= 1.:
            return self.destination, True
        def ease(f):
            u = clamp(f, 0., 1.)
            return u*u*(3.-2.*u)
        # Use separate clocks for bearing and for horizontal travel. Most
        # of the ascent happens directly above the initial observation point.
        blend = ease(t)
        pose = self.start.blend(self.destination, blend)
        depart = .19 if self.start.eye[2] < 80. else 0.
        arrive = .81 if self.destination.eye[2] < 80. else 1.
        xy = self.start.blend(self.destination, ease((t-depart)/(arrive-depart))).eye
        z = (self.start.eye[2] + (self.apex-self.start.eye[2])*ease(t/.32)
             + (self.destination.eye[2]-self.apex)*ease((t-.68)/.32))
        yaw = self.start.yaw+(self.bearing-self.start.yaw)*blend
        # Keep the port in frame between two low, nearly horizontal shots.
        pitch = pose.pitch + min(0.,-48.-pose.pitch)*math.sin(math.pi*t)**2
        return Pose(Gf.Vec3d(xy[0],xy[1],z),yaw,pitch,pose.distance,pose.focal), False


def map_destination(stage, bounds, payload):
    if 'yard_id' in payload:
        from smartport.agent_panel.device_locations import map_yard_bounds
        (x0,y0,x1,y1), _ = map_yard_bounds(stage,payload['yard_id'])
        x, y = .5*(x0+x1), .5*(y0+y1)
        height = clamp(max(x1-x0, y1-y0)*1.28, 78., 480.)
        label = '停车场' if payload['yard_id']=='southeast-parking' else payload['yard_id']+' 堆场'
    else:
        left,bottom,right,top = bounds
        x, y = left+payload['x']*(right-left), top-payload['y']*(top-bottom)
        height, label = 105., '地图选点'
    center = Gf.Vec3d(x,y,0.)
    return Pose.looking(center+Gf.Vec3d(-.22*height,-.62*height,height), center, 24.), label


class Tour:
    """Build each stop from current observations. Never chain unrelated tasks as one load."""
    STOPS = ('overview', 'rtg', 'vehicle', 'bridge', 'qc', 'ship')

    def __init__(self, view, home, surface=None):
        self.view = view
        self.home = home
        self.surface = surface
        self.lift = 0.
        self.checked = None
        self.index = -1
        self.key = self.preferred = ''
        self.offset = None
        self.bridge = None
        self.label = ''
        self.dwell = 0.
        bridge = UsdGeom.Mesh.Get(view.stage, '/World/Bridge_03')
        if bridge:
            extent = bridge.GetExtentAttr().Get()
            if extent:
                point = UsdGeom.XformCache().GetLocalToWorldTransform(bridge.GetPrim()).Transform(
                    Gf.Vec3d((extent[0]+extent[1])*.5))
                self.bridge = Pose.looking(point+Gf.Vec3d(18.,-122.,84.), point)

    @staticmethod
    def valid(row):
        if not row or row.get('pin') or row.get('offSurface'):
            return False
        if not all(isinstance(row.get(k),(float,int)) and math.isfinite(row[k]) for k in ('x','y','yaw')):
            return False
        info = row.get('info') or {}
        if info.get('trackingState') in ('held','stale','pending') or info.get('berthHeld'):
            return False
        if row['kind'] in ('rtg','qc'):
            return (row.get('motion') or {}).get('state') == 'live' and row['model'] in ('RTG','QC')
        return row['model'] in ('AIV','ITK','OTK','SHIP')

    def _score(self, item):
        from port_mqtt_view import _vehicle_speed
        key, row = item
        motion = row.get('motion') or {}
        info = row.get('info') or {}
        return (key == self.preferred, bool(motion.get('load') or row.get('deck_load')),
                bool(motion.get('deck_vehicle') or motion.get('travel') or info.get('cranes')),
                str(info.get('sosWorkStatus')) == '1', bool(row.get('good')),
                (_vehicle_speed(row) or 0.) > .2, key)

    def advance(self):
        from port_mqtt_view import _cab_side, _quay_offset
        self.key = ''
        self.dwell = 0.
        self.lift = 0.
        self.checked = None
        for _ in self.STOPS:
            self.index = (self.index+1) % len(self.STOPS)
            kind = self.STOPS[self.index]
            if kind == 'overview':
                self.label = '全港全景'
                return self.home
            if kind == 'bridge':
                if self.bridge:
                    self.label = '引桥'
                    return self.bridge
                continue
            if self.view.link != 'subscribed':
                continue
            rows = self.view.rows
            candidates = [(k,r) for k,r in rows.items() if r['kind']==kind and self.valid(r)]
            if not candidates:
                continue
            self.key, row = max(candidates, key=self._score)
            self.preferred = ''
            if kind == 'rtg':
                self.offset = _cab_side(row, rows.values()) or -1
                truck = row['motion'].get('deck_vehicle')
                if truck:
                    self.preferred = 'vehicle/'+truck
            elif kind == 'qc':
                self.offset = _quay_offset(row, rows.values())
                ship = row['motion'].get('load_ship')
                if ship:
                    self.preferred = 'ship/'+ship
            self.label = {'rtg':'场桥','qc':'岸桥','ship':'在泊船舶','vehicle':row['model']}[kind]+' '+row['name']
            return self.current()
        return self.home

    def current(self):
        from port_mqtt_view import view_frame
        if not self.key:
            return self.bridge if self.STOPS[self.index]=='bridge' else self.home
        row = self.view.rows.get(self.key)
        if self.view.link != 'subscribed' or not self.valid(row):
            return None
        kind = row['kind']
        if kind == 'vehicle':
            angle = math.radians(row['yaw'])
            c, s = math.cos(angle), math.sin(angle)
            target = Gf.Vec3d(row['x'],row['y'],2.)
            return self._frame(target+Gf.Vec3d(-26*c-5*s,-26*s+5*c,16.),target,30.)
        matrix, target, _ = view_frame(row, rtg_side=self.offset if kind=='rtg' else -1,
                                       qc_offset=self.offset if kind=='qc' else None)
        if kind == 'rtg':
            return self._frame(matrix.ExtractTranslation(),target,34.)
        return Pose.looking(matrix.ExtractTranslation(), target, 34.)

    def _frame(self, eye, target, focal):
        # A truck can be clear of a stack while the line of sight crosses
        # that stack. Raise just this shot, holding the correction to avoid
        # bobbing as the truck passes individual container corners.
        if self.surface and (self.checked is None or (self.checked-eye).GetLength() > 1.):
            self.checked = eye
            steps = math.ceil((target-eye).GetLength()/1.2)
            for i in range(steps):
                u = i/steps
                x,y,z = eye*(1.-u)+target*u
                gap = self.surface.flight_floor(x,y)+.6-z
                if gap > 0.:
                    self.lift = max(self.lift,min(48.,gap/(1.-u)))
        return Pose.looking(eye+Gf.Vec3d(0.,0.,self.lift),target,focal)
