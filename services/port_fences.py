"""Read-only IECS fence snapshots. Only projected boundaries and their lifetimes leave the collector."""
import http.client
import json
import math
import re
import time

if __package__:
    from . import iecs_quay_tasks as iecs
    from .port_reports import fence_epoch
else:
    import iecs_quay_tasks as iecs
    from port_reports import fence_epoch


MAX_ROWS = 128
MAX_POINTS = 4096
MAX_RING = 256
_RING = r'\([^()]+\)'
_POLYGON = rf'\(\s*{_RING}(?:\s*,\s*{_RING})*\s*\)'
_SHAPES = {'LINESTRING': _RING, 'POLYGON': _POLYGON,
           'MULTIPOLYGON': rf'\(\s*{_POLYGON}(?:\s*,\s*{_POLYGON})*\s*\)'}
_HEADER = re.compile(r'(?:SRID\s*=\s*4326\s*;\s*)?(LINESTRING|POLYGON|MULTIPOLYGON)\s*(ZM|Z|M)?\s*',re.I)
_NUMBER = r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?'
_PAIR = re.compile(rf'{_NUMBER},{_NUMBER}')


def _pairs(body, dimensions):
    # IECS also calls space-separated lon,lat pairs "wkt". Some feeds use
    # commas between all ordinates. Do not salvage partial coordinates.
    body = body.strip().replace(' ,',',').replace(', ',',')
    if dimensions == 2 and _PAIR.match(body):
        for chunk in re.split(r' ?[;|] ?| ',body):
            coords = chunk.split(',')
            if len(coords)%2 or any(not re.fullmatch(_NUMBER,t) for t in coords):
                raise ValueError
            for i in range(0,len(coords),2):
                yield coords[i:i+2]
    else:
        for pair in body.split(','):
            parts = pair.split()
            if len(parts)!=dimensions or any(not re.fullmatch(_NUMBER,t) or not math.isfinite(float(t)) for t in parts):
                raise ValueError
            yield parts[:2]


def _cross(a,b,c):
    return (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0])


def _validate(points):
    if len(points)<3 or len(set(points))!=len(points):
        raise ValueError
    edges = list(zip(points,points[1:]+points[:1]))
    if abs(sum(a[0]*b[1]-a[1]*b[0] for a,b in edges)) < .2:
        raise ValueError
    # Avoid joining non-neighbouring edges through a crossing. The per-ring
    # limit bounds this check and keeps malformed polygons out of the scene.
    for i,(a,b) in enumerate(edges):
        for j in range(i+2,len(edges)):
            if i==0 and j==len(edges)-1:
                continue
            c,d = edges[j]
            if any(max(a[k],b[k])<min(c[k],d[k]) or max(c[k],d[k])<min(a[k],b[k]) for k in (0,1)):
                continue
            if _cross(a,b,c)*_cross(a,b,d)<=0 and _cross(c,d,a)*_cross(c,d,b)<=0:
                raise ValueError


def _rings(value,xy,budget):
    if not isinstance(value,str) or not value or len(value)>32768:
        raise ValueError
    value = ' '.join(value.split())
    header = _HEADER.match(value)
    if header:
        kind = header[1].upper()
        dimensions = 2 + len(header[2] or '')
        coords = value[header.end():]
        if not re.fullmatch(_SHAPES[kind],coords):
            raise ValueError
        bodies = [part[1:-1] for part in re.findall(_RING,coords)]
    else:
        kind, dimensions, bodies = '', 2, [value]
    if len(bodies)>32:
        raise ValueError
    rings = []
    for body in bodies:
        points = []
        for i,(lon,lat) in enumerate(_pairs(body,dimensions)):
            if i>MAX_RING or len(lon)>32 or len(lat)>32:
                raise ValueError
            # Use the same port bounds and ENU origin as real-time vehicles.
            x,y = xy(lon+','+lat)
            if not (abs(x)<8000 and abs(y)<8000):
                raise ValueError
            p = (round(x,3),round(y,3))
            if not points or p!=points[-1]:
                points.append(p)
        if points and points[0]==points[-1]:
            points.pop()
        elif kind=='LINESTRING':
            raise ValueError
        budget -= len(points)
        if budget<0 or len(points)>MAX_RING:
            raise ValueError
        _validate(points)
        rings.append([list(p) for p in points])
    return rings


def normalize(data,xy,now):
    """Keep future and expired records so Kit can switch at exact boundaries."""
    if isinstance(data,str) and data.strip().startswith(('[','{')):
        data = json.loads(data)
    if data in ({},'',None):
        data = []
    if isinstance(data,dict):
        data = next((data[k] for k in ('rows','records','list','data') if k in data),[data])
    if not isinstance(data,list):
        raise ValueError
    items = []
    budget = MAX_POINTS
    for row in data[:MAX_ROWS]:
        if not isinstance(row,dict):
            continue
        fields = {k.lower().replace('-','').replace('_',''):v for k,v in row.items() if isinstance(k,str)}
        start,end = (fence_epoch(fields.get(k)) for k in ('starttime','endtime'))
        if start is None or end is None or end<start:
            continue
        try:
            rings = _rings(fields.get('wkt'),xy,budget)
        except (ValueError,TypeError,OverflowError):
            continue
        budget -= sum(map(len,rings))
        items.append(dict(start=start,end=end,rings=rings))
    return dict(updated=now,state='ok',total=len(data),rejected=len(data)-len(items),items=items)


def poll_fences(auth,xy,latest,stop):
    """Replace the whole snapshot after each read. Failures never renew its lifetime."""
    cache = {}
    snapshot = dict(updated=0,state='pending',total=0,rejected=0,items=[])
    latest['fences'] = snapshot
    while not stop.is_set():
        try:
            data = iecs.query_iecs('getEFence',*auth,_token_cache=cache)
            snapshot = normalize(data,xy,time.time())
        except (OSError,http.client.HTTPException,RuntimeError,ValueError,TypeError,OverflowError):
            snapshot = dict(snapshot,state='error')
        if stop.is_set():
            return
        latest['fences'] = snapshot
        stop.wait(30)
