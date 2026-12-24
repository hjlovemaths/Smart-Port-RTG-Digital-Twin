"""Replay legacy monitor snapshots against the painted Waisi lanes in Kit USD."""
from copy import deepcopy
import math
from pathlib import Path
import sys

from pxr import Gf, Sdf, Usd, UsdGeom

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'omniverse/scripts'), str(ROOT/'services')]
from port_mqtt_layer import Layer, device_path
from port_mqtt_vessels import vessel_session


def arrow(stage, lane):
    """Use the first quad of the actual arrow shaft, independent of LaneMap."""
    paint = stage.GetPrimAtPath('/World/PortDirectionalArrows')
    index = list(paint.GetAttribute('iecs:sourceIds').Get()).index(lane)
    face = list(paint.GetAttribute('primvars:iecs:sourceIndex').Get()).index(index)
    counts = paint.GetAttribute('faceVertexCounts').Get()
    assert counts[face] == 4
    start = sum(counts[:face])
    vertices = paint.GetAttribute('faceVertexIndices').Get()[start:start+4]
    points = paint.GetAttribute('points').Get()
    world = UsdGeom.XformCache().GetLocalToWorldTransform(paint)
    a, b, c, d = (world.Transform(Gf.Vec3d(points[i])) for i in vertices)
    return (c+d)*.5, (c+d-a-b).GetNormalized()


def snapshot(name, origin, yaw, speed, road, number, old, now, delta):
    stamp = round(now*1000)
    info = dict(positionSource='monitor_realMsg', positionReceived=stamp,
                vehicleSpeed=speed, heading=(90.-yaw)%360., laneTimestamp=stamp,
                reportedRoad=road, reportedLane=number)
    display = dict(x=old[0]+delta[0], y=old[1]+delta[1], yaw=old[2],
                   number=number, source='reported', shift=round(math.dist(origin, old[:2]), 2),
                   poseStamp=stamp, poseSource='monitor_realMsg')
    return dict(kind='vehicle', model='ITK', name=name, good=True, timestamp=stamp,
                x=origin[0]+delta[0], y=origin[1]+delta[1], yaw=yaw, info=info, display=display)


def verify():
    source = Sdf.Layer.FindOrOpen((ROOT/'omniverse/scenes/waisi.usda').as_posix())
    stage = Usd.Stage.Open(source, vessel_session())
    layer = Layer(stage, smooth=True)
    try:
        # H389 was drawn on the opposite side of the yellow lines. H341 was
        # already on the correct centreline but its cab faced backwards.
        cases = [
            ('H389', (417.395, 153.403), 330.24, 6.82, '1000000512770814301', '1',
             (418.31, 154.86, 327.91), '1030000511330816121', (416.08, 151.31), 'lane'),
            ('H341', (-228.59, 546.83), 327.9, 6.56, '1000000416153532121', '3',
             (-228.59, 546.83, 147.91), '1030000408893524121', (-228.59, 546.83), 'heading'),
        ]
        paint = [arrow(stage, case[7]) for case in cases]
        assert Gf.Dot(arrow(stage, '1030000514000813301')[1], paint[0][1]) < -.99999
        for i in range(4):
            now = 100. + i*.3
            raw = [snapshot(*case[:7], now, forward*(2.*i))
                   for case, (_, forward) in zip(cases, paint)]
            before = deepcopy(raw)
            layer.animate(now)
            rows = [layer.survey.register(r.copy(), now, stock=layer.stacks, sample_time=now)
                    for r in raw]
            layer.apply(rows, now)
            assert raw == before

        # Let the last 2 m observation finish interpolating without another fix.
        layer.animate(now+2.)
        cache = UsdGeom.XformCache()
        for row, case, (mark, forward) in zip(rows, cases, paint):
            assert not row.get('pin') and not row.get('offSurface'), row
            assert row.get('laneCorrection', {}).get('kind') == case[-1], row
            assert row['number'] == case[5]
            truck = stage.GetPrimAtPath(device_path(row))
            cab = truck.GetChild('Tractor').GetChild('CAD')
            assert cab.IsInstance() and UsdGeom.Imageable(cab).ComputeVisibility() == 'inherited'
            heading = cache.GetLocalToWorldTransform(cab).TransformDir(Gf.Vec3d.XAxis())
            assert Gf.Dot(heading.GetNormalized(), forward) > .99999, row
            center = cache.GetLocalToWorldTransform(truck).ExtractTranslation()
            delta = center-mark
            assert abs(delta[0]*forward[1]-delta[1]*forward[0]) < .02, row
            expected = Gf.Vec3d(*case[8], 0.) + forward*6.
            assert math.dist(center[:2], expected[:2]) < .025, (row, center, expected)
        assert raw == before and not layer.failed_rigs
    finally:
        layer.close()
    assert not source.dirty
    print('H389 lane and H341 cab match the painted arrows after four moving legacy snapshots')


if __name__ == '__main__':
    verify()
