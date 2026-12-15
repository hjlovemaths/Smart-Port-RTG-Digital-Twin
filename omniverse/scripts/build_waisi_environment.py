"""Build the Waisi shoreline, hinterland and finishes in the surveyed quay frame.

The embankment follows the as-exported connector decks. Landscaping and all
buildings beyond the survey are visual context only, in metres, with no physics.
"""

from math import cos, degrees, pi, sin, tau
from pathlib import Path
from random import Random

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

from build_waigaoqiao_ground import LAND_OUTLINE, QUAY_ANGLE, quay_coordinates, rgb
from build_waigaoqiao_parking import paint
from build_waigaoqiao_reference_facilities import cap_faces
from waigaoqiao_reference_landside import DetailBatch
from waisi_logistics_park import logistics_park
from waisi_surfaces import apply_surfaces, natural_material


PROJECT = Path(__file__).resolve().parents[2]
BASE = PROJECT / "outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda"
OUTPUT = PROJECT / "omniverse/scenes/waisi_environment.usdc"
ROOT = "/World/WaisiEnvironment"


def mesh(stage, path, points, faces):
    obj = UsdGeom.Mesh.Define(stage, path)
    vertices = Vt.Vec3fArray(points)
    obj.CreatePointsAttr(vertices)
    obj.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(vertices))
    obj.CreateFaceVertexCountsAttr([len(f) for f in faces])
    obj.CreateFaceVertexIndicesAttr([v for f in faces for v in f])
    obj.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
    return obj


def write_batch(stage, name, batch):
    """One mesh per paint per zone, not per dock door or rooftop feature."""
    UsdGeom.Xform.Define(stage, ROOT + "/" + name)
    for color, (points, faces) in sorted(batch.geometry.items()):
        key = color.lstrip("#")
        obj = mesh(stage, f"{ROOT}/{name}/M{key}", points, faces)
        obj.CreateDisplayColorAttr([rgb(key)])
        path = f"{ROOT}/Looks/M{key}"
        material = UsdShade.Material.Get(stage, path) or paint(stage, path, key)
        UsdShade.MaterialBindingAPI.Apply(obj.GetPrim()).Bind(material)


def broadleaf(stage, path, rng, color, root=ROOT):
    """Uneven crowns with shaded lower foliage. Each species is shared across the site."""
    UsdGeom.Xform.Define(stage, path)
    points, faces = [], []
    for i in range(7):
        a = tau * i / 7
        points.extend([(r * cos(a), r * sin(a), z) for r, z in ((.17, -.15), (.09, 5.2))])
        j, k = 2 * i, 2 * ((i + 1) % 7)
        faces.append((j, k, k+1, j+1))
    trunk = mesh(stage, path + "/Trunk", points, faces)
    trunk.CreateDisplayColorAttr([rgb("574F41")])
    points, faces, normals, uvs = [], [], [], []

    # Main crown, lower limbs and the smaller branch tips on the skyline.
    lobes = [(0., 0., 5.75, 2.52, 3.6)]
    for i in range(20):
        a = i * 2.4
        h = 4.1 + i * .24
        d = (2.3 if i < 12 else 1.55) * rng.uniform(.74, 1.23)
        lobes.append((d*cos(a), d*sin(a), h, rng.uniform(1, 1.74), rng.uniform(1.32, 2.1)))
    for x, y, z, radius, height in lobes:
        start = len(points)
        points.extend([(x, y, z-height), (x, y, z+height)])
        normals.extend([(0, 0, -1), (0, 0, 1)])
        n = 7
        for j in range(3):
            for i in range(n):
                a = tau * (i + .5 * (j % 2)) / n
                r = radius * (.74 if j != 1 else 1.) * rng.uniform(.78, 1.23)
                points.append((x + r*cos(a), y + r*sin(a), z + height * (.56*(j-1) + rng.uniform(-.17, .17))))
                normals.append(Gf.Vec3f(cos(a), sin(a), .92*(j-1)).GetNormalized())
        # Oblique projection keeps leaf clusters small and varies their direction across the crown.
        phase = rng.uniform(0, tau)
        for px, py, pz in points[start:]:
            uvs.append(((px*cos(phase) + py*sin(phase))/5, (pz + .45*py)/5))
        for i in range(n):
            j, k = start + 2 + i, start + 2 + (i+1) % n
            faces.extend([(start, k, j), (j+2*n, k+2*n, start+1)])
            for band in range(2):
                a, b = j + band*n, k + band*n
                faces.extend([(a, b, b+n), (a, b+n, a+n)])
    obj = mesh(stage, path + "/Crown", points, faces)
    obj.CreateNormalsAttr(normals)
    obj.SetNormalsInterpolation(UsdGeom.Tokens.vertex)
    obj.CreateDisplayColorAttr([rgb(color)])
    UsdGeom.PrimvarsAPI(obj).CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray, "vertex").Set(uvs)
    tint = Gf.CompDiv(rgb(color), rgb("4B6340"))
    mat = natural_material(stage, root + "/Looks/Foliage_" + color, "Leaves", tint)
    UsdShade.MaterialBindingAPI.Apply(obj.GetPrim()).Bind(mat)


def trees(stage, locations, root=ROOT):
    rng = Random(733)
    inst = UsdGeom.PointInstancer.Define(stage, root + "/Shelterbelts")
    palette = ("476442", "5A713F", "486049", "657742", "38563B", "6E804B", "486348")
    for i, color in enumerate(palette):
        path = f"{inst.GetPath()}/Canopy_{i}"
        broadleaf(stage, path, rng, color, root)
        inst.CreatePrototypesRel().AddTarget(path)
    inst.CreatePositionsAttr([p[:3] for p in locations])
    inst.CreateProtoIndicesAttr([rng.randrange(len(palette)) for _ in locations])
    inst.CreateScalesAttr([(r, r, r*rng.uniform(.82, 1.23)) for *_, r in locations])
    inst.CreateOrientationsAttr([Gf.Quath(cos(a), 0, 0, sin(a))
                                 for a in (rng.random()*pi for _ in locations)])
    now = Usd.TimeCode.Default()
    inst.CreateExtentAttr(inst.ComputeExtentAtTime(now, now))


def section(ring, x):
    """Project a vertical slice through a traced perimeter, in quay-local metres."""
    return [b + (d-b)*(x-a)/(c-a) for (a, b), (c, d) in zip(ring, ring[1:] + ring[:1])
            if min(a, c) <= x < max(a, c)]


def bridge_soffits(stage):
    """RTX fan-triangulates the concave bottom caps beyond the deck perimeter.

    Mask only those underside faces and fill their exact outline with triangles.
    Keep all surveyed vertices, road triangles and subset indices unchanged.
    """
    batch, outlines = DetailBatch(), {}
    for prim in stage.GetPrimAtPath("/World").GetChildren():
        if not prim.GetName().startswith(("Bridge_", "Connector_")):
            continue
        deck = UsdGeom.Mesh(prim)
        count = deck.GetFaceVertexCountsAttr().Get()[0]
        verts = deck.GetPointsAttr().Get()
        ring = [verts[i] for i in reversed(deck.GetFaceVertexIndicesAttr().Get()[:count])]
        if count < 5 or any(pt[2] > -1 for pt in ring):
            raise ValueError(f"Unexpected soffit on {prim.GetPath()}")
        xy = [quay_coordinates(p[:2]) for p in ring]
        outlines[prim.GetName()] = xy
        batch.faces("86867E", [(*p, ring[0][2]) for p in xy], [face[::-1] for face in cap_faces(xy)])
        deck.GetHoleIndicesAttr().Set([0])
    write_batch(stage, "Soffits", batch)
    return outlines


def banks(stage, locations, outlines):
    rng = Random(301)
    bank = DetailBatch()
    points, faces, uvs = [], [], []
    inland = stage.GetPrimAtPath("/World/WGQ_Inland_Background")
    edge = [quay_coordinates(pt[:2]) for pt in inland.GetAttribute("points").Get()]
    west = sorted((x, y) for x, y in edge if x < -940 and y > 180)
    east = sorted((x, y) for x, y in edge if x > 660 and y > 180)
    # Station intervals leave the flared intersections at each end free of trunks.
    limits = (("1000000511510014122", -519, -211), ("1000000447670416123", -185, 122),
              ("1000000599690749122", 149, 453), ("1000000839780906112", 484, 752))
    for key, start, end in limits:
        ring = outlines["Connector_" + key]
        prev = None
        for x in range(start, end+1):
            span = section(ring, x)
            low, high = min(span), max(span)
            if x < 664:
                shore = max(section(LAND_OUTLINE, x))
            else:
                a, b, c, d = next((*p, *q) for p, q in zip(east, east[1:]) if p[0] <= x+.01 < q[0])
                shore = b + (d-b)*(x-a)/(c-a)
            # Tuck the bank below the paved deck, extend through the connector shoulder,
            # then drop riprap into the water. Do not overlay the surveyed road.
            outside = high + 2
            row = [(x, min(shore-.5, low-1), -.065), (x, outside, -.065)]
            for j in range(1, 9):
                row.append((x, outside + j*.93 + rng.uniform(-.14, .14),
                            -.07 - j*.76 + rng.uniform(-.21, .21)))
            base = len(points)
            points.extend(row[1:])
            uvs.extend([(x/18, .98 - j*.12) for j in range(9)])
            if prev:
                bank.faces("707951", [prev[0], row[0], row[1], prev[1]], [(0, 1, 2, 3)])
                for j in range(base, base+8):
                    faces.extend([(j-9, j, j+1), (j-9, j+1, j-8)])
            if x in (start, end):
                base = [row[0], *row[1:], (x, row[0][1], -6.3)]
                bank.faces("77776D", base, [tuple(range(len(base))) if x == start
                                          else tuple(reversed(range(len(base))))])
            prev = row
            if start+11 < x < end-11 and x % 4 == 0:
                y = shore + rng.uniform(4.8, 9)
                while y < low-6:
                    r = rng.uniform(.46, 1.18)
                    if rng.random() > .14:
                        locations.append((x + rng.uniform(-1.4, 1.4), y, -.065, r))
                    y += rng.uniform(3.5, 6.2)
                if low-shore > 15 and rng.random() < .8:
                    locations.append((x, low-3.2, -.065, rng.uniform(.17, .39)))
    write_batch(stage, "Revetments", bank)
    # The exported inland background stops at -0.6 m. Close the gap down to
    # the water on each side, extending the same stone finish past the terminal.
    for chain in (west, east):
        for (x1, y1), (x2, y2) in zip(chain, chain[1:]):
            k = len(points)
            points.extend([(x1, y1, -.6), (x2, y2, -.6), (x2, y2+6, -6), (x1, y1+6, -6)])
            uvs.extend([(x1/18, .98), (x2/18, .98), (x2/18, .02), (x1/18, .02)])
            faces.append((k, k+1, k+2, k+3))
    obj = mesh(stage, ROOT + "/Revetments/Riprap", points, faces)
    UsdGeom.PrimvarsAPI(obj).CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray, "vertex").Set(uvs)
    rock = natural_material(stage, ROOT + "/Looks/Riprap", "Stone")
    UsdShade.MaterialBindingAPI.Apply(obj.GetPrim()).Bind(rock)


def build():
    stage = Usd.Stage.Open(str(BASE), Usd.Stage.LoadNone)
    layer = Sdf.Layer.CreateAnonymous(OUTPUT.name)
    stage.GetSessionLayer().subLayerPaths.insert(0, layer.identifier)
    with Usd.EditContext(stage, layer):
        root = UsdGeom.Xform.Define(stage, ROOT)
        root.AddRotateZOp(UsdGeom.XformOp.PrecisionDouble).Set(degrees(QUAY_ANGLE))
        root.GetPrim().SetDocumentation("Illustrative landscape outside the operational survey. No dispatch geometry.")
        UsdGeom.Scope.Define(stage, ROOT + "/Looks")
        locations = []
        outlines = bridge_soffits(stage)
        banks(stage, locations, outlines)
        district = DetailBatch()
        logistics_park(district, locations)
        write_batch(stage, "LogisticsPark", district)
        trees(stage, locations)
        apply_surfaces(stage, OUTPUT.with_suffix(""))
    if not layer.Export(str(OUTPUT)):
        raise OSError(OUTPUT)
    print(f"Built {OUTPUT.name} with {len(locations)} instanced trees")


if __name__ == "__main__":
    build()
