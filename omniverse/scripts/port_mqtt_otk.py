"""Reference the external truck's flatbed, independently of the cab and GPS."""
from dataclasses import dataclass
import math

from port_mqtt_vehicle_frame import _body, _touch


# Metres in the normalized OTK body. The CAD has a 13 m full-width flatbed
# followed by a narrower neck. The neck is not a container support.
DECK = ((-8.582043+4.417958)*.5, 1.181)


@dataclass
class Stop:
    crane: str
    raw: tuple
    pose: tuple
    stamp: float

    def correction(self,x,y,yaw,tx,ty):
        dx,dy = tx-x,ty-y
        a = math.radians(yaw)
        c,s = math.cos(a),math.sin(a)
        return dict(crane=self.crane,shift=round(math.hypot(dx,dy),3),
                    along=round(dx*c+dy*s,3),across=round(dy*c-dx*s,3))


class ExternalStops:
    def __init__(self, yard):
        self.yard = yard
        self.parked = {}
        self.originals = {}
        self.neighbours = []

    def clear(self, truck, pose):
        if not self.yard:
            return True
        sizes = self.yard.SIZE
        if self.yard.overlaps(*pose,*sizes['OTK']):
            return False
        body = _body(pose,sizes['OTK'],truck)
        for other in self.neighbours:
            if other is truck or other.get('pin'):
                continue
            if abs(pose[0]-other['x'])>19 or abs(pose[1]-other['y'])>19:
                continue
            if _touch(body,_body((other['x'],other['y'],other['yaw']),sizes[other['model']],other)):
                return False
        return True

    def begin(self,rows,now):
        self.neighbours = [r for r in rows if r['kind']=='vehicle']
        self.originals = {r['name']:(r['x'],r['y'],r['yaw']) for r in self.neighbours if r['model']=='OTK'}
        for name in self.parked.keys()-self.originals.keys():
            del self.parked[name]
        for truck in self.neighbours:
            if truck['model']!='OTK':
                continue
            name = truck['name']
            stop = self.parked.get(name)
            if not stop:
                continue
            x,y,yaw = self.originals[name]
            dx,dy = x-stop.raw[0],y-stop.raw[1]
            travel = math.hypot(dx,dy)
            turn = abs((yaw-stop.raw[2]+180.)%360.-180.)
            if (truck.get('pin') or not truck.get('in_yard') or turn>12. or travel>=12.-1e-6
                    or not 0<=now-stop.stamp<15.):
                del self.parked[name]
                continue
            # Keep the same stopped pose while the trolley returns to the
            # stack. Blend back over actual travel, not over elapsed time.
            weight = min(1.,(12.-travel)/11.65)
            tx,ty,angle = stop.pose
            if travel>.35 or turn>2.:
                tx = x+(tx-stop.raw[0])*weight
                ty = y+(ty-stop.raw[1])*weight
                angle = yaw
            if not self.clear(truck,(tx,ty,angle)):
                del self.parked[name]
                continue
            if not truck['info'].get('trackingState'):
                stamp = truck['info'].get('positionReceived',truck.get('timestamp'))
                if stamp is not None and 0<=now-stamp/1000<8.:
                    stop.stamp = stamp/1000
            correction = stop.correction(x,y,yaw,tx,ty)
            correction.update(retained=True,departing=travel>.35 or turn>2.)
            truck.update(x=tx,y=ty,yaw=angle,deck_alignment=correction)

    def register(self,truck,crane,pose,now):
        name = truck['name']
        stop = self.parked[name] = Stop(crane,self.originals[name],pose,now)
        correction = stop.correction(*stop.raw,*pose[:2])
        truck.update(x=pose[0],y=pose[1],yaw=pose[2],deck_alignment=correction)
        return correction['shift']
