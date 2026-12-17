"""Place the Waisi raised twistlock pairs in the local frame of the Sim2Real ITT."""

from pathlib import Path

from pxr import Gf, UsdGeom

from rtg_cad_telescope import LOCK_PITCH


TRUCK = '/World/Sim2Real/Truck'
PATH = TRUCK + '/DeckLocks'
ASSET = 'waisi_vehicle_fittings.usdc'
FRONT_SLOT = -1.535
PAD_Z = 1.3785


def _stations(feet, center):
    # Existing 45 ft vision assets are 40 ft meshes stretched along Y.
    half = (LOCK_PITCH[40] * 45/40 if feet == 45 else LOCK_PITCH[feet]) / 2
    return center - half, center + half


def build(stage):
    root = UsdGeom.Xform.Define(stage, PATH)
    root.AddTranslateOp().Set(Gf.Vec3d(0., 0., PAD_Z))
    for index, station in enumerate(_stations(20, FRONT_SLOT)):
        pair = UsdGeom.Xform.Define(stage, PATH + f'/Pair{index}')
        pair.GetPrim().GetReferences().AddReference('./' + ASSET, '/DeckLockAssets/Pair')
        pair.AddTranslateOp().Set(Gf.Vec3d(0., station, 0.))


def configure(stage, feet=20, centers=(FRONT_SLOT,)):
    """Change the seat positions only at setup, then let the truck carry them."""
    root = stage.GetPrimAtPath(PATH)
    if not root:
        return  # Older stages without fitted decks.
    stations = [y for center in centers for y in _stations(feet, center)]
    for i in range(4):
        path = PATH + f'/Pair{i}'
        pair = stage.GetPrimAtPath(path)
        if i >= len(stations):
            if pair:
                stage.RemovePrim(path)
            continue
        if not pair:
            pair = UsdGeom.Xform.Define(stage, path).GetPrim()
            source = Path(__file__).resolve().parents[1] / 'scenes' / ASSET
            pair.GetReferences().AddReference(source.as_posix(), '/DeckLockAssets/Pair')
            UsdGeom.Xformable(pair).AddTranslateOp()
        pair.GetAttribute('xformOp:translate').Set(Gf.Vec3d(0., stations[i], 0.))

    # Carry extended rear stations on sliding rails, not in empty space.
    extension = PATH + '/Extension'
    if stage.GetPrimAtPath(extension):
        stage.RemovePrim(extension)
    rear = max(stations)
    if rear > 7.55:
        for i, side in enumerate((-1, 1)):
            rail = UsdGeom.Cube.Define(stage, extension + f'/Rail{i}')
            rail.CreateSizeAttr(1.)
            rail.AddTranslateOp().Set(Gf.Vec3d(side*.94, (rear+7.2)/2, -.17))
            rail.AddScaleOp().Set(Gf.Vec3f(.18, rear-7.1, .16))
            rail.CreateDisplayColorAttr([Gf.Vec3f(.12, .14, .16)])
