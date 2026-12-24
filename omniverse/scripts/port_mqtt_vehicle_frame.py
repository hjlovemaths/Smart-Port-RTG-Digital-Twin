"""Keep separately interpolated vehicle bodies apart at a shared render time."""
import math


def include_load(row, size, cargo):
    """Compute the union along CAD +X, including a 45 ft box's rear overhang."""
    row.pop('_longitudinal',None)
    if cargo:
        half = size[0]/2
        offset,radius = cargo.dock.center,cargo.box.length/2
        rear,front = min(-half,offset-radius),max(half,offset+radius)
        if front-rear>size[0]:
            row['_longitudinal'] = ((front+rear)/2,front-rear)


def yard_hit(yard,row,pose):
    length,width = yard.SIZE[row['model']]
    if '_longitudinal' in row:
        offset,length = row['_longitudinal']
        x,y,yaw = pose
        a = math.radians(yaw)
        pose = x+offset*math.cos(a),y+offset*math.sin(a),yaw
    return yard.overlaps(*pose,length,width)


def _body(pose, size, row):
    x,y,yaw = pose
    t = math.radians(yaw)
    c,s = math.cos(t),math.sin(t)
    if '_longitudinal' in row:
        offset,length = row['_longitudinal']
        return x+offset*c,y+offset*s,c,s,length*.5,size[1]*.5
    return x,y,c,s,size[0]*.5,size[1]*.5


def _touch(a,b):
    x,y,c,s,l,w = a
    u,v,p,q,h,r = b
    x,y = x-u,y-v
    if abs(x)>18. or abs(y)>18.:
        return False
    parallel,perpendicular = abs(c*p+s*q),abs(c*q-s*p)
    return (abs(x*c+y*s)<l+h*parallel+r*perpendicular and
            abs(y*c-x*s)<w+r*parallel+h*perpendicular and
            abs(x*p+y*q)<h+l*parallel+w*perpendicular and
            abs(y*p-x*q)<r+w*parallel+l*perpendicular)


def _pairs(bodies):
    ordered = sorted(bodies,key=lambda k:bodies[k][0])
    for i,key in enumerate(ordered):
        body = bodies[key]
        for j in range(i-1,-1,-1):
            other = ordered[j]
            b = bodies[other]
            if body[0]-b[0]>18.:
                break
            if abs(body[1]-b[1])<=18. and _touch(body,b):
                yield key,other


def separate_frame(tracks,moving,poses,yard):
    """Only retime interpolated poses. Confirmed stops and dock poses stay put.

    A slow camera frame or different feed periods can leave a following
    truck ahead of its leader's animation. Hold progress along the original
    path, or finish the affected animation at its already verified endpoint.
    """
    if not moving or len(tracks)<2:
        return
    bodies = {}
    for key,track in tracks.items():
        r = track.row
        if not r.get('pin'):
            pose = poses.get(key) or (r['x'],r['y'],r['yaw'])
            bodies[key] = _body(pose,yard.SIZE[r['model']],r)

    def replace(changes):
        checked = {}
        for key,pose in changes.items():
            track = tracks[key]
            size = yard.SIZE[track.row['model']]
            if yard_hit(yard,track.row,pose):
                return False
            body = _body(pose,size,track.row)
            if any(_touch(body,b) for k,b in bodies.items() if k not in changes):
                return False
            if any(_touch(body,b) for b in checked.values()):
                return False
            checked[key] = body
        bodies.update(checked)
        poses.update(changes)
        for key in changes:
            tracks[key].yielded = True
        return True

    # Fixes are checked against every other proposed pose. Never manufacture
    # a new lane, or conceal a vehicle solely because the two clocks differ.
    for a,b in list(_pairs(bodies)):
        if not _touch(bodies[a],bodies[b]):
            continue
        active = [key for key in (a,b) if key in moving]
        if not active:
            continue
        previous = {}
        for key in active:
            r = tracks[key].row
            old = r['x'],r['y'],r['yaw']
            if old!=poses.get(key,old) and not r.get('quayEdge'):
                previous[key] = old
        if any(replace({key:pose}) for key,pose in previous.items()):
            continue
        if len(previous)==2 and replace(previous):
            continue
        # The current sample can make a formerly clear waiting position
        # invalid. In that case advance only the minimum necessary tracks.
        for key in active:
            if replace({key:tracks[key].target}):
                moving.pop(key,None)
                break
        else:
            if len(active)>1 and replace({key:tracks[key].target for key in active}):
                for key in active:
                    moving.pop(key,None)
