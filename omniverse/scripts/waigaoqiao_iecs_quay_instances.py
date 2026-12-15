"""Render the surveyed quay cranes with four batched USD point instancers."""
from pathlib import Path
import math
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt
from smartport.agent_panel import imported_sts
from smartport.agent_panel.imported_sts_spreader import Spreader

from usd_motion_properties import attribute_spec, create_focus_bounds
from waisi_crane_detail import STS_DIAMETER_M, attach_running_gear


BAKED_QUAY = Path(__file__).resolve().parents[1] / 'assets/sts/waigaoqiao_edge_quay.usdc'


class QuayRenderModel:
    """The three measured CAD render groups and the calibrated source bindings."""

    def __init__(self, template):
        self.spreader = 'HongKongSpreader'
        path = template.GetPath()
        targets = template.GetRelationship('sts:trolleyParts').GetTargets()
        moving = {p for p in targets if p != path.AppendChild(self.spreader)}
        if not moving or len({p.GetParentPath() for p in moving}) != 1:
            raise ValueError('当前桥吊的 CAD 小车部件分组未标定')
        self.parts = tuple(sorted(p.MakeRelativePath(path) for p in moving))
        self.library = Sdf.Layer.FindOrOpen(str(BAKED_QUAY))
        if not self.library or self.library.customLayerData.get('iecs:calibratedAxes') != 'waisi_world':
            raise ValueError(f'缺少已标定的桥吊渲染模型：{BAKED_QUAY}')


QUAY = '/World/WaigaoqiaoEdgeFleet/Quay'


class _Instances:
    def __init__(self, stage, layer, name, library, template_cable):
        self.positions, self.rotations, self.scales = [], [], []
        self.pose_dirty = self.shape_dirty = False
        self.layer = layer
        basis = library.GetAttributeAtPath('/' + name + '.iecs:bakedBasis')
        self.inverse_baked_basis = basis.default.GetInverse() if basis else None
        self.instancer = UsdGeom.PointInstancer.Define(stage, QUAY + '/' + name)
        path = self.instancer.GetPath().AppendChild('Geometry')
        if name == 'Cables':
            # Use a mesh prototype: the Kit point-instancer render path does
            # not reliably draw BasisCurves prototypes. Z remains the unit
            # segment axis so its two ends and diameter follow the old poses.
            scale = UsdGeom.XformCache().GetLocalToWorldTransform(template_cable.GetPrim()).TransformDir(
                Gf.Vec3d.XAxis()).GetLength()
            radius = max(STS_DIAMETER_M, template_cable.GetWidthsAttr().Get()[0] * scale) / 2.
            sides = 8
            points = [Gf.Vec3f(radius * math.cos(2. * math.pi * i / sides),
                               radius * math.sin(2. * math.pi * i / sides), z)
                      for z in (0., 1.) for i in range(sides)]
            mesh = UsdGeom.Mesh.Define(stage, path)
            mesh.CreatePointsAttr(points)
            mesh.CreateFaceVertexCountsAttr([4] * sides)
            mesh.CreateFaceVertexIndicesAttr([vertex for i in range(sides)
                                              for vertex in (i, (i+1) % sides,
                                                             (i+1) % sides + sides, i + sides)])
            mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
            mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(points))
            color = template_cable.GetDisplayColorAttr().Get()
            UsdGeom.PrimvarsAPI(mesh).CreatePrimvar(
                'displayColor', Sdf.ValueTypeNames.Color3fArray, UsdGeom.Tokens.uniform
            ).Set([color[0]] * sides)
            if library.GetPrimAtPath('/HoistRope'):
                rope = UsdShade.Material.Define(stage, path.AppendChild('HoistRope'))
                rope.GetPrim().GetReferences().AddReference(library.identifier, '/HoistRope')
                UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(rope)
        else:
            proto = UsdGeom.Xform.Define(stage, path).GetPrim()
            proto.GetReferences().AddReference(library.identifier, '/' + name)
            if name == 'Gantry':
                attach_running_gear(proto, 'STS')
        self.instancer.CreatePrototypesRel().SetTargets([path])

    def append_pose(self, matrix):
        if self.inverse_baked_basis is not None:
            matrix = self.inverse_baked_basis * matrix
        transform = Gf.Transform(matrix)
        self.positions.append(Gf.Vec3f(matrix.ExtractTranslation()))
        self.rotations.append(Gf.Quatf(transform.GetRotation().GetQuat()))
        self.scales.append(Gf.Vec3f(transform.GetScale()))

    def finish(self, extent):
        self.instancer.CreateIdsAttr(list(range(len(self.positions))))
        self.instancer.CreateProtoIndicesAttr([0] * len(self.positions))
        self.instancer.CreateExtentAttr(extent)
        positions = self.instancer.CreatePositionsAttr(self.positions)
        rotations = self.instancer.CreateOrientationsfAttr(self.rotations)
        compatible = self.instancer.CreateOrientationsAttr([Gf.Quath(q) for q in self.rotations])
        scales = self.instancer.CreateScalesAttr(self.scales)
        self.position_spec = self.layer.GetAttributeAtPath(positions.GetPath())
        self.rotation_spec = self.layer.GetAttributeAtPath(rotations.GetPath())
        self.half_rotation_spec = self.layer.GetAttributeAtPath(compatible.GetPath())
        self.scale_spec = self.layer.GetAttributeAtPath(scales.GetPath())
        self.pose_dirty = self.shape_dirty = False


class QuayEncoder:
    def __init__(self, stage, layer, crane, parts, batch, index, detailed_hoist=False):
        self.path = str(crane.GetPath())
        self.index, self.batch = index, batch
        self.state, self.limits = imported_sts.positions(crane), imported_sts.limits(crane)
        self.home = crane.GetAttribute('sts:hoistHome').Get()
        rig = crane.GetChild(parts.spreader)
        hoist = rig.GetChild('spreader')
        cable = rig.GetChild('SuspensionCables')
        cache = UsdGeom.XformCache()
        body_world, hoist_world, cable_world = [cache.GetLocalToWorldTransform(p) for p in (crane, hoist, cable)]
        self.gantry, self.trolley = imported_sts.travel_directions(body_world)
        self.body_origin = body_world.ExtractTranslation()
        self.hoist_origin = hoist_world.ExtractTranslation()
        self.spreader = None
        self.ends = [cable_world.Transform(Gf.Vec3d(p)) for p in cable.GetAttribute('points').Get()]
        if len(self.ends) != 8 or list(cable.GetAttribute('curveVertexCounts').Get()) != [2]*4:
            raise ValueError(f'{crane.GetName()} 的吊索端点与测绘模型不符')
        for group, matrix in (('Gantry', body_world), ('Trolley', body_world), ('Hoist', hoist_world)):
            if group in batch:
                batch[group].append_pose(matrix)
        for _ in range(4):
            batch['Cables'].append_pose(Gf.Matrix4d(1))
        self.ops, self.readbacks = [], []
        installed = crane.GetRelationship('sts:trolleyParts').GetTargets()
        if set(installed) != {crane.GetPath().AppendPath(p) for p in parts.parts} | {rig.GetPath()}:
            raise ValueError(f'{crane.GetName()} 的小车分组与测绘模板不符')
        # Replace disk-authored CAD only. Registry decals and other session
        # attachments still inherit this device's real moving anchors.
        roots = [(crane, rig), (rig, hoist)]
        if not detailed_hoist:
            roots.append((hoist, None))
        else:
            self.spreader = Spreader(stage, hoist, layer, head_cache=parts.head_cache,
                                     batch_geometry=True, mount_cache=parts.spreader_templates)
            new_scale, travel = self.spreader.dimensions(20)
            self.spreader.travel = travel
            scale = hoist.GetAttribute('xformOp:scale:demoCargo').Get() or Gf.Vec3d(1.)
            hoist_ratio = Gf.Matrix4d(1.).SetScale(Gf.Vec3d(*(new_scale[i]/scale[i] for i in range(3))))
        inactive = [child.GetPath() for parent, keep in roots
                    for child in parent.GetChildren() if child != keep
                    and any(not spec.layer.anonymous for spec in child.GetPrimStack())]
        with Sdf.ChangeBlock():
            for path in inactive:
                Sdf.CreatePrimInLayer(layer, path).active = False
            root_spec = Sdf.CreatePrimInLayer(layer, crane.GetPath())
            relationship = Sdf.RelationshipSpec(root_spec, 'sts:trolleyParts', custom=True)
            relationship.targetPathList.explicitItems = [rig.GetPath()]
            for axis, node, direction in zip(('gantry', 'trolley', 'hoist'), (crane, rig, hoist),
                                             (self.gantry, self.trolley, Gf.Vec3d.ZAxis())):
                frame = UsdGeom.Xformable(node)
                pose = frame.GetLocalTransformation()
                if node == hoist and detailed_hoist:
                    pose = hoist_ratio * pose
                local = cache.GetLocalToWorldTransform(node.GetParent()).GetInverse().TransformDir(direction)
                name = 'xformOp:transform:edgeEncoder'
                op = attribute_spec(layer, node.GetPath().AppendProperty(name), Sdf.ValueTypeNames.Matrix4d)
                op.default = pose
                order = ['!resetXformStack!', name] if frame.GetResetXformStack() else [name]
                attribute_spec(layer, node.GetPath().AppendProperty('xformOpOrder'), Sdf.ValueTypeNames.TokenArray,
                               Sdf.VariabilityUniform).default = Vt.TokenArray(order)
                self.ops.append((op, pose, local))
                self.readbacks.append(attribute_spec(layer, crane.GetPath().AppendProperty('sts:' + axis + 'Position'),
                                                      Sdf.ValueTypeNames.Double, custom=True))
        self.last_axes = (None, None, None)
        self.set_axes(self.state['gantry'], self.state['trolley'], self.state['hoist'])

    def set_axes(self, gantry, trolley, hoist):
        axes = gantry, trolley, hoist
        previous = self.last_axes
        if axes == previous:
            return
        drift = hoist - self.home
        body = self.gantry * gantry
        cart = body + self.trolley * trolley
        raised = Gf.Vec3d(0., 0., drift)
        if gantry != previous[0]:
            self.batch['Gantry'].positions[self.index] = Gf.Vec3f(self.body_origin + body)
            self.batch['Gantry'].pose_dirty = True
        if gantry != previous[0] or trolley != previous[1]:
            self.batch['Trolley'].positions[self.index] = Gf.Vec3f(self.body_origin + cart)
            self.batch['Trolley'].pose_dirty = True
        if 'Hoist' in self.batch:
            self.batch['Hoist'].positions[self.index] = Gf.Vec3f(self.hoist_origin + cart + raised)
            self.batch['Hoist'].pose_dirty = True
        cables = self.batch['Cables']
        cables.pose_dirty = True
        for i in range(4):
            pos = self.index * 4 + i
            bottom = self.ends[2*i] + raised
            cables.positions[pos] = Gf.Vec3f(bottom + cart)
            # Translation preserves each wire's direction and length.
            if hoist == previous[2]:
                continue
            cables.shape_dirty = True
            direction = self.ends[2*i+1] - bottom
            cables.rotations[pos] = Gf.Quatf(Gf.Rotation(Gf.Vec3d.ZAxis(), direction).GetQuat())
            cables.scales[pos] = Gf.Vec3f(1., 1., direction.GetLength())
        for (spec, rest, direction), travel, readback, value, old in zip(
                self.ops, (gantry, trolley, drift), self.readbacks, axes, previous):
            if value == old:
                continue
            spec.default = rest * Gf.Matrix4d(1).SetTranslate(direction * travel)
            readback.default = value
        self.last_axes = axes


class QuayPointFleet:
    def __init__(self, stage, layer, template, *, detailed_hoist=False):
        self.stage, self.layer = stage, layer
        self.detailed_hoist = detailed_hoist
        # In protocol mode leave the live CAD untouched until every encoder,
        # detailed spreader and draw prototype is ready. Kit otherwise resyncs
        # the whole visible crane repeatedly while each one is being mounted.
        self.control_stage = Usd.Stage.CreateInMemory('edge_quay_controls.usda') if detailed_hoist else None
        self.control_layer = self.control_stage.GetRootLayer() if self.control_stage else layer
        self.parts = QuayRenderModel(template)
        self.parts.head_cache = {}
        self.parts.spreader_templates = {}
        self.bounds = Gf.Range3d()
        bbox = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render'], useExtentsHint=True)
        self.template_bounds = bbox.ComputeUntransformedBound(template).ComputeAlignedRange()
        cable = UsdGeom.BasisCurves(template.GetChild(self.parts.spreader).GetChild('SuspensionCables'))
        # Build on a private stage. Hydra must never observe an instancer until
        # its prototype, indices, positions and orientations are all populated.
        self.draw_stage = Usd.Stage.CreateInMemory('edge_quay_draw.usda')
        self.draw_layer = self.draw_stage.GetRootLayer()
        names = ('Gantry', 'Trolley', 'Cables') if detailed_hoist else ('Gantry', 'Trolley', 'Hoist', 'Cables')
        self.groups = {name: _Instances(self.draw_stage, self.draw_layer, name, self.parts.library, cable)
                       for name in names}
        root = self.draw_stage.GetPrimAtPath(QUAY)
        root.CreateRelationship('iecs:pickTargets', custom=True).SetTargets([
            Sdf.Path(imported_sts.CRANE_ROOT).AppendChild(name) for name in imported_sts.CRANES])

    def add(self, crane, index):
        pose = UsdGeom.XformCache().GetLocalToWorldTransform(crane)
        for i in range(8):
            self.bounds.UnionWith(pose.Transform(self.template_bounds.GetCorner(i)))
        actor = QuayEncoder(self.stage, self.control_layer, crane, self.parts, self.groups, index, self.detailed_hoist)
        author = self.control_stage or self.stage
        with Usd.EditContext(author, self.control_layer):
            control = author.OverridePrim(crane.GetPath()) if self.control_stage else crane
            create_focus_bounds(control, [Gf.Vec3f(self.template_bounds.GetMin()), Gf.Vec3f(self.template_bounds.GetMax())])
            control.CreateRelationship('iecs:renderInstances', custom=True).SetTargets(
                [g.instancer.GetPath() for g in self.groups.values()])
            control.CreateAttribute('iecs:firstInstance', Sdf.ValueTypeNames.Int, custom=True).Set(index)
        return actor

    def finish(self):
        # Protocol operations use the surveyed full axis range.
        padding = 140. if self.detailed_hoist else 12.
        extent = [Gf.Vec3f(self.bounds.GetMin() - Gf.Vec3d(padding)), Gf.Vec3f(self.bounds.GetMax() + Gf.Vec3d(padding))]
        for group in self.groups.values():
            group.finish(extent)
        self.control_layer.subLayerPaths.append(self.draw_layer.identifier)
        if self.control_stage:
            self.layer.subLayerPaths.append(self.control_layer.identifier)

    def flush(self):
        for group in self.groups.values():
            if group.pose_dirty:
                group.position_spec.default = Vt.Vec3fArray(group.positions)
                group.pose_dirty = False
        cables = self.groups['Cables']
        if not cables.shape_dirty:
            return
        cables.rotation_spec.default = Vt.QuatfArray(cables.rotations)
        cables.half_rotation_spec.default = Vt.QuathArray([Gf.Quath(q) for q in cables.rotations])
        cables.scale_spec.default = Vt.Vec3fArray(cables.scales)
        cables.shape_dirty = False
