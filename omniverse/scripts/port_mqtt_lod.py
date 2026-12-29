"""Camera-dependent detail for the read-only Waisi view, in the USD session only."""
import math

from pxr import Gf, Sdf, Usd, UsdGeom, Vt

from port_mqtt_stacks import MODELS


# Distances at 1080p, 36 mm lens and 36 mm gate. Preserve more detail for a
# narrow lens. The nearest point in a yard counts, not the yard's midpoint.
NEAR_M = 240.
FAR_M = 325.
LOOKAHEAD_S = 1.2
MAX_LEAD_M = 240.
_POLL_S = .10
_BLOCK_BUDGET = 4
_DEVICE_BUDGET = 16
_ASSETS = Sdf.Path('/WaisiRoamLodAssets')


def _proxy(layer, source, colour_row):
    """Keep the ISO envelope and painted roof ribs, omitting subpixel hardware."""
    name = source.GetName()
    path = _ASSETS.AppendChild(name + '_Distant')
    mesh = UsdGeom.Mesh(source)
    low, high = mesh.GetExtentAttr().Get()
    w, l, h = high
    full = name.startswith('C40_')
    # A different box library may use another origin or UV layout.
    if (not Gf.IsClose(low, Gf.Vec3f(-w, -l, 0.), .001) or
            not Gf.IsClose(high, Gf.Vec3f(1.219, 6.096 if full else 3.029, 2.591), .001)):
        raise ValueError('Unsupported Waisi box envelope')
    shade = mesh.GetDisplayColorAttr().Get()[0]
    points, colours, uvs, roof, sides, face_sizes = [], [], [], [], [], []

    def face(corners, tint, subset=None):
        if subset is not None:
            subset.append(len(colours))
        points.extend(corners)
        face_sizes.append(len(corners))
        colours.append(shade*tint)
        for x, y, z in corners:
            if subset is sides:
                # Match the six-row Waisi weathering atlas.
                u = y/(2*l) + .5
                uvs.append((u*2/3 if full else (2+u)/3, 1-(colour_row+1-z/h)/6))
            else:
                uvs.append((x/(2*w)+.5, y/(2*l)+.5))

    top = h-.046
    face([(-w,-l,0), (-w,l,0), (w,l,0), (w,-l,0)], .65)
    for sign in (-1, 1):
        x, y = sign*w, sign*l
        face([(x,-y,0), (x,y,0), (x,y,top), (x,-y,top)], .82, sides)
        face([(x,y,0), (-x,y,0), (-x,y,top), (x,y,top)], .79)
    # A single continuous roof strip retains the original rib positions,
    # without coincident faces at the ridges. Use the live enamel material.
    ids = mesh.GetFaceVertexIndicesAttr().Get()
    counts = mesh.GetFaceVertexCountsAttr().Get()
    pts = mesh.GetPointsAttr().Get()
    tops = source.GetChild('PaintedRoof').GetAttribute('indices').Get()
    edges = [(-l, top)]
    for i in tops:
        start = sum(counts[:i])
        quad = [pts[j] for j in ids[start:start+counts[i]]]
        if abs(quad[0][2]-h) < .001:
            ys = [p[1] for p in quad]
            edges.extend(((min(ys)-.02,top), (min(ys),h), (max(ys),h), (max(ys)+.02,top)))
    edges.append((l, top))
    edges.sort()
    for (y0,z0),(y1,z1) in zip(edges, edges[1:]):
        face([(-w,y0,z0), (w,y0,z0), (w,y1,z1), (-w,y1,z1)], 1., roof)
        if z0 > top or z1 > top:
            # Close the ends of the ribs at the rail.
            for sign in (-1,1):
                x = sign*w
                ring = [(x,y0,top), (x,y1,top)]
                if z1 > top:
                    ring.append((x,y1,z1))
                if z0 > top:
                    ring.append((x,y0,z0))
                face(ring if sign > 0 else ring[::-1], .8)
    spec = Sdf.CreatePrimInLayer(layer, path)
    spec.specifier = Sdf.SpecifierDef
    spec.typeName = 'Mesh'
    spec.referenceList.prependedItems = [Sdf.Reference('',source.GetPath())]
    # The material subsets and their shaders stay referenced, including
    # later rain and snow changes. Remap only the face/vertex arrays.
    def array(target, key, kind, values):
        Sdf.AttributeSpec(target, key, kind).default = values

    t = Sdf.ValueTypeNames
    array(spec, 'points', t.Point3fArray, Vt.Vec3fArray(points))
    array(spec, 'faceVertexIndices', t.IntArray, Vt.IntArray(list(range(len(points)))))
    array(spec, 'faceVertexCounts', t.IntArray, Vt.IntArray(face_sizes))
    array(spec, 'primvars:st', t.TexCoord2fArray, Vt.Vec2fArray(uvs))
    array(spec, 'primvars:displayColor', t.Color3fArray, Vt.Vec3fArray(colours))
    for subset, faces in (('PaintedRoof', roof), ('AgedSides', sides)):
        array(Sdf.CreatePrimInLayer(layer, path.AppendChild(subset)), 'indices', t.IntArray, Vt.IntArray(faces))
    return path


class _Cell:
    def __init__(self, yard, palette):
        self.yard = yard
        self.palette = palette
        self.x, self.y, self.z = yard.matrix.ExtractTranslation()
        self.c, self.s = yard.matrix[0][0], yard.matrix[0][1]
        self.x0, self.x1 = min(yard.lanes.values())-1.25, max(yard.lanes.values())+1.25
        self.y0, self.y1 = min(yard.bays.values())-7., max(yard.bays.values())+7.

    def distance(self, eye):
        x, y, z = eye[0]-self.x, eye[1]-self.y, eye[2]-self.z
        u, v = x*self.c+y*self.s, y*self.c-x*self.s
        return math.hypot(max(0.,self.x0-u,u-self.x1), max(0.,self.y0-v,v-self.y1), max(0.,z-27.,-z))

    def select(self, far):
        offset = self.palette if far else 0
        yard = self.yard
        if offset != yard.lod_offset:
            # Use the exact current order, not a snapshot of an earlier
            # inventory. The stock publisher uses the same offset on refresh.
            indices = Vt.IntArray([yard.display_index(b, far) for b in yard.boxes.values()])
            if yard.inst.GetProtoIndicesAttr().Set(indices):
                yard.lod_offset = offset


class PortLod:
    """Bounded, reversible renderer work. All operations run on the Kit thread."""
    def __init__(self, stage):
        self.stage = stage
        self.overlay = None
        self.cells = []
        self.stacks = None
        self.details = {}
        self.eye = None
        self.stamp = None
        self.camera = self.focus = ''
        self.pending = self.prefetched = self.swaps = 0
        self.scale = 1.

    def prepare(self, layer):
        # Build detached. Only the assembled references are published to
        # Fabric, and the prototype list never changes while travelling.
        stacks = layer.stacks
        if self.overlay is not None or not stacks:
            return
        overlay = Sdf.Layer.CreateAnonymous('waisi-roam-detail.usda')
        # Keep proxies away from the canonical /Models catalogue. A task
        # spawning a new box must always pick a full CAD asset.
        Sdf.CreatePrimInLayer(overlay, _ASSETS).specifier = Sdf.SpecifierClass
        targets = {}
        cells = []
        for yard in stacks.yards.values():
            path = yard.inst.GetPath()
            names = tuple(yard.names)
            if (len(names) != 12 or not yard.lanes or not yard.bays
                    or any(not n.startswith('C20_' if i < 6 else 'C40_') for i,n in enumerate(names))):
                continue
            if names not in targets:
                targets[names] = [_proxy(overlay, self.stage.GetPrimAtPath(MODELS+name), i % 6)
                                  for i,name in enumerate(names)]
            copies = []
            for target in targets[names]:
                child = path.AppendChild(target.name)
                spec = Sdf.CreatePrimInLayer(overlay, child)
                spec.specifier = Sdf.SpecifierDef
                spec.typeName = 'Mesh'
                spec.referenceList.prependedItems = [Sdf.Reference('',target)]
                copies.append(child)
            relation = Sdf.RelationshipSpec(overlay.GetPrimAtPath(path), 'prototypes', False)
            relation.targetPathList.appendedItems = copies
            cells.append(_Cell(yard, len(names)))
        self.stage.GetSessionLayer().subLayerPaths.insert(0, overlay.identifier)
        self.overlay = overlay
        self.stacks = stacks
        self.cells = cells

    def _camera(self, viewport):
        if not viewport or not viewport.camera_path:
            return None
        prim = self.stage.GetPrimAtPath(viewport.camera_path)
        if not prim or not prim.IsA(UsdGeom.Camera):
            return None
        camera = UsdGeom.Camera(prim)
        eye = tuple(UsdGeom.XformCache().GetLocalToWorldTransform(prim).ExtractTranslation())
        width = viewport.resolution[0]
        aperture = camera.GetHorizontalApertureAttr().Get()
        focal = camera.GetFocalLengthAttr().Get()
        if not all(map(math.isfinite,(*eye,width,aperture,focal))) or min(width,aperture,focal) <= 0.:
            return None
        if camera.GetProjectionAttr().Get() == 'orthographic':
            # For a top-down map the width of the gate, not the clearance
            # above the stacks, controls the number of pixels per metre.
            return (*eye[:2], aperture*.1), max(1., width/1920.)
        return eye, max(1., width*focal/(aperture*1920.))

    def _switch_cells(self, near, far):
        if not near and not far:
            return
        with Usd.EditContext(self.stage, self.stacks.layer), Sdf.ChangeBlock():
            for cell in near:
                cell.select(False)
            for cell in far:
                cell.select(True)
        self.swaps += len(near)+len(far)

    def _clear_detail(self, key):
        _, path = self.details.pop(key)
        spec = self.overlay.GetPrimAtPath(path)
        if spec:
            del spec.nameParent.nameChildren[spec.name]

    def _vehicles(self, layer, eye, predicted, scale, focus):
        # Always promote the followed truck, including when a view changes
        # before the camera matrix settles. Spread distant demotions out.
        far = []
        restore = {k for k, (entry, _) in self.details.items() if layer.objects.get(k) is not entry}
        for key, entry in layer.objects.items():
            if key[0] != 'vehicle' or key in layer.hidden:
                continue
            row = entry[-1]
            if row.get('pin') or row.get('offSurface'):
                continue
            x, y = row['x'], row['y']
            distance = min(math.hypot(x-p[0], y-p[1], p[2]-2.) for p in (eye, predicted))
            if key in self.details:
                if distance < NEAR_M*scale or key == focus:
                    restore.add(key)
            elif distance > FAR_M*scale and key != focus:
                far.append((distance, key))
        if not restore and not far:
            return
        # Resolve all stage paths before the change block. Only suppress
        # subpixel hardware and lettering, never a working body or payload.
        writes = []
        parts = ('Number', 'FleetNumber', 'LiveDeckLocks', 'Tractor/LicensePlate')
        for _,key in sorted(far, reverse=True)[:_DEVICE_BUDGET]:
            entry = layer.objects[key]
            root = entry[0].GetAttr().GetPrim().GetPath()
            paths = [root.AppendPath(p) for p in parts]
            writes.extend(p for p in paths if self.stage.GetPrimAtPath(p))
            self.details[key] = entry, root
        # An explicit pin or visibility opinion in the top session layer
        # remains stronger than any of these display-only overrides.
        with Sdf.ChangeBlock():
            for key in restore:
                self._clear_detail(key)
            for path in writes:
                spec = Sdf.CreatePrimInLayer(self.overlay, path)
                Sdf.AttributeSpec(spec, 'visibility', Sdf.ValueTypeNames.Token).default = 'invisible'
        self.pending += max(0, len(far)-_DEVICE_BUDGET)

    def _restore(self):
        self._switch_cells([cell for cell in self.cells if cell.yard.lod_offset], [])
        with Sdf.ChangeBlock():
            for key in list(self.details):
                self._clear_detail(key)
        self.eye = self.stamp = None
        self.pending = self.prefetched = 0

    def update(self, viewport, layer, focus, now):
        if not layer.stacks or not layer.stacks.yards:
            return
        if self.overlay is None:
            self.prepare(layer)
        path = str(getattr(viewport, 'camera_path', ''))
        dt = now-self.stamp if self.stamp is not None else 0.
        same = self.eye and path == self.camera and focus == self.focus
        try:
            projection = self._camera(viewport)
        except (AttributeError, RuntimeError, TypeError, ValueError, IndexError):
            projection = None
        if projection is None:
            self._restore()
            return
        eye, scale = projection
        if (same and 0 <= dt < _POLL_S and not self.pending and scale == self.scale
                and math.dist(eye, self.eye) < 16.):
            return
        predicted = eye
        if same and 0.001 < dt <= .5:
            delta = tuple(x-y for x,y in zip(eye, self.eye))
            distance = math.hypot(*delta)
            if 0. < distance <= 600.*dt:
                ratio = min(LOOKAHEAD_S/dt, MAX_LEAD_M/distance)
                predicted = tuple(x+d*ratio for x,d in zip(eye, delta))
        self.eye, self.stamp, self.camera, self.focus = eye, now, path, focus
        self.scale = scale
        selected = tuple(focus.split('/',1)) if focus else None
        current = layer.objects.get(selected) if selected else None
        site = current[-1].get('site') if current else None
        near, ahead, far = [], [], []
        for cell in self.cells:
            distance = cell.distance(eye)
            forecast = cell.distance(predicted) if predicted != eye else distance
            if cell.yard.lod_offset:
                if distance < NEAR_M*scale or site == 'Yard_'+cell.yard.block:
                    near.append(cell)
                elif forecast < NEAR_M*scale:
                    ahead.append((forecast,cell))
            elif min(distance, forecast) > FAR_M*scale and site != 'Yard_'+cell.yard.block:
                far.append((distance,cell))
        # Never show a coarse nearby cell after a camera jump. Delay distant
        # simplifications first and reserve the remaining work for lookahead.
        budget = max(0, _BLOCK_BUDGET-len(near))
        promote = [c for _,c in sorted(ahead, key=lambda p:p[0])[:budget]]
        demote = [c for _,c in sorted(far, key=lambda p:-p[0])[:budget-len(promote)]]
        self._switch_cells(near+promote, demote)
        self.prefetched += len(promote)
        self.pending = len(ahead)+len(far)-len(promote)-len(demote)
        self._vehicles(layer, eye, predicted, scale, selected)

    def summary(self):
        far = sum(bool(c.yard.lod_offset) for c in self.cells)
        return dict(detailed_yards=len(self.cells)-far, distant_yards=far,
                    distant_vehicles=len(self.details), pending=self.pending,
                    prefetched=self.prefetched, switches=self.swaps)

    def close(self):
        if self.overlay is None:
            return
        self._restore()
        paths = self.stage.GetSessionLayer().subLayerPaths
        if self.overlay.identifier in paths:
            paths.remove(self.overlay.identifier)
        self.cells.clear()
        self.stacks = self.overlay = None
