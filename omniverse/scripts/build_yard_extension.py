"""Extend the contiguous yard row and relocate the service apron to its end."""

from pathlib import Path
from random import Random

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

import build_yard_expansion_prep as markings
from build_ground_traffic_network import CROSS, arrow, line, yard_arrow_positions
from build_port_expansion import author_yard_inventory
from build_quay_yard_traffic_layout import PREFIX, rect, segments_without
from rtg_transfer_motion import PRIMARY_ROOT, _home_matrix, author_rtg_home_parts, rtg_path, tr
from yard_coordinate_mapping import (
    BAY_NUMBER_LABEL_OFFSET_X_M, RTG_TIRE_TRACK_OFFSETS_X_M, VISUAL_YARD_LAYOUT_CENTER_X_M,
    YARD_BLOCKS, YARD_COLUMN_SPACING_X_M,
)
from yard_extension_layout import (
    DECK_END_X, DECK_START_X, DECK_Y_RANGE, EXTENSION_ROOT, EXTENSION_YARDS, PARKING_SHIFT_X,
    PUBLIC_AREA_ROOT, PUBLIC_AREA_X_RANGE, PUBLIC_AREA_Y_RANGE,
)
from yard_inventory import YardInventory
from rtg_live_control import GANTRY_PATH

SCENES = Path(__file__).resolve().parents[1] / "scenes"
OUTPUT = SCENES / "yard_extension.usdc"
ORIGINAL_PAVEMENT = "/World/SMART_PORT_GROUND_COLOR_OVERRIDE/SMART_PORT_GROUND_COLOR_OVERRIDE_MAIN_YARD"
WALL_MATERIAL = "/World/PortStructureRealism/Looks/MarineConcrete"
TRAFFIC_ROOT = f"/World/{PREFIX}LAYOUT"
LAMP_ROOT = f"{TRAFFIC_ROOT}/{PREFIX}INTERSECTION_STREET_LIGHTS"
DECK_TOP = .106


def write_mesh_faces(mesh, faces):
    points = [Gf.Vec3f(*point) for face in faces for point in face]
    mesh.CreatePointsAttr(points)
    mesh.CreateFaceVertexCountsAttr([len(face) for face in faces])
    mesh.CreateFaceVertexIndicesAttr(list(range(len(points))))
    mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(points))
    return points


def mesh_faces(mesh):
    points = mesh.GetPointsAttr().Get()
    indices = mesh.GetFaceVertexIndicesAttr().Get()
    offset = 0
    for count in mesh.GetFaceVertexCountsAttr().Get():
        yield [points[index] for index in indices[offset:offset + count]]
        offset += count


def match_asphalt_uv(mesh, points):
    # Same world-space six-metre repeat as build_port_realism.py.
    UsdGeom.PrimvarsAPI(mesh).CreatePrimvar(
        "st", Sdf.ValueTypeNames.TexCoord2fArray, UsdGeom.Tokens.vertex
    ).Set([Gf.Vec2f(point[0] / 6, point[1] / 6) for point in points])


def author_mesh(stage, name, faces, color=None, material=None):
    mesh = UsdGeom.Mesh.Define(stage, f"{EXTENSION_ROOT}/{name}")
    write_mesh_faces(mesh, faces)
    mesh.CreateSubdivisionSchemeAttr("none")
    if material:
        UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(UsdShade.Material.Get(stage, material))
    else:
        mesh.CreateDisplayColorAttr([Gf.Vec3f(*color)])
    return mesh


def author_surface(stage):
    y_min, y_max = DECK_Y_RANGE
    original = stage.GetPrimAtPath(ORIGINAL_PAVEMENT)
    material = UsdShade.MaterialBindingAPI(original).ComputeBoundMaterial()[0]
    assert material, "Missing original yard pavement material"
    pavement = author_mesh(stage, "Pavement", [
        rect(DECK_START_X, y_min, DECK_END_X, y_max, DECK_TOP),
    ], material=material.GetPath())
    match_asphalt_uv(pavement, pavement.GetPointsAttr().Get())

    # These source meshes are axis-aligned quads. Trim their obsolete
    # extensions so the old and new pavement meet without coplanar overlap.
    for path in (ORIGINAL_PAVEMENT, f"{TRAFFIC_ROOT}/{PREFIX}ROAD_SURFACE"):
        existing = UsdGeom.Mesh.Get(stage, path)
        remaining = [[(min(point[0], DECK_START_X), point[1], point[2]) for point in face]
                     for face in mesh_faces(existing) if min(point[0] for point in face) < DECK_START_X]
        match_asphalt_uv(existing, write_mesh_faces(existing, remaining))
    edges = [
        (DECK_START_X, y_min, DECK_END_X, y_min),
        (DECK_END_X, y_min, DECK_END_X, y_max),
        (DECK_END_X, y_max, DECK_START_X, y_max),
    ]
    author_mesh(stage, "RetainingWalls", [
        ((x1, y1, -2), (x2, y2, -2), (x2, y2, DECK_TOP), (x1, y1, DECK_TOP))
        for x1, y1, x2, y2 in edges
    ], material=WALL_MATERIAL)


def author_traffic(stage, layer):
    centers = tuple(EXTENSION_YARDS.values())
    paint = Usd.Stage.CreateInMemory()
    UsdGeom.Xform.Define(paint, markings.REBUILT_ROOT_PATH)
    markings._author_clean_bay_markings(paint, centers)
    markings._author_rtg_tire_tracks(paint, centers)
    markings._author_bay_number_labels(paint, centers)
    markings._author_terminal_block_labels(paint, centers)
    assert Sdf.CopySpec(paint.GetRootLayer(), Sdf.Path(markings.REBUILT_ROOT_PATH),
                        layer, Sdf.Path(f"{EXTENSION_ROOT}/BayMarkings"))

    white, yellow = [], []
    for center in centers:
        for y in yard_arrow_positions():
            arrow(center + BAY_NUMBER_LABEL_OFFSET_X_M + .12, y, 0, -1, z=.153, scale=.32, into=white)
    lane_offset = (sum(RTG_TIRE_TRACK_OFFSETS_X_M) + YARD_COLUMN_SPACING_X_M) / 2
    lanes = [x + lane_offset for x in (centers[0] - YARD_COLUMN_SPACING_X_M, *centers[:-1])]
    for y in CROSS:
        start = DECK_START_X
        entrances = tuple((center - 4.7, center + .2) for center in centers)
        for left, right in segments_without(start, 109 + PARKING_SHIFT_X, entrances):
            for offset in (-.18, .18):
                line(left, y + offset, right, y + offset, z=.116, into=yellow)
    author_mesh(stage, "YardWorkLaneArrows", white, color=(.88, .90, .87))
    author_mesh(stage, "YellowTrafficLines", yellow, color=(1., .78, .02))

    # Reuse the first row of the current yard lamps, including the fixture and scale.
    source = stage.GetPrimAtPath(LAMP_ROOT)
    fixtures = [prim for prim in source.GetChildren() if "_Side_1_" in prim.GetName()]
    assert fixtures, "Missing yard street-light template"
    for index, x in enumerate(lanes, 1):
        for fixture in fixtures:
            prim = UsdGeom.Xform.Define(stage, f"{EXTENSION_ROOT}/Lamps/Row_{index:02d}/{fixture.GetName()}").GetPrim()
            prim.GetReferences().AddInternalReference(fixture.GetPath())
            prim.SetInstanceable(True)
            _, y, z = fixture.GetAttribute("xformOp:translate").Get()
            prim.GetAttribute("xformOp:translate").Set(Gf.Vec3d(x, y, z))


def relocate_service_apron(stage):
    from build_yard_expansion_prep import AI_COMPONENT_PREFIXES

    paths = [
        "/World/WaterfrontAmenities", "/World/PortServiceAreas/ControlCenter",
        "/World/AIVParkingLabels",
        f"{TRAFFIC_ROOT}/{PREFIX}YELLOW_WAITING_BAYS", f"{TRAFFIC_ROOT}/{PREFIX}SAFETY_HATCH_MARKINGS",
        *(f"{TRAFFIC_ROOT}/{PREFIX}RIGHT_EDGE_{name}" for name in ("GREEN_BELT", "TREE_TRUNKS", "TREE_CROWNS")),
        "/World/SupplementalLighting/Apron", "/World/SupplementalLighting/Outer",
        "/World/PortOperationalDetails/OuterDrainage", "/World/PortOperationalDetails/OuterPlanting",
    ]
    port = stage.GetPrimAtPath("/World/PortAndRTG")
    paths.extend(str(prim.GetPath()) for prim in port.GetChildren()
                 if prim.GetName().startswith(AI_COMPONENT_PREFIXES))
    lights = stage.GetPrimAtPath(f"{TRAFFIC_ROOT}/{PREFIX}INTERSECTION_NIGHT_LIGHTS/Supplemental")
    if lights:
        paths.extend(str(prim.GetPath()) for prim in lights.GetChildren() if prim.GetName().startswith("Apron_"))
    for root in ("/World/ParkedYardTrucks", "/World/ParkedTruckNumbers", "/World/WaterfrontCadTrucks"):
        parking = stage.GetPrimAtPath(root)
        if parking:
            paths.extend(str(prim.GetPath()) for prim in parking.GetChildren())
    transforms = UsdGeom.XformCache()
    displacement = Gf.Vec3d(PARKING_SHIFT_X, 0, 0)
    for path in paths:
        prim = stage.GetPrimAtPath(path)
        if not prim:
            continue
        xform = UsdGeom.Xformable(prim)
        if not xform:
            # The source combines these facilities under typeless groups.
            # Give the group a transform schema so its children actually move.
            xform = UsdGeom.Xform.Define(stage, path)
        shift = transforms.GetLocalToWorldTransform(prim.GetParent()).GetInverse().TransformDir(displacement)
        translate = prim.GetAttribute("xformOp:translate")
        if translate and translate.Get() is not None and xform.GetOrderedXformOps()[0].GetOpName() == "xformOp:translate":
            translate.Set(type(translate.Get())(Gf.Vec3d(translate.Get()) + shift))
            continue
        matrix = xform.GetLocalTransformation() * tr(shift)
        op = xform.AddTransformOp(opSuffix="southApron")
        op.Set(matrix)
        xform.SetXformOpOrder([op], xform.GetResetXformStack())
    stage.GetPrimAtPath(EXTENSION_ROOT).CreateAttribute(
        "yard:parkingShiftX", Sdf.ValueTypeNames.Double, custom=True).Set(PARKING_SHIFT_X)
    # PortRealism hides the original box crowns and batches the detailed
    # crowns for both shores together. Only the positive-X row follows the apron.
    trees = stage.GetPrimAtPath("/World/PortRealism/Trees")
    for prim in trees.GetChildren():
        mesh = UsdGeom.Mesh(prim)
        if not mesh:
            continue
        matrix = transforms.GetLocalToWorldTransform(prim)
        shift = Gf.Vec3f(matrix.GetInverse().TransformDir(displacement))
        points = [point + shift if matrix.Transform(Gf.Vec3d(point))[0] > 0 else point
                  for point in mesh.GetPointsAttr().Get()]
        mesh.GetPointsAttr().Set(points)
        mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(points))
    for name in ("WhiteTrafficLines", "YellowTrafficDividers"):
        mesh = UsdGeom.Mesh.Get(stage, f"/World/GROUND_TRAFFIC_NETWORK/{name}")
        faces = []
        for face in mesh_faces(mesh):
            if min(point[0] for point in face) >= 109:
                faces.append([point + Gf.Vec3f(PARKING_SHIFT_X, 0, 0) for point in face])
            elif min(point[0] for point in face) < DECK_START_X:
                faces.append([Gf.Vec3f(min(point[0], DECK_START_X), point[1], point[2]) for point in face])
        write_mesh_faces(mesh, faces)


def author_public_services(stage):
    import build_port_service_areas as services
    from build_waterfront_amenities import bench, shelter

    UsdGeom.Xform.Define(stage, PUBLIC_AREA_ROOT)
    services.DATA.clear()
    services.SOLIDS.clear()
    paving_z = DECK_TOP + .002
    left, right = PUBLIC_AREA_X_RANGE
    promenade = "Promenade"
    services.box(promenade, "Pavers", (left + right) / 2, 476.5, paving_z, right - left, 4.4, .04)
    for x in range(111, 439, 15):
        services.box(promenade, "Concrete", x, 476.5, paving_z + .04, .07, 4.4, .005)
    for x in range(110, 433, 21):
        services.planter("PlantedBuffer", x, 454.5, 9, 2.6)
        services.cyl("PlantedBuffer", "Steel", x + 7, 453.6, paving_z, .075, .8)

    for site, x in (("ShadedSeating", 128.), ("PicnicGarden", 254.), ("SeatingCourt", 368.)):
        services.box(site, "Concrete", x, 466.3, paving_z, 21, 16, .06)
        shelter(site, x - 3.5, 465, 7, 8)
        services.planter(site, x + 6.3, 466.8, 4, 8)
        bench(site, x + 3.7, 466.8)
        services.box(site, "Pavers", x, 474, paving_z, 3, 1.1, .045)

    for site, x, width, depth in (("Restrooms", 185., 10., 6.),
                                  ("DriverLounge", 310., 14., 7.),
                                  ("InformationPoint", 420., 8., 6.)):
        services.box(site, "Concrete", x, 484.3, paving_z, width + 5, depth + 3, .14)
        services.box(site, "Wall", x, 484.8, .248, width, depth, 2.8)
        services.box(site, "Roof", x, 484.8, 3.048, width + .7, depth + .7, .16)
        front = 484.8 - depth / 2
        for side in (-1, 1):
            services.box(site, "Glass", x + side * width * .29, front - .025, 1.25, width * .26, .055, .92)
        services.box(site, "Blue", x, front - .03, .248, 1.55, .06, 2.13)
        services.box(site, "Roof", x, front - .7, 2.55, width * .65, 1.7, .09)
        services.box(site, "Pavers", x, 479.6, paving_z, 2.8, 1.8, .05)
        # Drinking point with a basin beside each service building.
        services.box(site, "Steel", x + width / 2 + 1, front + .2, .248, .42, .45, .94)
        services.box(site, "Concrete", x + width / 2 + 1, front + .2, 1.188, .58, .59, .08)

    for (site, material), (vertices, counts, indices) in services.DATA.items():
        mesh = UsdGeom.Mesh.Define(stage, f"{PUBLIC_AREA_ROOT}/{site}/{material}")
        points = [Gf.Vec3f(*p) for p in vertices]
        mesh.CreatePointsAttr(points)
        mesh.CreateFaceVertexCountsAttr(counts)
        mesh.CreateFaceVertexIndicesAttr(indices)
        mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(points))
        mesh.CreateSubdivisionSchemeAttr("none")
        UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(
            UsdShade.Material.Get(stage, f"/World/PortServiceAreas/Looks/{material}"))


def author_rtgs(stage):
    time = Usd.TimeCode(stage.GetStartTimeCode())
    primary = stage.GetPrimAtPath(PRIMARY_ROOT)
    parent = primary.GetParent()
    base = UsdGeom.Xformable(primary).GetLocalTransformation(time)
    inverse = UsdGeom.XformCache(time).GetLocalToWorldTransform(parent).GetInverse()
    bounds = UsdGeom.BBoxCache(time, ["default", "render"])
    wheel_z = min(bounds.ComputeWorldBound(prim).ComputeAlignedRange().GetMin()[2]
                  for prim in Usd.PrimRange(primary, Usd.TraverseInstanceProxies())
                  if "black_tire_axis" in prim.GetName() and prim.IsA(UsdGeom.Boundable))
    prototype = UsdGeom.Xform.Define(stage, f"{parent.GetPath()}/ParkedRtgPrototype")
    prototype.GetPrim().GetReferences().AddInternalReference(PRIMARY_ROOT)
    prototype.GetPrim().SetInstanceable(False)
    prototype.CreateVisibilityAttr("invisible")
    author_rtg_home_parts(stage, str(prototype.GetPath()), time)
    for number, center in EXTENSION_YARDS.items():
        crane = UsdGeom.Xform.Define(stage, rtg_path(number))
        crane.GetPrim().GetReferences().AddInternalReference(prototype.GetPath())
        crane.GetPrim().SetInstanceable(True)
        crane.CreateVisibilityAttr("inherited")
        shift = inverse.TransformDir(Gf.Vec3d(center - VISUAL_YARD_LAYOUT_CENTER_X_M, 0, DECK_TOP - wheel_z))
        _home_matrix(crane, base * tr(shift))


def stagger_rtg_parking(stage):
    # Repeatable draws at distinct whole-metre stops, clear of block crossroads.
    cross_clearance = 12
    positions = Random(241206).sample(
        [y for y in range(30, 435, 7) if all(abs(y - cross) > cross_clearance for cross in CROSS)], 19
    )
    time = Usd.TimeCode(stage.GetStartTimeCode())

    def move_y(prim, delta, cache):
        xform = UsdGeom.Xformable(prim)
        local = cache.GetLocalToWorldTransform(prim.GetParent()).GetInverse().TransformDir(Gf.Vec3d(0, delta, 0))
        matrix = xform.GetLocalTransformation(time) * tr(local)
        op = xform.AddTransformOp(opSuffix="parkedYard")
        op.Set(matrix)
        xform.SetXformOpOrder([op], xform.GetResetXformStack())

    for number, y in zip(range(6, 25), positions):
        root = stage.GetPrimAtPath(rtg_path(number))
        gantry = stage.GetPrimAtPath(str(root.GetPath()) + GANTRY_PATH.removeprefix(PRIMARY_ROOT))
        cache = UsdGeom.XformCache(time)
        delta = y - cache.GetLocalToWorldTransform(gantry).ExtractTranslation()[1]
        parked = {6: "M30", 7: "M60"}.get(number)
        if parked:
            name = f"SMART_PORT_STATIC_RTG_YARD_{parked}"
            static = stage.GetPrimAtPath(f"/World/PortAndRTG/{name}")
            ropes = stage.GetPrimAtPath(f"/World/PortAndRTG/SMART_PORT_STATIC_RTG_HOIST_ROPES/{name}_HOIST_ROPES")
            bounds = UsdGeom.BBoxCache(time, ["default", "render"])
            body_y = bounds.ComputeWorldBound(gantry).ComputeAlignedRange().GetMidpoint()[1]
            static_y = bounds.ComputeWorldBound(static).ComputeAlignedRange().GetMidpoint()[1]
            # These two display models have a different origin and scene-level ropes.
            move_y(static, body_y + delta - static_y, cache)
            move_y(ropes, body_y + delta - static_y, cache)
            static.GetAttribute("rtg:parkingCenterY").Set(float(y))
        move_y(root, delta, cache)


def build():
    stage = Usd.Stage.Open(str(SCENES / "smart_port.usda"))
    if OUTPUT.exists():
        stage.MuteLayer(str(OUTPUT))
    layer = Sdf.Layer.CreateAnonymous("yard_extension.usda")
    stage.GetSessionLayer().subLayerPaths.insert(0, layer.identifier)
    stage.SetEditTarget(layer)
    UsdGeom.Xform.Define(stage, EXTENSION_ROOT)
    author_surface(stage)
    author_traffic(stage, layer)
    author_rtgs(stage)
    stagger_rtg_parking(stage)
    relocate_service_apron(stage)
    author_public_services(stage)
    yards = []
    for number, center in EXTENSION_YARDS.items():
        inventory = YardInventory.random(seed=20261201 + number, occupancy_ratio=.32, max_tiers=5).to_dict()
        for stack in inventory["stacks"].values():
            for row in stack["rows"]:
                for box in row:
                    for key in ("containerId", "containerNo"):
                        box[key] = f"Y{number:02d}-" + box[key]
        yards.append({"number": number, "centerX": center, "inventory": inventory,
                      "demoBlocks": [block.name for block in YARD_BLOCKS]})
    author_yard_inventory(stage, yards, VISUAL_YARD_LAYOUT_CENTER_X_M)
    temporary = OUTPUT.with_name("yard_extension.building.usdc")
    assert layer.Export(str(temporary))
    temporary.replace(OUTPUT)
    print(f"{OUTPUT.name}: {len(yards)} yards, "
          f"{sum(yard['inventory']['stats']['containerCount'] for yard in yards):,} containers")


if __name__ == "__main__":
    build()
