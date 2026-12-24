"""Offline clearance test for Waisi bridge lanes. Run with Kit Python."""
from math import cos, hypot, radians, sin
from pathlib import Path
import sys

from pxr import Gf, Usd, UsdGeom

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'blender'))
from waigaoqiao_iecs import LocalENU, shapefile_features


# Span bounds in the rotated quay frame, ordered by the actual USD names.
# Count down/up traffic separately: three bridges have asymmetric striping.
SPANS = ((516, 682, 2, 2), (500, 661, 3, 3), (502, 674, 2, 3),
         (510, 682, 2, 3), (500, 674, 2, 3))
C, S = cos(radians(-28.3983)), sin(radians(-28.3983))
# Conservative composite envelope: OTK length, AIV width, tractor cab height.
HALF_LENGTH, HALF_WIDTH, HEIGHT = 17.27 / 2, 3.07 / 2, 4.5


def quay(p):
    return p[0]*C + p[1]*S, p[1]*C - p[0]*S


def road_vertices(root, cache):
    for prim in root.GetFilteredChildren(Usd.TraverseInstanceProxies()):
        if prim.IsA(UsdGeom.Mesh):
            matrix = cache.GetLocalToWorldTransform(prim)
            for point in prim.GetAttribute('points').Get():
                p = matrix.Transform(Gf.Vec3d(point))
                if -.06 <= p[2] <= HEIGHT:
                    yield quay(p)


def lanes():
    project = LocalENU(121.6457, 31.3348)
    for record, parts in shapefile_features(ROOT / 'doc/map/iecs/lane_vector.shp'):
        if record.get('lv_fc') != '5':
            continue
        for part in parts:
            points = [quay(project(p)) for p in part]
            for (x,y), (u,v) in zip(points, points[1:]):
                if min(y,v) <= 600 < max(y,v):
                    yield record['lvid'], x + (u-x)*(600-y)/(v-y), points
                    break


def clearance(line, obstacles):
    """Sweep the full rigid vehicle along each surveyed segment, including bends."""
    gap = float('inf')
    for (x,y), (u,v) in zip(line, line[1:]):
        length = hypot(u-x, v-y)
        if length < .001:
            continue
        a, b = (u-x)/length, (v-y)/length
        for ox, oy in obstacles:
            along = (ox-x)*a + (oy-y)*b
            if -HALF_LENGTH <= along <= length + HALF_LENGTH:
                gap = min(gap, abs((oy-y)*a - (ox-x)*b) - HALF_WIDTH)
    return gap


def check():
    stage = Usd.Stage.Open(str(ROOT / 'omniverse/scenes/waisi.usda'), Usd.Stage.LoadNone)
    cache = UsdGeom.XformCache()
    roads = list(lanes())
    lamps = stage.GetPrimAtPath('/World/WaigaoqiaoReferenceFacilities/Lighting/Road')
    seen = set()
    for i, (start, end, down, up) in enumerate(SPANS, 1):
        bridge = stage.GetPrimAtPath(f'/World/WaisiBridgeDetail/Bridge_{i:02}')
        rail = list(road_vertices(bridge, cache))
        assert rail and bridge.GetChild('Curb') and bridge.GetChild('Galvanized')
        at_mid = [x for x,y in rail if abs(y-600) < 6]
        left, right = min(at_mid), max(at_mid)
        assert right-left > 17
        poles = []
        for lamp in lamps.GetChildren():
            x,y = quay(cache.GetLocalToWorldTransform(lamp).ExtractTranslation())
            if start < y < end and left-8 < x < right+8:
                poles.extend(road_vertices(lamp,cache))
        assert poles, i
        selected = [(name,line) for name,x,line in roads if left < x < right]
        assert len(selected) == down + up
        assert sum(line[0][1] > line[-1][1] for _,line in selected) == down
        nearest = [float('inf'), float('inf')]
        for name,line in selected:
            assert name not in seen
            seen.add(name)
            assert min(line[0][1],line[-1][1]) <= start-HALF_LENGTH
            assert max(line[0][1],line[-1][1]) >= end+HALF_LENGTH
            for j,obstacles in enumerate((rail,poles)):
                gap = clearance(line,obstacles)
                assert .45 < gap < 30, (i,name,('rail','pole')[j],gap)
                nearest[j] = min(nearest[j],gap)
        print(f'Bridge_{i:02}: {down}+{up} lanes, rail {nearest[0]:.3f} m, pole {nearest[1]:.3f} m')
    assert len(seen) == len(roads) == 25
    assert not stage.GetRootLayer().dirty


if __name__ == '__main__':
    check()
