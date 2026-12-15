"""Replace the old end-frame parts on the shared Waisi container meshes."""
from math import cos, sin, tau

import numpy as np
from pxr import UsdGeom, Vt


def rebuild(mesh, feet):
    end = {20: 3.029, 40: 6.096}[feet]
    points = np.asarray(mesh.GetPointsAttr().Get())
    counts = np.asarray(mesh.GetFaceVertexCountsAttr().Get())
    indices = np.asarray(mesh.GetFaceVertexIndicesAttr().Get())
    colors = np.asarray(mesh.GetDisplayColorAttr().Get())
    starts = np.cumsum(np.r_[0, counts[:-1]])
    low = np.minimum.reduceat(points[indices], starts, axis=0)
    high = np.maximum.reduceat(points[indices], starts, axis=0)
    # The door meshes sit in the first 180 mm. Leave the shell, corner
    # castings, corrugations and the opposite end of the box untouched.
    old = ((high[:, 1] < -end + .18) & (low[:, 0] > -1.15) & (high[:, 0] < 1.15)
           & (low[:, 2] > .03) & (high[:, 2] < 2.47))
    if old.sum() != 186 or len(colors) != len(counts):
        raise ValueError(f'Unexpected base door geometry on {mesh.GetPath()}')
    retained, remapped = np.unique(indices[np.repeat(~old, counts)], return_inverse=True)
    xyz, sizes, faces, rgb = points[retained].tolist(), counts[~old].tolist(), remapped.tolist(), colors[~old].tolist()
    door, door_counts, door_indices, door_colors = door_geometry(end, colors[0])
    faces.extend(len(xyz) + index for index in door_indices)
    xyz.extend(door)
    sizes.extend(door_counts)
    rgb.extend(door_colors)
    verts = Vt.Vec3fArray.FromNumpy(np.asarray(xyz, dtype=np.float32))
    bounds = UsdGeom.PointBased.ComputeExtent(verts)
    if not np.allclose(bounds, mesh.GetExtentAttr().Get(), atol=1e-5):
        raise ValueError(f'End-frame dimensions changed on {mesh.GetPath()}')
    mesh.GetPointsAttr().Set(verts)
    mesh.GetFaceVertexCountsAttr().Set(sizes)
    mesh.GetFaceVertexIndicesAttr().Set(faces)
    mesh.GetDisplayColorPrimvar().Set(Vt.Vec3fArray.FromNumpy(np.asarray(rgb, dtype=np.float32)))


def door_geometry(end, base_color):
    """Build the shared door assembly in the local frame of a bottom-centred box."""
    xyz, sizes, faces, rgb = [], [], [], []
    paint = np.asarray(base_color) * .80
    rail = paint * .70
    rubber = (.018, .022, .023)
    steel = (.34, .39, .40)
    collar = (.17, .215, .228)
    gloss = (.53, .58, .58)

    def part(vertices, polygons, color):
        offset = len(xyz)
        xyz.extend((x, y-end, z) for x,y,z in vertices)
        for polygon in polygons:
            sizes.append(len(polygon))
            faces.extend(offset+j for j in polygon)
            rgb.append(color)

    def block(x, y, z, w, depth, h, color):
        verts = [(x+sx*w/2, y+sy*depth/2, z+sz*h/2)
                 for sz in (-1, 1) for sx,sy in ((-1,-1), (1,-1), (1,1), (-1,1))]
        part(verts, ((3,2,1,0), (4,5,6,7), (0,1,5,4), (1,2,6,5), (2,3,7,6), (3,0,4,7)), color)

    def rod(x, y, z, radius, h, color):
        n = 10
        vertices = [(x+radius*cos(tau*i/n), y+radius*sin(tau*i/n), z+dz)
                    for dz in (-h/2, h/2) for i in range(n)]
        sides = [(i, (i+1)%n, n+(i+1)%n, n+i) for i in range(n)]
        part(vertices, [*sides, range(n-1,-1,-1), range(n,2*n)], color)

    # Looking into -Y from outside, depths increase into the container.
    block(0, .104, 1.29, 2.285, .081, 2.36, rubber)
    for z in (.068, 2.52):
        block(0, .088, z, 2.114, .116, .13, rail)
    for side in (-1, 1):
        block(side*1.151, .095, 1.295, .09, .115, 2.352, rail)
        block(side*.562, .091, 1.29, 1.064, .056, 2.29, paint)
        block(side*.037, .059, 1.29, .025, .029, 2.29, rail)
        # Shallow folded steel ribs with sloping edges, leaving a flat ID band.
        for z in (.301, .775, 1.585, 2.211, 2.32):
            profile = ((.065,-.052), (.042,-.022), (.042,.022), (.065,.052))
            verts = [(side*.562+dx, depth, z+dz) for dx in (-.508,.508) for depth,dz in profile]
            part(verts, ((0,4,5,1), (1,5,6,2), (2,6,7,3), (0,1,2,3), (7,6,5,4)), rail)
        for z in (.315, .952, 1.577, 2.307):
            block(side*1.046, .038, z, .191, .026, .061, rail)
            rod(side*1.128, .032, z, .022, .106, collar)
            for x in (.983, 1.048):
                rod(side*x, .024, z, .009, .019, steel)
        # Two full-height locking bars per leaf with keepers, guides and handles.
        for x in (side*.177, side*.612):
            rod(x, .031, 1.29, .0165, 2.384, steel)
            for z in (.106, 2.475):
                block(x, .029, z, .095, .052, .072, collar)
                block(x+side*.026, .018, z, .057, .028, .026, gloss)
            for z in (.207, .807, 1.576, 2.366):
                block(x, .045, z, .086, .039, .033, collar)
                rod(x, .031, z, .024, .048, steel)
            block(x, .026, .503, .064, .047, .067, collar)
            block(x+side*.128, .013, .493, .282, .021, .024, steel)
            block(x+side*.224, .033, .496, .066, .05, .089, collar)
            block(x+side*.224, .008, .496, .022, .013, .045, gloss)
        # Short diagonal caution strips on the header at both corners.
        x = side*.862
        block(x, .027, 2.523, .361, .009, .083, rubber)
        for i in range(4):
            a = x - .16 + .082*i
            part([(a,.021,2.485), (a+.04,.021,2.485), (a+.081,.021,2.56), (a+.041,.021,2.56)],
                 [(0,1,2,3)], (.97,.58,.015))

    return xyz, sizes, faces, rgb
