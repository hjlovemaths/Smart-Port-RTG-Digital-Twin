"""Inspect the published stock geometry and the same stencils used on moving loads."""
from pathlib import Path
import sys

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("pxr")
from pxr import Usd, UsdGeom, UsdShade

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "omniverse/scripts"))
import port_container_markings as marks


@pytest.mark.parametrize("file, instancer", [
    ("waisi.usda", "/World/WaisiSouth/VisualCargo"),
    ("sim2real_rtg220.usda", "/World/Sim2Real/Yard/StackedContainers"),
])
def test_rtx_decals_and_painted_prototypes(file, instancer):
    stage = Usd.Stage.Open(str(ROOT / "omniverse/scenes" / file))
    ink = UsdShade.Material.Get(stage, marks.INK)
    assert ink.ComputeSurfaceSource()[0].GetIdAttr().Get() == "UsdPreviewSurface"
    shader = ink.ComputeSurfaceSource("mdl")[0]
    assert shader.GetInput("enable_opacity").Get() and shader.GetInput("enable_opacity_texture").Get()
    assert shader.GetInput("opacity_mode").Get() == 0
    for slot in ("opacity_texture", "diffuse_texture"):
        assert Path(shader.GetInput(slot).Get().resolvedPath) == marks.ATLAS

    paths = list(UsdGeom.PointInstancer.Get(stage, instancer).GetPrototypesRel().GetTargets())
    if file.startswith("sim2real"):
        paths.append(stage.GetPrimAtPath("/World/Sim2Real/Load/Model").GetPath())
    assert paths
    for path in paths:
        model = UsdGeom.Mesh.Get(stage, path)
        xyz = np.asarray(model.GetPointsAttr().Get())
        subset = UsdGeom.Subset.Get(stage, path.AppendChild("PaintedRoof"))
        indices = np.asarray(subset.GetIndicesAttr().Get())
        assert len(indices) == (7 if np.ptp(xyz[:, 1]) < 7 else 13)
        faces = np.repeat(np.arange(len(model.GetFaceVertexCountsAttr().Get())), model.GetFaceVertexCountsAttr().Get())
        vertices = np.asarray(model.GetFaceVertexIndicesAttr().Get())[np.isin(faces, indices)]
        assert xyz[vertices, 2].min() > 2.54
        assert xyz[vertices, 1].min() > xyz[:, 1].min() + .34
        uv = np.asarray(UsdGeom.PrimvarsAPI(model).GetPrimvar("st").Get())[vertices]
        assert np.all((uv >= 0) & (uv <= 1))
        mat = UsdShade.MaterialBindingAPI(subset.GetPrim()).ComputeBoundMaterial()[0]
        paint = mat.ComputeSurfaceSource("mdl")[0]
        for slot in ("diffuse_texture", "normalmap_texture", "reflectionroughness_texture"):
            assert Path(paint.GetInput(slot).Get().resolvedPath).is_file()


@pytest.mark.parametrize("feet, strip_start, strip_end", [(20, -2.8529, -2.6797), (40, -5.9214, -5.5641)])
@pytest.mark.parametrize("height", (2.591, 2.896))
def test_door_end_roof_and_upright_side_letters(feet, strip_start, strip_end, height):
    door, roof, side, vertical = marks.stencils(feet, height_scale=height / marks.HEIGHT)[:-4].reshape(4, 11, 4, 3)
    assert np.all(door[:, :, 0] > 0) and np.all(door[:, :, 2] > 1.9)
    assert door[3, 1, 0] < .58 and door[4, 0, 0] > .64
    assert strip_start < roof[:, :, 1].min() < roof[:, :, 1].max() < strip_end
    assert roof[:, :, 1].mean() == pytest.approx((strip_start + strip_end) / 2)
    assert np.all((roof[:, :, 2] > 2.4873) & (roof[:, :, 2] < 2.492))
    assert np.ptp(door[:, :, 2]) == pytest.approx(.126)
    assert vertical[:, :, 2].max() < 2.28
    assert vertical[0, 0, 2] > vertical[-1, 0, 2]
    for panel, axis in zip((door, roof, side, vertical), ((0,-1,0), (0,0,1), (1,0,0), (-1,0,0))):
        a, b, _, d = panel[0]
        assert np.dot(np.cross(b-a, d-a), axis) > 0


@pytest.mark.parametrize('feet', (20, 40))
@pytest.mark.parametrize('height', (2.591, 2.896))
def test_every_glyph_matches_the_door_in_world_units(feet, height):
    scale = height / marks.HEIGHT
    quads = marks.stencils(feet, height_scale=scale)[:-4].reshape(4, 11, 4, 3) * (1, 1, scale)
    for corner in (1, 3):
        lengths = np.linalg.norm(quads[:, :, corner] - quads[:, :, 0], axis=-1)
        assert np.allclose(lengths, lengths[0])


def test_waisi_slots_and_sim2real_4c_load_share_the_same_number():
    scenes = ROOT / 'omniverse/scenes'
    stage = Usd.Stage.Open(str(scenes / 'waisi.usda'))
    path = marks.stock_path('4C')
    field = stage.GetPrimAtPath(path)
    keys = list(field.GetAttribute('marking:slots').Get())
    stock = UsdGeom.PointInstancer.Get(stage, '/World/PortPopulation/Yards/Yard_4C')
    assert keys == list(stock.GetIdsAttr().Get())
    record = stage.GetPrimAtPath('/World/PortMapData/Yard_4C')
    slots = sum(n % 2 for n in record.GetAttribute('iecs:bayNumbers').Get()) * 6
    corners = UsdGeom.Mesh.Get(stage, path + '_Corners')
    assert len(corners.GetFaceVertexCountsAttr().Get()) == slots * 4 * 2 * 2
    ink = UsdGeom.PrimvarsAPI(field).GetPrimvar('st')
    original = ink.GetIndices()
    idx = keys.index(1532)
    part = slice(idx * marks.STRIDE, (idx + 1) * marks.STRIDE)
    crop = Usd.Stage.Open(str(scenes / 'sim2real_rtg220.usda'))
    load = crop.GetPrimAtPath('/World/Sim2Real/Load/ContainerNumber')
    assert load.GetAttribute('smartPort:label').Get() == marks.demo_number(field.GetAttribute('marking:serialBase').Get() + 1532)
    assert UsdGeom.PrimvarsAPI(load).GetPrimvar('st').GetIndices() == original[part]
    assert np.allclose(load.GetAttribute('points').Get(), marks.stencils(20))
    # Both scenes use the same rebuilt twin doors on the original ISO footprint.
    for target in stock.GetPrototypesRel().GetTargets():
        model = UsdGeom.Mesh.Get(stage, target)
        points = np.asarray(model.GetPointsAttr().Get())
        end = 3.029 if target.name.startswith('C20_') else 6.096
        assert np.allclose(points.max(0), (1.219, end, 2.591))
        assert np.allclose(points.min(0), (-1.219, -end, 0.))
        assert len(model.GetDisplayColorAttr().Get()) == len(model.GetFaceVertexCountsAttr().Get())
        # Inspect each cylindrical rod near both ends, above and below its guides.
        for x in (-.612, -.177, .177, .612):
            rod = points[(np.abs(points[:, 0]-x) < .017) & (points[:, 1] < -end+.05)]
            assert np.any(np.isclose(rod[:, 2], .098))
            assert np.any(np.isclose(rod[:, 2], 2.482))
    model = crop.GetPrimAtPath('/World/Sim2Real/Load/Model')
    target = stock.GetPrototypesRel().GetTargets()[stock.GetProtoIndicesAttr().Get()[idx]]
    assert model.GetAttribute('points').Get() == stage.GetPrimAtPath(target).GetAttribute('points').Get()
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        marks.update_stock(stage, path, {1532: 'TCNU1086961'})
        assert ink.GetIndices()[part] != original[part]
        marks.update_stock(stage, path, {1532: ''})
        masked = ink.GetIndices()
        assert max(masked[part]) == 3
        assert masked[:part.start] == original[:part.start]
        assert masked[part.stop:] == original[part.stop:]
