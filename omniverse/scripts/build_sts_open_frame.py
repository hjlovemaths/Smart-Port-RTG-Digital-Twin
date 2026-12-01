"""Replace the controlled STS upper slabs with open rail girders and a trolley frame."""

from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

ROOT = Path(__file__).resolve().parents[2]
SCENE = ROOT / "omniverse/scenes/smart_port.usda"
OUTPUT = SCENE.with_name("sts_open_frame.usda")
CONTROL_ROOT = "/World/STSControls"
ASSET_PREFIX = "SMART_PORT_quay_sts_crane_0_"
GIRDER_SECTIONS = {
    "Fixed": ("orange_mid_girder_data_Rear", "orange_landside_tail_boom_data"),
    "Boom": ("orange_waterside_boom_data", "orange_mid_girder_data"),
}
RAIL_GIRDER_INBOARD_M = 0.86
HIDDEN_DETAILS = (
    "_white_boom_top_cross_seam_", "_boom_top_smart_port_logo_", "_boom_top_sts01_number_",
    "_top_platform_front_rail_", "_top_platform_front_mid_rail_",
    "_top_platform_back_rail_", "_top_platform_back_mid_rail_",
)


def bounds(prim):
    return UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"]).ComputeWorldBound(prim).ComputeAlignedRange()


def material(stage, name, color, metallic, roughness):
    path = f"/World/STSOpenFrameLooks/{name}"
    surface = UsdShade.Shader.Define(stage, path + "/Surface")
    surface.CreateIdAttr("UsdPreviewSurface")
    surface.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*color))
    surface.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(metallic)
    surface.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(roughness)
    look = UsdShade.Material.Define(stage, path)
    look.CreateSurfaceOutput().ConnectToSource(surface.ConnectableAPI(), "surface")
    return look


class FrameBuilder:
    def __init__(self, stage):
        self.stage = stage
        self.xforms = UsdGeom.XformCache()
        self.materials = {
            "blue": material(stage, "BlueSteel", (.035, .30, .40), .35, .4),
            "steel": material(stage, "MachineSteel", (.065, .085, .10), .65, .43),
        }

    def place(self, shape, parent, center, size, material):
        matrix = Gf.Matrix4d(1).SetScale(Gf.Vec3d(*size))
        matrix.SetTranslateOnly(Gf.Vec3d(*center))
        shape.AddTransformOp().Set(matrix * self.xforms.GetLocalToWorldTransform(parent).GetInverse())
        UsdShade.MaterialBindingAPI.Apply(shape.GetPrim()).Bind(self.materials[material])

    def box(self, parent, name, center, size, material="blue"):
        cube = UsdGeom.Cube.Define(self.stage, parent.GetPath().AppendChild(name))
        cube.CreateSizeAttr(1)
        self.place(cube, parent, center, size, material)

    def wheel(self, trolley, name, center):
        wheel = UsdGeom.Cylinder.Define(self.stage, trolley.GetPath().AppendChild(name))
        wheel.CreateAxisAttr("Y")
        wheel.CreateRadiusAttr(.23)
        wheel.CreateHeightAttr(.24)
        self.place(wheel, trolley, center, (1, 1, 1), "steel")

    def hide(self, prim):
        override = self.stage.OverridePrim(prim.GetPath())
        UsdGeom.Imageable(override).CreateVisibilityAttr(UsdGeom.Tokens.invisible)

    def girders(self, assembly, section_names, rails):
        rail_centers = [rail.GetMidpoint()[1] for rail in rails]
        for section_name in section_names:
            section = assembly.GetChild(ASSET_PREFIX + section_name)
            source_meshes = [child for child in section.GetChildren() if child.IsA(UsdGeom.Mesh)]
            if len(source_meshes) != 1:
                raise ValueError(f"Expected one original full-width mesh under {section.GetPath()}")
            slab = bounds(section)
            lo, hi = slab.GetMin(), slab.GetMax()
            self.hide(source_meshes[0])
            sides = ((lo[1], rail_centers[0] + RAIL_GIRDER_INBOARD_M),
                     (rail_centers[1] - RAIL_GIRDER_INBOARD_M, hi[1]))
            for index, (a, b) in enumerate(sides, 1):
                self.box(section, f"RailGirder{index}",
                         (slab.GetMidpoint()[0], (a + b) / 2, slab.GetMidpoint()[2]),
                         (hi[0] - lo[0], b - a, hi[2] - lo[2]))

        for part in assembly.GetChildren():
            name = part.GetName()
            if any(tag in name for tag in HIDDEN_DETAILS):
                self.hide(part)
            elif "_trolley_rail_" in name:
                rail = bounds(part)
                self.box(part, "RailSeat", (rail.GetMidpoint()[0], rail.GetMidpoint()[1], rail.GetMin()[2] - .055),
                         (rail.GetSize()[0], .53, .11))
            elif "_boom_grated_walkway_" in name:
                # Short cantilevers seat the original outer maintenance walks on the girders.
                walk = bounds(part)
                half_gauge = (rail_centers[1] - rail_centers[0]) / 2
                mid_y = sum(rail_centers) / 2
                side = -1 if walk.GetMidpoint()[1] < mid_y else 1
                inner_y = mid_y + side * (half_gauge + 1.35)
                outer_y = walk.GetMidpoint()[1] + side * .20
                count = max(1, int(walk.GetSize()[0] / 4.5))
                for index in range(count):
                    x = walk.GetMin()[0] + walk.GetSize()[0] * (index + .5) / count
                    self.box(part, f"WalkwayBracket{index}", (x, (inner_y + outer_y) / 2, walk.GetMin()[2] - .15),
                             (.24, abs(outer_y - inner_y), .30))

    def trolley(self, trolley, rails):
        rail_y = [rail.GetMidpoint()[1] for rail in rails]
        z = rails[0].GetMax()[2]
        cab = bounds(trolley.GetChild(ASSET_PREFIX + "blue_trolley_under_boom_data"))
        x, y, _ = cab.GetMidpoint()
        span = rail_y[1] - rail_y[0]
        for side, track_y in enumerate(rail_y, 1):
            self.box(trolley, f"TrolleySideFrame{side}", (x + .10, track_y, z + .58), (1.53, .66, .40))
            for axle, offset in enumerate((-.10, .43), 1):
                self.wheel(trolley, f"TrolleyWheel{side}_{axle}", (x + offset, track_y, z + .23))
        for index, offset in enumerate((-.60, .48), 1):
            self.box(trolley, f"TrolleyCrossGirder{index}", (x + offset, y, z + .61),
                     (.24, span + .67, .42))

        # Two compact platform wings around the central opening for the hoist ropes.
        for index, sign in enumerate((-1, 1), 1):
            wing_y = y + sign * (span / 4 + .38)
            width = span / 2 - .56
            self.box(trolley, f"TrolleyPlatform{index}", (x - .06, wing_y, z + .86), (1.28, width, .12))
            self.box(trolley, f"TrolleyDriveHousing{index}", (x - .04, y + sign * 1.52, z + 1.18),
                     (.74, 1.14, .55), "steel")
            outside_y = wing_y + sign * width / 2
            self.box(trolley, f"TrolleyEndRail{index}", (x - .06, outside_y, z + 1.77), (1.28, .055, .055))
            for post, offset in enumerate((-.64, .52), 1):
                self.box(trolley, f"TrolleyRailPost{index}_{post}", (x + offset, outside_y, z + 1.34),
                         (.055, .055, .86))
                self.box(trolley, f"TrolleyHandrail{index}_{post}", (x + offset, wing_y, z + 1.77),
                         (.055, width, .055))


def build():
    source = Usd.Stage.Open(str(SCENE))
    if OUTPUT.exists():
        source.MuteLayer(str(OUTPUT))
    result = Usd.Stage.CreateInMemory()
    result.GetRootLayer().documentation = "STS twin rail girders and open upper frame with a rail-mounted trolley platform."
    builder = FrameBuilder(result)
    for crane in source.GetPrimAtPath(CONTROL_ROOT).GetChildren():
        gantry = crane.GetChild("Gantry")
        for name, sections in GIRDER_SECTIONS.items():
            assembly = gantry.GetChild(name)
            rails = sorted((bounds(part) for part in assembly.GetChildren() if "_trolley_rail_" in part.GetName()),
                           key=lambda rail: rail.GetMidpoint()[1])
            if len(rails) != 2:
                raise ValueError(f"Expected two trolley rails at {assembly.GetPath()}")
            builder.girders(assembly, sections, rails)
            if name == "Fixed":
                builder.trolley(gantry.GetChild("Trolley"), rails)
                # Land-side transverse members support the existing fixed machinery house.
                house = bounds(assembly.GetChild(ASSET_PREFIX + "white_machinery_house_data"))
                for index, x in enumerate((house.GetMin()[0] + .6, house.GetMax()[0] - .6), 1):
                    builder.box(assembly, f"MachinerySupport{index}", (x, house.GetMidpoint()[1], house.GetMin()[2] - .37),
                                (.74, rails[1].GetMidpoint()[1] - rails[0].GetMidpoint()[1], .74))
    result.GetRootLayer().Export(str(OUTPUT))
    print(f"Built {OUTPUT.name}")


if __name__ == "__main__":
    build()
