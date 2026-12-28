"""Short-horizon display filter in the rolling frame of each truck."""
import math


def _turn(a,b):
    return (b-a+180.)%360.-180.


def _axis(a,b):
    # Treat reverse travel as the same steering axis, never swap the cab.
    return (b-a+90.)%180.-90.


def _bound(v,limit):
    return min(limit,max(-limit,v))


class VehiclePaths:
    """Suppress transverse jitter without applying an extra delay to progress."""
    def __init__(self):
        self.last = {}

    def apply(self,rows,fleet):
        current = {}
        for row in rows:
            name = row['name']
            fix = fleet.tracks.get(name)
            if not fix or row.get('pin'):
                continue
            old = self.last.get(name)
            target = row['x'],row['y'],row['yaw']
            if old and old[0]==row['model']:
                _,stamp,prior,shown,flags,since = old
                if fix.stamp<=stamp and prior==target:
                    row['x'],row['y'],row['yaw'] = shown
                    row.update(flags)
                    current[name] = old
                    continue
                dt = (fix.stamp-stamp)*.001
                if 0<dt<=3. and name not in fleet.pins:
                    self._advance(row,fix,target,prior,shown,dt,since,fleet.yard)
            shown = row['x'],row['y'],row['yaw']
            stable = old and old[0]==row['model'] and math.dist(old[2][:2],target[:2])<.25
            current[name] = (row['model'],fix.stamp,target,shown,
                             {k:row[k] for k in ('pathFilter','positionReset') if k in row},
                             old[5] if stable else fix.stamp)
        self.last = current

    @staticmethod
    def _advance(row,fix,target,prior,shown,dt,since,yard):
        x,y,yaw = target
        px,py,old = shown
        dx,dy = x-px,y-py
        distance = math.hypot(dx,dy)
        turn = _turn(old,yaw)
        if distance<.025 or distance>18. or abs(turn)>65.:
            return
        # Corrections onto a verified bridge deck or away from a wheel
        # cannot be softened back into the water or the running gear.
        restricted = (row.get('bridge') or row.get('wheelClearanceShift')
                      or row.get('yardGuard') or row.get('yardHeading') or row.get('inlandFix')
                      or row.get('quaySeparation'))
        a = math.radians(old+turn*.5)
        forward = dx*math.cos(a)+dy*math.sin(a)
        lateral = dy*math.cos(a)-dx*math.sin(a)
        if restricted:
            if abs(lateral)>max(.45,abs(forward)*.55):
                row.update(positionReset=True,pathFilter='reacquired')
            return
        straight = row.get('yardStraight')
        if (fix.speed<=.2 and math.dist(prior[:2],target[:2])<.25
                and not row.get('_queueRecovery')):
            # Coming to rest can complete the map filter a little later than
            # the stop. Preserve the parked pose inside the docking tolerance.
            if distance<.85 and abs(turn)<6. and (not straight or abs(turn)<1e-6):
                row.update(x=px,y=py,yaw=old,pathFilter='rest')
                return
            if fix.stamp-since>=800:
                # A stationary vehicle cannot drive sideways to a new datum.
                row.update(positionReset=True,pathFilter='reacquired')
                return
        if abs(lateral)<.04 and abs(turn)<2.:
            return
        # Steer towards sustained measured travel rather than rotating in
        # place to chase a single GPS observation. Preserve reversing.
        moving = fix.speed>.2 and distance>.20
        steering = turn
        # A lateral map correction on a yard straight is not steering. Keep
        # limiting side travel, without bending either the truck or the camera.
        if moving and not straight and not row.get('quay') and not row.get('diagonal'):
            track = math.degrees(math.atan2(dy,dx))
            # A course is the direction of motion, not a cab heading.
            # It can refine the axis only if the displacement corroborates it.
            course = row['info'].get('courseAngle')
            try:
                bearing = 90.-float(course)
            except (TypeError,ValueError):
                bearing = None
            if bearing is not None and -270.<=bearing<=90. and abs(_turn(track,bearing))<15.:
                track += .25*_turn(track,bearing)
            error = _axis(old+turn*.5,track)
            if abs(error)<70.:
                steering += _bound(error*.64,18.)
            steering = _bound(steering,min(40.*dt,11.*distance))
        direction = math.radians(old+steering*.5)
        c,s = math.cos(direction),math.sin(direction)
        along = dx*c+dy*s
        cross = dy*c-dx*s
        # Bound side travel by actual longitudinal progress, not elapsed
        # wall time. A pure lateral outlier cannot become a strafing move.
        limit = min(1.35*dt,(.23 if row.get('quay') else .14)*abs(along)+.015)
        if abs(cross)<=limit and abs(steering-turn)<.6:
            return
        side = _bound(cross,limit)
        tx,ty = px+c*along-s*side,py+s*along+c*side
        angle = (old+steering)%360.
        if row.get('quayEdge'):
            nx,ny,edge,half,width = row['quayEdge']
            cc,ss = math.cos(math.radians(angle)),math.sin(math.radians(angle))
            extent = half*abs(nx*cc+ny*ss)+width*abs(ny*cc-nx*ss)
            excess = max(0.,nx*tx+ny*ty+extent-edge)
            tx,ty = tx-excess*nx,ty-excess*ny
        if (math.hypot(tx-x,ty-y)>3.25 or
                (yard and yard.overlaps(tx,ty,angle,*yard.SIZE[row['model']]))):
            row.update(positionReset=True,pathFilter='reacquired')
            return
        row.update(x=tx,y=ty,yaw=angle,pathFilter='straight' if straight else 'steering' if moving else 'rest')
