import json
import math
from pathlib import Path

import pytest

pytest.importorskip('pxr')
from pxr import Usd, UsdGeom


SCENE = Path(__file__).resolve().parents[1] / 'omniverse/scenes/sim2real_rtg220.usda'
ROOT = '/World/Sim2Real'


def test_sim2real_rtg220_land_in_same_bay_and_leave_gantry_and_truck_fixed():
    stage = Usd.Stage.Open(str(SCENE))
    assert stage is not None and stage.GetDefaultPrim().GetPath() == '/World'
    root = stage.GetPrimAtPath(ROOT)
    layout = json.loads(root.GetAttribute('sim2real:layout').Get())
    rig = stage.GetPrimAtPath(ROOT + '/RTG220')
    truck = stage.GetPrimAtPath(ROOT + '/Truck')
    load = stage.GetPrimAtPath(ROOT + '/Load')
    trolley = stage.GetPrimAtPath(ROOT + '/RTG220/Trolley')
    assert all((rig, truck, load, trolley))
    assert UsdGeom.Camera(stage.GetPrimAtPath(ROOT + '/Cameras/Overview'))
    assert UsdGeom.GetStageUpAxis(stage) == 'Z'
    assert UsdGeom.GetStageMetersPerUnit(stage) == 1
    assert root.GetAttribute('sim2real:sourceBay').Get() == '4C / 015 / R03'
    assert root.GetAttribute('sim2real:truckLaneId').Get() == 1030000673711278301
    assert layout['fixedGantry'] and layout['pickup']['x'] == layout['dropoff']['x']

    trolley_position = trolley.GetAttribute('xformOp:translate:sim2real')
    times = trolley_position.GetTimeSamples()
    assert len(times) > 900
    assert max(trolley_position.Get(t)[0] for t in times) - min(trolley_position.Get(t)[0] for t in times) > 8
    assert len({trolley_position.Get(t)[1] for t in times}) == 1
    assert len({trolley_position.Get(t)[2] for t in times}) == 1
    cache = UsdGeom.XformCache(times[0])
    rig_transform = cache.GetLocalToWorldTransform(rig)
    truck_transform = cache.GetLocalToWorldTransform(truck)
    for sample in times[::23] + times[-1:]:
        cache.SetTime(sample)
        assert cache.GetLocalToWorldTransform(rig) == rig_transform
        assert cache.GetLocalToWorldTransform(truck) == truck_transform
    for sample, key in ((times[0], 'pickup'), (times[-1], 'dropoff')):
        cache.SetTime(sample)
        pivot = rig_transform.GetInverse().Transform(cache.GetLocalToWorldTransform(load).ExtractTranslation())
        location = layout[key]
        assert math.hypot(pivot[0] - location['y'], pivot[1] - location['x']) < 0.06
        assert pivot[2] == pytest.approx(location['z'], abs=0.02)
    assert root.GetAttribute('sim2real:phase').Get(times[-1]) == 'complete'


def test_white_cab_faces_camera_and_seats_match_physics_dropoff():
    stage = Usd.Stage.Open(str(SCENE))
    root = stage.GetPrimAtPath(ROOT)
    target = json.loads(root.GetAttribute('sim2real:layout').Get())['dropoff']
    truck = stage.GetPrimAtPath(ROOT + '/Truck')
    assert truck.GetAttribute('vehicle:number').Get() == 'WQ-ITT-10'
    components = truck.GetChild('Body').GetChild('Components')
    assert components.GetChild('Glass') and components.GetChild('Orange')
    assert truck.GetChild('DispatchBeacon')
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render'])
    assert bounds.ComputeRelativeBound(components.GetChild('Roof'), root).ComputeAlignedRange().GetMidpoint()[1] > 0
    pads = components.GetChild('Iron')
    matrix, _ = UsdGeom.XformCache().ComputeRelativeTransform(pads, root)
    pts = [matrix.Transform(p) for p in UsdGeom.Mesh(pads).GetPointsAttr().Get()]
    assert max(p[2] for p in pts) == pytest.approx(target['z'], abs=.001)
    # The load must occupy the cab end of the trailer and leave the rear half free.
    half_length = json.loads(root.GetAttribute('sim2real:layout').Get())['container']['length'] / 2
    cab = bounds.ComputeRelativeBound(components.GetChild('Glass'), root).ComputeAlignedRange()
    assert .1 < cab.GetMin()[1] - half_length < .4
    assert min(p[1] for p in pts) < -half_length - 5.9
    for x in (-1.103, 1.103):
        for y in (-2.935, 2.935):
            assert any(abs(p[0] - target['y'] - x) < .08 and abs(p[1] - y) < .08 and
                       abs(p[2] - target['z']) < .001 for p in pts)


@pytest.mark.parametrize('marking', ['WhiteMarkings', 'Yard_4C_RTGTireMarkings', 'SingleBays_Yard_4C'])
def test_lane_paint_continues_across_both_edges(marking):
    stage = Usd.Stage.Open(str(SCENE))
    root = stage.GetPrimAtPath(ROOT)
    transforms = UsdGeom.XformCache()

    def ends(path, y):
        group = stage.GetPrimAtPath(ROOT + path + '/' + marking)
        points = set()
        for mesh in Usd.PrimRange(group, Usd.TraverseInstanceProxies()):
            if mesh.IsA(UsdGeom.Mesh):
                transform, _ = transforms.ComputeRelativeTransform(mesh, root)
                for vertex in UsdGeom.Mesh(mesh).GetPointsAttr().Get():
                    x, along, z = transform.Transform(vertex)
                    if abs(along - y) < .001:
                        points.add((round(x, 4), round(z, 4)))
        return points

    for side in (-1, 1):
        y = 24 * side
        lane = ends('/Yard', y)
        assert lane and ends(f'/Background/Yard_1_{4+side}/Pavement', y) == lane


def test_sim2real_rtg220_rope_and_load_keep_swinging_at_parked_trolley():
    stage = Usd.Stage.Open(str(SCENE))
    root = stage.GetPrimAtPath(ROOT)
    phase = root.GetAttribute('sim2real:phase')
    offset = root.GetAttribute('sim2real:swayOffset')
    ropes = UsdGeom.Mesh(stage.GetPrimAtPath(ROOT + '/RTG220/Ropes'))
    trolley = stage.GetPrimAtPath(ROOT + '/RTG220/Trolley').GetAttribute('xformOp:translate:sim2real')
    times = [time for time in phase.GetTimeSamples() if phase.Get(time) == 'settle']
    assert root.GetAttribute('sim2real:landing:stableS').Get(times[-1]) >= .26
    assert max(offset.Get(time) for time in times) > 0.3
    assert offset.Get(times[-1]) < 0.4 * max(offset.Get(time) for time in times)
    assert len({tuple(trolley.Get(time)) for time in times}) == 1
    assert len(ropes.GetPointsAttr().Get(times[0])) == 96
    assert ropes.GetPointsAttr().Get(times[0]) != ropes.GetPointsAttr().Get(times[-1])
