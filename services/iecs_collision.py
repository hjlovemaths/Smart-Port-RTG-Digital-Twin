"""Conservative sampled 2D truck swept envelopes (not a physics solver)."""
import math


TRUCK_MOTION_SUBSTEP = .25


def rectangle(position,heading,length=7.9,width=1.6):
    t=math.radians(heading);long=(math.sin(t),-math.cos(t));side=(math.cos(t),math.sin(t))
    return [(position[0]+a*length/2*long[0]+b*width/2*side[0],
             position[1]+a*length/2*long[1]+b*width/2*side[1]) for a,b in ((1,1),(1,-1),(-1,-1),(-1,1))]


def overlap(a,b):
    for poly in (a,b):
        for p,q in zip(poly,poly[1:]+poly[:1]):
            axis=(-(q[1]-p[1]),q[0]-p[0])
            x=[v[0]*axis[0]+v[1]*axis[1] for v in a]
            y=[v[0]*axis[0]+v[1]*axis[1] for v in b]
            if max(x)<min(y) or max(y)<min(x):return False
    return True


def route_conflicts_with_stop(path, vehicle, stop, parked_vehicle):
    """Check whether a stopped truck could block a leg of another truck's trip."""
    length, width = vehicle.get('body_size', (7.9, 1.6))
    parked_size = parked_vehicle.get('body_size', (7.9, 1.6))
    radius = math.hypot(length, width) / 2
    clearance = radius + math.hypot(*parked_size) / 2 + TRUCK_MOTION_SUBSTEP
    # Port handoff lanes all approach the stop facing decreasing scene Y.
    parked = rectangle(stop, 0., *parked_size)
    x, y = stop[:2]
    for start, end in zip(path, path[1:]):
        if not (min(start[0], end[0]) - clearance <= x <= max(start[0], end[0]) + clearance
                and min(start[1], end[1]) - clearance <= y <= max(start[1], end[1]) + clearance):
            continue
        if math.hypot(x - start[0], y - start[1]) <= clearance:
            # Cover the full swing of the cab while it enters a new segment.
            return True
        dx, dy = end[0] - start[0], end[1] - start[1]
        center = ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2)
        envelope = rectangle(center, math.degrees(math.atan2(dx, -dy)),
                             length + math.hypot(dx, dy), width)
        if overlap(envelope, parked):
            return True
    return False


def swept_conflict(vehicle,end,heading,others):
    start=vehicle['position'];length=math.dist(start[:2],end[:2])
    size=vehicle.get('body_size',(7.9,1.6))
    radius=math.hypot(*size)/2
    # Two truck rectangles cannot touch if their centres are more than their
    # combined diagonal radii apart. Include the entire sampled translation.
    nearby=[other for other in others if other['id']!=vehicle['id'] and other['status'] not in ('departed','waiting_gate')
            and math.dist(start[:2],other['position'][:2])<=length+radius+math.hypot(*other.get('body_size',(7.9,1.6)))/2]
    if not nearby:return None
    turn=(heading-vehicle['heading']+180)%360-180
    samples=max(1,math.ceil(length/.15),math.ceil(abs(turn)/2))
    obstacles=[(other['id'],rectangle(other['position'],other['heading'],*other.get('body_size',(7.9,1.6))))
               for other in nearby]
    for i in range(samples+1):
        t=i/samples
        rect=rectangle([start[j]+(end[j]-start[j])*t for j in range(2)],vehicle['heading']+turn*t,*size)
        for identity,obstacle in obstacles:
            if overlap(rect,obstacle):return identity
    return None
