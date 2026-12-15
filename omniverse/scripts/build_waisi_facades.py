"""Build Waisi office, inspection and warehouse finishes on the registered footprints.

Run with the same OpenUSD Python as build_waigaoqiao_reference_facilities.py.
Only illustrative details are authored. Door and parking locations come from
the built site, so no independent layout of bays or parking spaces is needed.
"""

import json
from math import atan2, ceil, cos, degrees, hypot, sin, tau
from random import Random

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

from build_waigaoqiao_ground import PROJECT_ROOT, QUAY_ANGLE, area, rgb
from build_waigaoqiao_parking import paint
from waigaoqiao_pavement_font import lettering
from waigaoqiao_reference_customs_west import Elevation, Footprint, Parts, car_models, inside_with_margin, runs
from waigaoqiao_reference_landside import CAR_COLORS


SCENES = PROJECT_ROOT / "omniverse/scenes"
SOURCE = SCENES / "waigaoqiao_reference_facilities.usdc"
OUTPUT = SCENES / "waisi_facades.usdc"
SITE = "/World/WaigaoqiaoReferenceFacilities"
ROOT = "/World/WaisiFacades"
WHITE = "D4D7CD"
FRAME = "637679"
SEAL = "37464A"
BLUE = "284C62"
YELLOW = "D7AB4E"
RED = "AC4832"
GLASS = "4D6875"
BLIND = "798B8C"
STEEL = "97A5A6"


def boxes(prim):
    """Read the eight-vertex units batched by the reference facility builder."""
    points = UsdGeom.Mesh(prim).GetPointsAttr().Get()
    if len(points) % 8:
        raise ValueError(f"Expected oriented boxes in {prim.GetPath()}")
    for i in range(0, len(points), 8):
        a, b, c = points[i : i + 3]
        edge = Elevation(a[:2], b[:2], -1)
        yield edge, hypot(c[0] - b[0], c[1] - b[1]), a[2], points[i + 4][2]


class Finishes:
    def __init__(self, stage):
        self.stage = stage
        self.root = UsdGeom.Xform.Define(stage, ROOT)
        self.root.AddRotateZOp().Set(degrees(QUAY_ANGLE))
        self.root.GetPrim().SetDisplayName("外四港办公与查验设施细节")
        UsdGeom.Scope.Define(stage, ROOT + "/Looks")

    def prim_path(self, name):
        return ROOT + "/" + name

    def material(self, color, textured=False):
        color = color.lstrip("#")
        path = f"{ROOT}/Looks/M{color}" + ("Finish" if textured else "")
        mat = UsdShade.Material.Get(self.stage, path)
        if mat:
            return mat
        mat = paint(self.stage, path, color)
        shader = UsdShade.Shader.Get(self.stage, path + "/PreviewSurface")
        types = Sdf.ValueTypeNames
        if color in (GLASS, "304559", "384F67"):
            shader.GetInput("roughness").Set(0.165 if color == GLASS else 0.27)
            shader.CreateInput("metallic", types.Float).Set(0.14 if color == GLASS else 0.24)
        elif color in (STEEL, FRAME, SEAL):
            shader.GetInput("roughness").Set(0.48)
            shader.CreateInput("metallic", types.Float).Set(0.37)
        if textured:
            uv = UsdShade.Shader.Define(self.stage, path + "/UV")
            uv.CreateIdAttr("UsdPrimvarReader_float2")
            uv.CreateInput("varname", types.String).Set("st")
            tex = UsdShade.Shader.Define(self.stage, path + "/Finish")
            tex.CreateIdAttr("UsdUVTexture")
            tex.CreateInput("file", types.Asset).Set(
                Sdf.AssetPath("../materials/textures/port_equipment_patina.png")
            )
            tex.CreateInput("sourceColorSpace", types.Token).Set("raw")
            tex.CreateInput("scale", types.Float4).Set(Gf.Vec4f(*(rgb(color) * 1.04), 1))
            for axis in ("S", "T"):
                tex.CreateInput("wrap" + axis, types.Token).Set("repeat")
            tex.CreateInput("st", types.Float2).ConnectToSource(uv.CreateOutput("result", types.Float2))
            shader.GetInput("diffuseColor").ConnectToSource(tex.CreateOutput("rgb", types.Float3))
        return mat

    def finish(self, source, color, period=0):
        """Use planar UVs per wall or roof face, retaining all original topology."""
        prim = self.stage.OverridePrim(source.GetPath())
        UsdShade.MaterialBindingAPI.Apply(prim).Bind(self.material(color, bool(period)))
        if not period:
            return
        mesh = UsdGeom.Mesh(source)
        points = mesh.GetPointsAttr().Get()
        indices = mesh.GetFaceVertexIndicesAttr().Get()
        st = []
        offset = 0
        for count in mesh.GetFaceVertexCountsAttr().Get():
            face = [points[i] for i in indices[offset : offset + count]]
            offset += count
            normal = Gf.Cross(face[1] - face[0], face[2] - face[0])
            axis = max(range(3), key=lambda i: abs(normal[i]))
            u, v = ((1, 2), (0, 2), (0, 1))[axis]
            st.extend([(pt[u] / period, pt[v] / period) for pt in face])
        UsdGeom.PrimvarsAPI(prim).CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray, "faceVarying").Set(st)

    def mesh(self, name, vertices, faces, color):
        mesh = UsdGeom.Mesh.Define(self.stage, self.prim_path(name))
        data = Vt.Vec3fArray(vertices)
        mesh.CreatePointsAttr(data)
        mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(data))
        mesh.CreateFaceVertexCountsAttr([len(f) for f in faces])
        mesh.CreateFaceVertexIndicesAttr([index for f in faces for index in f])
        mesh.CreateSubdivisionSchemeAttr("none")
        mesh.CreateDoubleSidedAttr(True)
        mesh.CreateDisplayColorAttr([rgb(color.lstrip("#"))])
        UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(self.material(color))
        return mesh.GetPrim()

    def write(self, name, parts):
        UsdGeom.Xform.Define(self.stage, self.prim_path(name))
        for key, (vertices, faces) in parts.materials.items():
            self.mesh(name + "/M" + key.lstrip("#"), vertices, faces, key)


def sign(parts, edge, text, x, y, z, h):
    width = len(text) * h * 0.8 + 0.26
    parts.box(edge, BLUE, x, y, z - h * 0.69, width, 0.092, h * 1.38)
    for quad in lettering(text, h):
        parts.add(WHITE, [edge.point(x - u, y + 0.052, z + v) for u, v in quad], [(0, 1, 2, 3)])


def glazing(scene, parts, glass, industrial):
    """Add jambs, opening transoms, roller shades and overhanging sun screens."""
    scene.finish(glass, GLASS)
    rng = Random(37)
    for edge, d, sill, top in boxes(glass):
        w = edge.span
        for side in (-1, 1):
            parts.box(edge, FRAME, side * w / 2, d + 0.01, sill, 0.075, 0.098, top - sill)
        parts.box(edge, FRAME, 0, d + 0.022, top - 0.34, w, 0.077, 0.058)
        if top - sill > 1:
            parts.box(edge, STEEL, 0, d + 0.099, top + 0.066, w + 0.27, 0.36 if industrial else 0.54, 0.065)
            if not industrial and rng.random() < 0.4:
                drop = rng.uniform(0.24, 1.2)
                parts.box(edge, BLIND, 0, d + 0.011, top - drop, w - 0.075, 0.008, drop)
                parts.box(edge, FRAME, 0, d + 0.03, top - drop, w - 0.08, 0.02, 0.026)


def loading_doors(scene, parts, frames, lands):
    scene.finish(frames, SEAL)
    for i, (edge, d, base, top) in enumerate(boxes(frames), 1):
        w = edge.span
        y = d + 0.08 if lands else d + 0.064
        canopy_z = 4.65 if lands else top + 0.65
        if not lands:
            parts.box(edge, FRAME, 0, 1.06, canopy_z - 0.16, w + 0.97, 2.12, 0.16)
        parts.box(edge, BLUE, 0, 2.51 if lands else 2.08, canopy_z - 0.21, w + 0.95, 0.14, 0.24)
        sign(parts, edge, f"{i:02}", 0, 2.59 if lands else 2.16, canopy_z + 0.1, 0.45)
        for side in (-1, 1):
            x = side * (w / 2 - 0.06)
            parts.cross_member(edge, x, (0.23, canopy_z - 0.91), (1.91, canopy_z - 0.17), 0.088)
            parts.box(edge, SEAL, x, y - 0.036, base + 0.02, 0.18, 0.169, 1.32)
            for j in range(4):
                parts.box(edge, YELLOW, x, y + 0.01, base + 0.07 + j * 0.32, 0.19, 0.105, 0.16)
            parts.box(edge, STEEL, x, y, top - 0.51, 0.29, 0.17, 0.29)
            parts.box(edge, WHITE, x, y + 0.1, top - 0.45, 0.24, 0.073, 0.17)
        for x in (-w * 0.27, 0, w * 0.27):
            parts.box(edge, FRAME, x, y, base + 1.88, w * 0.236, 0.06, 0.34)
            parts.box(edge, GLASS, x, y + 0.04, base + 1.927, w * 0.21, 0.04, 0.242)
        if not lands:
            # The original CFS roller shutters start on a 460 mm plinth.
            # Keep the access ramp wholly within the existing threshold apron.
            corners = [
                edge.point(x, offset, z)
                for x in (-w / 2, w / 2)
                for offset, z in ((0.31, 0.08), (0.31, base + 0.034), (2.02, 0.112), (2.02, 0.08))
            ]
            parts.add("95958B", corners, [(0, 1, 2, 3), (7, 6, 5, 4), (1, 5, 6, 2), (2, 6, 7, 3)])


def office_plant(parts, frame, ring, z):
    """Packaged air conditioners with roof curbs, ducts and fan guards."""
    for x in runs(-frame.length * 0.42, frame.length * 0.42, max(1, round(frame.length / 24))):
        y = -frame.width * 0.245
        if not inside_with_margin(*frame.point(x, y, 0)[:2], ring, 3.3):
            continue
        parts.box(frame, FRAME, x, y, z, 5.1, 2.57, 0.24)
        parts.box(frame, "B0B6AC", x, y, z + 0.24, 4.85, 2.32, 1.27)
        parts.box(frame, STEEL, x, y + 2, z + 0.19, 1.34, 2.37, 0.95)
        for side in (-1, 1):
            cx = x + side * 1.16
            for radius, level, color in ((0.92, 1.515, FRAME), (0.812, 1.525, SEAL)):
                rim = [
                    frame.point(cx + radius * cos(t * tau / 16), y + radius * sin(t * tau / 16), z + level)
                    for t in range(16)
                ]
                parts.add(color, rim, [tuple(range(16))])
            for t in range(-3, 4):
                parts.box(frame, STEEL, cx + t * 0.211, y, z + 1.526, 0.043, 1.6 - 0.068 * t * t, 0.031)
            for k in range(5):
                parts.box(frame, FRAME, x, y + side * 1.165, z + 0.38 + 0.194 * k, 4.64, 0.046, 0.087)


def solar(scene, parts, panels):
    # Follow individual imported modules, including the slight parcel shear.
    for group in panels.GetChildren():
        scene.finish(group, "304559" if group.GetName().endswith("354761") else "384F67")
        for edge, depth, _, top in boxes(group):
            for x in (-edge.span * 0.25, 0, edge.span * 0.25):
                parts.box(edge, FRAME, x, depth * 0.5, top, 0.023, depth, 0.022)
            parts.box(edge, STEEL, 0, depth * 0.5, top, edge.span, 0.022, 0.027)


def pitched(parts, frame, eave, rise):
    """Raised folded seams and skylight strips on the existing roof pitches."""

    def roof(y):
        return eave + 0.19 + rise * (1 - abs(y) * 2 / frame.width)

    for i, x in enumerate(runs(-frame.length * 0.47, frame.length * 0.47, int(frame.length / 1.25))):
        low, high = frame.transverse_span(x)
        for limit in (low, high):
            if abs(limit) < 4:
                continue
            light = i % 9 == 3
            start, end = (limit * 0.29, limit * 0.73) if light else (0, limit)
            width = 0.49 if light else 0.029
            points = [
                frame.point(x + a * width, b, roof(b) + (0.04 if light else 0.018))
                for a, b in ((-1, start), (1, start), (1, end), (-1, end))
            ]
            parts.add("92A8AA" if light else FRAME, points, [(0, 1, 2, 3)])


def inspection(scene, parts, source, ring, height):
    frame = Footprint(ring)
    pitched(parts, frame, height, min(1.65, frame.width * 0.052))
    large = height == 8
    scene.finish(
        source.GetChild("Detail_578AB5" if large else "Detail_98A9AC"), "416F8B" if large else "7D9296", 11
    )
    scene.finish(source.GetChild("LoadingDeck"), "999990", 6)
    positions = runs(-frame.length / 2, frame.length / 2, max(3, ceil(frame.length / 9.5)))
    deck = 1.05 if large else 0.18
    for x in positions:
        low, high = frame.transverse_span(x)
        for side, limit in ((-1, low), (1, high)):
            y = limit - side * 0.85
            for i in range(4):
                parts.box(frame, YELLOW if i % 2 else SEAL, x, y, deck + 0.29 + 0.295 * i, 0.385, 0.385, 0.293)
            parts.box(frame, FRAME, x, y * 0.64, height - 1.02, 1.63, 0.62, 0.19)
            parts.box(frame, WHITE, x, y * 0.64, height - 1.07, 1.42, 0.51, 0.055)
            if large:
                parts.box(frame, RED, x + 0.31, y, deck + 0.5, 0.385, 0.61, 0.87)
                parts.box(frame, WHITE, x + 0.31, y + 0.307 * side, deck + 1, 0.24, 0.033, 0.078)
    if large:
        # Pair numbers and bumpers to each of the two original 38-position aprons.
        for a, b in zip(ring, ring[1:] + ring[:1]):
            edge = Elevation(a, b, -1)
            if edge.span < 150:
                continue
            parts.box(edge, BLUE, 0, 0.005, 7.35, edge.span, 0.22, 0.64)
            parts.box(edge, YELLOW, 0, 0.014, 0.94, edge.span, 0.065, 0.102)
            key = "NorthPositions" if edge.ux > 0 else "SouthPositions"
            apron = source.GetChild(key).GetChild("Detail_E9E7DA")
            centers = [e.point(0, d / 2, 0) for e, d, _, _ in boxes(apron)]
            for i, (left, right) in enumerate(zip(centers, centers[1:]), 1):
                x = sum(((left[k] + right[k]) * 0.5 - edge.center[k]) * u for k, u in enumerate((edge.ux, edge.uy)))
                sign(parts, edge, f"{i:02}", x, 0.14, 7.69, 0.4)
                for side in (-1, 1):
                    parts.box(edge, SEAL, x + side * 1.07, 0.066, 0.34, 0.26, 0.18, 0.59)


def cars(scene, source):
    """Retain the parking stalls and replace only the box-shaped car parts."""
    models = car_models(scene, "ModelLibrary", CAR_COLORS)
    UsdGeom.Xform.Define(scene.stage, ROOT + "/Parking")
    count = 0
    for lot, group in (
        ("CoveredParking", "ParkingDetails"),
        ("OpenLot", "ParkingDetails"),
        ("RoadsideParking", "Spaces"),
    ):
        current = source.GetPrimAtPath(f"{SITE}/Landside/{lot}/{group}")
        for col in (*CAR_COLORS, "#33383B", "#51656F"):
            part = current.GetChild("Detail_" + col[1:])
            scene.stage.OverridePrim(part.GetPath()).CreateAttribute(
                "visibility", Sdf.ValueTypeNames.Token, custom=False
            ).Set("invisible")
            if col not in CAR_COLORS:
                continue
            for edge, d, z, _ in boxes(part):
                if z > 1:
                    continue  # Roof paint belongs to the same passenger car.
                count += 1
                style = "Hatchback" if count % 3 == 0 else "Sedan"
                car = UsdGeom.Mesh.Define(scene.stage, f"{ROOT}/Parking/Car_{count:03}")
                car.GetPrim().GetReferences().AddInternalReference(models[style, col])
                # Mirror the reference lot: share topology via a mesh reference,
                # keeping material subsets visible to Kit under the mesh prim.
                car.AddTranslateOp().Set(Gf.Vec3d(*edge.point(0, d * 0.5, 0.12)))
                car.AddRotateZOp().Set(degrees(atan2(edge.uy, edge.ux)) + (90 if count % 4 else -90))
    return count


def build():
    data = json.loads((PROJECT_ROOT / "doc/map/waigaoqiao_reference_footprints.json").read_text(encoding="utf-8"))[
        "footprints"
    ]
    source = Usd.Stage.Open(str(SOURCE))
    stage = Usd.Stage.CreateInMemory()
    stage.SetDefaultPrim(UsdGeom.Xform.Define(stage, "/World").GetPrim())
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    scene = Finishes(stage)
    for zone in ("Landside", "Customs", "WesternService"):
        batch = Parts()
        for building in source.GetPrimAtPath(f"{SITE}/{zone}").GetChildren():
            name = building.GetName()
            if name in (
                "OpenLot",
                "CoveredParking",
                "RoadsideParking",
                "TurningCircle",
                "RecreationCourt",
                "VehicleStorage",
                "NorthGrove",
                "SouthGrove",
                "InspectionDeck",
            ):
                continue
            ring = data[building.GetDisplayName()]
            if area(ring) >= 0:
                raise ValueError("Expected clockwise footprint: " + name)
            if name in ("InspectionHall", "Shed01", "Shed02"):
                inspection(scene, batch, building, ring, 8 if name == "InspectionHall" else 5.2)
                continue
            frame = Footprint(ring)
            lands = zone == "Landside"
            walls = building.GetChild("Facade" if lands else "Walls")
            height = max(p[2] for p in UsdGeom.Mesh(walls).GetPointsAttr().Get())
            roof = building.GetChild("Roof")

            def detail(path):
                return source.GetPrimAtPath(building.GetPath().AppendPath(path))

            doors = detail("ArchitecturalEdges/Detail_596666" if lands else "Detail_526568")
            industrial = bool(doors)
            scene.finish(walls, "ACB4B0" if industrial else "C0BFB6", 7.5)
            glazing(scene, batch, detail("FacadeDetails/Detail_4F6D77" if lands else "Detail_506B79"), industrial)
            if industrial:
                loading_doors(scene, batch, doors, lands)
            if roof:
                scene.finish(roof, "486E87" if name == "BlueRoofHall" else "686E6D", 6)
                if building.GetChild("SolarModules"):
                    solar(scene, batch, building.GetChild("SolarModules"))
                elif name != "CentralLink":
                    office_plant(batch, frame, ring, height + (0.36 if lands else 0.27))
            else:
                pitched(batch, frame, height, min(1.8, frame.width * 0.055))
                long = name == "LongSpanHall"
                scene.finish(
                    building.GetChild("Detail_C7BA9E" if long else "Detail_578AB5"),
                    "998D74" if long else "416F8B",
                    10,
                )
            for a, b in zip(ring, ring[1:] + ring[:1]):
                edge = Elevation(a, b, -1)
                if edge.span < 5:
                    continue
                batch.box(edge, BLUE if industrial else FRAME, 0, 0.118, height - 0.54, edge.span, 0.265, 0.30)
                if name != "CentralLink":
                    batch.box(edge, FRAME, edge.span / 2 - 0.235, 0.22, 0.56, 0.122, 0.151, height - 0.75)
                if industrial and height >= 7:
                    for x in runs(-edge.span * 0.47, edge.span * 0.47, round(edge.span / 1.8)):
                        batch.box(edge, STEEL, x, 0.031, 4.98, 0.05, 0.08, height - 5.54)
        scene.write(zone, batch)
    print("Passenger vehicles", cars(scene, source))
    if not stage.GetRootLayer().Export(str(OUTPUT)):
        raise OSError(OUTPUT)
    return OUTPUT


if __name__ == "__main__":
    print(build())
