"""Surface-only overrides for the surveyed RTGs and their moving CAD parts."""

from pathlib import Path

from pxr import Gf, Sdf, Usd


FINISHES = Path(__file__).resolve().parents[1] / 'scenes' / 'waisi_crane_finishes.usdc'
MATERIALS = Sdf.Path('/SurveyYardRTGModel/Materials')

# Original albedo swatch (None for a solid shader), target sRGB, roughness,
# metallic, clearcoat. Tinted textures retain their original wear and normals.
_SURFACES = {
    'Kit_paint_1C_1F_21':                   (None,     '45505B', .37, .68, .00),
    'RTG_brushed_silver_metal':              (None,     'C3CFD7', .30, .83, .00),
    'RTG_dark_glass':                        (None,     '183649', .14, .03, .45),
    'RTG_deep_cobalt_blue_steel':            ('2681E5', '2D639F', .31, .05, .32),
    'RTG_equipment_room_off_white':          ('A3A59F', 'E0E9EF', .36, .03, .21),
    'RTG_galvanized_steel':                  (None,     '95A3AD', .46, .66, .00),
    'RTG_gunmetal_motor_housings':           (None,     '526577', .35, .50, .10),
    'RTG_light_gray_upper_panels':           ('758085', 'B5C6CF', .38, .09, .19),
    'RTG_matte_black_tires':                 (None,     '181B1E', .79, .00, .00),
    'RTG_photo_blue_slightly_worn':          ('2485E5', '2D85CB', .30, .04, .31),
    'RTG_safety_yellow_rails':               ('E5C424', 'F6BF24', .34, .04, .25),
    'RTG_satin_black_machine_housings':      ('262624', '2B363E', .42, .17, .09),
    'RTG_wheel_rim_yellow':                  ('FADD50', 'F4BE36', .36, .12, .22),
    'rtg_spreader_safety_yellow':            ('EDC729', 'FCB924', .31, .07, .31),
    'rtg_spreader_telescopic_inner_steel':   (None,     '8599A8', .33, .71, .00),
    'rtg_spreader_twistlock_red':            ('E55942', 'E34330', .33, .07, .26),
}


def _linear(swatch):
    return tuple(v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4
                 for v in (channel / 255. for channel in bytes.fromhex(swatch)))


def _finish_shader(layer_stage, material, roughness, metallic, coat):
    shader = layer_stage.OverridePrim(f'{material}/Principled_BSDF')
    for key, value in (('roughness', roughness), ('metallic', metallic),
                       ('clearcoat', coat), ('clearcoatRoughness', roughness * .71)):
        shader.CreateAttribute('inputs:' + key, Sdf.ValueTypeNames.Float, custom=False).Set(value)
    return shader


def _scale_texture(layer_stage, path, rgb):
    texture = layer_stage.OverridePrim(path)
    texture.CreateAttribute('inputs:scale', Sdf.ValueTypeNames.Float4, custom=False).Set(Gf.Vec4f(*rgb, 1.))


def author_rtg_finishes(layer_stage):
    """Author only shader inputs. The CAD asset supplies bindings and connections."""
    for root in ('/SurveyYardRTGModel', '/SurveyYardCompactRTGModel',
                 '/World/SurveyYardRTGs/RTG_4C/Operating'):
        for name, (source, target, roughness, metallic, coat) in _SURFACES.items():
            material = f'{root}/Materials/{name}'
            shader = _finish_shader(layer_stage, material, roughness, metallic, coat)
            color = _linear(target)
            if source:
                # UsdUVTexture applies its multiplier in linear space after sRGB decode.
                scale = [c / base for c, base in zip(color, _linear(source))]
                _scale_texture(layer_stage, f'{material}/Image_Texture_001', scale)
            else:
                shader.CreateAttribute('inputs:diffuseColor', Sdf.ValueTypeNames.Color3f, custom=False).Set(
                    Gf.Vec3f(*color))


def author_project_rtg_finishes(layer_stage):
    """Match only existing RTG shaders in the original project material library."""
    # Inspect the source below the finishes layer so repeated builds are identical.
    root = Sdf.Path('/World/PortAndRTG/_materials')
    mask = Usd.StagePopulationMask()
    for name in _SURFACES:
        mask.Add(root.AppendChild(name))
    source = Usd.Stage.OpenMasked(FINISHES.with_name('smart_port.usda').as_posix(), mask)
    for name, (_, target, roughness, metallic, coat) in _SURFACES.items():
        material = root.AppendChild(name)
        base = source.GetPrimAtPath(material.AppendChild('Principled_BSDF'))
        if not base or not base.IsDefined():
            continue
        shader = _finish_shader(layer_stage, material, roughness, metallic, coat)
        color = _linear(target)
        albedo = base.GetAttribute('inputs:diffuseColor').GetConnections()
        if not albedo:
            shader.CreateAttribute('inputs:diffuseColor', Sdf.ValueTypeNames.Color3f, custom=False).Set(
                Gf.Vec3f(*color))
        elif albedo[0].GetPrimPath() == material.AppendChild('PortFinishpatina'):
            _scale_texture(layer_stage, albedo[0].GetPrimPath(), color)
        gloss = base.GetAttribute('inputs:roughness').GetConnections()
        if gloss and gloss[0].GetPrimPath() == material.AppendChild('PortFinishroughness'):
            # The raw equipment map centers on .65 (build_port_structure_realism).
            _scale_texture(layer_stage, gloss[0].GetPrimPath(), (roughness / .65,) * 3)


def bind_rtg_finishes(model, operating_asset, *, shared=False):
    """Reuse the same finishes for complete job rigs and detached fleet prototypes."""
    asset = Path(operating_asset).with_name(FINISHES.name)
    if not asset.is_file():
        asset = FINISHES
    materials = model.GetChild('Materials')
    if not materials or not asset.is_file():
        return
    if shared:
        # Keep each split prototype's single reference to its original CAD part.
        # One class in the ephemeral fleet layer supplies stronger surface inputs.
        stage = model.GetStage()
        source = stage.GetPrimAtPath('/WaisiRTGFinishes')
        if not source:
            source = stage.CreateClassPrim('/WaisiRTGFinishes')
            source.GetReferences().AddReference(asset.as_posix(), MATERIALS)
        materials.GetInherits().AddInherit(source.GetPath())
    else:
        materials.GetReferences().AddReference(asset.as_posix(), MATERIALS, position=Usd.ListPositionFrontOfPrependList)
