"""Extract a private Waisi CAD/ship snapshot for the Sim2Real scan worker.

All geometry is in metres. X increases with seaward trolley travel, Y with
gantry travel along the ship, and Z is height above the ship's main deck.
Axis readbacks and limits retain the crane's own reference levels.
"""

import sys
from pathlib import Path

import numpy as np
from pxr import Gf, Usd, UsdGeom


_OMNIVERSE = Path(__file__).resolve().parents[1]
for _folder in (_OMNIVERSE / "scripts", _OMNIVERSE / "extensions" / "smartport.agent_panel"):
    if str(_folder) not in sys.path:
        sys.path.append(str(_folder))

from smartport.agent_panel import cad_ship_scan, imported_sts


def _xyz(value):
    return [round(float(v), 6) for v in value]


def _bounds(low, high):
    return {"min": _xyz(low), "max": _xyz(high)}


def _cube_range(prim, matrix):
    half = Gf.Vec3d(UsdGeom.Cube(prim).GetSizeAttr().Get() / 2)
    return Gf.BBox3d(Gf.Range3d(-half, half), matrix).ComputeAlignedRange()


def _vertices(prim, matrix):
    """Transform mesh points directly, avoiding a second world-AABB rotation."""
    transform = np.asarray(matrix)
    return np.asarray(prim.GetAttribute("points").Get()) @ transform[:3, :3] + transform[3, :3]


def _rig(scanner, world_to_scan, origin):
    """Measure the 20 ft scan configuration on the private stage."""
    stage = scanner.stage
    mount = scanner.sensor.GetParent()
    cameras = [p for p in mount.GetChildren() if p.GetDisplayName().startswith("DS-2CD")]
    targets = scanner.root.GetRelationship("sts:trolleyParts").GetTargets()
    frames = [p for p in map(stage.GetPrimAtPath, targets) if p and p.GetDisplayName().startswith("小车架02")]
    if "104" not in mount.GetDisplayName() or len(cameras) != 1 or len(frames) != 1:
        raise ValueError(f"{scanner.crane} 未找到唯一的小车架或与激光 110 同架的相机 104。")
    camera, trolley = cameras[0], frames[0]
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])

    def centre_offset(part):
        centre = bounds.ComputeWorldBound(part).ComputeAlignedRange().GetMidpoint()
        return _xyz(world_to_scan.Transform(centre) - origin)

    controller = imported_sts.Controller(stage, scanner.crane)
    try:
        controller.set_spreader_size(20)
        locks = [world_to_scan.Transform(p) for p in controller.cargo_lock_points()]
        centre = sum(locks, Gf.Vec3d(0)) / len(locks)
        transforms = UsdGeom.XformCache()
        parts = []
        for prim in Usd.PrimRange(controller.spreader_prim, Usd.TraverseInstanceProxies()):
            if not prim.IsA(UsdGeom.Boundable) or UsdGeom.Imageable(prim).ComputeVisibility() == "invisible":
                continue
            matrix = transforms.GetLocalToWorldTransform(prim) * world_to_scan
            if prim.IsA(UsdGeom.Mesh):
                parts.append(_vertices(prim, matrix))
            elif prim.IsA(UsdGeom.Cube):
                box = _cube_range(prim, matrix)
                parts.append([box.GetMin(), box.GetMax()])
        points = np.concatenate(parts)
        cables = scanner.root.GetChild("HongKongSpreader").GetChild("SuspensionCables")
        matrix = transforms.GetLocalToWorldTransform(cables) * world_to_scan
        ends = _vertices(cables, matrix) - np.asarray(origin)
        return {
            "sensorPath": str(scanner.sensor.GetPath()),
            "cameraPath": str(camera.GetPath()),
            "cameraOffset": centre_offset(camera),
            "trolleyOffset": centre_offset(trolley),
            # Offset to the centre of the four cargo locks at container roof level.
            "spreaderOffset": _xyz(centre - origin),
            "spreaderSize": _xyz(np.ptp(points, axis=0)),
            "spreaderBelowLock": round(float(centre[2] - points[:, 2].min()), 6),
            "hangers": [{"bottom": _xyz(bottom), "top": _xyz(top)}
                        for bottom, top in zip(ends[::2], ends[1::2])],
        }
    finally:
        controller.close()


def _cargo(ship, matrix_for, y_min, y_max):
    """Keep deck cargo in the scan corridor and build the row grid ship-wide."""
    rows, boxes = {}, []
    prims = iter(Usd.PrimRange(ship.GetChild("Model"), Usd.TraverseInstanceProxies()))
    for prim in prims:
        if not prim.HasAttribute("ship:location"):
            continue
        prims.PruneChildren()
        tier = prim.GetAttribute("ship:tier").Get()
        if tier < 82 or UsdGeom.Imageable(prim).ComputeVisibility() == "invisible":
            continue
        row = prim.GetAttribute("ship:row").Get()
        matrix = matrix_for(prim)
        rows[row] = round(matrix.ExtractTranslation()[0], 6)
        half = prim.GetAttribute("ship:displayDimensions").Get() / 2
        extent = Gf.BBox3d(Gf.Range3d(-half, half), matrix).ComputeAlignedRange()
        low, high = extent.GetMin(), extent.GetMax()
        if high[1] < y_min or low[1] > y_max:
            continue
        boxes.append({
            "location": prim.GetAttribute("ship:location").Get(),
            "bay": prim.GetAttribute("ship:bay").Get(),
            "row": row,
            "tier": tier,
            "feet": prim.GetAttribute("ship:sizeFt").Get(),
            **_bounds(low, high),
        })
    grid = sorted(({"number": k, "x": v} for k, v in rows.items()), key=lambda row: row["x"])
    return grid, boxes


def _obstacles(ship, matrix_for, y_min, y_max):
    """Separate surfaces keep the open spaces between covers and railings visible."""
    obstacles = []

    def add(kind, low, high):
        if low[1] <= y_max and high[1] >= y_min:
            obstacles.append({"kind": kind, **_bounds(low, high)})

    # Only the parallel-sided midship section is within reach of STS_08–11.
    # Use its actual top and side limits without including the raised bow/stern.
    hull = ship.GetChild("Hull").GetChild("ContinuousTopsides")
    points = _vertices(hull, matrix_for(hull))
    midship = points[(points[:, 1] >= y_min) & (points[:, 1] <= y_max)]
    add("deck", [midship[:, 0].min(), y_min, midship[:, 2].min()],
        [midship[:, 0].max(), y_max, midship[:, 2].max()])

    for group in ("Hatches", "Deck", "Bridge"):
        for prim in Usd.PrimRange(ship.GetChild(group)):
            if not prim.IsA(UsdGeom.Boundable) or UsdGeom.Imageable(prim).ComputeVisibility() == "invisible":
                continue
            name = prim.GetName()
            matrix = matrix_for(prim)
            if prim.IsA(UsdGeom.Cube):
                if group == "Hatches":
                    kind = "cover" if name.startswith("Cover") else "coaming"
                else:
                    kind = "bridge" if group == "Bridge" else "walkway"
                box = _cube_range(prim, matrix)
                add(kind, box.GetMin(), box.GetMax())
            elif name.startswith("Rail"):
                # Each Waisi rail tube has a ring of eight vertices at either end.
                for tube in _vertices(prim, matrix).reshape(-1, 16, 3):
                    add("rail", tube.min(axis=0), tube.max(axis=0))
            elif group == "Bridge" and prim.IsA(UsdGeom.Mesh):
                ladder = _vertices(prim, matrix)
                add("bridge", ladder.min(axis=0), ladder.max(axis=0))
    return obstacles


def load_scene(crane: str = "STS_08") -> dict:
    """Return JSON data only. Offsets and cable endpoints are relative to the
    EMX at the home pose. A bay's gantry value centres the EMX over that bay.
    Subtract spreaderOffset[1] to centre the locks instead. The lock plane's
    height relative to the deck is the hoist readback minus deckWorldZ.
    """
    if crane not in ("STS_08", "STS_09", "STS_10", "STS_11"):
        raise ValueError("船扫支持 STS_08～STS_11。")
    mask = Usd.StagePopulationMask()
    mask.Add(f"{imported_sts.CRANE_ROOT}/{crane}")
    mask.Add("/World/PortPopulation/Berths")
    stage = Usd.Stage.OpenMasked(str(_OMNIVERSE / "scenes" / "waisi.usda"), mask)
    scanner = cad_ship_scan.Scanner(stage, crane)
    ship = stage.GetPrimAtPath(scanner.vessel)
    frame = Gf.Matrix4d(1).SetScale(Gf.Vec3d(-1, 1, 1))
    frame.SetTranslateOnly(Gf.Vec3d(0, 0, -ship.GetAttribute("ship:deckZ").Get()))
    world_to_scan = scanner.world_to_ship * frame
    origin = world_to_scan.Transform(scanner.origin())
    home = imported_sts.positions(scanner.root)
    limits = {axis: list(pair) for axis, pair in imported_sts.limits(scanner.root).items()}
    default_bay = scanner.demo_targets()[0]
    gantry_min, gantry_max = limits["gantry"]
    # Include two neighbouring 20 ft pitches plus another half for the outer edge.
    margin = 5 * default_bay.half_pitch
    y_home = origin[1] - home["gantry"]
    y_min, y_max = y_home + gantry_min - margin, y_home + gantry_max + margin
    bays = []
    for bay in scanner.bays:
        if y_min <= bay.y <= y_max:
            gantry = bay.y - y_home
            bays.append({"number": bay.number, "y": round(bay.y, 6),
                         "halfPitch": round(bay.half_pitch, 6), "gantry": round(gantry, 6),
                         "reachable": gantry_min <= gantry <= gantry_max})
    transforms = UsdGeom.XformCache()

    def matrix_for(prim):
        return transforms.GetLocalToWorldTransform(prim) * world_to_scan

    rows, boxes = _cargo(ship, matrix_for, y_min, y_max)
    return {
        "crane": crane, "vessel": ship.GetName(), "vesselPath": str(ship.GetPath()),
        "beam": ship.GetAttribute("ship:beamMeters").Get(),
        "length": ship.GetAttribute("ship:lengthMeters").Get(),
        "deckWorldZ": scanner.deck_z, "origin": _xyz(origin),
        "home": home, "limits": limits, "defaultBay": default_bay.number,
        "bays": bays, "rows": rows, "boxes": boxes,
        "obstacles": _obstacles(ship, matrix_for, y_min, y_max),
        **_rig(scanner, world_to_scan, origin),
    }
