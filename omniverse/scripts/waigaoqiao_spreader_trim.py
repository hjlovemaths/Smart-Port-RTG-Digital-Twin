"""Session-layer yaw and lateral trim of the surveyed RTG06 CAD spreader."""

from pxr import Gf, UsdGeom


class SurveySpreaderTrim:
    def __init__(self, stage, spreader_prim, neutral_world, left_axis):
        spreader = UsdGeom.Xformable(spreader_prim)
        op = spreader.AddTransformOp(UsdGeom.XformOp.PrecisionDouble, 'surveySpreaderTrim')
        op.Set(Gf.Matrix4d(1))
        self.spec = stage.GetEditTarget().GetLayer().GetAttributeAtPath(op.GetAttr().GetPath())
        self.neutral_world = neutral_world
        self.neutral_inverse = neutral_world.GetInverse()
        self.center = neutral_world.ExtractTranslation()
        self.left_axis = left_axis
        self.pose = (0., 0.)
        self.adjustment = Gf.Matrix4d(1)

    def set_pose(self, yaw_deg, shift_m):
        pose = (float(yaw_deg), float(shift_m))
        if pose == self.pose:
            return self.pose
        # Conjugate the world-space rotation to avoid distorting non-uniformly
        # scaled CAD geometry. The existing travel ops translate this pivot.
        rotation = Gf.Rotation(Gf.Vec3d.ZAxis(), yaw_deg)
        adjustment = (Gf.Matrix4d().SetTranslate(-self.center)
                      * Gf.Matrix4d().SetRotate(rotation)
                      * Gf.Matrix4d().SetTranslate(self.center + self.left_axis * shift_m))
        self.spec.default = self.neutral_world * adjustment * self.neutral_inverse
        self.adjustment, self.pose = adjustment, pose
        return self.pose

    def rope_points(self, points, lower, rope_world):
        """Move the lower rings with the spreader; upper rings stay on the trolley."""
        if self.pose == (0., 0.):
            return points
        rope_trim = rope_world * self.adjustment * rope_world.GetInverse()
        return tuple(rope_trim.Transform(point) if at_spreader else point
                     for point, at_spreader in zip(points, lower))
