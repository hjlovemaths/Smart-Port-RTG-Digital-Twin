"""Render the independent edge RTGs using shared full-resolution survey CAD."""

from collections import defaultdict
import math
from uuid import uuid4

from pxr import Gf, Sdf, Usd, UsdGeom, Vt

from usd_motion_properties import attribute_spec, create_focus_bounds
from waigaoqiao_iecs_yard import OPERATING_MODEL, _operating_asset, operating_model_in_use
from waigaoqiao_lock_heads import prepare_lock_heads
from rtg_cad_telescope import EXTENSION_TRAVEL_M, LOCK_PITCH
from waisi_crane_detail import attach_running_gear, fit_operating_ropes
from waisi_rtg_finishes import bind_rtg_finishes


# Range of the test geometry. Slot preflight restricts the working bay to
# this part of the measured guides, and vertical travel to the visible rope.
JOB_GANTRY_REACH_M = 40.
JOB_TROLLEY_RANGE = (-10.5, 7.8)
JOB_LIFT_RANGE = (-13., 2.)


def _fit_short_spreader(prim, lock_ops, datum):
    stage = prim.GetStage()
    mesh = UsdGeom.Mesh(prim.GetChild('Body'))
    points = mesh.GetPointsAttr().Get()
    # CAD places the outer faces of the fixed sheave brackets at +/-2.169 m.
    # The hoist ropes terminate on those wheels at +/-1.99 m. Only the slide
    # between the bracket and the rigid crosshead takes up the ISO length.
    fixed = 2.18
    shoulder = LOCK_PITCH[40] / 2 - .45
    travel_per_m = EXTENSION_TRAVEL_M / (shoulder - fixed)
    def retract(y):
        relative = y - datum[1]
        distance = abs(relative)
        if distance <= fixed:
            return y
        travel = EXTENSION_TRAVEL_M if distance >= shoulder else (distance - fixed) * travel_per_m
        return y - math.copysign(travel, relative)
    # Only Y changes. Edit a private float buffer instead of creating two
    # Python/USD vector wrappers per CAD vertex on the viewport thread.
    storage = bytearray(memoryview(points).cast('B'))
    coordinates = memoryview(storage).cast('f')
    for i in range(1, len(coordinates), 3):
        coordinates[i] = retract(coordinates[i])
    fitted = Vt.Vec3fArray.FromBuffer(memoryview(storage).cast('f', shape=(len(points), 3)))
    mesh.GetPointsAttr().Set(fitted)
    mesh.GetExtentAttr().Set(UsdGeom.PointBased.ComputeExtent(fitted))
    locks = []
    cache = UsdGeom.XformCache()
    for i, op in enumerate(lock_ops, 1):
        head = op.GetAttr().GetPrim()
        pose = cache.GetLocalToWorldTransform(head)
        seat = pose.ExtractTranslation()
        seat[1] = retract(seat[1])
        path = prim.GetPath().GetParentPath().GetParentPath().AppendChild(f'LockHead{i}')
        if not Sdf.CopySpec(stage.GetRootLayer(), head.GetPath(), stage.GetRootLayer(), path):
            raise ValueError('无法制作 20 尺吊具锁头')
        lock = stage.GetPrimAtPath(path)
        UsdGeom.Xformable(lock).ClearXformOpOrder()
        head.SetActive(False)
        locks.append((lock, seat, Gf.Quatf(pose.ExtractRotationQuat())))
    return locks


def _rope_groups(mesh):
    # Each quad spans both end rings. The surveyed cables attach to three
    # different winch heights and share the hoist motion at their lower ends.
    counts = mesh.GetFaceVertexCountsAttr().Get()
    indices = mesh.GetFaceVertexIndicesAttr().Get()
    points = mesh.GetPointsAttr().Get()
    groups = defaultdict(list)
    start = 0
    for count in counts:
        corners = range(start, start + count)
        heights = [points[indices[i]][2] for i in corners]
        low, high = min(heights), max(heights)
        attachment = next((pair for pair in groups if abs(pair[0]-low) < .001 and abs(pair[1]-high) < .001),
                          (low, high))
        groups[attachment].append(corners)
        start += count
    result = []
    for (bottom, top), faces in groups.items():
        vertices = {indices[i] for corners in faces for i in corners}
        ends = [[points[i][2] for i in vertices if abs(points[i][2] - z) < .01] for z in (bottom, top)]
        if (not all(ends) or sum(map(len, ends)) != len(vertices) or top - bottom <= 1.5
                or any(max(ring) - min(ring) > .001 for ring in ends)):
            raise ValueError('场桥钢丝绳端面与测绘模型不符')
        result.append((faces, sum(ends[0]) / len(ends[0]), sum(ends[1]) / len(ends[1])))
    return result


def _keep_rope_faces(mesh, faces):
    corners = [i for face in faces for i in face]
    indices = mesh.GetFaceVertexIndicesAttr().Get()
    points = mesh.GetPointsAttr().Get()
    selected = [indices[i] for i in corners]
    mesh.GetFaceVertexIndicesAttr().Set(selected)
    mesh.GetFaceVertexCountsAttr().Set([len(face) for face in faces])
    mesh.GetExtentAttr().Set(UsdGeom.PointBased.ComputeExtent([points[i] for i in set(selected)]))
    normals = mesh.GetNormalsAttr().Get()
    mesh.GetNormalsAttr().Set([normals[i] for i in corners])
    uv = UsdGeom.PrimvarsAPI(mesh).GetPrimvar('st')
    coords = uv.ComputeFlattened()
    if uv.IsIndexed():
        uv.BlockIndices()
    uv.Set([coords[i] for i in corners])
    subset, = UsdGeom.Subset.GetAllGeomSubsets(mesh)
    subset.GetIndicesAttr().Set(list(range(len(faces))))


class EdgeYardInstances:
    def __init__(self, stage, layer, root, *, iso20=False):
        self.stage, self.session = stage, layer
        # Author both removal of parked geometry and the complete replacement
        # in a detached stage. Fabric must never see an intermediate prototype
        # or the parked and moving models together during a progressive start.
        self.authoring = Usd.Stage.CreateInMemory('edge_yard_instances.usda')
        self.layer = self.authoring.GetRootLayer()
        self.sites = {}
        self._last_axes = {}
        self._lock_mounts = {}
        self._pending_anchors = {}
        self._positions_dirty = self._scales_dirty = self._rotations_dirty = False
        self.pick_targets = []
        self.positions, self.scales, self.rotations = [], [], []
        self.bound = Gf.Range3d()
        self.asset = _operating_asset(stage).as_posix()
        # A private reference resolves the original material graph. Never
        # attach the full machine to any draw prototype in the live stage.
        source = Usd.Stage.CreateInMemory('inspect_operating_cad.usda')
        source_root = source.DefinePrim('/OperatingCAD', 'Xform')
        source_root.GetReferences().AddReference(self.asset, OPERATING_MODEL)
        self.part_types = {child.GetName(): child.GetTypeName() for child in source_root.GetChildren()}
        self.bindings = defaultdict(list)
        for part in source_root.GetChildren():
            if part.GetName() == 'Materials':
                continue
            for prim in Usd.PrimRange(part):
                for rel in prim.GetRelationships():
                    if rel.GetName().startswith('material:binding') and rel.HasAuthoredTargets():
                        target, = rel.GetTargets()
                        self.bindings[part.GetName()].append((prim.GetPath().MakeRelativePath(source_root.GetPath()),
                                                            rel.GetName(), target.MakeRelativePath(source_root.GetPath())))
        with Usd.EditContext(self.authoring, self.layer):
            # Fabric may retain the last draw and its prototype materials when
            # a point instancer is removed and recreated at the same path. Keep
            # the surveyed device paths stable, but give each mount a fresh
            # render subtree. Operating.iecs:renderInstances identifies it.
            self.path = Sdf.Path(f'{root}/YardRun_{uuid4().hex}/YardRTGs')
            staging = UsdGeom.PointInstancer.Define(self.authoring, self.path)
            frame = self._prototype('Frame', {'Structure', 'Tires'})
            attach_running_gear(frame, 'RTG')
            trolley = self._prototype('Trolley', {'Trolley'})
            spreader = self._prototype('Spreader', {'Spreader', 'LockCalibration'})
            spreader_geometry = spreader.GetChild('Spreader')
            self.datum = Gf.Vec3d(spreader_geometry.GetAttribute('smartPort:contactDatum').Get())
            locks = prepare_lock_heads(self.authoring, spreader_geometry, spreader.GetChild('LockCalibration'),
                                       UsdGeom.XformCache())
            self.lock_heads = _fit_short_spreader(spreader_geometry, locks, self.datum) if iso20 else ()
            rope = self._prototype('Cables1', {'Ropes'})
            groups = _rope_groups(UsdGeom.Mesh(rope.GetChild('Ropes')))
            cables = []
            for index, (faces, bottom, top) in enumerate(groups):
                proto = rope if not index else self._prototype(f'Cables{index+1}', {'Ropes'})
                wire = UsdGeom.Mesh(proto.GetChild('Ropes'))
                fit_operating_ropes(wire)
                _keep_rope_faces(wire, faces)
                cables.append(proto)
            prototypes = [frame, trolley, spreader, *cables, *(lock for lock, _, _ in self.lock_heads)]
            staging.CreatePrototypesRel().SetTargets([p.GetPath() for p in prototypes])
            # Anchor bounds stay useful for framing a single crane after its
            # geometry moves into the fleet instancer. Include the full stroke.
            bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render'], False, True)
            envelope = Gf.Range3d()
            for proto, stroke in ((frame, Gf.Vec3d(0.)), (trolley, Gf.Vec3d(3., 0., 0.)),
                                  (spreader, Gf.Vec3d(3., 0., 1.5)),
                                  *((proto, Gf.Vec3d(3., 0., 0.)) for proto in cables)):
                extent = bounds.ComputeUntransformedBound(proto).ComputeAlignedRange()
                envelope.UnionWith(extent.GetMin())
                envelope.UnionWith(extent.GetMax() + stroke)
            self.extent = [Gf.Vec3f(envelope.GetMin()), Gf.Vec3f(envelope.GetMax())]
            if iso20:
                self.extent[0][0] += JOB_TROLLEY_RANGE[0]
                self.extent[1][0] += JOB_TROLLEY_RANGE[1]
        self.cable_ends = [(bottom, top) for _, bottom, top in groups]
        self.part_count = len(prototypes)
        self.cache = UsdGeom.XformCache()
        ancestor = self.path.GetParentPath()
        while not stage.GetPrimAtPath(ancestor):
            ancestor = ancestor.GetParentPath()
        self.to_local = self.cache.GetLocalToWorldTransform(stage.GetPrimAtPath(ancestor)).GetInverse()

    def _prototype(self, name, parts):
        path = self.path.AppendChild(name)
        prim = self.authoring.DefinePrim(path, 'Xform')
        for part in ('Materials', *sorted(parts)):
            child = self.authoring.DefinePrim(path.AppendChild(part), self.part_types[part])
            child.GetReferences().AddReference(self.asset, OPERATING_MODEL.AppendChild(part))
            # Original part-to-material links cross the referenced part root.
            # Restore those links against this prototype's original materials.
            for surface, relationship, material in self.bindings[part]:
                subset = self.authoring.OverridePrim(path.AppendPath(surface))
                subset.CreateRelationship(relationship, custom=False).SetTargets([path.AppendPath(material)])
        bind_rtg_finishes(prim, self.asset, shared=True)
        return prim

    def mount(self, key, site):
        rig = self.stage.GetPrimAtPath(site.rig)
        if operating_model_in_use(rig):
            raise ValueError(f'{site.equipment} 的操作模型正在使用')
        matrix = self.cache.GetLocalToWorldTransform(rig) * self.to_local
        with Usd.EditContext(self.authoring, self.layer):
            replacement = self.authoring.OverridePrim(site.rig)
            replacement.SetInstanceable(False)
            # These two meshes form the entire parked crane (including the
            # parked hoist inside Structure). Drop its native instancing arc as
            # well, keeping the rig's authored placement and equipment records.
            parked = Sdf.Reference('', '/SurveyYardRTGModel')
            references = rig.GetMetadata('references')
            if references and parked in references.GetAppliedItems():
                replacement.GetReferences().RemoveReference(parked)
            for name in ('Structure', 'Tires'):
                self.authoring.OverridePrim(site.rig.AppendChild(name)).SetActive(False)
            # Preserve the measured device path for camera focus, picking data
            # and moving number plates. Its CAD is drawn by the point instancer.
            operating = rig.GetChild('Operating')
            model = UsdGeom.Xform.Define(self.authoring, site.rig.AppendChild('Operating'))
            if operating:
                model.GetPrim().SetInstanceable(False)
                references = operating.GetMetadata('references')
                for ref in references.GetAppliedItems() if references else ():
                    if ref.primPath == OPERATING_MODEL:
                        model.GetPrim().GetReferences().RemoveReference(ref)
                children = operating.GetPrototype() if operating.IsInstance() else operating
                for child in children.GetAllChildren():
                    self.authoring.OverridePrim(model.GetPath().AppendChild(child.GetName())).SetActive(False)
            model.GetPrim().CreateAttribute('smartPort:operatingModelInUse', Sdf.ValueTypeNames.Bool).Set(True)
            model.GetPrim().CreateRelationship('iecs:renderInstances').SetTargets([self.path])
            create_focus_bounds(model.GetPrim(), self.extent)
            start = len(self.positions)
            model.GetPrim().CreateAttribute('iecs:firstInstance', Sdf.ValueTypeNames.Int).Set(start)
            anchor = model.AddTranslateOp(opSuffix='edgeGantry')
            anchor.Set(Gf.Vec3d(0., site.station, 0.))
            model.CreateVisibilityAttr(UsdGeom.Tokens.inherited)
        origin = matrix.Transform(Gf.Vec3d(0., site.station, 0.))
        self.positions.extend([Gf.Vec3f(origin)] * self.part_count)
        self.scales.extend([Gf.Vec3f(1.)] * self.part_count)
        self.rotations.extend([Gf.Quatf(matrix.ExtractRotationQuat())] * self.part_count)
        # The lock seats are fixed in the spreader frame. Only the turn
        # about each pin varies independently of the three travel axes.
        mounts = tuple((matrix.TransformDir(seat), self.rotations[start] * rotation)
                       for _, seat, rotation in self.lock_heads)
        self._lock_mounts[key] = mounts
        for index, (offset, rotation) in enumerate(mounts, start + 3 + len(self.cable_ends)):
            self.positions[index] = Gf.Vec3f(origin + offset)
            self.rotations[index] = rotation
        self._last_axes[key] = (0., 0., 0., 0.)
        self.pick_targets.append(site.rig)
        # The local envelope includes trolley and hoist strokes. Sweep its
        # world bound over this crane's two-metre gantry travel.
        local_range = Gf.Range3d(Gf.Vec3d(self.extent[0]), Gf.Vec3d(self.extent[1]))
        swing = JOB_GANTRY_REACH_M if self.lock_heads else 0.
        for gantry in (site.station - swing, site.station + max(swing, 2.)):
            transform = Gf.Matrix4d(1.).SetTranslate(Gf.Vec3d(0., gantry, 0.)) * matrix
            self.bound.UnionWith(Gf.BBox3d(local_range, transform).ComputeAlignedRange())
        directions = [matrix.TransformDir(v) for v in (Gf.Vec3d.YAxis(), Gf.Vec3d.XAxis(), Gf.Vec3d.ZAxis())]
        self.sites[key] = start, origin, directions, site.station, self.layer.GetAttributeAtPath(anchor.GetAttr().GetPath())
        return str(model.GetPath())

    def ready(self):
        self.authoring.GetPrimAtPath(self.path).CreateRelationship('iecs:pickTargets').SetTargets(self.pick_targets)
        types = Sdf.ValueTypeNames
        def field(name, kind):
            return attribute_spec(self.layer, self.path.AppendProperty(name), kind)
        self.positions = Vt.Vec3fArray(self.positions)
        self.scales = Vt.Vec3fArray(self.scales)
        self.rotations = Vt.QuatfArray(self.rotations)
        with Sdf.ChangeBlock():
            self.position_spec = field('positions', types.Point3fArray)
            self.position_spec.default = self.positions
            self.scale_spec = field('scales', types.Float3Array)
            self.scale_spec.default = self.scales
            field('protoIndices', types.IntArray).default = Vt.IntArray(list(range(self.part_count)) * len(self.sites))
            # RTX consumers also read the original half-quaternion field.
            self.rotationsh = Vt.QuathArray([Gf.Quath(q) for q in self.rotations])
            self.rotation_half_spec = field('orientations', types.QuathArray)
            self.rotation_full_spec = field('orientationsf', types.QuatfArray)
            self.rotation_half_spec.default = self.rotationsh
            self.rotation_full_spec.default = self.rotations
            field('extent', types.Float3Array).default = Vt.Vec3fArray([Gf.Vec3f(self.bound.GetMin()),
                                                                      Gf.Vec3f(self.bound.GetMax())])
        self.session.subLayerPaths.insert(0, self.layer.identifier)
        self.authoring = None
        self.inst = UsdGeom.PointInstancer.Get(self.stage, self.path)

    def retire(self):
        # Publish the deactivation while the prototype hierarchy is still
        # composed. Removing the entire fleet layer in the same notice can
        # leave a frozen crane over the next session's moving cargo.
        if getattr(self, 'inst', None):
            with Usd.EditContext(self.stage, self.session):
                self.inst.GetPrim().SetActive(False)

    def move(self, key, gantry, trolley, hoist):
        self.move_metres(key, 2. * gantry, 3. * trolley, 1.5 * hoist, 0.)

    def move_metres(self, key, gantry, trolley, lift, lock_angle):
        axes = gantry, trolley, lift, lock_angle
        previous = self._last_axes[key]
        if axes == previous:
            return
        start, origin, (along, across, up), station, anchor = self.sites[key]
        gantry_changed = gantry != previous[0]
        carriage_changed = gantry_changed or trolley != previous[1]
        lift_changed = lift != previous[2]
        mounts = self._lock_mounts[key]
        first_lock = start + 3 + len(self.cable_ends)
        if carriage_changed or lift_changed:
            frame = origin + along * gantry
            carriage = frame + across * trolley
            tip_base = carriage + up * lift
            if gantry_changed:
                self._pending_anchors[key] = anchor, Gf.Vec3d(0., station + gantry, 0.)
                self.positions[start] = Gf.Vec3f(frame)
            if carriage_changed:
                self.positions[start+1] = Gf.Vec3f(carriage)
            self.positions[start+2] = Gf.Vec3f(tip_base)
            for index, (bottom, top) in enumerate(self.cable_ends, start+3):
                fraction = lift / (top - bottom)
                self.positions[index] = Gf.Vec3f(carriage + up * (top * fraction))
                if lift_changed:
                    self.scales[index] = Gf.Vec3f(1., 1., 1. - fraction)
            for index, (offset, _) in enumerate(mounts, first_lock):
                self.positions[index] = Gf.Vec3f(tip_base + offset)
            self._positions_dirty = True
            self._scales_dirty |= lift_changed
        if mounts and lock_angle != previous[3]:
            turn = Gf.Quatf(Gf.Rotation(Gf.Vec3d.ZAxis(), lock_angle).GetQuat())
            for index, (_, rotation) in enumerate(mounts, first_lock):
                self.rotations[index] = rotation * turn
                self.rotationsh[index] = Gf.Quath(self.rotations[index])
            self._rotations_dirty = True
        self._last_axes[key] = axes

    def flush(self):
        # Publish the selectable gantry anchors and the rendered instances
        # together, including when multiple RTGs advance in the same frame.
        with Sdf.ChangeBlock():
            for anchor, position in self._pending_anchors.values():
                anchor.default = position
            self._pending_anchors.clear()
            if self._positions_dirty:
                self.position_spec.default = self.positions
                self._positions_dirty = False
            if self._scales_dirty:
                self.scale_spec.default = self.scales
                self._scales_dirty = False
            if self._rotations_dirty:
                self.rotation_half_spec.default = self.rotationsh
                self.rotation_full_spec.default = self.rotations
                self._rotations_dirty = False
