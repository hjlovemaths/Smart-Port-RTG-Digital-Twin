"""Full-size AIV decks, two charging rows, and measured access to the yard network."""

import math
from pathlib import Path
import sys

import pytest

pytest.importorskip('pxr.Usd')
from pxr import Gf, Usd, UsdGeom

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / path) for path in ('services', 'omniverse/scripts', 'blender',
                                             'omniverse/extensions/smartport.agent_panel')]
from waigaoqiao_iecs_routes import (PARKING_ENTRY, PARKING_EXIT, PARKING_EXIT_INNER, SurveyRoads,
                                    _parking_local, _track)
from waigaoqiao_iecs_traffic import can_place, truck_envelope
from waisi_aiv_parking import in_parking, mark_aiv, mark_bays, parking_homes


def _aiv_hull(pose):
    return (*pose[:2], math.cos(pose[3]), math.sin(pose[3]))


def _aiv_clear(first, second):
    # A 13.7 x 3.06 m AIV has its centre at the deck origin, unlike a tractor.
    x, y, c, s = first
    u, v, a, b = second
    dx, dy = x-u, y-v
    h, w = 6.95, 1.55
    length = h * (1 + abs(a*c+b*s)) + w * abs(c*b-a*s)
    width = w * (1 + abs(a*c+b*s)) + h * abs(c*b-a*s)
    return (abs(dx*c + dy*s) >= length or abs(dx*a + dy*b) >= length or
            abs(dx*s - dy*c) >= width or abs(dx*b - dy*a) >= width)


def test_fifty_decks_can_leave_and_reverse_home_between_occupied_bays():
    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    roads = SurveyRoads(stage, sample_m=2., avoid_fixtures=True)
    homes = [pose for _, pose in parking_homes(roads)]
    assert len(homes) == len(set(homes)) == 50
    assert all(in_parking(p) for p in homes)
    assert sum(_parking_local(p[:2])[1] < -5. for p in homes) == 25
    trucks = [truck_envelope(pose) for _, pose in roads.homes]
    traffic = [truck_envelope(p) for p in homes]
    fleet = [_aiv_hull(p) for p in homes]
    stand = roads.protocol_quay_staging_stops()['QSTAGE-01']
    for i, home in enumerate(homes):
        parked = trucks + traffic[:i] + traffic[i+1:]
        others = fleet[:i] + fleet[i+1:]
        outward, = roads._road_options(home, True)
        inbound, = roads._road_options(home, False)
        assert outward.lane == (PARKING_EXIT_INNER if i < 25 else PARKING_EXIT)
        assert inbound.lane == PARKING_ENTRY
        assert roads._is_paved(outward.points) and roads._is_paved(inbound.points)
        leaving = _track(outward.points, .5, first_heading=home[3])
        entering = _track(inbound.points, .5)
        for x, y, yaw in leaving + entering:
            pose = x, y, home[2], yaw
            assert can_place(pose, parked)
            assert not roads.clearance.first_obstacle(x, y, yaw)
            assert all(_aiv_clear(_aiv_hull(pose), other) for other in others)
        # The return journey also includes reversing from the aisle to the bay.
        back = roads.route(stand, home)
        assert back[-1] == home
        for pose in back:
            if in_parking(pose):
                assert can_place(pose, parked)
                assert all(_aiv_clear(_aiv_hull(pose), other) for other in others)


def _check_face_colors(prim, color):
    from build_waigaoqiao_ground import rgb
    mesh = UsdGeom.Mesh(prim)
    colors = mesh.GetDisplayColorPrimvar()
    assert colors.GetInterpolation() == UsdGeom.Tokens.uniform
    values = colors.Get()
    assert len(values) == len(mesh.GetFaceVertexCountsAttr().Get()) > 0
    assert all(value == rgb(color) for value in values)


def test_scale_mode_marks_all_fifty_instanced_bodies_in_session_only():
    from waigaoqiao_iecs_vehicles import SurveyFleet
    stage = Usd.Stage.Open(str(ROOT/'omniverse/scenes/waisi.usda'))
    source = stage.GetRootLayer().ExportToString()
    layer = stage.GetSessionLayer()
    homes = parking_homes(SurveyRoads(stage))
    mark_bays(stage, layer)
    _check_face_colors(stage.GetPrimAtPath('/World/SoutheastParking/AIV50Bays'), 'FAFAF2')
    fleet = SurveyFleet(stage, layer, hide_original=False)
    fleet.begin_batch()
    for i, (_, pose) in enumerate(homes, 1):
        key, number = f'AIV{i:02}', f'AIV{i:03}'
        fleet.spawn(key, (*pose[:2], pose[2]+fleet.aiv_deck_height), pose[3], instance_body=True,
                    registry_profile=dict(scene_id=number, vehicle_type='aiv'))
        mark_aiv(fleet, key, number)
    fleet.publish_batch()
    bodies = [v['prim'] for v in fleet.vehicles.values()]
    assert len({p.GetChild('Body').GetPrototype() for p in bodies}) == 1
    for i, prim in enumerate(bodies, 1):
        assert prim.GetDisplayName() == prim.GetAttribute('vehicle:number').Get() == f'AIV{i:03}'
        assert prim.GetChild('Body').IsInstance()
        assert prim.GetChild('Body').HasAttribute('xformOp:transform:aivFrame')
        assert UsdGeom.Mesh(prim.GetChild('FleetNumber')).GetPointsAttr().Get()
        _check_face_colors(prim.GetChild('FleetNumber'), 'FAFAF2')
        _check_face_colors(prim.GetChild('FleetPanel'), '12325B')
        inverse = UsdGeom.Xformable(prim.GetChild('Body')).GetLocalTransformation().GetInverse()
        for name in ('FleetNumber', 'FleetPanel'):
            points = UsdGeom.Mesh(prim.GetChild(name)).GetPointsAttr().Get()
            cad = [inverse.Transform(Gf.Vec3d(p)) for p in points]
            assert all(x < -800. or abs(z) > 220. for x, _, z in cad)
            assert any(x < -800. for x, _, _ in cad)
            assert all(any(side * z > 220. for _, _, z in cad) for side in (-1, 1))
    assert stage.GetRootLayer().ExportToString() == source
