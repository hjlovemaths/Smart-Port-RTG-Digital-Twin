"""2-D support of the actual Waisi land, quay and bridge slabs."""
from collections import defaultdict
import math


CELL = 20.


def _segments(ring):
    for i,p in enumerate(ring):
        yield ring[i-1],p


class _Slab:
    def __init__(self, ring):
        self.ring = ring
        xs,ys = zip(*ring)
        self.bounds = min(xs),min(ys),max(xs),max(ys)
        self.lines = defaultdict(list)
        for (x,y),(u,v) in _segments(ring):
            if abs(y-v)<1e-9:
                continue
            slope = (u-x)/(v-y)
            low,high = min(y,v),max(y,v)
            for j in range(math.floor(low/CELL),math.floor(high/CELL)+1):
                self.lines[j].append((low,high,x-y*slope,slope))

    def contains(self,x,y):
        left,bottom,right,top = self.bounds
        if not (left<=x<=right and bottom<=y<=top):
            return False
        inside = False
        for low,high,base,slope in self.lines.get(math.floor(y/CELL),()):
            if low<=y<high and x<base+y*slope:
                inside = not inside
        return inside


def _outer_edges(slabs):
    """Clip out the seams at the bridgeheads, keeping only exposed edges."""
    for source in slabs:
        for (x,y),(u,v) in _segments(source.ring):
            dx,dy = u-x,v-y
            if abs(dx)+abs(dy)<.00001:
                continue
            cuts = {0.,1.}
            others = []
            for slab in slabs:
                if slab is source:
                    continue
                left,bottom,right,top = slab.bounds
                if max(x,u)<left or min(x,u)>right or max(y,v)<bottom or min(y,v)>top:
                    continue
                others.append(slab)
                for (a,b),(c,d) in _segments(slab.ring):
                    sx,sy = c-a,d-b
                    det = dx*sy-dy*sx
                    if abs(det)<1e-9:
                        continue
                    t = ((a-x)*sy-(b-y)*sx)/det
                    k = ((a-x)*dy-(b-y)*dx)/det
                    if 0<t<1 and 0<=k<=1:
                        cuts.add(t)
            ts = sorted(cuts)
            for t,h in zip(ts,ts[1:]):
                m = (t+h)*.5
                if not any(other.contains(x+dx*m,y+dy*m) for other in others):
                    yield x+dx*t,y+dy*t,x+dx*h,y+dy*h


class DeckSurface:
    """A vehicle must be inside the slab union with no exposed edge through it."""
    @classmethod
    def from_stage(cls,stage):
        from pxr import UsdGeom
        world = stage.GetPrimAtPath('/World')
        rings = []
        cache = UsdGeom.XformCache()
        # The ground-only monitor nests the same footprints under a survey
        # root and writes the top ring first, including for its approaches.
        ground = None if world.GetChild('Landside') else world.GetChild('WaigaoqiaoGround')
        meshes = ground.GetChildren() if ground else world.GetChildren()
        if ground and ground.GetChild('Approaches'):
            meshes = list(meshes) + list(ground.GetChild('Approaches').GetChildren())
        for p in meshes:
            name = p.GetName()
            if name not in ('Landside','MainlineQuay') and not name.startswith(('Bridge_','Connector_')):
                continue
            if not p.IsA(UsdGeom.Mesh):
                continue
            # build_waigaoqiao_port.slab retains the ordered bottom ring
            # even after the paved top is split into individual road faces.
            pts = p.GetAttribute('points').Get()
            if not pts or (not ground and pts[0][2]>-.5):
                continue
            matrix = cache.GetLocalToWorldTransform(p)
            ring = []
            for point in pts:
                if abs(point[2]-pts[0][2])>.001:
                    break
                v = matrix.Transform(point)
                ring.append((v[0],v[1]))
            if len(ring)>=3:
                rings.append(ring)
        return cls(rings)

    def __init__(self,rings):
        self.slabs = [_Slab(ring) for ring in rings]
        self.edges = defaultdict(list)
        self.interior = {}
        for x,y,u,v in _outer_edges(self.slabs):
            # Split long diagonal waterfront edges to keep the index local.
            length = math.hypot(u-x,v-y)
            if length<1e-5:
                continue
            n = max(1,math.ceil(length/CELL))
            a,b = (u-x)/length,(v-y)/length
            half = length/(2*n)
            for k in range(n):
                cx,cy = x+(k+.5)*2*half*a,y+(k+.5)*2*half*b
                wx,wy = abs(a)*half+10.,abs(b)*half+10.
                for i in range(math.floor((cx-wx)/CELL),math.floor((cx+wx)/CELL)+1):
                    for j in range(math.floor((cy-wy)/CELL),math.floor((cy+wy)/CELL)+1):
                        self.edges[i,j].append((cx,cy,a,b,half))

    def contains(self,x,y):
        return any(slab.contains(x,y) for slab in self.slabs)

    def supports(self,x,y,yaw,length,width):
        if not self.slabs:
            return True
        key = math.floor(x/CELL),math.floor(y/CELL)
        edges = self.edges.get(key)
        if not edges:
            if key not in self.interior:
                self.interior[key] = self.contains(x,y)
            return self.interior[key]
        if not self.contains(x,y):
            return False
        theta = math.radians(yaw)
        c,s = math.cos(theta),math.sin(theta)
        l,w = length*.5+.06,width*.5+.06
        for px,py,a,b,h in edges:
            dx,dy = x-px,y-py
            dot,cross = abs(a*c+b*s),abs(a*s-b*c)
            if (abs(c*dx+s*dy)<l+h*dot and abs(c*dy-s*dx)<w+h*cross
                    and abs(a*dy-b*dx)<l*cross+w*dot):
                return False
        return True
