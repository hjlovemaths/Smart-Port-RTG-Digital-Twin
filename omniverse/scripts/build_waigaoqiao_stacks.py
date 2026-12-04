"""Place the project's container models on the fitted Waigaoqiao bay grid."""

from math import atan2, degrees, floor, hypot
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

from large_vessel_layout import LAYER as MODEL_LIBRARY, SHIP
from ship_yard_container_models import PAINTS
from yard_inventory_loader import container_length_for_size, row_centers_x


SCENES = Path(__file__).resolve().parents[1] / "scenes"
ROOT = "/World/WaigaoqiaoStacks"
GROUND = "/World/WaigaoqiaoGround"
CUBE_POINTS = ((-1,-1,-1), (1,-1,-1), (1,1,-1), (-1,1,-1),
               (-1,-1,1), (1,-1,1), (1,1,1), (-1,1,1))
CUBE_FACES = (3,2,1,0, 4,5,6,7, 0,1,5,4, 1,2,6,5, 2,3,7,6, 3,0,4,7)


def mesh_prototype(stage, sample, path, feet):
    """Batch the original painted body, corrugation, fittings and roof in one draw mesh."""
    points, counts, indices, colors = [], [], [], []
    cache = UsdGeom.XformCache()
    for part in Usd.PrimRange.AllPrims(sample):
        if not part.IsA(UsdGeom.Gprim):
            continue
        matrix, _ = cache.ComputeRelativeTransform(part, sample)
        if part.IsA(UsdGeom.Cube):
            half = UsdGeom.Cube(part).GetSizeAttr().Get() / 2
            vertices = [Gf.Vec3d(*xyz) * half for xyz in CUBE_POINTS]
            faces, corners = (4,) * 6, CUBE_FACES
        else:
            mesh = UsdGeom.Mesh(part)
            vertices = mesh.GetPointsAttr().Get()
            faces = mesh.GetFaceVertexCountsAttr().Get()
            corners = mesh.GetFaceVertexIndicesAttr().Get()
        color = UsdGeom.Gprim(part).GetDisplayColorAttr().Get()
        if color:
            paint = color[0]
        else:
            material, _ = UsdShade.MaterialBindingAPI(part).ComputeBoundMaterial()
            shader, _, _ = material.ComputeSurfaceSource()
            paint = shader.GetInput("diffuseColor").Get()
        indices.extend(len(points) + i for i in corners)
        points.extend(matrix.Transform(Gf.Vec3d(p)) for p in vertices)
        counts.extend(faces)
        colors.extend([paint] * len(faces))

    low, high = (Gf.Vec3d(*(op(axis) for axis in zip(*points))) for op in (min, max))
    middle, size = (low + high) / 2, high - low
    # Native doors extend beyond the nominal body. Fit the entire model in its cell.
    length = container_length_for_size(feet)
    vertices = Vt.Vec3fArray([(p[0] - middle[0], (p[1] - middle[1]) * length / size[1],
                                p[2] - low[2]) for p in points])
    mesh = UsdGeom.Mesh.Define(stage, path)
    mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
    mesh.CreatePointsAttr(vertices)
    mesh.CreateFaceVertexCountsAttr(counts)
    mesh.CreateFaceVertexIndicesAttr(indices)
    mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(vertices))
    mesh.CreateDisplayColorPrimvar(UsdGeom.Tokens.uniform).Set(Vt.Vec3fArray(colors))
    return size[0], length, size[2]


def mesh_faces(mesh):
    points = mesh.GetPointsAttr().Get()
    corners = mesh.GetFaceVertexIndicesAttr().Get()
    offset = 0
    for count in mesh.GetFaceVertexCountsAttr().Get():
        yield [points[corners[i]] for i in range(offset, offset + count)]
        offset += count


def bounds(points):
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def grid_cells(box):
    for x in range(floor(box[0] / 32), floor(box[2] / 32) + 1):
        for y in range(floor(box[1] / 32), floor(box[3] / 32) + 1):
            yield x, y


def overlaps(a, b):
    return a[2] >= b[0] and b[2] >= a[0] and a[3] >= b[1] and b[3] >= a[1]


class PolygonIndex:
    def __init__(self):
        self.polygons = []
        self.cells = {}

    def add(self, ring):
        box = bounds(ring)
        index = len(self.polygons)
        self.polygons.append((box, ring))
        for cell in grid_cells(box):
            self.cells.setdefault(cell, []).append(index)

    def near(self, box):
        indices = {i for cell in grid_cells(box) for i in self.cells.get(cell, ())}
        return [self.polygons[i][1] for i in indices if overlaps(self.polygons[i][0], box)]


def intersects(rect, faces):
    """Polygon/rectangle intersection in yard coordinates, including full containment."""
    left, bottom, right, top = rect
    for box, ring in faces:
        if not overlaps(rect, box):
            continue
        inside = False
        ax, ay = ring[-1]
        for bx, by in ring:
            if left <= bx <= right and bottom <= by <= top:
                return True
            for x in (left, right):
                if (ax < x) != (bx < x):
                    y = ay + (by - ay) * (x - ax) / (bx - ax)
                    if bottom <= y <= top:
                        return True
            for y in (bottom, top):
                if (ay < y) != (by < y):
                    x = ax + (bx - ax) * (y - ay) / (by - ay)
                    if left <= x <= right:
                        return True
                    if y == bottom and x > left:
                        inside = not inside
            ax, ay = bx, by
        if inside:
            return True
    return False


def fill_yard(stage, yard, yard_index, roads, occupied, prototypes, sizes):
    grid = UsdGeom.Mesh(yard.GetChild("OddBays"))
    numbers = list(grid.GetPrim().GetAttribute("iecs:bayNumbers").Get())
    faces = list(mesh_faces(grid))
    if len(faces) != len(numbers):
        raise ValueError(f"{yard.GetPath()} has inconsistent bay geometry and numbers")
    centers = [(sum(p[0] for p in face) / len(face), sum(p[1] for p in face) / len(face))
               for face in faces]
    pad = next(mesh_faces(UsdGeom.Mesh(yard.GetChild("Pad"))))
    floor_z = pad[0][2]
    dx, dy = centers[-1][0] - centers[0][0], centers[-1][1] - centers[0][1]
    distance = hypot(dx, dy)
    dx, dy = dx / distance, dy / distance
    cx, cy = ((a + b) / 2 for a, b in zip(centers[0], centers[-1]))

    def local(p):
        east, north = p[0] - cx, p[1] - cy
        return dy * east - dx * north, dx * east + dy * north

    world_bounds = bounds([(p[0], p[1]) for p in pad])

    def nearby_faces(index):
        rings = [list(map(local, ring)) for ring in index.near(world_bounds)]
        return [(bounds(ring), ring) for ring in rings]

    road_faces = nearby_faces(roads)
    neighbor_stacks = nearby_faces(occupied)
    pad_ring = list(map(local, pad))
    pad_edges = list(zip(pad_ring, pad_ring[1:] + pad_ring[:1]))
    ys = [local(p)[1] for p in centers]
    site_rows = yard.GetAttribute("iecs:stackRowCenters").Get()
    rows = [local(p)[0] for p in site_rows] if site_rows else row_centers_x()
    if site_rows:
        floor_z = site_rows[0][2]
    positions, types, ids = [], [], []
    stack_count = road_skips = pad_skips = neighbor_skips = 0
    # Short annexes have just three or four bays and no central gantry.
    gantry_clearance = 6 if len(numbers) >= 12 else 0
    i = 1  # One empty end bay provides working clearance at each end.
    while i < len(numbers) - 1:
        # Break the runs at regular aisles and leave the central gantry working bay free.
        run = (i - 1) % 8
        if run == 7 or abs(ys[i]) < gantry_clearance:
            i += 1
            continue
        use_pair = (i + yard_index) % 3 != 0 and run < 6 and i + 1 < len(numbers) - 1
        use_pair = use_pair and numbers[i + 1] == numbers[i] + 2 and abs(ys[i + 1]) >= gantry_clearance
        feet = 40 if use_pair else 20
        y = (ys[i] + ys[i + int(use_pair)]) / 2
        bay = numbers[i] + int(use_pair)
        width, length, height = sizes[feet]
        group = (i - 1) // 8
        # Operational blocks use the authored six-row envelope. Auxiliary
        # areas without surveyed working lanes keep the sparse sample layout.
        occupied_rows = range(1, len(rows) + 1) if site_rows else range(2, 5 + (yard_index + group) % 3)
        for row in occupied_rows:
            x = rows[row - 1]
            rect = x - width / 2, y - length / 2, x + width / 2, y + length / 2
            left, bottom, right, top = rect
            corners = ((left, bottom), (right, bottom), (right, top), (left, top))
            # The surveyed pad is a counterclockwise convex polygon, including tapered ends.
            if any((bx - ax) * (py - ay) < (by - ay) * (px - ax)
                   for (ax, ay), (bx, by) in pad_edges for px, py in corners):
                pad_skips += 1
                continue
            if intersects(rect, road_faces):
                road_skips += 1
                continue
            if intersects(rect, neighbor_stacks):
                neighbor_skips += 1
                continue
            occupied.add([(cx + dy * px + dx * py, cy - dx * px + dy * py) for px, py in corners])
            tiers = 2 + ((yard_index + group + row) % 3 == 0)
            for tier in range(tiers):
                paint = (yard_index + group * 2 + row + int(tier == 2)) % len(PAINTS)
                positions.append((x, y, height * tier))
                types.append(prototypes.index((feet, PAINTS[paint])))
                ids.append(bay * 100 + row * 10 + tier + 1)
            stack_count += 1
        i += 1 + int(use_pair)

    if positions:
        inst = UsdGeom.PointInstancer.Define(stage, f"{ROOT}/{yard.GetName()}")
        inst.AddTranslateOp().Set(Gf.Vec3d(cx, cy, floor_z))
        inst.AddRotateZOp(UsdGeom.XformOp.PrecisionDouble).Set(degrees(atan2(-dx, dy)))
        paths = []
        for feet, paint in prototypes:
            name = f"C{feet}_{paint}"
            prim = stage.DefinePrim(inst.GetPath().AppendChild(name), "Mesh")
            prim.GetReferences().AddInternalReference(f"{ROOT}/Models/{name}")
            paths.append(prim.GetPath())
        inst.CreatePrototypesRel().SetTargets(paths)
        inst.CreatePositionsAttr(Vt.Vec3fArray(positions))
        inst.CreateProtoIndicesAttr(Vt.IntArray(types))
        inst.CreateIdsAttr(Vt.Int64Array(ids))
        # Site coordinates are encoded as bay * 100 + row * 10 + tier.
        extent = inst.ComputeExtentAtTime(Usd.TimeCode.Default(), Usd.TimeCode.Default())
        inst.CreateExtentAttr(extent)
    return len(positions), stack_count, road_skips, pad_skips, neighbor_skips


def build(output, ground_path=None):
    output = Path(output)
    path = Path(ground_path) if ground_path else output.with_name("waigaoqiao_ground.usdc")
    ground = Usd.Stage.Open(str(path))
    library = Usd.Stage.Open(str(MODEL_LIBRARY))
    stage = Usd.Stage.CreateInMemory()
    stage.SetDefaultPrim(UsdGeom.Xform.Define(stage, "/World").GetPrim())
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    root = UsdGeom.Xform.Define(stage, ROOT).GetPrim()
    root.CreateAttribute("iecs:inventorySource", Sdf.ValueTypeNames.Token).Set("simulated")
    stage.CreateClassPrim(ROOT + "/Models")
    prototypes = [(feet, paint) for feet in (20, 40) for paint in PAINTS]
    sizes = {}
    for feet, paint in prototypes:
        name = f"C{feet}_{paint}"
        source = library.GetPrimAtPath(f"{SHIP}/YardContainerPrototypes/{name}")
        sizes[feet] = mesh_prototype(stage, source, f"{ROOT}/Models/{name}", feet)
    roads = PolygonIndex()
    for prim in ground.GetPrimAtPath(GROUND + "/Roads").GetChildren():
        for face in mesh_faces(UsdGeom.Mesh(prim)):
            roads.add([(p[0], p[1]) for p in face])
    occupied = PolygonIndex()
    stats = dict(yards=0, stacks=0, containers=0, road_skips=0, pad_skips=0, neighbor_skips=0)
    yards = ground.GetPrimAtPath(GROUND + "/FittedBays").GetChildren()
    calibrated_yards = [yard for yard in yards if yard.GetAttribute("iecs:stackRowCenters").Get()]
    if calibrated_yards:
        yards = calibrated_yards
    for index, yard in enumerate(sorted(yards, key=lambda prim: prim.GetName())):
        count, stacks, road_skips, pad_skips, neighbor_skips = fill_yard(stage, yard, index, roads,
                                                                        occupied, prototypes, sizes)
        stats["yards"] += int(bool(count))
        stats["stacks"] += stacks
        stats["containers"] += count
        stats["road_skips"] += road_skips
        stats["pad_skips"] += pad_skips
        stats["neighbor_skips"] += neighbor_skips
    stage.GetRootLayer().customLayerData = stats
    if not stats["containers"] or not stage.GetRootLayer().Export(str(output)):
        raise RuntimeError(f"Failed to build Waigaoqiao stacks at {output}")
    return stats


if __name__ == "__main__":
    print(build(SCENES / "waigaoqiao_stacks.usdc"))
