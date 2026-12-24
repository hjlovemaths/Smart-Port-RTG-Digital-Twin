"""Pose the original RTG220 hoist in the disposable camera-tour layer."""

import numpy as np
from pxr import Gf, UsdGeom, Vt

from sim2real_stage_motion import BASE, RIG


def _set_vertices(mesh, points):
    vertices = Vt.Vec3fArray.FromNumpy(points.astype('f'))
    mesh.GetPointsAttr().Set(vertices)
    mesh.GetExtentAttr().Set(UsdGeom.PointBased.ComputeExtent(vertices))


def _reference_parts(stage, path, keep):
    # Keep material bindings inside the referenced CAD hierarchy.
    rig = UsdGeom.Xform.Define(stage, path).GetPrim()
    rig.GetReferences().AddReference(BASE.as_posix(), RIG)
    for child in rig.GetChildren():
        if child.GetName() not in keep and child.GetName() != 'Materials':
            child.SetActive(False)
    return rig


def _extend(spreader, half):
    if half > 3.03:
        # The 20/40 ft CAD poses share topology. Only extend the sliding
        # sections for 45 ft, leaving the central head and pulleys unchanged.
        body = UsdGeom.Mesh(spreader.GetChild('Body'))
        attr = body.GetPointsAttr()
        short = np.asarray(attr.Get())
        long = np.array(attr.GetPropertyStack()[-1].default)
        long[:, 1] += (long[:, 1] - short[:, 1]) * ((half - 6.096) / (6.096 - 3.029))
        _set_vertices(body, long)


def add_spreader(stage, path, half):
    """Put the native head at the moving exercise's twistlock datum."""
    rig = _reference_parts(stage, path, ('Spreader',))
    spreader = rig.GetChild('Spreader')
    datum = spreader.GetAttribute('smartPort:contactDatum').Get()
    UsdGeom.Xformable(spreader).MakeMatrixXform().Set(Gf.Matrix4d(1).SetTranslate(-datum))
    _extend(spreader, half)


def place_hoist(stage, head, half, *, yaw=0., trolley_x=None, copy_path=None):
    """Align the CAD contact datum, retaining the eight sheave-to-drum strands."""
    rig = stage.GetPrimAtPath(RIG)
    if copy_path:
        # Yard LCPS hides the parked hoist in the stronger session layer.
        # Reference the assembly with its own materials, keeping only moving parts.
        UsdGeom.Imageable(rig.GetChild('Trolley')).MakeInvisible()
        rig = _reference_parts(stage, copy_path, ('Spreader', 'Trolley', 'Ropes'))
    spreader = rig.GetChild('Spreader')
    datum = spreader.GetAttribute('smartPort:contactDatum').Get()
    slide = Gf.Vec3d((head[0] if trolley_x is None else trolley_x) - datum[0], -datum[1], 0.)
    transform = Gf.Matrix4d(1.).SetRotate(Gf.Rotation(Gf.Vec3d.ZAxis(), yaw))
    transform.SetTranslateOnly(Gf.Vec3d(*head) - transform.TransformDir(datum))
    UsdGeom.Xformable(rig.GetChild('Trolley')).AddTranslateOp(opSuffix='tour').Set(slide)
    UsdGeom.Xformable(spreader).MakeMatrixXform().Set(transform)

    ropes = UsdGeom.Mesh(rig.GetChild('Ropes'))
    points = np.array(ropes.GetPointsAttr().Get())
    lower = points[:, 2] < points[:, 2].mean()
    matrix = np.asarray(transform)
    points[lower] = points[lower] @ matrix[:3, :3] + matrix[3, :3]
    points[~lower] += slide
    ropes.GetNormalsAttr().Block()
    _set_vertices(ropes, points)
    _extend(spreader, half)
