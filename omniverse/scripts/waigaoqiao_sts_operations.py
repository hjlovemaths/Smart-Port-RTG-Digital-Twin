"""Compose the surveyed articulated quay fleet and the STS_01 practice boxes."""

from argparse import ArgumentParser
from os.path import relpath
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom

from build_sts_cad_fleet import CAD_ROOT, LEGACY_ROOT, REPLACED_IDS
from rtg_cad_telescope import LOCK_PITCH
from waigaoqiao_survey_quay import FILENAME as FLEET_FILE, FLEET_OVERLAYS
from waigaoqiao_survey_spreader import LOCK_WIDTH

PROJECT = Path(__file__).resolve().parents[2]
SURVEY_FLEET = PROJECT / "omniverse/scenes/waigaoqiao_cad_review" / FLEET_FILE
KIT = PROJECT / "outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda"
LAYER_NAME = "Waigaoqiao_STS_Operations.usda"
CRANE_PATH = "/World/STSControls/STS_01"
CARGO_ROOT = "/World/STSOperationCargo/Vessel_01"
VESSEL = "/World/PortPopulation/Berths/Vessel_01"
MODELS = "/World/PortPopulation/Models"
QUAY_PATH = "/World/MainlineQuay"
# ISO box floor centers on the outboard covers of hatch 17–19.
BERTH_LOCALS = ((13.1, 71.05, 9.525), (16.5, 71.05, 9.525),
                (-11.2, 71.05, 9.525), (-14.5, 71.05, 9.525), (-17.8, 71.05, 9.525))
SHIP_TRANSFER_Z = 22.


def fit_iso_spreader(stage, crane):
    """Scale the authored spreader around its pin-plane midpoint to match ISO apertures."""
    hoist = UsdGeom.Xformable(stage.GetPrimAtPath(CRANE_PATH + "/Gantry/Trolley/Hoist"))
    cache = UsdGeom.XformCache()
    points = []
    for end in ("Front", "Rear"):
        for side in ("Front", "Rear"):
            lock = stage.GetPrimAtPath(str(hoist.GetPath()) + f"/STS_SpreaderEnd{end}/CornerLock{side}")
            local, _ = cache.ComputeRelativeTransform(lock, hoist.GetPrim())
            points.append(local.Transform(Gf.Vec3d(0, 0, -.5)))
    midpoint = sum(points, Gf.Vec3d(0)) / 4
    pose = cache.GetLocalToWorldTransform(hoist.GetPrim())
    lock_x = pose.TransformDir(points[0] - points[2]).GetLength()
    lock_y = pose.TransformDir(points[0] - points[1]).GetLength()
    scale = Gf.Vec3d(LOCK_PITCH[40] / lock_x, LOCK_WIDTH / lock_y, 1)
    hoist.AddTransformOp(UsdGeom.XformOp.PrecisionDouble, "siteSpreader").Set(
        Gf.Matrix4d(1).SetTranslate(-midpoint)
        * Gf.Matrix4d(1).SetScale(scale)
        * Gf.Matrix4d(1).SetTranslate(midpoint)
    )
    delta = (LOCK_PITCH[40] - LOCK_PITCH[20]) / (2 * pose.TransformDir(Gf.Vec3d(scale[0], 0, 0)).GetLength())
    crane.CreateAttribute("sts:spreader20EndDelta", Sdf.ValueTypeNames.Double, custom=True).Set(delta)


def build_sts_operations(site_stage, output):
    """Save the fleet overrides and sample cargo as a portable composable layer."""
    output = Path(output).resolve()
    fleet_layer = Sdf.Layer.FindOrOpen(str(SURVEY_FLEET))
    stage = Usd.Stage.CreateInMemory()
    root = stage.GetRootLayer()
    root.subLayerPaths = [*(path.as_posix() for path in FLEET_OVERLAYS), fleet_layer.identifier]
    world = UsdGeom.Xform.Define(stage, "/World")
    stage.SetDefaultPrim(world.GetPrim())
    # Both exports use the same surveyed rail prim path, which composes as one asset.
    for vessel in site_stage.GetPrimAtPath("/World/PortPopulation/Berths").GetChildren():
        for crane_id in vessel.GetAttribute("ship:servingCranes").Get():
            record = site_stage.GetPrimAtPath("/World/PortMapData/Equipment/" + crane_id)
            source_path = f"{CAD_ROOT}/{crane_id}"
            crane = stage.GetPrimAtPath(source_path)
            if not crane or not site_stage.GetPrimAtPath("/World/" + crane_id):
                raise ValueError(f"Missing surveyed or Blender fleet equipment: {crane_id}")
            stage.OverridePrim("/World/" + crane_id).SetActive(False)
            device = stage.OverridePrim(record.GetPath())
            device.CreateAttribute("smartPort:sourcePrim", Sdf.ValueTypeNames.String, custom=True).Set(source_path)
            device.CreateRelationship("smartPort:geometry", custom=True).SetTargets([source_path])
            crane.CreateAttribute("sts:servingVessel", Sdf.ValueTypeNames.String, custom=True).Set(str(vessel.GetPath()))
            if crane_id in REPLACED_IDS:
                legacy = stage.GetPrimAtPath(f"{LEGACY_ROOT}/{crane_id}")
                legacy.GetAttribute("sts:servingVessel").Set(str(vessel.GetPath()))

    crane = stage.GetPrimAtPath(CRANE_PATH)
    fit_iso_spreader(stage, crane)
    vessel = site_stage.GetPrimAtPath(VESSEL)
    cargo = UsdGeom.Xform.Define(stage, CARGO_ROOT)
    cargo.AddTransformOp().Set(UsdGeom.XformCache().GetLocalToWorldTransform(vessel))
    # Both ISO boxes use the reserved lanes of hatch 17–19.
    references = {}
    for (feet, paint), floor in zip(((40, "faded_teal"), (20, "oxide_red")), BERTH_LOCALS[:2]):
        box = UsdGeom.Xform.Define(stage, f"{CARGO_ROOT}/ISO_{feet}ft")
        box.AddTranslateOp().Set(Gf.Vec3d(*floor))
        prim = box.GetPrim()
        prim.CreateAttribute("ship:sizeFt", Sdf.ValueTypeNames.Int, custom=True).Set(feet)
        prim.CreateAttribute("ship:location", Sdf.ValueTypeNames.String, custom=True).Set(f"practice-{feet}ft")
        mesh = UsdGeom.Mesh.Define(stage, prim.GetPath().AppendChild("Mesh"))
        references[mesh.GetPath()] = Sdf.Reference(primPath=Sdf.Path(f"{MODELS}/C{feet}_{paint}"))
    output_layer = Sdf.Layer.CreateAnonymous(LAYER_NAME)
    output_layer.TransferContent(root)
    output_layer.subLayerPaths = [Path(relpath(path, output.parent)).as_posix()
                                  for path in (*FLEET_OVERLAYS, SURVEY_FLEET)]
    for path, reference in references.items():
        output_layer.GetPrimAtPath(path).referenceList.prependedItems = [reference]
    if not output_layer.Export(str(output)):
        raise OSError(f"Could not save {output}")
    return output


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("kit", type=Path, nargs="?", default=KIT)
    args = parser.parse_args()
    build_sts_operations(Usd.Stage.Open(str(args.kit.resolve())), args.kit.with_name(LAYER_NAME))
