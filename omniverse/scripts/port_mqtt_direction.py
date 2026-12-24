"""Display registration on paired Waisi roads separated by painted yellow lines."""
from collections import defaultdict
from dataclasses import dataclass
import math

from port_mqtt_vehicle_frame import _body, _touch


def _project(line, x, y):
    sx,sy,a,b = line[:4]
    dx,dy = x-sx,y-sy
    return dx*a+dy*b, dy*a-dx*b


def _paired(left, right):
    """Opposite inner lanes must run side by side over the same road section."""
    x,y,a,b,length = left[:5]
    u,v,c,d,span = right[:5]
    if a*c+b*d > -.995:
        return False
    ex,ey = x+a*length,y+b*length
    fx,fy = u+c*span,v+d*span
    return (math.hypot(ex-u,ey-v)<7. and math.hypot(x-fx,y-fy)<7.
            and 2.8 < _project(left,u,v)[1] < 6.
            and 2.8 < _project(left,fx,fy)[1] < 6.)


class DividedRoads:
    """The arrow shaft follows the directed physical polyline, not the turn code."""

    def __init__(self, roads, yellow):
        from port_mqtt_lanes import CELL
        self.cell_size = CELL
        inner = {}
        self.lines = defaultdict(list)
        for line, divider, kind in roads.road_straights.values():
            road, number = line[7:9]
            self.lines[road].append(line)
            if number == '1' and divider in yellow:
                inner[road] = line, kind
        pairs = {}
        for road, (line, kind) in inner.items():
            matches = [rid for rid,(other,category) in inner.items()
                       if kind==category and rid!=road and _paired(line, other)]
            if len(matches)==1:
                pairs[road] = matches[0]
        self.opposite = {road:other for road,other in pairs.items() if pairs.get(other)==road}
        self.cells = {}
        for cell, segments in roads.cells.items():
            physical = [s for s in segments if s[7] in self.opposite and s[6] in roads.road_straights]
            if physical:
                self.cells[cell] = physical

    def nearest(self, x, y, yaw):
        lines = self.cells.get((math.floor(x/self.cell_size), math.floor(y/self.cell_size)))
        if not lines:
            return None
        theta = math.radians(yaw)
        c,s = math.cos(theta),math.sin(theta)
        best, distance = None, 2.4
        for line in lines:
            station, across = _project(line,x,y)
            if (abs(across) < distance and 0. <= station <= line[4]
                    and abs(c*line[2]+s*line[3]) > .96):
                best, distance = line, abs(across)
        return best


@dataclass
class _Travel:
    model: str
    source: str
    stamp: int
    x: float
    y: float
    yaw: float
    count: int = 0
    metres: float = 0.
    backing: bool = False
    lane: str = ''
    correction: dict | None = None

    def observe(self, previous, speed):
        if not previous or self.source != previous.source:
            return
        gap = (self.stamp-previous.stamp)*.001
        if not 0. < gap <= 2.5 or math.cos(math.radians(self.yaw-previous.yaw)) < .94:
            return
        dx,dy = self.x-previous.x,self.y-previous.y
        distance = math.hypot(dx,dy)
        if distance < .25:
            # Retain a spatial anchor so small direct-report steps accumulate.
            self.x, self.y = previous.x, previous.y
            self.count, self.metres = previous.count, previous.metres
            self.backing = previous.backing
            return
        angle = math.radians(self.yaw)
        along = dx*math.cos(angle)+dy*math.sin(angle)
        self.backing = along < -.92*distance
        if speed > .2 and distance <= 1.15 + 17.*gap and along >= .92*distance:
            self.count = previous.count + 1
            self.metres = previous.metres + distance


class RoadFlow:
    """Check the final filtered pose against measured travel, before Kit interpolation."""

    def __init__(self, roads):
        self.roads = roads
        self.tracks = {}

    def apply(self, vehicles, clearance, bodies):
        def available(truck, x, y, yaw):
            size = clearance.SIZE[truck['model']]
            if clearance.overlaps(x,y,yaw,*size):
                return False
            body = _body((x,y,yaw),size,truck)
            return not any(_touch(body,b) for k,b in bodies.items() if k!=truck['name'])

        current = {}
        for row in vehicles:
            raw = row.get('_roadFix')
            if (not raw or row['model'] not in ('ITK','OTK') or row.get('pin')
                    or row.get('quay') or row.get('bridge') or row.get('work_lane')
                    or row.get('yardGuard') or row.get('yardStraight') or row.get('deck_alignment')):
                continue
            name = row['name']
            old = self.tracks.get(name)
            if old and old.model != row['model']:
                old = None
            stamp = row.get('poseStamp',row.get('timestamp'))
            if stamp is None:
                continue
            if old and stamp <= old.stamp:
                # Repeated snapshots and held observations never cast another vote.
                current[name] = old
                if stamp != old.stamp:
                    continue
                track = old
            else:
                info = row.get('info',{})
                if stamp != row.get('timestamp') or info.get('trackingState') in ('held','pending','stale'):
                    continue
                x,y,yaw = raw
                speed = info.get('vehicleSpeed')
                if type(speed) not in (float,int) or not math.isfinite(speed) or speed < 0.:
                    continue
                track = _Travel(row['model'],row.get('poseSource',info.get('positionSource')),stamp,x,y,yaw)
                track.observe(old, speed)
                current[name] = track
                # Keep the travel evidence over gaps between physical lines,
                # but only project onto an actual straight section.
                line = self.roads.nearest(row['x'],row['y'],yaw)
                if line:
                    self._correct(row, line, track, old, available)
            if track.correction:
                fix = track.correction
                # A stopped vehicle can be joined by another truck between
                # two reports. Never re-use an occupied lane on a repeat.
                if track is old and 'x' in fix and not available(row,fix['x'],fix['y'],fix['yaw']):
                    row.update(pin=True,pinReason='direction',laneCorrection=dict(kind='blocked'))
                else:
                    row.update(fix)
                if row.get('pin'):
                    bodies.pop(name,None)
                else:
                    bodies[name] = _body((row['x'],row['y'],row['yaw']),clearance.SIZE[row['model']],row)
        self.tracks = current

    def _correct(self, row, line, track, old, available):
        x,y,yaw = row['_roadFix']
        angle = math.radians(yaw)
        dot = math.cos(angle)*line[2]+math.sin(angle)*line[3]
        alignment = math.cos(math.radians(row['yaw']-yaw))
        if abs(alignment) < .90:
            return  # preserve a measured turn or deliberate reverse travel
        # Two compatible fixes suffice on a fast run. At walking speed wait
        # for two distinct advances instead of acting on a single GPS twitch.
        confirmed = track.metres >= 2. or (track.count >= 2 and track.metres >= .65)
        if dot > 0:
            # The truck moved along the arrow, but a stale cab sign survived
            # the old heading filter. Never move it to the other carriageway.
            if alignment < 0 and confirmed and not track.backing:
                heading = math.degrees(math.atan2(line[3],line[2]))%360.
                track.correction = dict(yaw=heading, laneCorrection=dict(
                    kind='heading', heading=round((90.-heading)%360.,2)))
            return

        # Reassign the lane, never negate a cab that agrees with travel.
        # Near the median GPS and an erroneous lane ID can prefer the wrong
        # inner lane. Larger corrections need distinct forward observations.
        opposite = self.roads.opposite[line[7]]
        if track.backing and not (old and old.lane):
            return
        options = []
        for target in self.roads.lines[opposite]:
            sx,sy,a,b,span,_,lane,_,number = target
            if a*line[2]+b*line[3] > -.995:
                continue
            station,_ = _project(target,row['x'],row['y'])
            _,cross = _project(target,x,y)
            if not 0 <= station <= span or abs(cross)>12.5:
                continue
            tx,ty = sx+station*a,sy+station*b
            heading = math.degrees(math.atan2(b,a))%360.
            options.append((abs(cross),lane,number,tx,ty,heading))
        if not options:
            return
        options.sort()
        distance = options[0][0]
        continued = (old and old.source==track.source and 0<track.stamp-old.stamp<=2500
                     and any(option[1]==old.lane for option in options))
        if not confirmed and not continued and (distance > 4.5 or alignment < 0 or line[8]!='1'):
            return
        if continued:
            options.sort(key=lambda option: option[1]!=old.lane)
        for shift,lane,number,tx,ty,heading in options:
            if shift > distance + 4.25 or (not confirmed and shift > 4.5 and not (continued and old.lane==lane)):
                continue
            if not available(row,tx,ty,heading):
                continue
            track.lane = lane
            track.correction = dict(x=tx,y=ty,yaw=heading,number=number,source='nearest',
                                    shift=round(shift,2),laneCorrection=dict(
                                        kind='lane', heading=round((90.-heading)%360.,2)))
            if not old or old.lane != lane:
                track.correction['positionReset'] = True
            return
        track.correction = dict(pin=True,pinReason='direction',laneCorrection=dict(kind='blocked'))
