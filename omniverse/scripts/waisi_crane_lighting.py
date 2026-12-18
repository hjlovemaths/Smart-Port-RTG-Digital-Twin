"""Session-only work lights for the surveyed Fangchenggang CAD quay fleet."""
import math

from pxr import Gf, Sdf, UsdGeom, UsdLux, UsdShade


FLEET = "/World/ImportedCranes"
ROOT = "/World/KitDaylight/CraneWorkLights"
DIMMER = ROOT + "/Lamp"
CAD_SCALE = 28.65 / 35.  # surveyed rail gauge / nominal CAD rail gauge
DECK_POWER = 5250000.  # tuned for the Waisi viewport's night exposure
PORTAL_RATIO = .14

# Mount points measured on the lower faces of the Waisi CAD, Y up, in mm.
# The trolley anchor moves horizontally with the chassis, independently of
# the hoist. Its local mm are at full scale, unlike the main assembly.
# Keep the classic work lamps' deck/pickup ratio, with a softer,
# lower-power pool under the much lower (11.7 m) portal crossbeam.
MOUNTS = {
    "Frame": (
        ("OuterDeck", (-71000., 50055., -3700.), 1500000., 52.),
        ("InnerDeck", (-43000., 50055., 3750.), 1500000., 52.),
        ("Portal", (0., 14300., 10200.), PORTAL_RATIO * 1500000., 62.),
    ),
    "Trolley": (("Pickup", (2384.09, 9166.37, 900.43), 950000., 40.),),
}


def _lens_material(stage, name):
    material = UsdShade.Material.Define(stage, ROOT + "/Looks/" + name)
    shader = UsdShade.Shader.Define(stage, material.GetPath().AppendChild("Surface"))
    shader.CreateIdAttr("UsdPreviewSurface")
    shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(.18))
    shader.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(0))
    material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")
    return material


def _templates(stage):
    # The hidden /World/STSControls fleet has different poses. Do not unhide
    # it or edit its NightWorkLights. Share a dimmer across the CAD fixtures.
    lamp = UsdLux.DiskLight.Define(stage, DIMMER)
    lamp.GetPrim().SetSpecifier(Sdf.SpecifierClass)
    lamp.CreateIntensityAttr(0.)
    lamp.CreateVisibilityAttr("invisible")
    lamp.CreateRadiusAttr(.5)
    lamp.CreateNormalizeAttr(True)
    lamp.CreateEnableColorTemperatureAttr(True)
    lamp.CreateColorTemperatureAttr(4300.)
    lamp.GetPrim().CreateAttribute("visibleInPrimaryRay", Sdf.ValueTypeNames.Bool).Set(True)
    UsdLux.ShadowAPI.Apply(lamp.GetPrim()).CreateShadowEnableAttr(False)
    UsdLux.ShapingAPI.Apply(lamp.GetPrim()).CreateShapingConeSoftnessAttr(.8)

    white = _lens_material(stage, "LED")
    red = _lens_material(stage, "Red")
    orientation = Gf.Rotation(-Gf.Vec3d.ZAxis(), -Gf.Vec3d.YAxis()).GetQuat()
    for group, mounts in MOUNTS.items():
        template = UsdGeom.Xform.Define(stage, ROOT + "/" + group)
        unit = .001 * CAD_SCALE if group == "Frame" else .001
        if group == "Frame":
            # Approximate diffuse return from the road lit by the portal.
            # Face local +Y (world up), just above the paving. No visible
            # rectangle or extra specular highlight on the painted steel.
            patch = UsdLux.RectLight.Define(stage, template.GetPath().AppendChild("GroundReturn"))
            patch.AddTranslateOp().Set(Gf.Vec3d(0., .22, 10200. * unit))
            patch.AddRotateXOp().Set(90.)
            patch.CreateWidthAttr(18.)
            patch.CreateHeightAttr(16.)
            patch.CreateSpecularAttr(0.)
            patch.CreateColorAttr(Gf.Vec3f(1., .79, .61))
            patch.CreateNormalizeAttr(True)
            patch.CreateIntensityAttr(0.)
            patch.CreateVisibilityAttr("invisible")
            patch.GetPrim().CreateAttribute("visibleInPrimaryRay", Sdf.ValueTypeNames.Bool).Set(False)
            UsdLux.ShadowAPI.Apply(patch.GetPrim()).CreateShadowEnableAttr(False)
            # Existing top crosspiece and boom tip, measured in CAD millimetres.
            for name, xyz in (("Mast", (-22382, 80560, 3455)), ("Tip", (-87800, 49200, 0))):
                beacon = UsdGeom.Sphere.Define(stage, template.GetPath().AppendChild(name))
                beacon.CreateRadiusAttr(.18)
                beacon.AddTranslateOp().Set(Gf.Vec3d(*xyz) * unit)
                UsdShade.MaterialBindingAPI.Apply(beacon.GetPrim()).Bind(red)
        for name, xyz, power, cone in mounts:
            light = UsdLux.DiskLight.Define(stage, template.GetPath().AppendChild(name))
            light.GetPrim().GetInherits().AddInherit(DIMMER)
            light.AddTranslateOp().Set(Gf.Vec3d(*xyz) * unit - Gf.Vec3d(0, .1, 0))
            light.AddOrientOp(UsdGeom.XformOp.PrecisionDouble).Set(orientation)
            light.CreateExposureAttr(math.log2(power / 1500000.))
            UsdLux.ShapingAPI.Apply(light.GetPrim()).CreateShapingConeAngleAttr(cone)
            lens = UsdGeom.Cube.Define(stage, light.GetPath().AppendChild("Lens"))
            lens.CreateSizeAttr(1.)
            lens.AddTranslateOp().Set(Gf.Vec3d(0, 0, .08))
            lens.AddScaleOp().Set(Gf.Vec3f(.86, .58, .16))
            UsdShade.MaterialBindingAPI.Apply(lens.GetPrim()).Bind(white)
        template.GetPrim().SetSpecifier(Sdf.SpecifierClass)


def _attach(stage, anchor, group, cache, previews):
    # The regular and batched IECS fleets both animate these anchors. Only
    # add session children; never change CAD transforms, materials or visibility.
    instance = anchor.IsInstance() or anchor.IsInstanceProxy()
    if instance:
        crane = anchor if group == "Frame" else anchor.GetParent()
        name = crane.GetName() + "_" + group
        previews.add(name)
        path = ROOT + "/" + name
    else:
        path = anchor.GetPath().AppendChild("WaisiWorkLights")
    mount = UsdGeom.Xform.Get(stage, path)
    if mount and not instance:
        return
    if not mount:
        mount = UsdGeom.Xform.Define(stage, path)
        mount.GetPrim().GetInherits().AddInherit(ROOT + "/" + group)
        mount.MakeMatrixXform()
    placement = Gf.Matrix4d(1)
    unit = .001 * CAD_SCALE if group == "Frame" else .001
    if instance:
        # Static preview instances do not allow child edits. Mirror their
        # placement in the lighting rig, including inherited visibility. An
        # instance can lose the surveyed site's per-spreader scale override.
        placement = cache.GetLocalToWorldTransform(anchor)
        unit = placement.TransformDir(Gf.Vec3d.XAxis()).GetLength()
        visibility = UsdGeom.Imageable(anchor).ComputeVisibility()
        if mount.GetVisibilityAttr().Get() != visibility:
            mount.CreateVisibilityAttr().Set(visibility)
    pose = Gf.Matrix4d(1).SetScale(1. / unit) * placement
    transform = mount.GetPrim().GetAttribute("xformOp:transform")
    if transform.Get() != pose:
        transform.Set(pose)


def set_crane_lights(stage, scale):
    """Set Waisi STS work light output in the caller's USD session edit context."""
    fleet = stage.GetPrimAtPath(FLEET)
    if not fleet or not stage.GetPrimAtPath("/World/KitDaylight"):
        return
    cache = UsdGeom.XformCache()
    previews = set()
    for crane in fleet.GetChildren():
        trolley = crane.GetChild("HongKongSpreader")
        if not trolley or not math.isclose(crane.GetAttribute("sts:displayScale").Get() or 0., CAD_SCALE):
            continue
        if not stage.GetPrimAtPath(DIMMER):
            _templates(stage)
        _attach(stage, crane, "Frame", cache, previews)
        _attach(stage, trolley, "Trolley", cache, previews)
    lamp = UsdLux.DiskLight.Get(stage, DIMMER)
    if lamp:
        for child in stage.GetPrimAtPath(ROOT).GetChildren():
            if child.GetName().startswith("STS_") and child.GetName() not in previews:
                if child.GetAttribute("visibility").Get() != "invisible":
                    UsdGeom.Imageable(child).CreateVisibilityAttr().Set("invisible")
        power = DECK_POWER * max(0., min(1., scale))
        if not math.isclose(lamp.GetIntensityAttr().Get(), power, rel_tol=1e-7):
            lamp.GetIntensityAttr().Set(power)
            lamp.GetVisibilityAttr().Set("inherited" if power else "invisible")
            patch = UsdLux.RectLight.Get(stage, ROOT + "/Frame/GroundReturn")
            patch.GetIntensityAttr().Set(.20 * power * PORTAL_RATIO)
            patch.GetVisibilityAttr().Set("inherited" if power else "invisible")
            for name, tint in (("LED", (21., 19., 15.)), ("Red", (40., .28, .05))):
                shader = stage.GetPrimAtPath(ROOT + "/Looks/" + name + "/Surface")
                shader.GetAttribute("inputs:emissiveColor").Set(Gf.Vec3f(*tint) * (power / DECK_POWER))
