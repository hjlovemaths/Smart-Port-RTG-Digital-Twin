"""Waisi's five guarded spans, using the same ENU survey as the USD deck."""
import math


QUAY_YAW = -28.3983
AXIS = math.cos(math.radians(QUAY_YAW)), math.sin(math.radians(QUAY_YAW))
# Approximate cross-section centres at quay station 600 m identify the
# separate spans. Guardrail limits follow build_waisi_bridges.SPANS, in
# USD Bridge_01..05 order. The actual lane centres come from lane_vector.
SPANS = (('径一路引桥', -565., 516., 682.),
         ('径五路引桥', 483., 500., 661.),
         ('经三路引桥', -189., 502., 674.),
         ('经二路引桥', -524., 510., 682.),
         ('经四路引桥', 147., 500., 674.))


def local(x, y):
    a, b = AXIS
    return x*a+y*b, -x*b+y*a


class BridgeLanes:
    def __init__(self):
        self.lines = {name:[] for name, *_ in SPANS}

    def add(self, segment):
        """Keep only long through lanes. Junction links also have class 5."""
        x,y,a,b,length,*_ = segment
        u,v = local(x,y)
        du,dv = local(a,b)
        if abs(dv) < .98 or not 0 <= (600.-v)/dv <= length:
            return
        at600 = u+(600.-v)*du/dv
        for name,center,*_ in SPANS:
            if abs(at600-center) < 13.:
                self.lines[name].append(segment)
                break

    def match(self, row, road, number, old):
        x, y = row['x'], row['y']
        u, v = local(x,y)
        if not 465. <= v <= 711.:
            return None
        for name,center,start,end in SPANS:
            # Restrict this rule to a single surveyed deck. Outside the
            # railings, let transverse feeder roads keep normal matching.
            if abs(u-center-(v-600.)*.065) > 21. or not self.lines[name]:
                continue
            margin = min(v-start,end-v)
            if margin < -32.:
                return None
            # Once on the straight span, an isolated reversed bearing must
            # not put a truck on the other side of the central divider.
            on_span = old and old.get('bridge') == name and margin >= -6.
            heading = math.radians(old['yaw'] if on_span else row['yaw'])
            ux,uy = math.cos(heading),math.sin(heading)
            best = None
            for sx,sy,a,b,length,station,lane,rid,num in self.lines[name]:
                dot = ux*a+uy*b
                # AIV can run in reverse without turning its body.
                if row['model'] != 'AIV' and dot < 0:
                    continue
                if margin < -6. and abs(dot)<.86:
                    continue
                t = (x-sx)*a+(y-sy)*b
                if not -10. <= t <= length+10.:
                    continue
                px,py = sx+t*a,sy+t*b
                distance = math.hypot(px-x,py-y)
                if distance > 13.:
                    continue
                explicit = rid == road and num == number
                score = distance-(1.2 if explicit else 0.)-(1.4 if old and old.get('lane')==lane else 0.)
                if best is None or score<best[0]:
                    sign = -1 if dot<0 else 1
                    best = score, dict(x=px, y=py, yaw=math.degrees(math.atan2(sign*b,sign*a))%360.,
                                       bridge=name, lane=lane, number=num, station=station+t, a=a, b=b,
                                       source='reported' if explicit else 'nearest', shift=round(distance,2))
            if best:
                return best[1], margin
        return None


def bridge_pose(match, margin, row, prev):
    """Stay parallel to the guardrail and blend between same-deck lanes."""
    a,b = match['a'],match['b']
    x,y = match['x'],match['y']
    approaching = margin < -10.
    if prev and (approaching or prev.pose.get('bridge') == match['bridge']):
        old = prev.pose
        # Bound lateral travel between lines, without bringing the off-deck
        # GPS offset back into the pose when the target lane is unchanged.
        offset = (old['y']-y)*a-(old['x']-x)*b
        if abs(offset) > .01:
            dt = (row['timestamp']-prev.stamp)/1000.
            limit = max(0., min(1.2*dt,.32*math.hypot(row['x']-prev.x,row['y']-prev.y)))
            if old.get('bridge') != match['bridge'] or old.get('approach'):
                # Converge over the remaining lead-in, before the front
                # corner reaches the first guardrail post.
                travel = abs((row['x']-prev.x)*a + (row['y']-prev.y)*b)
                remaining = max(0.,-margin-10.)
                fraction = travel/(remaining+travel) if remaining else 1.
                limit = max(limit, abs(offset)*fraction)
                if approaching and abs(offset) > limit:
                    match['approach'] = True
            residual = math.copysign(max(0.,abs(offset)-limit),offset)
            x -= b*residual
            y += a*residual
    match.update(x=x,y=y,shift=round(math.hypot(x-row['x'],y-row['y']),2))
    return match
