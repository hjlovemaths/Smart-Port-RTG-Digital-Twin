"""Session-only RTG motion for the two Waisi monitor CAD gauges."""
from functools import lru_cache
from hashlib import sha256
import math
import re
import struct

from pxr import Gf, Sdf, Tf, Usd, UsdGeom, Vt

from rtg_cad_telescope import LOCK_PITCH
from rtg_live_control import _piecewise_map
from waigaoqiao_lock_heads import prepare_lock_heads
from waigaoqiao_rtg220_lock_fit import separate_lock_shanks
from waigaoqiao_rtg220_live import SHORT_SPREADER, TROLLEY_STACK_STOPS_M, TRUCK_STOP_READINGS_M


# TJ_RTGServer general_cfg.json, midline_mm_lane and midline_mm_row6..1.
# These are reference readings. Each yard supplies its own physical row centres.
LANE_M = .20
ROWS_M = (3.92, 6.74, 9.56, 12.38, 15.20, 18.02)


def _endpoints(original, fitted):
    """Rigid end travel on the calibrated mesh, including the fitted shanks."""
    yield 40, 0., fitted
    try:
        stage = Usd.Stage.Open(str(SHORT_SPREADER))
        endpoint = stage.GetDefaultPrim()
        short = endpoint.GetAttribute('smartPort:shortPoints').Get()
        digest = endpoint.GetAttribute('smartPort:longPointsSHA256').Get()
    except (Tf.ErrorException, RuntimeError):
        short = None
    if not short or len(short) != len(original) or sha256(memoryview(original)).hexdigest() != digest:
        print('[port-mqtt] RTG telescopic CAD unavailable or incompatible, retaining 40 ft')
        return
    # The endpoint identifies moving slide members even within the fixed
    # centre housing. Ignore micron-level conversion noise on the suspension.
    travel = (LOCK_PITCH[40] - LOCK_PITCH[20]) / 2
    sides = Vt.Vec3fArray([Gf.Vec3f(0, round(delta[1] / travel), 0) for delta in original - short])
    yield 20, -travel, fitted - sides * travel
    # YardStacks renders a 45 ft box by stretching the C40 mesh lengthwise.
    # Follow those actual corner openings, keeping the lock heads rigid.
    extension = LOCK_PITCH[40] * (13.716 / 12.192 - 1) / 2
    yield 45, extension, fitted + sides * extension


def _antenna_normals(stage):
    # The native gantry instancer consumes one normal per face, even if
    # the source declares vertex interpolation on the RTK subassembly.
    antenna = stage.GetPrimAtPath('/Gantry/Operating/RTK')
    if not antenna:
        return
    for prim in Usd.PrimRange(antenna):
        if not prim.IsA(UsdGeom.Mesh):
            continue
        part = UsdGeom.Mesh(prim)
        normals = part.GetNormalsAttr().Get()
        if normals and part.GetNormalsInterpolation() == UsdGeom.Tokens.vertex:
            indices = iter(part.GetFaceVertexIndicesAttr().Get())
            faces = [sum((normals[next(indices)] for _ in range(n)), Gf.Vec3f(0.)).GetNormalized()
                     for n in part.GetFaceVertexCountsAttr().Get()]
            part.GetNormalsAttr().Set(Vt.Vec3fArray(faces))
            part.SetNormalsInterpolation(UsdGeom.Tokens.uniform)


def _locks(stage):
    """Cut the CAD heads out once. Only four small meshes change between states."""
    source = stage.GetPrimAtPath('/Spreader')
    spreader = source.GetChild('Spreader')
    calibration = source.GetChild('LockCalibration')
    mesh = UsdGeom.Mesh(spreader.GetChild('Body'))
    original = mesh.GetPointsAttr().Get()
    ops = prepare_lock_heads(stage, spreader, calibration, UsdGeom.XformCache())
    fitted = mesh.GetPointsAttr().Get()
    separate_lock_shanks(mesh, fitted, spreader.GetAttribute('smartPort:contactDatum').Get())
    calibration.SetActive(False)
    for feet, travel, points in _endpoints(original, fitted):
        body = stage.DefinePrim(f'/Body{feet}', 'Xform')
        body.GetReferences().AddInternalReference('/Spreader')
        if travel:
            resized = UsdGeom.Mesh(body.GetChild('Spreader').GetChild('Body'))
            resized.GetPointsAttr().Set(points)
            resized.GetExtentAttr().Set(UsdGeom.PointBased.ComputeExtent(points))
        heads = stage.DefinePrim(f'/Open{feet}', 'Xform')
        heads.GetReferences().AddInternalReference('/Spreader')
        heads.GetChild('Spreader').GetChild('Body').SetActive(False)
        # Keep the reference to the red CAD finish, not the rest of the tool.
        for mat in list(heads.GetChild('Materials').GetChildren()):
            if mat.GetName() != 'rtg_spreader_twistlock_red':
                mat.SetActive(False)
        locked = stage.DefinePrim(f'/Closed{feet}', 'Xform')
        locked.GetReferences().AddInternalReference(heads.GetPath())
        for op in ops:
            name = op.GetAttr().GetPrim().GetName()
            body.GetChild('Spreader').GetChild(name).SetActive(False)
            if travel:
                pivot = heads.GetChild('Spreader').GetChild(name).GetAttribute('xformOp:transform')
                matrix = pivot.Get()
                seat = matrix.ExtractTranslation()
                seat[1] += travel if seat[1] > 0 else -travel
                pivot.Set(matrix.SetTranslateOnly(seat))
            turned = locked.GetChild('Spreader').GetChild(name)
            turned.GetAttribute(op.GetAttr().GetName()).Set(Gf.Vec3f(0., 0., 90.))


@lru_cache(maxsize=2)
def _parts(asset, template):
    """Partition by reference, preserving material paths and sharing heavy meshes."""
    # Inspect the complete parked model off-stage. Fabric must never see it
    # on the same device as the independently driven trolley and spreader.
    source_stage = Usd.Stage.OpenMasked(asset, Usd.StagePopulationMask([template]))
    model = source_stage.GetPrimAtPath(template + '/Operating')
    names = tuple(p.GetName() for p in model.GetChildren())
    bound = {target.name for child in model.GetChild('Ropes').GetChildren()
             for target in child.GetRelationship('material:binding').GetTargets()}
    unused_materials = [p.GetName() for p in model.GetChild('Materials').GetChildren()
                        if p.GetName() not in bound]
    layer = Sdf.Layer.CreateAnonymous('rtg_components.usda')
    moving = ('Trolley', 'Spreader', 'Ropes')
    for name in ('Gantry', *moving):
        root = Sdf.CreatePrimInLayer(layer, '/' + name)
        root.specifier = Sdf.SpecifierDef
        root.typeName = 'Xform'
        base = name == 'Gantry'
        source = template if base else template + '/Operating'
        root.referenceList.prependedItems = [Sdf.Reference(asset, source)]
        for child in names:
            if name == 'Spreader' and child == 'LockCalibration':
                continue
            omit = child in moving if base else child not in (name, 'Materials')
            if omit:
                relative = 'Operating/' + child if base else child
                Sdf.CreatePrimInLayer(layer, root.path.AppendPath(relative)).active = False
    # Only the 96-point rope mesh needs an individual vertex buffer.
    for material in unused_materials:
        Sdf.CreatePrimInLayer(layer, '/Ropes/Materials/' + material).active = False
    # The complete gantry is already instanced. Nested RTK antenna instances
    # lose their prototype in Fabric when several cranes leave together.
    for prim in Usd.PrimRange(model):
        if prim.IsInstance():
            path = prim.GetPath().ReplacePrefix(model.GetPath(), Sdf.Path('/Gantry/Operating'))
            Sdf.CreatePrimInLayer(layer, path).instanceable = False
    stage = Usd.Stage.Open(layer)
    _antenna_normals(stage)
    _locks(stage)
    return layer


def _guide(stage, site, half):
    if not site:
        # Ground-only preview has no survey prims. Use the nominal lane offset.
        return ((LANE_M, 3.316 - half),)
    if not isinstance(site, str) or not re.fullmatch(r'Yard_[A-Z0-9]+', site):
        return ()
    yard = stage.GetPrimAtPath('/World/PortMapData/' + site)
    if not yard:
        return ()
    tracks = yard.GetAttribute('iecs:wheelTrackCenters').Get()
    lane = yard.GetAttribute('iecs:truckLaneCenter').Get()
    rows = yard.GetAttribute('iecs:stackRowCenters').Get()
    axis = yard.GetAttribute('iecs:yardAxisEastNorth').Get()
    if not (tracks and len(tracks) == 2 and lane is not None and rows and len(rows) == 6 and axis):
        return ()
    if abs((tracks[1] - tracks[0]).GetLength() - 2 * half) > .002:
        return ()
    origin = (tracks[0] + tracks[1]) * .5
    # Survey.register_rtg faces the truck lane toward local -Y. The +90 degree
    # CAD wrapper therefore maps native trolley +X from lane toward the stacks.
    across = Gf.Cross(Gf.Vec3d.ZAxis(), Gf.Vec3d(*axis, 0.)).GetNormalized()
    if Gf.Dot(lane - origin, across) > 0:
        across = -across
    area = site[5:]
    stops = TROLLEY_STACK_STOPS_M.get(area, ROWS_M)
    truck = TRUCK_STOP_READINGS_M if area in TROLLEY_STACK_STOPS_M else (LANE_M,)
    return (tuple((v, Gf.Dot(lane - origin, across)) for v in truck) +
            tuple((v, Gf.Dot(row - origin, across)) for v, row in zip(stops, rows)))


def _number(value):
    return type(value) in (float, int) and -100 < value < 100 and math.isfinite(value)


class _RopeMesh:
    """Deform both CAD gauges from their parked vertices, never incrementally."""
    _face = struct.Struct('=12f')

    def __init__(self, mesh, points, split):
        self.points = mesh.GetPointsAttr()
        self.normals = mesh.GetNormalsAttr()
        self.extent = mesh.GetExtentAttr()
        self.rest = Vt.Vec3fArray(points)
        self.lift = Vt.Vec3fArray([Gf.Vec3f(0, 0, float(p[2] < split)) for p in points])
        # The two diagonals of each quad change in Z only. Their cross
        # product is therefore affine in the lift, even for slanted ropes.
        indices = iter(mesh.GetFaceVertexIndicesAttr().Get())
        self.faces = []
        for a, b, c, d in zip(indices, indices, indices, indices):
            u, v = points[c]-points[a], points[d]-points[b]
            base = Gf.Cross(u, v)
            slope = Gf.Cross(self.lift[c]-self.lift[a], v) + Gf.Cross(u, self.lift[d]-self.lift[b])
            self.faces.append((*base, slope[0], slope[1]))

    def append(self, writes, dz):
        vertices = self.rest + self.lift * dz
        normals = bytearray(len(self.faces)*self._face.size)
        for i, (x, y, z, dx, dy) in enumerate(self.faces):
            x, y = x+dx*dz, y+dy*dz
            scale = 1./max(1.e-10, math.sqrt(x*x+y*y+z*z))
            unit = (x*scale, y*scale, z*scale)
            self._face.pack_into(normals, i*self._face.size, *(unit*4))
        writes.extend(((self.points, vertices),
                       (self.normals, Vt.Vec3fArray.FromBuffer(memoryview(normals).cast('f'))),
                       (self.extent, UsdGeom.PointBased.ComputeExtent(vertices))))


class RtgMotion:
    """Mount one fixed gantry and one permanent tool in the session layer."""
    def __init__(self, cad_prim, asset, template):
        self.cad = cad_prim
        self.stage = cad_prim.GetStage()
        self.half = {'/RTG': 12.075, '/RTG1C': 11.735}[template]
        self.parts = _parts(asset, template)
        self.size_ft = 40
        self.sizes = (20, 40, 45) if self.parts.GetPrimAtPath('/Body20') else (40,)
        self.tool_path = self.cad.GetParent().GetPath().AppendChild('RTGTool')
        self._mount()
        spreader = self.body.GetChild('Spreader')
        self.datum = spreader.GetAttribute('smartPort:contactDatum').Get()
        self.points = tuple(self.mesh.GetPointsAttr().Get())
        heights = [p[2] for p in self.points]
        self.split = (min(heights) + max(heights)) / 2
        self.ropes = _RopeMesh(self.mesh, self.points, self.split)
        self.ceiling = (self.datum[2] + min(h for h in heights if h >= self.split)
                        - max(h for h in heights if h < self.split))
        self.last = None
        self.site = None
        self.guide = None
        self.update(None)

    def _pose(self, motion):
        if not isinstance(motion, dict):
            return None
        trolley, height = motion.get('trolley_m'), motion.get('hoist_m')
        if not _number(trolley) or not _number(height) or not 0 <= height < self.ceiling:
            return None
        site = motion.get('site')
        if self.guide is None or self.site != site:
            self.site, self.guide = site, _guide(self.stage, site, self.half)
        if not self.guide:
            return None
        (first, lane), (last, _) = self.guide[0], self.guide[-1]
        if 'lane_reading_m' in motion or 'trolley_direction' in motion:
            zero = motion.get('lane_reading_m', first)
            sign = motion.get('trolley_direction', 1)
            if not _number(zero) or not _number(sign) or sign not in (-1, 1):
                return None
            x = lane + sign * (trolley - zero)
        else:
            # Beyond the last marked stop keep metre-for-metre travel and
            # reject values outside this CAD gauge instead of clamping them.
            bounded = max(first, min(last, trolley))
            x = _piecewise_map(bounded, self.guide) + trolley - bounded
        if not -self.half < x < self.half:
            return None
        # Unknown or transitional feedback retains the unturned CAD pose.
        return x - self.datum[0], height - self.datum[2], motion.get('locked') is True

    def _mount(self):
        ref = self.parts.identifier
        self.cad.GetReferences().AddReference(ref, '/Gantry')
        self.cad.SetInstanceable(True)
        tool = UsdGeom.Xform.Define(self.stage, self.tool_path)
        tool.AddTransformOp().Set(UsdGeom.Xformable(self.cad).GetLocalTransformation())
        # Hydra's Kit scene delegate requires vector translation operations.
        self.travel = tool.AddTranslateOp()
        self.visible = tool.CreateVisibilityAttr()
        for name in ('Trolley', 'Ropes'):
            part = UsdGeom.Xform.Define(self.stage, self.tool_path.AppendChild(name))
            part.GetPrim().GetReferences().AddReference(ref, '/' + name)
            if name == 'Ropes':
                self.mesh = UsdGeom.Mesh(part.GetPrim().GetChild('Ropes'))
            else:
                part.GetPrim().SetInstanceable(True)
        # Fabric may retain the first prototype when a live instance's
        # reference is replaced. Bind each size once, and switch only the
        # visibility on the instance roots, never on a shared prototype.
        body = UsdGeom.Xform.Define(self.stage, self.tool_path.AppendChild('Spreader'))
        heads = UsdGeom.Xform.Define(self.stage, self.tool_path.AppendChild('Locks'))
        self.lift = body.AddTranslateOp()
        self.head_lift = heads.AddTranslateOp()
        self.variants = {}
        for group, parent in (('Body', body), ('Open', heads), ('Closed', heads)):
            for size in self.sizes:
                name = f'{group}{size}'
                part = UsdGeom.Xform.Define(self.stage, parent.GetPath().AppendChild(name))
                part.GetPrim().GetReferences().AddReference(ref, '/' + name)
                part.GetPrim().SetInstanceable(True)
                selected = name in ('Body40', 'Open40')
                self.variants[name] = part.CreateVisibilityAttr('inherited' if selected else 'invisible')
        self.body = self.variants['Body40'].GetPrim()
        self.heads = self.variants['Open40'].GetPrim()

    def contact(self, motion):
        """Contact datum in crane axes, plus world rail height and lift limit."""
        pose = self._pose(motion)
        if pose is not None:
            return -self.datum[1], self.datum[0]+pose[0], .112, self.ceiling-.001

    def update(self, motion, batch=None):
        live = self._pose(motion)
        # Keep the same tool mounted through signal expiry and recovery.
        pose = live if live is not None else (0., 0., False)
        size = motion.get('size_ft', 40) if live is not None else self.size_ft
        size = int(size) if size in self.sizes else 40
        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
            visibility = UsdGeom.Imageable(self.cad).GetVisibilityAttr().Get()
            if self.visible.Get() != visibility:
                self.visible.Set(visibility)
            dx, dz, locked = pose
            writes = [] if batch is None else batch
            if self.last is None or locked != self.last[2] or size != self.size_ft:
                body = self.variants[f'Body{size}']
                heads = self.variants[('Closed' if locked else 'Open') + str(size)]
                for previous, current in ((self.body, body), (self.heads, heads)):
                    if previous != current.GetPrim():
                        writes.append((self.variants[previous.GetName()], 'invisible'))
                        writes.append((current, 'inherited'))
                self.body, self.heads = body.GetPrim(), heads.GetPrim()
                self.size_ft = size
            if self.last is None or dx != self.last[0]:
                writes.append((self.travel, Gf.Vec3d(dx, 0, 0)))
            if self.last is None or dz != self.last[1]:
                writes.append((self.lift, Gf.Vec3d(0, 0, dz)))
                writes.append((self.head_lift, Gf.Vec3d(0, 0, dz)))
                self.ropes.append(writes, dz)
            if batch is None and writes:
                with Sdf.ChangeBlock():
                    for attr, value in writes:
                        attr.Set(value)
            self.last = pose
            return live is not None
