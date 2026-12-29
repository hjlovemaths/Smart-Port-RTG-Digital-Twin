"""Low industrial skyline and diffuse fill for the surveyed port."""
from random import Random

from pxr import Gf, Sdf, UsdGeom, UsdLux, UsdShade, Vt

# Use the existing quay-aligned scenery root, already pruned by the driver
# collision index. A single batch spans both ends of the site.
ROOT = "/World/WaisiEnvironment/DistantPort"
FILL = "/World/KitDaylight/NightBounce"
LAND_RETURN = FILL + "Land"
SEA_RETURN = FILL + "Sea"
SKY_RETURN = "/World/KitDaylight/DaytimeReturn"
TYPES = Sdf.ValueTypeNames


def _build_backdrop(stage):
    from waigaoqiao_reference_landside import DetailBatch

    # Continue the logistics park beyond its +/- 2.85 km boundary. All
    # additions are on the existing inland mesh, clear of the channel.
    root = UsdGeom.Xform.Define(stage, ROOT)
    root.GetPrim().SetDocumentation("Illustrative distant buildings only. No collision or dispatch geometry.")
    batch = DetailBatch()
    rng = Random(918)
    for sign in (-1, 1):
        x = 3000
        while x < 11600:
            y = rng.uniform(-50, 95)
            depth = rng.uniform(48, 120)
            width = rng.uniform(58, 172)
            height = rng.uniform(12, 32)
            batch.box("Roof", (sign*x, y), -1, width, depth, height)
            batch.box("Wall", (sign*x, y), height-1, width*.75, depth*.46, 4.)
            if rng.random() < .42:
                for offset in (-18, 0, 18):
                    batch.box("Wall", (sign*x+offset, y-82), -1, 15, 15, height+18)
                stack = rng.uniform(58, 113)
                batch.box("Roof", (sign*x-32, y-83), -1, 6, 6, stack)
                batch.box("Beacon", (sign*x-32, y-83), stack-1, 3, 3, 2)
            for j in range(2, int(width)-8, 14):
                if rng.random() < .56:
                    batch.box("Warm", (sign*x-width/2+j, y+depth/2), height-6, 6., .5, 2.2)
            x += width + rng.uniform(12, 100)
    # Batch by finish. The horizon lights emit from surfaces without adding
    # hundreds of local light sources or shadow casters.
    for name, (points, faces) in batch.geometry.items():
        mesh = UsdGeom.Mesh.Define(stage, ROOT + "/" + name)
        vertices = Vt.Vec3fArray(points)
        mesh.CreatePointsAttr(vertices)
        mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(vertices))
        mesh.CreateFaceVertexCountsAttr([len(face) for face in faces])
        mesh.CreateFaceVertexIndicesAttr([index for face in faces for index in face])
        mesh.CreateSubdivisionSchemeAttr("none")
        UsdGeom.PrimvarsAPI(mesh).CreatePrimvar("doNotCastShadows", TYPES.Bool).Set(True)
        material = UsdShade.Material.Define(stage, ROOT + "/Looks/" + name)
        shader = UsdShade.Shader.Define(stage, material.GetPath().AppendChild("Surface"))
        shader.CreateIdAttr("UsdPreviewSurface")
        tint = (.24, .28, .32) if name == "Wall" else (.13, .17, .21)
        shader.CreateInput("diffuseColor", TYPES.Color3f).Set(Gf.Vec3f(*tint))
        shader.CreateInput("roughness", TYPES.Float).Set(.9)
        material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")
        UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(material)


def _windows(stage, path, color, amount):
    shader = stage.GetPrimAtPath(path)
    if shader and not shader.IsInstanceProxy():
        emission = UsdShade.Shader(shader).CreateInput("emissiveColor", TYPES.Color3f)
        target = Gf.Vec3f(*color) * amount
        if emission.Get() != target:
            emission.Set(target)


def _bounce(stage, path, rotation, color, power, specular=0.):
    fill = UsdLux.DistantLight.Get(stage, path)
    if not fill:
        fill = UsdLux.DistantLight.Define(stage, path)
        fill.CreateAngleAttr(55.)
        fill.CreateColorAttr(Gf.Vec3f(*color))
        fill.CreateSpecularAttr(specular)
        fill.AddRotateXYZOp().Set(Gf.Vec3f(*rotation))
        fill.GetPrim().CreateAttribute("visibleInPrimaryRay", TYPES.Bool).Set(False)
        UsdLux.ShadowAPI.Apply(fill.GetPrim()).CreateShadowEnableAttr(False)
    if fill.GetIntensityAttr().Get() != power:
        fill.GetIntensityAttr().Set(power)
    visible = "inherited" if power > 0 else "invisible"
    if fill.GetVisibilityAttr().Get() != visible:
        fill.CreateVisibilityAttr().Set(visible)


def set_horizon(stage, profile):
    """Run in the caller's session layer. Keep the daytime sun independent."""
    if not stage.GetPrimAtPath("/World/WGQ_Inland_Background"):
        return
    if stage.GetPrimAtPath("/World/WaisiEnvironment") and not stage.GetPrimAtPath(ROOT):
        _build_backdrop(stage)
    # Soft sky bounce brings out the unlit side of hulls. The extra
    # reflected light from the yard fades in with the actual fixtures.
    level = profile["lamp_fraction"]
    day = profile["sky_daylight"]
    dark = 1. - day
    # Compensate for the reduced white horizon radiance on shaded pavement.
    # This diffuse-only pass does not appear in the sky or on the water.
    _bounce(stage, SKY_RETURN, (28., 0., -70.), (1., .94, .86), 155. * day)
    _bounce(stage, FILL, (18., -17., 0.), (.46, .61, .86), (105. + 275. * level) * dark, .04)
    # The monitor resolves only two bounces. Approximate spill from the
    # land and quay lighting across both sets of vertical container faces.
    # The port axes run at -28 to -32 degrees. Cross them diagonally at a
    # shallow elevation so the doors catch light without bleaching roofs.
    _bounce(stage, LAND_RETURN, (78., 0., -75.), (1., .89, .76), 385. * level * dark)
    _bounce(stage, SEA_RETURN, (78., 0., 105.), (.70, .82, 1.), 325. * level * dark)
    _windows(stage, ROOT + "/Looks/Warm/Surface", (2.7, 1.5, .68), level)
    _windows(stage, ROOT + "/Looks/Beacon/Surface", (11., .35, .08), level)
    _windows(stage, "/World/WaisiEnvironment/Looks/M394F5F/PreviewSurface", (.12, .091, .063), level)
    _windows(stage, "/World/WaisiRiver/Looks/Glass/Surface", (1.9, 1.4, .78), level)
    berths = stage.GetPrimAtPath("/World/PortPopulation/Berths")
    if berths:
        for vessel in berths.GetChildren():
            _windows(stage, str(vessel.GetPath()) + "/Looks/BridgeGlass/Surface", (1.6, 1.2, .78), level)
