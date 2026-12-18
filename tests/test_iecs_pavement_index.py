"""Equivalence checks for the IECS road index used while binding 76 devices."""
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / folder) for folder in ('omniverse/scripts', 'blender')]


def _surface(faces, offset=(0., 0., 0.)):
    Gf = pytest.importorskip('pxr.Gf')
    from pxr import Vt

    points = [Gf.Vec3f(*point) for face in faces for point in face]
    return (Vt.Vec3fArray(points), Vt.IntArray(list(range(len(points)))),
            Vt.IntArray([len(face) for face in faces]), Gf.Matrix4d().SetTranslate(Gf.Vec3d(*offset)))


def test_sparse_route_index_preserves_exact_edges_and_highest_deck(monkeypatch):
    np = pytest.importorskip('numpy')
    lower = _surface([
        [(-96, -32, -.035), (96, -32, -.035), (96, 32, -.035), (-96, 32, -.035)],
        [(-96, -32, 7), (96, -32, 7.1), (0, 32, 7)],  # Sloped face
        [(32, 0, 8), (32, 2, 8), (32, 4, 8)],  # No horizontal area
        [],
    ])
    bridge = _surface([
        [(0, 0, 0), (16, 0, 0), (0, 16, 0)],
        [(0, 0, 1), (2, 0, 1), (2, 2, 1), (1, 1, 1), (0, 2, 1)],
    ], offset=(32, 0, .5))
    from waigaoqiao_driving import SurveyPavement

    targets = [(-65, -1), (-31, 0), (32, 0), (65, 0)]
    fast = SurveyPavement(None, targets=targets, surfaces=iter((lower, bridge)))
    assert all(polygon is None for polygon in fast._polygons)
    with monkeypatch.context() as patch:
        patch.setitem(sys.modules, 'numpy', None)
        plain = SurveyPavement(None, targets=targets, surfaces=iter((lower, bridge)))
    assert plain._polygons is None
    assert fast.bounds == plain.bounds
    assert fast.height(33, .5) == 1.5
    assert fast.height(33, 1.5) == .5
    assert fast.height(47, 15) == pytest.approx(-.035)
    assert fast.height(0, 0) is None  # Unrequested tile between two requested tiles
    for x in (-96, -65, -64, -32, -1, 0, 32, 33, 34, 40, 47, 48, 64, 95, 96):
        for y in (-32, -1, 0, .5, 1.5, 2, 8, 16, 32):
            assert fast.height(x, y) == plain.height(x, y), (x, y)
    samples = [(x, y) for x in range(-98, 99) for y in (-32, -1, 0, .5, 1.5, 2, 8, 16, 32)]
    assert fast.heights([], -5.4).shape == (0,)
    np.testing.assert_array_equal(fast.heights(samples, -5.4), plain.heights(samples, -5.4))


def test_unrequested_and_submerged_faces_are_excluded():
    pytest.importorskip('numpy')
    surface = _surface([
        [(1, 1, -.1), (4, 1, -.1), (4, 4, -.1)],
        [(32, 0, 1), (40, 0, 1), (40, 8, 1)],
    ])
    from waigaoqiao_driving import SurveyPavement

    with pytest.raises(ValueError, match='路面'):
        SurveyPavement(None, targets=[(0, 0), (65, 0)], surfaces=[surface])


def test_no_numpy_uses_original_polygon_test(monkeypatch):
    surface = _surface([[(0, 0, 1), (8, 0, 1), (8, 8, 1)]])
    from waigaoqiao_driving import SurveyPavement

    monkeypatch.setitem(sys.modules, 'numpy', None)
    road = SurveyPavement(None, targets=[(1, 1)], surfaces=[surface])
    assert road.height(6, 1) == 1.
    assert road.height(1, 6) is None
