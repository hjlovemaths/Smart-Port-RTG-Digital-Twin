"""Bake just the Waisi CAD vessel for the browser's independent bay viewer.

Run with Kit USD and NumPy. No demo inventory or call-specific labels are baked.
"""
from pathlib import Path

import numpy as np
from pxr import Gf, Usd, UsdGeom

from build_sim2real_ship_usd import Asset, _export
from port_mqtt_vessels import MODELS, _remove_template_numbers


ROOT = Path(__file__).resolve().parents[1]


def main():
    stage = Usd.Stage.Open(str(ROOT / 'scenes/waisi.usda'))
    asset = Asset()
    with Usd.EditContext(stage, stage.GetSessionLayer()):
        body = UsdGeom.Xform.Define(stage, '/HdtVessel')
        body.GetPrim().GetReferences().AddInternalReference(MODELS + '/Vessel')
        body.SetXformOpOrder([])
        for child in ('Model', 'BayPlan', 'Deck/BayNumbers','Bridge/LifeboatL','Bridge/LifeboatR'):
            stage.OverridePrim('/HdtVessel/' + child).SetActive(False)
        path = '/HdtVessel/MarineDetails'
        stage.DefinePrim(path).GetReferences().AddInternalReference('/WaisiShipAssets/Fittings')
        _remove_template_numbers(stage, path)

    def emit(name, vertices, color):
        # The scan exporter already flipped USD X. Use +X aft, +Y starboard.
        xyz = vertices[:, :, [1, 0, 2]] - [120., 0., 9.525]
        if name == 'MarineDetails':
            # The fittings mesh batches fixtures on the house and hull by paint.
            moving = vertices[:, :, 2].min(axis=1) > 9.4
            for mask, group in ((moving,'Bridge'), (~moving,'Hull')):
                asset.emit(group, xyz[mask], color[mask] if np.ndim(color)==2 else color)
        else:
            asset.emit(name, xyz, color)

    groups = ('Hull','Bridge','Deck','Hatches','EndDetails','MarineDetails')
    for group in groups:
        prim = body.GetPrim().GetChild(group)
        if prim:
            _export(prim, Gf.Matrix4d(1.), lambda _: group, emit)
    assert all(asset.blocks.get(group) for group in ('Hull','Bridge','Deck'))
    asset.save(dict(length=248, beam=40.6, bridge=42.8), ROOT / 'web/smartport-hdt-hull.bin')


if __name__ == '__main__':
    main()
