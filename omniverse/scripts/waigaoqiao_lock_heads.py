"""Articulate the four red lock heads in the flattened Blender survey export."""

import math

from pxr import Gf, Usd, UsdGeom, UsdShade

# Length below the exported tip datum. The extra shank reach leaves the
# yellow side plates above the roof when the head is inside the casting.
PIN_EXTENSION = .045


def prepare_lock_heads(stage, spreader, fittings, cache):
    subset = next(p for p in Usd.PrimRange(spreader) if p.GetName() == 'rtg_spreader_twistlock_red')
    mesh = UsdGeom.Mesh(subset.GetParent())
    points = mesh.GetPointsAttr().Get()
    indices = mesh.GetFaceVertexIndicesAttr().Get()
    counts = mesh.GetFaceVertexCountsAttr().Get()
    red = set(subset.GetAttribute('indices').Get())
    material, _ = UsdShade.MaterialBindingAPI(subset).ComputeBoundMaterial()
    fitting_world = cache.GetLocalToWorldTransform(fittings)
    mesh_to_box = cache.GetLocalToWorldTransform(mesh.GetPrim()) * fitting_world.GetInverse()
    box_to_mesh = mesh_to_box.GetInverse()
    box_to_spreader = fitting_world * cache.GetLocalToWorldTransform(spreader).GetInverse()
    holes = fittings.GetAttribute('smartPort:openingCenters').Get()
    groups = [[] for _ in holes]
    coords = {}
    start = 0
    for face, count in enumerate(counts):
        if face in red:
            verts = list(indices[start:start + count])
            for i in verts:
                if i not in coords:
                    coords[i] = mesh_to_box.Transform(Gf.Vec3d(points[i]))
            p = coords[verts[0]]
            corner = min(range(len(holes)), key=lambda n: (holes[n] - p).GetLength())
            groups[corner].append((start, verts))
        start += count

    rotations = []
    for n, (hole, faces) in enumerate(zip(holes, groups)):
        bounds = Gf.Range3d()
        for _, verts in faces:
            for i in verts:
                bounds.UnionWith(coords[i])
        pivot = bounds.GetMidpoint()
        # The last 60 mm of the exported pin is a straight shank. Hinge
        # the lower head at its shoulder and leave the shank attached.
        pivot[2] = bounds.GetMax()[2] - .060
        seat = Gf.Vec3d(hole[0], hole[1], pivot[2] - PIN_EXTENSION)
        local = {}
        for i in {i for _, verts in faces for i in verts}:
            p = coords[i] - pivot
            # Fit the CAD profile inside the rounded 63.5 x 124 mm aperture.
            local[i] = Gf.Vec3f(.88*p[0], .88*p[1], p[2])
            if p[2] > .0001:
                local[i][2] += PIN_EXTENSION * p[2] / .060
            points[i] = Gf.Vec3f(box_to_mesh.Transform(seat + Gf.Vec3d(local[i])))

        head_points, head_indices, head_counts, remap = [], [], [], {}
        for start, verts in faces:
            if any(local[i][2] > .0001 for i in verts):
                continue
            for j, i in enumerate(verts):
                if i not in remap:
                    remap[i] = len(head_points)
                    head_points.append(local[i])
                head_indices.append(remap[i])
                # Keep every material/normal/UV face index stable on the
                # combined spreader. Only the extracted faces lose area.
                indices[start+j] = verts[0]
            head_counts.append(len(verts))
        rim = {tuple(round(float(v), 5) for v in p): i for i,p in enumerate(head_points) if abs(p[2]) < .0001}
        ring = sorted(rim.values(), key=lambda i: math.atan2(head_points[i][1], head_points[i][0]))
        head_indices.extend(ring)
        head_counts.append(len(ring))
        head = UsdGeom.Mesh.Define(stage, spreader.GetPath().AppendChild(f'LockHead_{n+1}'))
        head.CreatePointsAttr(head_points)
        head.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(head.GetPointsAttr().Get()))
        head.CreateFaceVertexCountsAttr(head_counts)
        head.CreateFaceVertexIndicesAttr(head_indices)
        head.CreateSubdivisionSchemeAttr('none')
        head.CreateDoubleSidedAttr(True)
        UsdShade.MaterialBindingAPI.Apply(head.GetPrim()).Bind(material)
        head.AddTransformOp().Set(Gf.Matrix4d(1).SetTranslate(seat) * box_to_spreader)
        rotation = head.AddRotateXYZOp()
        rotation.Set(Gf.Vec3f(0))
        rotations.append(rotation)
    mesh.GetPointsAttr().Set(points)
    mesh.GetFaceVertexIndicesAttr().Set(indices)
    return rotations
