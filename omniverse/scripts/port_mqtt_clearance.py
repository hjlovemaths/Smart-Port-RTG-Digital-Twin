"""Display-only clearance against the registered port, including moving cranes."""
from collections import defaultdict
from functools import lru_cache
import json
import math
from pathlib import Path

from pxr import UsdGeom
from port_mqtt_surface import DeckSurface, _Slab, _segments
from port_mqtt_vehicle_frame import _body, _touch
from port_mqtt_direction import DividedRoads, RoadFlow


ROOT = Path(__file__).resolve().parents[2]
CELL = 25.
_MAX_POSES = 4096


def _cell(x,y):
    return math.floor(x/CELL),math.floor(y/CELL)


def _insert(grid, bounds, item):
    x0,y0,x1,y1 = bounds
    # Longest vehicle including a rear overhang has a radius below 10 m.
    i,j = _cell(x0-10.,y0-10.)
    u,v = _cell(x1+10.,y1+10.)
    for x in range(i,u+1):
        for y in range(j,v+1):
            grid[x,y].append(item)


def _rect(grid,x,y,yaw,length,width,reason):
    t = math.radians(yaw)
    a,b = math.cos(t),math.sin(t)
    h,w = length*.5,width*.5
    dx,dy = abs(a)*h+abs(b)*w,abs(b)*h+abs(a)*w
    _insert(grid,(x-dx,y-dy,x+dx,y+dy),(x,y,a,b,h,w,reason))


def _intersects(items,x,y,c,s,l,w):
    for cx,cy,a,b,h,k,reason in items:
        dx,dy = x-cx,y-cy
        dot,cross = abs(a*c+b*s),abs(a*s-b*c)
        if (abs(a*dx+b*dy)<h+l*dot+w*cross and abs(a*dy-b*dx)<k+l*cross+w*dot
                and abs(c*dx+s*dy)<l+h*dot+k*cross and abs(c*dy-s*dx)<w+h*cross+k*dot):
            return reason
    return None


def _building_hit(shapes,x,y,c,s,l,w):
    for shape in shapes:
        if shape.contains(x,y):
            return True
        for (u,v),(p,q) in _segments(shape.ring):
            dx,dy = (u+p)*.5-x,(v+q)*.5-y
            a,b = (p-u)*.5,(q-v)*.5
            dot,cross = abs(c*a+s*b),abs(c*b-s*a)
            if (abs(c*dx+s*dy)<l+dot and abs(c*dy-s*dx)<w+cross
                    and abs(a*dy-b*dx)<l*cross+w*dot):
                return True
    return False


def _fixed(stage):
    from port_mqtt_bridges import AXIS
    a,b = AXIS
    buildings,fixtures = defaultdict(list),defaultdict(list)
    mast_centres = []
    site = '/World/WaigaoqiaoReferenceFacilities/'
    data = ROOT/'doc/map/waigaoqiao_reference_footprints.json'
    if data.exists():
        footprints = json.loads(data.read_text(encoding='utf8'))['footprints']
        for zone in ('Landside','Customs','WesternService','Quay'):
            group = stage.GetPrimAtPath(site+zone)
            for prim in group.GetChildren() if group else ():
                if prim.GetName() in ('OpenLot','RoadsideParking','TurningCircle','NorthGrove',
                                      'SouthGrove','VehicleStorage','RecreationCourt','InspectionDeck'):
                    continue
                ring = footprints.get(prim.GetDisplayName())
                if ring:
                    shape = _Slab([(a*u-b*v,b*u+a*v) for u,v in ring])
                    _insert(buildings,shape.bounds,shape)
    # Each surveyed mesh batches many disconnected poles and bases.
    # Bound the individual low parts, not the whole yard-spanning mesh.
    cache = UsdGeom.XformCache()
    booth = stage.GetPrimAtPath(site+'AccessControl/GuardBooth/Foundation')
    if booth:
        transform = cache.GetLocalToWorldTransform(booth)
        vertices = booth.GetAttribute('points').Get()
        floor = min(p[2] for p in vertices)
        shape = _Slab([tuple(transform.Transform(p))[:2] for p in vertices if p[2]==floor])
        _insert(buildings,shape.bounds,shape)
    # Detailed light poles have a separate base in the reference layer.
    # Bound the low footing, not the luminaire suspended over a lane.
    for zone in ('Road','Yard'):
        lights = stage.GetPrimAtPath(site+'Lighting/'+zone)
        for lamp in lights.GetChildren() if lights else ():
            base = lamp.GetChild('Footing' if zone=='Yard' else 'Detail_A6A8A1')
            if not base or UsdGeom.Imageable(base).ComputeVisibility()=='invisible':
                continue
            transform = cache.GetLocalToWorldTransform(base)
            points = [transform.Transform(p) for p in base.GetAttribute('points').Get()]
            if points:
                xs,ys,_ = zip(*points)
                centre = (min(xs)+max(xs))*.5,(min(ys)+max(ys))*.5
                if zone == 'Yard':
                    mast_centres.append(centre)
                _rect(fixtures,*centre,0.,
                      max(xs)-min(xs)+.06,max(ys)-min(ys)+.06,'fixture')
    for name in ('IECS_platform','IECS_pillar','IECS_poles'):
        prim = stage.GetPrimAtPath('/World/'+name)
        if not prim or UsdGeom.Imageable(prim).ComputeVisibility()=='invisible':
            continue
        mesh = UsdGeom.Mesh(prim)
        indices = mesh.GetFaceVertexIndicesAttr().Get()
        features = prim.GetAttribute('primvars:source_feature_index').Get()
        if not features:
            continue
        by_id,offset = defaultdict(set),0
        for fid,n in zip(features,mesh.GetFaceVertexCountsAttr().Get()):
            by_id[fid].update(indices[offset:offset+n])
            offset+=n
        matrix = cache.GetLocalToWorldTransform(prim)
        points = [matrix.Transform(v) for v in mesh.GetPointsAttr().Get()]
        for group in by_id.values():
            low = [points[i] for i in group if points[i][2]<=4.85]
            if not low or max(points[i][2] for i in group)<.15:
                continue
            # Most bases follow the diagonal stack roads. An ENU-aligned
            # bounding box would also occupy parts of the neighbouring lane.
            def box(angle):
                c,s = math.cos(angle),math.sin(angle)
                xs,ys = zip(*[(p[0]*c+p[1]*s,p[1]*c-p[0]*s) for p in low])
                u,v = (min(xs)+max(xs))*.5,(min(ys)+max(ys))*.5
                l,w = max(xs)-min(xs),max(ys)-min(ys)
                return l*w,(u*c-v*s,u*s+v*c,math.degrees(angle),l+.16,w+.16)
            _,shape = min(box(angle) for angle in (0.,math.radians(-32.09),math.atan2(b,a)))
            _rect(fixtures,*shape,'fixture')
    return buildings,fixtures,mast_centres


@lru_cache(maxsize=1)
def _roads():
    from port_mqtt_lanes import LaneMap
    from waigaoqiao_iecs import LocalENU,shapefile_features
    return LaneMap(shapefile_features(ROOT/'doc/map/iecs/lane_vector.shp'),
                   LocalENU(121.6457,31.3348))


@lru_cache(maxsize=1)
def _divided_roads():
    from waigaoqiao_iecs import shapefile_features
    paint = ROOT/'doc/map/iecs/lane_divider.shp'
    yellow = {p['ldid'] for p,_ in shapefile_features(paint)
              if p.get('color')=='2' and p.get('logical')=='1'} if paint.is_file() else set()
    return DividedRoads(_roads(), yellow)


class YardMedians:
    """Close the entire strip between two RTG work lanes when it carries light poles."""
    def __init__(self, roads, mast_centres):
        self.grid = defaultdict(list)
        self.sides = {}
        groups = defaultdict(dict)
        for cell in roads.cells.values():
            for segment in cell:
                if segment[6] in roads.yard_spans:
                    groups[segment[7]][segment[8]] = segment
        for group in groups.values():
            if set(group) != {'1','2','3'}:
                continue
            x,y,a,b,length,_,lane,_,_ = group['2']
            outside = group['1'],group['3']
            if any(a*s[2]+b*s[3] < .999 for s in outside):
                continue
            if not any(0. <= (u-x)*a+(v-y)*b <= length and abs((v-y)*a-(u-x)*b)<1.
                       for u,v in mast_centres):
                continue
            # The GIS middle lane includes the adjacent wheel guides. Keep
            # enough clearance for an AIV on the actual narrower work axes.
            _rect(self.grid, x+a*length/2, y+b*length/2, math.degrees(math.atan2(b,a)),
                  length, 7.4, lane)
            self.sides[lane] = outside
        self.lane_ids = frozenset(self.sides)

    def alternatives(self, row, size, previous):
        x,y,yaw = row['x'],row['y'],row['yaw']
        c,s = math.cos(math.radians(yaw)),math.sin(math.radians(yaw))
        lane = _intersects(self.grid.get(_cell(x,y),()),x,y,c,s,size[0]/2,size[1]/2)
        if not lane or row.get('work_lane') or row.get('deck_alignment'):
            return
        # Preserve the longitudinal station. Never jump across the masts
        # to pass a stopped truck on the other side.
        choices = []
        rx,ry,_ = row.get('_roadFix',(x,y,yaw))
        for sx,sy,a,b,length,_,_,road,num in self.sides[lane]:
            dot = a*c+b*s
            station = (x-sx)*a+(y-sy)*b
            if abs(dot)<.94 or not -1. <= station <= length+1.:
                continue
            tx,ty = sx+station*a,sy+station*b
            if previous:
                px,py,_ = previous[1]
                if abs((px-tx)*b-(py-ty)*a)>8. and math.hypot(px-x,py-y)<32.:
                    continue
            info = row.get('info',{})
            hint = (info.get('reportedRoad')==road and info.get('reportedLane')==num
                    and abs(row.get('timestamp',0)-info.get('laneTimestamp',0))<=2000)
            distance = abs((rx-tx)*b-(ry-ty)*a)
            angle = (math.degrees(math.atan2(b,a))+(180. if dot<0 else 0.))%360.
            choices.append((not hint,distance,num,(tx,ty,angle)))
        for _,_,number,pose in sorted(choices):
            yield pose,number


class PortClearance:
    def __init__(self,stage,yard):
        self.yard = yard
        self.SIZE = yard.SIZE
        self.surface = DeckSurface.from_stage(stage)
        self.buildings,self.fixtures,masts = _fixed(stage)
        self.cranes = defaultdict(list)
        self._reasons = {}
        self.stock = None
        self.last = {}
        self.roads = _roads()
        self.medians = YardMedians(self.roads,masts)
        self.flow = RoadFlow(_divided_roads())

    def equipment(self,rows):
        # Crane feet and overhanging boxes can move under a stopped vehicle.
        self._reasons.clear()
        self.cranes.clear()
        if self.stock:
            for yard in self.stock.yards.values():
                for box in yard.overhangs:
                    if box.slot not in yard.hidden:
                        _rect(self.cranes,box.x,box.y,box.yaw,box.length+.06,2.498,'overhang')
        for row in rows:
            if row['model'] not in ('QC','RTG') or row.get('pin') or not row.get('site'):
                continue
            yaw = row['yaw']
            t = math.radians(yaw)
            a,b = math.cos(t),math.sin(t)
            # Envelopes of the CAD vertices below 4.85 m. Leave the work
            # lane between the legs open, including the 23.47 m RTG model.
            if row['model']=='QC':
                feet = ((-14.18,21.8,1.62),(14.18,21.8,1.62))
            else:
                trim = .34 if row.get('template')=='RTG1C' else 0.
                feet = ((-12.17+trim,12.4,2.80),(12.305-trim,12.4,1.96))
            x, y = row['x'], row['y']
            along = across = 0.
            if '_gantry_from' in row:
                # Reserve both feet over the entire displayed stroke, so
                # interpolation never opens a gap ahead of the moving CAD.
                ox, oy = row['_gantry_from']
                dx, dy = x-ox, y-oy
                along, across = abs(a*dx+b*dy), abs(a*dy-b*dx)
                x, y = .5*(x+ox), .5*(y+oy)
            for lateral,length,width in feet:
                _rect(self.cranes,x-b*lateral,y+a*lateral,yaw,
                      length+along,width+across,row['model'].lower())

    def reserve_quay_alignment(self,row,offset):
        """Cover the swept feet for a temporary along-rail display shift."""
        if not offset:
            return
        a,b = math.cos(math.radians(row['yaw'])),math.sin(math.radians(row['yaw']))
        x,y = row['x']+.5*a*offset,row['y']+.5*b*offset
        self._reasons.clear()
        for side in (-14.18,14.18):
            _rect(self.cranes,x-b*side,y+a*side,row['yaw'],21.8+abs(offset),1.62,'qc')

    def reason(self,x,y,yaw,length,width):
        # Protection, interpolation and steering recheck the same footprints.
        # Keep exact poses and dimensions, including overhangs and cab turns.
        pose = x,y,yaw,length,width
        if pose in self._reasons:
            return self._reasons[pose]
        result = self._reason(x,y,yaw,length,width)
        if len(self._reasons) >= _MAX_POSES:
            self._reasons.clear()
        self._reasons[pose] = result
        return result

    def _reason(self,x,y,yaw,length,width):
        if self.yard.overlaps(x,y,yaw,length,width):
            return 'yard'
        if not self.surface.supports(x,y,yaw,length,width):
            return 'water'
        key = _cell(x,y)
        if (key not in self.cranes and key not in self.fixtures and key not in self.buildings
                and key not in self.medians.grid):
            return None
        t = math.radians(yaw)
        args = x,y,math.cos(t),math.sin(t),length*.5,width*.5
        crane = _intersects(self.cranes.get(key,()),*args)
        if crane:
            return crane
        if _intersects(self.medians.grid.get(key,()),*args):
            return 'poleStrip'
        return (_intersects(self.fixtures.get(key,()),*args)
                or ('building' if _building_hit(self.buildings.get(key,()),*args) else None))

    def overlaps(self,x,y,yaw,length,width):
        return bool(self.reason(x,y,yaw,length,width))

    def _alternatives(self,row,reason):
        from port_mqtt_lanes import CELL as road_cell
        x,y,yaw = row['x'],row['y'],row['yaw']
        c,s = math.cos(math.radians(yaw)),math.sin(math.radians(yaw))
        # Small corner/tyre encroachments can usually be resolved in lane.
        for distance in (.18,.40,.70,1.,1.35):
            for sign in (1,-1):
                yield (x-s*sign*distance,y+c*sign*distance,yaw),None
        # Do not invent a new lane for a verified handoff or bridge deck.
        if row.get('work_lane') or row.get('deck_alignment') or (row.get('bridge') and reason!='water'):
            return
        if row.get('quay'):
            from port_mqtt_quay import AXIS,CENTERS,local
            a,b = AXIS
            u,v = local(x,y)
            for j,z in sorted(enumerate(CENTERS),key=lambda pair:abs(pair[1]-v)):
                if abs(z-v)<=2.5:
                    yield (u*a-z*b,u*b+z*a,yaw),str(j+1)
            return
        key = math.floor(x/road_cell),math.floor(y/road_cell)
        choices = []
        for sx,sy,a,b,length,_,lane,road,num in self.roads.cells.get(key,()):
            if lane in self.medians.lane_ids:
                continue
            dot = c*a+s*b
            if abs(dot)<.94:
                continue
            t = (x-sx)*a+(y-sy)*b
            if not 0<=t<=length:
                continue
            cross = abs((x-sx)*b-(y-sy)*a)
            approach = reason=='water' and lane in self.roads.bridge_lanes
            if (approach or road in self.flow.roads.opposite) and row['model']!='AIV' and dot<0:
                continue
            if cross>(13. if approach else 7.):
                continue
            # Junction connectors can support a nearby fix but cannot be
            # used to justify a whole-lane displacement.
            street = lane in self.roads.public_lanes and (dot>.98 or row['model']=='AIV')
            if (cross>2.5 and not approach and not street
                    and lane not in self.roads.yard_lanes and lane not in self.roads.through_lanes):
                continue
            angle = (math.degrees(math.atan2(b,a))+(180. if dot<0 else 0.))%360.
            choices.append((cross+15*(1-abs(dot)),(sx+t*a,sy+t*b,angle),num))
        for _,pose,number in sorted(choices):
            yield pose,number

    def protect(self,rows,now):
        """Constrain display poses only. Never feed a correction back to the PLC."""
        self.equipment(rows)
        vehicles = [r for r in rows if r['kind']=='vehicle']
        bodies = {v['name']:_body((v['x'],v['y'],v['yaw']),self.SIZE[v['model']],v)
                  for v in vehicles if not v.get('pin')}
        self.flow.apply(vehicles,self,bodies)
        fresh = {}
        for row in vehicles:
            name = row['name']
            x,y,yaw = row['x'],row['y'],row['yaw']
            size = self.SIZE[row['model']]
            if row.get('pin'):
                if not self.surface.supports(x,y,yaw,*size):
                    row.update(offSurface=True,pinReason='water')
                continue
            reason = self.reason(x,y,yaw,*size)
            if reason=='yard':
                # The lane tracker already applies the stronger evidence
                # gates for stacks. Never defeat them with a nearby road.
                row.update(pin=True,pinReason='yard',yardGuard='blocked')
                bodies.pop(name,None)
                continue
            previous = self.last.get(name)
            if row.get('laneCorrection'):
                # A pre-correction obstacle offset may lie across the median.
                previous = None
            advance = 0.
            last_offset = None
            if previous and 0<=now-previous[0]<2.:
                last_offset = previous[2]
                lastx,lasty,old_yaw = previous[1]
                if last_offset:
                    lastx -= last_offset[0]
                    lasty -= last_offset[1]
                if abs((old_yaw-yaw+180.)%360.-180.)<10.:
                    advance = math.hypot(x-lastx,y-lasty)
                else:
                    last_offset = None
            speed = (row.get('info') or {}).get('vehicleSpeed')
            speed = speed if type(speed) in (float,int) and .5<speed<18 else 0.
            look = 0.
            # Look ahead only on a measured straight run. An intersection
            # or stopped vehicle is not an invitation to choose another lane.
            if ((advance>.1 or not previous) and speed and not row.get('work_lane') and not row.get('quay')
                    and not row.get('bridge') and not row.get('quayEdge')):
                angle = math.radians(yaw)
                c,s = math.cos(angle),math.sin(angle)
                travel = c*(x-lastx)+s*(y-lasty) if previous else 1.
                if abs(travel)>.97*advance:
                    look = math.copysign(min(17.,2.*speed),travel)
            ahead = self.reason(x+c*look,y+s*look,yaw,*size) if look else None
            if ahead in ('yard','poleStrip'):
                ahead = None
            if not reason and not ahead and not last_offset:
                fresh[name] = (now,(x,y,yaw),None)
                continue
            def available(pose):
                if self.overlaps(*pose,*size):
                    return False
                # A clear endpoint across both RTG rails is not a valid
                # lane change. Verify the approach from the previous fix.
                if last_offset:
                    ox,oy,heading = previous[1]
                    dx,dy = pose[0]-ox,pose[1]-oy
                    turn = (pose[2]-heading+180.)%360.-180.
                    distance = math.hypot(dx,dy)
                    if 1.<distance<22. and abs(turn)<35.:
                        t = math.radians(heading+turn*.5)
                        if abs(dy*math.cos(t)-dx*math.sin(t))>max(2.5,.38*distance):
                            return False
                        steps = math.ceil(distance/1.5)
                        for i in range(1,steps):
                            f = i/steps
                            if self.overlaps(ox+f*dx,oy+f*dy,heading+f*turn,*size):
                                return False
                body = _body(pose,size,row)
                return not any(_touch(body,b) for k,b in bodies.items() if k!=name)
            chosen = None
            offset_x,offset_y = (last_offset[:2] if last_offset else (0.,0.))
            hazard = reason or ahead or last_offset[4]
            def clear_ahead(pose):
                return not look or not self.overlaps(pose[0]+c*look,pose[1]+s*look,pose[2],*size)
            if last_offset and (reason or ahead) and hazard!='poleStrip':
                dx,dy,angle,number,_ = last_offset
                candidate = x+dx,y+dy,angle
                if available(candidate) and clear_ahead(candidate):
                    chosen = candidate,number
            if not chosen and (reason or ahead):
                fallback = None
                aligned = None
                candidates = (self.medians.alternatives(row,size,previous if previous and 0<=now-previous[0]<2. else None)
                              if hazard=='poleStrip' else self._alternatives(row,hazard))
                for pose,number in candidates:
                    if available(pose):
                        fallback = fallback or (pose,number)
                        if clear_ahead(pose):
                            aligned = aligned or (pose,number)
                            # On unregistered through roads prefer a clear
                            # surveyed lane over zigzagging between fixtures.
                            if number or row.get('number') or not look:
                                chosen = pose,number
                                break
                chosen = chosen or aligned
                if reason and not chosen:
                    chosen = fallback
            if not reason:
                # Ramp lane corrections in and out using actual travel.
                # Never pull a parked vehicle sideways as a crane passes.
                tx,ty = chosen[0][:2] if chosen else (x,y)
                ex,ey = tx-x-offset_x,ty-y-offset_y
                change = math.hypot(ex,ey)
                if previous and speed and change>.22*advance:
                    scale = .22*advance/change
                    soft = (x+offset_x+ex*scale,y+offset_y+ey*scale,yaw)
                    if available(soft):
                        chosen = soft,None
                    elif last_offset and available((x+offset_x,y+offset_y,yaw)):
                        chosen = (x+offset_x,y+offset_y,yaw),last_offset[3]
                if not chosen or math.hypot(chosen[0][0]-x,chosen[0][1]-y)<.02:
                    fresh[name] = (now,(x,y,yaw),None)
                    continue
            if chosen:
                (tx,ty,heading),number = chosen
                dist = math.hypot(tx-x,ty-y)
                row.update(x=tx,y=ty,yaw=heading,
                           obstacleGuard=dict(reason=hazard,shift=round(dist,2)))
                if number is not None:
                    row.update(number=number,source='nearest')
                if hazard=='poleStrip' and number:
                    row.update(shift=round(dist,2),poleStrip=dict(kind='lane',number=number,shift=round(dist,2)))
                fresh[name] = (now,(tx,ty,heading),(tx-x,ty-y,heading,number,hazard))
            elif (previous and 0<=now-previous[0]<=1.6 and
                  math.hypot(previous[1][0]-x,previous[1][1]-y)<10. and available(previous[1])):
                row['x'],row['y'],row['yaw'] = previous[1]
                row['obstacleGuard'] = dict(reason=reason,waiting=True)
                fresh[name] = previous
            else:
                row.update(pin=True,pinReason=reason)
                if reason=='poleStrip':
                    row['poleStrip'] = dict(kind='blocked')
                if reason=='water':
                    # A marker on open water also looks like a reported
                    # vehicle. Keep the record in the panel only.
                    row['offSurface'] = True
                bodies.pop(name,None)
                continue
            bodies[name] = _body((row['x'],row['y'],row['yaw']),size,row)
        self.last = fresh
