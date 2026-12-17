"""Measure the mounted vehicle and its matching cargo, not just build constants."""

from pathlib import Path
import sys

import numpy as np
import pytest

pytest.importorskip('pxr')
from pxr import Gf, Usd, UsdGeom


ROOT = Path(__file__).resolve().parents[1]
SCENES = ROOT / 'omniverse/scenes'
sys.path[:0] = [str(ROOT / name) for name in ('omniverse/scripts', 'omniverse/extensions/smartport.agent_panel',
                                              'blender', 'services')]


def _pins(assembly, reference, cache):
    inverse = cache.GetLocalToWorldTransform(reference).GetInverse()
    for pair in assembly.GetChildren():
        if not pair.GetChild('Hardware'):
            continue
        mesh = UsdGeom.Mesh(pair.GetChild('Hardware').GetChild('Head'))
        m = np.array(cache.GetLocalToWorldTransform(mesh.GetPrim()) * inverse)
        vertices = np.asarray(mesh.GetPointsAttr().Get())
        for side in (-1, 1):
            v = vertices[vertices[:, 0]*side > 0]
            points = v @ m[:3, :3] + m[3, :3]
            lo, hi = points.min(axis=0), points.max(axis=0)
            assert hi[:2]-lo[:2] == pytest.approx([.048, .092], abs=1e-5)
            assert .02 < lo[2] < hi[2] < .106
            yield (hi[:2]+lo[:2])/2


def _check(assembly, reference, holes, cache, tolerance=.0001):
    centers = list(_pins(assembly, reference, cache))
    assert len(holes) == len(centers)
    for hole in holes:
        assert min(np.linalg.norm(pin-hole[:2]) for pin in centers) < tolerance


def test_parked_trailer_has_six_fixed_rows_with_flush_unused_heads():
    path = '/World/SoutheastParking/TruckFleet/T001/Body'
    stage = Usd.Stage.OpenMasked(str(SCENES / 'waisi.usda'), Usd.StagePopulationMask([path]))
    stage.SetEditTarget(stage.GetSessionLayer())
    body = stage.GetPrimAtPath(path)
    modes = body.GetVariantSet('deckLocks')
    stations = [-5.9925, -2.9265, -.1395, .1395, 2.9265, 5.9925]
    for mode, active in {'ISO40': [0, 5], 'ISO20Front': [0, 2], 'ISO20Rear': [3, 5],
                         'ISO20': [1, 4], 'ISO20Twin': [0, 2, 3, 5]}.items():
        assert modes.SetVariantSelection(mode)
        deck = body.GetChild('DeckLocks')
        cache = UsdGeom.XformCache()
        pins = list(_pins(deck, deck, cache))
        assert len(pins) == 2 * len(active)
        for i in active:
            for x in (-1.1295, 1.1295):
                assert min(np.linalg.norm(p - [x, stations[i]]) for p in pins) < .0001
        flat = deck.GetChild('Stowed').GetChildren()
        assert len(flat) == 6 - len(active)
        bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render'])
        for pair in flat:
            assert bounds.ComputeRelativeBound(pair, deck).ComputeAlignedRange().GetMax()[2] <= 1e-6
            mesh = pair.GetChild('Hardware').GetChild('Head')
            pose = cache.ComputeRelativeTransform(mesh, deck)[0]
            for side in (-1, 1):
                points = [pose.Transform(Gf.Vec3d(v)) for v in mesh.GetAttribute('points').Get() if v[0]*side > 0]
                pins.append(np.mean(points, axis=0)[:2])
        for side in (-1, 1):
            assert sorted(y for x, y in pins if x * side > 0) == pytest.approx(stations, abs=.0001)
        # The orange crossbars must also follow the six stations, not the old five.
        beam = body.GetChild('Components').GetChild('Orange')
        pose = cache.ComputeRelativeTransform(beam, body)[0] * cache.ComputeRelativeTransform(deck, body)[0].GetInverse()
        ys = [pose.Transform(Gf.Vec3d(v))[1] for v in beam.GetAttribute('points').Get() if v[0] > 0]
        for y in stations:
            for end in (-.1, .1):
                assert min(abs(v - y - end) for v in ys) < .0001


def test_short_slot_handoff_selects_the_same_lock_rows_as_the_crane():
    from rtg_driver_cargo import bind_truck
    from sts_driver_cargo import STSCargo
    from waigaoqiao_iecs_vehicles import TRUCK
    from pxr import Sdf
    stage = Usd.Stage.OpenMasked(str(SCENES / 'waisi.usda'), Usd.StagePopulationMask([TRUCK]))
    stage.SetEditTarget(stage.GetSessionLayer())
    truck = stage.GetPrimAtPath(TRUCK)
    cache = UsdGeom.XformCache()
    deck = cache.GetLocalToWorldTransform(truck.GetChild('DeckLocks'))
    crane = STSCargo.__new__(STSCargo)
    crane.truck_pads = {TRUCK: crane._site_truck_pads(truck, cache)}
    box = UsdGeom.Xform.Define(stage, TRUCK + '/TestBox')
    box.GetPrim().CreateAttribute('ship:sizeFt', Sdf.ValueTypeNames.Int).Set(20)
    pose = box.AddTransformOp()
    for slot, y in [('Front', -3.066), ('Rear', 3.066), ('', 0.)]:
        pose.Set(Gf.Matrix4d().SetTranslate(Gf.Vec3d(0., y, 0.)) * deck * cache.GetLocalToWorldTransform(truck).GetInverse())
        for x in (-1.1295, 1.1295):
            for dy in (-2.9265, 2.9265):
                point = deck.Transform(Gf.Vec3d(x, y + dy, 0.))
                assert crane._truck_supports(TRUCK, None, point, 20)
        bind_truck(stage, str(box.GetPath()), TRUCK)
        assert truck.GetVariantSet('deckLocks').GetVariantSelection() == 'ISO20' + slot


def test_driver_fleet_and_aiv_all_follow_the_deck_on_a_turn():
    from waigaoqiao_iecs_vehicles import SurveyFleet
    stage = Usd.Stage.Open(str(SCENES / 'waisi.usda'))
    layer = stage.GetSessionLayer()
    stage.SetEditTarget(layer)
    fleet = SurveyFleet(stage, layer, hide_original=False)
    for index, kind in enumerate((None, 'internal_truck', 'aiv')):
        key = f'TestCar{index}'
        profile = dict(scene_id=key, vehicle_type=kind) if kind else None
        vehicle = fleet.spawn(key, fleet.yard_deck, 0., instance_body=bool(kind), registry_profile=profile)
        body = vehicle.GetChild('Body') if kind else vehicle
        assert body.GetVariantSet('deckLocks').GetVariantSelection() == 'ISO40'
        for size, slot in ((40, ''), (20, 'Front'), (20, 'Rear'), (20, '')):
            mode = f'ISO{size}{slot}'
            assert body.GetVariantSet('deckLocks').SetVariantSelection(mode)
            offset = fleet.short_slot_forward(slot.lower()) if slot else 0.
            if slot:
                assert offset == pytest.approx(3.066 if slot == 'Front' else -3.066)
            cargo = UsdGeom.Xform.Define(stage, f'/TestLoad{index}{mode}')
            model = f'/World/PortPopulation/Models/C{size}_weathered_blue'
            holes = stage.GetPrimAtPath(model).GetAttribute('smartPort:lowerOpeningCenters').Get()
            for yaw in (-1.25, 2.08):
                floor = Gf.Vec3d(12., yaw*10, 1.38)
                fleet.move(key, floor, yaw)
                frame = Gf.Matrix4d().SetRotate(Gf.Rotation(Gf.Vec3d.ZAxis(), 90.+np.degrees(yaw)))
                frame.SetTranslateOnly(floor + frame.TransformDir(Gf.Vec3d(0., -offset, 0.)))
                cargo.MakeMatrixXform().Set(frame)
                _check(body.GetChild('DeckLocks'), cargo.GetPrim(), holes, UsdGeom.XformCache())


def test_airs_lock_heads_align_in_the_parked_and_moving_frames():
    from sim2real_airs_scene import AirsLane
    lane = AirsLane()
    s = lane.stage
    for size in (20, 40, 45, 20):
        lane.select('truck', 'C8', size, 'dry')
        for delta in (-4., 0., 3.):
            lane.move(delta)
            pitch = {20: 2.9265, 40: 5.9925, 45: 5.9925*45/40}[size]
            holes = [(x, y) for x in (-1.1295, 1.1295) for y in (-pitch, pitch)]
            _check(s.GetPrimAtPath('/World/Sim2Real/Truck/DeckLocks'),
                   s.GetPrimAtPath('/World/Sim2Real/AirsCargo'), holes, UsdGeom.XformCache())


def test_recorded_drop_brings_all_four_openings_over_the_heads():
    stage = Usd.Stage.Open(str(SCENES / 'sim2real_rtg220.usda'))
    load = stage.GetPrimAtPath('/World/Sim2Real/Load/Model')
    locks = stage.GetPrimAtPath('/World/Sim2Real/Truck/DeckLocks')
    holes = load.GetAttribute('smartPort:lowerOpeningCenters').Get()
    cache = UsdGeom.XformCache()
    phase = stage.GetPrimAtPath('/World/Sim2Real').GetAttribute('sim2real:phase')
    inserted = 0
    for t in phase.GetTimeSamples():
        if phase.Get(t) not in ('dropLower', 'release', 'clear', 'complete'):
            continue
        cache.SetTime(t)
        relative = cache.GetLocalToWorldTransform(locks) * cache.GetLocalToWorldTransform(load).GetInverse()
        if relative.ExtractTranslation()[2] < -.092:
            continue
        inserted += 1
        for pair in locks.GetChildren():
            pose = cache.GetLocalToWorldTransform(pair) * cache.GetLocalToWorldTransform(load).GetInverse()
            for side in (-1, 1):
                pin = pose.Transform(Gf.Vec3d(side * 1.1295, 0, 0))
                # Around the 48 mm crown, the 63.5 mm slot leaves 7.75 mm per side.
                assert min(np.linalg.norm(np.array(pin[:2])-h[:2]) for h in holes) < .00775
    assert inserted > 20
    assert phase.Get(stage.GetEndTimeCode()) == 'complete'
    _check(locks, load, holes, cache, tolerance=.004)
