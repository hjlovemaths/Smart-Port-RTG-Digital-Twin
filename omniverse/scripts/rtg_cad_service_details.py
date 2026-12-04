"""Model service fittings on their moving CAD assemblies, in drawing millimetres."""
from collections import defaultdict
from math import cos, sin, tau

from pxr import Gf, Sdf, UsdGeom, UsdShade


class DetailGroup:
    """Collect hardware with common material and function in one mesh."""

    def __init__(self, stage, parent, name, label, origin):
        self.stage = stage
        self.origin = Gf.Vec3d(*origin)
        self.frame = UsdGeom.Xform.Define(stage, parent.GetPath().AppendChild(name))
        self.frame.GetPrim().SetDisplayName(label)
        self.frame.GetPrim().CreateAttribute("smartPort:equipmentDetail", Sdf.ValueTypeNames.Token).Set(name)
        to_host = UsdGeom.XformCache().GetLocalToWorldTransform(parent).GetInverse()
        self.frame.MakeMatrixXform().Set(Gf.Matrix4d(1).SetTranslate(self.origin) * to_host)
        self.parts = defaultdict(lambda: ([], [], []))

    def mesh(self, name, material, points, faces):
        vertices, counts, indices = self.parts[name, material]
        offset = len(vertices)
        vertices.extend(Gf.Vec3f(Gf.Vec3d(*p) - self.origin) for p in points)
        for face in faces:
            counts.append(len(face))
            indices.extend(i + offset for i in face)

    def box(self, name, material, center, size):
        cx, cy, cz = center
        dx, dy, dz = (n / 2 for n in size)
        corners = [(cx + x*dx, cy + y*dy, cz + z*dz)
                   for z in (-1, 1) for x, y in ((-1,-1), (1,-1), (1,1), (-1,1))]
        self.mesh(name, material, corners, ((3,2,1,0), (4,5,6,7), (0,1,5,4),
                                            (1,2,6,5), (2,3,7,6), (3,0,4,7)))

    def rod(self, name, material, start, end, radius, sides=12):
        a, b = Gf.Vec3d(*start), Gf.Vec3d(*end)
        axis = b - a
        if axis.Normalize() < 1e-7:
            raise ValueError(f"Zero length on {name}")
        tangent, bitangent = axis.BuildOrthonormalFrame()
        ring = [radius * (cos(tau*i/sides)*tangent + sin(tau*i/sides)*bitangent) for i in range(sides)]
        faces = [tuple(reversed(range(sides))), tuple(range(sides, 2*sides))]
        faces.extend((i, (i+1)%sides, sides+(i+1)%sides, sides+i) for i in range(sides))
        self.mesh(name, material, [p+v for p in (a,b) for v in ring], faces)

    def write(self, palette):
        from rtg05_cad_finishes import finish_uvs

        path = self.frame.GetPath()
        for (name, material), (points, counts, indices) in self.parts.items():
            # Multiple independent loads relocate CAD pieces below control prims.
            # Resolve via a local alias just like the source CAD materials.
            alias_path = path.AppendPath("Looks/" + material)
            alias = UsdShade.Material.Get(self.stage, alias_path)
            if not alias:
                reference = palette.AppendChild(material)
                if not self.stage.GetPrimAtPath(reference):
                    raise ValueError(f"No RTG05 material {material} for {name}")
                alias = UsdShade.Material.Define(self.stage, alias_path)
                alias.GetPrim().GetReferences().AddInternalReference(reference)
            mesh = UsdGeom.Mesh.Define(self.stage, path.AppendChild(f"{name}_{material}"))
            mesh.GetPrim().SetDisplayName(name)
            mesh.CreatePointsAttr(points)
            mesh.CreateFaceVertexCountsAttr(counts)
            mesh.CreateFaceVertexIndicesAttr(indices)
            mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(mesh.GetPointsAttr().Get()))
            mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
            UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(alias)
            finish_uvs(mesh, mesh.GetPrim())


class DetailHost:
    def __init__(self, assembly):
        self.assembly = assembly
        self.groups = []

    def group(self, name, label, origin):
        result = DetailGroup(self.assembly.GetStage(), self.assembly, name, label, origin)
        self.groups.append(result)
        return result


def author_service_details(stage):
    from rtg_cad_room_details import add_room_details
    from rtg_cad_platform_details import add_platform_details

    root = stage.GetDefaultPrim()
    config = root.GetChild(root.GetName()).GetChild("tn__aaa0ab9")
    gantry, trolley = (DetailHost(next(p for p in config.GetChildren() if p.GetDisplayName().startswith(prefix)))
                       for prefix in ("外四RTG龙门架-", "小车架-"))
    add_room_details(gantry, trolley)
    add_platform_details(trolley)
    for part in gantry.groups + trolley.groups:
        part.write(root.GetPath().AppendPath("Looks/RTG05"))
    root.CreateAttribute("smartPort:rtgServiceDetails", Sdf.ValueTypeNames.Bool).Set(True)
