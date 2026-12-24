"""Offline CAD replay checks. No Kit app, renderer or live port is required."""

import gzip
import json
from pathlib import Path
import struct
import sys

import pytest

np = pytest.importorskip('numpy')
pytest.importorskip('pxr.Usd')
pytest.importorskip('starlette')
from pxr import Gf, Usd, UsdGeom

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))
from sim2real_ship_scan import simulate
from sim2real_ship_scene import load_scene
from sim2real_ship_stage import ROOT, ShipStage


@pytest.fixture(scope='module')
def runs():
    scene = load_scene('STS_08')
    samples = {}
    for name, options in [('open', {'bay': 18}), ('short', {'locked': True}), ('landing', {'mode': 'landing'})]:
        run = simulate(options, scene=scene)
        frames = run['frames']
        back = [f for f in frames if f['phase'] == 'return']
        run['frames'] = [frames[0], frames[40], back[len(back)//2], frames[-1]]
        # The render cache uses float32 arrays. The original JSON uses lists.
        run['frames'][1]['points'] = np.asarray(frames[40]['points'], dtype=np.float32)
        samples[name] = run
    return samples


@pytest.fixture
def replay():
    stage = ShipStage('STS_08')
    try:
        yield stage
    finally:
        stage.close()


def _world(replay, point):
    x, y, z = point
    return replay.deck_to_world.Transform(Gf.Vec3d(-x, y, z))


def _in_deck_frame(replay, prim):
    matrix = UsdGeom.XformCache().GetLocalToWorldTransform(prim) * replay.deck_to_world.GetInverse()
    transform = np.asarray(matrix)
    points = np.asarray(prim.GetAttribute('points').Get())
    return (points @ transform[:3, :3] + transform[3, :3]) * [-1, 1, 1]


def test_browser_asset_uses_real_mount_cargo_and_waterline(runs):
    from build_sim2real_ship_usd import OUTPUT
    data = gzip.decompress(OUTPUT.read_bytes())
    assert data[:8] == b'STSUSD01'
    size, = struct.unpack_from('<I', data, 8)
    info = json.loads(data[12:12+size])
    vertices = np.frombuffer(data, dtype='<f4', offset=12+size).reshape(-1, 4)
    positions = vertices[:, :3]
    assert np.isfinite(positions).all()
    assert sum(n for _, n in info['groups'].values()) == len(vertices)
    scene = runs['open']['scene']
    assert info['vessel'] == scene['vesselPath']
    assert info['origin'] == pytest.approx(scene['origin'], abs=.001)
    assert info['deck'] == scene['deckWorldZ']

    def group(name):
        start, count = info['groups'][name]
        assert count > 0 and count % 3 == 0
        return positions[start:start+count]

    mount = group('sensor')
    assert np.all(mount.min(axis=0) <= scene['origin'])
    assert np.all(mount.max(axis=0) >= scene['origin'])
    assert np.ptp(group('head20'), axis=0) == pytest.approx(scene['spreaderSize'], abs=.01)
    assert np.ptp(group('head40')[:, 1]) > 12
    assert np.ptp(group('load')[:, 1]) == pytest.approx(6.058, abs=.001)
    assert group('water')[:, 2].max() + info['deck'] == pytest.approx(-5.4, abs=.001)
    assert group('ground')[:, 2].max() > group('water')[:, 2].max()
    assert np.ptp(group('ship')[:, 1]) >= scene['length'] * .95
    assert len(group('locked')) and len(group('trolley')) and len(group('gantry'))


@pytest.mark.parametrize('crane', ['STS_08', 'STS_09', 'STS_10', 'STS_11'])
def test_mask_keeps_one_cad_crane_served_vessel_and_daylight(crane):
    replay = ShipStage(crane)
    stage = replay.stage
    try:
        assert stage.GetSessionLayer().anonymous
        assert stage.GetPopulationMask().Includes('/Render/OmniverseKit/HydraTextures')
        assert stage.GetEditTarget().GetLayer() == stage.GetSessionLayer()
        children = {p.GetName() for p in stage.GetPrimAtPath('/World').GetChildren()}
        assert children == {
            'KitDaylight', 'PortPopulation', 'ImportedCranes', 'Sim2Real', 'MainlineQuay',
            'Water', 'Landside', 'WaigaoqiaoProjectRails', 'QuaysideRoads', 'QuayWorkLanePavement',
            'QuayLaneMarkings', 'WaisiQuayDetail', '_materials', 'ContainerMarkings',
        }
        assert [p.GetName() for p in stage.GetPrimAtPath('/World/ContainerMarkings').GetChildren()] == ['Ink']
        bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render'])
        for name, z in [('MainlineQuay', .005), ('Water', -5.4)]:
            surface = stage.GetPrimAtPath('/World/' + name)
            assert surface.IsA(UsdGeom.Mesh)
            assert bounds.ComputeWorldBound(surface).ComputeAlignedRange().GetMax()[2] == pytest.approx(z, abs=.001)
        for prim in Usd.PrimRange(stage.GetPrimAtPath('/World/WaisiQuayDetail')):
            assert not prim.IsA(UsdGeom.Boundable)
        for name in ('MainlineQuay', 'Water', 'Landside', 'WaigaoqiaoProjectRails', 'QuaysideRoads'):
            for prim in Usd.PrimRange(stage.GetPrimAtPath('/World/' + name)):
                for binding in prim.GetRelationship('material:binding').GetTargets():
                    assert stage.GetPrimAtPath(binding)
        assert [p.GetName() for p in stage.GetPrimAtPath('/World/ImportedCranes').GetChildren()] == [crane]
        vessel = replay.controller.root.GetAttribute('sts:servingVessel').Get()
        berths = stage.GetPrimAtPath('/World/PortPopulation/Berths')
        assert [str(p.GetPath()) for p in berths.GetChildren()] == [vessel]
        assert stage.GetPrimAtPath(vessel + '/Model').GetChildren()
        numbers = stage.GetPrimAtPath(vessel + '/ContainerNumbers')
        assert numbers.GetRelationship('material:binding').GetTargets() == ['/World/ContainerMarkings/Ink']
        assert stage.GetPrimAtPath('/World/ContainerMarkings/Ink/Atlas').GetAttribute('inputs:file').Get().resolvedPath
        assert stage.GetPrimAtPath(vessel + '/Hull/ContinuousTopsides').IsA(UsdGeom.Mesh)
        assert any(p.GetAttribute('inputs:intensity').Get() > 0
                   for p in stage.GetPrimAtPath('/World/KitDaylight').GetChildren())
    finally:
        replay.close()
    assert not stage.GetRootLayer().dirty
    assert not stage.GetSessionLayer().subLayerPaths


def test_seeking_keeps_the_sensor_anchors_locks_and_ropes_on_the_cad_rig(replay, runs):
    run = runs['open']
    cables = replay.controller.root.GetChild('HongKongSpreader').GetChild('SuspensionCables')
    for index in (0, 2, 1, 0):
        frame = run['frames'][index]
        replay.apply(run, index)
        assert np.allclose(replay.scanner.origin(), _world(replay, frame['origin']), atol=.001, rtol=0)
        locks = np.asarray(replay.controller.cargo_lock_points())
        assert np.allclose(locks.mean(axis=0), _world(replay, frame['spreader']), atol=.001, rtol=0)
        ends = _in_deck_frame(replay, cables)
        delta_z = frame['spreader'][2] + run['scene']['deckWorldZ'] - run['scene']['home']['hoist']
        for i, hanger in enumerate(run['scene']['hangers']):
            top = np.add(frame['origin'], hanger['top'])
            bottom = np.add(frame['origin'], hanger['bottom']) + [0, 0, delta_z]
            assert np.allclose(ends[2*i:2*i+2], [bottom, top], atol=.001, rtol=0)


def test_scan_always_uses_20_ft_even_on_large_bay_and_after_landing_seek(replay, runs):
    for name in ('landing', 'open'):
        run = runs[name]
        assert run['targetBay'] == 18
        for i in (-1, 2, 0, 1):
            replay.apply(run, i)
            expected = 40 if name == 'landing' and i == -1 else 20
            assert replay.controller.spreader_size_ft == expected
            to_deck = replay.deck_to_world.GetInverse()
            locks = np.asarray([to_deck.Transform(p) for p in replay.controller.cargo_lock_points()])
            assert np.ptp(locks[:, 1]) == pytest.approx(11.985 if expected == 40 else 5.853, abs=.01)


def test_locked_cargo_uses_actual_20_and_40_ft_ship_meshes_and_clears_on_unlock(replay, runs):
    # Test both renderer assets at a fixed pose without requesting that a
    # simulated loaded spreader telescope during an actual scan.
    for feet, length in [(20, 6.058), (40, 12.192)]:
        run = dict(runs['short'], frames=[dict(runs['short']['frames'][-1], feet=feet)])
        replay.apply(run, -1)
        assert replay.controller.spreader_size_ft == feet and replay.controller.guide_angle > 0
        active = replay.stage.GetPrimAtPath(f'{ROOT}/Load{feet}')
        other = replay.stage.GetPrimAtPath(f'{ROOT}/Load{60-feet}')
        assert UsdGeom.Imageable(active).ComputeVisibility() == 'inherited'
        assert UsdGeom.Imageable(other).ComputeVisibility() == 'invisible'
        mesh = next(p for p in Usd.PrimRange(active, Usd.TraverseInstanceProxies()) if p.IsA(UsdGeom.Mesh))
        points = _in_deck_frame(replay, mesh)
        assert np.ptp(points, axis=0) == pytest.approx([2.438, length, 2.591], abs=.001)
        x, y, z = run['frames'][-1]['spreader']
        centre = (points.min(axis=0) + points.max(axis=0)) / 2
        assert centre == pytest.approx([x, y, z - 2.591/2], abs=.001)
    replay.apply(runs['open'], 0)
    assert replay.controller.guide_angle == 0
    for feet in (20, 40):
        assert UsdGeom.Imageable.Get(replay.stage, f'{ROOT}/Load{feet}').ComputeVisibility() == 'invisible'


def test_laser_fan_ends_on_real_returns_and_clears_when_no_hits(replay, runs):
    run = runs['open']
    for i in (0, 1, 2, -1, 1, 0, 2, -1):
        replay.apply(run, i)
        frame = run['frames'][i]
        rays = replay.stage.GetPrimAtPath(ROOT + '/Sweep')
        returns = replay.stage.GetPrimAtPath(ROOT + '/Returns')
        if not frame['scanning']:
            assert not rays and not returns
            continue
        points = _in_deck_frame(replay, returns)
        lines = _in_deck_frame(replay, rays)
        assert all(UsdGeom.Imageable(g).ComputeVisibility() == 'inherited' for g in (rays, returns))
        assert 0 < len(points) <= 600 and 0 < len(lines) <= 54
        assert np.allclose(lines[::2], frame['origin'], atol=.001, rtol=0)
        delta = lines[1::2] - lines[::2]
        angles = np.degrees(np.arctan2(delta[:, :2], -delta[:, 2:]))
        assert np.abs(angles[:, 0]).max() <= 60.01
        assert set(np.round(angles[:, 1], 1)) == {-10, 0, 10}
        hits = set(map(tuple, np.asarray(frame['points'], dtype=np.float32)))
        assert set(map(tuple, points.astype(np.float32))) <= hits
        assert set(map(tuple, lines[1::2].astype(np.float32))) <= hits


def test_camera_modes_frame_their_targets_at_16_by_9(replay, runs):
    run = runs['open']
    for index in (0, 1, 2):
        replay.apply(run, index)
        frame = run['frames'][index]
        for name in ('overview', 'follow', 'mount'):
            pose, fov = replay.camera(run, index, name)
            assert pose.GetDeterminant() == pytest.approx(1.)
            targets = [_world(replay, frame['origin'])]
            if name in ('overview', 'follow'):
                y = frame['spreader'][1]
                # Both ends of the CAD boom, the mast and the working deck.
                targets += [_world(replay, (x, y + dy, z)) for dy in (-9, 9)
                            for x, z in ((-77.5, 41), (33.14, 36), (-26, 62), (-20, 0), (20, 0))]
                if name == 'overview':
                    assert pose.GetInverse().Transform(_world(replay, (33, y, 38)))[0] > 0
            if name == 'mount':
                targets.append(_world(replay, np.add(frame['origin'], run['scene']['cameraOffset'])))
            else:
                targets.append(_world(replay, frame['spreader']))
            for position in targets:
                x, y, z = pose.GetInverse().Transform(position)
                half_width = -z * np.tan(np.radians(fov / 2))
                assert z < 0 and abs(x) < half_width and abs(y) < half_width * 9/16
