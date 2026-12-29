"""Bake Waisi's served ship and shared CAD rig for continuous WebGL playback.

Run with Kit's USD and NumPy on sys.path. Mesh positions are in metres in the
same deck-relative coordinates as the scanner. Only CAD geometry is baked,
never scan results, user settings, or a particular trajectory.
"""
from collections import defaultdict
import gzip
import json
from pathlib import Path
import struct

import numpy as np
from pxr import Usd, UsdGeom, UsdShade

from sim2real_ship_stage import ShipStage
from sim2real_ship_scene import imported_sts

OUTPUT = Path(__file__).resolve().parents[1] / 'web/smartport-ship-usd.bin'
AXIS = np.array([-1., 1., 1.])
CUBE = np.array([[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)])
FACES = np.array([[0, 2, 3], [3, 1, 0], [4, 5, 7], [7, 6, 4], [0, 1, 5], [5, 4, 0],
                  [2, 6, 7], [7, 3, 2], [0, 4, 6], [6, 2, 0], [1, 3, 7], [7, 5, 1]])


class Asset:
    def __init__(self):
        self.blocks = defaultdict(list)

    def emit(self, name, triangles, color):
        triangles = np.asarray(triangles, dtype=np.float32).reshape(-1, 3, 3)
        if not len(triangles):
            return
        if not np.isfinite(triangles).all():
            raise ValueError(f'Nonfinite vertex in {name}')
        # Interleaved xyz and normalized linear RGBA8, one color per triangle.
        data = np.empty((len(triangles), 3, 4), dtype='<f4')
        data[:, :, :3] = triangles
        rgb = np.clip(np.asarray(color).reshape(-1, 1, 3) * 255 + .5, 0, 255)
        rgba = data.view(np.uint8)
        rgba[:, :, 12:15] = rgb
        rgba[:, :, 15] = 255
        self.blocks[name].append(data.tobytes())

    def save(self, info, output=OUTPUT):
        groups = {}
        payload = bytearray()
        for name, pieces in self.blocks.items():
            start = len(payload) // 16
            payload.extend(b''.join(pieces))
            groups[name] = [start, len(payload) // 16 - start]
        meta = json.dumps(dict(info, groups=groups), separators=(',', ':')).encode()
        meta += b' ' * (-len(meta) % 4)
        raw = b'STSUSD01' + struct.pack('<I', len(meta)) + meta + payload
        output.write_bytes(gzip.compress(raw, compresslevel=5, mtime=0))
        print(groups, output.stat().st_size, 'bytes')


def _triangles(prim):
    if prim.IsA(UsdGeom.Cube):
        return CUBE * (UsdGeom.Cube(prim).GetSizeAttr().Get() / 2), FACES
    mesh = UsdGeom.Mesh(prim)
    vertices = np.asarray(mesh.GetPointsAttr().Get())
    counts = np.asarray(mesh.GetFaceVertexCountsAttr().Get(), dtype=np.int32)
    ids = np.asarray(mesh.GetFaceVertexIndicesAttr().Get())
    if np.all(counts == 3):
        return vertices, ids.reshape(-1, 3)
    starts = np.repeat(np.cumsum(counts) - counts, counts - 2)
    second = np.arange(len(starts)) + 1 + 2 * np.repeat(np.arange(len(counts)), counts - 2)
    return vertices, ids[np.column_stack((starts, second, second + 1))]


def _color(prim):
    mat = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()[0]
    if mat:
        for child in mat.GetPrim().GetChildren():
            value = child.GetAttribute('inputs:diffuseColor').Get()
            if value is not None:
                return value
    colors = UsdGeom.Gprim(prim).GetDisplayColorAttr().Get()
    return colors[0] if colors else (.29, .33, .36)


def _paint(prim, keep):
    base = _color(prim)
    subsets = [p for p in prim.GetChildren() if p.IsA(UsdGeom.Subset)]
    if not subsets:
        return base
    counts = np.asarray(prim.GetAttribute('faceVertexCounts').Get())
    colors = np.tile(base, (len(counts), 1))
    for subset in subsets:
        if subset.GetAttribute('elementType').Get() == 'face':
            colors[np.asarray(subset.GetAttribute('indices').Get())] = _color(subset)
    return np.repeat(colors, counts - 2, axis=0)[keep]


def _export(tree, inverse, group_for, emit):
    cache = UsdGeom.XformCache()
    for p in Usd.PrimRange(tree, Usd.TraverseInstanceProxies()):
        if not (p.IsA(UsdGeom.Mesh) or p.IsA(UsdGeom.Cube)):
            continue
        group = group_for(p.GetPath())
        if not group or UsdGeom.Imageable(p).ComputeVisibility() == 'invisible':
            continue
        matrix = np.asarray(cache.GetLocalToWorldTransform(p) * inverse)
        vertices, faces = _triangles(p)
        if not len(faces):
            continue
        vertices = (vertices @ matrix[:3, :3] + matrix[3, :3]) * AXIS
        # Collapse subpixel CAD tessellation. Keep submillimetre detail for
        # camera 104 and laser 110, visible at close range in the mount view.
        step = {'gantry': .055, 'trolley': .018, 'sensor': .0015}.get(group, .004)
        if np.ptp(vertices, axis=0).max() < step:
            continue
        cells = np.rint(vertices / step).astype(np.int32)
        _, first, mapping = np.unique(cells, axis=0, return_index=True, return_inverse=True)
        a, b, c = mapping.reshape(-1)[faces].T
        keep = (a != b) & (b != c) & (c != a)
        triangles = vertices[first][np.column_stack((a[keep], b[keep], c[keep]))]
        emit(group, triangles, _paint(p, keep))


def export_rig(scene, emit):
    c = scene.controller
    c.set_spreader_size(20)
    inverse = scene.deck_to_world.GetInverse()
    sensor = scene.scanner.sensor.GetParent().GetPath()
    moving = [op.path.GetPrimPath() for op, _, _ in c.parts['trolley']]
    head = c.spreader_prim.GetPath()

    def group(path):
        if path.HasPrefix(head):
            return None
        if path.HasPrefix(sensor):
            return 'sensor'
        return 'trolley' if any(path.HasPrefix(q) for q in moving) else 'gantry'

    _export(c.root, inverse, group, emit)
    for size, locked in ((20, False), (40, False), (20, True)):
        c.set_spreader_size(size)
        if locked:
            c.set_spreader_lock(True)
            c.tick(imported_sts.GUIDE_TRAVEL_S)
        name = 'locked' if locked else f'head{size}'
        _export(c.spreader_prim, inverse, lambda _: name, emit)
    # Load20 references the actual 20 ft prototype on the assigned ship.
    load = scene._loads[20][0]
    load.GetVisibilityAttr().Set(UsdGeom.Tokens.inherited)
    _export(load.GetPrim(), inverse, lambda _: 'load', emit)
    return {'origin': (np.asarray(inverse.Transform(scene.scanner.origin())) * AXIS).tolist(),
            'vessel': scene.scanner.vessel, 'deck': scene.scanner.deck_z}


def main():
    from sim2real_ship_environment import export_environment

    # STS_08–11 share a rig and a vessel. Their measured radar origins in
    # each run supply the different rail stations relative to the same deck.
    scene = ShipStage('STS_08')
    try:
        asset = Asset()
        info = export_rig(scene, asset.emit)
        export_environment(scene, asset.emit)
        asset.save(info)
    finally:
        scene.close()


if __name__ == '__main__':
    main()
