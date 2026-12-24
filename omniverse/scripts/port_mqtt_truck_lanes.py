"""Resolve stopped ITKs on the common road between two surveyed RTG blocks."""
import math
from dataclasses import dataclass
from port_mqtt_truck_cargo import SEATS, current_task
from port_mqtt_truck_slots import short_seat, position_hint, single


@dataclass
class Stop:
    block: str
    bay: int
    task: str
    x: float
    y: float
    yaw: float
    station: float
    seen: float
    departing: bool = False


def _project(truck, x, y, yaw):
    dx, dy = truck['x']-x, truck['y']-y
    a = math.radians(yaw)
    return dx*math.cos(a)+dy*math.sin(a), dy*math.cos(a)-dx*math.sin(a)


def arrived(item):
    if item.get('stage') not in ('到达指定位置','到达作业位置'):
        return None
    target = str(item.get('target',''))
    if len(target) in (4,6) and target[2:].isdigit():
        return target[:2], int(target[2:4])


class WorkLanes:
    def __init__(self, survey):
        self.axes = {}
        self.stops = {}
        self.requests = []
        self.polled = {}
        for site, origin, axis, _ in survey.guides['RTG']:
            lane, _, bays, _ = survey.yards[site]
            self.axes[site[5:]] = (origin[0]-axis[1]*lane, origin[1]+axis[0]*lane,
                                   math.degrees(math.atan2(axis[1],axis[0])), bays)

    def _match(self, truck, tasks, now, requests):
        info = truck['info']
        area = str(info.get('targetAreaCode',''))
        task = info.get('taskId')
        if not task or not area.startswith('XQ') or len(area)!=6:
            return
        # A reported middle lane can be the light-pole strip. Resolve a
        # confirmed arrival on the real work axis before geometric avoidance.
        blocks = area[2:4], area[4:]
        if blocks[0]==blocks[1] or any(b not in self.axes for b in blocks):
            return
        recovered = truck.get('yardGuard') in ('reported','unique','continuity')
        nearby = []
        for block in blocks:
            x,y,yaw,_ = self.axes[block]
            _,cross = _project(truck,x,y,yaw)
            if abs(math.sin(math.radians(truck['yaw']-yaw))) > .12:
                return
            if recovered:
                if abs(cross)<1.3:
                    nearby.append(block)
            elif not 3.5 < abs(cross) < 7.8:
                return
        if recovered and len(nearby)!=1:
            return
        key = 'vehicle/'+truck['name']
        item = current_task(truck,tasks,now)
        target = arrived(item)
        if not target:
            data = tasks.get(key) or {}
            if data.get('reported')==task:
                self.polled[key] = data.get('updated',0)/1000
            # A through vehicle stopped at a queue must not starve the
            # next arriving pair of the two available background slots.
            if now-self.polled.get(key,-10.) >= 5.:
                requests.append((self.polled.get(key,0.),not truck.get('pin'),key))
            return
        block,bay = target
        if block not in blocks or (recovered and block not in nearby):
            return
        x,y,yaw,bays = self.axes[block]
        if bay not in bays:
            return
        a = math.radians(yaw)
        x,y = x+math.cos(a)*bays[bay], y+math.sin(a)*bays[bay]
        if math.cos(math.radians(truck['yaw']-yaw)) < 0:
            yaw += 180.
        a = math.radians(yaw)
        center = SEATS['ITK'][0]
        hint = position_hint(truck,item,now)
        if single(item) and (hint[0] or item.get('size')=='20'):
            center = short_seat('ITK',hint)[0]
        x,y = x-math.cos(a)*center, y-math.sin(a)*center
        along,_ = _project(truck,x,y,yaw)
        # A queue correction may have moved a conflict marker along the road.
        # Even an arrived task must still be within one truck half-length.
        if abs(along) <= 8.:
            return Stop(block,bay,task,x,y,yaw%360.,along,now)

    def apply(self, rows, tasks, now):
        proposals, requests = {}, []
        vehicles = [r for r in rows if r['kind']=='vehicle']
        self.polled = {k:v for k,v in self.polled.items() if 0 <= now-v < 30.}
        self.stops = {k:v for k,v in self.stops.items() if 0 <= now-v.seen < 8.}
        for truck in vehicles:
            truck.pop('work_lane',None)
            if truck['model']!='ITK' or not truck.get('in_yard'):
                continue
            name = truck['name']
            info = truck.get('info',{})
            speed = info.get('vehicleSpeed')
            if (info.get('trackingState') or truck.get('clearance') or type(speed) not in (float,int)
                    or not 0 <= now-info.get('positionReceived',0)/1000 < 3.):
                continue
            stop = self.stops.get(name)
            if stop and math.cos(math.radians(truck['yaw']-stop.yaw)) < .992:
                self.stops.pop(name)
                continue
            if stop and info.get('taskId') not in (None,stop.task):
                if info.get('targetAreaCode') == 'ANQU':
                    stop.departing = True
                else:
                    self.stops.pop(name)
                    stop = None
            if not stop and tasks is not None and abs(speed)<=.2:
                stop = self._match(truck,tasks,now,requests)
            if not stop:
                continue
            along,cross = _project(truck,stop.x,stop.y,stop.yaw)
            travel = along-stop.station
            if abs(cross)>8. or abs(travel)>32. or (abs(cross)<2. and abs(travel)>4.):
                self.stops.pop(name,None)
                continue
            stop.seen = now
            stop.departing |= abs(speed)>.2 or abs(travel)>2.
            distance = travel if stop.departing else 0.
            # Blend out the queue displacement along the corrected lane.
            distance += stop.station*min(1.,abs(distance)/30.)
            angle = math.radians(stop.yaw)
            x,y = stop.x+math.cos(angle)*distance,stop.y+math.sin(angle)*distance
            proposals[name] = stop,x,y
        # Reject collisions symmetrically. An uncorrected pin can be restored
        # only if its actual CAD envelope has space on the destination lane.
        for truck in vehicles:
            name = truck['name']
            if name not in proposals:
                continue
            stop,x,y = proposals[name]
            for other in vehicles:
                if other is truck:
                    continue
                if other['name'] in proposals:
                    _,ox,oy = proposals[other['name']]
                    other = dict(x=ox,y=oy)
                along,cross = _project(other,x,y,stop.yaw)
                if abs(along)<16.7 and abs(cross)<3.2:
                    break
            else:
                self.stops[name] = stop
                truck['work_lane'] = dict(block=stop.block,bay=stop.bay,
                                          shift=round(math.hypot(x-truck['x'],y-truck['y']),2))
                truck.update(x=x,y=y,yaw=stop.yaw)
                truck.pop('pin',None)
                truck.pop('pinReason',None)
        # Use the existing bounded read-only worker. Detail cards have priority.
        self.requests = [key for _,_,key in sorted(requests)]

    def task_requests(self, inspected):
        return (inspected+[k for k in self.requests if k not in inspected][:2])[:8]
