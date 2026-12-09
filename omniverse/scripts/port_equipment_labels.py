"""Apply equipment register names and number plates to the live USD stage."""
import hashlib
import os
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
                    number = attribute(prim, 'vehicle:number') or prim.GetName()
                    fallback = f'WQ-ITT-{number[1:].lstrip("0").zfill(2)}' if group == 'TruckFleet' else number.replace('AGV', 'AIV')
                    yield attribute(prim, 'smartPort:deviceId') or fallback, 'vehicle', prim, None


def vehicle_type(device_id, prim):
    return attribute(prim, 'vehicle:type') or (
        'aiv' if device_id.startswith('AIV') else 'external_truck' if device_id.startswith('EXT') else 'internal_truck')


def _texture(value, kind):
    from PIL import Image, ImageDraw, ImageFont

    name = hashlib.sha256((kind + '\n' + value).encode()).hexdigest()[:24] + '.png'
    TEXTURES.mkdir(parents=True, exist_ok=True)
    path = TEXTURES / name
    if path.is_file():
        return path
    fonts = ('C:/Windows/Fonts/msyh.ttc', 'C:/Windows/Fonts/simhei.ttf',
             '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf')
    font_path = next((font for font in fonts if Path(font).is_file()), None)
    paint = kind in PAINT_COLORS
    width, height = (640, 144) if paint else (512, 128) if kind == 'plate' else (768, 128)
    if paint:
        from PIL import ImageColor

        foreground = PAINT_COLORS[kind]
        image = Image.new('RGBA', (width, height), (*ImageColor.getrgb(foreground), 0))
    else:
        background, foreground = {'plate': ('#135c99', '#ffffff'), 'roof': ('#faedbe', '#17232b')}[kind]
        image = Image.new('RGB', (width, height), background)
    draw = ImageDraw.Draw(image)
    if not paint:
        draw.rounded_rectangle((6, 6, width - 7, height - 7), radius=12, outline=foreground, width=4)
    size = 128 if paint else 88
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
    # Roof text reads from the cab front (-Y), with the quad facing up.
    bottom, top = ((y - height / 2, z), (y + height / 2, z)) if roof else (
        (y, z - height / 2), (y, z + height / 2))
    return [(left, *bottom), (right, *bottom), (right, *top), (left, *top)]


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


def _panel(stage, path, text, kind, points):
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
                       (width * .17, 0, 0), (0, height * .045, 0))
    else:
        points = _face((x, high[1] + .008, high[2] - depth * .43),
                       (width * .38, 0, 0), (0, 0, -depth * .095))
    _panel(truck.GetStage(), str(shell.GetPath().AppendChild('LiveVehicleNumber')),
           number, 'plate' if plate else 'dark_letters', points)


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

    def close(self):
        paths = self.stage.GetSessionLayer().subLayerPaths
        if self.layer.identifier in paths:
            paths.remove(self.layer.identifier)

    def refresh(self):
        actors = list(equipment(self.stage))
        found = {key: dict(scene_id=key, number=key, category=category,
                           **({'vehicle_type': vehicle_type(key, prim)} if category == 'vehicle' else {}))
                 for key, category, prim, _ in actors if key not in self.registered}
        if found:
            self.store.ensure_scene_devices(found.values())
            self.registered.update(found)
        rows = self.store.list_devices()
        if self.parking.sync(rows):
            actors = list(equipment(self.stage))
            rows = self.store.list_devices()
        profiles = {item['scene_id']: item for item in rows if item['scene_id']}
        active = {str(prim.GetPath()) for _, _, prim, _ in actors}
        transforms = UsdGeom.XformCache()
        for path in self.applied.keys() - active:
            self._clear(path)
            del self.applied[path]
        for key, category, prim, record in actors:
            profile = profiles.get(key)
            path = str(prim.GetPath())
            fleet_rtg = path.startswith(RTG_FLEET)
            attached = fleet_rtg and key == self.live_rtg
            placement = _fleet_placement(prim, transforms) if fleet_rtg and not attached else None
            fields = (key, category, str(record.GetPath()) if record else '',
                      (profile['name'], profile['number'], profile['license_plate'], profile['vehicle_type']) if profile else None,
                      placement)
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

    def _clear(self, path):
        if path.startswith(RTG_FLEET) and (fleet := self.layer.GetPrimAtPath(FLEET_LABELS)):
            name = path.rsplit('/', 1)[-1]
            if name in fleet.nameChildren:
                del fleet.nameChildren[name]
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
            if category == 'vehicle':
                prim.CreateAttribute('vehicle:type', Sdf.ValueTypeNames.String, custom=True).Set(profile['vehicle_type'])
                prim.CreateAttribute('smartPort:registryNumber', Sdf.ValueTypeNames.String, custom=True).Set(profile['number'])
                vehicle_path = str(prim.GetPath())
                parked = vehicle_path.startswith(PARKING + '/')
                if vehicle_path.startswith((PARKING + '/AGVFleet/', PARKING + '/AIVFleet/')):
                    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render']).ComputeUntransformedBound(prim).ComputeAlignedRange()
                    front = bounds.GetMin()[1]
                    roof = bounds.GetMax()[2]
                    number_quad = _quad((0, front + 1.02, roof + .025), 1.35, .38, roof=True)
                    plate_quad = _quad((0, front - .016, .62), .88, .20)
                else:
                    number_quad = _quad((0, -2.68, 1.071), .88, .40, roof=True)
                    plate_quad = _quad((0, -3.130, .46), .572, .143)
                    if parked:
                        frame = UsdGeom.Xformable(prim.GetChild('Body')).GetLocalTransformation()
                        number_quad = [frame.Transform(Gf.Vec3d(*point)) for point in number_quad]
                        plate_quad = [frame.Transform(Gf.Vec3d(*point)) for point in plate_quad]
                number = profile['number']
                badge = number if label == number else f'{number}\n{label}'
                _panel(self.stage, path + '/VehicleNumber', badge, 'roof', number_quad)
                if profile['license_plate']:
                    _panel(self.stage, path + '/LicensePlate', profile['license_plate'], 'plate', plate_quad)
            elif category == 'rtg':
                gauge = None
                if attached:
                    # Use the same inherited gantry transform every render tick.
                    # Other yard rigs retain shared instances and separate decals.
                    prim.SetInstanceable(False)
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
