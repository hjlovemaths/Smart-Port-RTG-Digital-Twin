"""Build the common port facilities layer from the registered satellite footprints."""

from argparse import ArgumentParser
import json
from math import cos, degrees, radians, sin, tau
from os import replace
from os.path import relpath
from pathlib import Path
from tempfile import NamedTemporaryFile

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

from build_waigaoqiao_ground import GROUND_ROOT, PROJECT_ROOT, QUAY_ANGLE, area, clean_ring, rgb
from build_waigaoqiao_parking import paint
from waigaoqiao_ground_finish import CONCRETE as PORT_CONCRETE, CONCRETE_ROUGHNESS
from waigaoqiao_reference_customs_west import build_customs_west
from waigaoqiao_reference_gates import ACCESS_FOCUS, build_access_gates
from waigaoqiao_reference_landside import build_landside
from waigaoqiao_reference_quay import build_quay
from waigaoqiao_site_lighting import build_site_lighting


FOOTPRINTS = PROJECT_ROOT / "doc/map/waigaoqiao_reference_footprints.json"
FACILITIES_LAYER = PROJECT_ROOT / "omniverse/scenes/waigaoqiao_reference_facilities.usdc"
FACILITIES_ROOT = "/World/WaigaoqiaoReferenceFacilities"

# Quay-local view centres, eye offsets, and orthographic widths in metres.
VIEWS = (
    ("PortPlan", "全港俯视", (-140, 0, 0), (0, 0, 1600), 3300),
    ("Landside", "港建路沿线", (384, -631, 4), (70, -270, 310), 425),
    ("VisitorEntry", "港建路入口保安亭及前后道闸", ACCESS_FOCUS, (10, -120, 107), 125),
    ("SouthOf2T", "2T 南侧查验区", (-104, -671, 2), (38, -195, 177), 332),
    ("WestYard", "西侧场区", (-565, -382, 2), (-190, -190, 265), 525),
    ("Quayside", "码头前沿", (420, 710, 3), (100, -185, 145), 235),
)


def add_ground_finish(stage):
    """Match the authored concrete in both the Blender-derived Kit stage and the native survey."""
    color = rgb(PORT_CONCRETE)
    for name in ("WGQ_Cast_Concrete", "WGQ_Apron_Concrete_Panels"):
        shader = stage.OverridePrim(f"/World/_materials/{name}/Principled_BSDF")
        for field, kind, value in (
            ("diffuseColor", Sdf.ValueTypeNames.Color3f, color),
            ("roughness", Sdf.ValueTypeNames.Float, CONCRETE_ROUGHNESS),
            ("normal", Sdf.ValueTypeNames.Normal3f, Gf.Vec3f(0, 0, 1)),
        ):
            attr = shader.CreateAttribute(f"inputs:{field}", kind, custom=False)
            attr.SetConnections([])
            attr.Set(value)

    material = paint(stage, "/World/WaigaoqiaoReferenceFacilities/Looks/PortConcrete", PORT_CONCRETE)

    def bind(path):
        prim = stage.OverridePrim(path)
        prim.CreateAttribute("primvars:displayColor", Sdf.ValueTypeNames.Color3fArray, custom=False).Set([color])
        UsdShade.MaterialBindingAPI.Apply(prim).Bind(material)

    bind("/World/SoutheastParking/Pavement")
    source = Usd.Stage.Open(str(PROJECT_ROOT / "omniverse/scenes/waigaoqiao_ground.usdc"))
    for prim in Usd.PrimRange(source.GetPrimAtPath(GROUND_ROOT)):
        if not prim.IsA(UsdGeom.Mesh):
            continue
        path = str(prim.GetPath())
        name = prim.GetName()
        if (name in ("Landside", "MainlineQuay", "StackingArea", "Pad")
                or name.startswith("RTGBoxSideEndPaving")
                or "/SurveyedBays/" in path):
            bind(path)


def cross(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def cap_faces(ring):
    """Triangulate concave footprints so roof faces follow re-entrant corners."""
    indices = list(range(len(ring)))
    if all(cross(ring[i - 2], ring[i - 1], ring[i]) >= 0 for i in indices):
        return [indices]
    triangles = []
    while len(indices) > 3:
        for pos, b in enumerate(indices):
            a, c = indices[pos - 1], indices[(pos + 1) % len(indices)]
            if cross(ring[a], ring[b], ring[c]) <= 0:
                continue
            if any(
                min(
                    cross(ring[a], ring[b], ring[p]),
                    cross(ring[b], ring[c], ring[p]),
                    cross(ring[c], ring[a], ring[p]),
                )
                >= 0
                for p in indices
                if p not in (a, b, c)
            ):
                continue
            triangles.append([a, b, c])
            indices.pop(pos)
            break
        else:
            raise ValueError(f"Could not triangulate facility boundary {ring}")
    return triangles + [indices]


class FacilityScene:
    def __init__(self, stage):
        self.stage = stage
        self.root = UsdGeom.Xform.Define(stage, FACILITIES_ROOT)
        self.root.GetPrim().SetDisplayName("外四港配套设施")
        self.root.AddRotateZOp().Set(degrees(QUAY_ANGLE))
        self.root.GetPrim().SetDocumentation(
            "Image-registered building outlines. Heights, facades, landscaping and parked vehicles "
            "are illustrative. Static scenery in metres."
        )
        UsdGeom.Scope.Define(stage, FACILITIES_ROOT + "/Looks")
        self.materials = {}

    def prim_path(self, relative):
        # Importers can skip untyped ancestors between a building and its detail meshes.
        path = self.root.GetPath()
        *parents, name = relative.split("/")
        for part in parents:
            path = path.AppendChild(part)
            if not self.stage.GetPrimAtPath(path):
                UsdGeom.Xform.Define(self.stage, path)
        return path.AppendChild(name)

    def group(self, path, label):
        prim = UsdGeom.Xform.Define(self.stage, self.prim_path(path)).GetPrim()
        prim.SetDisplayName(label)
        return prim

    def mesh(self, path, points, faces, color):
        if path.rsplit("/", 1)[-1] in ("Pavement", "Apron", "AccessLane", "Circulation", "LoadingDeck"):
            color = PORT_CONCRETE
        surface = UsdGeom.Mesh.Define(self.stage, self.prim_path(path))
        vertices = Vt.Vec3fArray([Gf.Vec3f(*point) for point in points])
        surface.CreatePointsAttr(vertices)
        surface.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(vertices))
        surface.CreateFaceVertexCountsAttr([len(face) for face in faces])
        surface.CreateFaceVertexIndicesAttr([i for face in faces for i in face])
        surface.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
        normals = [
            Gf.Cross(vertices[f[1]] - vertices[f[0]], vertices[f[2]] - vertices[f[0]]).GetNormalized()
            for f in faces
        ]
        surface.CreateNormalsAttr(Vt.Vec3fArray(normals))
        surface.SetNormalsInterpolation(UsdGeom.Tokens.uniform)
        surface.CreateDoubleSidedAttr(True)
        hex_color = color.removeprefix("#").upper()
        surface.CreateDisplayColorAttr([rgb(hex_color)])
        if hex_color not in self.materials:
            material_path = f"{FACILITIES_ROOT}/Looks/M{hex_color}"
            self.materials[hex_color] = paint(self.stage, material_path, hex_color)
            if hex_color in {"4F6D77", "506B79", "354761", "3E506D"}:
                shader = UsdShade.Shader.Get(self.stage, material_path + "/PreviewSurface")
                shader.GetInput("roughness").Set(0.23)
                shader.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(0.18)
        UsdShade.MaterialBindingAPI.Apply(surface.GetPrim()).Bind(self.materials[hex_color])
        return surface.GetPrim()

    def prism(self, path, ring, z0, z1, color):
        ring = clean_ring(list(ring))
        if area(ring) < 0:
            ring.reverse()
        n = len(ring)
        caps = cap_faces(ring)
        points = [(x, y, z) for z in (z0, z1) for x, y in ring]
        faces = [cap[::-1] for cap in caps] + [[v + n for v in cap] for cap in caps]
        faces += [[i, (i + 1) % n, (i + 1) % n + n, i + n] for i in range(n)]
        return self.mesh(path, points, faces, color)

    def box(self, path, center, size, yaw, color):
        x, y, z = center
        w, d, h = (v / 2 for v in size)
        c, s = cos(radians(yaw)), sin(radians(yaw))
        ring = [(x + dx * c - dy * s, y + dx * s + dy * c) for dx, dy in ((-w, -d), (w, -d), (w, d), (-w, d))]
        return self.prism(path, ring, z - h, z + h, color)

    def cylinder(self, path, center, radius, height, color, sides=12):
        x, y, z = center
        ring = [(x + radius * cos(tau * i / sides), y + radius * sin(tau * i / sides)) for i in range(sides)]
        return self.prism(path, ring, z - height / 2, z + height / 2, color)

    def add_views(self):
        self.group("Views", "设施视角")
        for key, label, center, offset, width in VIEWS:
            camera = UsdGeom.Camera.Define(self.stage, f"{FACILITIES_ROOT}/Views/{key}")
            focus = Gf.Vec3d(*center)
            eye = focus + Gf.Vec3d(*offset)
            up = Gf.Vec3d.YAxis() if offset[:2] == (0, 0) else Gf.Vec3d.ZAxis()
            camera.AddTransformOp().Set(Gf.Matrix4d().SetLookAt(eye, focus, up).GetInverse())
            camera.CreateProjectionAttr(UsdGeom.Tokens.orthographic)
            camera.CreateHorizontalApertureAttr(width * 10)
            camera.CreateVerticalApertureAttr(width * 10 * 9 / 16)
            camera.CreateClippingRangeAttr((0.5, 5000))
            camera.CreateFocusDistanceAttr((eye - focus).GetLength())
            camera.GetPrim().SetDisplayName(label)


def build(output=FACILITIES_LAYER):
    data = json.loads(FOOTPRINTS.read_text(encoding="utf-8"))["footprints"]
    stage = Usd.Stage.CreateInMemory()
    stage.SetDefaultPrim(UsdGeom.Xform.Define(stage, "/World").GetPrim())
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    scene = FacilityScene(stage)
    build_landside(scene, data)
    build_customs_west(scene, data)
    build_quay(scene, data)
    build_access_gates(scene)
    build_site_lighting(scene)
    scene.add_views()
    add_ground_finish(stage)
    output = Path(output)
    # A reusable Blender assembly in local coordinates. Instances can be placed by a scene editor.
    entry_asset = PROJECT_ROOT / "omniverse/assets/WaigaoqiaoEntryProps.usdc"
    entry = stage.CreateClassPrim("/WaigaoqiaoEntryProps")
    entry.SetDisplayName("入口设施组合")
    public = scene.group("PublicSpaces", "港区公共空间")
    assets = [(entry, entry_asset), (public, PROJECT_ROOT / "omniverse/assets/WaigaoqiaoPublicSpaces.usdc")]
    layer = stage.GetRootLayer()
    for prim, asset in assets:
        prim.GetReferences().AddReference(Path(relpath(asset, output.parent)).as_posix())
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=output.parent, suffix=".usdc", delete=False) as temp:
        temp_path = Path(temp.name)
    try:
        if not layer.Export(str(temp_path)):
            raise OSError(f"Could not export {output}")
        replace(temp_path, output)
    finally:
        temp_path.unlink(missing_ok=True)
    return output


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=FACILITIES_LAYER)
    print(build(parser.parse_args().output))
