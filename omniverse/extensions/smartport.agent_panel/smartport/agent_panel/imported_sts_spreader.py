"""Telescopic end frames and twistlocks for the Hong Kong CAD spreader."""

from math import atan2, cos, pi, sin
from functools import lru_cache
from hashlib import sha256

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


def matrix_ops(layer, prims, name):
    """Replace CAD transforms after reading all source poses from the stage."""
    name = "xformOp:transform:" + name
    poses = []
    for prim in prims:
        xform = UsdGeom.Xformable(prim)
        poses.append((prim.GetPath(), xform.GetLocalTransformation(), xform.GetResetXformStack()))
    ops = []
    with Sdf.ChangeBlock():
        for path, pose, reset in poses:
            op = attribute_spec(layer, path.AppendProperty(name), Sdf.ValueTypeNames.Matrix4d)
            op.default = pose
            order = attribute_spec(layer, path.AppendProperty("xformOpOrder"),
                                   Sdf.ValueTypeNames.TokenArray, Sdf.VariabilityUniform)
            order.default = Vt.TokenArray(["!resetXformStack!", name] if reset else [name])
            ops.append(op)
    return ops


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


@lru_cache(maxsize=1)
def shaft_faces():
    rings = [[(21 * cos(i*pi/12), y, 21 * sin(i*pi/12)) for i in range(24)] for y in (0., 72.)]
    low, high = rings
    return [low, high[::-1], *[(low[j], low[i], high[i], high[j])
                              for i, j in zip(range(24), (*range(1, 24), 0))]]


class Spreader:
    def __init__(self, stage, root, layer, *, head_cache=None, batch_geometry=False, mount_cache=None):
        self.root = root
        self.travel = 0.
        self.target = 0.
        self.ends, self.rails, self.locks = [], [], []
        if mount_cache is not None:
            cad = tuple((spec.layer.identifier, spec.path) for spec in root.GetPrimStack() if spec.nameChildren)
            if cad in mount_cache:
                self._mount_template(layer, mount_cache[cad])
                return
        material_sources = []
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
        rails = [(source, bounds.ComputeRelativeBound(source, root).ComputeAlignedRange().GetMidpoint())
                 for source in (body.GetChild(name) for name in SLIDE_PROFILES)]
        if mount_cache is not None:
            source_key = self._geometry_key(rails, lock_parts, cache)
            if source_key in mount_cache:
                if cad:
                    mount_cache[cad] = mount_cache[source_key]
                self._mount_template(layer, mount_cache[source_key])
                return
        ops = matrix_ops(layer, [end[0] for end in self.ends], "stsSlide")
        self.ends = [(op, *end[1:]) for op, end in zip(ops, self.ends)]
        scope = root.GetPath().AppendChild("TelescopicGear")
        # Build detailed geometry off the live stage for fleet mounting. This
        # lets the renderer see one complete subtree per crane, rather than
        # dozens of partial meshes and individual property notifications.
        author = Usd.Stage.CreateInMemory('sts_gear.usda') if batch_geometry else stage
        gear_layer = author.GetRootLayer() if batch_geometry else layer
        with Usd.EditContext(author, gear_layer):
            UsdGeom.Scope.Define(author, scope)
            for n, (source, center) in enumerate(rails):
                material = UsdShade.MaterialBindingAPI(source).ComputeBoundMaterial()[0]
                for sign in (-1, 1):
                    label = "Negative" if sign < 0 else "Positive"
                    rail = UsdGeom.Cube.Define(author, scope.AppendChild(f"{label}InnerRail_{n + 1}"))
                    rail.CreateSizeAttr(1.)
                    shift = rail.AddTranslateOp()
                    rail.AddScaleOp().Set(Gf.Vec3f(89., 365., 3990.))
                    if material:
                        UsdShade.MaterialBindingAPI.Apply(rail.GetPrim()).Bind(material)
                    material_sources.append((rail.GetPath(), source.GetPath()))
                    self.rails.append((gear_layer.GetAttributeAtPath(shift.GetAttr().GetPath()), center, sign))
            for n, original in enumerate(lock_parts):
                transform = cache.ComputeRelativeTransform(original, root)[0]
                x, _, z = transform.ExtractTranslation()
                sx, sz = (1 if c > 0 else -1 for c in (x, z))
                source_prim = original.GetChild("Mesh")
                shape_to_native = cache.ComputeRelativeTransform(source_prim, root)[0]
                source = UsdGeom.Mesh(source_prim)
                material = UsdShade.MaterialBindingAPI(source_prim).ComputeBoundMaterial()[0]
                holder = UsdGeom.Xform.Define(author, scope.AppendChild(f"Twistlock_{n + 1}"))
                faces = None
                if head_cache is not None:
                    # A fleet is mounted from the same referenced CAD. Share
                    # only identical composed mesh sources and transforms;
                    # each holder and its material remain independently authored.
                    attributes = (source.GetPointsAttr(), source.GetFaceVertexCountsAttr(),
                                  source.GetFaceVertexIndicesAttr())
                    sources = tuple(tuple((spec.layer.identifier, str(spec.path))
                                          for spec in attr.GetPropertyStack()) for attr in attributes)
                    key = (sources, tuple(tuple(row) for row in shape_to_native), x, z)
                    faces = head_cache.get(key)
                if faces is None:
                    faces = lock_head(source, shape_to_native, x, z)
                    if head_cache is not None:
                        head_cache[key] = faces
                pin = mesh(author, holder.GetPath().AppendChild("Head"), faces, material)
                shaft = mesh(author, holder.GetPath().AppendChild("Shaft"), shaft_faces(), material)
                material_sources.extend((shape.GetPath(), source_prim.GetPath()) for shape in (pin, shaft))
                shift, turn = holder.AddTranslateOp(), pin.AddRotateYOp()
                self.locks.append((gear_layer.GetAttributeAtPath(shift.GetAttr().GetPath()),
                                   gear_layer.GetAttributeAtPath(turn.GetAttr().GetPath()), sx, sz))
                if not batch_geometry:
                    UsdGeom.Imageable(original).MakeInvisible()
        if batch_geometry:
            with Sdf.ChangeBlock():
                Sdf.CreatePrimInLayer(layer, scope.GetParentPath())
                copied = Sdf.CopySpec(gear_layer, scope, layer, scope)
                for original in lock_parts:
                    attribute_spec(layer, original.GetPath().AppendProperty('visibility'),
                                   Sdf.ValueTypeNames.Token).default = UsdGeom.Tokens.invisible
            if not copied:
                raise ValueError('无法创建岸桥吊具几何')
            self.rails = [(layer.GetAttributeAtPath(op.path), center, sign) for op, center, sign in self.rails]
            self.locks = [(layer.GetAttributeAtPath(shift.path), layer.GetAttributeAtPath(turn.path), sx, sz)
                          for shift, turn, sx, sz in self.locks]
        self.apply(0., 20)
        if mount_cache is not None:
            path = root.GetPath()
            snapshot = Sdf.Layer.CreateAnonymous('iecs_spreader_template.usda')
            Sdf.CreatePrimInLayer(snapshot, path.GetParentPath())
            Sdf.CopySpec(layer, path, snapshot, path)
            def specs(rows, count):
                return [(*[op.path.MakeRelativePath(path) for op in row[:count]], *row[count:]) for row in rows]
            mount_cache[source_key] = (snapshot, path, specs(self.ends, 1), specs(self.rails, 1),
                                       specs(self.locks, 2), [(a.MakeRelativePath(path), b.MakeRelativePath(path))
                                                              for a, b in material_sources])
            if cad:
                mount_cache[cad] = mount_cache[source_key]

    def _geometry_key(self, rails, lock_parts, cache):
        # Flattened survey cranes have distinct prim specs for the same CAD.
        # Compare all inputs to the generated gear in the spreader's own
        # frame. One millionth of a CAD millimetre absorbs transform noise.
        root = self.root
        def vector(values):
            return tuple(round(value, 6) for value in values)
        def matrix(transform):
            return tuple(vector(row) for row in transform)
        def path(prim):
            return prim.GetPath().MakeRelativePath(root.GetPath())
        ends = tuple((path(part), matrix(base), matrix(inverse), sign, guide)
                     for part, base, inverse, sign, guide in self.ends)
        profiles = tuple((path(prim), vector(center)) for prim, center in rails)
        locks = []
        for part in lock_parts:
            mesh = UsdGeom.Mesh(part.GetChild('Mesh'))
            arrays = (mesh.GetPointsAttr(), mesh.GetFaceVertexCountsAttr(), mesh.GetFaceVertexIndicesAttr())
            locks.append((path(part), vector(cache.ComputeRelativeTransform(part, root)[0].ExtractTranslation()),
                          matrix(cache.ComputeRelativeTransform(mesh.GetPrim(), root)[0]),
                          tuple(sha256(memoryview(attr.Get())).digest() for attr in arrays)))
        return ends, profiles, tuple(locks)

    def _mount_template(self, layer, template):
        snapshot, path, ends, rails, locks, bindings = template
        root = self.root.GetPath()
        with Sdf.ChangeBlock():
            Sdf.CreatePrimInLayer(layer, root.GetParentPath())
            Sdf.CopySpec(snapshot, path, layer, root)
            # Material bindings can be overridden per crane or inherited from
            # outside the copied subtree. Resolve against this device's CAD.
            materials = {}
            for dest, source in bindings:
                if source not in materials:
                    prim = self.root.GetStage().GetPrimAtPath(root.AppendPath(source))
                    material = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()[0]
                    materials[source] = [material.GetPath()] if material else []
                prim_spec = layer.GetPrimAtPath(root.AppendPath(dest))
                rel = prim_spec.relationships.get('material:binding')
                if rel or materials[source]:
                    if rel is None:
                        rel = Sdf.RelationshipSpec(prim_spec, 'material:binding', False)
                        schemas = Sdf.TokenListOp()
                        schemas.prependedItems = ['MaterialBindingAPI']
                        prim_spec.SetInfo('apiSchemas', schemas)
                    rel.targetPathList.explicitItems = materials[source]
        def attr(relative):
            return layer.GetAttributeAtPath(root.AppendPath(relative))
        self.ends = [(attr(op), *rest) for op, *rest in ends]
        self.rails = [(attr(op), center, sign) for op, center, sign in rails]
        self.locks = [(attr(shift), attr(turn), sx, sz) for shift, turn, sx, sz in locks]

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
        with Sdf.ChangeBlock():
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
