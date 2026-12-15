"""Build the visual waterfront layer for waisi.usda (OpenUSD, NumPy and Pillow).

The apron perimeter, rail and water level come from the site. Fittings and
station numbers are illustrative. Nothing here drives the ship or STS rigs.
"""

from collections import defaultdict
from math import cos, degrees, pi, sin, tau
from pathlib import Path

import numpy as np
from PIL import Image
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

from build_waigaoqiao_ground import QUAY_ANGLE, quay_coordinates, rgb
from build_waigaoqiao_parking import paint
from waigaoqiao_pavement_font import lettering

SCENES = Path(__file__).resolve().parents[1] / "scenes"
# Read the as-exported site, so a rebuild never needs to open its own output.
BASE = SCENES.parents[1] / "outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda"
OUTPUT = SCENES / "waisi_quay_detail.usdc"
ROOT = "/World/WaisiQuayDetail"
WALL = "/World/MainlineQuay/WGQ_Quay_Wall"
LOOKS = {
    # sRGB base, surface roughness, metallic
    "Rubber": ("222525", .85, 0.),
    "Facing": ("363D40", .61, 0.),
    "Iron": ("424849", .59, .56),
    "Galvanized": ("92928B", .48, .64),
    "Ochre": ("D8A03B", .66, .06),
    "Paint": ("E0DED0", .72, 0.),
    "Orange": ("D95B25", .64, 0.),
}


def survey(site):
    """Find the three connected waterside edges in the exported apron."""
    cache = UsdGeom.XformCache()

    def points(path):
        p = site.GetPrimAtPath(path)
        matrix = cache.GetLocalToWorldTransform(p)
        return [(*quay_coordinates(xy[:2]), xy[2]) for point in p.GetAttribute("points").Get()
                for xy in (matrix.Transform(Gf.Vec3d(point)),)]

    rail = max(y for x, y, z in points("/World/WaigaoqiaoProjectRails"))
    top = sorted((x, y, z) for x, y, z in points("/World/MainlineQuay") if y > rail and z >= 0)
    xs, ys, zs = np.array(top).T
    water = points("/World/Water")[0][2]
    if (len(xs) != 4 or abs(xs[-1] - xs[0] - 1469) > .1
            or min(ys) - rail < 3.4 or abs(water + 5.4) > .05):
        raise ValueError("Recheck quay fittings against the site perimeter, rail and water level")
    return xs, ys, max(zs), water


def wall_finish(stage, folder, water):
    """Keep the apron UVs. The Blender wall uses V = Z / 12 m, wrapping at deck height."""
    rng = np.random.default_rng(721)
    n = 1024
    # Bake the upper half of the repeat tile, plus padding on both sides for mipmaps.
    depth = (np.arange(n)[:, None] + .5) * (12 / n)
    depth = np.where(depth > 9, depth - 12, depth)

    def noise(w, h):
        grid = rng.standard_normal((h, w), dtype=np.float32)
        # Cyclic interpolation along the wall, so even the broad stains tile cleanly.
        padded = np.tile(grid, (1, 3))
        return np.asarray(Image.fromarray(padded).resize((3*n, n), Image.Resampling.BICUBIC))[:, n:2*n]

    grain = noise(n, n)
    wear = noise(85, 78)
    patches = noise(9, 12)
    runoff = noise(160, 4) + .6 * noise(44, 3)
    wash = np.maximum(0, runoff - .85) * np.clip(1.1 - depth / 4 + .13 * patches, 0, 1)
    level = depth + water + .09 * noise(12, 3) + .044 * wear + .022 * grain
    wet = np.clip((level + 1.42) * 1.9, 0, 1)
    algae = np.clip((level + .65) * 3.3 + .19 * patches, 0, 1)
    salt = np.exp(-((level + 1.45) / .077) ** 2)
    # Panel joints, old concrete lift lines and irregular exposed aggregate.
    x = np.arange(n)[None, :]
    joints = ((x + 121) % 512 < 2) | ((depth % 1.54) < .021)
    base = 138 + 6*patches + 5*wear + 7*grain - 24*joints - 7*runoff + 17*salt
    color = (base[..., None] + [3, 1, -6] - wash[..., None] * [5, 18, 22]
             - wet[..., None] * [40, 39, 36] - algae[..., None] * [33, 24, 32])
    roughness = 212 - 88*wet + 7*grain + 8*wear
    material = paint(stage, ROOT + "/Looks/TidalConcrete", "88857E")
    shader = UsdShade.Shader.Get(stage, material.GetPath().AppendChild("PreviewSurface"))
    reader = UsdShade.Shader.Define(stage, material.GetPath().AppendChild("UV"))
    reader.CreateIdAttr("UsdPrimvarReader_float2")
    reader.CreateInput("varname", Sdf.ValueTypeNames.String).Set("st")
    st = reader.CreateOutput("result", Sdf.ValueTypeNames.Float2)
    for channel, data, space, output in (
        ("diffuseColor", color, "sRGB", "rgb"), ("roughness", roughness, "raw", "r")
    ):
        name = f"waisi_wall_{channel}.jpg"
        Image.fromarray(np.clip(data, 0, 255).astype(np.uint8)).save(folder / name, quality=92)
        texture = UsdShade.Shader.Define(stage, material.GetPath().AppendChild(channel))
        texture.CreateIdAttr("UsdUVTexture")
        texture.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(Sdf.AssetPath("./" + name))
        texture.CreateInput("sourceColorSpace", Sdf.ValueTypeNames.Token).Set(space)
        for axis in ("S", "T"):
            texture.CreateInput("wrap" + axis, Sdf.ValueTypeNames.Token).Set("repeat")
        texture.CreateInput("st", Sdf.ValueTypeNames.Float2).ConnectToSource(st)
        kind = Sdf.ValueTypeNames.Float3 if output == "rgb" else Sdf.ValueTypeNames.Float
        shader.GetInput(channel).ConnectToSource(texture.CreateOutput(output, kind))
    # The source material is also used on dozens of unrelated yard decks.
    UsdShade.MaterialBindingAPI.Apply(stage.OverridePrim(WALL)).Bind(material)


class Parts:
    """Batch each prototype's solids by finish, in local quay metres (+Y outboard)."""

    def __init__(self):
        self.batches = defaultdict(lambda: ([], []))

    def loft(self, finish, sections):
        points, faces = self.batches[finish]
        start = len(points)
        n = len(sections[0])
        faces.append(list(reversed(range(start, start + n))))
        for i, section in enumerate(sections):
            base = len(points)
            points.extend(section)
            if i:
                for k in range(n):
                    a, b = base + k, base + (k + 1) % n
                    faces.append((a-n, b-n, b, a))
        faces.append(list(range(base, base + n)))

    def box(self, finish, center, size, bevel=0.):
        x, y, z = center
        w, d, h = (v/2 for v in size)
        b = bevel
        profile = [(-w, -d), (w, -d), (w, d), (-w, d)]
        if b:
            profile = [(-w+b, -d), (w-b, -d), (w, -d+b), (w, d-b),
                       (w-b, d), (-w+b, d), (-w, d-b), (-w, -d+b)]
        self.loft(finish, [[(x+u, y+v, height) for u, v in profile] for height in (z-h, z+h)])

    def turned(self, finish, center, profile, sides=16, axis=2):
        # Cyclic permutation keeps the winding for all three axes.
        sections = []
        for height, radius in profile:
            ring = []
            for i in range(sides):
                angle = tau*i/sides
                delta = (radius*cos(angle), radius*sin(angle), height)
                ring.append(tuple(center[j]+delta[(j-axis+2) % 3] for j in range(3)))
            sections.append(ring)
        self.loft(finish, sections)

    def emit(self, stage, path, root=ROOT, looks=LOOKS, *, instance_colors=False):
        UsdGeom.Xform.Define(stage, path)
        for name, (points, faces) in self.batches.items():
            mesh = UsdGeom.Mesh.Define(stage, f"{path}/{name}")
            mesh.CreatePointsAttr(points)
            mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(mesh.GetPointsAttr().Get()))
            mesh.CreateFaceVertexCountsAttr([len(f) for f in faces])
            mesh.CreateFaceVertexIndicesAttr([i for f in faces for i in f])
            mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
            color = rgb(looks[name][0])
            if instance_colors:
                # Fabric expands the fallback colour of native USD instances
                # as a uniform primvar. Provide one entry per face explicitly.
                mesh.CreateDisplayColorPrimvar(UsdGeom.Tokens.uniform).Set([color] * len(faces))
            else:
                mesh.CreateDisplayColorAttr([color])
            material = UsdShade.Material.Get(stage, root + "/Looks/" + name)
            UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(material)


def fender():
    parts = Parts()
    # Rubber cone, bolted flange and a ribbed backing plate with separate wear pads.
    hub = (0, 0, -2.58)
    parts.turned("Rubber", hub, [(-.035, 1.22), (.17, 1.22), (.22, 1.07),
                                 (1.91, .65), (2., .82), (2.13, .82)], 24, 1)
    for i in range(12):
        angle = tau*i/12
        parts.turned("Iron", (1.14*cos(angle), 0, hub[2]+1.14*sin(angle)),
                     [(.16, .053), (.23, .053)], 6, 1)
    parts.box("Iron", (0, 2.23, -2.58), (2.75, .24, 4.36), .1)
    for x in (-.91, 0, .91):
        parts.box("Iron", (x, 2.07, -2.58), (.14, .13, 4.1))
        for z in (-4.02, -2.58, -1.14):
            parts.box("Facing", (x, 2.44, z), (.88, .18, 1.405), .055)
            for u in (x-.32, x+.32):
                for v in (z-.55, z+.55):
                    parts.turned("Rubber", (u, 0, v), [(2.529, .043), (2.535, .043)], 8, 1)
    # Short alternating bands above each contact area leave the apron edge open.
    for i in range(6):
        parts.box("Ochre" if i % 2 else "Iron", ((i-2.5)*.47, -.11, -.042), (.47, .27, .13))
    return parts


def bollard():
    parts = Parts()
    parts.box("Iron", (0, -.87, .065), (1.68, .94, .13), .11)
    for x in (-.39, .39):
        parts.turned("Ochre", (x, -.87, 0), [(.13, .315), (.19, .315), (.26, .242),
                    (.68, .215), (.73, .305), (.82, .305), (.845, .264)], 20)
    for x in (-.69, 0, .69):
        for y in (-1.2, -.54):
            parts.turned("Galvanized", (x, y, 0), [(.13, .048), (.185, .048)], 6)
    parts.box("Iron", (0, .015, -.61), (1.22, .05, .83))
    return parts


def rescue_station():
    parts = Parts()
    # A clear landing between the rails, with the lowest step under the water.
    for x in (-.31, .31):
        parts.box("Ochre", (x, .235, -2.43), (.071, .085, 6.5))
        parts.box("Ochre", (x, -.095, .79), (.071, .66, .06))
        parts.box("Ochre", (x, -.4, .38), (.071, .07, .76))
        for z in (-.4, -2.8, -5.2):
            parts.box("Iron", (x, .095, z), (.105, .21, .095))
    for n in range(19):
        parts.turned("Galvanized", (0, .235, -.2-.30*n), [(-.31, .024), (.31, .024)], 8, 0)
    parts.box("Iron", (1.33, -.69, .055), (.35, .35, .11))
    parts.box("Galvanized", (1.33, -.69, .74), (.085, .085, 1.48))
    parts.box("Iron", (1.33, -.64, 1.31), (.71, .19, .067))
    # Four retroreflective bands around an orange lifebuoy.
    angles = [i*pi/4 + (.24 if i % 2 else -.24) for i in range(9)]
    for i in range(8):
        section = []
        for a in np.linspace(angles[i], angles[i+1], 3 if i % 2 else 9):
            section.append([(1.33 + (.312+.072*cos(t))*cos(a), -.523+.072*sin(t),
                             1.13 + (.312+.072*cos(t))*sin(a)) for t in (tau*k/10 for k in range(10))])
        parts.loft("Paint" if i % 2 else "Orange", section)
    return parts


def build(output=OUTPUT):
    output = Path(output)
    site = Usd.Stage.Open(str(BASE), Usd.Stage.LoadNone)
    xs, ys, deck, water = survey(site)
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    root = UsdGeom.Xform.Define(stage, ROOT)
    root.AddRotateZOp(UsdGeom.XformOp.PrecisionDouble).Set(degrees(QUAY_ANGLE))
    root.GetPrim().SetDocumentation("Illustrative quay fittings. Stations are local to this visual layer.")
    create_looks(stage, ROOT, LOOKS)
    wall_finish(stage, output.parent, water)

    def place(name, parts, stations):
        make_instances(stage, ROOT + "/" + name, parts,
                       [(x, float(np.interp(x, xs, ys)), deck) for x in stations], ROOT, LOOKS)

    first = round(xs[0]) + 11
    last = round(xs[-1]) - 6
    place("Fenders", fender(), range(first, last, 20))
    place("RescueStations", rescue_station(), range(first+10, last, 60))
    posts = range(first+5, last, 40)
    place("Bollards", bollard(), posts)
    labels = Parts()
    points, faces = labels.batches["Paint"]
    for i, x in enumerate(posts, 1):
        y = float(np.interp(x, xs, ys))
        for face in lettering(f"{i:02}", .55):
            faces.append(list(range(len(points), len(points)+4)))
            points.extend((x-u, y+.049, deck+v-.61) for u, v in face)
    labels.emit(stage, ROOT + "/StationNumbers")
    if not stage.GetRootLayer().Export(str(output)):
        raise OSError(output)


def create_looks(stage, root, looks):
    UsdGeom.Scope.Define(stage, root + "/Looks")
    for name, (color, roughness, metallic) in looks.items():
        path = root + "/Looks/" + name
        paint(stage, path, color)
        shader = UsdShade.Shader.Get(stage, path + "/PreviewSurface")
        shader.GetInput("roughness").Set(roughness)
        shader.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(metallic)


def make_instances(stage, path, parts, positions, root, looks):
    inst = UsdGeom.PointInstancer.Define(stage, path)
    prototype = path + "/Prototype"
    parts.emit(stage, prototype, root, looks)
    inst.CreatePrototypesRel().SetTargets([prototype])
    inst.CreatePositionsAttr(positions)
    inst.CreateProtoIndicesAttr([0] * len(positions))
    inst.CreateExtentAttr(inst.ComputeExtentAtTime(Usd.TimeCode.Default(), Usd.TimeCode.Default()))


if __name__ == "__main__":
    build()
