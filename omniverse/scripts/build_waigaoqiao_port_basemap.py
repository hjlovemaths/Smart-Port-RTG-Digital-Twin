"""Extract the north-up equipment basemap from the composed Waigaoqiao USD stage."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from functools import lru_cache
from hashlib import sha256
from math import hypot
from pathlib import Path
import json

from build_waigaoqiao_ground import LAND_OUTLINE, MAP_ROOT, ORIGIN, PROJECT_ROOT, east_north, strip
from build_waigaoqiao_parking import PARKING_MARKINGS, PARKING_PATH
from waigaoqiao_iecs import LocalENU, shapefile_features


SURVEY_STAGE = PROJECT_ROOT / "outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda"
BASENAME = "smartport-port-basemap.json"
RESOURCE = PROJECT_ROOT / "omniverse/web" / BASENAME
VIEWBOX_SIZE = 10000
MARGIN_M = 36
LAYER_KINDS = ("land", "quay", "bridge", "road", "structure", "marking-white", "marking-yellow", "quay-rail")
GROUND_ROLES = {"MainlineQuay": "quay", "Approaches": "bridge", "Roads": "road"}
MARKING_NAMES = {"WhiteMarkings": "marking-white", "YellowMarkings": "marking-yellow",
                 "PortDirectionalArrows": "marking-white"}
QUAY_MARKING_ROLES = {"QuayLaneWhite": "marking-white", "QuayLaneYellow": "marking-yellow"}


@lru_cache(maxsize=1)
def basemap_metadata():
    """Provide the common bounds and immutable URL without adding paths to pose polls."""
    payload = RESOURCE.read_bytes()
    return tuple(json.loads(payload)["bounds_m"]), f"/static/{BASENAME}?v={sha256(payload).hexdigest()[:12]}"


def signed_area(points):
    return .5 * sum(ax * by - bx * ay for (ax, ay), (bx, by) in zip(points, points[1:] + points[:1]))


def horizontal_faces(prim, transforms):
    """Read deck or paint faces, excluding vertical risers and undersides."""
    from pxr import Gf, UsdGeom

    mesh = UsdGeom.Mesh(prim)
    transform = transforms.GetLocalToWorldTransform(prim)
    points = [transform.Transform(Gf.Vec3d(p)) for p in mesh.GetPointsAttr().Get()]
    top = max(p[2] for p in points)
    xy = [(round(p[0], 3), round(p[1], 3)) for p in points]
    indices = list(mesh.GetFaceVertexIndicesAttr().Get())
    start = 0
    for count in mesh.GetFaceVertexCountsAttr().Get():
        face = indices[start:start + count]
        start += count
        if count < 3 or any(top - points[i][2] > .0001 for i in face):
            continue
        ring = [xy[i] for i in face]
        area = signed_area(ring)
        if abs(area) > .000001:
            yield ring if area > 0 else list(reversed(ring))


def mesh_outlines(faces):
    """Cancel the shared edges of the authored pavement triangles."""
    links = defaultdict(Counter)
    for face in faces:
        for a, b in zip(face, face[1:] + face[:1]):
            if a == b:
                continue
            if a in links.get(b, ()):
                links[b][a] -= 1
                if not links[b][a]:
                    del links[b][a]
                if not links[b]:
                    del links[b]
            else:
                links[a][b] += 1
    while links:
        start = point = next(iter(links))
        ring = []
        while point in links:
            ring.append(point)
            successor = min(links[point])
            links[point][successor] -= 1
            if not links[point][successor]:
                del links[point][successor]
            if not links[point]:
                del links[point]
            point = successor
            if point == start:
                break
        if point == start and len(ring) >= 3:
            yield ring


def simplify(points, tolerance):
    """Remove sub-metre detail from closed pavement outlines."""
    closed = [*points, points[0]]
    keep = {0, len(points)}
    pending = [(0, len(points))]
    while pending:
        first, last = pending.pop()
        ax, ay = closed[first]
        bx, by = closed[last]
        dx, dy = bx - ax, by - ay
        length = hypot(dx, dy)
        farthest, error = first, tolerance
        for index in range(first + 1, last):
            x, y = closed[index][0] - ax, closed[index][1] - ay
            if length:
                ratio = max(0., min(1., (x * dx + y * dy) / length**2))
                distance = hypot(x - ratio * dx, y - ratio * dy)
            else:
                distance = hypot(x, y)
            if distance > error:
                farthest, error = index, distance
        if farthest != first:
            keep.add(farthest)
            pending.extend(((first, farthest), (farthest, last)))
    return [closed[i] for i in sorted(keep)[:-1]]


def stage_polygons(stage):
    from pxr import Gf, UsdGeom
    from waigaoqiao_runtime import yard_records

    layers = defaultdict(list, land=[list(map(east_north, LAND_OUTLINE))])
    transforms = UsdGeom.XformCache()
    roads = []
    for prim in stage.GetDefaultPrim().GetChildren():
        if not prim.IsA(UsdGeom.Mesh):
            continue
        role = prim.GetAttribute("userProperties:site_role").Get()
        kind = GROUND_ROLES.get(role)
        if kind == "road":
            roads.extend(horizontal_faces(prim, transforms))
        elif kind:
            layers[kind].extend(mesh_outlines(horizontal_faces(prim, transforms)))
        elif prim.GetName() in MARKING_NAMES:
            layers[MARKING_NAMES[prim.GetName()]].extend(horizontal_faces(prim, transforms))
    if quay := stage.GetPrimAtPath("/World/QuayLaneMarkings"):
        for prim in quay.GetChildren():
            role = prim.GetAttribute("userProperties:site_role").Get()
            if role in QUAY_MARKING_ROLES:
                layers[QUAY_MARKING_ROLES[role]].extend(horizontal_faces(prim, transforms))
    if parking := stage.GetPrimAtPath(PARKING_PATH):
        if pavement := parking.GetChild("Pavement"):
            roads.extend(horizontal_faces(pavement, transforms))
        for name in PARKING_MARKINGS:
            if marking := parking.GetChild(name):
                layers["marking-white"].extend(horizontal_faces(marking, transforms))
    rails = UsdGeom.BasisCurves.Get(stage, "/World/WaigaoqiaoProjectRails")
    if rails:
        transform = transforms.GetLocalToWorldTransform(rails.GetPrim())
        points = [tuple(transform.Transform(Gf.Vec3d(point))[:2]) for point in rails.GetPointsAttr().Get()]
        width = rails.GetWidthsAttr().Get()[0]
        start = 0
        for count in rails.GetCurveVertexCountsAttr().Get():
            track = points[start:start + count]
            layers["quay-rail"].extend(strip(a, b, width) for a, b in zip(track, track[1:]))
            start += count
    layers["road"].extend(mesh_outlines(roads))
    convert = LocalENU(*ORIGIN)
    for _, parts in shapefile_features(MAP_ROOT / "obj_platform.shp"):
        layers["structure"].extend([convert(p) for p in part] for part in parts if len(part) >= 3)
    for yard in yard_records(stage):
        layers["bounds-only"].append(list(yard.GetAttribute("iecs:bayCornersENU").Get()))
    return layers


def make_path(polygons, limits, kind):
    xmin, ymin, xmax, ymax = limits
    sx, sy = VIEWBOX_SIZE / (xmax - xmin), VIEWBOX_SIZE / (ymax - ymin)
    path = []
    for ring in polygons:
        if kind not in ("marking-white", "marking-yellow", "quay-rail"):
            if abs(signed_area(ring)) < .16:
                continue
            ring = simplify(ring, .27)
        if len(ring) >= 3:
            points = " ".join(f"{round((x - xmin) * sx)} {round((ymax - y) * sy)}" for x, y in ring)
            path.append(f"M{points}Z")
    return "".join(path)


def build(stage_path, output):
    from pxr import Usd

    stage = Usd.Stage.Open(str(stage_path))
    polygons = stage_polygons(stage)
    if any(not polygons[kind] for kind in LAYER_KINDS):
        raise ValueError(f"{stage_path} does not contain the full surveyed port")
    points = [p for parts in polygons.values() for ring in parts for p in ring]
    xs, ys = zip(*points)
    limits = [min(xs) - MARGIN_M, min(ys) - MARGIN_M, max(xs) + MARGIN_M, max(ys) + MARGIN_M]
    data = {"bounds_m": limits, "layers": [
        {"kind": kind, "path": make_path(polygons[kind], limits, kind)} for kind in LAYER_KINDS
    ]}
    Path(output).write_text(json.dumps(data, separators=(",", ":")) + "\n", encoding="utf-8")
    return data


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, default=SURVEY_STAGE)
    parser.add_argument("--output", type=Path, default=RESOURCE)
    args = parser.parse_args()
    build(args.stage, args.output)
