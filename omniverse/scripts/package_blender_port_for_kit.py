"""Compose a Blender USD export with the site's metre-scale GIS records and Kit daylight."""
from argparse import ArgumentParser
from collections import defaultdict
from os.path import relpath
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, Vt

from build_sts_cad_fleet import CAD_ROOT
from build_waigaoqiao_ground import MAP_ROOT, ORIGIN, PROJECT_ROOT
from build_waigaoqiao_parking import LAYER_NAME as PARKING_LAYER_NAME, build as build_parking
from build_waigaoqiao_quay_lanes import LAYER_NAME as QUAY_LANES_LAYER_NAME, build_quay_lanes
from build_waigaoqiao_reference_facilities import FACILITIES_LAYER
from build_waigaoqiao_yard_rtgs import (
    LAYER_NAME as YARD_RTG_LAYER_NAME, OPERATING_LAYER as YARD_RTG_MOTION_LAYER_NAME,
    build_operating_model, build_yard_rtgs,
)
from waigaoqiao_iecs import LocalENU, shapefile_features
from waigaoqiao_kit_population import build_population
from waigaoqiao_sts_operations import LAYER_NAME, build_sts_operations


REVIEW = PROJECT_ROOT / "omniverse/scenes/waigaoqiao_cad_review"
KIT_ENV = PROJECT_ROOT / "omniverse/scenes/environment.usda"
DEFAULT = PROJECT_ROOT / "outputs/waigaoqiao_blender/Waigaoqiao_Port.usdc"


def write_site_data(output):
    stage = Usd.Stage.CreateInMemory()
    root = UsdGeom.Scope.Define(stage, "/World/PortMapData").GetPrim()
    root.CreateAttribute("iecs:originLonLat", Sdf.ValueTypeNames.Double2).Set(ORIGIN)
    root.SetDocumentation("Survey footprints and operating dimensions in local east, north and up metres.")
    convert = LocalENU(*ORIGIN)
    yards = defaultdict(list)
    for record, rings in shapefile_features(MAP_ROOT / "obj_bayposition.shp"):
        corners = [convert(p) for p in rings[0][:-1]]
        if len(corners) != 4:
            raise ValueError(f"Unexpected footprint for {record['area']}/{record['bayno']}")
        yards[record["area"]].append((int(record["bayno"]), record, corners))
    guides = Usd.Stage.Open(str(REVIEW / "waigaoqiao_survey_guides.usdc"))
    for area, records in sorted(yards.items()):
        yard = UsdGeom.Scope.Define(stage, f"{root.GetPath()}/Yard_{area}").GetPrim()
        records.sort(key=lambda row: row[0])
        yard.CreateAttribute("iecs:area", Sdf.ValueTypeNames.String).Set(area)
        yard.CreateAttribute("iecs:bayNumbers", Sdf.ValueTypeNames.IntArray).Set([n for n, _, _ in records])
        yard.CreateAttribute("iecs:sourceIds", Sdf.ValueTypeNames.StringArray).Set([r["id"] for _,r,_ in records])
        yard.CreateAttribute("iecs:laneIds", Sdf.ValueTypeNames.StringArray).Set([r["lvid"] for _,r,_ in records])
        corners = Vt.Vec2dArray([Gf.Vec2d(*p) for _,_,ring in records for p in ring])
        yard.CreateAttribute("iecs:bayCornersENU", Sdf.ValueTypeNames.Double2Array).Set(corners)
        centers = [sum((Gf.Vec2d(*p) for p in ring),Gf.Vec2d(0))/4 for _,_,ring in records]
        yard.CreateAttribute("iecs:bayCentersENU", Sdf.ValueTypeNames.Double2Array).Set(centers)
        guide = guides.GetPrimAtPath(f"/World/WaigaoqiaoGround/FittedBays/Yard_{area}")
        if guide:
            for field in guide.GetAuthoredAttributes():
                if field.GetName().startswith("iecs:"):
                    yard.CreateAttribute(field.GetName(), field.GetTypeName()).Set(field.Get())
    if not stage.GetRootLayer().Export(str(output)):
        raise OSError(output)
    return sum(map(len, yards.values()))


def link_scene_geometry(stage):
    yards = defaultdict(set)
    devices = {}
    for prim in stage.Traverse():
        source = prim.GetAttribute("userProperties:source_prim").Get()
        if not source:
            continue
        for component in source.split("/"):
            if component.startswith("Yard_"):
                area = component.split("_")[1]
                yards[area].add(prim.GetPath())
                break
        device = prim.GetAttribute("userProperties:device_id").Get()
        if device and prim.GetName() == device and device.startswith(("RTG_", "STS_")):
            if device in devices:
                raise ValueError(f"Ambiguous equipment root for {device}")
            devices[device] = (prim.GetPath(), source)
    for area, paths in yards.items():
        yard = stage.GetPrimAtPath(f"/World/PortMapData/Yard_{area}")
        if yard:
            yard.CreateRelationship("iecs:geometry").SetTargets(sorted(paths))
    source_stage = Usd.Stage.Open(str(REVIEW / "waigaoqiao_cad_1c46.usda"))
    UsdGeom.Scope.Define(stage, "/World/PortMapData/Equipment")
    for device, (path, source) in devices.items():
        if device.startswith("STS_"):
            source = f"{CAD_ROOT}/{device}"
        record = UsdGeom.Scope.Define(stage, f"/World/PortMapData/Equipment/{device}").GetPrim()
        record.CreateAttribute("smartPort:deviceId", Sdf.ValueTypeNames.String).Set(device)
        record.CreateAttribute("smartPort:sourcePrim", Sdf.ValueTypeNames.String).Set(source)
        authored = source_stage.GetPrimAtPath(source)
        if authored:
            for key in ("smartPort:siteAnchor", "smartPort:siteArea", "smartPort:sitePlacement", "sts:trackGaugeMeters"):
                field = authored.GetAttribute(key)
                if field and field.HasAuthoredValueOpinion():
                    record.CreateAttribute(key, field.GetTypeName()).Set(field.Get())
        record.CreateRelationship("smartPort:geometry").SetTargets([path])


def build(export):
    export = Path(export).resolve()
    kit = export.with_name("Waigaoqiao_Kit.usda")
    data = export.with_name("Waigaoqiao_SiteData.usdc")
    sky = export.parent / "textures/waigaoqiao_daylight.exr"
    if not sky.is_file():
        raise FileNotFoundError(sky)
    count = write_site_data(data)
    stage = Usd.Stage.CreateInMemory()
    layer = stage.GetRootLayer()
    layer.subLayerPaths = [export.as_posix(), data.as_posix()]
    world = UsdGeom.Xform.Define(stage, "/World").GetPrim()
    stage.SetDefaultPrim(world)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    link_scene_geometry(stage)
    population = export.with_name("Waigaoqiao_Population.usdc")
    build_population(stage, population)
    parking = export.with_name(PARKING_LAYER_NAME)
    build_parking(parking)
    layer.subLayerPaths = [parking.as_posix(), population.as_posix(), export.as_posix(), data.as_posix()]
    yard_rtgs = export.with_name(YARD_RTG_LAYER_NAME)
    build_yard_rtgs(stage, yard_rtgs)
    build_operating_model(stage, export.with_name(YARD_RTG_MOTION_LAYER_NAME))
    sts = export.with_name(LAYER_NAME)
    build_sts_operations(stage, sts)
    layer.subLayerPaths.insert(0, sts.as_posix())
    quay_lanes = export.with_name(QUAY_LANES_LAYER_NAME)
    build_quay_lanes(stage, quay_lanes)
    equipment = stage.GetPrimAtPath("/World/PortMapData/Equipment")
    for record in equipment.GetChildren():
        if record.GetName().startswith("STS_"):
            record.GetRelationship("smartPort:geometry").SetTargets([
                record.GetAttribute("smartPort:sourcePrim").Get()
            ])
    trucks = DEFAULT.with_name("Waigaoqiao_Trucks.usda")
    environment = Usd.Stage.Open(str(KIT_ENV))
    for prim in list(stage.Traverse()):
        if prim.IsA(UsdLux.DomeLight) or prim.IsA(UsdLux.DistantLight):
            stage.OverridePrim(prim.GetPath()).SetActive(False)
    lights = "/World/KitDaylight"
    UsdGeom.Xform.Define(stage, lights)
    for prim in environment.Traverse():
        if prim.GetName() in ("DaySun", "DayHarborSky"):
            target = Sdf.Path(lights).AppendChild(prim.GetName())
            Sdf.CopySpec(environment.GetRootLayer(), prim.GetPath(), layer, target)
    dome = UsdLux.DomeLight.Get(stage, lights+"/DayHarborSky")
    dome.CreateTextureFileAttr().Set(Sdf.AssetPath("./"+sky.relative_to(export.parent).as_posix()))
    # Balance direct sunlight against the survey HDR sky for opposing yard views.
    dome.CreateIntensityAttr(1150.)
    sun = UsdLux.DistantLight.Get(stage, lights+"/DaySun")
    sun.CreateIntensityAttr(950.)
    sun.CreateSpecularAttr(.65)
    camera = next(p for p in stage.Traverse() if p.IsA(UsdGeom.Camera) and "Port_Overview" in str(p.GetPath()))
    # Kit binds this overview camera for interactive navigation. Its Blender
    # render framing uses a far-away near plane that clips the quay on zoom.
    clipping = UsdGeom.Camera(camera).GetClippingRangeAttr()
    _, far = clipping.Get()
    clipping.Set(Gf.Vec2f(1.0, far))
    # The browser orbit controller needs the look-at point as well as the lens
    # to adopt the Blender camera without jumping to the legacy RTG.
    for name, target in (("Port_Overview", (10, 20, 0)), ("Quay_Waterside", (463, 640, 22)),
                         ("Yard_1C46", (-357.74, 171.99, 8))):
        prim = stage.GetPrimAtPath("/World/" + name)
        if prim:
            prim.CreateAttribute("smartport:navigationCenter", Sdf.ValueTypeNames.Vector3d).Set(Gf.Vec3d(*target))
    camera.CreateAttribute("smartport:navigationPanRadius", Sdf.ValueTypeNames.Double).Set(1600)
    layer.customLayerData = {"cameraSettings":{"boundCamera":str(camera.GetPath())},
                             "smartPort":{"layout":"waigaoqiao_phase4", "dispatchCalibrated":False}}
    # Detach the layer from the in-memory stage before making dependencies relative.
    portable = Sdf.Layer.CreateAnonymous(kit.name)
    portable.TransferContent(layer)
    portable.subLayerPaths = [Path(relpath(FACILITIES_LAYER, export.parent)).as_posix(),
                              "./"+quay_lanes.name, "./"+sts.name, Path(relpath(trucks, export.parent)).as_posix(),
                              "./"+parking.name, "./"+yard_rtgs.name, "./"+population.name,
                              "./"+export.name, "./"+data.name]
    if not portable.Export(str(kit)):
        raise OSError(kit)
    return kit, count


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path, nargs="?", default=DEFAULT)
    print(build(parser.parse_args().export))
