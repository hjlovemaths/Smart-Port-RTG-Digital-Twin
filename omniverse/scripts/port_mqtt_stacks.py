"""Session-only Waisi stock, indexed for spreader contact in world metres."""
from collections import defaultdict
from dataclasses import dataclass, replace
import math
from pathlib import Path
from zlib import crc32

from pxr import Gf, Sdf, Usd, UsdGeom, Vt
from waigaoqiao_runtime import MAP_ROOT, YARD_POPULATION

WIDTH, HEIGHT = 2.438, 2.591
SHORT, LONG = 6.058, 12.192
MODELS = '/World/PortPopulation/Models/'
LOADS = '/World/ProductionLoads'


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
    return (1., box.length/(SHORT if box.proto < 6 else LONG), box.height/HEIGHT)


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
        # Measured trolley stops run from R6 (near truck lane) to R1 (far).
        self.lanes = {6-i: self.inverse.Transform(p)[0] for i, p in enumerate(
            record.GetAttribute('iecs:stackRowCenters').Get())}
        self.bays = {n: self.inverse.Transform(Gf.Vec3d(*p, 0))[1] for n, p in zip(
            record.GetAttribute('iecs:bayNumbers').Get(), record.GetAttribute('iecs:bayCentersENU').Get())}
        self.boxes = {}
        self.removed = set()
        self.hidden = set(inst.GetInvisibleIdsAttr().Get() or ())
        for slot, point, proto in zip(inst.GetIdsAttr().Get(), inst.GetPositionsAttr().Get(),
                                      inst.GetProtoIndicesAttr().Get()):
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
            boxes[slot] = Box(self.block, slot, identity, x, y, bottom, prior.yaw if same else self.yaw,
                              length, height, proto, True)
        return boxes

    def publish(self):
        self._index_ends()
        points, scales, indices, reversed_slots = [], [], [], []
        for box in self.boxes.values():
            if box.yaw != self.yaw:
                reversed_slots.append(len(points))
            points.append(Gf.Vec3f(self.inverse.Transform(Gf.Vec3d(box.x, box.y, box.bottom))))
            scales.append(Gf.Vec3f(*_scale(box)))
            indices.append(box.proto + self.lod_offset)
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
                 (inst.GetInvisibleIdsAttr(), Vt.Int64Array(sorted(self.hidden)))]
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
            yard.inst.GetInvisibleIdsAttr().Set(Vt.Int64Array(sorted(yard.hidden)))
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
                    source = yard.inst.GetPrototypesRel().GetTargets()[box.proto]
                    cargo = UsdGeom.Mesh.Define(self.stage, path+'/CAD').GetPrim()
                    cargo.GetReferences().AddInternalReference(source)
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
                        yard.inst.GetInvisibleIdsAttr().Set(Vt.Int64Array(sorted(yard.hidden)))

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
