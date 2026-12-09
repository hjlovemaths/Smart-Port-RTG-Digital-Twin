"""Place the native CAD crane and one 40-foot container at mapped double bay 1C/46."""
from os.path import relpath
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom

from build_waigaoqiao_survey_operations import OUTPUT, YARDS, attr
from build_waigaoqiao_survey_scale import (
    COMPARISON, CONTAINER_HEIGHT_M, DEFAULT_OUTPUT, MAP_ROOT, MeshBatch, ORIGIN,
    OUTLINE_Z, camera, full_size_container, sample_annotation, stage_setup, strip,
)
from waigaoqiao_iecs import LocalENU, shapefile_features
from waigaoqiao_survey_rtg import author_survey_rtgs, bay_position
from waigaoqiao_survey_quay import FLEET_OVERLAYS


def build(folder=OUTPUT.parent):
    folder = Path(folder).resolve()
    output = folder / "waigaoqiao_cad_1c46.usda"
    model = output.with_name("waigaoqiao_cad_1c46_model.usdc")
    ground = [folder / "waigaoqiao_survey_guides.usdc", *FLEET_OVERLAYS,
              folder / "waigaoqiao_survey_quay.usdc", folder / DEFAULT_OUTPUT.name]
    source = folder / "waigaoqiao_survey_cad06.usdc"
    for dep in (source, *ground):
        if not dep.is_file():
            raise FileNotFoundError(f"Build the 1C/45 survey scene first. Missing {dep}")
    edit = Sdf.Layer.CreateAnonymous()
    stage = Usd.Stage.CreateInMemory()
    stage.GetRootLayer().subLayerPaths = [edit.identifier, *(path.as_posix() for path in ground)]
    yard = stage.GetPrimAtPath(f"{YARDS}/Yard_1C")
    delta = bay_position(yard, "1C", 46) - bay_position(yard, "1C", 45)
    delta[2] = 0
    row = stage.GetPrimAtPath(COMPARISON + "/Row_03")
    transform = UsdGeom.XformCache().GetLocalToWorldTransform(row)
    transform.SetTranslateOnly(transform.ExtractTranslation() + delta)
    container_floor = transform.ExtractTranslation()
    box_top = container_floor + Gf.Vec3d(0, 0, CONTAINER_HEIGHT_M)
    axis = Gf.Vec3d(*attr(yard, "yardAxisEastNorth"), 0)
    across = Gf.Vec3d(-axis[1], axis[0], 0)
    toward_road = 1 if Gf.Dot(attr(yard, "truckLaneCenter") - box_top, across) > 0 else -1
    convert = LocalENU(*ORIGIN)
    properties, parts = next((r,p) for r,p in shapefile_features(MAP_ROOT / "obj_bayposition.shp")
                              if r["area"] == "1C" and int(r["bayno"]) == 46)
    ring = [convert(p) for p in parts[0]]
    with Usd.EditContext(stage, edit):
        UsdGeom.Imageable(stage.GetPrimAtPath(COMPARISON)).MakeInvisible()
        box = UsdGeom.Xform.Define(stage, "/World/SurveyScaleComparison_1C46/Row_03")
        box.MakeMatrixXform().Set(transform)
        full_size_container(stage, box, 40)
        border = MeshBatch()
        border.feature(properties["id"], [strip(a,b,.054) for a,b in zip(ring, ring[1:])], OUTLINE_Z+.006)
        border.write(stage, "/World/SurveyScaleComparison_1C46/DoubleBayBoundary", "D2AE6D", "obj_bayposition.shp")
        label = stage.GetPrimAtPath("/World/WaigaoqiaoGround/BayNumberAnnotations/Yard_1C_Bay_045_Number")
        at = label.GetAttribute("iecs:annotationCenter").Get() + delta
        gap = label.GetAttribute("iecs:mappedGapToLaneMarkingCenterM").Get()
        label_root = UsdGeom.Xform.Define(stage, "/World/SurveyScaleComparison_1C46/Label")
        sample_annotation(stage, label_root.GetPath(), properties, axis[:2], tuple(at[:2]), toward_road, .41, gap)
        author_survey_rtgs(stage, preview_box=box_top, source_asset=source, feet=40, bay_number=46)
        focus = box_top + Gf.Vec3d(0,0,6.2)
        eye = focus + across*toward_road*49 - axis*25 + Gf.Vec3d(0,0,31)
        view = camera(stage, "CAD06_Yard1C46", eye, focus, 28)
        side_focus = box_top + Gf.Vec3d(0,0,1.0)
        camera(stage, "CAD06_Yard1C46_BoxLength", side_focus + across*toward_road*36 + Gf.Vec3d(0,0,27),
               side_focus, 34)
    portable = Sdf.Layer.CreateAnonymous()
    portable.TransferContent(edit)
    if not portable.UpdateCompositionAssetDependency(source.as_posix(), "./" + source.name):
        raise ValueError(f"Could not make the CAD reference relative to {model}")
    if not portable.Export(str(model)):
        raise OSError(f"Cannot write {model}")
    entry = Sdf.Layer.CreateAnonymous(output.name)
    stub = Usd.Stage.Open(entry)
    stage_setup(stub)
    stub.SetDefaultPrim(UsdGeom.Xform.Define(stub, "/World").GetPrim())
    entry.customLayerData = {
        "cameraSettings":{"boundCamera": str(view), "Perspective":{"position":eye, "target":focus}},
        "surveyScale":{"comparison":"1C/46, one 40-foot container and native CAD geometry with telescope ends extended"},
    }
    del stub
    entry.subLayerPaths = [Path(relpath(path, folder)).as_posix() for path in (model, *ground)]
    if not entry.Export(str(output)):
        raise OSError(f"Cannot write {output}")
    return output


if __name__ == "__main__":
    print(build())
