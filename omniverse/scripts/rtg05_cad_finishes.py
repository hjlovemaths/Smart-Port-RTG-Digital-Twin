"""Use RTG05's project paint palette on the unscaled Waigaoqiao CAD assembly."""

from collections import defaultdict
from pathlib import Path
import math
import random
import struct
import zlib

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt
from rtg_cad_service_details import author_service_details


REFERENCE = Path(__file__).resolve().parents[1] / "assets/rtg/RTG_Model.usdc"
BLUE = "RTG_deep_cobalt_blue_steel"
WORN_BLUE = "RTG_photo_blue_slightly_worn"
YELLOW = "RTG_safety_yellow_rails"
SPREADER = "rtg_spreader_safety_yellow"
SLIDE = "rtg_spreader_telescopic_inner_steel"
LOCK = "rtg_spreader_twistlock_red"
STEEL = "RTG_galvanized_steel"
BRUSHED = "RTG_brushed_silver_metal"
MACHINE = "RTG_gunmetal_motor_housings"
TIRE = "RTG_matte_black_tires"
RIM = "RTG_wheel_rim_yellow"
BLACK = "RTG_satin_black_machine_housings"
ROOM = "RTG_equipment_room_off_white"
PANEL = "RTG_light_gray_upper_panels"
GLASS = "RTG_dark_glass"
FINISH = {
    **dict.fromkeys((BLUE, WORN_BLUE, YELLOW, SPREADER, LOCK, RIM, ROOM, PANEL, BLACK), "paint"),
    **dict.fromkeys((STEEL, BRUSHED, MACHINE, SLIDE), "metal"), TIRE: "rubber", GLASS: "glass",
}
UV_NAME = "rtgFinishUV"
TEXTURE_FOLDER = "rtg05_finish_textures"
# Scene-linear reflectance, roughness and metallic for the weather-exposed RTG06.
# The SolidWorks top cover and long gantry walkways are large sunlit surfaces.
# Keep the service enclosures a lighter neutral and the small fittings satin.
DAYLIGHT_FINISHES = {
    PANEL:   ((.178, .216, .235), .74, .04),
    STEEL:   ((.145, .168, .172), .72, .38),
    ROOM:    ((.365, .375, .345), .76, .00),
    BRUSHED: ((.420, .435, .425), .52, .48),
    YELLOW:  ((.78, .55, .018), .63, .00),
    SPREADER: ((.84, .57, .022), .60, .00),
}


def normal_tiles(folder):
    """Small seamless, linear tangent-space tiles. A full repeat spans 240 mm."""
    folder = Path(folder) / TEXTURE_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    size = 256
    rng = random.Random(5006)
    noise = [[rng.uniform(-1, 1) for _ in range(size)] for _ in range(size)]
    grain = [rng.uniform(-1, 1) for _ in range(size)]
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    for finish in ("paint", "rubber", "metal"):
        target = folder / (finish + "_normal.png")
        height = []
        for y, row in enumerate(noise):
            for x, n in enumerate(row):
                if finish == "paint":  # Fine orange peel in a sprayed topcoat.
                    h = .075*n + .05*(noise[y-1][x] + row[x-1])
                elif finish == "rubber":  # Cast rubber grain and shallow mould striations.
                    h = .15*n + .12*math.sin(2*math.pi*(x*12 + y*2)/size)
                else:  # Directional, brushed metal grain.
                    h = .15*grain[y] + .028*n
                height.append(h)
        rows = bytearray()
        for y in range(size):
            rows.append(0)
            for x in range(size):
                dx = height[y*size+(x-1)%size] - height[y*size+(x+1)%size]
                dy = height[((y-1)%size)*size+x] - height[((y+1)%size)*size+x]
                factor = 127.5 / math.sqrt(1+dx*dx+dy*dy)
                rows.extend((round(127.5+factor*dx), round(127.5+factor*dy), round(127.5+factor)))
        data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB",size,size,8,2,0,0,0))
                + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))
        if not target.exists() or target.read_bytes() != data:
            target.write_bytes(data)


def author_palette(stage, root):
    reference = Usd.Stage.Open(str(REFERENCE))
    looks = root.GetPath().AppendPath("Looks/RTG05")
    UsdGeom.Scope.Define(stage, looks)
    for name, finish in FINISH.items():
        original = UsdShade.Material(reference.GetPrimAtPath("/World/_materials/" + name))
        original_shader = original.ComputeSurfaceSource()[0]
        material = UsdShade.Material.Define(stage, looks.AppendChild(name))
        for attr, value in (("rtg05Material", name), ("rtgFinish", finish)):
            material.GetPrim().CreateAttribute("smartPort:"+attr, Sdf.ValueTypeNames.Token).Set(value)
        shader = UsdShade.Shader.Define(stage, material.GetPath().AppendChild("Surface"))
        shader.CreateIdAttr("UsdPreviewSurface")
        for key in ("diffuseColor", "metallic", "roughness", "opacity", "ior"):
            original_input = original_shader.GetInput(key)
            if original_input and original_input.Get() is not None:
                shader.CreateInput(key, original_input.GetTypeName()).Set(original_input.Get())
        material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")
        if finish != "glass":
            uv = UsdShade.Shader.Define(stage, material.GetPath().AppendChild("FinishUV"))
            uv.CreateIdAttr("UsdPrimvarReader_float2")
            uv.CreateInput("varname", Sdf.ValueTypeNames.Token).Set(UV_NAME)
            tex = UsdShade.Shader.Define(stage, material.GetPath().AppendChild("GrainNormal"))
            tex.CreateIdAttr("UsdUVTexture")
            tex.CreateInput("file", Sdf.ValueTypeNames.Asset).Set("./"+TEXTURE_FOLDER+"/"+finish+"_normal.png")
            tex.CreateInput("st", Sdf.ValueTypeNames.Float2).ConnectToSource(uv.CreateOutput("result", Sdf.ValueTypeNames.Float2))
            tex.CreateInput("sourceColorSpace", Sdf.ValueTypeNames.Token).Set("raw")
            for key in ("wrapS","wrapT"):
                tex.CreateInput(key, Sdf.ValueTypeNames.Token).Set("repeat")
            tex.CreateInput("scale", Sdf.ValueTypeNames.Float4).Set((2,2,2,1))
            tex.CreateInput("bias", Sdf.ValueTypeNames.Float4).Set((-1,-1,-1,0))
            shader.CreateInput("normal", Sdf.ValueTypeNames.Normal3f).ConnectToSource(tex.CreateOutput("rgb", Sdf.ValueTypeNames.Float3))
    return looks


def apply_daylight_finishes(stage):
    looks = stage.GetDefaultPrim().GetPath().AppendPath("Looks/RTG05")
    for name, (color, roughness, metallic) in DAYLIGHT_FINISHES.items():
        material = UsdShade.Material.Get(stage, looks.AppendChild(name))
        surface = material.ComputeSurfaceSource()[0]
        surface.GetInput("diffuseColor").Set(Gf.Vec3f(*color))
        surface.GetInput("roughness").Set(roughness)
        surface.GetInput("metallic").Set(metallic)


def surface_faces(mesh):
    """HOOPS splits vertex indices at each SolidWorks surface boundary."""
    vertices = mesh.GetPointsAttr().Get()
    by_vertex = list(range(len(vertices)))
    def root(i):
        while i != by_vertex[i]:
            by_vertex[i] = by_vertex[by_vertex[i]]
            i = by_vertex[i]
        return i
    indices = mesh.GetFaceVertexIndicesAttr().Get()
    faces = []
    start = 0
    for count in mesh.GetFaceVertexCountsAttr().Get():
        face = indices[start:start+count]
        start += count
        faces.append(face)
        first = root(face[0])
        for vi in face[1:]:
            by_vertex[root(vi)] = first
    patches = defaultdict(list)
    for i, face in enumerate(faces):
        patches[root(face[0])].append(i)
    return vertices, faces, patches.values()


def patch_material(assembly, name, lo, hi):
    """Classify complete native surfaces, measured in the supplied assembly's mm frame."""
    dx, dy, dz = (b-a for a,b in zip(lo, hi))
    low, high = lo[1], hi[1]
    rail = sum(d <= 45 for d in (dx,dy,dz)) >= 2
    if assembly.startswith("大车行走"):
        if high <= 1596 and (dx > 1400 and dy > 1300 or high < 1):
            return TIRE
        if 665 < low and high < 875 and dx <= 202:
            return RIM
        if high < 951 and low > 135:
            return WORN_BLUE
        return BLUE
    if assembly.startswith("小车架"):
        if name != "Mesh_13":
            return PANEL if name == "Mesh_12" else YELLOW
        if rail or low >= 20870 and max(dz,dx) < 3600 and dy >= 900:
            return YELLOW
        if high <= 20625 and lo[2] >= 2333:
            return ROOM
        if lo[1] >= 21000 and dx >= 6200:
            return PANEL
        if dy < 12 and max(dx,dz) > 650:
            return STEEL
        return WORN_BLUE
    if name != "Mesh_3":
        return BLUE if name == "Mesh_10" else YELLOW
    if rail and low >= 4000 or low >= 20719 and min(dx, dz) <= 45 and high >= 21700:
        return YELLOW
    if 4000 < low and high <= 7731 and lo[2] > 12100 and lo[0] >= 6849 and hi[0] <= 12651:
        return ROOM if dy > 1600 and max(dx,dz) > 900 else STEEL
    if dy < 12 and max(dx,dz) > 650 and low > 4071:
        return STEEL
    return BLUE


def small_part(assembly, prim, original):
    parent = prim.GetParent().GetDisplayName()
    description = parent + "/" + assembly
    if assembly.startswith("外四轮胎吊吊具"):
        if parent.startswith("吊具板04"):
            return LOCK
        if parent in {"输入7","输入8","输入9","输入10"} or prim.GetName() in {"Mesh_65","Mesh_76","Mesh_87","Mesh_98"}:
            return SLIDE
        return SPREADER
    if any(key in parent for key in ("螺栓","螺钉","垫圈","螺母","销轴")):
        return BRUSHED
    if any(key in parent for key in ("安装板","支架","焊接","护罩")):
        return STEEL
    if "防护支架" in assembly:
        return YELLOW
    if any(key in original.lower() for key in ("polished","aisi","304")):
        return BRUSHED
    if "相机" in description or "雷达" in description:
        if any(key in original.lower() for key in ("glass","lens","ff00ff","000000","3f97a0")) or "镜头" in parent:
            return GLASS
        if "相机" in description and parent.startswith(("DS-", "iDS", "F2105")):
            return ROOM
        return BLACK if "雷达" in assembly else STEEL
    if "引导屏" in description:
        return BLACK
    return BRUSHED if "steel" in original.lower() else STEEL


def finish_uvs(mesh, target):
    # Project in native part coordinates. The texture follows any crane movement.
    points = mesh.GetPointsAttr().Get()
    indices = mesh.GetFaceVertexIndicesAttr().Get()
    start = 0
    values = []
    for n in mesh.GetFaceVertexCountsAttr().Get():
        face = indices[start:start+n]
        start += n
        a,b,c = (points[face[i]] for i in range(3))
        normal = Gf.Cross(b-a, c-a)
        axis = max(range(3), key=lambda i: abs(normal[i]))
        u,v = ((1,2),(2,0),(0,1))[axis]
        sign = 1 if normal[axis]>=0 else -1
        values.extend((sign*points[i][u]/240, points[i][v]/240) for i in face)
    UsdGeom.PrimvarsAPI(target).CreatePrimvar(UV_NAME, Sdf.ValueTypeNames.TexCoord2fArray,
                                               UsdGeom.Tokens.faceVarying).Set(Vt.Vec2fArray(values))


def paint_native_cad(cad_path, texture_parent):
    """Style a copy of the single-layer HOOPS assembly; preserve its original prototypes."""
    original = Usd.Stage.Open(str(cad_path))
    normal_tiles(texture_parent)
    layer = Sdf.Layer.CreateAnonymous("rtg05_painted_cad.usdc")
    layer.TransferContent(original.GetRootLayer())
    stage = Usd.Stage.Open(layer)
    root = original.GetDefaultPrim()
    if root.GetAttribute("smartPort:rtg05Livery").Get():
        # Previously published CAD layers already contain face subsets and UVs.
        # Refresh the shared look so their mesh-local material aliases update too.
        apply_daylight_finishes(stage)
        if not root.GetAttribute("smartPort:rtgServiceDetails").Get():
            author_service_details(stage)
        return stage
    cfg = root.GetChild(root.GetName()).GetChild("tn__aaa0ab9")
    looks = author_palette(stage, root)
    apply_daylight_finishes(stage)
    stage.GetDefaultPrim().CreateAttribute("smartPort:rtg05Livery", Sdf.ValueTypeNames.Bool).Set(True)
    visited = set()
    cache = UsdGeom.XformCache()
    for part in cfg.GetChildren():
        assembly = part.GetDisplayName()
        if assembly.startswith(("普通重箱区", "集装箱大卡车")):
            continue
        for prim in Usd.PrimRange(part, Usd.TraverseInstanceProxies()):
            if not prim.IsA(UsdGeom.Mesh):
                continue
            # Bind on the defining CAD prototype so repeated parts remain instances.
            path = prim.GetPrimStack()[0].path
            if path in visited:
                continue
            visited.add(path)
            target = stage.GetPrimAtPath(path)
            mesh = UsdGeom.Mesh(prim)
            def bind(surface, role):
                # A relationship leaving a nested prototype or relocated hoist part
                # cannot compose. This local alias follows its mesh through either arc.
                alias_path = path.AppendPath("RTG05Looks/" + role)
                alias = stage.GetPrimAtPath(alias_path)
                if not alias:
                    alias = UsdShade.Material.Define(stage, alias_path).GetPrim()
                    alias.GetReferences().AddInternalReference(looks.AppendChild(role))
                UsdShade.MaterialBindingAPI.Apply(surface).Bind(UsdShade.Material(alias))
            if assembly.startswith(("外四RTG龙门架","小车架","大车行走")):
                points, faces, patches = surface_faces(mesh)
                xf = cache.GetLocalToWorldTransform(prim)
                world = [xf.Transform(Gf.Vec3d(p)) for p in points]
                groups = defaultdict(list)
                for patch in patches:
                    verts = {i for f in patch for i in faces[f]}
                    lo = [min(world[i][a] for i in verts) for a in range(3)]
                    hi = [max(world[i][a] for i in verts) for a in range(3)]
                    role = patch_material(assembly, prim.GetName(), lo, hi)
                    groups[role].extend(patch)
                bind(target, max(groups, key=lambda k: len(groups[k])))
                if len(groups) > 1:
                    api = UsdShade.MaterialBindingAPI(target)
                    for role, ids in groups.items():
                        subset = api.CreateMaterialBindSubset("Finish_"+role, sorted(ids))
                        bind(subset.GetPrim(), role)
                    api.SetMaterialBindSubsetsFamilyType(UsdGeom.Tokens.partition)
            else:
                mat = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()[0]
                bind(target, small_part(assembly, prim, mat.GetPrim().GetName() if mat else ""))
                for subset in UsdShade.MaterialBindingAPI(prim).GetMaterialBindSubsets():
                    ss = stage.GetPrimAtPath(subset.GetPrim().GetPrimStack()[0].path)
                    bind(ss, small_part(assembly, prim, subset.GetPrim().GetName()))
            finish_uvs(mesh, target)
    author_service_details(stage)
    return stage

