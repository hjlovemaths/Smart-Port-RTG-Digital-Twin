"""Session-only street and yard lights for the surveyed, Z-up Waisi port."""
import math

from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdShade


FACILITIES = "/World/WaigaoqiaoReferenceFacilities"
FIXTURES = FACILITIES + "/Lighting"
QUAY = "/World/WaisiQuayDetail/QuayLights"
ROOT = "/World/KitDaylight/NightStreetLights"
SHARED = ROOT + "/Lamp"
YARD = ROOT + "/YardLamp"
# Visual power at the port viewport exposure. Six-head yard poles still
# share one pool, with the height correction applied below.
NIGHT_POWER = 900000.0


def _optical_center(mesh):
    low, high = mesh.GetAttribute("extent").Get()
    return Gf.Vec3d((low + high) * .5)


def _positions(stage):
    cache = UsdGeom.XformCache()
    for kind, lens in (("Road", "Detail_EEE7D2"), ("Yard", "LEDOptics")):
        group = stage.GetPrimAtPath(FIXTURES + "/" + kind)
        if not group:
            continue
        for pole in group.GetChildren():
            mesh = pole.GetChild(lens)
            if mesh:
                # A single broad pool under the six-head ring of each tall mast.
                pos = cache.GetLocalToWorldTransform(mesh).Transform(_optical_center(mesh))
                yield kind + "_" + pole.GetName(), pos, kind == "Yard"

    heads = UsdGeom.PointInstancer.Get(stage, QUAY + "/Heads")
    if heads:
        prototype = heads.GetPrototypesRel().GetTargets()[0]
        center = _optical_center(stage.GetPrimAtPath(prototype.AppendChild("Optics")))
        world = cache.GetLocalToWorldTransform(heads.GetPrim())
        t = Usd.TimeCode.Default()
        for i, matrix in enumerate(heads.ComputeInstanceTransformsAtTime(t, t)):
            yield f"Quay_{i}", world.Transform(matrix.Transform(center)), False


def _install(stage):
    # Compose the emitters offstage, then publish them in one USD change. The
    # yard poles have their own dimmer so they can turn on before the roads.
    rig = Usd.Stage.CreateInMemory()
    group = UsdGeom.Xform.Define(rig, ROOT)
    group.SetResetXformStack(True)
    shared = UsdLux.DiskLight.Define(rig, SHARED)
    shared.GetPrim().SetSpecifier(Sdf.SpecifierClass)
    shared.CreateIntensityAttr(0.)
    shared.CreateNormalizeAttr(True)
    shared.CreateEnableColorTemperatureAttr(True)
    shape = UsdLux.ShapingAPI.Apply(shared.GetPrim())
    shape.CreateShapingConeAngleAttr(78.)
    shape.CreateShapingConeSoftnessAttr(.75)
    UsdLux.ShadowAPI.Apply(shared.GetPrim()).CreateShadowEnableAttr(False)
    yard_lamp = UsdLux.DiskLight.Define(rig, YARD)
    yard_lamp.GetPrim().SetSpecifier(Sdf.SpecifierClass)
    yard_lamp.GetPrim().GetInherits().AddInherit(SHARED)
    yard_lamp.CreateIntensityAttr(0.)
    for name, pos, yard in _positions(stage):
        light = UsdLux.DiskLight.Define(rig, ROOT + "/" + name)
        light.GetPrim().GetInherits().AddInherit(YARD if yard else SHARED)
        light.AddTranslateOp().Set(pos - Gf.Vec3d(0, 0, .06))
        light.CreateRadiusAttr(.85 if yard else .22)
        light.CreateColorTemperatureAttr(4400 if yard else 3700)
        # Grade is near Z=0 throughout Waisi. Compensate the falloff from
        # different mounting heights, keeping the wide overlapping pools softer.
        light.CreateExposureAttr(2 * math.log2(max(4., pos[2]) / (11 if yard else 8)))
    target = stage.GetEditTarget().GetLayer()
    with Sdf.ChangeBlock():
        Sdf.CreatePrimInLayer(target, ROOT)
        Sdf.CopySpec(rig.GetRootLayer(), ROOT, target, ROOT)


def _lens_shaders(stage, power, yard_power):
    yield stage.GetPrimAtPath(FACILITIES + "/Looks/MEEE7D2/PreviewSurface"), power
    yield stage.GetPrimAtPath(QUAY + "/Looks/Optics/PreviewSurface"), power
    library = stage.GetPrimAtPath(FIXTURES + "/ModelLibrary")
    if library:
        for model in library.GetAllChildren():
            if model.GetName().startswith("Yard_"):
                yield stage.GetPrimAtPath(model.GetPath().AppendPath("Looks/LEDOptics/Surface")), yard_power


def set_streetlights(stage, scale, *, yard_on=False):
    """Set normalized lamp power inside the caller's USD session edit context."""
    power = NIGHT_POWER * max(0., min(1., scale))
    yard_power = NIGHT_POWER if yard_on else power
    if not stage.GetPrimAtPath(YARD):
        if not (stage.GetPrimAtPath(FIXTURES) or stage.GetPrimAtPath(QUAY)):
            return
        _install(stage)
    group = UsdGeom.Xform.Get(stage, ROOT)
    intensity = UsdLux.DiskLight.Get(stage, SHARED).GetIntensityAttr()
    yard_intensity = UsdLux.DiskLight.Get(stage, YARD).GetIntensityAttr()
    visibility = "inherited" if yard_power or power else "invisible"
    if (math.isclose(intensity.Get(), power, rel_tol=1e-7)
            and math.isclose(yard_intensity.Get(), yard_power, rel_tol=1e-7)
            and group.GetVisibilityAttr().Get() == visibility):
        return
    group.CreateVisibilityAttr().Set(visibility)
    intensity.Set(power)
    yard_intensity.Set(yard_power)
    for prim, level in _lens_shaders(stage, power, yard_power):
        if prim:
            glow = Gf.Vec3f(75, 67, 55) * (level / NIGHT_POWER)
            UsdShade.Shader(prim).CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(glow)
