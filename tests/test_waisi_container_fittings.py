"""Check real aperture depth, including hidden shell faces, on the shipped scenes."""

from pathlib import Path

import numpy as np
import pytest

pytest.importorskip('pxr')
from pxr import Usd, UsdGeom


SCENES = Path(__file__).resolve().parents[1] / 'omniverse/scenes'
MODELS = '/World/PortPopulation/Models'


def _triangles(mesh):
    counts = np.asarray(mesh.GetFaceVertexCountsAttr().Get())
    vertices = np.asarray(mesh.GetPointsAttr().Get())[np.asarray(mesh.GetFaceVertexIndicesAttr().Get())]
    starts = np.cumsum(np.r_[0, counts[:-1]])
    return np.concatenate([vertices[starts[counts > i+1, None] + (0, i, i+1)]
                           for i in range(1, max(counts)-1)]).astype(float)


def _depth(triangles, origin, axis, direction=1):
    """First intersection with any rendered triangle along an axis-aligned ray."""
    a, b, c = (triangles - origin).transpose(1, 0, 2)
    i, j = (axis+1) % 3, (axis+2) % 3

    def cross(p, q):
        return p[:, i] * q[:, j] - p[:, j] * q[:, i]

    weights = np.stack([cross(b, c), cross(c, a), cross(a, b)])
    area = weights.sum(axis=0)
    inside = (weights.min(axis=0) >= -1e-10) | (weights.max(axis=0) <= 1e-10)
    hit = inside & (abs(area) > 1e-10)
    along = direction * (triangles[:, :, axis] - origin[axis])
    depths = np.sum(weights[:, hit] * along[hit].T, axis=0) / area[hit]
    return depths[depths >= -1e-6].min(initial=np.inf)


@pytest.mark.parametrize('feet, half_length, pitch', [(20, 3.029, 5.853), (40, 6.096, 11.985)])
def test_castings_are_recessed_and_open_through_the_floor(feet, half_length, pitch):
    stage = Usd.Stage.Open(str(SCENES / 'waisi_container_fittings.usdc'))
    models = stage.GetPrimAtPath(MODELS)
    assert models.IsAbstract()
    variants = [p for p in models.GetAllChildren() if p.GetName().startswith(f'C{feet}_')]
    assert len(variants) == 6
    sample = UsdGeom.Mesh(variants[0])
    expected = [(sx*1.1295, sy*pitch/2, 0.) for sy in (-1, 1) for sx in (-1, 1)]
    for prim in variants:
        assert prim.GetAttribute('points').Get() == sample.GetPointsAttr().Get()
        assert prim.GetAttribute('faceVertexCounts').Get() == sample.GetFaceVertexCountsAttr().Get()
        assert prim.GetAttribute('faceVertexIndices').Get() == sample.GetFaceVertexIndicesAttr().Get()
        assert np.allclose(prim.GetAttribute('smartPort:lowerOpeningCenters').Get(), expected)
        assert np.allclose(prim.GetAttribute('smartPort:lowerOpeningWidthLengthM').Get(), (.0635, .124))

    triangles = _triangles(sample)
    for x, y, _ in expected:
        for dx, dy in ((0, 0), (.029, 0), (-.029, 0), (0, .058), (0, -.058)):
            assert _depth(triangles, (x+dx, y+dy, 0), 2) == pytest.approx(.106, abs=1e-6)
        assert _depth(triangles, (x+.04, y, 0), 2) == pytest.approx(0, abs=1e-6)
        assert _depth(triangles, (x, y, 2.591), 2, -1) == pytest.approx(.106, abs=1e-6)
        sx, sy = np.sign(x), np.sign(y)
        assert _depth(triangles, (sx*1.219, y, .059), 0, -sx) == pytest.approx(.150, abs=1e-6)
        assert _depth(triangles, (x, sy*half_length, .059), 1, -sy) == pytest.approx(.166, abs=1e-6)


@pytest.mark.parametrize('scene, paths', [
    ('waisi.usda', ['/World/Box_1C46_Row03/UpperFittings/Body',
                    '/World/PortPopulation/Yards/Yard_4C/C20_weathered_blue',
                    '/World/PortPopulation/Berths/Vessel_02/Model/Bay18/R08_T86/Geometry/YardNative_dark_navy',
                    '/World/STSOperationCargo/Vessel_01/ISO_20ft/Mesh',
                    '/World/STSOperationCargo/Vessel_01/ISO_40ft/Mesh']),
    ('sim2real_rtg220_yard_base.usda', ['/World/Sim2Real/Load/Model']),
    ('sim2real_rtg220.usda', ['/World/Sim2Real/Load/Model']),
])
def test_load_uses_fitted_geometry_instead_of_an_older_snapshot(scene, paths):
    stage = Usd.Stage.OpenMasked(str(SCENES / scene), Usd.StagePopulationMask(paths))
    for path in paths:
        prim = stage.GetPrimAtPath(path)
        assert len(prim.GetAttribute('smartPort:lowerOpeningCenters').Get()) == 4
        for item in ('points', 'faceVertexCounts', 'faceVertexIndices', 'primvars:st'):
            strongest = prim.GetAttribute(item).GetPropertyStack()[0]
            assert Path(strongest.layer.realPath).name == 'waisi_container_fittings.usdc'
