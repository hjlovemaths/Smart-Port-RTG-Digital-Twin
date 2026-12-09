"""Move the exported RTG06 end carriages between the calibrated ISO lengths."""

from pxr import Gf, Sdf, Usd, UsdGeom, Vt

from rtg_cad_telescope import EXTENSION_TRAVEL_M


# The flattened body has a physical gap between the stationary middle and the
# two crossheads; its telescopic rails were exported as separate meshes.
END_GAP_M = 3.5
LOCK_HEAD_NAMES = tuple(f'LockHead_{number}' for number in range(1, 5))


def _side(longitudinal_m):
    if longitudinal_m < -END_GAP_M:
        return -1
    if longitudinal_m > END_GAP_M:
        return 1
    return 0


def _retract_body(body, along):
    mesh = UsdGeom.Mesh(body)
    points = mesh.GetPointsAttr().Get()
    transform = UsdGeom.Xformable(body).GetLocalTransformation()
    sides = [_side(Gf.Dot(transform.Transform(Gf.Vec3d(point)), along)) for point in points]
    if set(sides) != {-1, 0, 1}:
        raise ValueError('RTG06 吊具缺少可伸缩的两端 CAD 部件')

    indices = mesh.GetFaceVertexIndicesAttr().Get()
    start = 0
    for count in mesh.GetFaceVertexCountsAttr().Get():
        if len({sides[i] for i in indices[start:start + count]}) != 1:
            raise ValueError('RTG06 吊具 CAD 截面跨过伸缩分界，无法切换尺寸')
        start += count

    local_travel = Gf.Vec3f(transform.GetInverse().TransformDir(along * EXTENSION_TRAVEL_M))
    retracted = Vt.Vec3fArray([point - side * local_travel for point, side in zip(points, sides)])
    return mesh, {20: retracted, 40: points}


class SurveySpreaderSize:
    """Session-only length control for the flattened 40 ft CAD reference."""

    def __init__(self, stage, spreader, layer, along_local, *, separate_lock_heads=True):
        along = Gf.Vec3d(along_local).GetNormalized()
        body = next((child for child in spreader.GetChildren()
                     if child.GetChild('rtg_spreader_safety_yellow')), None)
        if body is None or along.GetLength() < .999:
            raise ValueError('RTG06 吊具缺少伸缩标定')
        mesh, self.points = _retract_body(body, along)
        self.extents = {size: UsdGeom.PointBased.ComputeExtent(points) for size, points in self.points.items()}

        # The slide and sensor export retains its CAD side metadata. Use its
        # projected pivot to map the CAD sign to the port's length direction.
        rails = [p for p in spreader.GetChildren() if p.GetAttribute('userProperties:slide_role').Get()]
        sensors = [p for p in spreader.GetChildren() if p.GetAttribute('userProperties:telescope_side').Get()]
        locks = [spreader.GetChild(name) for name in LOCK_HEAD_NAMES] if separate_lock_heads else []
        if len(rails) != 8 or not all(locks):
            raise ValueError('RTG06 吊具缺少伸缩轨或四角锁头')
        shifts = []
        for prim in [*rails, *sensors, *locks]:
            xf = UsdGeom.Xformable(prim)
            position = xf.GetLocalTransformation().ExtractTranslation()
            side = _side(Gf.Dot(position, along))
            if not side:
                raise ValueError(f'RTG06 吊具部件缺少伸缩行程标定 {prim.GetName()}')
            shifts.append((xf, -side * EXTENSION_TRAVEL_M * along))

        self.translations = []
        with Usd.EditContext(stage, layer):
            points_attr, extent_attr = mesh.GetPointsAttr(), mesh.GetExtentAttr()
            points_attr.Set(self.points[40])
            extent_attr.Set(self.extents[40])
            self.points_spec = layer.GetAttributeAtPath(points_attr.GetPath())
            self.extent_spec = layer.GetAttributeAtPath(extent_attr.GetPath())
            for xf, delta in shifts:
                rest = xf.GetOrderedXformOps()
                op = xf.AddTranslateOp(UsdGeom.XformOp.PrecisionDouble, 'surveyTelescopic')
                op.Set(Gf.Vec3d(0.))
                xf.SetXformOpOrder([op, *rest], xf.GetResetXformStack())
                self.translations.append((layer.GetAttributeAtPath(op.GetAttr().GetPath()), delta))
        self.size_ft = 40

    def set_size(self, size_ft):
        if size_ft not in self.points:
            raise ValueError('RTG06 吊具尺寸支持 20 尺和 40 尺')
        if self.size_ft != size_ft:
            with Sdf.ChangeBlock():
                self.points_spec.default = self.points[size_ft]
                self.extent_spec.default = self.extents[size_ft]
                fraction = 1 if size_ft == 20 else 0
                for spec, delta in self.translations:
                    spec.default = fraction * delta
            self.size_ft = size_ft
        return self.size_ft
