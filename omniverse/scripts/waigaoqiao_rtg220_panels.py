"""Floating PLC message panels around the surveyed 4C CAD crane."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

from rtg_billboard_utils import active_viewport_camera_position, camera_facing_rotate_xyz_from_camera
from rtg_twin_state_receiver import (
    _render_floating_runinfo_bitmap,
    _render_task_info_panel_bitmap,
    _render_work_mode_indicator_bitmap,
    _runinfo_level_key,
    _runinfo_message_text,
    _runinfo_should_be_visible,
    _runinfo_time_text,
    _task_panel_content_key,
    _task_work_type,
    author_textured_billboard,
)
from waigaoqiao_rtg220_live import DEVICE, RIG
from waigaoqiao_rtg220_tasks import task_bays


PANEL_ROOT = '/World/RTG220LivePanels'
TEXTURE_ATTR = 'smartPort:panelTexture'
TEXT_PANELS = {
    'RunInfo': (13.6, 4.),
    'Task': (12.6, 8.2),
}


class RTG220LivePanels:
    def __init__(self, stage):
        self.stage = stage
        self.layer = Sdf.Layer.CreateAnonymous('waisi_rtg220_panels.usda')
        self.images = TemporaryDirectory(prefix='smartport-rtg220-panels-')
        self.renderer = ThreadPoolExecutor(max_workers=1, thread_name_prefix='rtg220-panel')
        self.pending = {}
        self.failed_keys = {}
        self.panels = {}
        self.keys = {}
        self.labels = {}
        self.transforms = {}
        self.revision = 0
        self.root = None
        self.closed = False

    def sync(self, work_mode, sample):
        if self.closed:
            return
        if work_mode['age_seconds'] is None:
            if self.root:
                with Usd.EditContext(self.stage, self.layer):
                    root = UsdGeom.Imageable(self.root)
                    if root.GetVisibilityAttr().Get() != 'invisible':
                        root.MakeInvisible()
                    for name in tuple(self.labels.keys() | self.pending.keys()):
                        self._hide(name)
            return
        if self.root is None:
            self.stage.GetSessionLayer().subLayerPaths.insert(0, self.layer.identifier)
            with Usd.EditContext(self.stage, self.layer):
                self.root = UsdGeom.Xform.Define(self.stage, PANEL_ROOT).GetPrim()
            rig = self.stage.GetPrimAtPath(RIG)
            bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render']).ComputeWorldBound(rig)
            self.roof_z = bounds.ComputeAlignedRange().GetMax()[2]

        stale = work_mode['state'] == 'stale'
        code = work_mode['workMode'] if work_mode['is_current'] else 0
        mode = '数据过期' if stale else work_mode['label']
        with Usd.EditContext(self.stage, self.layer):
            if UsdGeom.Imageable(self.root).GetVisibilityAttr().Get() == 'invisible':
                UsdGeom.Imageable(self.root).MakeVisible()
            self._panel('WorkMode', (4.8, 4.8), (code, mode), f'{DEVICE} · {mode}',
                        lambda path: _render_work_mode_indicator_bitmap(code, path, device_name=DEVICE, label=mode))
            if stale:
                self._hide('RunInfo')
                self._hide('Task')
            else:
                self._sync_messages(sample)
            self._position_panels()

    def _sync_messages(self, sample):
        task = sample.get('task')
        task = task if isinstance(task, dict) else {}
        raw_info = sample.get('runinfo')
        message = _runinfo_message_text(raw_info)
        if message and _runinfo_should_be_visible(task, raw_info):
            clock = _runinfo_time_text(raw_info) if isinstance(raw_info, dict) else None
            level = _runinfo_level_key(raw_info)
            self._panel('RunInfo', TEXT_PANELS['RunInfo'], (message, clock, level), message,
                        lambda path: _render_floating_runinfo_bitmap(message, path, clock, level, high_contrast=True))
        else:
            self._hide('RunInfo')

        task_id = str(task.get('taskId') or '').strip()
        if task_id:
            bay, _ = task_bays(task, _task_work_type(task))
            bay_label = f'{bay.area}/{bay.number:03d}' if bay else None
            key = (*_task_panel_content_key(task), bay_label)
            self._panel('Task', TEXT_PANELS['Task'], key, f'作业信息 · {task_id}',
                        lambda path: _render_task_info_panel_bitmap(task, path, bay_label=bay_label, high_contrast=True))
        else:
            self._hide('Task')

    def _panel(self, name, dimensions, key, label, render):
        pending = self.pending.get(name)
        if pending:
            pending_key, image, future = pending
            if future.done():
                del self.pending[name]
                if pending_key == key and key != self.keys.get(name):
                    try:
                        if not future.result():
                            raise RuntimeError('未生成图片')
                    except Exception as error:
                        self.failed_keys[name] = key
                        self._discard_image(image)
                        raise RuntimeError(f'无法生成 RTG_220 面板 {name}') from error
                    self._publish(name, dimensions, key, label, image)
                else:
                    self._discard_image(image)

        if key == self.keys.get(name):
            if name not in self.labels:
                UsdGeom.Imageable(self.panels[name][0]).MakeVisible()
            self.labels[name] = label
        elif name not in self.pending and key != self.failed_keys.get(name):
            # Only bitmap rendering runs here. USD authoring stays on Kit's update thread.
            self.failed_keys.pop(name, None)
            self.revision += 1
            image = Path(self.images.name) / f'{name}-{self.revision}.png'
            self.pending[name] = (key, image, self.renderer.submit(render, image))

    def _publish(self, name, dimensions, key, label, image):
        path = f'{PANEL_ROOT}/{name}'
        material_path = path + '/Material'
        if name not in self.panels:
            xform = UsdGeom.Xform.Define(self.stage, path)
            self.panels[name] = (xform.GetPrim(), xform.AddTranslateOp(), xform.AddRotateXYZOp())
            author_textured_billboard(self.stage, path + '/Face', material_path, image,
                                     *dimensions, texture_attribute=TEXTURE_ATTR, unlit=name in TEXT_PANELS)
        else:
            asset = Sdf.AssetPath(str(image))
            shader = UsdShade.Shader.Get(self.stage, material_path + '/Texture')
            shader.GetInput('file').Set(asset)
            self.stage.GetPrimAtPath(path + '/Face').GetAttribute(TEXTURE_ATTR).Set(asset)
        self.panels[name][0].CreateAttribute('smartPort:label', Sdf.ValueTypeNames.String, custom=True).Set(label)
        self.keys[name] = key

    @staticmethod
    def _discard_image(image):
        try:
            image.unlink(missing_ok=True)
        except OSError:
            # The temporary directory still owns the file and is cleaned at close.
            pass

    def _hide(self, name):
        pending = self.pending.get(name)
        if pending:
            _, image, future = pending
            if future.done():
                del self.pending[name]
                self._discard_image(image)
        if name in self.panels:
            imageable = UsdGeom.Imageable(self.panels[name][0])
            if imageable.GetVisibilityAttr().Get() != UsdGeom.Tokens.invisible:
                imageable.MakeInvisible()
        self.labels.pop(name, None)

    def _position_panels(self):
        rig = self.stage.GetPrimAtPath(RIG)
        track = UsdGeom.XformCache().GetLocalToWorldTransform(rig).ExtractTranslation()
        roof = Gf.Vec3d(track[0], track[1], self.roof_z)
        eye = active_viewport_camera_position(self.stage)
        right = Gf.Cross(Gf.Vec3d.ZAxis(), eye - roof) if eye is not None else Gf.Vec3d.XAxis()
        right = right.GetNormalized() if right.GetLength() > .001 else Gf.Vec3d.XAxis()
        for name, side, height in (('WorkMode', -16., -1.5), ('RunInfo', 0., 6.0), ('Task', 19.4, -1.0)):
            if name not in self.labels:
                continue
            position = roof + right * side + Gf.Vec3d(0., 0., height)
            rotation = camera_facing_rotate_xyz_from_camera(position, eye, (0., 0., 0.))
            transform = tuple(round(value, 3) for value in (*position, *rotation))
            if transform != self.transforms.get(name):
                _, translate, rotate = self.panels[name]
                translate.Set(position)
                rotate.Set(Gf.Vec3f(*rotation))
                self.transforms[name] = transform

    def close(self):
        if self.closed:
            return
        self.closed = True
        layers = self.stage.GetSessionLayer().subLayerPaths
        if self.layer.identifier in layers:
            layers.remove(self.layer.identifier)
        self.renderer.shutdown(wait=False, cancel_futures=True)
        active = next((future for _, _, future in self.pending.values() if not future.done()), None)
        if active is None:
            self.images.cleanup()
        else:
            images = self.images
            active.add_done_callback(lambda _: images.cleanup())
        self.pending.clear()
