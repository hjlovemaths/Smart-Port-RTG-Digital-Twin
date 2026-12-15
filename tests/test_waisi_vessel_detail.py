from pathlib import Path

import pytest


def test_vessel_fittings_are_shared_and_preserve_all_hatches():
    Usd = pytest.importorskip('pxr.Usd')
    from pxr import UsdGeom, UsdShade

    scene = Path(__file__).resolve().parents[1] / 'omniverse/scenes/waisi.usda'
    stage = Usd.Stage.Open(str(scene))
    vessels = stage.GetPrimAtPath('/World/PortPopulation/Berths').GetChildren()
    assert len(vessels) == 4
    prototypes = set()
    for ship in vessels:
        detail = ship.GetChild('MarineDetails')
        assert detail.IsInstance()
        prototypes.add(detail.GetPrototype())
        assert len(ship.GetChild('Hatches').GetChildren()) == 15
        assert all(not ship.GetChild('Bridge').GetChild('Lifeboat'+side).IsActive() for side in 'LR')
        meshes = detail.GetChild('Geometry').GetChildren()
        assert len(meshes) == 6
        for prim in meshes:
            mesh = UsdGeom.Mesh(prim)
            assert UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()[0]
            assert mesh.ValidateTopology(mesh.GetFaceVertexIndicesAttr().Get(),
                                         mesh.GetFaceVertexCountsAttr().Get(), len(mesh.GetPointsAttr().Get()))[0]
    assert len(prototypes) == 1
