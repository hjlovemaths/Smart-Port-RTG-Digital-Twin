"""Telescopic end frames and twistlocks for the Hong Kong CAD spreader."""

from math import atan2, cos, pi, sin

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

from rtg_cad_telescope import LOCK_PITCH
from usd_motion_properties import attribute_spec


NATIVE_PIN_X = 1130.0
NATIVE_PIN_Z = 2926.0
ROOF_Y = -50.0
LOCK_WIDTH = 2.259
BOX_LENGTH = {20: 6.058, 40: 12.192}
BOX_WIDTH = 2.438
SLIDE_PROFILES = ("Mesh_41", "Mesh_51", "Mesh_52", "Mesh_53")
LOCK_SHOULDER_Y = -67.0
NATIVE_SHOULDER_Y = -55.2111
LOCK_HEAD_FIT = .85


def matrix_op(layer, prim, name):
    """Replace a CAD transform with one animated matrix in the session layer."""
    name = "xformOp:transform:" + name
    xform = UsdGeom.Xformable(prim)
    op = attribute_spec(layer, prim.GetPath().AppendProperty(name), Sdf.ValueTypeNames.Matrix4d)
    op.default = xform.GetLocalTransformation()
    order = attribute_spec(layer, prim.GetPath().AppendProperty("xformOpOrder"),
                           Sdf.ValueTypeNames.TokenArray, Sdf.VariabilityUniform)
    order.default = Vt.TokenArray(["!resetXformStack!", name] if xform.GetResetXformStack() else [name])
    return op


def mesh(stage, path, polys, material):
    shape = UsdGeom.Mesh.Define(stage, path)
    points = []
    indices = []
    by_point = {}
    for face in polys:
        for point in face:
            key = tuple(round(v, 4) for v in point)
            if key not in by_point:
                by_point[key] = len(points)
                points.append(key)
            indices.append(by_point[key])
    shape.CreatePointsAttr(points)
    shape.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(shape.GetPointsAttr().Get()))
    shape.CreateFaceVertexCountsAttr([len(p) for p in polys])
    shape.CreateFaceVertexIndicesAttr(indices)
    shape.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
    if material:
        UsdShade.MaterialBindingAPI.Apply(shape.GetPrim()).Bind(material)
    return shape


def lock_head(source, transform, x, z):
    """Extract the tapered head from the CAD pin and fit it to the rounded slot."""
    points = [transform.Transform(Gf.Vec3d(p)) for p in source.GetPointsAttr().Get()]
    indices = source.GetFaceVertexIndicesAttr().Get()
    faces, rim = [], set()
    cursor = 0
    for count in source.GetFaceVertexCountsAttr().Get():
        face = [points[i] for i in indices[cursor:cursor + count]]
        cursor += count
        clipped = []
        for a, b in zip(face[-1:] + face[:-1], face):
            da, db = a[1] - NATIVE_SHOULDER_Y, b[1] - NATIVE_SHOULDER_Y
            if (da > 0) != (db > 0):
                clipped.append(a + (b - a) * (da / (da - db)))
            if db <= 0:
                clipped.append(b)
        fitted = [((p[0] - x) * LOCK_HEAD_FIT, p[1] - NATIVE_SHOULDER_Y,
                   (p[2] - z) * LOCK_HEAD_FIT) for p in clipped]
        fitted = list(dict.fromkeys(tuple(round(v, 4) for v in p) for p in fitted))
        if len(fitted) >= 3:
            faces.append(fitted)
            rim.update((px, 0., pz) for px, py, pz in fitted if abs(py) < .001)
    faces.append(sorted(rim, key=lambda p: -atan2(p[2], p[0])))
    return faces


def shaft_faces():
    rings = [[(21 * cos(i*pi/12), y, 21 * sin(i*pi/12)) for i in range(24)] for y in (0., 72.)]
    low, high = rings
    return [low, high[::-1], *[(low[j], low[i], high[i], high[j])
                              for i, j in zip(range(24), (*range(1, 24), 0))]]


class Spreader:
    def __init__(self, stage, root, layer):
        self.root = root
        self.travel = 0.
        self.target = 0.
        self.ends, self.rails, self.locks = [], [], []
        cache = UsdGeom.XformCache()
        bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
        assembly = root.GetChild("tn__aaa0ab9").GetChild("tn__1_x1wxW1Wr11ise0jqX0cZUrfN")
        body = assembly.GetChild("tn__1_x1wxW1Wr1")
        parts = [p for p in assembly.GetChildren() if p != body] + list(body.GetChildren())
        lock_parts = []
        for part in parts:
            if not part.IsA(UsdGeom.Xformable):
                continue
            name = part.GetDisplayName()
            if name.startswith("吊具板04"):
                lock_parts.append(part)
                continue
            extent = bounds.ComputeRelativeBound(part, root).ComputeAlignedRange()
            if extent.IsEmpty():
                continue
            center = extent.GetMidpoint()
            if abs(center[2]) < 2600:
                continue
            sign = 1 if center[2] > 0 else -1
            parent_to_native = cache.ComputeRelativeTransform(part.GetParent(), root)[0]
            base = UsdGeom.Xformable(part).GetLocalTransformation() * parent_to_native
            self.ends.append((part, base, parent_to_native.GetInverse(), sign, name.startswith("吊具板06")))
        if len(lock_parts) != 4 or sum(end[-1] for end in self.ends) != 4:
            raise ValueError("CAD 吊具缺少锁头或角导板。")
        self.ends = [(matrix_op(layer, p, "stsSlide"), *info) for p, *info in self.ends]
        scope = root.GetPath().AppendChild("TelescopicGear")
        with Usd.EditContext(stage, layer):
            UsdGeom.Scope.Define(stage, scope)
            for n, name in enumerate(SLIDE_PROFILES):
                source = body.GetChild(name)
                center = bounds.ComputeRelativeBound(source, root).ComputeAlignedRange().GetMidpoint()
                material = UsdShade.MaterialBindingAPI(source).ComputeBoundMaterial()[0]
                for sign in (-1, 1):
                    label = "Negative" if sign < 0 else "Positive"
                    rail = UsdGeom.Cube.Define(stage, scope.AppendChild(f"{label}InnerRail_{n + 1}"))
                    rail.CreateSizeAttr(1.)
                    shift = rail.AddTranslateOp()
                    rail.AddScaleOp().Set(Gf.Vec3f(89., 365., 3990.))
                    if material:
                        UsdShade.MaterialBindingAPI.Apply(rail.GetPrim()).Bind(material)
                    self.rails.append((layer.GetAttributeAtPath(shift.GetAttr().GetPath()), center, sign))
            for n, original in enumerate(lock_parts):
                transform = cache.ComputeRelativeTransform(original, root)[0]
                x, _, z = transform.ExtractTranslation()
                sx, sz = (1 if c > 0 else -1 for c in (x, z))
                source_prim = original.GetChild("Mesh")
                shape_to_native = cache.ComputeRelativeTransform(source_prim, root)[0]
                source = UsdGeom.Mesh(source_prim)
                material = UsdShade.MaterialBindingAPI(source_prim).ComputeBoundMaterial()[0]
                holder = UsdGeom.Xform.Define(stage, scope.AppendChild(f"Twistlock_{n + 1}"))
                pin = mesh(stage, holder.GetPath().AppendChild("Head"), lock_head(source, shape_to_native, x, z), material)
                mesh(stage, holder.GetPath().AppendChild("Shaft"), shaft_faces(), material)
                shift, turn = holder.AddTranslateOp(), pin.AddRotateYOp()
                self.locks.append((layer.GetAttributeAtPath(shift.GetAttr().GetPath()),
                                   layer.GetAttributeAtPath(turn.GetAttr().GetPath()), sx, sz))
                UsdGeom.Imageable(original).MakeInvisible()
        self.apply(0., 20)

    @property
    def moving(self):
        return self.travel != self.target

    def dimensions(self, feet, width=None, length=None):
        transform = UsdGeom.XformCache().GetLocalToWorldTransform(self.root.GetParent())
        unit_x = transform.TransformDir(Gf.Vec3d(1, 0, 0)).GetLength()
        unit_z = transform.TransformDir(Gf.Vec3d(0, 0, 1)).GetLength()
        scale_x = LOCK_WIDTH / (2 * NATIVE_PIN_X * unit_x)
        scale_z = LOCK_PITCH[20] / (2 * NATIVE_PIN_Z * unit_z)
        if width is not None:
            scale_x *= width / BOX_WIDTH
            scale_z *= length / BOX_LENGTH[feet]
        travel = NATIVE_PIN_Z * (LOCK_PITCH[feet] / LOCK_PITCH[20] - 1)
        return Gf.Vec3d(scale_x, 1, scale_z), travel

    def apply(self, angle, size_ft):
        for op, base, native_to_parent, sign, guide in self.ends:
            shift = Gf.Matrix4d(1).SetTranslate(Gf.Vec3d(0, 0, sign * self.travel))
            # Outward-stowed 40 ft flaps would exceed the CAD portal width.
            # In 40 ft mode the guides keep their lowered working envelope.
            if guide and size_ft == 20:
                pivot = Gf.Vec3d(0, 613., sign * 2898.)
                rotation = Gf.Rotation(Gf.Vec3d(1, 0, 0), -sign * angle)
                shift = (Gf.Matrix4d(1).SetTranslate(-pivot) * Gf.Matrix4d(1).SetRotate(rotation)
                         * Gf.Matrix4d(1).SetTranslate(pivot)) * shift
            op.default = base * shift * native_to_parent
        for op, center, sign in self.rails:
            # At 40 ft each inner section still overlaps its 20 ft CAD sleeve.
            op.default = Gf.Vec3d(center[0], center[1], sign * (945. + self.travel))
        for shift, turn, sx, sz in self.locks:
            shift.default = Gf.Vec3d(sx * NATIVE_PIN_X, LOCK_SHOULDER_Y, sz * (NATIVE_PIN_Z + self.travel))
            turn.default = angle

    def roof_points(self):
        matrix = UsdGeom.XformCache().GetLocalToWorldTransform(self.root)
        z = NATIVE_PIN_Z + self.travel
        return tuple(matrix.Transform(Gf.Vec3d(sx * NATIVE_PIN_X, ROOF_Y, sz * z))
                     for sx, sz in ((-1, -1), (1, -1), (-1, 1), (1, 1)))
