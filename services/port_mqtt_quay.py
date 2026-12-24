"""Display-only registration on the six painted Waisi ship-to-shore lanes."""
import math

if __package__:
    from .port_mqtt_bridges import AXIS, QUAY_YAW, local
else:
    from port_mqtt_bridges import AXIS, QUAY_YAW, local


# /World/QuayLaneMarkings, checked against waisi.usda by the Kit test.
# GIS road class 4 also includes the feeder roads and has different centres.
SPAN = (-720., 697.)
CENTERS = (764.465, 760.965, 757.465, 750.885, 747.385, 743.885)
LAND_EDGE = 742.135
SEA_EDGE = 766.215
# Inland face of the QC wheel assemblies, measured in the monitor CAD.
LAND_WHEEL = 739.306
WHEEL_CENTER = 740.
WHEEL_HALF_LENGTH, WHEEL_HALF_WIDTH = 10.75, .70
OPENINGS = ((-720., -706.), (-581., -501.), (-207., -154.),
            (112., 180.), (474., 520.), (691., 697.))


def quay_pose(row, prev):
    """Keep the measured along-quay station, including when reversing."""
    u,v = local(row['x'],row['y'])
    if not SPAN[0] <= u <= SPAN[1] or not 735. <= v <= 790.:
        return None
    old = prev.pose if prev else {}
    # Leave real turns to the regular tracker, particularly at bridge mouths.
    # A parallel fix at the inland rail belongs inside the crane, while the
    # neighbouring through road (v=730.66 m) stays on its surveyed alignment.
    opening = any(low <= u <= high for low, high in OPENINGS)
    if v < 737. and not old.get('quay'):
        return None
    angle = (row['yaw'] - QUAY_YAW + 90.) % 180. - 90.
    if abs(angle) > (12. if opening else 19.):
        return None
    if prev:
        previous_angle = (old['yaw'] - QUAY_YAW + 90.) % 180. - 90.
        if abs(previous_angle) > 20.:
            return None
        last = local(old['x'],old['y'])[1]
        # Do not drag a parallel feeder-road truck across the inland rail
        # on a small GPS drift. A real crossing still uses the turn tracker.
        if last < 738. and v < 739.5 and not old.get('quay'):
            return None
    a,b = AXIS
    # Reported GIS numbers can reverse with direction and flicker at rest.
    # Prefer the last physical lane until the next is distinctly closer.
    def score(i):
        # Lanes 3 and 4 are 6.58 m apart. Small GNSS fluctuations around
        # the median must not cause a stopped cab to switch banks.
        credit = 2.8 if i in (2,3) and CENTERS[3]<=v<=CENTERS[2] else 1.2
        return abs(v-CENTERS[i]) - (credit if old.get('number') == str(i+1) and old.get('quay') else 0.)

    index = min(range(len(CENTERS)), key=score)
    center = CENTERS[index]
    target = center
    heading = old['yaw'] if prev else row['yaw']
    yaw = (QUAY_YAW + (180. if math.cos(math.radians(heading-QUAY_YAW)) < 0 else 0.)) % 360.
    if prev:
        dt = (row['timestamp']-prev.stamp)*.001
        # A change of lane is continuous. Rate-limit the displayed transverse
        # coordinate itself so noisy fixes cannot reintroduce the GPS offset.
        step = min(1.45*dt,1.2)
        if old.get('quay'):
            # A creeping truck needs forward distance to change lanes.
            # Do not spend an elapsed-time budget to translate sideways.
            progress = abs(u-local(prev.x,prev.y)[0])
            step = min(step,.27*progress)
        target = max(last-step, min(last+step, center))
        target = min(CENTERS[0], target)
        if last >= LAND_EDGE:
            target = max(CENTERS[-1], target)
    number = str(index+1)
    pose = dict(x=u*a-target*b, y=u*b+target*a, yaw=yaw,
                quay='岸桥海侧' if index<3 else '岸桥陆侧', source='nearest',
                number=number, shift=round(abs(target-v),2))
    if abs(target-center) > .001:
        pose['changing'] = True
    else:
        # Both headings share one physical queue, with station increasing
        # along the same axis. Never space crossing traffic along this line.
        pose.update(lane='quay/'+number, station=u, a=a, b=b)
    return pose


def stopped_inland(row, size, was_quay):
    """Release lane 6 when the entire stopped truck is inland of the rail."""
    u,v = local(row['x'],row['y'])
    if not SPAN[0]<=u<=SPAN[1] or not 730.<=v<(737. if was_quay else LAND_WHEEL):
        return None
    angle = math.radians(row['yaw']-QUAY_YAW)
    reach = .5*(size[0]*abs(math.sin(angle))+size[1]*abs(math.cos(angle)))
    if abs(math.sin(angle))<.12 and v+reach<=LAND_WHEEL-.15:
        return dict(x=row['x'],y=row['y'],yaw=row['yaw'],inlandFix=True)


def separate_stopped(view, other, fleet, clear):
    """Resolve two distinct, stationary tracks quantised to one painted lane."""
    if (not view.get('quay') or view['quay']!=other.get('quay')
            or view.get('number')!=other.get('number') or not view.get('lane')
            or not other.get('lane') or view.get('wheelClearanceShift')):
        return False
    fixes = []
    for truck in (view,other):
        fix = fleet.tracks.get(truck['name'])
        if (not fix or fix.speed>.2 or fix.rest is None or fix.stamp-fix.rest<800
                or truck['info'].get('trackingState')):
            return False
        fixes.append(fix)
    first,second = fixes
    if abs(first.stamp-second.stamp)>2000:
        return False
    # Do not slide a visible parked vehicle when another vehicle appears.
    # Recover the previously suppressed one only, on its own side of the rails.
    if view['name'] not in fleet.pins:
        return False
    v = local(first.x,first.y)[1]
    w = local(second.x,second.y)[1]
    if abs(v-w)<3.2:
        return False
    i = int(view['number'])-1
    j = i+(1 if v<w else -1)
    if j//3!=i//3 or abs(v-CENTERS[j])>2.5:
        return False
    a,b = AXIS
    delta = CENTERS[j]-CENTERS[i]
    x,y = view['x']-b*delta,view['y']+a*delta
    if not clear(x,y):
        return False
    change = dict(number=str(j+1),lane='quay/'+str(j+1),shift=round(abs(v-CENTERS[j]),2),
                  quaySeparation=True)
    # Preserve the measured station and any independent queue displacement.
    first.pose.update(change,x=first.pose['x']-b*delta,y=first.pose['y']+a*delta)
    view.update(change,x=x,y=y)
    return True


def guard_quay(pose, row, size, prev):
    """Also protect the cab and trailer corners during oblique turns."""
    u,v = local(pose['x'],pose['y'])
    if not SPAN[0] <= u <= SPAN[1] or not 730. <= v <= 790.:
        return
    a,b = AXIS
    if prev and not pose.get('quay') and prev.pose.get('quay') and not pose.get('inlandFix'):
        # A confirmed GPS discontinuity can also include a bad heading.
        # Ease out of a lane without applying the entire cross-track error.
        last = local(prev.pose['x'],prev.pose['y'])[1]
        step = min(2., 5.*(row['timestamp']-prev.stamp)*.001)
        if abs(v-last) > step:
            v = last + math.copysign(step, v-last)
            pose.update(x=u*a-v*b, y=u*b+v*a)
            pose['shift'] = round(math.hypot(pose['x']-row['x'],pose['y']-row['y']),2)
    length,width = size
    theta = math.radians(pose['yaw']-QUAY_YAW)
    cross = abs(math.sin(theta))
    if v < 755.:
        if pose.get('quay') or v >= 739.5 or cross > .34:
            return
        # Parallel traffic approaching from the inland feeder stays outside
        # the wheels. Leave transverse movements free to cross the rail.
        limit = LAND_WHEEL-.15
    else:
        limit = SEA_EDGE-.08
    reach = .5*(length*cross + width*abs(math.cos(theta)))
    # Store the plane and half-extents for intermediate Kit frames: changing
    # yaw can put a corner outside even when both endpoints are inside.
    pose['quayEdge'] = (-b,a,limit,length*.5,width*.5)
    excess = v+reach-limit
    if excess > 0:
        pose['x'] += b*excess
        pose['y'] -= a*excess
        pose['shift'] = round(math.hypot(pose['x']-row['x'],pose['y']-row['y']),2)


def _wheel_plane(u, v, theta, half_length, half_width, station):
    """Return the separating plane requiring least travel, in quay axes."""
    a,b = math.cos(theta),math.sin(theta)
    best = None
    # The two unique face normals of each rectangle cover oblique corners.
    for nx,ny in ((1.,0.),(0.,1.),(a,b),(-b,a)):
        if nx*(station-u) + ny*(WHEEL_CENTER-v) < 0.:
            nx,ny = -nx,-ny
        wheel = WHEEL_HALF_LENGTH*abs(nx) + WHEEL_HALF_WIDTH*abs(ny)
        truck = half_length*abs(nx*a+ny*b) + half_width*abs(ny*a-nx*b)
        limit = nx*station + ny*WHEEL_CENTER - wheel - .16
        excess = nx*u + ny*v + truck - limit
        if best is None or excess < best[0]:
            best = excess,nx,ny,limit
    return best


def guard_wheels(vehicles, devices, sizes):
    """Check the final queue poses against live, rail-registered QC feet."""
    # Same registration tolerance as Survey.register in the Waisi viewer.
    stations = [u for r in devices if r.get('model') == 'QC'
                for u,v in [local(r['x'],r['y'])]
                if SPAN[0] <= u <= SPAN[1] and abs(v-754.175) <= 5.5]
    if not stations:
        return
    a,b = AXIS
    for raw,truck in zip((r for r in devices if r['kind']=='vehicle'),vehicles):
        u,v = local(truck['x'],truck['y'])
        if abs(v-WHEEL_CENTER) > 11.:
            continue
        length,width = sizes[truck['model']]
        theta = math.radians(truck['yaw']-QUAY_YAW)
        planes = [_wheel_plane(u,v,theta,length*.5,width*.5,q)
                  for q in stations if abs(q-u) < 21.]
        if not planes:
            continue
        shift,nx,ny,limit = max(planes)
        if shift < -1.:
            continue
        if shift > 0 and truck.get('info',{}).get('trackingState') == 'held':
            truck.update(pin=True,pinReason='wheel')
            continue
        # Do not invent a route through or around a moving machine. A deep
        # conflict, or two opposed constraints, gets the existing warning pin.
        if shift > 2.25 or (shift > 0 and any(
                error-shift*(nx*x+ny*y) > .001 for error,x,y,_ in planes)):
            truck.update(pin=True,pinReason='wheel')
            continue
        dx,dy = nx*a-ny*b,nx*b+ny*a
        truck['quayEdge'] = (dx,dy,limit,length*.5,width*.5)
        if shift > 0:
            truck['x'] -= shift*dx
            truck['y'] -= shift*dy
            truck['wheelClearanceShift'] = round(shift,2)
            truck['shift'] = round(math.hypot(truck['x']-raw['x'],truck['y']-raw['y']),2)
