"""Ground-level camera clearance for the surveyed Waisi monitor, in ENU metres."""
from collections import defaultdict
from itertools import islice
import json
import math
import struct

from port_mqtt_bridges import AXIS
from port_mqtt_clearance import ROOT, _building_hit, _cell, _intersects, _rect
from port_mqtt_steering import _parts
from port_mqtt_vehicle_frame import _body, _touch


# The whole footprint must stay on the union of the slabs. The shoulder
# barrier projects 43 cm inside the edge of each surveyed approach bridge.
_RADIUS = .36
_EDGE = .80
_HEAD = 1.95
_DIRECTIONS = tuple((math.cos(i*math.tau/16), math.sin(i*math.tau/16)) for i in range(16))


def _fixed_details(stage):
    """Include stationary cargo outside the 81 live blocks and quay furniture."""
    from pxr import Usd, UsdGeom
    grid = defaultdict(list)
    time = Usd.TimeCode.Default()
    bounds = UsdGeom.BBoxCache(time, ['default', 'render'])
    cache = UsdGeom.XformCache(time)
    pending = []
    paths = ['/World/WaisiSouth/'+name for name in ('VisualCargo', 'Chassis', 'Forklifts')]
    paths += ['/World/WaisiQuayDetail/'+name for name in ('Bollards', 'RescueStations')]
    west = stage.GetPrimAtPath('/World/WaisiWest')
    if west:
        paths.extend(child.GetPath().AppendChild('VisualStacks') for child in west.GetChildren()
                     if child.GetName().startswith('Block_'))
    for path in paths:
        inst = UsdGeom.PointInstancer.Get(stage, path)
        if not inst:
            continue
        # Expand each block once on approach. Entry from the overview must
        # not transform thousands of distant cargo instances in one frame.
        box = bounds.ComputeWorldBound(inst.GetPrim()).ComputeAlignedRange()
        left,bottom,_ = box.GetMin()
        right,top,_ = box.GetMax()
        pending.append((left-2.,bottom-2.,right+2.,top+2.,_instance_boxes(bounds, inst)))
    site = '/World/WaigaoqiaoReferenceFacilities/'
    storage = stage.GetPrimAtPath(site+'WesternService/VehicleStorage')
    if storage and storage.GetChild('Cars') and storage.GetChild('Pavement'):
        box = bounds.ComputeWorldBound(storage.GetChild('Pavement')).ComputeAlignedRange()
        left,bottom,_ = box.GetMin()
        right,top,_ = box.GetMax()
        pending.append((left, bottom, right, top, _parked_cars(storage.GetChild('Cars'))))
    public = stage.GetPrimAtPath(site+'PublicSpaces')
    if public:
        for group in public.GetChildren():
            if '_' in group.GetName():
                continue
            for prim in group.GetChildren():
                if prim.GetName().startswith('Public_hall'):
                    matrix = cache.GetLocalToWorldTransform(prim)
                    x, y, z = matrix.ExtractTranslation()
                    u, v, w = (matrix.GetRow3(i) for i in range(3))
                    _rect(grid, x, y, math.degrees(math.atan2(u[1],u[0])),
                          u.GetLength(), v.GetLength(), z+.5*w.GetLength()+1.)
    for path in ('/World/WaisiParking/Facilities/Ivory', site+'AccessControl/GateFront',
                 site+'AccessControl/GateRear'):
        obj = stage.GetPrimAtPath(path)
        if obj:
            box = bounds.ComputeWorldBound(obj).ComputeAlignedRange()
            if not box.IsEmpty():
                x, y, _ = box.GetMidpoint()
                length, width, _ = box.GetSize()
                _rect(grid, x, y, 0., length, width, box.GetMax()[2])
    # The parking booth, charger islands and lamp bases are separate flat
    # caps in a single curb mesh. Do not block the entire parking lot.
    curb = UsdGeom.Mesh.Get(stage, '/World/WaisiParking/Facilities/Curb')
    if curb:
        world = cache.GetLocalToWorldTransform(curb.GetPrim())
        axis = world.GetRow3(0)
        angle = math.degrees(math.atan2(axis[1], axis[0]))
        vertices = curb.GetPointsAttr().Get()
        ids = iter(curb.GetFaceVertexIndicesAttr().Get())
        for count in curb.GetFaceVertexCountsAttr().Get():
            points = [vertices[next(ids)] for _ in range(count)]
            if points and min(p[2] for p in points) > .1:
                xs, ys, _ = zip(*points)
                x, y, _ = world.Transform(((min(xs)+max(xs))*.5, (min(ys)+max(ys))*.5, 0.))
                _rect(grid, x, y, angle, max(xs)-min(xs), max(ys)-min(ys), max(p[2] for p in points))
    return grid, pending, bounds


def _parked_cars(cars):
    """The western storage lot has individual meshes facing along ±local Y."""
    from pxr import UsdGeom
    parent = UsdGeom.XformCache().GetLocalToWorldTransform(cars)
    a,b,_ = parent.GetRow3(0)
    yaw = math.degrees(math.atan2(b,a))
    models = {}
    for car in cars.GetChildren():
        style = car.GetName().split('_')[0]
        if style not in models:
            lo, hi = car.GetAttribute('extent').Get()
            models[style] = 2*max(abs(lo[0]), hi[0]), 2*max(abs(lo[1]), hi[1]), hi[2]
        length,width,height = models[style]
        x,y,z = parent.Transform(car.GetAttribute('xformOp:translate').Get())
        yield x,y,yaw+car.GetAttribute('xformOp:rotateZ').Get(),length,width,z+height


def _instance_boxes(bounds, inst):
    from pxr import Usd, UsdGeom
    time = Usd.TimeCode.Default()
    stage = inst.GetPrim().GetStage()
    prototypes = []
    for ref in inst.GetPrototypesRel().GetTargets():
        prim = stage.GetPrimAtPath(ref)
        box = bounds.ComputeUntransformedBound(prim).ComputeAlignedRange() if prim else None
        prototypes.append((tuple(box.GetMidpoint()), tuple(box.GetSize())) if box and not box.IsEmpty() else None)
    world = UsdGeom.XformCache(time).GetLocalToWorldTransform(inst.GetPrim())
    transforms = inst.ComputeInstanceTransformsAtTime(time, time)
    # All these instancers are upright, rigid transforms about Z. Read the
    # matrix buffer directly to avoid allocating thousands of Gf objects
    # while crossing the southern block for the first time.
    ox, oy, oz = world.ExtractTranslation()
    a, b, _ = world.GetRow3(0)
    yaw = math.atan2(b, a)
    matrices = struct.iter_unpack('16d', memoryview(transforms))
    for index, m in zip(inst.GetProtoIndicesAttr().Get(), matrices):
        if not 0 <= index < len(prototypes) or not prototypes[index]:
            continue
        (cx, cy, cz), (length, width, height) = prototypes[index]
        x = m[12]+cx*m[0]+cy*m[4]
        y = m[13]+cx*m[1]+cy*m[5]
        top = oz+m[14]+(cz+.5*height)*m[10]
        yield (ox+a*x-b*y, oy+b*x+a*y, math.degrees(yaw+math.atan2(m[1],m[0])),
               length*math.hypot(m[0],m[1]), width*math.hypot(m[4],m[5]), top)


def _buildings(stage):
    """Index the prim behind each footprint used by PortClearance."""
    data = ROOT/'doc/map/waigaoqiao_reference_footprints.json'
    footprints = json.loads(data.read_text(encoding='utf8'))['footprints'] if data.exists() else {}
    a,b = AXIS
    site = '/World/WaigaoqiaoReferenceFacilities/'
    buildings = {}
    for zone in ('Landside', 'Customs', 'WesternService', 'Quay'):
        group = stage.GetPrimAtPath(site+zone)
        for prim in group.GetChildren() if group else ():
            ring = footprints.get(prim.GetDisplayName())
            if ring:
                buildings[tuple((a*u-b*v,b*u+a*v) for u,v in ring)] = prim
    return buildings


class WalkSurface:
    """Only constrain the camera. Never move a device or retain a stale actor."""

    def __init__(self, layer):
        self.layer = layer
        self.clearance = layer.clearance
        self.details = None
        self.buildings = None
        self.roofs = {}
        # The Waisi roads, approaches and quay driving lanes share one
        # horizontal wearing surface. Ignore the tiny raised paint strips.
        self.ground = .045
        pavement = layer.stage.GetPrimAtPath('/World/QuayWorkLanePavement')
        if pavement:
            extent = pavement.GetAttribute('extent').Get()
            if extent and math.isfinite(extent[1][2]):
                self.ground = float(extent[1][2])

    def floor(self, x, y):
        """The pavement datum also keeps free flight above water between slabs."""
        return self.ground

    def _details(self, x, y):
        if self.details is None:
            self.details, self.pending, self.bounds = _fixed_details(self.layer.stage)
        for i in range(len(self.pending)-1, -1, -1):
            left, bottom, right, top, boxes = self.pending[i]
            distance = max(left-x, bottom-y, x-right, y-top)
            if distance > 25.:
                continue
            # Warm nearby blocks in small batches. On direct entry always
            # finish the current block before accepting a candidate position.
            for box in islice(boxes, 64) if distance > 0. else boxes:
                _rect(self.details, *box)
            if distance <= 0.:
                self.pending.pop(i)
        return self.details.get(_cell(x,y), ())

    def flight_floor(self, x, y):
        """Highest fixed surface under the lens, excluding traffic and gantries."""
        z = self.floor(x, y)
        foot = x, y, 1., 0., .15, .15
        for item in self._details(x, y):
            if item[-1] > z and _intersects((item,), *foot):
                z = item[-1]
        # The fleet's truck clearance reserves full blocks. For flying use
        # only individual boxes currently drawn, including real tier heights.
        if self.layer.stacks:
            for box in self.layer.stacks._near(x, y, 8.):
                if box.top > z and _touch(foot, _body((box.x, box.y, box.yaw), (box.length, 2.438), {})):
                    z = box.top
        for shape in self.clearance.buildings.get(_cell(x,y), ()) if self.clearance else ():
            if not _building_hit((shape,), *foot):
                continue
            if shape not in self.roofs:
                if self.buildings is None:
                    self.buildings = _buildings(self.layer.stage)
                # Only the gatehouse comes from a mesh instead of the survey.
                prim = self.buildings.get(tuple(shape.ring))
                if not prim:
                    prim = self.layer.stage.GetPrimAtPath('/World/WaigaoqiaoReferenceFacilities/AccessControl/GuardBooth')
                top = self.bounds.ComputeWorldBound(prim).ComputeAlignedRange().GetMax()[2] if prim else self.ground
                self.roofs[shape] = top
            z = max(z, self.roofs[shape])
        return z

    def _actors(self, x, y, reach):
        # Sample once per request on Kit's main thread. Only transform the
        # handful of vehicles close enough to reach the proposed path.
        layer = self.layer
        nearby = []
        for key, obj in layer.objects.items():
            if key in layer.hidden:
                continue
            row = obj[-1]
            if row.get('pin') or row.get('offSurface'):
                continue
            if abs(row['x']-x) > reach+12 or abs(row['y']-y) > reach+12:
                continue
            if key[0] != 'vehicle' and row['model'] != 'ECH':
                continue
            pose = row['x'], row['y'], row['yaw']
            if row['model'] == 'ECH':
                # Separate the chassis from the wider front spreader. Leave
                # the walking space by the narrower rear counterweight clear.
                t = math.radians(row['yaw'])
                c,s = math.cos(t), math.sin(t)
                for offset,length,width in ((-.27,6.06,3.57),(3.38,1.24,6.42)):
                    center = row['x']+offset*c, row['y']+offset*s, row['yaw']
                    nearby.append(_body(center,(length,width),{}))
                continue
            size = self.clearance.SIZE.get(row['model'], (7., 3.2))
            rig = layer.steering.get(key)
            if rig and rig.drawn:
                pose, cab, cab_size = _parts(row, size, rig.drawn)
                nearby.append(_body(cab, cab_size, {}))
            nearby.append(_body(pose, size, row))
            if key in layer.deferred:
                nearby.append(_body(layer.deferred[key][1:], size, row))
        if layer.inferred:
            for model, pose in layer.inferred.shown.values():
                nearby.append(_body(pose, self.clearance.SIZE[model], {}))
        if layer.stacks:
            for box, (bx, by, yaw, bottom) in layer.stacks.poses.items():
                if bottom < self.ground+_HEAD and bottom+box.height > self.ground:
                    nearby.append(_body((bx, by, yaw), (box.length, 2.44), {}))
        for drive in layer.drives.values():
            if drive.last_pose and drive.last_z < self.ground+_HEAD and drive.row:
                row = drive.row
                u, v = drive.last_pose[-2:]
                t = math.radians(row['yaw'])
                c, s = math.cos(t), math.sin(t)
                pose = row['x']+c*u-s*v, row['y']+s*u+c*v, row['yaw']
                nearby.append(_body(pose, (13.9, 2.7), {}))
        return nearby

    def _clear(self, x, y, actors):
        guard = self.clearance
        if not guard or not guard.surface.slabs:
            return False
        if not guard.surface.supports(x, y, 0., 2*_EDGE, 2*_EDGE):
            return False
        if guard.reason(x, y, 0., 2*_RADIUS, 2*_RADIUS):
            return False
        foot = x, y, 1., 0., _RADIUS, _RADIUS
        return (not _intersects(self._details(x, y), *foot)
                and not any(_touch(foot, other) for other in actors))

    def clear(self, x, y):
        return bool(self.clearance and math.isfinite(x) and math.isfinite(y)
                    and self._clear(x, y, self._actors(x, y, 0.)))

    def landing(self, x, y):
        """Find a clear nearby point only on explicit entry or obstruction recovery."""
        if not self.clearance or not math.isfinite(x) or not math.isfinite(y):
            return None
        actors = self._actors(x, y, 160.)
        if self._clear(x, y, actors):
            return x, y, self.floor(x, y)
        for radius in (.8, 1.6, 3., 5., 8., 12., 16., 22., 32., 48., 72., 100., 128., 160.):
            for a, b in _DIRECTIONS:
                px, py = x+radius*a, y+radius*b
                if self._clear(px, py, actors):
                    return px, py, self.floor(px, py)
        return None

    def move(self, x, y, dx, dy):
        """Subdivide even a long camera tick to catch poles, vehicles and railings."""
        distance = math.hypot(dx, dy)
        if (not self.clearance or not math.isfinite(x) or not math.isfinite(y)
                or not math.isfinite(distance) or distance > 120.):
            return x, y, self.floor(x,y), True
        actors = self._actors(x, y, distance)
        if not self._clear(x, y, actors):
            return x, y, self.floor(x,y), True
        if not distance:
            return x, y, self.floor(x,y), False
        steps = max(1, math.ceil(distance/.24))
        dx, dy = dx/steps, dy/steps
        blocked = False
        for _ in range(steps):
            if self._clear(x+dx, y+dy, actors):
                x, y = x+dx, y+dy
            else:
                blocked = True
                # Slide along an edge without accelerating or teleporting.
                if dx and dy and self._clear(x+dx, y, actors):
                    x += dx
                elif dx and dy and self._clear(x, y+dy, actors):
                    y += dy
                else:
                    break
        return x, y, self.floor(x,y), blocked
