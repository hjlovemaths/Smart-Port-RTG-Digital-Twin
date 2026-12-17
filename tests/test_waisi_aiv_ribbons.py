"""IECS lane markings are static in world space, including their paint pattern."""
import math
from pathlib import Path
import struct
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))
from waisi_aiv_ribbons import MATERIALS, build_layer


def faces(mesh):
    points, counts, indices = mesh
    assert len(indices) == sum(counts)
    assert set(indices) == set(range(len(points)))
    i = 0
    for n in counts:
        face = [struct.unpack('fff', struct.pack('fff', *points[j])) for j in indices[i:i+n]]
        assert len(set(face)) == n >= 3
        i += n
        yield face


def area(mesh):
    value = 0.
    for face in faces(mesh):
        x, y, _ = face[0]
        for p, q in zip(face[1:], face[2:]):
            cross = (p[0]-x)*(q[1]-y) - (p[1]-y)*(q[0]-x)
            assert cross > 0.
            value += cross/2
    return value


def test_green_lane_width_lift_and_edges_are_world_coordinates():
    result = build_layer('granted', [[(0., 0., .045), (10., 0., .145)]], lift=.01)
    assert result.keys() == {'granted', 'granted_edge'}
    assert area(result['granted']) == pytest.approx(20.8)
    assert area(result['granted_edge']) == pytest.approx(1.8)
    assert 0 < MATERIALS['granted'][1] < 1
    for x, y, z in result['granted'][0]:
        assert abs(y) == pytest.approx(1.04)
        assert z == pytest.approx(.045 + .01*x + .01 + .006)
    assert max(y for x,y,z in result['granted_edge'][0]) == pytest.approx(1.13)


@pytest.mark.parametrize('kind', ('plan', 'granted', 'pending', 'detour', 'topology'))
def test_all_paths_use_the_same_continuous_band_with_different_tints(kind):
    path = [[(0., 0., 0.), (10., 0., 0.), (12., 2., .04), (12., 31., .06)]]
    meshes = build_layer(kind, path)
    reference = build_layer('granted', path)
    assert meshes.keys() == {kind, kind + '_edge'}
    for suffix in ('', '_edge'):
        key = kind + suffix
        vertices, counts, indices = meshes[key]
        expected, faces, order = reference['granted' + suffix]
        assert counts == faces and indices == order
        assert [p[:2] for p in vertices] == [p[:2] for p in expected]
        assert area(meshes[key]) > 0.
        assert MATERIALS[key][1] == pytest.approx(.30)
    assert MATERIALS['plan'][0][2] > MATERIALS['plan'][0][1]
    assert MATERIALS['granted'][0][1] > MATERIALS['granted'][0][2]


def test_no_extra_opacity_on_return_legs_or_crossings():
    out = [(0., 0., 0.), (12., 0., 0.)]
    repeated = build_layer('granted', [out, out[::-1]])
    assert area(repeated['granted']) == pytest.approx(12.*2.08)
    assert area(repeated['granted_edge']) == pytest.approx(12.*.18)
    cross = [(6., 5., 0.), (6., -5., 0.)]
    partial = [(14., 0., 0.), (8., 0., 0.)]
    union = build_layer('granted', [out, cross, partial])
    assert area(union['granted']) == pytest.approx((14.+10.)*2.08 - 2.08**2)
    # Identical XY at different road elevations remains two distinct paths.
    bridge = [(x,y,4.) for x,y,z in out]
    assert area(build_layer('granted', [out, bridge])['granted']) == pytest.approx(24.*2.08)


def test_mitres_turns_duplicate_samples_and_reversals():
    path = [(0., 0., 0.), (10., 0., 0.), (10., 0., 0.), (10., 10., 0.)]
    strip = build_layer('granted', [path])['granted']
    assert area(strip) == pytest.approx(41.6)
    assert len(strip[0]) == 6  # shared vertices at the bend
    path.extend([(10., 0., 0.), (9.9, .01, 0.), (10., .012, 0.)])
    for mesh in build_layer('granted', [path]).values():
        assert area(mesh) > 0.
        assert max(math.hypot(x,y) for x,y,z in mesh[0]) < 16.


def test_waiting_band_tracks_the_unreserved_length_without_gaps():
    for start in (0., 7., 21.9):
        path = [(start, 0., 0.), (22., 0., .22)]
        mesh = build_layer('pending', [path])['pending']
        assert area(mesh) == pytest.approx(2.08 * (22.-start), abs=1e-5)


def test_predicted_footprints_blend_as_one_area_and_conflicts_have_an_edge():
    first = [(0.,0.,0.), (0.,3.,0.), (14.,3.,0.), (14.,0.,0.), (0.,0.,0.)]
    second = [(x+6.,y,z) for x,y,z in first]
    prediction = build_layer('prediction', [first, second, second])
    assert prediction.keys() == {'prediction'}
    assert area(prediction['prediction']) == pytest.approx(20.*3.)
    red = build_layer('conflict', [first])
    assert area(red['conflict']) == pytest.approx(14.*3.)
    assert area(red['conflict_edge']) > 0.


def test_layers_are_separated_and_bad_input_cannot_leave_stray_geometry():
    layer_z = set()
    for kind in ('plan','topology','detour','granted','pending','prediction','conflict'):
        assert build_layer(kind, [[],[(1.,1.,1.)]*2]) == {}
        for style, mesh in build_layer(kind, [[(0.,0.,0.),(2.,0.,0.),(1.,1.,0.)]]).items():
            assert style in MATERIALS
            assert area(mesh) > 0.
            layer_z.add(mesh[0][0][2])
    assert len(layer_z) == len(MATERIALS)
    assert max(layer_z)-min(layer_z) <= .017
    with pytest.raises(ValueError):
        build_layer('selection', [])
    with pytest.raises(ValueError):
        build_layer('granted', [[(0.,0.,0.),(math.nan,1.,2.)]])
