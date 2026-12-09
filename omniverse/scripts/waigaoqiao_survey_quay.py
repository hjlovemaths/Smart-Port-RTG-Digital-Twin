"""Carry the project's 16 placed quay cranes and their rails into the survey scene."""
from pathlib import Path
from shutil import copyfile

from pxr import Sdf, Usd, UsdGeom, UsdUtils

from build_sts_cad_fleet import CAD_ROOT, CRANE_IDS, LEGACY_ROOT, REPLACED_IDS

SCENE_DIR = Path(__file__).resolve().parents[1] / "scenes"
SOURCE = SCENE_DIR / "smart_port_waigaoqiao.usda"
FILENAME = "waigaoqiao_survey_quay.usdc"
FLEET_OVERLAYS = tuple(SCENE_DIR / name for name in
                       ("waigaoqiao_sts_cad_placement.usda", "sts_cad_fleet.usda"))
TEXTURES = ("port_equipment_patina.png", "port_equipment_roughness.png")


def build_quay_layer(output, source=SOURCE):
    output, source = Path(output), Path(source)
    if output.is_dir():
        output = output / FILENAME
    mask = Usd.StagePopulationMask()
    cranes = []
    for identity in CRANE_IDS:
        group = LEGACY_ROOT if identity in REPLACED_IDS else CAD_ROOT
        path = Sdf.Path(f"{group}/{identity}")
        mask.Add(path)
        cranes.append(path)
    mask.Add(Sdf.Path("/World/WaigaoqiaoProjectRails"))
    stage = Usd.Stage.OpenMasked(str(source), mask)
    # The reusable fleet overlays carry the new poses and reference the baked
    # STS_08 geometry. Keep them out of the archived geometry export.
    stage.MuteAndUnmuteLayers([str(layer) for layer in FLEET_OVERLAYS], [])
    stage.ExpandPopulationMask(lambda rel: rel.GetName().startswith("material:binding"), lambda attr: True)
    for path in cranes:
        prim = stage.GetPrimAtPath(path)
        if not prim or UsdGeom.Imageable(prim).ComputeVisibility() != UsdGeom.Tokens.inherited:
            raise ValueError(f"The source scene must contain the placed quay crane {path}")
    data = stage.Flatten(False)
    # The source stage contains descriptive attributes for both crane fleets.
    # Retain only the selected quay crane roots and their own placement data.
    world = data.GetPrimAtPath("/World")
    for prop in list(world.properties):
        if prop.name.startswith("smartPort:"):
            world.RemoveProperty(prop)
    data.customLayerData = {}
    data.documentation = "Quay cranes and modeled rails at the project's existing site positions."
    texture_directory = output.parent / "survey_quay_textures"
    texture_directory.mkdir(parents=True, exist_ok=True)
    texture_paths = {}
    for name in TEXTURES:
        original = source.parent.parent / "materials" / "textures" / name
        bundled = texture_directory / name
        if bundled.resolve() != original.resolve():
            copyfile(original, bundled)
        texture_paths[name] = "./" + bundled.relative_to(output.parent).as_posix()
    UsdUtils.ModifyAssetPaths(data, lambda path: texture_paths.get(Path(path).name, path))
    if not data.Export(str(output)):
        raise OSError(f"Cannot save {output}")
    return output


if __name__ == "__main__":
    build_quay_layer(SCENE_DIR.parents[1] / "outputs" / "waigaoqiao" / FILENAME)
