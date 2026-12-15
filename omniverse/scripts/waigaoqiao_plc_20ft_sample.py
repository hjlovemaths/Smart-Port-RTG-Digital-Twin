"""Add the ISO 20-foot cargo sample to the surveyed RTG06 session."""

from math import atan2, degrees
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom

from waigaoqiao_survey_spreader import CONTAINER_LENGTH, add_top_corner_castings


VISUAL_ASSET = Path(__file__).resolve().parents[1] / 'assets/resource/container/Yard_Container_20ft.usda'


def create_sample_20ft(stage, layer, row=4):
    """Return the session-owned 20-foot box, with its origin at the floor centre."""
    from waigaoqiao_iecs_yard import yard_slots
    from waigaoqiao_rtg06_motion import BOX_WIDTH, origin_height, survey_axes

    floor = yard_slots(stage).get(f'1C/046/R{row:02d}')
    if floor is None:
        raise ValueError(f'1C46 第 {row} 排没有可用的 20 尺演示箱位')
    sample_path = f'/World/Box_1C46_Row{row:02d}_20ft'
    if layer.GetPrimAtPath(sample_path):
        return stage.GetPrimAtPath(sample_path)
    if stage.GetPrimAtPath(sample_path):
        raise ValueError(f'1C46 第 {row} 排的 20 尺演示箱位置已被占用')
    source = Usd.Stage.Open(VISUAL_ASSET.as_posix())
    asset = source.GetDefaultPrim() if source else None
    if not asset:
        raise ValueError('找不到外高桥 20 尺演示箱模型')
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render']).ComputeLocalBound(asset)
    bounds = bounds.ComputeAlignedBox()
    dimensions = bounds.GetSize()
    if min(dimensions) <= 0:
        raise ValueError('外高桥 20 尺演示箱尺寸无效')

    top = origin_height(stage)
    _, (along, _, up) = survey_axes(stage)
    pose = Gf.Matrix4d().SetRotate(Gf.Rotation(up, degrees(atan2(-along[0], along[1]))))
    pose.SetTranslateOnly(floor)
    world = UsdGeom.XformCache().GetLocalToWorldTransform(stage.GetPrimAtPath('/World'))
    # The source visual's castings have no physical apertures. Keep the top
    # of the painted body below the separate open fittings' bottom plates.
    size = (BOX_WIDTH, CONTAINER_LENGTH[20], top - .118)
    scale = Gf.Vec3d(*(target / actual for target, actual in zip(size, dimensions)))
    middle = bounds.GetMidpoint()
    offset = Gf.Vec3d(-middle[0] * scale[0], -middle[1] * scale[1], -bounds.GetMin()[2] * scale[2])

    with Usd.EditContext(stage, layer):
        box = UsdGeom.Xform.Define(stage, sample_path)
        box.MakeMatrixXform().Set(pose * world.GetInverse())
        prim = box.GetPrim()
        prim.CreateAttribute('smartPort:containerSizeFt', Sdf.ValueTypeNames.Int, custom=True).Set(20)
        model = UsdGeom.Xform.Define(stage, prim.GetPath().AppendChild('Asset'))
        model.GetPrim().GetReferences().AddReference(VISUAL_ASSET.as_posix(), asset.GetPath())
        model.AddTranslateOp().Set(offset)
        model.AddScaleOp(UsdGeom.XformOp.PrecisionDouble).Set(scale)
        body = UsdGeom.Gprim(model.GetPrim().GetChild('R01_T01_Container'))
        body.CreateDisplayColorAttr([Gf.Vec3f(.337, .082, .045)])
        fittings = UsdGeom.Xform.Define(stage, prim.GetPath().AppendChild('UpperFittings'))
        add_top_corner_castings(stage, fittings.GetPrim(), 20, top)
        if stage.GetPrimAtPath('/World/ContainerMarkings/Ink'):
            from port_container_markings import demo_number, number_box

            model.CreateVisibilityAttr('invisible')
            fittings.CreateVisibilityAttr('invisible')
            shell = stage.DefinePrim(prim.GetPath().AppendChild('Body'), 'Mesh')
            shell.GetReferences().AddInternalReference('/World/PortPopulation/Models/C20_oxide_red')
            number_box(stage, prim.GetPath(), demo_number(861000 + row), 20, 'oxide_red')
    return prim
