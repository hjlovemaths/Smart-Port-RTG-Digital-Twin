"""Estimate steering from the accepted animation, never from a steering command.

The reported vehicle centre stays fixed. The chassis rolls through the bend
before its trailer. All angles here are in degrees, positive towards local +Y.
"""
import math

from port_mqtt_vehicle_frame import _body, _touch, yard_hit


# Wheel centres in the normalized Waisi CAD, metres from the vehicle origin.
HITCH = {'ITK': 2.600, 'OTK': 2.9844}
FRONT = {'ITK': 6.740, 'OTK': 6.5844}
REAR = {'ITK': -5.910, 'OTK': -6.9156}
TRACK = {'ITK': 2.098, 'OTK': 1.975}
# The compact ITK cab retains >100 mm at the front bolster at full lock.
JOINT_LIMIT = {'ITK': 20., 'OTK': 22.}
NEUTRAL = (0., 0., 0.)
_NEIGHBOUR_RANGE = 22.
# The yard tractor follows the accepted tangent. Putting the full angular
# lag on its trailer prevents the cab overshooting the outgoing straight.
TRAIL_SHARE = {'ITK': 1., 'OTK': .55}


def _clamp(x, limit):
    return max(-limit, min(limit, x))


def _follow(current, target, response, step):
    value = current + _clamp((target-current)*response, step)
    return 0. if not target and abs(value)<.04 else value


class Steering:
    """Front-axle Ackermann geometry and a distance-dependent fifth-wheel lag."""

    def __init__(self, model):
        self.model = model
        self.last = None
        self.angles = NEUTRAL
        self.curvature = 0.
        self.tractor_metres = self.trailer_metres = 0.

    def integrate_roll(self, start, old_joint, row, joint, reset):
        """Accumulate signed axle travel on the final, collision-checked path."""
        if not start or reset or row.get('pin') or row.get('offSurface') or row.get('positionReset'):
            self.tractor_metres = self.trailer_metres = 0.
            return
        x,y,yaw,now = self.last
        dx,dy,dt = x-start[0],y-start[1],now-start[3]
        if not dx and not dy:
            return
        turn = (yaw-start[2]+180.)%360.-180.
        distance = math.hypot(dx,dy)
        if not 0. < dt <= .65 or distance > 20.*dt+.12 or abs(turn)>60.*dt+.5:
            return
        mid = math.radians(start[2]+turn*.5)
        if abs(dx*math.cos(mid)+dy*math.sin(mid)) < .6*distance:
            return  # transverse map corrections are not tyre travel
        share = TRAIL_SHARE[self.model]
        bend = math.radians((old_joint+joint)*.5)
        deck = mid - share*bend
        cab = deck + bend
        # A rear axle's offset along the deck sweeps perpendicular to its
        # rolling direction. At the hitch that sweep projects onto the cab.
        sweep = 2.*HITCH[self.model]*math.sin(math.radians(turn-share*(joint-old_joint))*.5)
        self.tractor_metres += dx*math.cos(cab)+dy*math.sin(cab)+sweep*math.sin(bend)
        self.trailer_metres += dx*math.cos(deck)+dy*math.sin(deck)

    def advance(self, row, now, reset=False):
        x,y,yaw = row['x'],row['y'],row['yaw']
        old = self.last
        self.last = x,y,yaw,now
        if (not old or reset or row.get('pin') or row.get('deck_alignment')
                or row.get('work_lane') or row.get('positionReset')
                or row.get('pathFilter')=='reacquired' or row.get('offSurface')):
            self.curvature = 0.
            self.angles = NEUTRAL
            return self.angles
        dx,dy = x-old[0],y-old[1]
        dt = now-old[3]
        turn = (yaw-old[2]+180.)%360.-180.
        distance = math.hypot(dx,dy)
        if dt < 0 or dt > .65 or distance > 20.*dt+.12 or abs(turn)>60.*dt+.5:
            # A new anchor after a gap is not a steering manoeuvre.
            self.curvature = 0.
            self.angles = NEUTRAL
            return self.angles
        if distance < 1e-5 or dt == 0:
            return self.angles
        # A few centimetres of drift at rest give a large apparent curvature.
        # Keep the last mechanical pose until measured movement resumes.
        speed = row.get('info',{}).get('vehicleSpeed')
        if (isinstance(speed,(float,int)) and abs(speed)<=.2 and distance<.08
                and abs(turn)<.35):
            return self.angles

        mid = math.radians(old[2]+.5*turn)
        travel = dx*math.cos(mid)+dy*math.sin(mid)
        # Signed travel keeps steering correct when backing up. Suppress GPS
        # noise and transverse placement corrections, including a pure pivot.
        curvature = 0.
        if (abs(travel) > .85*distance and abs(travel) > .005
                and .18*distance < abs(turn) <= 11.*distance+.02
                and not (row.get('yardStraight') or row.get('yardHeading') is not None
                         or row.get('bridge') or row.get('obstacleGuard')
                         or row.get('pathFilter') in ('straight','rest'))):
            curvature = _clamp(2.*math.sin(math.radians(turn)*.5)/travel, .16)
        model = self.model
        if model == 'ITK':
            # Soften the jump between a straight and the first measured arc.
            # Use elapsed display time, not sample count. Straight-lane
            # corrections must unwind the hitch immediately and monotonically.
            if curvature:
                self.curvature += (curvature-self.curvature)*-math.expm1(-dt/.14)
            else:
                self.curvature = 0.
            curvature = self.curvature
        joint,left,right = self.angles
        base = FRONT[model]-HITCH[model]
        def wheel(offset):
            return _clamp(math.degrees(math.atan2(base*curvature,1.-offset*curvature)),32.)
        # Wheels respond first. Let the trailer catch up over metres travelled
        # so standing still in a bend cannot sweep the trailer sideways.
        half = TRACK[model]*.5
        response = -math.expm1(-dt/.12)
        left = _follow(left,wheel(half),response,dt*55.)
        right = _follow(right,wheel(-half),response,dt*55.)
        step = min(26.*dt,7.*abs(travel))
        if model == 'ITK':
            # Track the angle swept by the rear bogie, measured from the
            # vehicle centre. Never let the trailer swing out on entry.
            length = abs(REAR[model])
            desired = _clamp(math.degrees(math.atan(length*curvature)),JOINT_LIMIT[model])
            response_length = length if abs(desired)>abs(joint) else .72*length
            follow = -math.expm1(-abs(travel)/response_length)
            if (desired-joint)*turn*travel>0.:
                step = min(step,abs(turn))
        else:
            length = HITCH[model]-REAR[model]
            desired = _clamp(math.degrees(math.atan(length*curvature)),JOINT_LIMIT[model])
            follow = -math.expm1(-abs(travel)/(.30*length))
        joint = _follow(joint,desired,follow,step)
        self.angles = joint,left,right
        return self.angles


def _parts(row, size, angles):
    """Deck (including any rear overhang) and tractor about the same hitch as USD."""
    joint,left,right = angles
    yaw = row['yaw'] - TRAIL_SHARE[row['model']]*joint
    x,y = row['x'],row['y']
    deck = (x,y,yaw)
    a,b = math.radians(yaw),math.radians(yaw+joint)
    pivot = HITCH[row['model']]
    # Include the drive wheels behind the fifth wheel and the steered
    # front tyre edges. Reserve the unmodified truck envelope separately.
    end = size[0]*.5
    half = (end-pivot+1.1)*.5
    offset = half-1.1
    cab = (x+pivot*math.cos(a)+offset*math.cos(b),
           y+pivot*math.sin(a)+offset*math.sin(b),yaw+joint)
    width = size[1]+1.1*math.sin(math.radians(max(abs(left),abs(right))))
    return deck,cab,(2.*half,width)


def clear_angles(row, angles, yard, others):
    """Reduce the bend before clipping a neighbouring vehicle or fixed object."""
    size = yard.SIZE[row['model']]
    def candidate(scale):
        trial = tuple(v*scale for v in angles)
        deck,cab,cab_size = _parts(row,size,trial)
        if yard_hit(yard,row,deck) or yard.overlaps(*cab,*cab_size):
            return None
        parts = _body(deck,size,row),_body(cab,cab_size,{})
        if not any(_touch(part,other) for other in others for part in parts):
            return trial,parts

    full = candidate(1.)
    if full:
        return full
    if row['model']!='ITK':
        return candidate(.5) or candidate(.25) or (NEUTRAL,())
    # Avoid suddenly halving a 20 degree bend for a few centimetres of
    # intrusion. Only return a pose we actually checked, to within 0.16 deg.
    lo,hi = 0.,1.
    best = NEUTRAL,()
    for _ in range(7):
        trial = (lo+hi)*.5
        safe = candidate(trial)
        if safe:
            lo,best = trial,safe
        else:
            hi = trial
    return best


class TruckRig:
    """Per-truck ops only. Geometry is shared by the production session."""
    def __init__(self, stage, path, library, model):
        from pxr import UsdGeom
        from port_mqtt_steering_cad import mount
        self.motion = Steering(model)
        self.cad = mount(stage,path,library,model)
        self.trailer = UsdGeom.Xformable(stage.GetPrimAtPath(path)).AddRotateZOp(opSuffix='trailer')
        self.labels = []
        for name in ('Status','Number','FleetNumber'):
            prim = stage.GetPrimAtPath(path+'/'+name)
            if prim:
                xf = UsdGeom.Xformable(prim)
                ops = xf.GetOrderedXformOps()
                op = xf.AddTransformOp(opSuffix='cab')
                xf.SetXformOpOrder([op]+ops)
                self.labels.append(op)
        self.drawn = None
        self.write(NEUTRAL)

    def write(self, angles):
        joint,left,right = angles
        if self.drawn is None or joint != self.drawn[0]:
            from pxr import Gf
            self.trailer.Set(-TRAIL_SHARE[self.motion.model]*joint)
            pivot = Gf.Vec3d(HITCH[self.motion.model],0.,0.)
            m = Gf.Matrix4d().SetRotate(Gf.Rotation(Gf.Vec3d.ZAxis(),joint))
            m.SetTranslateOnly(pivot-m.TransformDir(pivot))
            for op in self.labels:
                op.Set(m)
        if angles != self.drawn:
            self.cad.set_angles(joint,left,right)
            self.drawn = angles
        motion = self.motion
        if motion.tractor_metres or motion.trailer_metres:
            self.cad.roll(motion.tractor_metres,motion.trailer_metres)
            motion.tractor_metres = motion.trailer_metres = 0.


def steer_fleet(rigs, objects, hidden, now, yard, *, snapshot=False, deferred=()):
    """Run after interpolation and vehicle separation, before the frame is shown."""
    turns = {}
    for key,rig in rigs.items():
        row = objects[key][-1]
        if key in hidden:
            rig.motion.last = None
            continue
        # apply() rebinds rows, but only animate() traverses the accepted path.
        last = rig.motion.last
        jump = snapshot and last and last[:3] != (row['x'],row['y'],row['yaw'])
        # Snapshot receipt can lag the Kit tick. Don't consume the elapsed
        # time twice when apply() just copies the pose from animate().
        stamp = last[3] if snapshot and last and not jump and now-last[3]<.1 else now
        old_joint = rig.motion.angles[0]
        angles = rig.motion.advance(row,stamp,jump)
        if angles == NEUTRAL or not yard:
            rig.motion.integrate_roll(last,old_joint,row,angles[0],jump)
            if key not in deferred:
                rig.write(angles)
        else:
            turns[key] = (row,angles,last,old_joint,jump)
    if not turns:
        return
    # Index the original envelope (including cargo overhang). A turn adds
    # parts to that envelope but never moves its centre during this pass.
    bodies = {}
    cells = {}
    reach = _NEIGHBOUR_RANGE
    for key,obj in objects.items():
        if key[0]!='vehicle' or key in hidden or obj[-1].get('pin'):
            continue
        row = obj[-1]
        pose = row['x'],row['y'],row['yaw']
        body = _body(pose,yard.SIZE[row['model']],row)
        cell = math.floor(body[0]/reach),math.floor(body[1]/reach)
        cells.setdefault(cell,[]).append((len(bodies),key))
        bodies[key] = (body,)
    for key,(row,angles,last,old_joint,jump) in turns.items():
        x,y = row['x'],row['y']
        i,j = math.floor(x/reach),math.floor(y/reach)
        nearby = []
        for u in (i-1,i,i+1):
            for v in (j-1,j,j+1):
                nearby.extend(cells.get((u,v),()))
        # Keep object order and read the parts accepted for earlier turns.
        others = []
        for _,other in sorted(nearby):
            parts = bodies[other]
            if other!=key and abs(parts[0][0]-x)<reach and abs(parts[0][1]-y)<reach:
                others.extend(parts)
        accepted,parts = clear_angles(row,angles,yard,others)
        bodies[key] += parts
        rigs[key].motion.angles = accepted
        rigs[key].motion.integrate_roll(last,old_joint,row,accepted[0],jump)
        if key not in deferred:
            rigs[key].write(accepted)
