"""Populate the Kit export with survey-aligned Smart Port yard boxes and berthed ships."""
from math import atan2, degrees
from random import Random

from pxr import Gf, Sdf, Usd, UsdGeom, Vt

from build_waigaoqiao_ground import QUAY_ANGLE, east_north, quay_coordinates
from build_waigaoqiao_survey_scale import install_container_castings
from large_vessel_details import deck_height
from large_vessel_layout import DECK_TIERS, DECK_Z, HOLD_TIERS, LAYER, SHIP
from ship_yard_container_models import PAINTS
from waigaoqiao_sts_operations import BERTH_LOCALS, SHIP_TRANSFER_Z
from waigaoqiao_survey_spreader import CONTAINER_LENGTH, add_top_corner_castings

ROOT = "/World/PortPopulation"
MODELS = ROOT + "/Models"
WIDTH, HEIGHT = 2.438, 2.591
SHIP_ROW_PITCH = 2.55
SHIP_STACK_CLEARANCE = .35


def fit_box_corners(stage, mesh, feet):
    fittings = install_container_castings(stage, mesh.GetPrim(), mesh, feet, HEIGHT)
    # One prototype mesh per paint and size keeps instanced yards inexpensive.
    points, counts, indices, colors = [], [], [], []
    for part in [mesh, *(UsdGeom.Mesh(p) for p in fittings.GetAllChildren())]:
        offset = len(points)
        indices.extend(offset + i for i in part.GetFaceVertexIndicesAttr().Get())
        counts.extend(part.GetFaceVertexCountsAttr().Get())
        colors.extend(part.GetDisplayColorAttr().Get())
        points.extend(part.GetPointsAttr().Get())
    mesh.GetPointsAttr().Set(points)
    mesh.GetFaceVertexCountsAttr().Set(counts)
    mesh.GetFaceVertexIndicesAttr().Set(indices)
    mesh.GetDisplayColorAttr().Set(colors)
    mesh.GetExtentAttr().Set(UsdGeom.PointBased.ComputeExtent(mesh.GetPointsAttr().Get()))
    stage.RemovePrim(fittings.GetPath())


def create_models(stage):
    layer = stage.GetRootLayer()
    stage.CreateClassPrim(MODELS)
    stacks = Sdf.Layer.FindOrOpen(str(LAYER.with_name("waigaoqiao_stacks.usdc")))
    for feet, length in CONTAINER_LENGTH.items():
        for paint in PAINTS:
            name = f"C{feet}_{paint}"
            path = MODELS + "/" + name
            Sdf.CopySpec(stacks, "/World/WaigaoqiaoStacks/Models/" + name, layer, path)
            mesh = UsdGeom.Mesh.Get(stage, path)
            low, high = mesh.GetExtentAttr().Get()
            scale = Gf.CompDiv(Gf.Vec3f(WIDTH, length, HEIGHT), high - low)
            points = Vt.Vec3fArray([Gf.CompMult(p, scale) for p in mesh.GetPointsAttr().Get()])
            mesh.GetPointsAttr().Set(points)
            fit_box_corners(stage, mesh, feet)
    create_ship_model(stage)


def create_ship_model(stage):
    vessel = MODELS + "/Vessel"
    Sdf.CopySpec(Sdf.Layer.FindOrOpen(str(LAYER)), SHIP, stage.GetRootLayer(), vessel)
    for feet, length in CONTAINER_LENGTH.items():
        for paint in PAINTS:
            name = f"C{feet}_{paint}"
            # Ship instances have centre origins; the shared yard mesh has its origin at the floor.
            proto = stage.GetPrimAtPath(vessel + "/YardContainerPrototypes/" + name)
            proto.GetAttribute("ship:displayDimensions").Set(Gf.Vec3d(WIDTH, length, HEIGHT))
            render_path = proto.GetPath().AppendPath(proto.GetAttribute("ship:geometryPath").Get())
            stage.RemovePrim(render_path)
            cargo = UsdGeom.Mesh.Define(stage, render_path)
            cargo.GetPrim().GetReferences().AddInternalReference(MODELS + "/" + name)
            cargo.AddTranslateOp().Set(Gf.Vec3d(0, 0, -HEIGHT / 2))
    place_iso_ship_cargo(stage, vessel)


def place_iso_ship_cargo(stage, vessel):
    """Repack the copied ship manifest at ISO width and height on the existing hatches."""
    covered_bays = {}
    for hatch in stage.GetPrimAtPath(vessel + "/Hatches").GetAllChildren():
        first, second = hatch.GetAttribute("ship:bays").Get()
        covers = []
        for cover in hatch.GetAllChildren():
            if cover.GetName().startswith("Cover"):
                pose = UsdGeom.Xformable(cover).GetLocalTransformation()
                half = UsdGeom.Cube(cover).GetSizeAttr().Get() / 2
                covers.append((pose.Transform(Gf.Vec3d(-half)), pose.Transform(Gf.Vec3d(half))))
        for bay in (first, first + 1, second):
            covered_bays[bay] = covers

    active = 0
    hull = stage.GetPrimAtPath(vessel)
    model = stage.GetPrimAtPath(vessel + "/Model")
    boxes = [prim for prim in Usd.PrimRange.AllPrims(model) if prim.HasAttribute("ship:tier")]
    for prim in boxes:
        feet, bay, row, tier = (prim.GetAttribute("ship:" + key).Get() for key in ("sizeFt", "bay", "row", "tier"))
        translate = prim.GetAttribute("xformOp:translate")
        y = translate.Get()[1]
        x = (row // 2 if row % 2 == 0 else -(row + 1) // 2) * SHIP_ROW_PITCH
        length = CONTAINER_LENGTH[feet]
        if tier in HOLD_TIERS:
            # Fit the upper three ISO tiers below the cover, keeping the source hull taper.
            tier_index = (HOLD_TIERS[-1] - tier) // 2
            half_width = 10.7 + (tier - 2) / 14 * 5.4
            if bay == 2:
                half_width = min(half_width, 10.3)
            if tier_index >= 3 or abs(x) + WIDTH / 2 > half_width:
                prim.SetActive(False)
                continue
            floor = DECK_Z - .2 - (tier_index + 1) * HEIGHT
        else:
            if bay == 62:
                # Stern cargo still uses the source poop deck and its narrower rows.
                deck_floor = deck_height(y, DECK_Z) + .15
            else:
                decks = [high[2] for low, high in covered_bays[bay]
                         if low[0] <= x - WIDTH / 2 and x + WIDTH / 2 <= high[0]
                         and low[1] <= y - length / 2 and y + length / 2 <= high[1]]
                if not decks:
                    prim.SetActive(False)
                    continue
                deck_floor = max(decks)
            floor = deck_floor + (tier - DECK_TIERS[0]) // 2 * HEIGHT
            pin_clearance = SHIP_TRANSFER_Z - HEIGHT - SHIP_STACK_CLEARANCE
            obstructs_handoff = any(abs(x - bx) < WIDTH + .05 and
                                    abs(y - by) < (length + CONTAINER_LENGTH[40]) / 2 + .05
                                    for bx, by, _ in BERTH_LOCALS)
            if floor + HEIGHT > pin_clearance or obstructs_handoff:
                prim.SetActive(False)
                continue
        translate.Set(Gf.Vec3d(x, y, floor + HEIGHT / 2))
        active += 1
    hull.GetAttribute("ship:containerCount").Set(active)


def inside_bay(x, y, length, corners):
    # GIS rings can have either winding. All four container corners must fit.
    for px in (x - WIDTH / 2, x + WIDTH / 2):
        for py in (y - length / 2, y + length / 2):
            sides = [(b[0]-a[0])*(py-a[1]) - (b[1]-a[1])*(px-a[0])
                     for a, b in zip(corners, corners[1:] + corners[:1])]
            if min(sides) < -1e-6 and max(sides) > 1e-6:
                return False
    return True


def populate_yard(stage, yard, working_bays):
    def field(name):
        return yard.GetAttribute("iecs:" + name).Get()

    rows = field("stackRowCenters")
    if not rows:
        return
    along = field("yardAxisEastNorth")
    cross = Gf.Vec2d(along[1], -along[0])
    anchor = field("wheelTrackCenters")[0]
    origin = Gf.Vec2d(anchor[0], anchor[1])

    def local(point):
        delta = Gf.Vec2d(point[0], point[1]) - origin
        return Gf.Dot(delta, cross), Gf.Dot(delta, along)

    xs = [local(row)[0] for row in rows]
    stations = [local(p)[1] for p in working_bays]
    start, end = field("workStationRangeM")
    polygons = field("bayCornersENU")
    numbers = list(field("bayNumbers"))
    bays = {n: list(map(local, polygons[i*4:i*4+4])) for i, n in enumerate(numbers)}
    odds = sorted(n for n in numbers if n % 2)
    rng = Random(yard.GetName())
    positions, types, ids = [], [], []
    i = 1
    while i < len(odds) - 1:
        # Leave periodic cross aisles and the end bays free.
        if i % 8 == 0:
            i += 1
            continue
        bay = odds[i]
        paired = (i % 8 < 7 and i + 1 < len(odds) - 1 and odds[i+1] == bay + 2
                  and bay + 1 in bays and rng.random() < 0.62)
        feet = 40 if paired else 20
        ring = bays[bay + int(paired)]
        y = sum(p[1] for p in ring) / 4
        length = CONTAINER_LENGTH[feet]
        i += 2 if paired else 1
        if y-length/2 < start or y+length/2 > end or any(abs(y-s) < length/2+9 for s in stations):
            continue
        for row, x in enumerate(xs, 1):
            if rng.random() < 0.18 or not inside_bay(x, y, length, ring):
                continue
            for tier in range(rng.choices((1, 2, 3), (1, 4, 3))[0]):
                positions.append((x, y, tier * HEIGHT))
                types.append(int(paired)*len(PAINTS) + rng.randrange(len(PAINTS)))
                ids.append((bay+int(paired))*100 + row*10 + tier+1)
    if not positions:
        return
    inst = UsdGeom.PointInstancer.Define(stage, ROOT + "/Yards/" + yard.GetName())
    inst.AddTranslateOp().Set(Gf.Vec3d(*origin, -0.033))
    inst.AddRotateZOp(UsdGeom.XformOp.PrecisionDouble).Set(degrees(atan2(-along[0], along[1])))
    targets = []
    for feet in (20, 40):
        for paint in PAINTS:
            name = f"C{feet}_{paint}"
            p = stage.DefinePrim(inst.GetPath().AppendChild(name), "Mesh")
            p.GetReferences().AddInternalReference(MODELS + "/" + name)
            targets.append(p.GetPath())
    inst.CreatePrototypesRel().SetTargets(targets)
    inst.CreatePositionsAttr(positions)
    inst.CreateProtoIndicesAttr(types)
    inst.CreateIdsAttr(ids)
    inst.CreateExtentAttr(inst.ComputeExtentAtTime(Usd.TimeCode.Default(), Usd.TimeCode.Default()))


def update_spreader_box(site, stage):
    # Blender batches this box and its original four castings into one mesh
    # in world coordinates. Preserve the shell, split normals and paint subsets.
    box = site.GetPrimAtPath("/World/Box_1C46_Row03")
    mesh = next(UsdGeom.Mesh(p) for p in Usd.PrimRange(box) if p.IsA(UsdGeom.Mesh))
    along = site.GetPrimAtPath("/World/PortMapData/Yard_1C").GetAttribute("iecs:yardAxisEastNorth").Get()
    cache = UsdGeom.XformCache()
    pose = Gf.Matrix4d().SetRotate(Gf.Rotation(Gf.Vec3d.ZAxis(), degrees(atan2(-along[0], along[1]))))
    pose.SetTranslateOnly(cache.GetLocalToWorldTransform(box).ExtractTranslation())
    to_box = cache.GetLocalToWorldTransform(mesh.GetPrim()) * pose.GetInverse()
    local = [to_box.Transform(Gf.Vec3d(p)) for p in mesh.GetPointsAttr().Get()]
    indices = mesh.GetFaceVertexIndicesAttr().Get()
    normals = mesh.GetNormalsAttr().Get()
    counts, kept_indices, kept_normals, remap = [], [], [], {}
    start = 0
    tolerance = .0002  # The exported site-space coordinates are float32.
    for face, count in enumerate(mesh.GetFaceVertexCountsAttr().Get()):
        corners = indices[start:start+count]
        verts = [local[i] for i in corners]
        in_casting = any(all(sx*p[0] >= WIDTH/2-.162-tolerance and
                             sy*p[1] >= CONTAINER_LENGTH[40]/2-.178-tolerance and
                             p[2] >= HEIGHT-.118-tolerance for p in verts)
                         for sx in (-1, 1) for sy in (-1, 1))
        if not in_casting:
            remap[face] = len(counts)
            counts.append(count)
            kept_indices.extend(corners)
            kept_normals.extend(normals[start:start+count])
        start += count
    target = UsdGeom.Mesh(stage.OverridePrim(mesh.GetPath()))
    target.CreateFaceVertexCountsAttr(counts)
    target.CreateFaceVertexIndicesAttr(kept_indices)
    target.CreateNormalsAttr(kept_normals)
    target.SetNormalsInterpolation(mesh.GetNormalsInterpolation())
    for subset in UsdGeom.Subset.GetAllGeomSubsets(mesh):
        over = UsdGeom.Subset(stage.OverridePrim(subset.GetPath()))
        over.CreateIndicesAttr([remap[i] for i in subset.GetIndicesAttr().Get() if i in remap])
    frame = UsdGeom.Xform.Define(stage, box.GetPath().AppendChild("UpperFittings"))
    frame.MakeMatrixXform().Set(pose * cache.GetLocalToWorldTransform(box).GetInverse())
    add_top_corner_castings(stage, frame, 40, HEIGHT)


def build_population(site, output):
    stage = Usd.Stage.CreateInMemory()
    world = UsdGeom.Xform.Define(stage, "/World")
    stage.SetDefaultPrim(world.GetPrim())
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    root = UsdGeom.Xform.Define(stage, ROOT).GetPrim()
    root.CreateAttribute("iecs:inventorySource", Sdf.ValueTypeNames.Token).Set("simulated")
    create_models(stage)
    update_spreader_box(site, stage)
    equipment = site.GetPrimAtPath("/World/PortMapData/Equipment")
    rtgs, cranes = {}, []
    for device in equipment.GetChildren():
        anchor = device.GetAttribute("smartPort:siteAnchor").Get()
        if device.GetName().startswith("RTG_"):
            area = device.GetAttribute("smartPort:siteArea").Get()
            rtgs.setdefault(area, []).append(anchor)
        elif device.GetName().startswith("STS_"):
            cranes.append((quay_coordinates(anchor[:2])[0], device.GetName()))
    for yard in site.GetPrimAtPath("/World/PortMapData").GetChildren():
        if yard.GetName().startswith("Yard_"):
            populate_yard(stage, yard, rtgs.get(yard.GetAttribute("iecs:area").Get(), ()))

    # Four groups of four cranes along the quay. The source hull spans local
    # y=-4..244. Its waterline is local z=0, and the site water is at -5.4 m.
    if len(cranes) != 16:
        raise ValueError(f"Expected 16 quay cranes, found {len(cranes)}")
    ordered = sorted(cranes)
    for i in range(0, len(ordered), 4):
        group = ordered[i:i+4]
        midpoint = sum(s for s, _ in group) / len(group)
        vessel = UsdGeom.Xform.Define(stage, ROOT + f"/Berths/Vessel_{i//4+1:02d}")
        prim = vessel.GetPrim()
        prim.GetReferences().AddInternalReference(MODELS + "/Vessel")
        prim.SetInstanceable(True)
        xy = east_north((midpoint-120, 772.35+2.5+20.3))
        vessel.GetPrim().GetAttribute("xformOp:translate").Set(Gf.Vec3d(*xy, -5.4))
        vessel.AddRotateZOp(UsdGeom.XformOp.PrecisionDouble).Set(degrees(QUAY_ANGLE)-90)
        prim.GetAttribute("ship:servingCranes").Set([name for _, name in group])
    if not stage.GetRootLayer().Export(str(output)):
        raise OSError(output)
