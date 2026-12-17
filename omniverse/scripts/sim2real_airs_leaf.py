"""Swing the SmartPort leaf on its physical hinges in a private USD layer."""

from math import cos, radians, sin

import numpy as np
from pxr import Gf, Sdf, UsdGeom, Vt


def _moving(name, x, z):
    # waisi_container_doors.door_geometry batches both leaves and the frame
    # by paint. The steel shafts run beyond the panel into fixed keepers.
    if name == 'M_9EA8AA':
        return True
    if name == 'M_738083' and x > 1.10:
        return False  # stationary hinge pins
    # The keeper ends are at .142 and 2.439, the panel at .145 and 2.435.
    return .143 < z < 2.438


def _edging(body, end, stretch):
    """Folded silver end caps on both leaves, interrupted at the lock seats."""
    stage = body.GetStage()
    mesh = UsdGeom.Mesh.Define(stage, body.GetPath().AppendChild('DoorEdging'))
    # Section in physical metres from the door end. The 33 mm top stays
    # outside the header at .030 and the lower flange sits on the panel.
    section = ((-.0045, 2.435), (.075 * stretch, 2.435), (.075 * stretch, 2.447),
               (.0285, 2.447), (.0285, 2.480), (-.0045, 2.480))
    points, counts, indices, colors = [], [], [], []
    backing = Gf.Vec3f(.016, .042, .076)
    silver = Gf.Vec3f(.68, .72, .74)
    n = len(section)
    for side in (-1, 1):
        for lo, hi in ((.030, .127), (.227, .562), (.662, 1.094)):
            start = len(points)
            for x in sorted((side * lo, side * hi)):
                for depth, z in section:
                    point = (x, -end + depth / stretch, z)
                    points.append(point)
            # Split the L-shaped end faces so fan triangulation cannot
            # bridge the recess under the header.
            for face in ((0, 1, 2, 3), (0, 3, 4, 5)):
                counts.extend((4, 4))
                colors.extend((backing, backing))
                indices.extend(start + i for i in reversed(face))
                indices.extend(start + n + i for i in face)
            for i in range(n):
                a, b = start + i, start + (i + 1) % n
                counts.append(4)
                indices.extend((a, b, b + n, a + n))
                colors.append(silver if i == 4 else backing)
    mesh.CreatePointsAttr(points)
    mesh.CreateFaceVertexCountsAttr(counts)
    mesh.CreateFaceVertexIndicesAttr(indices)
    mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
    mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(points))

    mesh.CreateDisplayColorPrimvar(UsdGeom.Tokens.uniform).Set(colors)
    return mesh.GetPrim()


class DoorLeaf:
    def __init__(self, body, stretch):
        end = {20: 3.029, 40: 6.096}[body.GetAttribute('smartPort:containerSizeFt').Get()]
        self.hinge = np.array([1.128, -end + .032], dtype=np.float32)
        self.stretch = stretch
        self.meshes = []
        self.angle = None
        edging = _edging(body, end, stretch)
        for group in ('Doors', 'DoorPrint', 'DoorEdging'):
            parent = body.GetChild(group)
            if not parent or not parent.IsActive():
                continue
            for prim in ([edging] if group == 'DoorEdging' else parent.GetChildren()):
                mesh = UsdGeom.Mesh(prim)
                points = np.array(mesh.GetPointsAttr().Get())
                name = prim.GetName()
                if group == 'Doors' and name == 'M_24292A':
                    # Keep only the fixed half of the full-width black backing.
                    points[points[:, 0] > 1.14, 0] = 0
                    mesh.GetPointsAttr().Set(Vt.Vec3fArray.FromNumpy(points))
                    continue
                mask = np.array([x > 0 and (group != 'Doors' or _moving(name, x, z))
                                 for x, _, z in points])
                if mask.any():
                    # Always rotate from rest, in metres even on the 45 ft asset.
                    offsets = points[mask, :2] - self.hinge
                    offsets[:, 1] *= stretch
                    self.meshes.append((mesh.GetPointsAttr(), mesh.GetExtentAttr(), points, mask, offsets))

    def set_angle(self, angle):
        if self.angle == angle:
            return
        self.angle = angle
        c, s = cos(radians(angle)), sin(radians(angle))
        rotation = np.array([[c, s / self.stretch], [-s, c / self.stretch]], dtype=np.float32)
        with Sdf.ChangeBlock():
            for attr, extent, points, mask, offsets in self.meshes:
                points[mask, :2] = offsets @ rotation + self.hinge
                vertices = Vt.Vec3fArray.FromNumpy(points)
                attr.Set(vertices)
                extent.Set(UsdGeom.PointBased.ComputeExtent(vertices))
