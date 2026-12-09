"""Generate road-clipped landscape meshes for the editable Blender site (Shapely 2.1+)."""

import json
import math
import random
import sys
from pathlib import Path

from shapely import (
    constrained_delaunay_triangles,
    get_parts,
    make_valid,
    set_precision,
    union_all,
)
from shapely.geometry import LineString, MultiPoint, Point, Polygon, box
from shapely.ops import nearest_points
from shapely.affinity import rotate

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "tmp/waigaoqiao_landscape_meshes.json"
sys.path.insert(0, str(ROOT / "omniverse/scripts"))
from waigaoqiao_reference_landside import Quad, parking_layout

OUTDOOR_FACILITIES = [
    ("OfficeTerrace", "shelter", 387, -597, 24, 9),
    ("CourtSeating", "seats", 473, -599, 7, 19),
    ("CampusCyclePark", "bikes", 377, -687, 18, 9),
    ("ShadedWalk", "garden", 302, -592, 30, 10),
    ("SouthGarden", "garden", 450, -752, 46, 15),
    ("CivicParking", "parking", 492, -753, 27, 19),
    ("SolarHallRest", "shelter", 190, -504, 20, 9),
    ("SolarHallEastCyclePark", "bikes", 263, -457, 13, 7),
    ("SolarHallEastShelter", "shelter", 262, -476, 11, 8),
    ("SolarHallNorthShelter", "shelter", 155, -418, 18, 7),
    ("SolarHallNorthGarden", "garden", 221, -424, 26, 9),
    ("VisitorTerrace", "shelter", -151, -679, 21, 9),
    ("WarehouseRest", "bikes", -85, -745, 16, 8),
    ("WestCyclePark", "bikes", -620, -399, 18, 9),
    ("WestGarden", "garden", -636, -595, 26, 12),
    ("WestRestArea", "shelter", -625, -180, 18, 9),
    ("WestArrivalShelter", "shelter", -771, -103, 24, 11),
    ("NorthwestRestArea", "garden", -858, 301, 28, 15),
    ("WestStaffShelter", "shelter", -860, 93, 22, 10),
    ("SouthStaffGarden", "garden", -416, -733, 33, 13),
]


def scene_layout():
    layout = json.loads((ROOT / "tmp/waigaoqiao_site_layout.json").read_text("utf8"))

    def polygons(faces):
        return union_all([make_valid(Polygon(face)).buffer(0) for face in faces])

    land = polygons(layout["land"])
    roads = polygons(face for group in layout["roads"].values() for face in group)
    yard_groups = {
        name: MultiPoint([p for face in faces for p in face]).convex_hull
        for name, faces in layout["yards"].items()
        if faces
    }
    bays = union_all(list(yard_groups.values()))
    working_yards = union_all(
        [
            bays.buffer(9),
            polygons(face for group in layout["operations"].values() for face in group),
        ]
    )
    return land, roads, bays, working_yards, yard_groups


def design():
    land, roads, bays, working_yards, yard_groups = scene_layout()
    allowed = land.difference(roads.buffer(0.22).union(bays.buffer(1.2)))
    data = json.loads(
        (ROOT / "doc/map/waigaoqiao_reference_footprints.json").read_text("utf8")
    )["footprints"]
    footprints = {k: Polygon(v).buffer(0) for k, v in data.items()}
    office_names = [
        "独栋小楼",
        "光伏屋顶建筑",
        "西翼长楼",
        "中部连廊",
        "东翼长楼",
        "沿街办公楼",
        "东侧蓝顶建筑",
    ]
    factories = ["大跨光伏屋顶建筑", "西侧长跨屋顶建筑", "CFS仓库"]
    west_names = [
        "北侧深色屋顶楼",
        "北组蓝顶建筑",
        "北组深色屋顶楼",
        "南组蓝顶建筑",
        "南组深色小楼",
    ]
    structures = union_all(
        [
            footprints[k]
            for k in office_names
            + factories
            + west_names
            + ["查验办公楼", "1号棚", "2号棚", "查验平台", "海关查验平台"]
        ]
    )
    reserved = union_all(
        [
            v
            for k, v in footprints.items()
            if k not in ("东侧停车场", "南侧空地", "西侧堆场隔离绿带")
        ]
    )
    # Envelopes follow the public plots. The mapped road and stacking polygons cut through these.
    # Seed at the surrounding street centrelines. Subtract the actual surveyed road
    # polygons below to recover their curves, corner radii and the three tapered verges.
    campus = Polygon([(261, -795), (548, -817), (566, -419), (289, -403)])
    works = Polygon([(90, -402), (275, -413), (278, -435), (275, -498),
                     (262, -509), (243, -542), (109, -533), (93, -494)])
    solar_frontage = box(251, -499, 275, -432).union(box(108, -435, 275, -401))
    arrival = Polygon([(194, -752), (264, -752), (264, -653), (208, -656)])
    west = union_all(
        [footprints[k].buffer(12) for k in west_names + ["西侧长跨屋顶建筑"]]
    )
    customs = union_all(
        [footprints[k].buffer(8) for k in ("CFS仓库", "查验办公楼", "海关查验平台")]
    )
    service_land = allowed.difference(working_yards)
    west = west.convex_hull.buffer(8).intersection(service_land)
    customs = (
        union_all([customs, *(footprints[k] for k in ("1号棚", "2号棚", "查验平台"))])
        .convex_hull.buffer(13)
        .intersection(service_land)
    )
    # Expand the street-facing plots into adjacent unassigned parcels where the
    # port has room for landscaped forecourts and small staff facilities.
    west_arrival = box(-814, -150, -712, -72).intersection(service_land)
    west_corridor = box(-894, -45, -833, 400).intersection(service_land)
    south_frontage = box(-535, -796, -296, -702).intersection(service_land)
    extensions = union_all([west_arrival, west_corridor, south_frontage])
    site = union_all([campus, works, arrival, west, customs, extensions]).intersection(
        service_land
    )
    # Each outdoor room meets the nearest facade and pavement, in the existing local coordinate frame.
    sites = []
    plazas = []
    visitor_lot = None
    for name, kind, x, y, w, h in OUTDOOR_FACILITIES:
        free = land.difference(
            union_all([roads.buffer(1.2), working_yards, reserved.buffer(0.6), *plazas])
        )
        # A small local search keeps the whole platform and its furnishings on the same plot.
        offsets = (
            [(0, 0)]
            if kind == "parking"
            else sorted(
                ((i, j) for i in range(-24, 25, 2) for j in range(-24, 25, 2)),
                key=lambda pair: math.hypot(*pair),
            )
        )
        for dx, dy in offsets:
            cx, cy = x + dx, y + dy
            plaza = box(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
            envelope = plaza.buffer(1.1 if kind == "garden" else 0.35)
            if kind == "parking":
                envelope = plaza.union(box(cx - 12.7, cy - 8.9, cx + 12.7, cy + 7.5))
            if free.covers(envelope):
                sites.append((name, kind, cx, cy, w, h))
                plazas.append(plaza)
                if kind == "parking":
                    visitor_lot = plaza
                break
        else:
            raise ValueError(f"No unobstructed space for {name}")
    buildings = []
    walks = []
    walk_checks = []
    roadside = roads.buffer(3.8).difference(roads.buffer(0.3))
    roadside_centers = roads.buffer(2.05).boundary
    proposals = [
        ("WestCanteen", -651, -161, 24, 13, west),
        ("WestAmenities", -650, -516, 17, 10, west),
        ("DriverLounge", -198, -704, 22, 12, customs),
        ("ServiceCafe", -40, -707, 16, 10, customs),
        ("WestStaffBuilding", -774, -128, 21, 11, west_arrival),
        ("SouthServiceBuilding", -451, -732, 22, 12, south_frontage),
    ]
    for name, x, y, w, h, district in proposals:
        free = district.difference(reserved.union(union_all(plazas)).buffer(3))
        offsets = sorted(
            ((i, j) for i in range(-36, 37, 3) for j in range(-36, 37, 3)),
            key=lambda v: math.hypot(*v),
        )
        for dx, dy in offsets:
            cx, cy = x + dx, y + dy
            plaza = box(cx - w / 2 - 2, cy - h / 2 - 4, cx + w / 2 + 2, cy + h / 2 + 2)
            if free.contains(plaza):
                door = Point(cx, cy - h / 2)
                front = Point(cx, door.y - (5.6 if roads.distance(door) > 9 else 3))
                _, end = nearest_points(front, roadside_centers)
                points = [door, front, end]
                link = LineString(points)
                corridor = link.buffer(1.1, cap_style="flat")
                planter = box(cx + 0.19 * w, door.y - 3.8, cx + 0.43 * w, door.y - 1.7)
                bench = box(
                    cx - 0.33 * w - 1.2, door.y - 1.3, cx - 0.33 * w + 1.2, door.y - 0.7
                )
                if (
                    link.length > 30
                    or corridor.intersects(
                        box(cx - w / 2, door.y + 0.01, cx + w / 2, cy + h / 2)
                    )
                    or not service_land.covers(corridor)
                    or reserved.intersects(corridor)
                    or corridor.intersects(planter.union(bench))
                ):
                    continue
                verge = (
                    roadside.intersection(end.buffer(14))
                    .intersection(service_land)
                    .difference(reserved)
                )
                if not verge.buffer(-1).covers(end):
                    continue
                buildings.append([name, "publichall", cx, cy, w, h])
                plazas.append(plaza)
                walks.extend([corridor, verge])
                walk_checks.append((name, link, corridor))
                break
        else:
            raise ValueError(f"No clear building frontage for {name}")
    promenade = [
        [(110, -428), (146, -428), (184, -430), (222, -432), (254, -437)],
        [(155, -420), (155, -428)],
        [(222, -426), (222, -433)],
        # Walk between the solar hall and the two public facilities on its east side.
        [(254, -437), (254, -456), (253, -477), (253, -493), (245, -501), (209, -502)],
        [(254, -457), (259, -457)],
        [(253, -476), (259, -476)],
        [
            (294, -591),
            (322, -583),
            (350, -582),
            (375, -594),
            (399, -596),
            (428, -589),
            (471, -596),
        ],
        [(338, -564), (338, -576), (351, -582), (357, -616), (373, -626)],
        [(449, -561), (449, -575), (428, -589), (425, -617), (402, -627)],
        [(376, -688), (393, -678), (404, -661), (411, -653)],
        [(477, -616), (482, -623), (480, -629)],
        [(426, -750), (405, -747), (383, -735), (367, -731)],
        [
            (288, -510),
            (307, -478),
            (329, -454),
            (353, -445),
            (389, -448),
            (443, -452),
            (493, -445),
            (533, -441),
        ],
        [(386, -449), (389, -427), (390, -409)],
        [(506, -462), (526, -491), (529, -522), (500, -544)],
        [(285, -779), (335, -783), (401, -789), (447, -795), (508, -797)],
        [(450, -754), (447, -770), (447, -795)],
    ]
    paths = [LineString(line).buffer(2.1, cap_style="square") for line in promenade]
    for poly in plazas:
        a, b = nearest_points(poly, structures)
        if a.distance(b) > 0.1:
            paths.append(LineString([a, b]).buffer(1.65))
    aprons = union_all(
        [
            footprints[k].buffer(4.4, join_style="mitre")
            for k in office_names + west_names
        ]
    )
    drive = union_all(
        [footprints[k].buffer(10, join_style="round") for k in factories]
        + [
            LineString([(104, -496), (123, -513), (229, -520), (261, -511)]).buffer(5),
            LineString(
                [(267, -667), (313, -662), (370, -660), (398, -665), (413, -675)]
            ).buffer(3.4),
            LineString([(441, -676), (467, -680), (507, -679), (525, -674)]).buffer(
                3.4
            ),
        ]
    )
    # Keep vehicles on the loading side and continue the east frontage as a footway.
    drive = drive.difference(solar_frontage)
    lot_drives = []
    vehicle_checks = []
    for k in ("露天停车场", "汽车停车场（带顶棚）"):
        frame = Quad(data[k], long_edge=True)
        entrances = [Point(frame.at(0.5, v)) for v in (0, 1)]
        mouth = min(entrances, key=roads.distance)
        edge = nearest_points(mouth, roads)[1]
        apron = LineString([mouth, edge]).buffer(3.6)
        assert not apron.intersects(working_yards)
        assert not any(apron.intersects(g) for n, g in footprints.items() if n != k)
        lot_drives.append(apron.difference(footprints[k]).difference(roads))
        _, aisles = parking_layout(frame)
        vehicle_checks.append((k, round(mouth.distance(edge), 2), len(aisles)))
    forecourt = LineString(
        [(484.45, -761.8), (484.45, -767.5), (499.55, -767.5), (499.55, -761.8)]
    ).buffer(4.0)
    junction = Point(499.55, -767.5)
    _, road_edge = nearest_points(junction, roads)
    forecourt = forecourt.union(LineString([junction, road_edge]).buffer(4))
    visitor_drive = forecourt.difference(roads.union(visitor_lot))
    assert not visitor_drive.intersects(reserved.union(working_yards))
    lot_drives.append(visitor_drive)
    site = site.union(union_all(walks)).union(
        union_all(lot_drives).intersection(allowed)
    )
    for k in ("大跨光伏屋顶建筑", "沿路停车带", "CFS仓库"):
        a, b = nearest_points(footprints[k], roads)
        if a.distance(b) > 0.1:
            drive = drive.union(LineString([a, b]).buffer(3.5))
    public = union_all(plazas)
    for district in (west, customs):
        frontage = structures.buffer(4.0).difference(structures).intersection(district)
        paths.append(frontage)
        for plaza in plazas:
            if district.intersects(plaza):
                a, b = nearest_points(plaza, roads)
                if a.distance(b) > 0.1:
                    paths.append(LineString([a, b]).buffer(1.9).intersection(district))
    clear = site.difference(reserved)
    # Continue the existing customs spur into a small, level manoeuvring apron.
    customs_turn = LineString([(-174, -713.7), (-155, -715), (-155, -722)]).buffer(5.2)
    drive = drive.union(
        customs_turn.intersection(clear).difference(structures.buffer(1.1))
    )
    drive = drive.intersection(clear).difference(public).union(union_all(lot_drives))
    verge_walk = roads.buffer(3.6).intersection(
        union_all([campus, west, customs, extensions, solar_frontage])
    )
    for plaza in plazas[: len(sites)]:
        if plaza.intersects(extensions):
            a, b = nearest_points(plaza, roadside_centers)
            paths.append(LineString([a, b]).buffer(1.15).intersection(extensions))
    paving = (
        union_all(
            [aprons, *paths, *walks, verge_walk, public.buffer(1, join_style="round")]
        )
        .buffer(1.8)
        .buffer(-1.8)
    )
    paving = paving.intersection(clear).difference(drive)
    # Check the actual surfaced link between both facility platforms and the
    # north end of the hall, including the narrowest part of the passage.
    solar_walk = LineString([(254, -440), (254, -456), (253, -477), (253, -491)])
    assert paving.buffer(0.02).covers(solar_walk.buffer(1.1)), "Solar hall footway is interrupted"
    gardens = clear.difference(union_all([drive, paving, public]))
    beds = gardens.buffer(-1.5).buffer(1.15)
    # Expose the original pavement as a narrow gutter along road edges.
    kerbs = (
        beds.boundary.buffer(0.16)
        .union(roads.buffer(0.48))
        .intersection(clear)
        .difference(drive.union(paving))
    )
    swales = union_all(
        [
            LineString(line).buffer(width, quad_segs=8)
            for line, width in (
                ([(109, -416), (122, -416), (136, -419)], 2.0),
                ([(173, -418), (184, -419), (200, -421)], 2.0),
                ([(266, -442), (270, -445), (270, -449)], 1.7),
                ([(267, -465), (269, -471), (268, -484), (264, -491)], 1.6),
                ([(313, -427), (331, -426), (352, -430), (370, -431)], 2.2),
                ([(451, -436), (481, -438), (510, -436), (526, -435)], 2.4),
                ([(303, -778), (337, -780), (373, -784)], 1.65),
                ([(460, -785), (482, -788), (506, -790)], 1.8),
                ([(508, -472), (517, -480), (522, -497)], 2.0),
            )
        ]
    ).intersection(beds.buffer(-0.3))
    seam_lines = []
    for x in range(-740, 590, 7):
        seam_lines.append(LineString([(x, -855), (x + 28, -400), (x + 48, -80)]))
    for y in range(-820, -85, 6):
        seam_lines.append(LineString([(-745, y), (560, y - 48)]))
    seams = union_all(seam_lines).intersection(paving.union(drive)).buffer(0.035)
    meshes = []

    def surface(name, geo, height, tint):
        pts = []
        faces = []
        lookup = {}

        def vertex(p, z):
            if callable(z):
                z = round(z(Point(p)), 5)
            key = (round(p[0], 4), round(p[1], 4), z)
            if key not in lookup:
                lookup[key] = len(pts)
                pts.append(key)
            return lookup[key]

        for poly in get_parts(set_precision(geo, 0.01)):
            if poly.geom_type != "Polygon" or poly.area < 0.025:
                continue
            for tri in get_parts(constrained_delaunay_triangles(poly)):
                v = list(tri.exterior.coords)[:3]
                if not tri.exterior.is_ccw:
                    v.reverse()
                faces.append([vertex(p, height) for p in v])
            for ring in (poly.exterior, *poly.interiors):
                for a, b in zip(ring.coords, list(ring.coords)[1:]):
                    if a != b:
                        faces.append(
                            [
                                vertex(a, 0.025),
                                vertex(b, 0.025),
                                vertex(b, height),
                                vertex(a, height),
                            ]
                        )
        if faces:
            meshes.append((name, tint, pts, faces))

    surface(
        "Gravel shoulders",
        clear.difference(union_all([beds, paving, drive, public])),
        0.078,
        "gravel",
    )
    connections = union_all(lot_drives)
    lot_surfaces = union_all(
        [footprints["露天停车场"], footprints["汽车停车场（带顶棚）"]]
    )
    local_road = roads.intersection(connections.envelope.buffer(15))

    def driveway_z(p):
        high = 0.19 if p.distance(visitor_lot) < p.distance(lot_surfaces) else 0.12
        to_lot = min(p.distance(visitor_lot), p.distance(lot_surfaces))
        to_road = p.distance(local_road)
        return 0.045 + (high - 0.045) * to_road / max(0.001, to_lot + to_road)

    surface("Service aprons", drive.difference(connections), 0.085, "apron")
    surface("Parking driveway transitions", connections, driveway_z, "apron")
    # Where a public footway meets a service apron, keep the crossing at vehicle grade.
    crossings = []
    for _, route, corridor in walk_checks:
        for n in range(int(route.length / 0.65)):
            d = n * 0.65
            p, q = route.interpolate(d), route.interpolate(d + 0.01)
            stripe = rotate(
                box(p.x - 1.02, p.y - 0.16, p.x + 1.02, p.y + 0.16),
                math.atan2(q.y - p.y, q.x - p.x) - math.pi / 2,
                origin=p,
                use_radians=True,
            )
            crossings.append(stripe.intersection(corridor).intersection(drive))
        assert corridor.difference(paving.union(drive)).area < 0.001
    surface("Pedestrian crossing paint", union_all(crossings), 0.095, "trim")
    slope = drive.buffer(1.2).intersection(union_all(walks))
    lowered = paving.intersection(slope)
    local_drives = drive.intersection(union_all(walks).envelope.buffer(2))

    def crossing_approach_z(p):
        return 0.085 + 0.085 * min(1, p.distance(local_drives) / 1.2)

    surface("Footway crossing approaches", lowered, crossing_approach_z, "walk")
    surface("Pedestrian paving", paving.difference(lowered), 0.17, "walk")
    surface(
        "Paving joints", seams.intersection(paving).difference(lowered), 0.174, "joint"
    )
    surface(
        "Apron joints",
        seams.intersection(drive).difference(connections),
        0.090,
        "joint",
    )
    surface("Planting edges", kerbs, 0.245, "limestone")
    surface("Meadow", beds, 0.20, "lawn")
    surface("Bioswale planting", swales, 0.224, "wetland")
    # Inspect and treat the remaining mainland parcels beyond the detailed campuses.
    # Preserve crane and truck circulation as level pavement; plant only in perimeter setbacks.
    truck_park = box(410, -408, 595, -278)
    protected = union_all(
        [working_yards, roads.buffer(0.35), reserved, site, public, truck_park]
    )
    residual = land.difference(protected)
    boundary_strip = (
        land.boundary.buffer(13).intersection(residual).difference(roads.buffer(3))
    )
    peripheral = boundary_strip.buffer(-1.8).buffer(1.35).intersection(residual)
    perimeter_beds = peripheral.difference(box(-1200, 315, 850, 820))
    perimeter_beds = perimeter_beds.difference(footprints["西侧堆场隔离绿带"].buffer(4))
    hardstand = residual.difference(perimeter_beds)
    apron_seams = []
    for x in range(-970, 700, 10):
        apron_seams.append(LineString([(x, -875), (x + 65, 550)]))
    for y in range(-880, 555, 9):
        apron_seams.append(LineString([(-970, y), (700, y - 77)]))
    joint_lines = (
        union_all(apron_seams)
        .intersection(hardstand)
        .buffer(0.045, quad_segs=1)
        .intersection(hardstand)
    )
    surface("Port service pavement", hardstand, 0.052, "yardstone")
    surface("Port expansion joints", joint_lines, 0.058, "joint")
    surface("Perimeter verges", perimeter_beds, 0.145, "lawn")
    surface(
        "Perimeter edge stones",
        perimeter_beds.boundary.buffer(0.18).intersection(residual),
        0.172,
        "limestone",
    )
    drain = roads.buffer(1.90).difference(roads.buffer(1.50)).intersection(hardstand)
    surface("Drainage channels", drain, 0.062, "gravel")
    # Satellite reference shows rows of stored boxes between the large solar hall and visitor lot.
    # Populate the unassigned backlot only, independently of simulation inventory.
    backlot = (
        box(86, -685, 258, -557).intersection(hardstand).difference(roads.buffer(5))
    )
    freight = []
    cargo_rng = random.Random(774)
    for j in range(6):
        for k in range(11):
            for row in range(2):
                x, y = 95 + k * 13.5, -569 - j * 20 + row * 2.9
                footprint = box(x - 6.15, y - 1.25, x + 6.15, y + 1.25)
                if backlot.contains(footprint) and cargo_rng.random() < 0.80:
                    freight.append(
                        [x, y, cargo_rng.choice([1, 1, 2]), cargo_rng.randrange(1000)]
                    )
    storage = []
    # Use the supplemental storage parcel by the solar hall. T and H yards carry
    # RTGs, so their static scenery must stay out of the crane travel envelope.
    staging_names = ["72"]
    # A light illustrative load for the unpopulated southern blocks. The middle
    # third is kept clear so these retain a different character from dense stacks.
    light_storage = ["S1", "SA", "2P", "2S", "2T", "W1", "W3"]
    for name in staging_names + light_storage:
        plot = yard_groups[name]
        usable = (
            plot.buffer(-3.5)
            .intersection(land)
            .difference(union_all([roads.buffer(4), truck_park, reserved, site]))
        )
        if usable.is_empty:
            continue
        origin = plot.centroid
        corners = list(plot.minimum_rotated_rectangle.exterior.coords)
        a, b = max(zip(corners, corners[1:]), key=lambda ab: math.dist(*ab))
        heading = math.atan2(b[1] - a[1], b[0] - a[0])
        flat = rotate(usable, -heading, origin=origin, use_radians=True)
        x0, y0, x1, y1 = flat.bounds
        for j in range(int((y1 - y0) / 5.5)):
            if j % 5 == 4:
                continue
            for k in range(int((x1 - x0) / 13.1)):
                x, y = x0 + 7 + 13.1 * k, y0 + 2.6 + 5.5 * j
                if (
                    name in light_storage
                    and (x1 - x0) * 0.38 < x - x0 < (x1 - x0) * 0.68
                ):
                    continue
                density = 0.36 if name in light_storage else 0.72
                if (
                    flat.contains(box(x - 6.1, y - 1.22, x + 6.1, y + 1.22))
                    and cargo_rng.random() < density
                ):
                    center = rotate(
                        Point(x, y), heading, origin=origin, use_radians=True
                    )
                    storage.append(
                        [
                            center.x,
                            center.y,
                            heading,
                            cargo_rng.choice([1, 1, 2, 2, 3]),
                            cargo_rng.randrange(10000),
                        ]
                    )
    assert all(
        roads.intersection(region).area < 0.001
        and bays.intersection(region).area < 0.001
        for region in (site, residual)
    )
    # Mass planting and groups of multi-stem trees only where the entire crown fits a bed.
    rng = random.Random(3417)
    plants = []
    plantable = (
        beds.difference(public.buffer(3).union(swales))
        .union(perimeter_beds)
        .buffer(-4.4)
    )
    for region in get_parts(plantable):
        if region.area < 65:
            continue
        x0, y0, x1, y1 = region.bounds
        for xx in range(math.floor(x0), math.ceil(x1), 11):
            for yy in range(math.floor(y0), math.ceil(y1), 10):
                x, y = xx + rng.uniform(-2.2, 2.2), yy + rng.uniform(-2.2, 2.2)
                if region.contains(Point(x, y)) and rng.random() < 0.67:
                    plants.append((x, y, rng.uniform(0.8, 1.35), rng.randrange(10000)))
    OUT.parent.mkdir(exist_ok=True)
    grasses = []
    for p in get_parts(swales):
        if p.area < 1:
            continue
        x0, y0, x1, y1 = p.bounds
        for i in range(int(p.area * 2)):
            x, y = rng.uniform(x0, x1), rng.uniform(y0, y1)
            if p.contains(Point(x, y)):
                grasses.append((x, y, rng.uniform(0.6, 1.3), rng.randrange(10000)))
    OUT.write_text(
        json.dumps(
            {
                "surfaces": meshes,
                "planting": plants,
                "grasses": grasses,
                "freight": freight,
                "storage": storage,
                "facilities": sites + buildings,
            },
            separators=(",", ":"),
        ),
        "utf8",
    )
    print(
        f"{len(meshes)} surfaces, {len(plants)} plant groups, {len(freight)} stored stacks. "
        f"Yards checked {len(yard_groups)}, residual treatment {residual.area:,.0f} m2; no overlap with roads or bays."
    )
    for name, line, _ in walk_checks:
        print(name, "door to roadside walk (m)", round(line.length, 2))
    for name, length, aisles in vehicle_checks:
        print(name, "driveway length (m)", length, "parking aisles", aisles)


if __name__ == "__main__":
    design()
