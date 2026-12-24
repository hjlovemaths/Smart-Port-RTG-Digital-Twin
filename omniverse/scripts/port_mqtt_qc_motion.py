"""Session-only motion for the surveyed Waisi /QC template, in metres."""
from functools import lru_cache
import math
import struct

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt


# /World/ImportedCranes/STS_01 in waisi.usda is the source of the baked
# template. Its trolley travel [-14.749035, 80.130311] is relative to the
# parked spreader at Y=-10.713054. Hoist limits are world contact heights.
TROLLEY_LIMITS = (-25.462, 69.417)
HOIST_LIMITS = (1.0, 34.390)
RAIL_Z = .105
# build_sts_cad_fleet.SPREADER_ROOF_Y = -50 CAD mm on the spreader.
CONTACT_OFFSET_Z = -.05

# A thin linear BasisCurve breaks up at the production follow camera's
# sampling scale. Use one opaque mesh per crane, with four continuous runs.
# The extra diameter is a display allowance, not a cable specification.
ROPE_RADIUS = .075
ROPE_SIDES = 8
_RING = tuple((math.cos(math.tau*i/ROPE_SIDES), math.sin(math.tau*i/ROPE_SIDES))
              for i in range(ROPE_SIDES))


@lru_cache(maxsize=4)
def _wire_template(ends):
    """Share the parked wires and topology even before the first PLC sample."""
    layer = Sdf.Layer.CreateAnonymous('qc-wires.usda')
    stage = Usd.Stage.Open(layer)
    UsdGeom.Xform.Define(stage,'/QC')
    source = UsdGeom.BasisCurves.Define(stage,'/QC/Cables')
    source.CreateVisibilityAttr().Set(UsdGeom.Tokens.invisible)
    mesh = UsdGeom.Mesh.Define(stage,'/QC/HoistWires')
    mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
    mesh.CreateDisplayColorAttr([(.055,.061,.068)])
    faces = []
    for rope in range(len(ends)//2):
        base = rope*2*ROPE_SIDES
        for i in range(ROPE_SIDES):
            a,b = base+i,base+(i+1)%ROPE_SIDES
            faces.extend((a,b,b+ROPE_SIDES,a+ROPE_SIDES))
    mesh.CreateFaceVertexCountsAttr([4]*(len(faces)//4))
    mesh.CreateFaceVertexIndicesAttr(faces)
    vertices = _wire_vertices([Gf.Vec3f(*p) for p in ends])
    mesh.CreatePointsAttr(vertices)
    mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(vertices))
    return layer


def mount_wires(cad):
    source = cad.GetChild('Cables')
    if not source or not source.IsA(UsdGeom.BasisCurves):
        return
    ends = source.GetAttribute('points').Get()
    if ends and len(ends)==8:
        overlay = _wire_template(tuple(tuple(p) for p in ends))
        cad.GetReferences().AddReference(overlay.identifier,'/QC',
                                         position=Usd.ListPositionFrontOfPrependList)


def _wire_vertices(ends):
    vertices = []
    for i in range(0,len(ends),2):
        lower,upper = ends[i],ends[i+1]
        direction = (upper-lower).GetNormalized()
        # The trolley is always above the spreader. This fixed reference
        # keeps the ring from flipping when the tool passes through vertical.
        u = Gf.Cross(Gf.Vec3f.YAxis(),direction).GetNormalized()*ROPE_RADIUS
        v = Gf.Cross(direction,u)
        offsets = [u*c+v*s for c,s in _RING]
        vertices.extend(lower+d for d in offsets)
        vertices.extend(upper+d for d in offsets)
    return Vt.Vec3fArray(vertices)

# First vertex and native pivot (mm) of each 吊具板04 in waigaoqiao_edge_quay.
# The offline test independently recovers these ranges from the unbaked CAD.
PINS = ((13944, -1130, -2926), (14352, -1130, 2926),
        (14496, 1130, -2926), (14640, 1130, 2926))
# Native CAD is already in the 20 ft setting. The longer boxes have their
# outside lock centres 103.5 mm in from either end. Only the end frames,
# pins and guides move. The suspension lugs and central sleeves stay fixed.
TRAVEL_MM = {20: 0., 40: 11985./2-2926., 45: 13509./2-2926.}
END_PARTS = ((6171, 6257), (6260, 6518), (7212, 7316), (9344, 15432))
# The four guide profiles Mesh_41/51/52/53 in the original Hong Kong CAD.
SLEEVES = ((-397., 598.5), (808.5, 598.5), (402., 594.5), (-803., 594.5))


def _extend_ends(points, inverse, offset):
    """Translate contiguous CAD parts as Vt arrays, without a Python USD call per vertex."""
    a,b,c,d = (row[2] for row in inverse)
    for start,end in END_PARTS:
        first,sign = start,0
        vertices = struct.iter_unpack('fff', memoryview(points)[start:end])
        for i,(x,y,z) in enumerate(vertices,start):
            native_z = a*x+b*y+c*z+d
            if abs(native_z) < 2600.:
                return False
            side = 1 if native_z > 0 else -1
            if side != sign:
                if sign:
                    points[first:i] = points[first:i] + offset*sign
                first,sign = i,side
        points[first:end] = points[first:end] + offset*sign
    return True


def _inner_rails(layer, basis, travel):
    """Fit one nested steel section from each sleeve to each rigid end."""
    stage = Usd.Stage.Open(layer)
    rail = UsdGeom.Mesh.Define(stage, '/Hoist/ExtensionRails')
    points, indices = [], []
    # 89 x 365 mm slides with 8 mm corner bevels. At 45 ft the inboard
    # 320 mm of each 4.15 m member is still inside its stationary sleeve.
    profile = ((-36.5,-182.5),(36.5,-182.5),(44.5,-174.5),(44.5,174.5),
               (36.5,182.5),(-36.5,182.5),(-44.5,174.5),(-44.5,-174.5))
    for x,y in SLEEVES:
        for sign in (-1.,1.):
            tip = sign*(2926.+travel)
            first = len(points)
            for z in sorted((tip, tip-sign*4150.)):
                points.extend(Gf.Vec3f(basis.Transform(Gf.Vec3d(x+dx,y+dy,z))) for dx,dy in profile)
            for i in range(8):
                a,b = first+i, first+(i+1)%8
                indices.extend((a,b,b+8,a+8))
    rail.CreatePointsAttr(points)
    rail.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(rail.GetPointsAttr().Get()))
    rail.CreateFaceVertexCountsAttr([4]*(len(indices)//4))
    rail.CreateFaceVertexIndicesAttr(indices)
    rail.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
    # Resolve the same steel finish as the original slide profiles when
    # this anonymous layer is composed with the shared hoist reference.
    UsdShade.MaterialBindingAPI.Apply(rail.GetPrim())
    rail.GetPrim().CreateRelationship('material:binding').SetTargets(['/Hoist/Looks/Material_27'])


@lru_cache(maxsize=5)
def _spreader_pose(source, size_ft, locked):
    """Share one anonymous USD override for each non-default size/lock pair."""
    # The bake concatenates source meshes in traversal order. Each 吊具板04
    # contributes one continuous run of 144 vertices. Other nearby vertices
    # belong to the spreader frame and must stay in place. Dimensions in
    # native CAD millimetres match imported_sts_spreader.NATIVE_PIN_X/Z.
    basis = source.GetAttributeAtPath('/Hoist.iecs:bakedBasis').default
    inverse = basis.GetInverse()
    points = source.GetAttributeAtPath('/Hoist/CAD.points').default
    normals = source.GetAttributeAtPath('/Hoist/CAD.primvars:normals').default

    if len(points) != 15432 or len(normals) != len(points):
        print('[port-mqtt] QC twistlock geometry changed, keeping the original spreader')
        return None
    turn = Gf.Rotation(basis.TransformDir(Gf.Vec3d.YAxis()).GetNormalized(), 90.)
    for first, x, z in PINS:
        pivot = basis.Transform(Gf.Vec3d(x, 0, z))
        for index in range(first, first+144):
            point = Gf.Vec3d(points[index])
            px, py, pz = inverse.Transform(point)
            if abs(px-x) > 28.01 or abs(pz-z) > 50.01 or not -100.16 <= py <= 4.85:
                print('[port-mqtt] QC twistlock pivot mismatch, keeping the original spreader')
                return None
            if locked:
                points[index] = Gf.Vec3f(pivot + turn.TransformDir(point - pivot))
                normals[index] = Gf.Vec3f(turn.TransformDir(Gf.Vec3d(normals[index])))
    travel = TRAVEL_MM[size_ft]
    layer = Sdf.Layer.CreateAnonymous(f'qc_spreader_{size_ft}_{int(locked)}.usda')
    mesh = Sdf.CreatePrimInLayer(layer, '/Hoist/CAD')
    if travel:
        offset = Gf.Vec3f(basis.TransformDir(Gf.Vec3d(0, 0, travel)))
        if not _extend_ends(points, inverse, offset):
            print('[port-mqtt] QC end frame mismatch, keeping the original spreader')
            return None
        extent = UsdGeom.PointBased.ComputeExtent(points)
        Sdf.AttributeSpec(mesh, 'extent', Sdf.ValueTypeNames.Float3Array).default = extent
        _inner_rails(layer, basis, travel)
    Sdf.AttributeSpec(mesh, 'points', Sdf.ValueTypeNames.Point3fArray).default = points
    if locked:
        Sdf.AttributeSpec(mesh, 'primvars:normals', Sdf.ValueTypeNames.Normal3fArray).default = normals
    return layer


def _axes(motion):
    if not isinstance(motion, dict):
        return None
    y, z = motion.get('trolley_m'), motion.get('hoist_m')
    if (type(y) in (float, int) and TROLLEY_LIMITS[0] <= y <= TROLLEY_LIMITS[1]
            and type(z) in (float, int) and z <= HOIST_LIMITS[1]
            and (z >= HOIST_LIMITS[0] or (motion.get('hatch_travel') and y > 14. and z >= -20.))):
        return y, z
    return None


class QCMotion:
    """Use the primary trolley, four suspension ropes and one spreader.

    trolley_m grows seaward from the midpoint of the two gantry rails.
    hoist_m is height above ground at the container contact plane.
    The caller drops stale samples by passing None.
    """
    def __init__(self, cad_prim):
        self.cad = cad_prim
        frame = UsdGeom.Xformable(cad_prim).GetLocalTransformation()
        self.contact_x = frame.Transform(cad_prim.GetChild('Hoist').GetAttribute('xformOp:translate').Get())[0]
        self.axes = None
        self.size_ft = 20
        self.locked = False
        self.mounted = False

    def contact(self, motion):
        axes = _axes(motion)
        if axes is not None:
            return self.contact_x, axes[0], 0., HOIST_LIMITS[1]

    def _mount(self):
        # Only the outer transform needs to be editable. Keep all three
        # mesh/material assemblies shared across live cranes.
        cad = self.cad
        cad.SetInstanceable(False)
        gantry, trolley, hoist, rope = (cad.GetChild(p) for p in ('Gantry', 'Trolley', 'Hoist', 'Cables'))
        for part in (gantry, trolley, hoist):
            part.SetInstanceable(True)
        self.cart = UsdGeom.Xformable(trolley).AddTranslateOp(opSuffix='live')
        self.hoist = hoist
        self.source = hoist.GetChild('CAD').GetAttribute('points').GetPropertyStack()[0].layer
        self.spreader = hoist.GetAttribute('xformOp:translate')
        self.points = UsdGeom.BasisCurves(rope).GetPointsAttr()
        self.origin = self.spreader.Get()
        self.ends = self.points.Get()
        wires = UsdGeom.Mesh(cad.GetChild('HoistWires'))
        self.wire_points,self.wire_extent = wires.GetPointsAttr(),wires.GetExtentAttr()
        # The meshes were baked in the survey's axes. Remove the embedded
        # rotation before applying each equipment root's own heading.
        frame = UsdGeom.Xformable(cad).GetLocalTransformation()
        local = frame.Transform(self.origin)
        self.home_y = local[1]
        self.home_z = local[2] + RAIL_Z + CONTACT_OFFSET_Z
        self.seaward = frame.GetInverse().TransformDir(Gf.Vec3d.YAxis())
        self.along = frame.GetInverse().TransformDir(Gf.Vec3d.XAxis())
        self.mounted = True
        print(f'[port-mqtt] QC {cad.GetPath()} · Trolley, Hoist, Cables '
              f'· home Y={self.home_y:.3f} Z={self.home_z:.3f} m')

    def update(self, motion, batch=None):
        axes = _axes(motion)
        if axes:
            # The rendered lock centre can change with the target even
            # while both encoder readings stay constant.
            axes = (*axes, *motion.get('contact_shift',(0.,0.)))
        # Only the main, waterside spreader exists in this CAD template.
        locked = axes is not None and motion.get('locked') is True
        # A transient invalid size code must not retract a working spreader.
        size_ft = motion.get('size_ft') if axes else 20
        if size_ft not in TRAVEL_MM:
            size_ft = self.size_ft
        changed = (size_ft, locked) != (self.size_ft, self.locked)
        if axes == self.axes and not changed:
            return axes is not None
        stage = self.cad.GetStage()
        with Usd.EditContext(stage, stage.GetSessionLayer()):
            if not self.mounted:
                self._mount()
            if changed:
                overlay = _spreader_pose(self.source, size_ft, locked) if size_ft != 20 or locked else None
                refs = self.hoist.GetReferences()
                # Replace the session opinion atomically. Keep the weaker,
                # authored CAD reference providing the materials and topology.
                with Sdf.ChangeBlock():
                    refs.ClearReferences()
                    if overlay:
                        refs.AddReference(overlay.identifier, '/Hoist',
                                          position=Usd.ListPositionFrontOfPrependList)
                self.size_ft, self.locked = size_ft, locked
            if axes == self.axes:
                return axes is not None
            y, z, along, cross = axes or (self.home_y, self.home_z, 0., 0.)
            cart_y = min(TROLLEY_LIMITS[1],max(TROLLEY_LIMITS[0],y+cross))
            shift = self.seaward * (cart_y - self.home_y)
            bottom = (self.seaward * (y+cross-self.home_y) + self.along*along
                      + Gf.Vec3d(0, 0, z - self.home_z))
            # In the source BasisCurves each pair is [lower, upper].
            points = Vt.Vec3fArray([p + Gf.Vec3f(shift if i % 2 else bottom)
                                    for i, p in enumerate(self.ends)])
            writes = [] if batch is None else batch
            if not self.axes or y != self.axes[0] or cross != self.axes[3]:
                writes.append((self.cart, shift))
            writes.extend(((self.spreader, self.origin + bottom), (self.points, points)))
            vertices = _wire_vertices(points)
            writes.extend(((self.wire_points,vertices),
                           (self.wire_extent,UsdGeom.PointBased.ComputeExtent(vertices))))
            if batch is None:
                with Sdf.ChangeBlock():
                    for attr, value in writes:
                        attr.Set(value)
        self.axes = axes
        return axes is not None
