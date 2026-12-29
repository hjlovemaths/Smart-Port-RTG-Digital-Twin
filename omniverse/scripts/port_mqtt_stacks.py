"""Session-only Waisi stock, indexed for spreader contact in world metres."""
from collections import defaultdict
from dataclasses import dataclass, field, replace
import math
import re
from pathlib import Path
from zlib import crc32

import numpy as np
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt
from waigaoqiao_runtime import MAP_ROOT, YARD_POPULATION
from port_yard_models import NUMBERS, StockNumbers, model_for, model_length, prepare_models, print_load
from port_yard_signs import GREEN, YardPulse, YardSigns, linear, yard_colors

WIDTH, HEIGHT = 2.438, 2.591
SHORT, LONG = 6.058, 12.192
MODELS = '/World/PortPopulation/Models/'
LOADS = '/World/ProductionLoads'
OUTLINE = '/World/ProductionBoxSelection'
YARD_OUTLINES = '/World/ProductionYardSelection'
BAY_OUTLINES = '/World/ProductionBaySelection'
BAY_FRAMES = BAY_OUTLINES+'/Context'


def _outline(stage, path, points, color, width):
    """A single emissive line batch per style, visible over dark pavement."""
    from port_mqtt_vessels import _segments
    curves = _segments(stage, path, points, color)
    curves.GetWidthsAttr().Set([width])
    material = UsdShade.Material.Define(stage, path+'/Light')
    shader = UsdShade.Shader.Define(stage, path+'/Light/Surface')
    shader.CreateIdAttr('UsdPreviewSurface')
    for key in ('diffuseColor', 'emissiveColor'):
        shader.CreateInput(key, Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*color))
    material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), 'surface')
    UsdShade.MaterialBindingAPI.Apply(curves.GetPrim()).Bind(material)
    return shader


def _edges(corners):
    return [point for i,corner in enumerate(corners) for bit in (1,2,4)
            if not i & bit for point in (corner, corners[i+bit])]


def box_corners(box):
    angle = math.radians(box.yaw or 0)
    c,s = math.cos(angle),math.sin(angle)
    half, side = box.length/2+.025, WIDTH/2+.025
    return [(box.x+c*u-s*v, box.y+s*u+c*v, z)
            for z in (box.bottom+.025,box.top+.025)
            for u in (-half,half) for v in (-side,side)]


def _box_edges(box):
    return _edges(box_corners(box))


def _frame_shape(boxes):
    return tuple((b.slot,b.x,b.y,b.bottom,b.top,b.length,b.yaw) for b in boxes)


def _context_mesh(stage, boxes, overhead, *, white=False):
    """Batch all hollow box rims in one non-shadowing mesh per style."""
    path = BAY_FRAMES
    if not boxes:
        if stage.GetPrimAtPath(path):
            stage.RemovePrim(path)
        return
    # Construct the mitred rims together so changing rows does not require
    # a USD prim per box or overlapping strips at the corners.
    width = .075 if white else .062
    corners = np.asarray([box_corners(box) for box in boxes])
    if overhead:
        faces = corners[:,(4,5,7,6)]
    else:
        order = [(0,1,3,2),(4,5,7,6),(0,1,5,4),(1,3,7,5),(3,2,6,7),(2,0,4,6)]
        keep = np.ones((len(boxes),6),dtype=bool)
        planes = set()
        for i,box in enumerate(boxes):
            # Neighbouring tiers of equal length share one horizontal rim.
            for j,z in enumerate((box.bottom,box.top)):
                plane = (box.slot//10,round(z,4),box.length)
                keep[i,j] = plane not in planes
                planes.add(plane)
        faces = corners[:,order][keep]
    edges = faces[:,(1,3)]-faces[:,:1]
    edges *= width / np.linalg.norm(edges,axis=2,keepdims=True)
    u,v = edges[:,0],edges[:,1]
    inner = faces + np.stack((u+v,v-u,-u-v,u-v),axis=1)
    # RTX emission can be front-only even on a double-sided sheet. Close
    # the rim with oppositely wound faces and luminous inner/outer walls.
    plane = np.concatenate((faces,inner),axis=1)
    offset = np.cross(u,v)[:,None,:]*(.008/(width*width))
    vertices = np.concatenate((plane+offset,plane-offset),axis=1).reshape(-1,3).astype(np.float32)
    rim = []
    for i in range(4):
        j = (i+1)%4
        rim.extend((i,j,j+4,i+4, i+12,j+12,j+8,i+8,
                    i,i+8,j+8,j, i+4,j+4,j+12,i+12))
    indices = (16*np.arange(len(faces),dtype=np.int32)[:,None]+np.array(rim,dtype=np.int32)).ravel()

    color = Gf.Vec3f(2.8) if white else Gf.Vec3f(.44,1.35,1.65)
    mesh = UsdGeom.Mesh.Get(stage,path)
    if not mesh:
        mesh = UsdGeom.Mesh.Define(stage,path)
        mesh.CreateSubdivisionSchemeAttr('none')
        mesh.CreateDoubleSidedAttr(False)
        mesh.CreateDisplayColorAttr([color])
        UsdGeom.PrimvarsAPI(mesh).CreatePrimvar('doNotCastShadows',Sdf.ValueTypeNames.Bool).Set(True)
        material = UsdShade.Material.Define(stage,path+'/Light')
        shader = UsdShade.Shader.Define(stage,path+'/Light/Surface')
        shader.CreateIdAttr('UsdPreviewSurface')
        shader.CreateInput('diffuseColor',Sdf.ValueTypeNames.Color3f).Set(color*.28)
        shader.CreateInput('emissiveColor',Sdf.ValueTypeNames.Color3f).Set(color)
        shader.CreateInput('roughness',Sdf.ValueTypeNames.Float).Set(1.)
        material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(),'surface')
        UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(material)
    elif mesh.GetDisplayColorAttr().Get()[0] != color:
        mesh.GetDisplayColorAttr().Set([color])
        shader = UsdShade.Shader.Get(stage,path+'/Light/Surface')
        shader.GetInput('diffuseColor').Set(color*.28)
        shader.GetInput('emissiveColor').Set(color)
    points = Vt.Vec3fArray.FromNumpy(vertices)
    extent = UsdGeom.PointBased.ComputeExtent(points)
    with Sdf.ChangeBlock():
        mesh.GetPointsAttr().Set(points)
        mesh.GetExtentAttr().Set(extent)
        mesh.GetFaceVertexCountsAttr().Set(Vt.IntArray.FromNumpy(np.full(len(indices)//4,4,dtype=np.int32)))
        mesh.GetFaceVertexIndicesAttr().Set(Vt.IntArray.FromNumpy(indices))


def mask_demo_numbers(layer):
    """Baked door plates have no link to PointInstancer IDs or invisibleIds."""
    asset = Path(__file__).resolve().parents[1] / 'scenes/waisi_markings.usdc'
    if not asset.is_file():
        return
    markings = Sdf.Layer.FindOrOpen(asset.as_posix())
    root = markings.GetPrimAtPath('/World/ContainerMarkings')
    if root:
        for spec in root.nameChildren:
            # Keep ground corner paint, auxiliary lots and shared materials.
            if spec.name.startswith('Yard_') and 'marking:serialBase' in spec.attributes:
                Sdf.CreatePrimInLayer(layer, spec.path).active = False


@dataclass(frozen=True, eq=False)
class Box:
    block: str
    slot: int
    id: str
    x: float
    y: float
    bottom: float
    yaw: float | None  # World direction of the box, or unknown for an estimated lift.
    length: float
    height: float
    proto: int
    real: bool
    model: str = ''
    number: str = field(default='', repr=False)
    owner_code: str = field(default='', repr=False)

    @property
    def top(self):
        return self.bottom + self.height


def _size(row, bay):
    size = str(row.get('containerSize') or '').strip().upper()
    iso = str(row.get('isoCd') or '').strip().upper()
    if size.startswith('20') or (not size and iso.startswith('2')):
        length = SHORT
    elif size.startswith('45') or iso.startswith('L5'):
        length = 13.716
    elif size.startswith('40') or iso.startswith('4'):
        length = LONG
    else:
        length = SHORT if bay % 2 else LONG
    tall = size.endswith(('HC', 'HQ')) or (len(iso) == 4 and iso[1] == '5')
    return length, 2.896 if tall else HEIGHT


def _scale(box):
    return (1., box.length/model_length(box), box.height/HEIGHT)


@dataclass
class _QuayLoad:
    pose: tuple
    scale: UsdGeom.XformOp
    owner: Usd.Attribute
    visibility: Usd.Attribute


def _load_mesh(stage, path, model):
    # Native instancing at the mesh root can leave Fabric with just the
    # material subsets. Keep the composed geometry and its weather maps.
    mesh = UsdGeom.Mesh.Define(stage, path+'/CAD').GetPrim()
    mesh.GetReferences().AddInternalReference(MODELS+model)
    mesh.SetInstanceable(False)


class _Yard:
    """One existing PointInstancer. Its local Y axis is the measured bay axis."""
    def __init__(self, inst, record, cache):
        self.inst = inst
        self.block = record.GetName()[5:]
        self.matrix = cache.GetLocalToWorldTransform(inst.GetPrim())
        self.inverse = self.matrix.GetInverse()
        self.ground = self.matrix[3][2]
        self.yaw = math.degrees(math.atan2(self.matrix[1][1], self.matrix[1][0]))
        self.names = [p.name for p in inst.GetPrototypesRel().GetTargets()]
        # PortLod appends a display-only copy of the palette at runtime.
        # Box.proto stays canonical, including when a lift references a box.
        self.lod_offset = 0
        self.distant = len(self.names)
        self.models = {}
        self.numbers = StockNumbers(self)
        # Measured trolley stops run from R6 (near truck lane) to R1 (far).
        self.lanes = {6-i: self.inverse.Transform(p)[0] for i, p in enumerate(
            record.GetAttribute('iecs:stackRowCenters').Get())}
        self.bays = {n: self.inverse.Transform(Gf.Vec3d(*p, 0))[1] for n, p in zip(
            record.GetAttribute('iecs:bayNumbers').Get(), record.GetAttribute('iecs:bayCentersENU').Get())}
        self.boxes = {}
        self.removed = set()
        self.hidden = set(inst.GetInvisibleIdsAttr().Get() or ())
        self.level_limit = 9
        self.synced = False
        self.focus_bay = None
        self.focus_slot = None
        self.focus_lane = 0
        self.overhead = False
        self.display_revision = 0
        self.cutaway = set()
        # The baked demonstrator counts lanes from the opposite edge. Map by
        # surveyed centre once, before any live IECS inventory is applied.
        ids = inst.GetIdsAttr().Get()
        positions = inst.GetPositionsAttr().Get()
        slots = []
        for slot, point in zip(ids, positions):
            lane = min(self.lanes, key=lambda n: abs(self.lanes[n] - point[0]))
            slots.append(slot // 100 * 100 + lane * 10 + slot % 10)
        if len(set(slots))==len(ids) and slots!=list(ids):
            remap = dict(zip(ids,slots))
            self.hidden = {remap.get(s,s) for s in self.hidden}
            inst.GetIdsAttr().Set(Vt.Int64Array(slots))
            if self.hidden:
                inst.GetInvisibleIdsAttr().Set(Vt.Int64Array(sorted(self.hidden)))
        else:
            slots = ids
        for slot, point, proto in zip(slots,positions,inst.GetProtoIndicesAttr().Get()):
            x, y, z = self.matrix.Transform(Gf.Vec3d(point))
            self.boxes[slot] = Box(self.block, slot, '', x, y, z, self.yaw,
                                   SHORT if proto < 6 else LONG, HEIGHT, proto, False)
        self._index_ends()

    def _index_ends(self):
        # A 45 ft load at the outermost even bay can extend beyond the
        # standard 20 ft boundary. Only index the exceptional footprints.
        first,last = min(self.bays.values()),max(self.bays.values())
        self.overhangs = [box for code,box in self.boxes.items()
                          if (y:=self.bays.get(code//100)) is not None
                          and min(y-first,last-y)<(box.length-SHORT)*.5-.001]

    def at(self, bay, lane):
        return self.matrix.Transform(Gf.Vec3d(self.lanes[lane], self.bays[bay], 0))

    def perimeter(self):
        # The bay centres include both 20 ft and overlapping 40 ft addresses.
        x0, x1 = min(self.lanes.values())-2., max(self.lanes.values())+2.
        y0, y1 = min(self.bays.values())-4., max(self.bays.values())+4.
        return [self.matrix.Transform(Gf.Vec3d(x, y, .38))
                for x, y in ((x0,y0),(x0,y1),(x1,y1),(x1,y0))]

    def inventory(self, rows):
        slots = {}
        for row in rows:
            try:
                bay, lane, level = (int(row[k]) for k in ('bay', 'row', 'level'))
            except (KeyError, ValueError, TypeError):
                continue
            if bay in self.bays and lane in self.lanes and 1 <= level <= 9:
                slots[bay, lane, level] = row
        boxes, extra = {}, defaultdict(float)
        for (bay, lane, level), row in sorted(slots.items()):
            slot = bay*100 + lane*10 + level
            identity = str(row.get('id') or '')
            length, height = _size(row, bay)
            proto = (0 if length == SHORT else 6) + crc32((identity or str(slot)).encode()) % 6
            x, y, z = self.at(bay, lane)
            bottom = z + (level-1)*HEIGHT + extra[bay,lane]
            extra[bay,lane] += height-HEIGHT
            # Preserve a just-landed box's door end on inventory confirmation.
            # A replacement ID or size at the same slot starts a new box.
            prior = self.boxes.get(slot)
            same = (prior and prior.length == length and slot not in self.hidden
                    and (prior.id == identity or (not prior.real and not prior.id)))
            number = str(row.get('number') or '').strip().upper()
            boxes[slot] = Box(self.block, slot, identity, x, y, bottom, prior.yaw if same else self.yaw,
                              length, height, proto, True, model_for(row,length),
                              number if re.fullmatch('[A-Z]{4}[0-9]{7}',number) else '',
                              owner_code=str(row.get('ownerCode') or '').strip().upper())
        return boxes

    def _visible_slot(self, slot):
        return slot not in self.hidden and (slot//100 == self.focus_bay or slot%10 <= self.level_limit)

    def _is_frame(self, slot):
        # A row filter includes the centre bay and keeps that row solid
        # throughout the selected neighbourhood.
        bay = slot // 100
        if self.focus_lane:
            return (bay == self.focus_bay or bay in self.cutaway) and slot//10%10 != self.focus_lane
        return bay in self.cutaway

    def in_view(self, slot):
        return self._visible_slot(slot) and not self._is_frame(slot)

    def bay_boxes(self, bay):
        # At most 54 lookups. No USD access from the HTTP thread.
        boxes, hidden = self.boxes, self.hidden.copy()
        for lane in sorted(self.lanes):
            for level in range(1, 10):
                slot = bay*100 + lane*10 + level
                if slot in boxes and slot not in hidden:
                    yield boxes[slot]

    def bay_envelope(self, boxes):
        # Fit in the surveyed local frame. Y follows the container length.
        # An outer row may be empty, and the longest box need not be on top.
        bounds = []
        for box in boxes:
            x,y,z = self.inverse.Transform(Gf.Vec3d(box.x,box.y,box.bottom))
            bounds.append((x-WIDTH/2, x+WIDTH/2, y-box.length/2, y+box.length/2, z, z+box.height))
        if not bounds:
            return []
        x0,x1,y0,y1,z0,z1 = [(min if i%2==0 else max)(values)
                             for i,values in enumerate(zip(*bounds))]
        return _edges([self.matrix.Transform(Gf.Vec3d(x,y,z))
                       for z in (z0+.035,z1+.035) for y in (y0,y1) for x in (x0,x1)])

    def wire_slot(self, slot):
        return self._visible_slot(slot) and self._is_frame(slot)

    def invisible(self):
        # Viewing a slice must never change the stack used by the spreader.
        self.display_revision += 1
        self.cutaway = set()
        if self.focus_bay is not None:
            # Use surveyed centres, regardless of short/long bay numbering.
            # At an end of a block, fill any missing neighbours from the other side.
            center = self.bays[self.focus_bay]
            per_side = 3 if self.focus_slot is not None else 2
            occupied = {s//100 for s in self.boxes if s not in self.hidden and s//100 in self.bays}
            adjacent = sorted(occupied-{self.focus_bay}, key=lambda b:abs(self.bays[b]-center))
            for side in (-1, 1):
                self.cutaway.update([b for b in adjacent if (self.bays[b]-center)*side > 0][:per_side])
            missing = 2*per_side-len(self.cutaway)
            if missing:
                self.cutaway.update([b for b in adjacent if b not in self.cutaway][:missing])
        hidden = self.hidden
        if self.focus_bay is not None or self.level_limit != 9:
            hidden = hidden | {s for s in self.boxes if not self.in_view(s)}
        self.numbers.hide(hidden)
        return Vt.Int64Array(sorted(hidden))

    def display_index(self, box, far=False):
        return self.models.get(box.model, box.proto + (self.distant if far else 0))

    def publish(self):
        self._index_ends()
        prepare_models(self)
        self.numbers.publish(self)
        points, scales, indices, reversed_slots = [], [], [], []
        for box in self.boxes.values():
            if box.yaw != self.yaw:
                reversed_slots.append(len(points))
            points.append(Gf.Vec3f(self.inverse.Transform(Gf.Vec3d(box.x, box.y, box.bottom))))
            scales.append(Gf.Vec3f(*_scale(box)))
            indices.append(self.display_index(box, self.lod_offset))
        # The original mock stacks are shorter and their extent omits end bays.
        # Keep culling correct even when the block has just become empty.
        extent = [Gf.Vec3f(min(self.lanes.values())-1.25, min(self.bays.values())-7, 0),
                  Gf.Vec3f(max(self.lanes.values())+1.25, max(self.bays.values())+7, 27)]
        inst = self.inst
        attrs = [(inst.GetExtentAttr(), Vt.Vec3fArray(extent)),
                 (inst.GetPositionsAttr(), Vt.Vec3fArray(points)),
                 (inst.GetProtoIndicesAttr(), Vt.IntArray(indices)),
                 (inst.GetScalesAttr(), Vt.Vec3fArray(scales)),
                 (inst.GetIdsAttr(), Vt.Int64Array(list(self.boxes))),
                 (inst.GetInvisibleIdsAttr(), self.invisible())]
        # A single reversed box must not rotate its shared prototype. Clear
        # the previous per-instance rotations when the last one leaves.
        orientations = inst.GetOrientationsAttr()
        if reversed_slots:
            rotations = Vt.QuathArray([Gf.Quath(1.)]*len(points))
            for index in reversed_slots:
                rotations[index] = Gf.Quath(0.,0.,0.,1.)
            attrs.append((orientations, rotations))
        clear_rotations = not reversed_slots and orientations.HasAuthoredValue()
        with Sdf.ChangeBlock():
            if clear_rotations:
                orientations.Clear()
            for attr, value in attrs:
                attr.Set(value)


class YardStacks:
    """Reversible point-instancer overrides and movable loads. Angles in degrees."""
    def __init__(self, stage, *, high_rate=False):
        self.stage = stage
        self.layer = Sdf.Layer.CreateAnonymous('waisi-live-stocks.usda')
        if stage.GetPrimAtPath('/World/ContainerMarkings'):
            mask_demo_numbers(self.layer)
        stage.GetSessionLayer().subLayerPaths.insert(0, self.layer.identifier)
        self.yards = {}
        self.level_limit = 9
        self.focus_yard = None
        self.bay_marks = None
        self.context_shape = None
        self.outlined = None
        self.yard_marks = (frozenset(), '', ())
        self.signs = None
        self.pulse = YardPulse()
        self.held = {}
        self.transferred = set()
        self.poses = {}
        self.cells = defaultdict(set)
        self.serial = 0
        self._quay_free = {}
        self._quay_active = {}
        root = stage.GetPrimAtPath(YARD_POPULATION)
        cache = UsdGeom.XformCache()
        for prim in root.GetChildren() if root else ():
            record = stage.GetPrimAtPath(MAP_ROOT + '/' + prim.GetName())
            if not record or not prim.IsA(UsdGeom.PointInstancer):
                continue
            if not record.GetAttribute('iecs:stackRowCenters').Get():
                continue
            with Usd.EditContext(stage, self.layer):
                yard = _Yard(UsdGeom.PointInstancer(prim), record, cache)
            self.yards[yard.block] = yard
            for box in yard.boxes.values():
                if box.slot not in yard.hidden:
                    self._cell(box).add(box)

        if high_rate and self.yards:
            # Compose once, outside the lock edge. One pool per CAD colour
            # and length; the 45 ft model uses the same scaled 40 ft mesh.
            with Usd.EditContext(stage, self.layer):
                for proto, model in enumerate(next(iter(self.yards.values())).names):
                    if not stage.GetPrimAtPath(MODELS+model):
                        continue
                    # A twin 20 ft lift can use two boxes with the same paint.
                    count = 2 if proto < 6 else 1
                    if proto in (0, 6):  # also used for unconfirmed loads
                        count *= 2
                    self._quay_free[proto] = [self._new_quay_load(model) for _ in range(count)]

    def _new_quay_load(self, model):
        self.serial += 1
        path = f'{LOADS}/Quay_{self.serial}'
        root = UsdGeom.Xform.Define(self.stage, path)
        visibility = root.CreateVisibilityAttr(UsdGeom.Tokens.invisible)
        owner = root.GetPrim().CreateAttribute('smartPort:monitorKey', Sdf.ValueTypeNames.String)
        pose = root.AddTranslateOp(), root.AddRotateZOp()
        scale = root.AddScaleOp()
        # A parked transform may be evaluated by Fabric before the first lift.
        with Sdf.ChangeBlock():
            pose[0].Set(Gf.Vec3d(0.))
            pose[1].Set(0.)
            scale.Set(Gf.Vec3f(1.))
        _load_mesh(self.stage, path, model)
        return _QuayLoad(pose, scale, owner, visibility)

    def _cell(self, box):
        return self.cells[math.floor(box.x/16), math.floor(box.y/16)]

    def _near(self, x, y, radius):
        for i in range(math.floor((x-radius)/16), math.floor((x+radius)/16)+1):
            for j in range(math.floor((y-radius)/16), math.floor((y+radius)/16)+1):
                yield from self.cells.get((i, j), ())

    def sync(self, block, rows):
        yard = self.yards.get(block)
        if not yard:
            return None
        boxes = yard.inventory(rows)
        if rows and not boxes:
            return None
        # An older inventory may still contain a suspended box. Prefer the
        # session-local ID. Fall back to the exact source slot for demo stock.
        handled = self.held.keys() | self.transferred
        ids = {b.id for b in handled if b.id}
        slots = {b.slot: b.id for b in handled if b.block == block}
        hidden = {k for k,b in boxes.items() if b.id in ids or
                  (k in slots and not (b.id and slots[k]))}
        # IECS may remove the top box one snapshot before PLC reports lock.
        # Keep only that transition, never a second copy in the visible stock.
        yard.removed = {
            b for k, b in yard.boxes.items()
            if b.real and k not in boxes and k not in yard.hidden
            and self.roof(b.x, b.y, b.yaw, b.length)[0] <= b.top + .01
        }
        for box in yard.boxes.values():
            self._cell(box).discard(box)
        yard.boxes, yard.hidden = boxes, hidden
        yard.synced = True
        for slot, box in boxes.items():
            if slot not in hidden:
                self._cell(box).add(box)
        with Usd.EditContext(self.stage, self.layer):
            yard.publish()
        return len(boxes)

    def roof(self, x, y, yaw, length=12.2):
        """Find the tallest intersecting footprint, including neighbouring bays."""
        angle = math.radians(yaw)
        c, s = math.cos(angle), math.sin(angle)
        half, side = length*.5, WIDTH*.5
        top, hit = 0., None
        for box in self._near(x, y, half+8):
            if box.top <= top:
                continue
            dx, dy = box.x-x, box.y-y
            if abs(dx) > half+8 or abs(dy) > half+8:
                continue
            u, v = c*dx+s*dy, c*dy-s*dx
            a = math.radians(box.yaw-yaw)
            co, si = math.cos(a), math.sin(a)
            ac, asi = abs(co), abs(si)
            h = box.length*.5
            if (abs(v) < side*(1+ac)+h*asi and abs(u) < half+h*ac+side*asi
                    and abs(v*co-u*si) < side*(1+ac)+half*asi
                    and abs(u*co+v*si) < h+half*ac+side*asi):
                top, hit = box.top, box
        return top, hit

    def show_levels(self, limit):
        if limit == self.level_limit:
            return
        with Usd.EditContext(self.stage, self.layer), Sdf.ChangeBlock():
            for yard in self.yards.values():
                yard.level_limit = limit
                yard.inst.GetInvisibleIdsAttr().Set(yard.invisible())
        self.level_limit = limit

    def stock_number(self, location):
        yard = self.yards.get(location[:2])
        if not yard or not location[2:].isdigit():
            return ''
        slot = int(location[2:])
        box = yard.boxes.get(slot)
        return box.number if box and slot not in yard.hidden else ''

    def bay_section(self, location):
        yard = self.yards.get(location[:2])
        bay = int(location[2:4])
        if not yard or bay not in yard.bays or (len(location)>4 and int(location[4]) not in yard.lanes):
            return None
        lanes = {}
        measured = yard.synced
        for box in yard.bay_boxes(bay):
            lanes.setdefault(str(box.slot//10 % 10), []).append(box.slot % 10)
            measured = measured and box.real
        return dict(block=yard.block, bay=location[2:4], lanes=lanes, measured=measured)

    def show_bay(self, yard=None, bay=None, slot=None, *, overhead=False, lane=0):
        previous = self.focus_yard
        change = previous is not yard or (yard and (yard.focus_bay!=bay or yard.focus_lane!=lane
                  or (yard.focus_slot is None)!=(slot is None)))
        if yard:
            yard.focus_bay, yard.focus_slot, yard.overhead = bay, slot, overhead
            yard.focus_lane = lane
        if change:
            with Usd.EditContext(self.stage, self.layer), Sdf.ChangeBlock():
                if previous and previous is not yard:
                    previous.focus_bay = previous.focus_slot = None
                    previous.focus_lane = 0
                    previous.overhead = False
                    previous.inst.GetInvisibleIdsAttr().Set(previous.invisible())
                if yard:
                    yard.inst.GetInvisibleIdsAttr().Set(yard.invisible())
            self.focus_yard = yard
        # Rebuild only when visibility or stock changed, including lifts and
        # landings without a new click. Never insert outlines into stock.
        marks = (yard, yard.display_revision, slot is None, overhead) if yard else None
        if marks == self.bay_marks:
            return
        with Usd.EditContext(self.stage, self.layer):
            if not marks:
                self.stage.RemovePrim(BAY_OUTLINES)
                self.context_shape = None
            else:
                bays = yard.cutaway | {bay} if lane else yard.cutaway
                boxes = [box for b in sorted(bays) for box in yard.bay_boxes(b)
                         if yard.wire_slot(box.slot)]
                if overhead:
                    # bay_boxes visits tiers bottom-up. Only the highest visible
                    # footprint of each stack can be picked from directly above.
                    boxes = list({box.slot//10:box for box in boxes}.values())
                shape = (overhead,bool(lane),_frame_shape(boxes))
                if shape!=self.context_shape:
                    _context_mesh(self.stage,boxes,overhead,white=bool(lane))
                    self.context_shape = shape
                bounds = BAY_OUTLINES+'/Bounds'
                envelope = yard.bay_envelope(yard.bay_boxes(bay)) if slot is None else []
                if envelope:
                    _outline(self.stage, bounds, envelope, (1.1,3.2,3.8), .22)
                elif self.stage.GetPrimAtPath(bounds):
                    self.stage.RemovePrim(bounds)
        self.bay_marks = marks

    def outline_yards(self, blocks=frozenset(), selected='', signs=()):
        """One batch per colour, in the same reversible layer as the stock."""
        marks = blocks, selected, signs
        if self.yard_marks == marks:
            return
        with Usd.EditContext(self.stage, self.layer):
            self.pulse = YardPulse()
            if self.signs:
                self.signs.restore_numbers()
            self.signs = None
            self.stage.RemovePrim(YARD_OUTLINES)
            if signs:
                self.signs = YardSigns(self.stage, YARD_OUTLINES+'/Signs', self.yards, signs, self.pulse)
            masks = dict(signs)
            for name, keys in (('Areas', blocks-{selected}), ('Focus', [selected])):
                batches = defaultdict(list)
                for key in sorted(keys):
                    if key in self.yards:
                        ring = self.yards[key].perimeter()
                        colors = yard_colors(masks.get(key,0)) or (GREEN,)
                        for index, point in enumerate(ring):
                            step = (point-ring[index-1])/len(colors)
                            for i,rgb in enumerate(colors):
                                batches[rgb].extend((ring[index-1]+step*i,ring[index-1]+step*(i+1)))
                for i,(rgb,points) in enumerate(batches.items()):
                    color = linear(rgb)
                    path = YARD_OUTLINES+'/'+name+('_'+rgb if i else '')
                    shader = _outline(self.stage, path, points, color, .82 if name=='Focus' else .65)
                    self.pulse.add(shader,color)
        self.yard_marks = marks

    def animate_yard_marks(self, camera, now, *, steady=False):
        if not self.pulse.channels or now < self.pulse.next_tick:
            return
        with Usd.EditContext(self.stage, self.layer):
            self.pulse.update(now,steady=steady)
            if self.signs:
                self.signs.orient(camera)

    def highlight(self, location):
        """Trace only the visible box at this slot, including high-cube and 45 ft boxes."""
        yard = self.yards.get(location[:2]) if location else None
        box = None
        if yard:
            slot = int(location[2:])
            if yard.in_view(slot):
                box = yard.boxes.get(slot)
        if box is self.outlined:
            return
        if box and self.outlined and box_corners(box)==box_corners(self.outlined):
            self.outlined = box
            return
        with Usd.EditContext(self.stage, self.layer):
            if not box:
                self.stage.RemovePrim(OUTLINE)
            else:
                points = _box_edges(box)
                curves = UsdGeom.BasisCurves.Get(self.stage,OUTLINE)
                if curves:
                    curves.GetPointsAttr().Set(points)
                else:
                    _outline(self.stage, OUTLINE, points, (3.,.68,.025), .105)
        self.outlined = box

    def hit_slot(self, path, point):
        if path == OUTLINE and self.outlined:
            box = self.outlined
            return dict(block=box.block,bay=box.slot//100,row=box.slot//10%10,level=box.slot%10,
                        measured=box.real)
        wire = path == BAY_FRAMES
        if point is None or not (wire or path.startswith((YARD_POPULATION+'/', MODELS, NUMBERS))):
            return None
        x,y,z = map(float,point)
        matches = []
        for box in self._near(x,y,8):
            yard = self.yards[box.block]
            if not box.bottom-.06 <= z <= box.top+.06 or not (yard.wire_slot(box.slot) if wire else yard.in_view(box.slot)):
                continue
            angle = math.radians(box.yaw or 0)
            c,s = math.cos(angle),math.sin(angle)
            dx,dy = x-box.x,y-box.y
            if abs(dx*c+dy*s) <= box.length/2+.06 and abs(dy*c-dx*s) <= WIDTH/2+.06:
                matches.append(box)
        if not matches:
            return None
        box = min(matches,key=lambda b:abs(z-b.top))
        return dict(block=box.block,bay=box.slot//100,row=box.slot//10%10,level=box.slot%10,
                    measured=box.real)

    def nearest(self, x, y, yaw, length=None):
        angle = math.radians(yaw)
        c, s = math.cos(angle), math.sin(angle)
        choices = []
        for box in self._near(x, y, 4):
            dx, dy = box.x-x, box.y-y
            if abs(c*dx+s*dy) <= 3.2 and abs(c*dy-s*dx) <= 1.35:
                choices.append(box)
        if not choices:
            return None
        box = min(choices, key=lambda b: ((b.x-x)**2 + (b.y-y)**2, -b.top))
        if length and (box.length < 9) != (length < 9):
            return None
        return box

    def take(self, box):
        if not box or box in self.held:
            return False
        yard = self.yards.get(box.block)
        if not yard or yard.boxes.get(box.slot) is not box or box.slot in yard.hidden:
            return False
        if self.roof(box.x, box.y, box.yaw, box.length)[0] > box.top + .01:
            return False
        yard.hidden.add(box.slot)
        self._cell(box).discard(box)
        with Usd.EditContext(self.stage, self.layer):
            yard.inst.GetInvisibleIdsAttr().Set(yard.invisible())
        self.held[box] = None
        return True

    def take_recent(self, box):
        """Claim a recent contact after an early stock removal, once only.

        The drive checks time and position. Require the exact former top box,
        an empty source and no new location for its session-local identity.
        """
        yard = self.yards.get(box.block) if box else None
        if not yard or box not in yard.removed or box.slot in yard.boxes:
            return False
        if box.id and (any(b.id == box.id for b in self.held) or
                       any(b.id == box.id for y in self.yards.values() for b in y.boxes.values())):
            return False
        if self.roof(box.x, box.y, box.yaw, box.length)[0] > box.bottom + .01:
            return False
        yard.removed.remove(box)
        self.held[box] = None
        return True

    def fallback(self, length=LONG, color=None, *, yaw=None):
        """A lock received without a matching inventory, e.g. on the truck lane."""
        short = length < 9
        proto = 0 if short else 6
        if color and self.yards:
            names = next(iter(self.yards.values())).names
            name = ('C20_' if short else 'C40_') + color
            if name in names:
                proto = names.index(name)
        box = Box('', 0, '', 0., 0., 0., yaw, SHORT if short else (13.716 if length >= 13 else LONG),
                  HEIGHT, proto, False)
        self.held[box] = None
        return box

    def carry(self, box, x, y, yaw, bottom, owner=None):
        if box not in self.held:
            return
        yard = self.yards.get(box.block)
        if box.yaw is not None:
            # A mirrored RTG does not turn the box when it lifts it
            # from either a stack or a truck.
            yaw = box.yaw
        pose = x, y, yaw, bottom
        previous = self.poses.get(box)
        if previous == pose:
            return
        with Usd.EditContext(self.stage, self.layer):
            ops = self.held[box]
            acquired = None
            if (not ops and not yard and owner and owner.startswith('qc/')
                    and box.proto in self._quay_free):
                spare = self._quay_free[box.proto]
                acquired = spare.pop() if spare else self._new_quay_load(
                    next(iter(self.yards.values())).names[box.proto])
                self._quay_active[box] = acquired
                self.held[box] = ops = acquired.pose
            elif not ops:
                self.serial += 1
                path = f'{LOADS}/Load_{self.serial}'
                root = (UsdGeom.PointInstancer if yard else UsdGeom.Xform).Define(self.stage, path)
                if owner:
                    root.GetPrim().CreateAttribute('smartPort:monitorKey', Sdf.ValueTypeNames.String).Set(owner)
                ops = (root.AddTranslateOp(), root.AddRotateZOp())
                if yard:
                    # Preserve the yard rendering path, including per-yard
                    # prototype overrides, material subsets, UVs and door end.
                    # Only this single instance moves, not the block's array.
                    source = yard.inst.GetPrototypesRel().GetTargets()[yard.display_index(box)]
                    schema = UsdGeom.Xform if box.model in yard.models else UsdGeom.Mesh
                    cargo = schema.Define(self.stage, path+'/CAD').GetPrim()
                    cargo.GetReferences().AddInternalReference(source)
                    print_load(self.stage, path+'/CAD', yard, box)
                    root.GetPrototypesRel().SetTargets([cargo.GetPath()])
                    root.CreateIdsAttr([box.slot])
                    root.CreateProtoIndicesAttr([0])
                    root.CreatePositionsAttr([Gf.Vec3f(0.)])
                    root.CreateScalesAttr([Gf.Vec3f(*_scale(box))])
                elif self.yards:
                    root.AddScaleOp().Set(Gf.Vec3f(*_scale(box)))
                    proto = next(iter(self.yards.values())).names[box.proto]
                    _load_mesh(self.stage, path, proto)
                else:
                    cargo = UsdGeom.Cube.Define(self.stage, path+'/CAD')
                    cargo.CreateSizeAttr(1.)
                    cargo.AddTranslateOp().Set(Gf.Vec3d(0, 0, box.height/2))
                    cargo.AddScaleOp().Set(Gf.Vec3f(WIDTH, box.length, box.height))
                self.held[box] = ops
            with Sdf.ChangeBlock():
                if not previous or (x, y, bottom) != (previous[0], previous[1], previous[3]):
                    ops[0].Set(Gf.Vec3d(x, y, bottom))
                if not previous or yaw != previous[2]:
                    ops[1].Set(yaw-90.)
                if acquired:
                    acquired.scale.Set(Gf.Vec3f(*_scale(box)))
                    acquired.owner.Set(owner)
                    acquired.visibility.Set(UsdGeom.Tokens.inherited)
            self.poses[box] = pose

    def discard(self, box):
        self.poses.pop(box, None)
        ops = self.held.pop(box, None)
        if ops:
            with Usd.EditContext(self.stage, self.layer):
                load = self._quay_active.pop(box, None)
                # Keep a bounded reserve after a burst of concurrent lifts.
                if load and len(self._quay_free[box.proto]) < 4:
                    with Sdf.ChangeBlock():
                        load.visibility.Set(UsdGeom.Tokens.invisible)
                        load.owner.Clear()
                    self._quay_free[box.proto].append(load)
                else:
                    self.stage.RemovePrim(ops[0].GetAttr().GetPrim().GetPath())

    def restore(self, box):
        if box not in self.held:
            return
        self.discard(box)
        for yard in self.yards.values():
            for slot in tuple(yard.hidden):
                source = yard.boxes[slot]
                if (source.id == box.id and box.id) or (
                        not (source.id and box.id) and box.block == yard.block and slot == box.slot):
                    yard.hidden.remove(slot)
                    self._cell(source).add(source)
                    with Usd.EditContext(self.stage, self.layer):
                        yard.inst.GetInvisibleIdsAttr().Set(yard.invisible())

    def place(self, box, x, y, yaw, bottom):
        """Snap a landed load to its measured bay and row until the next refresh."""
        if box not in self.held:
            return False
        self.discard(box)
        for yard in self.yards.values():
            u, v, _ = yard.inverse.Transform(Gf.Vec3d(x, y, bottom))
            lane = min(yard.lanes, key=lambda n: abs(yard.lanes[n]-u))
            if abs(yard.lanes[lane]-u) > 1.35:
                continue
            odd = box.length < 9
            bay = min((b for b in yard.bays if b % 2 == odd), key=lambda n: abs(yard.bays[n]-v), default=None)
            if not bay or abs(yard.bays[bay]-v) > 3.25:
                continue
            px, py, pz = yard.at(bay, lane)
            roof, support = self.roof(px, py, yard.yaw, box.length)
            if support:
                pz = roof
            level = support.slot % 10 + 1 if support else 1
            if level > 9:
                return False
            slot = bay*100+lane*10+level
            carried = box.yaw if box.yaw is not None else yaw
            reverse = math.cos(math.radians(carried-yard.yaw)) < 0
            new = replace(box, x=px, y=py, bottom=pz, yaw=yard.yaw+(180. if reverse else 0.), block=yard.block,
                          slot=slot, real=False)
            yard.boxes[slot] = new
            yard.hidden.discard(slot)
            self._cell(new).add(new)
            with Usd.EditContext(self.stage, self.layer):
                yard.publish()
            return new
        return False

    def close(self):
        paths = self.stage.GetSessionLayer().subLayerPaths
        if self.layer.identifier in paths:
            paths.remove(self.layer.identifier)
        self.held.clear()
        self._quay_free.clear()
        self._quay_active.clear()
        self.transferred.clear()
        self.poses.clear()
        self.cells.clear()
        self.yards.clear()
