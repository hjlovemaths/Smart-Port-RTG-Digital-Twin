"""Rebuild the 23.47 m monitor template using the original 1C CAD wheelbase."""
from pathlib import Path

from pxr import Sdf, Usd, UsdGeom
from waigaoqiao_cad_display import bake_cad_model


def build():
    root = Path(__file__).resolve().parents[1]
    site = Usd.Stage.Open(str(root/'scenes/waisi.usda'))
    source = site.GetPrimAtPath('/World/RTG_06')
    tracks = site.GetPrimAtPath('/World/PortMapData/Yard_1C').GetAttribute('iecs:wheelTrackCenters').Get()
    gauge = (tracks[1]-tracks[0]).GetLength()
    if abs(gauge-23.47) > .002:
        raise ValueError('Unexpected 1C wheel gauge')
    with Usd.EditContext(site, site.GetSessionLayer()):
        UsdGeom.Imageable(source).MakeVisible()
    output = root/'assets/rtg/Waisi_1C_Operating.usdc'
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1.)
    bake_cad_model(site, stage, Sdf.Path('/RTG1C'), gauge, output, source, tracks, operating=True)
    if not stage.GetRootLayer().Export(str(output)):
        raise OSError(output)


if __name__ == '__main__':
    build()
