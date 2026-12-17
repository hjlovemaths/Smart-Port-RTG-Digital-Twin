"""Apply equipment register names and number plates to the live USD stage."""
import hashlib
import os
import sqlite3
import tempfile
from pathlib import Path

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

from waigaoqiao_runtime import device_records
from webrtc_device_store import DeviceStore


PARKING = '/World/SoutheastParking'
MARKER = 'SmartPortEquipmentLabels'
FLEET_LABELS = '/World/' + MARKER
RTG_FLEET = '/World/SurveyYardRTGs/'
PAINT_COLORS = {'light_letters': '#f4f7fa', 'dark_letters': '#16394b'}
TEXTURES = Path(__file__).resolve().parents[2] / '.cache' / 'equipment-labels'


def attribute(prim, key):
    value = prim.GetAttribute(key) if prim else None
    return value.Get() if value else None


def equipment(stage, *, parked=True):
    for record, original in device_records(stage):
        key = record.GetName()
        category = 'rtg' if key.startswith('RTG_') else 'sts' if key.startswith('STS_') else 'vehicle'
        prim = original
        if key == 'Truck_01':
            active = stage.GetPrimAtPath('/World/TruckDriverDemo/Truck')
            if active and UsdGeom.Imageable(active).ComputeVisibility() != UsdGeom.Tokens.invisible:
                prim = active
        scene_id = attribute(record, 'smartPort:deviceId') or ('WQ-ITT-01' if key == 'Truck_01' else key)
        yield scene_id, category, prim, record
    if parked:
        for group in ('TruckFleet', 'AIVFleet', 'AGVFleet'):
            root = stage.GetPrimAtPath(PARKING + '/' + group)
            if root:
                for prim in root.GetChildren():
                    if not prim:
                        continue
                    number = attribute(prim, 'vehicle:number') or prim.GetName()
                    fallback = f'WQ-ITT-{number[1:].lstrip("0").zfill(2)}' if group == 'TruckFleet' else number.replace('AGV', 'AIV')
                    yield attribute(prim, 'smartPort:deviceId') or fallback, 'vehicle', prim, None


def vehicle_type(device_id, prim):
    return attribute(prim, 'vehicle:type') or (
        'aiv' if device_id.startswith('AIV') else 'external_truck' if device_id.startswith('EXT') else 'internal_truck')


def _texture(value, kind):
    # Retain the full register entry on the prim but print just the fleet ID.
    if kind == 'roof':
        value = value.splitlines()[0]
    name = hashlib.sha256(('v2\n' + kind + '\n' + value).encode()).hexdigest()[:24] + '.png'
    TEXTURES.mkdir(parents=True, exist_ok=True)
    path = TEXTURES / name
    if path.is_file():
        return path
    from PIL import Image, ImageDraw, ImageFont

    fonts = ('C:/Windows/Fonts/msyhbd.ttc', 'C:/Windows/Fonts/msyh.ttc', 'C:/Windows/Fonts/simhei.ttf',
             '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf')
    font_path = next((font for font in fonts if Path(font).is_file()), None)
    paint = kind in PAINT_COLORS
    width, height = (640, 144) if paint else (512, 128) if kind == 'plate' else (768, 128)
    if paint:
        from PIL import ImageColor

        foreground = PAINT_COLORS[kind]
        image = Image.new('RGBA', (width, height), (*ImageColor.getrgb(foreground), 0))
    else:
        background, foreground = {'plate': ('#ffcc25', '#131817'), 'roof': ('#ffdf54', '#121c20')}[kind]
        image = Image.new('RGB', (width, height), background)
    draw = ImageDraw.Draw(image)
    if kind == 'plate':
        draw.rounded_rectangle((6, 6, width - 7, height - 7), radius=12, outline=foreground, width=5)
    size = 128 if paint else 116
    font = ImageFont.truetype(font_path, size) if font_path else ImageFont.load_default()
    bounds = draw.multiline_textbbox((0, 0), value, font=font, align='center')
    scale = min((width - 36) / max(1, bounds[2] - bounds[0]),
                (height - 20) / max(1, bounds[3] - bounds[1]))
    if font_path and scale < 1:
        size = max(8, int(size * scale))
        font = ImageFont.truetype(font_path, size)
        bounds = draw.multiline_textbbox((0, 0), value, font=font, align='center')
    x = (width - bounds[2] - bounds[0]) / 2
    y = (height - bounds[3] - bounds[1]) / 2
    draw.multiline_text((x, y), value, font=font, fill=foreground, align='center')
    with tempfile.NamedTemporaryFile(dir=TEXTURES, suffix='.png', delete=False) as temp:
        image.save(temp, format='PNG')
        temporary = temp.name
    os.replace(temporary, path)
    return path


def _quad(center, width, height, *, roof=False):
    x, y, z = center
    left, right = x - width / 2, x + width / 2
    # The top of each roof glyph points toward the nose (-Y).
    bottom, top = ((y - height / 2, z), (y + height / 2, z)) if roof else (
        (y, z - height / 2), (y, z + height / 2))
    points = [(left, *bottom), (right, *bottom), (right, *top), (left, *top)]
    return points[2:] + points[:2] if roof else points


def _face(center, right, up):
    center, right, up = (Gf.Vec3d(value) for value in (center, right, up))
    return [center - right - up, center + right - up, center + right + up, center - right + up]


def _rtg_girder_faces(prim, gauge):
    # Two main girders, each with an inner and an outer face. Viewed from
    # either broadside, the two readable names sit at that side's left end.
    half_span = 12.385 + (gauge - 23.47) / 2 if gauge is not None else 12.385
    left = half_span - 3.75
    points = [
        point
        for y, facing in ((-3.5, -1), (-2.9, 1), (2.9, -1), (3.5, 1))
        for point in _face((facing * left, y + facing * .012, 19.75),
                           (-facing * 2.5, 0, 0), (0, 0, .49))
    ]
    if gauge is not None:
        return points
    from waigaoqiao_rtg06_motion import survey_axes

    yard, (along, across, up) = survey_axes(prim.GetStage())
    tracks = attribute(yard, 'iecs:wheelTrackCenters')
    transforms = UsdGeom.XformCache()
    delta = attribute(prim, 'xformOp:translate:surveyRTG06') or Gf.Vec3d(0.)
    origin = (tracks[0] + tracks[1]) / 2 + transforms.GetParentToWorldTransform(prim).TransformDir(delta)
    inverse = transforms.GetLocalToWorldTransform(prim).GetInverse()
    # Match the baked models' right-handed frame: its +Y is opposite yard travel.
    return [inverse.Transform(origin + across * x - along * y + up * z) for x, y, z in points]


def _sts_faces():
    # CAD axes are millimetres, with +Y up. The blue A-frame crossbeam is
    # readable from both sides, and the pale machinery-house face faces land.
    frame = [
        point
        for x, facing in ((-18165, -1), (-16835, 1))
        for point in _face((x + facing * 12, 54950, -500),
                           (0, 0, -facing * 4500), (0, 950, 0))
    ]
    rear = _face((31082, 57050, 0), (0, 0, -5750), (0, 1250, 0))
    return frame, rear


def _fleet_placement(prim, transforms):
    operating = prim.GetChild('Operating')
    model = operating if operating and UsdGeom.Imageable(operating).ComputeVisibility() != UsdGeom.Tokens.invisible else prim
    return transforms.GetLocalToWorldTransform(model), UsdGeom.Imageable(prim).ComputeVisibility()


def _panel_geometry(stage, path, text, kind, points):
    texture = _texture(text, kind)
    mesh = UsdGeom.Mesh.Define(stage, path)
    mesh.CreatePointsAttr([Gf.Vec3f(*point) for point in points])
    faces = len(points) // 4
    mesh.CreateFaceVertexCountsAttr([4] * faces)
    mesh.CreateFaceVertexIndicesAttr(list(range(len(points))))
    mesh.CreateSubdivisionSchemeAttr('none')
    paint = kind in PAINT_COLORS
    mesh.CreateDoubleSidedAttr(not paint)
    mesh.GetPrim().CreateAttribute('smartPort:label', Sdf.ValueTypeNames.String, custom=True).Set(text)
    UsdGeom.PrimvarsAPI(mesh).CreatePrimvar('st', Sdf.ValueTypeNames.TexCoord2fArray, 'vertex').Set(
        [(0, 0), (1, 0), (1, 1), (0, 1)] * faces)
    material = UsdShade.Material.Define(stage, path + '_Material')
    shader = UsdShade.Shader.Define(stage, path + '_Material/Surface')
    shader.CreateIdAttr('UsdPreviewSurface')
    shader.CreateInput('roughness', Sdf.ValueTypeNames.Float).Set(.65)
    shader.CreateOutput('surface', Sdf.ValueTypeNames.Token)
    material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), 'surface')
    reader = UsdShade.Shader.Define(stage, path + '_Material/Coordinates')
    reader.CreateIdAttr('UsdPrimvarReader_float2')
    reader.CreateInput('varname', Sdf.ValueTypeNames.Token).Set('st')
    reader.CreateOutput('result', Sdf.ValueTypeNames.Float2)
    rgb = UsdShade.Shader.Define(stage, path + '_Material/Texture')
    rgb.CreateIdAttr('UsdUVTexture')
    rgb.CreateInput('file', Sdf.ValueTypeNames.Asset).Set(Sdf.AssetPath(texture.as_posix()))
    rgb.CreateInput('sourceColorSpace', Sdf.ValueTypeNames.Token).Set('sRGB')
    rgb.CreateInput('st', Sdf.ValueTypeNames.Float2).ConnectToSource(reader.ConnectableAPI(), 'result')
    rgb.CreateOutput('rgb', Sdf.ValueTypeNames.Float3)
    shader.CreateInput('diffuseColor', Sdf.ValueTypeNames.Color3f).ConnectToSource(rgb.ConnectableAPI(), 'rgb')
    if paint:
        rgb.CreateOutput('a', Sdf.ValueTypeNames.Float)
        shader.CreateInput('opacity', Sdf.ValueTypeNames.Float).ConnectToSource(rgb.ConnectableAPI(), 'a')
        shader.CreateInput('opacityThreshold', Sdf.ValueTypeNames.Float).Set(.5)
    UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(material)


def _panel(stage, path, text, kind, points):
    """Publish a complete label and its material together on the live stage."""
    # Building a material graph directly in a rendered stage emits a separate
    # change for nearly every property. Keep each actor's existing time-sliced
    # refresh, but publish each finished panel in one change notification.
    drawing = Usd.Stage.CreateInMemory('equipment_label_build.usda')
    _panel_geometry(drawing, path, text, kind, points)
    source, destination = drawing.GetRootLayer(), stage.GetEditTarget().GetLayer()
    panel = Sdf.Path(path)
    material = Sdf.Path(path + '_Material')
    parent = panel.GetParentPath()
    parent_exists = bool(stage.GetPrimAtPath(parent))
    with Sdf.ChangeBlock():
        parent_spec = Sdf.CreatePrimInLayer(destination, parent)
        if not parent_exists:
            parent_spec.specifier = Sdf.SpecifierDef
        if not Sdf.CopySpec(source, panel, destination, panel):
            raise ValueError(f'无法创建设备标牌：{path}')
        if not Sdf.CopySpec(source, material, destination, material):
            raise ValueError(f'无法创建设备标牌材质：{path}')


def tractor_panels(frame, detailed):
    roof = _quad((0, -2.68, 1.064), .82, .132, roof=True)
    plate = _quad((0, -3.175 if detailed else -3.130, .383 if detailed else .46), .31, .065)
    if frame is not None:
        roof = [frame.Transform(Gf.Vec3d(*p)) for p in roof]
        plate = [frame.Transform(Gf.Vec3d(*p)) for p in plate]
    return roof, plate


def label_task_truck(truck, number, *, plate):
    """Place the live task number on the lane truck's front face or cab roof."""
    cab = truck.GetChild('RTG_Model_Lane_Truck').GetChild('white_cab_body')
    shell = next(child for child in cab.GetChildren() if child.IsA(UsdGeom.Mesh))
    low, high = UsdGeom.Mesh(shell).GetExtentAttr().Get()
    width, height, depth = high - low
    x = (low[0] + high[0]) / 2
    # The native cab is Y-up and faces +Z. Author the decal in that frame.
    if plate:
        points = _face((x, low[1] + height * .15, high[2] + .004),
                       (width * .155, 0, 0), (0, height * .045, 0))
    else:
        points = _face((x, high[1] + .008, high[2] - depth * .43),
                       (-width * .38, 0, 0), (0, 0, depth * .077))
    _panel(truck.GetStage(), str(shell.GetPath().AppendChild('LiveVehicleNumber')),
           number, 'plate' if plate else 'roof', points)


class EquipmentLabels:
    def __init__(self, stage, store=None):
        from port_registered_parking import RegisteredParking

        self.stage, self.store = stage, store or DeviceStore()
        self.live_rtg = stage.GetRootLayer().customLayerData.get('smartPort', {}).get('liveRtg')
        self.layer = Sdf.Layer.CreateAnonymous('smartport_equipment_labels.usda')
        stage.GetSessionLayer().subLayerPaths.insert(0, self.layer.identifier)
        self.registered = set()
        self.applied = {}
        self.parking = RegisteredParking(stage, self.layer, self.store)
        self.registry_reader = None
        self.registry_version = None
        self.registry_rows = ()
        self.profiles = {}

    def close(self):
        if self.registry_reader is not None:
            self.registry_reader.close()
            self.registry_reader = None
        paths = self.stage.GetSessionLayer().subLayerPaths
        if self.layer.identifier in paths:
            paths.remove(self.layer.identifier)

    def refresh(self):
        for _ in self.refresh_steps():
            pass

    def _sync_register(self):
        # Admin and parking updates can be committed by other processes. A
        # persistent SQLite reader detects them without fetching every row.
        if self.registry_reader is None:
            self.store.path.parent.mkdir(parents=True, exist_ok=True)
            self.registry_reader = sqlite3.connect(self.store.path, timeout=0.)
        try:
            version, = self.registry_reader.execute('PRAGMA data_version').fetchone()
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise
            # A writer is committing. Continue following crane positions with
            # the last complete register and pick up the change next pass.
            return False
        updated = self.registry_version != version
        if updated:
            self.registry_rows = self.store.list_devices()
        changed = self.parking.sync(self.registry_rows)
        if changed:
            self.registry_rows = self.store.list_devices()
        if updated or changed:
            self.profiles = {row['scene_id']: row for row in self.registry_rows if row['scene_id']}
        self.registry_version = version
        return changed

    def refresh_steps(self):
        """Yield between USD actors so a registry pass can span render ticks."""
        actors, found = [], {}
        for key, category, prim, record in equipment(self.stage):
            if category == 'vehicle' and attribute(prim, 'smartPort:simulated'):
                # A replay owns its temporary numbers. Do not add them to the
                # permanent mixed fleet or create duplicate parking actors.
                continue
            actors.append((key, category, prim, record))
            if key not in self.registered:
                item = dict(scene_id=key, number=key, category=category)
                if category == 'vehicle':
                    item['vehicle_type'] = vehicle_type(key, prim)
                found[key] = item
            yield
        if found:
            self.store.ensure_scene_devices(found.values())
            self.registered.update(found)
            yield
        if self._sync_register():
            actors.clear()
            for actor in equipment(self.stage):
                actors.append(actor)
                yield
        yield
        active = set()
        transforms = UsdGeom.XformCache()
        for key, category, prim, record in actors:
            yield
            if not prim or (record is not None and not record):
                continue
            profile = self.profiles.get(key)
            path = str(prim.GetPath())
            active.add(path)
            fleet_rtg = path.startswith(RTG_FLEET)
            attached = prim if fleet_rtg and key == self.live_rtg else None
            if fleet_rtg:
                operating = prim.GetChild('Operating')
                if operating and operating.GetRelationship('iecs:renderInstances'):
                    # The fleet renderer keeps this gantry anchor current on
                    # every motion tick. Let painted names inherit its pose.
                    attached = operating
            placement = _fleet_placement(prim, transforms) if fleet_rtg and not attached else None
            fields = (key, category, str(record.GetPath()) if record else '',
                      (profile['name'], profile['number'], profile['license_plate'], profile['vehicle_type']) if profile else None,
                      str(attached.GetPath()) if attached else '', placement)
            previous = self.applied.get(path)
            if previous == fields:
                continue
            if placement is not None and previous is not None and previous[:-1] == fields[:-1]:
                mount = self.stage.GetPrimAtPath(FLEET_LABELS + '/' + prim.GetName())
                if mount:
                    pose, visibility = placement
                    with Usd.EditContext(self.stage, self.layer):
                        if pose != previous[-1][0]:
                            mount.GetAttribute('xformOp:transform').Set(pose)
                        if visibility != previous[-1][1]:
                            UsdGeom.Imageable(mount).GetVisibilityAttr().Set(visibility)
                    self.applied[path] = fields
                    continue
            self._clear(path)
            if (profile or category in ('rtg', 'sts')) and not attribute(prim, 'smartPort:simulated'):
                try:
                    self._apply(prim, record, key, category, profile, placement, attached)
                except BaseException:
                    self._clear(path)
                    raise
            self.applied[path] = fields
        for path in self.applied.keys() - active:
            self._clear(path)
            del self.applied[path]
            yield

    def _clear(self, path):
        if path.startswith(RTG_FLEET) and (fleet := self.layer.GetPrimAtPath(FLEET_LABELS)):
            name = path.rsplit('/', 1)[-1]
            if name in fleet.nameChildren:
                del fleet.nameChildren[name]
        if path.startswith(RTG_FLEET) and (operating := self.layer.GetPrimAtPath(path + '/Operating')):
            if MARKER in operating.nameChildren:
                del operating.nameChildren[MARKER]
                self.layer.ScheduleRemoveIfInert(operating)
        cached = self.applied.get(path)
        for target in filter(None, (path, cached[2] if cached else '')):
            if spec := self.layer.GetPrimAtPath(target):
                if MARKER in spec.nameChildren:
                    del spec.nameChildren[MARKER]
                if spec.HasInfo('displayName'):
                    spec.ClearInfo('displayName')
                if spec.HasInfo('instanceable'):
                    spec.ClearInfo('instanceable')
                for key in ('vehicle:type', 'smartPort:registryNumber'):
                    if attr := spec.attributes.get(key):
                        spec.RemoveProperty(attr)
                self.layer.ScheduleRemoveIfInert(spec)

    def _apply(self, prim, record, key, category, profile, placement, attached):
        label = (profile['name'] or profile['number']) if profile else key
        path = str(prim.GetPath()) + '/' + MARKER
        with Usd.EditContext(self.stage, self.layer):
            prim.SetDisplayName(label)
            if record:
                record.SetDisplayName(label)
            if profile:
                prim.CreateAttribute('smartPort:registryNumber', Sdf.ValueTypeNames.String, custom=True).Set(profile['number'])
            if category == 'vehicle':
                prim.CreateAttribute('vehicle:type', Sdf.ValueTypeNames.String, custom=True).Set(profile['vehicle_type'])
                vehicle_path = str(prim.GetPath())
                parked = vehicle_path.startswith(PARKING + '/')
                if prim.GetChild('Body') and (prim.GetChild('Body').GetAttribute('xformOp:transform:aivFrame')
                                              or vehicle_path.startswith((PARKING + '/AGVFleet/', PARKING + '/AIVFleet/'))):
                    body = prim.GetChild('Body')
                    frame = UsdGeom.Xformable(body).GetLocalTransformation()
                    # Keep the number clear of the loaded front seat and beacon.
                    number_quad = [frame.Transform(Gf.Vec3d(x, 243.2, z)) for x,z in
                                   [(-878,-80), (-878,80), (-820,80), (-820,-80)]]
                    plate_quad = [frame.Transform(Gf.Vec3d(1017., y, z)) for y,z in
                                  [(77,65), (77,-65), (110,-65), (110,65)]]
                else:
                    body = prim.GetChild('Body')
                    detailed = body and body.GetChild('Components')
                    framed = parked or (body and body.GetAttribute('xformOp:transform:parkingFrame'))
                    frame = UsdGeom.Xformable(body).GetLocalTransformation() if framed else None
                    number_quad, plate_quad = tractor_panels(frame, detailed)
                number = profile['number']
                badge = number if label == number else f'{number}\n{label}'
                external = profile['vehicle_type'] == 'external_truck'
                if not external:
                    _panel(self.stage, path + '/VehicleNumber', badge, 'roof', number_quad)
                if profile['license_plate'] or external:
                    _panel(self.stage, path + '/LicensePlate', profile['license_plate'] or number, 'plate', plate_quad)
            elif category == 'rtg':
                gauge = None
                if attached:
                    if attached == prim:
                        prim.SetInstanceable(False)
                    path = str(attached.GetPath()) + '/' + MARKER
                    gauge = attribute(record, 'smartPort:wheelGaugeM')
                elif placement is not None:
                    # Separate the editable decals from the shared CAD prototype.
                    pose, visibility = placement
                    path = FLEET_LABELS + '/' + prim.GetName()
                    mount = UsdGeom.Xform.Define(self.stage, path)
                    mount.MakeMatrixXform().Set(pose)
                    mount.SetResetXformStack(True)
                    mount.CreateVisibilityAttr().Set(visibility)
                    mount.GetPrim().CreateRelationship('smartPort:geometry', custom=True).SetTargets([prim.GetPath()])
                    gauge = attribute(record, 'smartPort:wheelGaugeM')
                _panel(self.stage, path + '/GirderNames', label, 'light_letters', _rtg_girder_faces(prim, gauge))
            elif category == 'sts':
                frame, rear = _sts_faces()
                _panel(self.stage, path + '/FrameName', label, 'light_letters', frame)
                _panel(self.stage, path + '/RearName', label, 'dark_letters', rear)
