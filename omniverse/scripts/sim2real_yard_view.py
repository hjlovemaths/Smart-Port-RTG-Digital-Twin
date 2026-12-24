"""Private Omniverse yard cameras and normalized viewport picking coordinates."""

from pxr import Gf, Sdf, Usd, UsdGeom

from sim2real_stage_motion import SCENES
from sim2real_stream_view import Sim2RealStreamView
from sim2real_yard_cloud import OFFSETS, sample_cloud
from sim2real_yard_corners import CornerDetector
from sim2real_yard_data import catalog, scan
from sim2real_yard_height import height_challenge, height_report


UP = Gf.Vec3d.ZAxis()
ASPECT = 16 / 9
GROUND_WIDTH = 8.5


def overview(devices):
    # Rotate the orthogonal ENU survey grid into four vertical columns of RTGs.
    right = Gf.Vec3d(.847, -.531, 0).GetNormalized()
    up = Gf.Cross(UP, right)
    anchors = [Gf.Vec3d(*device['position']) + UP * 20 for device in devices]
    xs, ys = ([Gf.Dot(v, unit) for v in anchors] for unit in (right, up))
    center = right * ((max(xs) + min(xs)) / 2) + up * ((max(ys) + min(ys)) / 2) + UP * 20
    span = max(90, max(xs) - min(xs) + 100, (max(ys) - min(ys) + 62) * ASPECT)
    eye = center + span * UP
    view = Gf.Matrix4d(1).SetLookAt(eye, center, up)
    for device, anchor in zip(devices, anchors):
        x, y, z = view.Transform(anchor)
        device.update(u=.5 - x / z, v=.5 + y / z * ASPECT)
    return view, 36.


def camera_pose(data, camera):
    if camera == 'follow':
        along = Gf.Vec3d(*data['axis'], 0)
        across = Gf.Cross(UP, along)
        base = Gf.Vec3d(*data['position'])
        eye = base + along * 37 + across * 16 + UP * 29
        return Gf.Matrix4d(1).SetLookAt(eye, base + UP * 9, UP), 25.
    # C1 rear-right and C2 front-left. The CAD bodies point down with
    # opposite rolls. Use the front face as the simulated optical centre.
    travel = Gf.Vec3d(*data['rigAxis'], 0)
    span = Gf.Cross(travel, UP)
    dx, dy, dz = OFFSETS['C2' if camera == 'front' else 'C1']
    eye = Gf.Vec3d(*data['trolley']) + dx * span + dy * travel + (dz - .080) * UP
    return Gf.Matrix4d(1).SetLookAt(eye, eye - UP, -span if camera == 'front' else span), 13.


def corner_view(data, readings, requested):
    """Frame a surveyed slot without moving the trolley or the port camera."""
    slots = {f"{bay['bay']}/{row['row']}": row for bay in data['bays'] for row in bay['rows']}
    if requested not in slots:
        def rank(item):
            return (item['status'] not in ('ok', 'offset'), item['status'] == 'occupied',
                    item['bay'] != data['bay'], item['row'])
        best = min(readings, key=rank)
        requested = f"{best['bay']}/{best['row']}"
    # Look straight down. Along-bay is screen right, across-row is screen down.
    # Fly just over an occupied roof and withhold any ground measurement.
    target = Gf.Vec3d(*slots[requested]['position'])
    eye = target + UP * 4.
    up = Gf.Cross(UP, Gf.Vec3d(*data['axis'], 0))
    return requested, Gf.Matrix4d(1).SetLookAt(eye, target, up), 36. * 4. / GROUND_WIDTH


class YardView(Sim2RealStreamView):
    def __init__(self, source):
        private = source.GetRootLayer().customLayerData.get('sim2realOnly', False)
        self._source = None if private else source
        self._layer = None
        self._selection = self._subscription = None
        self._draws = 0
        self._corners = CornerDetector()
        super().__init__((1280, 720), 15, use_port_context=not private)

    def _open_scene(self):
        if self._owns_context:
            root = Sdf.Layer.FindOrOpen(str(SCENES / 'sim2real_yard.usda'))
            session = Sdf.Layer.CreateAnonymous('sim2real_yard_session.usda')
            self._source = Usd.Stage.Open(root, session)
            self._source.SetEditTarget(session)
        if not self._source.GetPrimAtPath('/World/PortMapData'):
            raise ValueError('请先在 Omniverse 打开外四码头堆场场景。')
        self.stage = self._source
        self._layer = Sdf.Layer.CreateAnonymous('yard_camera.usda')
        self.stage.GetSessionLayer().subLayerPaths.insert(0, self._layer.identifier)
        with Usd.EditContext(self.stage, self._layer):
            self._lens = UsdGeom.Camera.Define(self.stage, '/World/' + self._texture_name)
            self._pose = self._lens.AddTransformOp()
            self._lens.CreateHorizontalApertureAttr(36.)
            self._lens.CreateVerticalApertureAttr(36. / ASPECT)
            self._lens.CreateClippingRangeAttr(Gf.Vec2f(.1, 4000))

    def sample(self, device, camera, task='scan', slot=None):
        if not device:
            devices = catalog(self._source)
            view, focal = overview(devices)
            result = {'devices': devices}
        else:
            data = scan(self._source, device)
            view, focal = camera_pose(data, camera)
            if task == 'challenge':
                result = height_challenge(data)
            else:
                result = {'scan': data, 'cloud': sample_cloud(data)}
                if task == 'corners':
                    result['corners'] = self._corners.sample(self._source, data)
                    focus, view, focal = corner_view(data, result['corners'], slot)
                    result.update(cornerFocus=focus, groundWidth=GROUND_WIDTH)
                else:
                    result['cameras'] = {name: list(camera_pose(data, mode)[0].GetInverse().ExtractTranslation())
                                         for name, mode in (('C1', 'rear'), ('C2', 'front'))}
                    if task == 'height':
                        result['height'] = height_report(data, result['cloud'])
                result['projection'] = {'matrix': [list(row) for row in view], 'focal': focal}
        selection = (device, camera, task, result.get('cornerFocus'), result.get('scan', {}).get('area'))
        pose = view.GetInverse()
        with Usd.EditContext(self.stage, self._layer):
            if self._selection != selection:
                self._selection = selection
                self._camera = self._requested_camera = camera
                self._lens.CreateFocalLengthAttr().Set(focal)
                self._draws = 0
                self._sample = None
                self._settling = True
            if self._pose.Get() != pose:
                self._pose.Set(pose)
        return result

    def _drawn(self, _event):
        self._draws += 1

    def _capture_due(self, now):
        if self._subscription is None:
            from carb.eventdispatcher import get_eventdispatcher
            from omni.kit.hydra_texture import GLOBAL_EVENT_DRAWABLE_CHANGED

            self._subscription = get_eventdispatcher().observe_event(
                observer_name=self._texture_name, event_name=GLOBAL_EVENT_DRAWABLE_CHANGED,
                filter=self._texture.get_event_key(), on_event=self._drawn)
        if self._settling:
            # Drain an outgoing readback/encode before accepting this camera.
            self._sample = None
            if self._draws < 4:
                return False
            self._settling = False
        return super()._capture_due(now)

    def close(self):
        self._subscription = None
        super().close()

    def _release_scene(self):
        if self._layer and self._source:
            session = self._source.GetSessionLayer()
            # Hydra can author camera overrides in the session itself.
            # This randomly named camera belongs only to this render product.
            path = '/World/' + self._texture_name
            with Usd.EditContext(self._source, session):
                if session.GetPrimAtPath(path):
                    self._source.RemovePrim(path)
            if self._layer.identifier in session.subLayerPaths:
                session.subLayerPaths.remove(self._layer.identifier)
        self._layer = self._source = None
