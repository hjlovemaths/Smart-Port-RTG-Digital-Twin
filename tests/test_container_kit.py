"""Check the portable USD models directly, without rebuilding or loading a port scene."""
import json
from pathlib import Path
import re

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("pxr")
from pxr import Usd, UsdGeom


KIT = Path(__file__).resolve().parents[1] / "omniverse/assets/resource/container/SmartPort_Kit"
ASSETS = {
    f"{kind}_{feet}ft.usdc": feet
    for kind in ("dry", "reefer", "dangerous", "tank", "open_top", "flat_rack")
    for feet in (20, 40) if kind != "tank" or feet == 20
}


@pytest.mark.parametrize("filename,feet", ASSETS.items())
def test_standalone_container(filename, feet):
    stage = Usd.Stage.Open(str(KIT / filename))
    root = stage.GetDefaultPrim()
    assert root and str(root.GetPath()) == "/Container"
    assert not stage.GetRootLayer().GetExternalReferences()
    assert UsdGeom.GetStageUpAxis(stage) == UsdGeom.Tokens.z
    assert UsdGeom.GetStageMetersPerUnit(stage) == 1
    assert root.GetAttribute("smartPort:containerSizeFt").Get() == feet
    assert re.fullmatch(r"[A-Z]{4}[0-9]{7}", root.GetAttribute("smartPort:containerNo").Get())

    end = {20: 3.029, 40: 6.096}[feet]
    bounds = []
    corners = {"UpperFittings": set(), "LowerFittings": set()}
    ink = []
    for prim in Usd.PrimRange(root):
        if not prim.IsA(UsdGeom.Mesh):
            continue
        mesh = UsdGeom.Mesh(prim)
        pts = np.asarray(mesh.GetPointsAttr().Get())
        counts = np.asarray(mesh.GetFaceVertexCountsAttr().Get())
        indices = np.asarray(mesh.GetFaceVertexIndicesAttr().Get())
        assert len(pts) and np.isfinite(pts).all(), prim
        assert len(counts) and counts.min() >= 3 and counts.sum() == len(indices), prim
        assert 0 <= indices.min() and indices.max() < len(pts), prim
        bounds.extend([pts.min(axis=0), pts.max(axis=0)])
        group = prim.GetParent().GetName()
        if group in corners:
            face_z = 2.591 if group == "UpperFittings" else 0
            outer = pts[np.isclose(pts[:, 2], face_z, atol=1e-6), :2]
            corners[group].update(map(tuple, np.sign(outer)))
        if group == "ContainerNumber":
            # Combine stroke faces across ink colours before checking their outward normals.
            starts = counts.cumsum() - counts
            a, b, c = pts[indices[starts + np.arange(3)[:, None]]]
            ink.append(np.cross(b - a, c - a))

    assert np.allclose(np.min(bounds, axis=0), (-1.219, -end, 0), atol=.001)
    assert np.allclose(np.max(bounds, axis=0), (1.219, end, 2.591), atol=.001)
    for group, positions in corners.items():
        assert positions == {(-1, -1), (-1, 1), (1, -1), (1, 1)}, group
    normals = np.concatenate(ink)
    for direction in [(0, -1, 0), (1, 0, 0), (-1, 0, 0), (0, 0, 1)]:
        assert np.count_nonzero(normals @ direction > 0) >= 11, direction


def test_collection_references_each_model_once_with_unique_numbers():
    stage = Usd.Stage.Open(str(KIT / "Collection.usda"))
    layers = {Path(layer.realPath).resolve() for layer in stage.GetUsedLayers() if layer.realPath}
    assert {KIT / name for name in ASSETS} <= layers
    numbers = [p.GetAttribute("smartPort:containerNo").Get() for p in stage.Traverse()
               if p.HasAttribute("smartPort:containerNo")]
    assert len(numbers) == len(set(numbers)) == len(ASSETS)


def test_packaged_gallery_matches_offline_catalog():
    items = json.loads((KIT / "catalog.json").read_text(encoding="utf-8"))
    assert {item["file"]: item["size"] for item in items} == ASSETS
    stage = Usd.Stage.Open(str(KIT / "SmartPort_Containers.usdz"))
    assert not stage.GetCompositionErrors()
    assert len(stage.GetDefaultPrim().GetChildren()) == len(ASSETS)
    for item in items:
        model = stage.GetDefaultPrim().GetChild(item["id"])
        assert model.GetAttribute("smartPort:containerNo").Get() == item["number"]
        assert model.GetAttribute("smartPort:category").Get() == item["type"]
        assert model.GetChild("ContainerNumber")
        assert len(model.GetAttribute("smartPort:openingCenters").Get()) == 4
        with (KIT / item["preview"]).open("rb") as image:
            assert image.read(8) == bytes.fromhex("89504e470d0a1a0a")
