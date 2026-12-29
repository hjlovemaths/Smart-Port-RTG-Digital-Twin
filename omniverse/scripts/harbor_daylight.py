"""Harbor daylight, dome-baked cloud volume and estuary viewport settings."""
from pathlib import Path
import hashlib
from functools import lru_cache

SKY_MATERIAL = '/World/Environment/Looks/HarborProceduralSky'
SKY_SOURCE = Path(__file__).resolve().parents[1] / 'materials/HarborSky.mdl'
SKY_LIGHT = '/World/Environment/ProceduralDome'
NIGHT_DETAIL = 'smartPort:detailedNightLighting'
OCEAN = '/World/Environment/DistantOcean'
SEA = '/World/PortAndRTG/CODEx_showcase_inside_circular_sea_surface/CODEx_showcase_inside_circular_sea_surface_mesh_001'


@lru_cache(maxsize=8)
def _cached_sky_asset(source_path, modified_ns):
    # Kit's live MDL reload can invalidate the imported analytic-sky function.
    # Give each source revision an immutable module path, so it is compiled
    # fresh rather than replacing a module referenced by an existing dome.
    source = Path(source_path)
    content = source.read_bytes()
    digest = hashlib.sha256(content).hexdigest()[:16]
    target = source.parents[2] / 'outputs/daylight_realism/mdl_cache' / f'HarborSky_{digest}.mdl'
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        target.write_bytes(content)
    return target.as_posix()


def lamp_scale(daylight, clear=True):
    """Ease through dusk; weather presets retain their authored lamp power."""
    fraction = max(0., min(1., 1. - daylight / .65))
    return .7 * fraction * fraction * (3. - 2. * fraction) if clear else 1.


def _fade_lamps(stage, profile, clear):
    from pxr import Usd, Sdf
    import smart_port_environment as w
    scale = lamp_scale(profile['daylight'], clear)
    if clear and 'lamp_fraction' in profile:
        scale = .7 * profile['lamp_fraction']
    for path in (w.NIGHT_STREET_LIGHTS_PATH, *w.RTG_LED_NIGHT_ROOT_PATHS, *w.sts_night_light_paths(stage)):
        root = stage.GetPrimAtPath(path)
        if not root:
            continue
        for prim in Usd.PrimRange(root):
            if not prim.GetTypeName().endswith('Light'):
                continue
            # Clear-weather calibration must win over cached weather-session
            # exposure restored when switching out of rain.
            clear_exposure = prim.GetAttribute('smartPort:clearNightExposure')
            if clear and clear_exposure and clear_exposure.Get() is not None:
                prim.GetAttribute('inputs:exposure').Set(clear_exposure.Get())
            intensity = prim.GetAttribute('inputs:intensity')
            if not intensity or intensity.Get() is None:
                continue
            base = prim.GetAttribute('smartPort:unscaledLampIntensity')
            if not base:
                base = prim.CreateAttribute('smartPort:unscaledLampIntensity', Sdf.ValueTypeNames.Float)
                base.Set(intensity.Get())
            target = base.Get() * scale
            if abs(intensity.Get() - target) > 1e-7 * abs(target):
                intensity.Set(target)


def configure(stage, profile, enabled):
    from pxr import UsdShade
    import smart_port_environment as w
    dome = stage.GetPrimAtPath(w.DAY_SKY_PATH)
    _fade_lamps(stage, profile, enabled)
    if not enabled:
        binding = UsdShade.MaterialBindingAPI.Apply(dome)
        binding.GetDirectBindingRel().SetTargets([])
        other = stage.GetPrimAtPath(SKY_LIGHT)
        if other:
            w._set_attribute(other, 'visibility', 'invisible', 'Token')
        return
    other = stage.GetPrimAtPath(SKY_LIGHT)
    if other:
        w._set_attribute(other, 'visibility', 'invisible', 'Token')
    bind_sky(stage, dome, profile, SKY_MATERIAL)
    _configure_water_and_viewports(stage)


def bind_sky(stage, dome, profile, material_path, intensity=400.):
    """Use the same sky on each layout, keeping materials under its own root."""
    from pxr import Sdf, UsdShade
    import smart_port_environment as w
    binding = UsdShade.MaterialBindingAPI.Apply(dome)
    w._set_attribute(dome, 'visibility', 'inherited', 'Token')
    w._set_attribute(dome, 'xformOpOrder', ['xformOp:rotateXYZ'], 'TokenArray')
    source = SKY_SOURCE
    asset_path = _cached_sky_asset(str(source), source.stat().st_mtime_ns)
    if not stage.GetPrimAtPath(material_path):
        material = UsdShade.Material.Define(stage, material_path)
        shader = UsdShade.Shader.Define(stage, material_path+'/Shader')
        shader.CreateImplementationSourceAttr('sourceAsset')
        shader.SetSourceAsset(Sdf.AssetPath(asset_path), 'mdl')
        shader.SetSourceAssetSubIdentifier('HarborSky', 'mdl')
        shader.CreateOutput('out', Sdf.ValueTypeNames.Token)
        material.CreateSurfaceOutput('mdl').ConnectToSource(shader.ConnectableAPI(), 'out')
    shader = UsdShade.Shader(stage.GetPrimAtPath(material_path+'/Shader'))
    if shader.GetSourceAsset('mdl').path != asset_path:
        shader.SetSourceAsset(Sdf.AssetPath(asset_path), 'mdl')
    density = shader.CreateInput('cloud_map', Sdf.ValueTypeNames.Asset)
    density.GetAttr().SetColorSpace('raw')
    density.Set(Sdf.AssetPath((source.parent / 'textures/harbor_cloud_density.png').as_posix()))
    # On the minute tick publish the new sky in one change notice. Keep
    # all stage queries and initial schema creation outside the Sdf block.
    target = stage.GetEditTarget()
    updates = []
    for name, val in (('elevation', profile['elevation']), ('azimuth', profile['rotation'][2]),
                      ('twilight', profile['twilight']), ('daylight', profile['sky_daylight']),
                      ('rain_strength', profile.get('rain_strength', 0.)),
                      ('snow_strength', profile.get('snow_strength', 0.)),
                      ('cloud_cover', profile.get('cloud_cover', -1.)),
                      ('cloud_phase', (profile['hour'] % 24.) / 24. * 6.283185307179586)):
        spec = target.GetAttributeSpecForScenePath(shader.GetPath().AppendProperty('inputs:' + name))
        if spec:
            updates.append((spec, val))
        else:
            shader.CreateInput(name, Sdf.ValueTypeNames.Float).Set(val)
    with Sdf.ChangeBlock():
        for spec, val in updates:
            spec.default = val
    if binding.GetDirectBindingRel().GetTargets() != [Sdf.Path(material_path)]:
        binding.Bind(UsdShade.Material(stage.GetPrimAtPath(material_path)))
    w._set_attribute(dome, 'light:materialSyncMode', 'noMaterialResponse', 'Token')
    # MDL supplies the baked dome radiance. A simultaneously authored texture
    # can override that bake. The shader already converts Z-up into Y-up.
    w._set_attribute(dome, 'inputs:texture:file', '', 'Asset')
    w._set_attribute(dome, 'xformOp:rotateXYZ', (0., 0., 0.), 'Float3')
    w._set_attribute(dome, 'inputs:color', (1.,1.,1.), 'Color3f')
    # The MDL already attenuates radiance through dusk/night. Multiplying by
    # the texture-fallback curve a second time crushed the sky to black.
    w._set_attribute(dome, 'inputs:intensity', intensity, 'Float')


def configure_sky_product(prim, *, estuary=False):
    import smart_port_environment as w
    w._set_attribute_if_changed(prim, 'omni:rtx:lights:visibilityOverride', 'perLight', 'Token')
    w._set_attribute_if_changed(prim, 'omni:rtx:background:source:type', 'domeLight', 'Token')
    w._set_attribute_if_changed(prim, 'omni:rtx:lights:dome:bakingResolution', 1024, 'Int')
    w._set_attribute_if_changed(prim, 'omni:rtx:domeLight:baking:spp', 1, 'Int')
    w._set_attribute_if_changed(prim, 'omni:rtx:fog:enabled', estuary, 'Bool')
    if estuary:
        from waisi_performance import FAST_MONITOR
        fast = w._get_attribute_value(prim, FAST_MONITOR, False)
        # RTPT's third bounce enables diffuse interreflection. Give the
        # shaded hull/gantry one more bounce and resolve semi-gloss paint
        # before switching to the coarse reflection cache. Keep the app's
        # global settings and other scene products untouched.
        w._set_attribute_if_changed(prim, 'omni:rtx:rtpt:maxBounces', 2 if fast else 4, 'Int')
        w._set_attribute_if_changed(prim, 'omni:rtx:rtpt:maxRoughness', .25 if fast else .5, 'Float')
        _estuary_haze(prim, fast)


def _estuary_haze(product, fast=False):
    """Keep near cranes clear. Match distant air to the shared dome, even in driver views."""
    from pxr import Gf
    import smart_port_environment as w
    from waisi_rain import current_amount
    from shanghai_weather import current
    stage = product.GetStage()
    shader = stage.GetPrimAtPath(w.WAISI_DAYLIGHT_PATH + '/Looks/HarborProceduralSky/Shader')
    day = w._get_attribute_value(shader, 'inputs:daylight', 1.)
    twilight = w._get_attribute_value(shader, 'inputs:twilight', 0.)
    angle = w._get_attribute_value(shader, 'inputs:elevation', 65.)
    # The RTPT many-light cache resolves distant pools more clearly, but
    # costs several times more on the test GPU when all 403 lamps are lit.
    root = stage.GetPrimAtPath(w.WAISI_DAYLIGHT_PATH)
    detail = w._get_attribute_value(root, NIGHT_DETAIL, False)
    amount = current_amount(stage)
    snow = w.current_snow_amount(stage)
    # Daytime mist can turn on the entire fleet of lamps even in dry weather.
    observation = current(stage)
    mist_lights = observation and observation.visibility_m < 4000.
    cached = detail or (not fast and angle >= 3. and not amount and not snow and not mist_lights)
    w._set_attribute_if_changed(product, 'omni:rtx:rtpt:lightcache:cached:enabled', cached, 'Bool')
    if amount:
        # Driver views can be created mid-shower. Derive the full distance
        # band from the shared session each time a product synchronizes.
        _, _, color, end, density, _ = w.RAIN_ATMOSPHERE_PROFILES[amount]
        start = 4. if amount == 'torrential' else 12.
        tint = Gf.Vec3f(*color)
        dusk = Gf.Vec3f(.015, .021, .033) + Gf.Vec3f(.15, .087, .076) * twilight
    elif snow:
        start, end, density = {
            "light": (14., 760., .38), "medium": (8., 325., .70),
            "heavy": (5., 140., 1.15), "torrential": (2., 80., 2.10),
        }[snow]
        tint = Gf.Vec3f(.69, .75, .81)
        dusk = Gf.Vec3f(.027, .036, .054) + Gf.Vec3f(.14, .12, .14) * twilight
    else:
        start, end, density = 410., 3450., .05
        # Warm the horizon near sunset without tinting a solid overcast
        # orange. Read the same coverage as the dome in late driver views.
        cover = max(0., w._get_attribute_value(shader, 'inputs:cloud_cover', -1.))
        low = max(0., min(1., 1. - angle / 16.)) * (1. - .85 * cover)
        tint = Gf.Vec3f(.31, .49, .72) * (1. - low) + Gf.Vec3f(.83, .46, .25) * low
        dusk = Gf.Vec3f(.012, .021, .043) + Gf.Vec3f(.27, .14, .12) * twilight
    if observation:
        # Actual optical range can differ greatly from a demonstration grade.
        end = max(50., min(16000., observation.visibility_m))
        mist = max(0., 1. - end / 4000.)
        start = min(start, .04 * end)
        # RTX integrates density over the whole distance band, including
        # background rays. A long clear-air METAR range must not make the
        # sky *more* opaque. Keep short visibility and precipitation dense.
        base = min(.25, 300. / end) if amount or snow else min(.13, 185. / end)
        density = base + .84 * mist
        tint = tint * (1. - mist) + Gf.Vec3f(.64, .68, .71) * mist
    for key, value, kind in (
        ('color', dusk * (1. - day) + tint * day, 'Color3f'),
        ('colorIntensity', 1., 'Float'),
        ('distanceDensity', density, 'Float'),
        ('start:distance', start, 'Float'), ('endDist', end, 'Float'),
        ('height:density', 0., 'Float'), ('zUp:enabled', True, 'Bool'),
    ):
        w._set_attribute_if_changed(product, 'omni:rtx:fog:' + key, value, kind)


def _configure_water_and_viewports(stage):
    from pxr import Gf, Sdf, UsdGeom, UsdShade, Vt
    import smart_port_environment as w
    normal = stage.GetPrimAtPath('/World/Environment/Looks/HarborWater/NormalTexture')
    if normal:
        w._set_attribute(normal, 'inputs:scale', (.35,.35,2.,1.), 'Float4')
        w._set_attribute(normal, 'inputs:bias', (-.175,-.175,-1.,0.), 'Float4')
    if not stage.GetPrimAtPath(OCEAN):
        # Extend below the existing detailed harbor mesh, avoiding its finite
        # circular edge. This is a single quad with calm distant-water shading.
        sea = stage.GetPrimAtPath(SEA)
        z = -5.15
        if sea:
            box = UsdGeom.BBoxCache(0, ['default','render']).ComputeWorldBound(sea).ComputeAlignedRange()
            z = float(box.GetMin()[2]) - .25
        mesh = UsdGeom.Mesh.Define(stage, OCEAN)
        r = 40000.
        mesh.CreatePointsAttr(Vt.Vec3fArray([(-r,-r,z),(r,-r,z),(r,r,z),(-r,r,z)]))
        mesh.CreateFaceVertexCountsAttr([4])
        mesh.CreateFaceVertexIndicesAttr([0,1,2,3])
        mesh.CreateSubdivisionSchemeAttr('none')
        mesh.CreateDoubleSidedAttr(True)
        st = UsdGeom.PrimvarsAPI(mesh).CreatePrimvar('st', Sdf.ValueTypeNames.TexCoord2fArray, 'vertex')
        st.Set(Vt.Vec2fArray([(-40,-40),(40,-40),(40,40),(-40,40)]))
    # Unresolved distant wavelets should not retain the near-water normal
    # amplitude. Grazing-angle Fresnel reflection merges with the sky horizon.
    water_path = '/World/Environment/Looks/DistantWater'
    if not stage.GetPrimAtPath(water_path):
        water = UsdShade.Material.Define(stage, water_path)
        surface = UsdShade.Shader.Define(stage, water_path+'/Surface')
        surface.CreateIdAttr('UsdPreviewSurface')
        surface.CreateInput('diffuseColor', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(.003,.015,.025))
        surface.CreateInput('roughness', Sdf.ValueTypeNames.Float).Set(.035)
        surface.CreateInput('ior', Sdf.ValueTypeNames.Float).Set(1.333)
        surface.CreateInput('metallic', Sdf.ValueTypeNames.Float).Set(0.)
        water.CreateSurfaceOutput().ConnectToSource(surface.ConnectableAPI(), 'surface')
        UsdShade.MaterialBindingAPI.Apply(stage.GetPrimAtPath(OCEAN)).Bind(water)
    for prim in stage.Traverse():
        if prim.GetTypeName() == 'RenderProduct':
            # Discard the session-only mesh-light diagnostic override from
            # earlier previews; retain the scene's authored rendering policy.
            w._clear_attribute(prim, 'omni:rtx:meshlights:enabled')
            configure_sky_product(prim)
