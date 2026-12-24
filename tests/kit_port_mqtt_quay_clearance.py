"""Check Waisi's six painted apron lanes against actual Kit CAD and USD geometry."""
import math
from pathlib import Path
import struct
import sys

from pxr import Gf, Usd, UsdGeom


ROOT = Path(__file__).resolve().parents[1] / 'omniverse/scenes'
sys.path.insert(0, str(ROOT.parents[1]))
from services.port_mqtt_quay import AXIS, CENTERS, LAND_EDGE, LAND_WHEEL, OPENINGS, SEA_EDGE, SPAN
from services.port_mqtt_quay import WHEEL_CENTER, WHEEL_HALF_LENGTH, WHEEL_HALF_WIDTH

C, S = math.cos(math.radians(-28.3983)), math.sin(math.radians(-28.3983))
HALF_LENGTH, HALF_WIDTH, HEIGHT = 17.27 / 2, 3.07 / 2, 4.5


def quay(point):
    x, y, z = point
    return C*x + S*y, C*y - S*x, z


def world_points(prim, cache):
    transform = cache.GetLocalToWorldTransform(prim)
    for point in prim.GetAttribute('points').Get():
        yield quay(transform.Transform(Gf.Vec3d(point)))


def gantry_limits(cad, cache):
    """Project the low gantry vertices, including the wheel assemblies.

    The normalized CAD root faces along the rails. Relative to a moving QC
    the continuous sweep of the vehicle is an infinitely long strip.
    """
    mesh = cad.GetPrimAtPath('/QC/Gantry/CAD')
    matrix = cache.GetLocalToWorldTransform(mesh)
    assert matrix[0][2] == matrix[1][2] == 0.
    a,b,c,d = (matrix[i][1] for i in range(4))
    h,z0 = matrix[2][2], matrix[3][2]
    land, sea, half, inland = -math.inf, math.inf, 0., math.inf
    for x,y,z in struct.iter_unpack('fff',memoryview(mesh.GetAttribute('points').Get())):
        if z*h + z0 > HEIGHT:
            continue
        across = x*a + y*b + z*c + d
        if across > 0.:
            sea = min(sea, across)
        else:
            land = max(land, across)
            inland = min(inland, across)
        half = max(half, abs(x*matrix[0][0] + y*matrix[1][0] + z*matrix[2][0] + matrix[3][0]))
    assert 10.7 < half < 10.8 and -13.6 < land < -13.4 and 13.4 < sea < 13.6
    assert half <= WHEEL_HALF_LENGTH
    return land, sea, inland


def waterfront_limit(stage, cache, span):
    """Landward extent of the instance prototypes at their actual stations."""
    limit = math.inf
    for name in ('Bollards','Fenders','RescueStations'):
        inst = stage.GetPrimAtPath('/World/WaisiQuayDetail/' + name)
        transform = cache.GetLocalToWorldTransform(inst)
        proto = inst.GetChild('Prototype')
        points = [p for mesh in Usd.PrimRange(proto) if mesh.IsA(UsdGeom.Mesh)
                  for p in world_points(mesh,cache)]
        assert points
        for offset in inst.GetAttribute('positions').Get():
            x,y,_ = quay(transform.TransformDir(Gf.Vec3d(offset)))
            if span[0]-HALF_LENGTH <= x <= span[1]+HALF_LENGTH:
                limit = min(limit, y + min(p[1] for p in points))
    assert 770.5 < limit < 770.9
    return limit


def check():
    stage = Usd.Stage.Open((ROOT/'waisi.usda').as_posix())
    cad = Usd.Stage.Open((ROOT/'waisi_monitor_cad.usda').as_posix())
    cache = UsdGeom.XformCache()
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default','render'])
    for model in ('ITK','OTK','AIV'):
        box = bounds.ComputeWorldBound(cad.GetPrimAtPath('/'+model)).ComputeAlignedRange()
        for vertex in (box.GetMin(),box.GetMax()):
            assert abs(vertex[0]) <= HALF_LENGTH and abs(vertex[1]) <= HALF_WIDTH
        assert box.GetMax()[2] < HEIGHT
    marks = stage.GetPrimAtPath('/World/QuayLaneMarkings')
    centers = list(marks.GetAttribute('smartPort:laneCenters').Get())
    assert tuple(centers) == CENTERS and (C,S) == AXIS
    edges = marks.GetAttribute('smartPort:laneEdges').Get()
    assert (edges[0],edges[-1]) == (LAND_EDGE,SEA_EDGE)
    span = tuple(marks.GetAttribute('smartPort:longitudinalSpan').Get())
    assert span == SPAN
    painted = marks.GetAttribute('smartPort:paintedSpans').Get()
    assert tuple(zip([span[0]]+[p[1] for p in painted],
                     [p[0] for p in painted]+[span[1]])) == OPENINGS
    rails = stage.GetPrimAtPath('/World/WaigaoqiaoProjectRails')
    actual = sorted({round(y,3) for _,y,_ in world_points(rails,cache)})
    assert actual == [739.85,768.50]
    axis = sum(actual)*.5
    land, sea, inland = gantry_limits(cad,cache)
    assert abs(axis+inland-LAND_WHEEL) < .01, axis+inland
    assert WHEEL_CENTER-WHEEL_HALF_WIDTH <= axis+inland < axis+land <= WHEEL_CENTER+WHEEL_HALF_WIDTH
    fitting = waterfront_limit(stage,cache,span)
    white = [y for _,y,_ in world_points(marks.GetChild('WhiteLaneLines'),cache)]
    median = [y for _,y,_ in world_points(marks.GetChild('MedianWarning'),cache)]
    for i,center in enumerate(centers, 1):
        body = center-HALF_WIDTH, center+HALF_WIDTH
        paint_gap = min(min(abs(y-center) for y in white) - HALF_WIDTH,
                        max(body[0]-max(median), min(median)-body[1]))
        qc_gap = min(body[0]-(axis+land), axis+sea-body[1])
        fitting_gap = fitting-body[1]
        assert paint_gap > .149 and qc_gap > 1.65 and fitting_gap > 4.6, i
        print(f'Lane {i} at {center:.3f} m: paint {paint_gap:.3f}, gantry {qc_gap:.3f}, fittings {fitting_gap:.3f} m')
    assert not stage.GetRootLayer().dirty and not cad.GetRootLayer().dirty


if __name__ == '__main__':
    check()
