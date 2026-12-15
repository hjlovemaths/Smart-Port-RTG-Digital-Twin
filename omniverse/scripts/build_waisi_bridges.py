"""Add visual supports and edge protection to the five surveyed Waisi approach bridges."""

from math import ceil, cos, degrees, sin, tau

import numpy as np
from pxr import Gf, Usd, UsdGeom

from build_waigaoqiao_ground import QUAY_ANGLE, quay_coordinates
from build_waisi_quay_detail import BASE, LOOKS, SCENES, Parts, create_looks, make_instances

ROOT = "/World/WaisiBridgeDetail"
OUTPUT = SCENES / "waisi_bridges.usdc"
MATERIALS = {
    **{key: LOOKS[key] for key in ("Ochre", "Iron", "Paint", "Galvanized")},
    "Concrete": ("92938C", .86, 0.),
    "Curb": ("ACA99F", .8, 0.),
    "Salt": ("A19D8C", .87, 0.),
    "Damp": ("63655B", .67, 0.),
    "Tide": ("464B41", .52, 0.),
}
# Clear of the transverse feeder junctions and the flared roads onto the quay.
# Distances along +Y in the rotated local frame used by deck_outline.
SPANS = ((516., 682.), (500., 661.), (502., 674.), (510., 682.), (500., 674.))


def deck_profile(bridge, start, end):
    """Recover the paired shoulder stations from the wall subset, ignoring pavement cuts."""
    transform = np.asarray(UsdGeom.XformCache().GetLocalToWorldTransform(bridge))
    vertices = np.array(bridge.GetAttribute("points").Get()) @ transform[:3, :3] + transform[3, :3]
    faces = np.array(bridge.GetChild("WGQ_Quay_Wall").GetAttribute("indices").Get())
    counts = np.array(bridge.GetAttribute("faceVertexCounts").Get())
    indices = np.array(bridge.GetAttribute("faceVertexIndices").Get())
    origins = (np.cumsum(counts)-counts)[faces]
    rim = vertices[indices[origins]]
    x, y = quay_coordinates(rim[:, :2].T)
    rows = np.column_stack((x, y))[(y > start-5) & (y < end+5)]
    pairs = rows[np.argsort(rows[:, 1])].reshape(-1, 2, 2)
    stations = pairs[:, :, 1].mean(axis=1)
    widths = np.sort(pairs[:, :, 0], axis=1)
    if (np.abs(pairs[:, 0, 1] - pairs[:, 1, 1]).max() > .002
            or np.max(np.abs(np.diff(widths, axis=0))) > .7
            or np.min(widths[:, 1]-widths[:, 0]) < 18):
        raise ValueError(f"Recheck the straight span and junctions at {bridge.GetPath()}")
    return stations, widths.T, vertices[:, 2].min(), vertices[:, 2].max()


def pile(top, water):
    """Cast pile with irregular high-water mark, damp concrete and algae."""
    parts = Parts()

    def ring(z, radius, variation=0.):
        return [(radius*cos(a), radius*sin(a), z + variation*(sin(3*a) + .53*cos(7*a)))
                for a in (tau*i/20 for i in range(20))]

    low = ring(water+.52, .56, .054)
    high = ring(water+1.21, .56, .039)
    salt = ring(water+1.28, .56, .029)
    parts.loft("Tide", [ring(water-1., .56), low])
    parts.loft("Damp", [low, high])
    parts.loft("Salt", [high, salt])
    parts.loft("Concrete", [salt, ring(top-.3, .56), ring(top, .76)])
    return parts


def pier(parts, left, right, y, soffit, piles):
    """A transverse cap with chamfered ends carried by four or five piles."""
    width = right-left
    n = 5 if width > 22 else 4
    top = soffit-.91
    sections = []
    for z, margin in ((top, 1.15), (top+.4, .49), (soffit, .49)):
        sections.append([(left+margin, y-.94, z), (right-margin, y-.94, z),
                         (right-margin, y+.94, z), (left+margin, y+.94, z)])
    parts.loft("Concrete", sections)
    for x in np.linspace(left+2.12, right-2.12, n):
        piles.append((x, y, 0.))


def protection(parts, stations, edge, side, start, end, deck):
    """Sweep the barrier along the actual shoulder. All widths are inside the 0.70 m verge."""
    def x(y):
        return np.interp(y, stations, edge)

    nodes = [start, *stations[(stations > start) & (stations < end)], end]

    def sweep(name, profile):
        # A clockwise x,z cross-section has its outward end normal along +Y.
        if side == -1:
            profile = profile[::-1]
        parts.loft(name, [[(x(y)+side*u, y, deck+z) for u, z in profile] for y in nodes])

    sweep("Curb", [(.04, 0.), (.04, .26), (.35, .26), (.43, .08), (.43, 0.)])
    sweep("Galvanized", [(.145, 1.03), (.145, 1.14), (.255, 1.14), (.255, 1.03)])
    # Folded steel W-beam with a returned lip on the road side.
    outer = [(.254, .48), (.345, .55), (.345, .605), (.27, .665),
             (.345, .725), (.345, .78), (.254, .85)]
    sweep("Galvanized", outer + [(u+.015, z) for u, z in reversed(outer)])
    count = max(1, ceil((end-start)/2.9))
    for i, y in enumerate(np.linspace(start+.11, end-.11, count+1)):
        u = x(y)+side*.20
        parts.box("Iron", (u, y, deck+.277), (.208, .19, .034))
        parts.box("Galvanized", (u, y, deck+.66), (.11, .105, .75))
        if i % 3 == 0 or i == count:
            parts.box("Iron", (u+side*.07, y, deck+.94), (.19, .055, .131))
            for direction, finish in ((1, "Paint"), (-1, "Ochre")):
                parts.box(finish, (u+side*.07, y+direction*.033, deck+.94), (.145, .014, .087))


def build(output=OUTPUT):
    site = Usd.Stage.Open(str(BASE), Usd.Stage.LoadNone)
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    root = UsdGeom.Xform.Define(stage, ROOT)
    root.AddRotateZOp(UsdGeom.XformOp.PrecisionDouble).Set(degrees(QUAY_ANGLE))
    root.GetPrim().SetDocumentation("Illustrative approach bridge supports and barriers. No collision geometry.")
    create_looks(stage, ROOT, MATERIALS)
    poses = UsdGeom.XformCache()
    lights = site.GetPrimAtPath("/World/WaigaoqiaoReferenceFacilities/Lighting/Road")
    poles = [quay_coordinates(poses.GetLocalToWorldTransform(p).ExtractTranslation()[:2])
             for p in lights.GetChildren()]
    water = site.GetPrimAtPath("/World/Water")
    sea = poses.GetLocalToWorldTransform(water).Transform(Gf.Vec3d(water.GetAttribute("points").Get()[0]))[2]
    piles = []
    for i, (start, end) in enumerate(SPANS, 1):
        key = f"Bridge_{i:02}"
        bridge = site.GetPrimAtPath("/World/" + key)
        stations, edges, soffit, deck = deck_profile(bridge, start, end)
        if abs(soffit + 1.7) > .001 or abs(deck + .012) > .001 or abs(sea+5.4) > .05:
            raise ValueError(f"Unexpected deck or water level for {key}")
        parts = Parts()
        for y in np.linspace(start+4, end-4, 8):
            left, right = (np.interp(y, stations, edge) for edge in edges)
            pier(parts, left, right, y, soffit, piles)
        for side, edge in zip((1, -1), edges):
            # Split both curb and rails around each actual lamp foundation.
            previous = start
            for x, y in sorted(poles, key=lambda p: p[1]):
                if start-.72 < y < end+.72 and abs(x-np.interp(y, stations, edge)) < 1.1:
                    if y-.72 > previous+.5:
                        protection(parts, stations, edge, side, previous, y-.72, deck)
                    previous = y+.72
            if end > previous+.5:
                protection(parts, stations, edge, side, previous, end, deck)
        parts.emit(stage, ROOT + "/" + key, ROOT, MATERIALS)
    make_instances(stage, ROOT + "/Piles", pile(soffit-.91, sea), piles, ROOT, MATERIALS)
    if not stage.GetRootLayer().Export(str(output)):
        raise OSError(output)


if __name__ == "__main__":
    build()
