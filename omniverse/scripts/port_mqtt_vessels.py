"""Reversible Waisi vessel overlay. All coordinates in metres, Z up.

The model has its bow at Y=-4 and stern at Y=244. The device root, like the
rest of the live fleet, is centred and points along +X. Container dimensions
stay independent of the hull scale.
"""
from collections import defaultdict
from bisect import bisect_right
import math
import time

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt
from waigaoqiao_pavement_font import GLYPHS, lettering, stroke_quads
from port_mqtt_ship_grid import (BRIDGE_Y, PITCH, StationFit, anchors,
                                 stations, structural_grid, paired_bays)
from port_mqtt_hatches import HatchLog, cover_layout
from port_mqtt_water import WaterCut, mount_liner, open_hull


MODELS = '/World/PortPopulation/Models'
ASSETS = '/WaisiLiveVesselAssets'
PAINTS = ('weathered_blue', 'oxide_red', 'warm_gray', 'faded_teal', 'sand_yellow', 'dark_navy')
BOX_PROTOTYPES = tuple(f'C{feet}_{paint}' for feet in (20,40) for paint in PAINTS)
BOX_INDEX = {name:i for i,name in enumerate(BOX_PROTOTYPES)}
WATER = -5.4
# Measured parallel to /World/WaigaoqiaoProjectRails. The shorter barge
# berths are on the landward face of the pier, in the sheltered water.
ANGLE = -28.3983
C, S = math.cos(math.radians(ANGLE)), math.sin(math.radians(ANGLE))
FRONT, REAR = 772.34, 685.
HALF_LENGTH = {20: 3.029, 40: 6.096, 45: 6.858}
BOX_HEIGHT = 2.591
DEMO_SHIPS = ('/World/PortPopulation/Berths', '/World/STSOperationCargo')
# Upper envelopes of the Waisi Bridge and MarineDetails meshes in template
# metres: part, transverse centre, offset from bridge, half spans and top.
# Split out the roof fittings so a wing pass does not inherit the mast height.
HOUSE = (
    ('驾驶楼',0.,0.,16.6,6.9,23.13),
    ('屋顶设备',0.,-3.1,5.3,1.8,24.),
    ('桅杆',0.,1.,2.,.2,28.9),
    ('烟囱',-8.,3.7,1.7,1.6,27.3),
    *(('雷达罩',sign*10.8,-2.8,.77,.77,25.26) for sign in (-1,1)),
    *(('天线',sign*13.46,dy,.15,.15,26.5) for sign in (-1,1) for dy in (-4.,3.9)),
)


def vessel_session():
    """Exclude demo ships and fixed yard plates before Fabric imports them.

    A late deactivation alone can leave those instance proxies pickable
    even when USD no longer sees them.
    """
    from port_mqtt_stacks import mask_demo_numbers
    session = Sdf.Layer.CreateAnonymous('waisi-monitor.usda')
    mask_demo_numbers(session)
    for path in DEMO_SHIPS:
        Sdf.CreatePrimInLayer(session, path).active = False
    return session


def _num(value, default=0.):
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError):
        return default


def _berths(rows):
    """Project surveyed centres onto the quay. Put coincident barges abreast."""
    ships = []
    for row in rows:
        if row.get('kind') != 'ship':
            continue
        info = row['info'] = dict(row.get('info') or {})
        length = _num(info.get('shipLength'))
        width = _num(info.get('shipWidth'))
        estimated = not (12 <= length <= 450 and 3 <= width <= 75)
        if not 12 <= length <= 450:
            length = max(12., min(450., _num(row.get('length'), 120.)))
        if not 3 <= width <= 75:
            width = max(5., min(65., length / 6.2))
        along = row['x'] * C + row['y'] * S
        across = row['y'] * C - row['x'] * S
        rear = across < 720 or _num(info.get('vbtAstpst')) >= 1470
        heading = str(info.get('vbtAbthdirect', '')).strip().upper()
        left = heading == 'L'
        if heading not in ('L', 'R'):
            left = math.cos(math.radians(_num(row.get('yaw')) - ANGLE)) < 0
        row.update(length=length, yaw=(ANGLE + (180 if left else 0)) % 360)
        info.update(shipLengthUsed=length, shipWidthUsed=width, headingDeg=round(row['yaw'], 3),
                    deckZ=round(WATER + 9.525 * max(.48, min(1.3, width / 40.6)), 3))
        ships.append((rear, -length, along, row['name'], width, estimated, row))

    placed = []
    for rear, neg_length, along, _, width, estimated, row in sorted(ships):
        half = -neg_length / 2
        near, rank = 2., 1
        # Give larger ships priority on the quay. Estimate a second/third
        # line only for overlapping intervals on the same side of the pier.
        for other_rear, x, radius, far, level in placed:
            if rear == other_rear and abs(along - x) < half + radius and near < far + 2.:
                near, rank = far + 2., level + 1
        placed.append((rear, along, half, near + width, rank))
        across = REAR - near - width / 2 if rear else FRONT + near + width / 2
        row.update(x=along * C - across * S, y=along * S + across * C)
        placement = '背侧泊位' if rear else '前沿泊位'
        placement += ' · 靠岸校正' if rank == 1 else f' · 同泊位第{rank}档估算'
        row['mooringRank'] = rank
        row['info']['placement'] = placement + (' · 尺寸估算' if estimated else '')


def _bays(structure, length, occupied):
    """Place the available odd bays in order, reserving the CAD bridge.

    There is no hatch offset in the interface. Use the CAD's two clear
    deck intervals. Prefer a break between paired bays, never through a
    40 ft box. Sparse bay numbers do not imply unused 20 ft cells.
    """
    odd = sorted(bay for bay in structure if bay % 2 == 1)
    sy = length / 248
    fore, aft = (12 * sy, 153 * sy), (173 * sy, 231 * sy)
    capacity = [int((b - a) / PITCH) for a, b in (fore, aft)]
    if not odd:
        odd = [1 + 2 * i for i in range(sum(capacity))]
    if not odd:
        return {}
    count = len(odd)
    candidates = range(max(0, count - capacity[1]), min(count, capacity[0]) + 1)

    def penalty(index):
        crossing = 0 < index < count and odd[index - 1] + 1 in occupied
        return (crossing, index % 2, abs(index - count * .71))

    split = min(candidates, key=penalty, default=capacity[0])
    centers = {}
    for (lo, hi), group, limit in zip((fore, aft), (odd[:split], odd[split:]), capacity):
        group = group[:limit]
        start = (lo + hi - (len(group) - 1) * PITCH) / 2
        for i, bay in enumerate(group):
            centers[bay] = start + PITCH * i
            if i and bay == group[i-1] + 2:
                centers[bay - 1] = centers[bay] - PITCH / 2
    return centers


def _hold_levels(row):
    levels = int(_num(row['info'].get('vslHatchmaxtiers')))
    if not 1<=levels<=12:
        levels = max((int(_num(r.get('vesselHNum'))) for b in row.get('structure') or ()
                      for r in b.get('vesselRowDTOs') or ()),default=0)
    return levels if 1<=levels<=12 else 5


def _row_grid(row,structure):
    rows = int(_num(row['info'].get('vslDeckmaxrows')))
    centered = {bay: 0 in group for bay,group in structure.items() if group}
    for slot in (*(row.get('slots') or ()),*(row.get('plannedSlots') or ())):
        if _num(slot.get('row'),-1) == 0:
            bay = int(_num(slot.get('bay')))
            for cell in ((bay,) if bay%2 else (bay-1,bay+1)):
                centered.setdefault(cell,True)
    spacing = max(2.44,min(2.53,row['info']['shipWidthUsed']/max(1,rows)))
    return rows,centered,spacing


def _layout(row, centers=None, *, below=None):
    """Separate hold inventory from deck stock and from loading forecasts."""
    info = row['info']
    slots = row.get('slots') or ()
    plans = row.get('plannedSlots') or ()
    structure = {}
    for record in row.get('structure') or ():
        bay = int(_num(record.get('bayNo')))
        if 0 < bay < 200:
            structure[bay] = {int(_num(r.get('rowNo'), -1)): r
                              for r in record.get('vesselRowDTOs') or ()}
    if centers is None:
        paired = {int(_num(s.get('bay'))) for s in (*slots,*plans)}
        grid = structural_grid(row, paired)
        centers = grid[0] if grid else _bays(structure, row['length'], paired)
    rows,centered,spacing = _row_grid(row,structure)
    tiers = int(_num(info.get('vslDeckmaxtiers')))
    # A narrow bow can have row 00 while the wider bays of the same
    # vessel straddle the centreline. Keep both halves of a long box on
    # one transverse grid. Use the ship-wide count only without bay data.
    width = info['shipWidthUsed']
    z0 = info['deckZ'] - WATER
    levels = _hold_levels(row) if below is not None else 0
    containers, outlines, hold = [], [], 0
    used = set()
    for source, dest in ((slots, containers), (plans, outlines)):
        for slot in source:
            bay = int(_num(slot.get('bay')))
            pos = int(_num(slot.get('row'), -1))
            tier = int(_num(slot.get('tier')))
            size = int(_num(slot.get('size'))) or (20 if bay % 2 else 40)
            if pos < 0 or bay <= 0 or tier < 2 or tier % 2:
                continue
            inside = tier < 80 and dest is containers
            if inside:
                hold += 1
            if (tier<82 and not (inside and tier<=2*levels)) or tier > 110 or bay not in centers or size not in (20, 40, 45):
                continue
            level = tier//2-1 if inside else (tier-82)//2
            cells = (bay,) if bay % 2 else (bay - 1, bay + 1)
            if any((cell, pos, tier) in used for cell in cells):
                continue
            valid = True
            for cell in cells:
                group = structure.get(cell)
                if group and pos not in group:
                    valid = False
                    break
                limits = (group or {}).get(pos, {})
                if inside:
                    if _num(limits.get('vesselHNum'),-1)==0:
                        valid = False
                        break
                    continue
                depth = int(_num(limits.get('tierNum')) - _num(limits.get('vesselHNum')))
                if (depth > 0 and level >= depth) or (tiers > 0 and level >= tiers):
                    valid = False
                    break
            grids = {centered[cell] for cell in cells if cell in centered}
            if not valid or len(grids)>1:
                continue
            has_zero = next(iter(grids),rows%2 == 1)
            if not has_zero and pos == 0:
                continue
            # Looking toward the bow, odd numbers are starboard, even port.
            offset = (pos + 1) // 2 - (0 if has_zero else .5)
            x = (-1 if pos % 2 else 1) * offset * spacing
            if abs(x) + 1.219 > width / 2 + .05:
                continue
            base = z0-.48-levels*BOX_HEIGHT if inside else z0
            target = below if inside else dest
            target.append((x, centers[bay], base + level * BOX_HEIGHT, size, bay * 10000 + pos * 100 + tier))
            used.update((cell, pos, tier) for cell in cells)
    return containers, outlines, hold


def _deck_cells(code):
    bay, row = code//10000, code//100%100
    return ((bay,row),) if bay%2 else ((bay-1,row),(bay+1,row))


def _seat_deck(boxes, floor, hidden):
    """Seat known stock in tier order. Keep IECS IDs and source order unchanged.

    Some hatches start at 84/86 and some rows have missing records. A long
    box shares the two short cells beneath it, including 45 ft overhangs.
    Never create stock to fill a gap or let a hidden lift support a load.
    """
    tops, seated = {}, {}
    for x,y,z,size,code in sorted(boxes,key=lambda b:b[4]%100):
        if code in hidden and size==hidden[code]['size']:
            seated[code] = (x,y,hidden[code]['top']-WATER-BOX_HEIGHT,size,code)
            continue
        cells = _deck_cells(code)
        levels = {tops.get(cell,0) for cell in cells}
        if len(levels)!=1 or None in levels:
            # Unequal seats cannot carry a level container. Leave this stack
            # in the manifest only until the next consistent picture arrives.
            for cell in cells:
                tops[cell] = None
            continue
        level = levels.pop()
        seated[code] = (x,y,floor+level*BOX_HEIGHT,size,code)
        for cell in cells:
            tops[cell] = level+1
    return {b[4]:seated[b[4]] for b in boxes if b[4] in seated}


def _on_known_tier(box, supports):
    """Align a target to its actual preceding tier, never to a plan."""
    x,y,z,size,code = box
    seats = {b[2]+BOX_HEIGHT for b in supports if b[4]%100==code%100-2 and
             abs(b[0]-x)<.2 and abs(b[1]-y)<HALF_LENGTH[b[3]]+HALF_LENGTH[size]}
    if len(seats)==1:
        return x,y,seats.pop(),size,code
    return box


def _paint(location):
    return PAINTS[(location * 2654435761 & 0xffffffff) % len(PAINTS)]


def _boxes(stage, path, boxes, colors):
    """Keep one palette per occupied deck. Publish matching instance arrays together."""
    inst = UsdGeom.PointInstancer.Get(stage,path)
    if not inst:
        inst = UsdGeom.PointInstancer.Define(stage,path)
        parent = UsdGeom.Scope.Define(stage,path+'/Prototypes').GetPath()
        targets = [parent.AppendChild(name) for name in BOX_PROTOTYPES]
        # Compose the shared Waisi meshes in one pass. A new size or colour
        # must never change the relationship while Fabric is drawing a lift.
        layer = stage.GetSessionLayer()
        with Sdf.ChangeBlock():
            for target in targets:
                spec = Sdf.CreatePrimInLayer(layer,target)
                spec.specifier = Sdf.SpecifierDef
                spec.referenceList.prependedItems = [Sdf.Reference('',MODELS+'/'+target.name)]
        inst.CreatePrototypesRel().SetTargets(targets)
    indices,points,scales,ids = [],[],[],[]
    xmin = ymin = zmin = math.inf
    xmax = ymax = zmax = -math.inf
    for x, y, z, size, location in boxes:
        colour = colors.get(location) or _paint(location)
        indices.append(BOX_INDEX[f'C{min(size,40)}_{colour}'])
        points.append((x, y, z))
        ids.append(location)
        scales.append((1., 1.125 if size == 45 else 1., 1.))
        # The unrotated library meshes are centred on their floor. Avoid
        # walking all referenced CAD subtrees to rediscover these bounds.
        half = HALF_LENGTH[size]
        xmin,xmax = min(xmin,x-1.219),max(xmax,x+1.219)
        ymin,ymax = min(ymin,y-half),max(ymax,y+half)
        zmin,zmax = min(zmin,z),max(zmax,z+BOX_HEIGHT)
    extent = [(xmin,ymin,zmin),(xmax,ymax,zmax)]
    arrays = ((inst.GetPositionsAttr(),Vt.Vec3fArray(points)),
              (inst.GetProtoIndicesAttr(),Vt.IntArray(indices)),
              (inst.GetIdsAttr(),Vt.Int64Array(ids)),
              (inst.GetScalesAttr(),Vt.Vec3fArray(scales)),
              (inst.GetExtentAttr(),Vt.Vec3fArray(extent)))
    writes = [(attr,value) for attr,value in arrays if attr.Get()!=value]
    with Sdf.ChangeBlock():
        for attr,value in writes:
            attr.Set(value)


def _outlines(stage, path, slots, color=(1., .5, .015), *, occupied=False, active=False):
    """Only draw a box for a position on the ship's grid."""
    points = []
    levels = (.04, BOX_HEIGHT+.035) if occupied else (.07, 2.54)
    for x, y, z, size, _ in slots:
        half = HALF_LENGTH[size]
        vertices = [(x + dx, y + dy, z + dz)
                    for dz in levels for dy in (-half, half) for dx in (-1.20, 1.20)]
        for i, vertex in enumerate(vertices):
            for bit in (1, 2, 4):
                if not i & bit:
                    points.extend((vertex, vertices[i + bit]))
    curves = UsdGeom.BasisCurves.Get(stage,path)
    if curves:
        vertices,counts = curves.GetPointsAttr(),curves.GetCurveVertexCountsAttr()
        with Sdf.ChangeBlock():
            counts.Set([2]*(len(points)//2))
            vertices.Set(points)
        return
    curves = _segments(stage,path,points,color)
    if not occupied:
        curves.GetWidthsAttr().Set([.095 if active else .043])
        curves.CreateDisplayOpacityPrimvar(UsdGeom.Tokens.constant).Set([.90 if active else .32])


def _segments(stage, path, points, color):
    curves = UsdGeom.BasisCurves.Define(stage, path)
    curves.CreateTypeAttr('linear')
    curves.CreateCurveVertexCountsAttr([2] * (len(points) // 2))
    curves.CreatePointsAttr(points)
    curves.CreateWidthsAttr([.105])
    curves.SetWidthsInterpolation('constant')
    curves.CreateDisplayColorAttr([color])
    return curves


def _lettering(stage, path, text):
    """White, hull-mounted ship names on both sides of the parallel body."""
    text = str(text).upper().strip()[:30]
    if not text:
        return
    height = min(3.8, 65. / len(text))
    points = []
    for i, char in enumerate(text):
        offset = (i - (len(text) - 1) / 2) * .75 * height
        if char == 'Z':
            quads = [[((x - 2) * height / 7.76, (y - 3.5) * height / 7.76) for x, y in quad]
                     for quad in stroke_quads(((0, 7), (4, 7), (0, 0), (4, 0)))]
        elif char in GLYPHS or char == 'O':
            quads = lettering('0' if char == 'O' else char, height)
        else:
            continue
        for quad in quads:
            for side in (-1, 1):
                points.extend((side * 20.25, 102 + side * (offset + u), 4.2 + v) for u, v in quad)
    if points:
        mesh = UsdGeom.Mesh.Define(stage, path)
        mesh.CreateSubdivisionSchemeAttr('none')
        mesh.CreateDoubleSidedAttr(True)
        mesh.CreatePointsAttr(points)
        mesh.CreateFaceVertexCountsAttr([4] * (len(points) // 4))
        mesh.CreateFaceVertexIndicesAttr(list(range(len(points))))
        mesh.CreateDisplayColorPrimvar(UsdGeom.Tokens.uniform).Set([(.96, .97, .99)]*(len(points)//4))


def _remove_template_numbers(stage, path):
    """Remove just the side-number quads baked by build_waisi_vessel_detail."""
    mesh = UsdGeom.Mesh.Get(stage,path+'/Geometry/Enamel')
    if not mesh:
        return
    points = mesh.GetPointsAttr().Get()
    labels = {i for i,(x,y,z) in enumerate(points)
              if 29<y<204 and abs(z-7.49)<.41 and abs(abs(x)-20.277-(z-7.49)*.03037)<.0001}
    if not labels:
        return
    sizes = mesh.GetFaceVertexCountsAttr().Get()
    indices = mesh.GetFaceVertexIndicesAttr().Get()
    colors = mesh.GetDisplayColorAttr().Get()
    if len(colors)!=len(sizes):
        return
    counts,ids,paint = [],[],[]
    offset = 0
    for n,color in zip(sizes,colors):
        face = indices[offset:offset+n]
        offset += n
        if n==4 and all(i in labels for i in face):
            continue
        counts.append(n)
        ids.extend(face)
        paint.append(color)
    with Sdf.ChangeBlock():
        mesh.GetFaceVertexCountsAttr().Set(counts)
        mesh.GetFaceVertexIndicesAttr().Set(ids)
        mesh.GetDisplayColorAttr().Set(paint)


def _hull_beam(stage, body):
    """Interpolate the authored upper rail of the hull, including its taper."""
    shell = UsdGeom.Mesh.Get(stage,body+'/CAD/Hull/ContinuousTopsides')
    profile = sorted((y,x) for x,y,z in shell.GetPointsAttr().Get() if x>0 and z>9.35) if shell else []
    def at(y):
        if len(profile)<2:
            return 20.3
        i = max(1,min(len(profile)-1,bisect_right(profile,(y,math.inf))))
        a,w = profile[i-1]
        b,v = profile[i]
        return w+(v-w)*max(0.,min(1.,(y-a)/(b-a))) if b>a else w
    return at


def _bay_numbers(deck, length, beam):
    """Label the actual longitudinal stations on both sides of the hull."""
    path = deck.path+'/Body/LiveBayNumbers'
    points = []
    labels = []
    if deck.row.get('structure'):
        # Use one long number for an intact pair. Show odd numbers where
        # the pairing is unknown, rather than guessing a long station.
        pairs = {b for b in deck.pairs if not ({b-2,b+2} & deck.pairs)
                 and (not deck.fit or b<deck.fit.between[1])}
        odd = {b for b in deck.centers if b%2 and b-1 not in pairs and b+1 not in pairs}
        for bay in sorted(pairs | odd):
            y = deck.centers[bay]*248/length
            labels.append(bay)
            for face in lettering(f'{bay:02}',.79):
                for side in (-1,1):
                    for dy,dz in face:
                        station = y+side*dy
                        x = beam(station)*(20.277+dz*.03037)/20.3
                        points.append((side*x,station,7.49+dz))
    if not points and not deck.stage.GetPrimAtPath(path):
        return
    mesh = UsdGeom.Mesh.Define(deck.stage,path)
    mesh.CreateSubdivisionSchemeAttr('none')
    mesh.CreateDoubleSidedAttr(True)
    mesh.CreateDisplayColorPrimvar(UsdGeom.Tokens.constant).Set([(.94,.96,.97)])
    mesh.GetPrim().CreateAttribute('smartPort:bays', Sdf.ValueTypeNames.IntArray).Set(labels)
    with Sdf.ChangeBlock():
        mesh.GetPointsAttr().Set(points)
        mesh.GetFaceVertexCountsAttr().Set([4]*(len(points)//4))
        mesh.GetFaceVertexIndicesAttr().Set(list(range(len(points))))


class _Deck:
    """The same unscaled local coordinates and slot IDs as the ship instancer."""
    def __init__(self, stage, path, call):
        self.stage, self.path, self.call = stage, path + '/Vessel', call
        self.cargo = None
        self.hidden = {}
        self.placed = {}
        self.outlined = {}
        self.colors = {}
        self.cells = defaultdict(list)
        self.grid = None
        self.hull = None
        self.fit = None
        self.focus_slots = frozenset()
        self.plan_mode = 'all'
        self.plan_version = None
        self.openings = {}
        self.hatches = HatchLog()
        self.below = {}
        self.observed_hold = {}
        self.taken_hold = {}
        self.covers = []
        self.obstacles = ()
        self.drawn = {}
        self.invisible = {}
        self.panels_dirty = True
        self.support = {}
        self.footprints = {}

    def mount_hatches(self, body, panels, width, length):
        """Keep the hull instanced, but give each ship its own hatch visibility."""
        self.panels_dirty = False
        self.footprints.clear()
        beam = _hull_beam(self.stage,body)
        _bay_numbers(self,length,beam)
        self.covers.clear()
        sx,sy,sz = width/40.6,length/248,(self.row['info']['deckZ']-WATER)/9.525
        self.obstacles = [(x*sx,self.bridge_y+dy*sy,hw*sx,hl*sy,WATER+top*sz,label)
                          for label,x,dy,hw,hl,top in HOUSE]
        if not panels:
            return
        if self.centers:
            panels = list(cover_layout(self,width,length,beam))
        self.hatches.mount((width,length,self.bridge_y,len(panels),self.row_count,tuple(sorted(self.centered.items()))))
        path = self.path + '/Body/Hatches'
        inst = UsdGeom.PointInstancer.Define(self.stage, path)
        targets, points, scales, indices = {}, [], [], []
        for point, scale, finish in panels:
            if finish not in targets:
                cube = UsdGeom.Cube.Define(self.stage, path + '/' + finish)
                cube.CreateSizeAttr(1.)
                mat = UsdShade.Material.Get(self.stage, body + '/CAD/Looks/' + finish)
                if mat:
                    UsdShade.MaterialBindingAPI.Apply(cube.GetPrim()).Bind(mat)
                targets[finish] = len(targets), cube.GetPath()
            indices.append(targets[finish][0])
            points.append(Gf.Vec3f(point))
            scales.append(Gf.Vec3f(scale))
            self.covers.append((point[0]*width/40.6, point[1]*length/248,
                                scale[0]*width/81.2, scale[1]*length/496))
        inst.CreatePrototypesRel().SetTargets([p for _,p in targets.values()])
        inst.CreateProtoIndicesAttr(indices)
        inst.CreateIdsAttr(list(range(len(points))))
        inst.CreatePositionsAttr(points)
        inst.CreateScalesAttr(scales)
        inst.CreateExtentAttr(inst.ComputeExtentAtTime(Usd.TimeCode.Default(), Usd.TimeCode.Default()))

    def cover_ids(self, x, y, size):
        return (i for i,(cx,cy,hw,hl) in enumerate(self.covers)
                if abs(cx-x) < hw+1.219 and abs(cy-y) < hl+HALF_LENGTH[size])

    def candidates(self,size):
        if size==20:
            return (b for b in self.centers if b%2)
        return iter(self.pairs)

    def row_center(self,bay,x):
        centered = self.centered.get(bay if bay%2 else bay-1,self.row_count%2==1)
        offset = 0. if centered else .5
        return (round(x/self.spacing-offset)+offset)*self.spacing

    def station(self, x, y, size, hint):
        """Only guide the along-quay axis. Never infer an inventory change."""
        if not self.fit or self.row['info'].get('berthHeld') or hint.get('count',1)!=1:
            return
        u,v = self.local(x,y)
        slot = str(hint.get('slot') or '')
        if slot:
            if (not slot.isascii() or not slot.isdigit() or len(slot) not in (6,7)
                    or hint.get('schedule')!=self.call or hint.get('size',size)!=size):
                return
            bay = int(slot)//10000
            if (bay not in self.centers or bool(bay%2)!=(size==20)
                    or (hint.get('type')=='DSCH' and int(slot) not in self.boxes and int(slot) not in self.below)):
                return
        else:
            nearby = [b for b in self.candidates(size)
                      if b in self.stock_bays and abs(self.centers[b]-v)<PITCH/2]
            if len(nearby)!=1:
                return
            bay = nearby[0]
        shift = v-self.centers[bay]
        limit = PITCH+.25 if slot and size>=40 else PITCH/2+.05
        if abs(shift)>limit or self.bridge_at(u,self.centers[bay],size):
            return
        return bay,shift

    def record_hatch(self, footprint, row, reason, bay=None):
        if self.hatches.observe(self,footprint,row['plc']['received'],reason,row['name'],bay):
            self.mask()

    def opening(self, owner, footprint):
        """Cut away only what obstructs this lift. Never remove stock for a cutaway."""
        if self.openings.get(owner) == footprint:
            return
        if footprint is None:
            self.openings.pop(owner, None)
        else:
            self.openings[owner] = footprint
        self.mask()

    def clear_marker(self, owner):
        self.outlined.pop(owner,None)
        path = self.path + f'/Release_{id(owner)}'
        if self.stage.GetPrimAtPath(path):
            with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
                self.stage.RemovePrim(path)

    def mark_release(self, owner, x, y, bottom, codes=()):
        # Never turn a raw PLC observation into a 12 m box spanning two bays.
        path = self.path + f'/Release_{id(owner)}'
        color = (.05,.9,1.)
        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
            if codes:
                boxes = [self.placed[int(k)] for k in codes]
                self.outlined[owner] = boxes
                _outlines(self.stage,path,boxes,color,occupied=True)
                return
            u,v = self.local(x,y)
            z = bottom-WATER+.12
            # The unconfirmed release is a small cross, on the visible
            # surface at this XY if the measured height is under a box.
            if bottom >= self.row['info']['deckZ']-.35:
                for b in self.overlaps(u,v,20):
                    if abs(u-b[0]) <= 1.22 and abs(v-b[1]) <= HALF_LENGTH[b[3]]:
                        z = max(z,b[2]+BOX_HEIGHT+.12)
            _segments(self.stage,path,[(u-.55,v,z),(u+.55,v,z),(u,v-.55,z),(u,v+.55,z)],color)

    def prepare_grid(self, row, observed, now):
        self.row = row
        self.c, self.s = math.cos(math.radians(row['yaw'])), math.sin(math.radians(row['yaw']))
        self.origin = row['length'] * 120 / 248
        # Freeze the geometry across changing cargo/queues for this call.
        geometry = (row['length'], row.get('structure'),row['info']['shipWidthUsed'],
                    row['info'].get('vslDeckmaxrows'))
        if geometry != self.grid:
            structure = {int(_num(b.get('bayNo'))):{int(_num(j.get('rowNo'),-1))
                         for j in b.get('vesselRowDTOs') or ()} for b in row.get('structure') or ()}
            self.row_count,self.centered,self.spacing = _row_grid(row,structure)
            self.row_reach = {bay:((max(group)+1)//2-(0. if self.centered[bay] else .5))
                              *self.spacing+1.219 for bay,group in structure.items() if group}
            paired = {int(_num(b.get('bay'))) for key in ('slots','plannedSlots') for b in row.get(key) or ()}
            grid = structural_grid(row, paired)
            self.fit = None
            self.bridge_y = BRIDGE_Y*row['length']/248
            if grid:
                base,self.bridge_y,before,after = grid
                self.fit = StationFit(base,self.bridge_y,row['length'],(before,after))
                self.centers = base.copy()
            else:
                bays = {bay for b in row.get('structure') or () if 0 < (bay := int(_num(b.get('bayNo')))) < 200}
                self.centers = _bays(bays, row['length'], paired)
            self.grid = geometry
            self.pairs = paired_bays(self.centers)
            self.panels_dirty = True
            self.cargo = None
        targets = anchors(row,now)
        if self.fit and not (self.openings or self.hidden or self.placed or self.observed_hold or self.taken_hold):
            if self.fit.observe(self,observed,targets,now):
                self.cargo = None
                self.panels_dirty = True
        info = row['info']
        info['bridgeBetween'] = self.fit.between if self.fit else None
        info['bayAdjustments'] = dict(self.fit.fitted) if self.fit else {}
        # Local vessel coordinates for the independent WebGL inspection camera.
        row['shipGeometry'] = dict(centers={b:round(y-self.origin,3) for b,y in self.centers.items()},
                                   bridge=round(self.bridge_y-self.origin,3), spacing=self.spacing,
                                   centered=self.centered)
        self.focus_slots = frozenset((slot,crane) for crane,slot in targets.items()
            if info['liftHints'][crane].get('type')=='LOAD')

    def sync(self, row, cargo, mode):
        self.plan_mode = mode
        if self.cargo == cargo:
            self.show_plans()
            row['info'].update(self.counts)
            return
        below = []
        actual, self.plans, hold = _layout(row, self.centers, below=below)
        self.below = {b[4]:b for b in below}
        self.assignments = {int(_num(p.get('bay')))*10000 + int(_num(p.get('row')))*100 + int(_num(p.get('tier'))):
                            p['crane'] for p in row.get('plannedSlots') or () if p.get('crane')}
        self.boxes = _seat_deck(actual, row['info']['deckZ']-WATER, self.hidden)
        adjusted = sum(abs(self.boxes[b[4]][2]-b[2])>.01 for b in actual if b[4] in self.boxes)
        unresolved = len(actual)-len(self.boxes)
        self.hatches.reconcile(self)
        # A newer authoritative record takes over from a temporary landing.
        # Ignore stale repeats of a box already lifted during this port call.
        if self.placed:
            # Re-evaluate against the current layout: new bay limits or a
            # missing lower box must not leave an unsupported temporary load.
            pending = [dict(bay=k//10000, row=k//100%100, tier=k%100, size=b[3])
                       for k,b in self.placed.items()]
            _, candidates, _ = _layout(dict(row, plannedSlots=pending), self.centers)
            self.placed.clear()
            for box in sorted(candidates, key=lambda b: b[2]):
                supports = [b for k,b in self.boxes.items() if k not in self.hidden]
                box = _on_known_tier(box,supports)
                if _supported(box, supports) and not any(_same_cell(box,b) for b in actual):
                    self.placed[box[4]] = self.boxes[box[4]] = box
            self.colors = {k: self.colors[k] for k in self.placed}
        # A missing catalogue entry is not a confirmed discharge. Preserve
        # reservations through the gap, without displaying outdated boxes.
        if row.get('slots') is not None:
            self.hidden = {code: hit for code, hit in self.hidden.items()
                           if code in self.boxes and self.boxes[code][3] == hit['size']}
        self.counts = dict(holdCount=hold,holdFloorZ=round(self.hold_floor,3),
                           deckAdjusted=adjusted, deckUnseated=unresolved)
        self.publish_hold()
        self.publish()
        self.cargo = cargo

    def _publish_boxes(self, child, boxes, colors):
        # A new inventory timestamp or crane assignment can leave every
        # physical box in exactly the same place.
        path = self.path+child
        if boxes:
            state = tuple(boxes),dict(colors)
            if state != self.drawn.get(child):
                _boxes(self.stage,path,boxes,colors)
                self.drawn[child] = state
        elif self.drawn.pop(child,None):
            self.invisible.pop(child,None)
            self.stage.RemovePrim(path)

    def _publish_lines(self, child, boxes, color, **style):
        path = self.path+child
        if boxes:
            geometry = tuple(boxes)
            if geometry != self.drawn.get(child):
                _outlines(self.stage,path,geometry,color,**style)
                self.drawn[child] = geometry
        elif self.drawn.pop(child,None):
            self.stage.RemovePrim(path)

    def _mask_ids(self, child, ids):
        if ids == self.invisible.get(child,set()):
            return
        inst = UsdGeom.PointInstancer.Get(self.stage,self.path+child)
        inst.GetInvisibleIdsAttr().Set(Vt.Int64Array(sorted(ids)))
        self.invisible[child] = frozenset(ids)

    def publish_hold(self):
        # No pending LOAD targets in this instancer. Observed transfers use
        # a separate count and a cyan outline until the catalogue catches up.
        for code,b in list(self.observed_hold.items()):
            if code in self.below or any(_same_cell(b,a) for a in self.below.values()):
                del self.observed_hold[code]
        self.taken_hold = {k:hit for k,hit in self.taken_hold.items() if k in self.below or k in self.observed_hold}
        available = len(self.below)-len(self.below.keys() & self.taken_hold.keys())
        pending = [b for b in self.observed_hold.values() if b[4] not in self.taken_hold]
        with Usd.EditContext(self.stage,self.stage.GetSessionLayer()):
            # Preserve slot IDs, positions and prototype indices through a
            # pickup and its possible cancellation. Only the mask changes.
            boxes = [*self.below.values(),*self.observed_hold.values()] if available or pending else []
            self._publish_boxes('/HoldContainers',boxes,{k:'warm_gray' for k in self.observed_hold})
            if boxes:
                self._mask_ids('/HoldContainers',self.taken_hold.keys())
            self._publish_lines('/HoldObserved',pending,(.05,.9,1.),occupied=True)
        self.counts.update(holdRendered=available,holdEstimated=len(pending))
        self.row['info'].update(self.counts)

    def hold_overlaps(self, x, y, size):
        u,v = self.local(x,y)
        return (b for group in (self.below,self.observed_hold) for b in group.values()
                if b[4] not in self.taken_hold and abs(u-b[0])<2.40
                and abs(v-b[1])<HALF_LENGTH[size]+HALF_LENGTH[b[3]]-.05)

    def hold_top(self, x, y, size):
        return max((WATER+b[2]+BOX_HEIGHT for b in self.hold_overlaps(x,y,size)),default=self.hold_floor)

    def hold_source(self, x, y, size, code):
        boxes = list(self.hold_overlaps(x,y,size))
        if not boxes:
            return
        z = max(b[2] for b in boxes)
        u,v = self.local(x,y)
        matches = [b for b in boxes if b[2]==z and b[3]==size and abs(b[0]-u)<=1.3
                   and abs(b[1]-v)<=3.2 and (not code or str(b[4]).zfill(6)==str(code))]
        if len(matches)==1:
            return dict(self.hit(matches[0]),inside=True)

    def land_inside(self, footprint, height):
        u,v,size = footprint
        bay = min(self.candidates(size),
                  key=lambda b:abs(self.centers[b]-v),default=None)
        if (bay is None or abs(self.centers[bay]-v)>PITCH/2+.25
                or (self.fit and bay>=self.fit.between[1])):
            return
        # The actual unlock distinguishes a transfer from the queue. Choose
        # the closest structurally valid row and tier, never a plan alone.
        level = round((height-BOX_HEIGHT-self.hold_floor)/BOX_HEIGHT)
        if level<0 or level>=_hold_levels(self.row):
            return
        options = [dict(bay=bay,row=r,tier=2*(level+1),size=size) for r in range(41)]
        matches = []
        _layout(dict(self.row,slots=options,plannedSlots=[]),self.centers,below=matches)
        box = min(matches,key=lambda b:abs(b[0]-u),default=None)
        if not box or abs(box[0]-u)>1.3:
            return
        if box[4] in self.taken_hold:
            del self.taken_hold[box[4]]
            self.publish_hold()
            return
        if any(b[2]>=box[2] and abs(box[0]-b[0])<2.438 and abs(box[1]-b[1])<HALF_LENGTH[size]+HALF_LENGTH[b[3]]
               for group in (self.below,self.observed_hold) for b in group.values() if b[4] not in self.taken_hold):
            return
        self.observed_hold[box[4]] = box
        self.publish_hold()
        if box[4] in self.observed_hold:
            return str(box[4]).zfill(6)

    def publish(self):
        self.cells.clear()
        self.support.clear()
        self.stock_bays = {code//10000 for code in self.boxes.keys() | self.below.keys()}
        footprints = self.footprints
        for code,(x,y,_,size,_) in self.boxes.items():
            key = x,y,size
            if key not in footprints:
                footprints[key] = tuple(self.cover_ids(x,y,size))
            for panel in footprints[key]:
                self.support.setdefault(panel,set()).add(code)
            self.cells[math.floor(x/3), math.floor(y/8)].append(code)
        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
            self._publish_boxes('/Containers',self.boxes.values(),self.colors)
        self.show_plans(force=True)
        self.mask()

    def show_plans(self, force=False):
        version = self.plan_mode,self.focus_slots
        if not force and self.plan_version == version:
            return
        visible = [_on_known_tier(b,self.overlaps(b[0],b[1],b[3])) for b in self.plans
                   if not any(_same_cell(b,p) for p in self.placed.values())]
        active, normal = [], []
        if self.plan_mode != 'off':
            for box in visible:
                code = box[4]
                if (code,self.assignments.get(code)) in self.focus_slots:
                    active.append(box)
                elif self.plan_mode == 'all':
                    normal.append(box)
        with Usd.EditContext(self.stage,self.stage.GetSessionLayer()):
            for child, boxes in (('/PlannedLoads',normal),('/ActiveLoads',active)):
                highlight = child=='/ActiveLoads'
                self._publish_lines(child,boxes,(1.,.78,.04) if highlight else (.85,.49,.065),
                                    active=highlight)
        self.plan_version = version
        self.counts.update(planRendered=len(normal)+len(active),activePlans=len(active),planMode=self.plan_mode)

    def mask(self):
        hidden = self.hidden.keys() & self.boxes.keys()
        for owner,boxes in list(self.outlined.items()):
            if any(self.placed.get(b[4]) != b or b[4] in hidden for b in boxes):
                self.clear_marker(owner)
        # Temporary sight lines hide obstructions only during travel. Actual
        # entry/transfer evidence persists after the tool and its marker leave.
        panels,hatches = self.hatches.visible_state()
        cut = set()
        for x,y,size,*seat in self.openings.values():
            # A landed box can straddle two model bays. Only cut the taller
            # obstruction, keeping its actual support and the hatch visible.
            if seat:
                cut.update(b[4] for b in self.overlaps(x,y,size)
                           if WATER+b[2]+BOX_HEIGHT > seat[0]+.01)
                continue
            cut.update(b[4] for b in self.overlaps(x,y,size))
            panels.update(self.cover_ids(x,y,size))
        # Keep both ends of each visible stack supported. An inferred open
        # observation is retained, but cannot delete a panel under cargo.
        # A temporary cutaway removes only the intersecting stack above.
        occupied = {i for i in panels if any(code not in hidden and code not in cut
                    for code in self.support.get(i,()))}
        panels.difference_update(occupied)
        if occupied:
            protected = {bay for (bay,i),event in self.hatches.panels.items()
                         if i in occupied and event['open']}
            hatches = [dict(event,supportRetained=True) if event['bay'] in protected else event
                       for event in hatches]
        self.counts['protectedPanels'] = len(occupied)
        self.counts.update(deckRendered=len(self.boxes)-len(hidden),
                           cutawayCount=len(cut),hatches=hatches,
                           deckEstimated=sum(k not in self.hidden for k in self.placed))
        self.row['info'].update(self.counts)
        with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
            if self.boxes:
                self._mask_ids('/Containers',hidden|cut)
            if self.covers:
                self._mask_ids('/Body/Hatches',panels)

    def local(self, x, y):
        # Device root translates and rotates after fleet.sync, so use the
        # aligned row rather than the previous frame's USD transform.
        dx, dy = x-self.row['x'], y-self.row['y']
        return self.c*dy-self.s*dx, self.origin-(self.c*dx+self.s*dy)

    def bridge_at(self, u, v, size):
        # Tool and vessel axes are parallel to the quay. Include the whole
        # suspended container, not just its twistlock centre.
        if abs(v-self.bridge_y)>HALF_LENGTH[size]+7*self.row['length']/248+.2:
            return None
        return max(((top,part) for x,y,hw,hl,top,part in self.obstacles
                    if abs(u-x)<=hw+1.38 and abs(v-y)<=hl+HALF_LENGTH[size]+.15),default=None)

    def overlaps(self, x, y, size):
        """Intersect parallel footprints, with either heading along the quay."""
        radius = HALF_LENGTH[size] + HALF_LENGTH[45]
        for i in range(math.floor((x-2.438)/3), math.floor((x+2.438)/3)+1):
            for j in range(math.floor((y-radius)/8), math.floor((y+radius)/8)+1):
                for code in self.cells.get((i,j), ()):
                    box = self.boxes[code]
                    if (code not in self.hidden and abs(box[0]-x) < 2.438 and
                            abs(box[1]-y) < HALF_LENGTH[box[3]]+HALF_LENGTH[size]):
                        yield box

    def hit(self, box):
        x, y, z, size, code = box
        u = self.origin-y
        hit = dict(ship=self.row['name'], schedule=self.call, slot=code, top=WATER+z+BOX_HEIGHT,
                   x=self.row['x']+self.c*u-self.s*x, y=self.row['y']+self.s*u+self.c*x,
                   size=size, color=self.colors.get(code) or _paint(code), yaw=self.row['yaw'])
        if code%100>=82:
            tier_top = self.row['info']['deckZ']+((code%100-82)//2+1)*BOX_HEIGHT
            if tier_top>hit['top']+.01:
                hit['tier_top'] = tier_top
        return hit

    def surface(self, world_x, world_y, size, slot):
        x,y = self.local(world_x,world_y)
        info = self.row['info']
        if abs(x) > info['shipWidthUsed']/2+1.219 or abs(y-self.origin) > self.row['length']/2+HALF_LENGTH[size]:
            return None
        box = max(self.overlaps(x,y,size), default=None,
                  key=lambda b: (b[2], b[4] == slot, -((b[0]-x)**2+(b[1]-y)**2)))
        if slot is not None and (not box or box[4] != slot):
            return None
        if box:
            return self.hit(box)
        return dict(ship=self.row['name'], schedule=self.call, slot=None, top=info['deckZ'],
                    x=world_x, y=world_y, size=None, color=None, yaw=self.row['yaw'])

    def take(self, hit):
        code = hit['slot']
        if hit.get('inside'):
            box = self.below.get(code) or self.observed_hold.get(code)
            if not box or code in self.taken_hold or dict(self.hit(box),inside=True)!=hit:
                return False
            self.taken_hold[code] = hit
            self.publish_hold()
            return True
        box = self.boxes.get(code)
        if not box or code in self.hidden or self.hit(box) != hit:
            return False
        # A 40 ft box can still have a higher 20 ft box on its far end.
        if any(b[2] > box[2] for b in self.overlaps(box[0],box[1],box[3])):
            return False
        self.hidden[code] = hit
        self.mask()
        return True

    def put(self, hit):
        code = hit['slot']
        if hit.get('inside'):
            if self.taken_hold.get(code) is not hit:
                return False
            del self.taken_hold[code]
            self.publish_hold()
            return True
        if self.hidden.get(code) is not hit:
            return False
        del self.hidden[code]
        self.mask()
        return True

    def landing(self, world_x, world_y, size, bottom, slot, crane, *, landed=False, approach=False):
        x,y = self.local(world_x,world_y)
        if abs(x) > self.row['info']['shipWidthUsed']/2+1.3 or abs(y-self.origin) > self.row['length']/2:
            return None
        # A plan is only a candidate target. Never use it as solid support.
        targets = {b[4]: b for b in self.plans}
        # The task can refer to a vacant first tier even if the complete
        # plan has not arrived. Filter it through the same structure rules.
        generated = []
        if slot is not None and slot not in targets:
            generated.append(dict(bay=slot//10000,row=slot//100%100,tier=slot%100,size=size))
        if _num(self.row['info'].get('vslDeckmaxtiers')) > 0:
            for _,_,_,feet,code in self.overlaps(x,y,size):
                if feet == size and code%100 < 98 and code+2 not in self.boxes:
                    generated.append(dict(bay=code//10000,row=code//100%100,tier=code%100+2,size=size))
        if generated:
            # The live deck index below already checks occupancy. With a
            # structure, centering is independent of the inbound inventory.
            layout = dict(self.row,plannedSlots=generated)
            if self.row.get('structure') and not self.hidden:
                layout['slots'] = ()
            _, above, _ = _layout(layout, self.centers)
            for b in above:
                targets.setdefault(b[4], b)
        # Plans are sampled less frequently than lock edges. A completed
        # move can vanish from the list while the crane is still working
        # that bay. Use only one nearby, uncontested bay, never a queued
        # row as evidence that a container exists.
        inferred_bay = None
        if ((landed or approach) and size >= 40 and slot is None and crane and self.call
                and not self.row['info'].get('stale') and not self.row['info'].get('hasShift')):
            nearby = {b[4]//10000 for b in self.plans if b[3] == size
                      and self.assignments.get(b[4]) == crane and abs(b[1]-y) <= PITCH+.25}
            if len(nearby) == 1:
                bay = nearby.pop()
                if not any(code//10000 == bay and owner != crane for code,owner in self.assignments.items()):
                    inferred_bay = bay
        valid = []
        for b in targets.values():
            bx,by,bz,feet,code = b
            owner = self.assignments.get(code)
            if owner and crane and owner != crane:
                continue
            # An assigned target takes precedence over a geometric estimate.
            assigned = bool(crane and self.call and not self.row['info'].get('stale')
                            and (owner == crane or slot == code))
            # The inferred position must be directly supported, within
            # half a row and half a tier. Never infer an empty first tier.
            projected = code//10000 == inferred_bay and code%100 > 82 and abs(bx-x) < 1.22
            along = PITCH+.25 if (assigned or projected) and feet >= 40 else PITCH/2
            # Approach may guide the rendered tool above a directed seat.
            # Only the stricter contact check can create a landed box.
            tolerance = BOX_HEIGHT/2 if projected else 1.25
            surfaces = list(self.overlaps(bx,by,size))
            nominal = bz
            b = _on_known_tier(b,surfaces)
            bz = b[2]
            gap = bottom-WATER-bz
            if assigned and abs(bottom-WATER-nominal)<abs(gap):
                gap = bottom-WATER-nominal
            if approach and not (assigned or projected):
                continue
            if (feet != size or code in self.boxes or (slot is not None and code != slot) or abs(bx-x) > 1.3 or
                    abs(by-y) > along or not -tolerance <= gap <= (5.3 if approach else tolerance)):
                continue
            if any(s[2] >= bz-.01 for s in surfaces) or not _supported(b, surfaces):
                continue
            valid.append((assigned, b))
        directed = [b for assigned,b in valid if assigned]
        choices = directed or [b for _,b in valid]
        return choices[0] if len(choices) == 1 else None

    def land(self, box, color):
        code = box[4]
        self.placed[code] = self.boxes[code] = box
        self.colors[code] = color if color in PAINTS else _paint(code)
        self.publish()


def _supported(box, surfaces):
    """Both ends must be on deck or on real boxes in the preceding tier."""
    x,y,z,size,code = box
    if code%100 == 82:
        return True
    ends = (y-HALF_LENGTH[size]+.25, y+HALF_LENGTH[size]-.25)
    below = [s for s in surfaces if abs(s[2]+BOX_HEIGHT-z)<.01 and abs(s[0]-x)<.2]
    return all(any(abs(s[1]-end) <= HALF_LENGTH[s[3]] for s in below) for end in ends)


def _same_cell(a,b):
    return (a[4]%100 == b[4]%100 and abs(a[0]-b[0]) < 2.438 and
            abs(a[1]-b[1]) < HALF_LENGTH[a[3]]+HALF_LENGTH[b[3]])


class VesselFleet:
    def __init__(self, stage):
        self.stage = stage
        self.layer = None
        self.cache = {}
        self.dormant = {}
        self.pending = {}
        self.plan_mode = 'all'
        self.observed = {}
        self.now = None

    def _prepare(self):
        self.layer = Sdf.Layer.CreateAnonymous('waisi-live-vessels.usda')
        self.water = WaterCut(self.stage)
        # Also support attaching a fleet to an already open offline stage.
        if not self.stage.GetSessionLayer().GetPrimAtPath(DEMO_SHIPS[0]):
            for path in DEMO_SHIPS:
                Sdf.CreatePrimInLayer(self.layer, path).active = False
        self.stage.GetSessionLayer().subLayerPaths.insert(0, self.layer.identifier)
        with Usd.EditContext(self.stage, self.layer):
            self.stage.CreateClassPrim(ASSETS)
            path = ASSETS + '/Hull'
            template = UsdGeom.Xform.Define(self.stage, path)
            prim = template.GetPrim()
            prim.GetReferences().AddInternalReference(MODELS + '/Vessel')
            template.SetXformOpOrder([])
            for child in ('Model', 'BayPlan', 'Deck/BayNumbers', 'YardContainerLooks', 'YardContainerPrototypes',
                          'Bridge/LifeboatL', 'Bridge/LifeboatR'):
                self.stage.OverridePrim(path + '/' + child).SetActive(False)
            # The Waisi covers and coamings are unit cubes, in hull-local metres.
            # Read the template once, before the shared hull enters Fabric.
            hatches = prim.GetChild('Hatches')
            self.panels = []
            if hatches:
                for panel in Usd.PrimRange(hatches, Usd.TraverseInstanceProxies(Usd.PrimAllPrimsPredicate)):
                    if panel.IsA(UsdGeom.Cube):
                        finish = panel.GetRelationship('material:binding').GetTargets()
                        self.panels.append((panel.GetAttribute('xformOp:translate').Get(),
                                            panel.GetAttribute('xformOp:scale').Get(),
                                            finish[0].name if finish else 'HatchSteel'))
                if self.panels:
                    hatches.SetActive(False)
                    open_hull(prim)
            for attr in prim.GetAuthoredAttributes():
                if attr.GetName().startswith('ship:'):
                    attr.Block()
            if self.stage.GetPrimAtPath('/WaisiShipAssets/Fittings'):
                detail = self.stage.DefinePrim(path + '/MarineDetails')
                detail.GetReferences().AddInternalReference('/WaisiShipAssets/Fittings')
                _remove_template_numbers(self.stage,path+'/MarineDetails')

    def _hull(self, deck, length):
        """Instance a variant with the house and its fittings shifted together."""
        base = ASSETS + '/Hull'
        if not deck.fit:
            return base
        delta = deck.bridge_y*248/length-BRIDGE_Y
        path = ASSETS + '/Layout_' + str(round(deck.bridge_y*248000/length))
        if self.stage.GetPrimAtPath(path):
            return path
        with Usd.EditContext(self.stage, self.layer):
            hull = UsdGeom.Xform.Define(self.stage,path).GetPrim()
            hull.GetReferences().AddInternalReference(base)
            house = UsdGeom.Xform.Define(self.stage,path+'/Bridge')
            house.AddTranslateOp().Set(Gf.Vec3d(0.,delta,0.))
            # The fittings asset batches by paint, including hull stripes.
            # Only vertices above the sheer belong to the bridge assembly.
            details = self.stage.GetPrimAtPath(path+'/MarineDetails/Geometry')
            if details:
                for child in details.GetFilteredChildren(Usd.PrimAllPrimsPredicate):
                    if not child.IsA(UsdGeom.Mesh):
                        continue
                    mesh = UsdGeom.Mesh(child)
                    points = mesh.GetPointsAttr().Get()
                    if not points or not any(p[2]>9.4 for p in points):
                        continue
                    moved = Vt.Vec3fArray([Gf.Vec3f(x,y+delta,z) if z>9.4 else Gf.Vec3f(x,y,z)
                                           for x,y,z in points])
                    mesh.GetPointsAttr().Set(moved)
                    mesh.CreateExtentAttr().Set(UsdGeom.PointBased.ComputeExtent(moved))
        return path

    def align(self, rows, rigs=None, now=None):
        _berths(rows)
        self.now = time.time() if now is None else now
        self.observed = stations(rows,rigs or {},self.now)
        # A QC associated with two calls cannot identify a bay for calibration.
        assigned = set()
        for row in rows:
            if row['kind']=='ship':
                for crane in row['info'].get('cranes',()):
                    if crane in assigned:
                        self.observed.pop(crane,None)
                    assigned.add(crane)

    def hide_idle(self, path):
        """Remove an idle hull from all contact and water queries during a gap."""
        path = str(path)
        deck = self.cache.get(path)
        # Only reuse an identified call with no local decisions to reconcile.
        # Active transfers follow the normal release/forget path.
        if (not deck or not deck.call or deck.row['info'].get('cranes')
                or deck.placed or deck.hidden or deck.outlined or deck.openings
                or deck.hatches.panels or deck.observed_hold or deck.taken_hold):
            return False
        hull = self.stage.GetPrimAtPath(deck.path)
        if not hull or any(child.GetName().startswith('Release_') for child in hull.GetChildren()):
            return False
        self.dormant[path] = self.cache.pop(path)
        return True

    def sync(self, path, row):
        if self.layer is None:
            self._prepare()
        path = str(path)
        info = row['info']
        length, width = row['length'], info['shipWidthUsed']
        name = info.get('vesselEnName') or info.get('vslEnname') or row['name']
        call = str(info.get('scheduleId') or info.get('vbtScdId') or '')
        deck = self.cache.get(path)
        if not deck and path in self.dormant:
            previous = self.dormant.pop(path)
            if previous.call == call:
                deck = self.cache[path] = previous
        if not deck or deck.call != call:
            deck = self.cache[path] = _Deck(self.stage, path, call)
            prior = self.pending.pop(path, None)
            if prior and prior[0] == call and time.monotonic() < prior[1]:
                deck.placed, deck.colors, deck.hatches, deck.observed_hold = prior[2:]
        deck.prepare_grid(row,self.observed,self.now if self.now is not None else time.time())
        levels = info.get('vslHatchmaxtiers')
        if deck.cargo is None or levels!=getattr(deck,'level_hint',None):
            deck.level_hint = levels
            deck.hold_floor = info['deckZ']-.48-_hold_levels(row)*BOX_HEIGHT
        hull = (length, width, name, deck.bridge_y, deck.hold_floor)
        version = row.get('layoutVersion')
        if version is None:
            version = (row.get('structure'), row.get('slots'))
        cargo = (hull, version, row.get('plannedSlots'), info.get('vslDeckmaxrows'),
                 info.get('vslDeckmaxtiers'))
        if deck.hull != hull:
            with Usd.EditContext(self.stage, self.stage.GetSessionLayer()):
                base = path + '/Vessel'
                if self.stage.GetPrimAtPath(base):
                    self.stage.RemovePrim(base)
                frame = UsdGeom.Xform.Define(self.stage, base)
                frame.AddTranslateOp().Set(Gf.Vec3d(length * 120 / 248, 0, WATER))
                frame.AddRotateZOp().Set(90.)
                body = UsdGeom.Xform.Define(self.stage, base + '/Body')
                body.AddScaleOp().Set(Gf.Vec3f(width / 40.6, length / 248, (info['deckZ'] - WATER) / 9.525))
                cad = self.stage.DefinePrim(base + '/Body/CAD')
                cad.GetReferences().AddInternalReference(self._hull(deck,length))
                cad.SetInstanceable(True)
                deck.drawn.clear()
                deck.invisible.clear()
                deck.openings.clear()
                deck.mount_hatches(base + '/Body', self.panels, width, length)
                if self.panels:
                    mount_liner(self.stage,base,width,length,info['deckZ']-WATER,
                                deck.hold_floor-WATER,MODELS+'/Vessel')
                _lettering(self.stage, base + '/Body/Name', name)
                deck.hull = hull
        elif deck.panels_dirty:
            with Usd.EditContext(self.stage,self.stage.GetSessionLayer()):
                deck.mount_hatches(deck.path+'/Body',self.panels,width,length)
        deck.sync(row, cargo, self.plan_mode)

    def update_water(self):
        if self.layer is not None:
            with Usd.EditContext(self.stage,self.layer):
                self.water.update(self.cache.values())

    def _decks(self, ship):
        return (d for d in self.cache.values() if ship is None or d.row['name'] == ship)

    def work_deck(self, x, y, size, crane, hint, *, margin=1.3):
        """Resolve a single current call. An outer row may overhang the hatch."""
        matches = []
        for deck in self._decks(hint.get('ship')):
            info = deck.row['info']
            if (not deck.call or info.get('stale') or info.get('hasShift')
                    or (hint.get('schedule') and hint['schedule'] != deck.call)
                    or crane not in info.get('cranes', ())):
                continue
            u,v = deck.local(x,y)
            if abs(u)>info['shipWidthUsed']/2+margin or abs(v-deck.origin)>deck.row['length']/2:
                continue
            inside = (not deck.fit or v<deck.bridge_y) and not deck.bridge_at(u,v,size) and abs(u)+1.219 <= info['shipWidthUsed']/2 and any(
                abs(u-cx) <= hw+.15 and abs(v-cy) <= hl+.15 for cx,cy,hw,hl in deck.covers if hl > .15)
            matches.append((deck,(u,v,size) if inside else None))
        return matches[0] if len(matches) == 1 else (None, None)

    def hatch_at(self, x, y, size, crane, hint):
        deck,footprint = self.work_deck(x,y,size,crane,hint)
        return (deck,footprint) if footprint else (None,None)

    def bridge_at(self, x, y, size):
        # Check every displayed vessel, even without a current task or a
        # fresh ship picture. An adjacent ship can also obstruct this lift.
        best = None
        for deck in self.cache.values():
            hit = deck.bridge_at(*deck.local(x,y),size)
            if hit and (best is None or hit[0]>best[0]):
                best = (*hit,deck.row['name'])
        return best

    def surface(self, x, y, size=20, ship=None, slot=None):
        """Highest intersecting deck box or bare deck at a world XY contact."""
        size = _num(size)
        if size not in HALF_LENGTH:
            return None
        code = None if slot is None else _num(slot)
        hits = (d.surface(x,y,size,code) for d in self._decks(ship))
        return max((h for h in hits if h), key=lambda h: h['top'], default=None)

    def take(self, hit):
        """Reserve and hide an actual top box until restored or confirmed gone."""
        return bool(hit and hit.get('slot') and any(d.take(hit) for d in self._decks(hit['ship'])))

    def put(self, hit):
        """Restore the same reservation on cancellation or loss of tracking."""
        return bool(hit and hit.get('slot') and any(d.put(hit) for d in self._decks(hit['ship'])))

    def place(self, x, y, size, color, bottom, ship=None, slot=None, *, schedule=None, crane=None):
        """Land a temporary box only on a supported, nearby, vacant position."""
        size = _num(size)
        code = None if slot is None else int(_num(slot))
        if size not in HALF_LENGTH:
            return False
        choices = []
        for deck in self._decks(ship):
            if schedule and deck.call != schedule:
                continue
            box = deck.landing(x,y,size,bottom,code,crane)
            if box:
                choices.append((deck, box))
        if len(choices) != 1:
            return False
        deck, box = choices[0]
        deck.land(box, color)
        return dict(ship=deck.row['name'], schedule=deck.call, slot=str(box[4]).zfill(6))

    def forget(self, path):
        path = str(path)
        self.dormant.pop(path, None)
        deck = self.cache.pop(path, None)
        # Remember placements and cover observations, never USD objects.
        # A short gap in berth telemetry must not undo a PLC release.
        now = time.monotonic()
        self.pending = {k:v for k,v in self.pending.items() if now < v[1]}
        if deck and deck.call and (deck.placed or deck.hatches.panels):
            visible = {k:b for k,b in deck.placed.items() if k not in deck.hidden}
            observed = {k:b for k,b in deck.observed_hold.items() if k not in deck.taken_hold}
            self.pending[path] = (deck.call, now+90., visible, deck.colors, deck.hatches, observed)

    def close(self):
        if self.layer:
            session = self.stage.GetSessionLayer()
            with Usd.EditContext(self.stage, session):
                for path in self.cache.keys() | self.dormant.keys():
                    self.stage.RemovePrim(path + '/Vessel')
            session.subLayerPaths.remove(self.layer.identifier)
            self.layer = None
        self.cache.clear()
        self.dormant.clear()
        self.pending.clear()
