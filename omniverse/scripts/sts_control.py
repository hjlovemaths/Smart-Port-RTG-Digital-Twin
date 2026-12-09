"""Four-axis visual STS control for the composed smart-port stage.

Gantry is world-Y displacement from home. Trolley and hoist are authored local
axis coordinates; the composed gantry scale maps them to world displacement.
Boom angle is the local luffing angle from horizontal. This is kinematic
visual control, not a load-bearing physics/PLC model.
"""
from __future__ import annotations

import builtins
import math
import importlib.util
import traceback
from pathlib import Path
from pxr import Gf, Sdf, Usd, UsdGeom, Vt
from usd_motion_properties import attribute_spec

ROOT = '/World/STSControls'
PIVOT = Gf.Vec3d(0, 0.94, 9.36)
INITIAL = dict(gantry=0.0, trolley=1.62, hoist=2.78, boom=0.0)
LIMITS = dict(trolley=(-10.0, 17.0), hoist=(0.30, 8.0), boom=(0.0, 80.0))
SPEEDS = dict(gantry=1.0, trolley=0.8, hoist=0.6, boom=4.0)
SPREADER_40FT_HALF_SPAN = 1.05
SPREADER_20FT_END_DELTA = 0.60
SPREADER_CENTER_Y = -0.70
SPREADER_ROPE_Z = 4.24
# These two pivot-cover details belong to the fixed portal in the source asset.
# They are visually hidden while the boom is raised so they do not protrude
# through the luffing boom silhouette.
LUFFING_HIDE_TAGS = ('blue_outer_pivot_ring', 'large_round_pivot_cover')


def load_unload_task_class():
    """Load the sibling task even when Kit executes this script by file path."""
    path = Path(__file__).resolve().with_name('sts_unload_task.py')
    if not path.is_file():
        raise FileNotFoundError(f'Unload task script missing: {path}')
    spec = importlib.util.spec_from_file_location('_sts_unload_task_runtime', path)
    if spec is None or spec.loader is None:
        raise ImportError(f'Cannot load unload task: {path}')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.UnloadTask


def load_double20_roundtrip_task_class():
    """Load the paired-20 ft round-trip task from the sibling script."""
    path = Path(__file__).resolve().with_name('sts_double20_roundtrip_task.py')
    if not path.is_file():
        raise FileNotFoundError(f'Double20 task script missing: {path}')
    spec = importlib.util.spec_from_file_location('_sts_double20_roundtrip_runtime', path)
    if spec is None or spec.loader is None:
        raise ImportError(f'Cannot load double20 task: {path}')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.Double20RoundTripTask


def _translate(v):
    return Gf.Matrix4d(1).SetTranslate(Gf.Vec3d(*v))


def boom_matrix(angle, pivot=PIVOT):
    return (_translate(-pivot) *
            Gf.Matrix4d(1).SetRotate(Gf.Rotation(Gf.Vec3d(1, 0, 0), -angle)) *
            _translate(pivot))


def rope_endpoints(trolley, hoist, spreader_size_ft=40, upper_offset=None):
    dy = INITIAL['trolley'] - trolley
    dz = hoist - INITIAL['hoist']
    # Fixed upper headblock; only the lower spreader end beams telescope.
    offset = Gf.Vec3d(0) if upper_offset is None else Gf.Vec3d(upper_offset)
    lower_offset = Gf.Vec3d(offset[0], offset[1], 0)
    return [(Gf.Vec3d(x, y+dy, 9.82) + offset,
             Gf.Vec3d(x, y+dy, SPREADER_ROPE_Z+dz) + lower_offset)
            for x in (-0.26, 0.26) for y in (-0.92, -0.48)]


def cylinder_matrix(start, end, radius):
    direction = end - start
    length = direction.GetLength()
    if length <= 1e-8:
        raise ValueError('Zero-length STS cable')
    return (Gf.Matrix4d(1).SetScale(Gf.Vec3d(radius, radius, length)) *
            Gf.Matrix4d(1).SetRotate(Gf.Rotation(Gf.Vec3d(0, 0, 1), direction / length)) *
            _translate((start + end) * 0.5))


def stay_endpoints(angle, width_scale=1.0, width_anchor=0.94, upper_offset=None, tower_offset=None, boom_scale=1.0):
    """Stay attachments follow the fixed portal, not the moving front boom."""
    def rear_y(y):
        return width_anchor + (y - width_anchor) * width_scale
    top = Gf.Vec3d(0, rear_y(4.06), 13.94)
    if tower_offset is not None:
        top += Gf.Vec3d(tower_offset)
    offset = Gf.Vec3d(0) if upper_offset is None else Gf.Vec3d(upper_offset)
    front_transform = boom_matrix(angle)
    result = []
    for y in (-16.38, 12.38):
        for x in (-2.05, 2.05):
            end = Gf.Vec3d(x, y, 9.86)
            if y < 0:
                end[1] = PIVOT[1] + (end[1] - PIVOT[1]) * boom_scale
                end = front_transform.Transform(end)
            else:
                end[1] = rear_y(y)
            result.append((top + offset, end + offset))
    return result


class STSController:
    def __init__(self, stage, crane='STS_04', *, attach=True):
        self.stage = stage
        self.path = f'{ROOT}/{crane}'
        prim = stage.GetPrimAtPath(self.path)
        if not prim:
            raise ValueError(f'Controlled crane missing: {self.path}. Load sts_controls.usda first.')
        self.limits = dict(LIMITS, gantry=(prim.GetAttribute('sts:gantryMin').Get(),
                                        prim.GetAttribute('sts:gantryMax').Get()))
        end_delta = prim.GetAttribute('sts:spreader20EndDelta').Get()
        self.spreader_end_delta = SPREADER_20FT_END_DELTA if end_delta is None else end_delta
        self.boom_scale = prim.GetAttribute('sts:boomLengthScale').Get() or 1.0
        self.limits['trolley'] = (LIMITS['trolley'][0], LIMITS['trolley'][1] + 17.32 * (self.boom_scale - 1))
        self.fixed_width_scale = prim.GetAttribute('sts:fixedWidthScale').Get() or 1.0
        anchor = prim.GetAttribute('sts:fixedWidthAnchor').Get()
        self.fixed_width_anchor = 0.94 if anchor is None else anchor
        offset = prim.GetAttribute('sts:upperOffset').Get()
        self.upper_offset = Gf.Vec3d(0) if offset is None else Gf.Vec3d(offset)
        tower_offset = prim.GetAttribute('sts:towerOffset').Get()
        self.tower_offset = Gf.Vec3d(0) if tower_offset is None else Gf.Vec3d(tower_offset)
        self.boom_pivot = PIVOT + self.upper_offset
        self.park_hoist = 7.7 + self.upper_offset[2]
        self.luffing_min_hoist = 7.5 + self.upper_offset[2]
        self.limits['hoist'] = (LIMITS['hoist'][0], LIMITS['hoist'][1] + self.upper_offset[2])
        self.layer = Sdf.Layer.CreateAnonymous(f'{crane}_motion.usda')
        self.state = dict(INITIAL)
        self.raised_home = prim.GetAttribute("sts:raisedHomeOffset").Get() or 0.0
        self.state["hoist"] += self.raised_home
        self.targets = dict(self.state)
        self.spreader_size_ft = 40
        self.stopped = False
        self.closed = False
        self._ops = {}
        self._luffing_visibility = []
        session = stage.GetSessionLayer()
        try:
            self._prepare_motion_layer()
            self._apply()
            # Publish the whole controller at once instead of recomposing the
            # rendered stage as every cable and transform is initialized.
            if attach:
                session.subLayerPaths.insert(0, self.layer.identifier)
        except Exception:
            self.close()
            raise

    def _prepare_motion_layer(self):
        control_name = 'xformOp:transform:stsControl'
        for name in ('Gantry', 'Gantry/Boom', 'Gantry/Trolley', 'Gantry/Trolley/Hoist',
                     'Gantry/Trolley/Hoist/STS_SpreaderEndFront',
                     'Gantry/Trolley/Hoist/STS_SpreaderEndRear'):
            xf = UsdGeom.Xformable(self.stage.GetPrimAtPath(f'{self.path}/{name}'))
            if not xf:
                raise ValueError(f'Missing STS axis: {name}')
            path = xf.GetPath()
            original = (op.GetOpName() for op in xf.GetOrderedXformOps())
            # The motion transform precedes the original ops. Reuse the same
            # name if another controller already has a weaker session opinion.
            order = ['!resetXformStack!'] if xf.GetResetXformStack() else []
            order.extend((control_name, *(name for name in original if name != control_name)))
            attribute_spec(self.layer, path.AppendProperty('xformOpOrder'), Sdf.ValueTypeNames.TokenArray,
                           Sdf.VariabilityUniform).default = Vt.TokenArray(order)
            self._ops[name] = attribute_spec(self.layer, path.AppendProperty(control_name), Sdf.ValueTypeNames.Matrix4d)

        fixed = self.stage.GetPrimAtPath(f'{self.path}/Gantry/Fixed')
        for prim in Usd.PrimRange(fixed):
            if any(tag in prim.GetName().lower() for tag in LUFFING_HIDE_TAGS) and UsdGeom.Imageable(prim):
                path = prim.GetPath().AppendProperty('visibility')
                self._luffing_visibility.append(attribute_spec(self.layer, path, Sdf.ValueTypeNames.Token))

        group_path = Sdf.Path(f'{self.path}/Gantry/DynamicCables')
        group = Sdf.CreatePrimInLayer(self.layer, group_path)
        group.specifier, group.typeName = Sdf.SpecifierDef, 'Xform'
        for i in range(8):
            path = group_path.AppendChild(f'Cable_{i}')
            cable = Sdf.CreatePrimInLayer(self.layer, path)
            cable.specifier, cable.typeName = Sdf.SpecifierDef, 'Cylinder'
            attribute_spec(self.layer, path.AppendProperty('axis'), Sdf.ValueTypeNames.Token,
                           Sdf.VariabilityUniform).default = 'Z'
            attribute_spec(self.layer, path.AppendProperty('radius'), Sdf.ValueTypeNames.Double).default = 1.0
            attribute_spec(self.layer, path.AppendProperty('height'), Sdf.ValueTypeNames.Double).default = 1.0
            attribute_spec(self.layer, path.AppendProperty('primvars:displayColor'),
                           Sdf.ValueTypeNames.Color3fArray).default = Vt.Vec3fArray([Gf.Vec3f(0.025)])
            attribute_spec(self.layer, path.AppendProperty('xformOpOrder'), Sdf.ValueTypeNames.TokenArray,
                           Sdf.VariabilityUniform).default = Vt.TokenArray(['xformOp:transform'])
            self._ops[f'cable{i}'] = attribute_spec(self.layer, path.AppendProperty('xformOp:transform'),
                                                    Sdf.ValueTypeNames.Matrix4d)

    def _check_transfer_owner(self):
        import builtins
        task=getattr(builtins,'_smartport_ship_transfer_task',None)
        if task and not task.closed and task.stage==self.stage and task.c.path==self.path and not getattr(task,'_commanding',False):
            raise ValueError('船到堆场演示持有岸桥，请先复位演示')

    def command(self, **values):
        self._check_transfer_owner()
        if self.closed:
            raise RuntimeError('STS controller is closed')
        if self.stopped:
            raise ValueError('Emergency stop active. Press Resume first.')
        target = dict(self.targets)
        for axis, value in values.items():
            if axis not in self.limits:
                raise ValueError(f'Unknown STS axis: {axis}')
            value = float(value)
            lo, hi = self.limits[axis]
            if not math.isfinite(value) or not lo <= value <= hi:
                raise ValueError(f'{axis}: enter {lo:.2f} to {hi:.2f}')
            target[axis] = value
        # Require the actual and commanded trolley/hoist poses to be parked.
        # A simultaneous park+raise command cannot bypass the interlock.
        if max(self.state['boom'], target['boom']) > 0.01:
            if any(p['trolley'] > -6.0 or p['hoist'] < self.luffing_min_hoist for p in (self.state, target)):
                raise ValueError(f'Boom interlock: trolley <= -6.0 m and hoist >= {self.luffing_min_hoist:.2f} m required.')
        self.targets = target

    def set_spreader_size(self, size_ft):
        self._check_transfer_owner()
        if self.closed:
            raise RuntimeError('STS controller is closed')
        if self.stopped:
            raise ValueError('Emergency stop active. Press Resume first.')
        size_ft = int(size_ft)
        if size_ft not in (20, 40):
            raise ValueError('Spreader size must be 20 or 40 ft')
        self.spreader_size_ft = size_ft
        self._apply()

    def tick(self, dt):
        if self.closed or self.stopped:
            return
        dt = float(dt)
        if not math.isfinite(dt) or dt <= 0:
            return
        dt = min(dt, 0.1)
        previous = dict(self.state)
        for axis, target in self.targets.items():
            delta = target - self.state[axis]
            self.state[axis] += math.copysign(min(abs(delta), SPEEDS[axis]*dt), delta)
        if self.state != previous:
            self._apply(previous)

    def stop(self):
        self.targets = dict(self.state)
        self.stopped = True

    def resume(self):
        self.stopped = False

    def hold(self):
        self.targets = dict(self.state)

    def _apply(self, previous=None):
        s = self.state
        full = previous is None
        gantry_changed = full or s['gantry'] != previous['gantry']
        boom_changed = full or s['boom'] != previous['boom']
        trolley_changed = full or s['trolley'] != previous['trolley']
        hoist_changed = full or s['hoist'] != previous['hoist']
        with Sdf.ChangeBlock():
            covers_hidden = s['boom'] > 0.01
            if full or covers_hidden != (previous['boom'] > 0.01):
                visibility = UsdGeom.Tokens.invisible if covers_hidden else UsdGeom.Tokens.visible
                for spec in self._luffing_visibility:
                    spec.default = visibility
            if gantry_changed:
                # Root is rotated -90 degrees: local -X equals world +Y.
                self._ops['Gantry'].default = _translate((-s['gantry'], 0, 0))
            if boom_changed:
                self._ops['Gantry/Boom'].default = boom_matrix(s['boom'], self.boom_pivot)
            if trolley_changed:
                self._ops['Gantry/Trolley'].default = _translate((0, INITIAL['trolley']-s['trolley'], 0))
            if hoist_changed:
                self._ops['Gantry/Trolley/Hoist'].default = _translate((0, 0, s['hoist']-INITIAL['hoist']-self.raised_home))
            if full:
                delta = self.spreader_end_delta if self.spreader_size_ft == 20 else 0.0
                self._ops['Gantry/Trolley/Hoist/STS_SpreaderEndFront'].default = _translate((-delta, 0, 0))
                self._ops['Gantry/Trolley/Hoist/STS_SpreaderEndRear'].default = _translate((delta, 0, 0))
            if trolley_changed or hoist_changed:
                ropes = rope_endpoints(s['trolley'], s['hoist'], self.spreader_size_ft, self.upper_offset)
                for i, (start, end) in enumerate(ropes):
                    self._ops[f'cable{i}'].default = cylinder_matrix(start, end, 0.012)
            if boom_changed:
                stays = stay_endpoints(s['boom'], self.fixed_width_scale, self.fixed_width_anchor,
                                       self.upper_offset, self.tower_offset, self.boom_scale)
                # Only the front stays are attached to the moving boom.
                for i, (start, end) in enumerate(stays if full else stays[:2], start=4):
                    self._ops[f'cable{i}'].default = cylinder_matrix(start, end, 0.017)

    def close(self):
        self.closed = True
        session = self.stage.GetSessionLayer()
        if self.layer.identifier in session.subLayerPaths:
            session.subLayerPaths.remove(self.layer.identifier)


def shared_sts_controller(stage, crane='STS_04'):
    """Share one controller per crane between the UI and the Agent adapter."""
    import builtins

    pool = getattr(builtins, '_smart_port_sts_controller_pool', None)
    if pool is None or pool['stage'] != stage:
        pool = {'stage': stage, 'controllers': {}}
        builtins._smart_port_sts_controller_pool = pool
    controller = pool['controllers'].get(crane)
    if controller is None or controller.closed:
        controller = STSController(stage, crane)
        pool['controllers'][crane] = controller
    return controller


def panel_cad_controller(stage, crane):
    panel = getattr(builtins, '_smart_port_sts_panel', None)
    if panel and panel.stage == stage:
        controller = panel.controllers.get(crane)
        if controller and not controller.closed and hasattr(controller, 'cargo_pose'):
            return controller
    return None


class STSPanel:
    """Kit panel; imports remain lazy so the math/controller is testable with pxr."""
    def __init__(self, stage):
        import omni.ui as ui
        import omni.kit.app
        import omni.usd
        self.stage = stage
        self.controllers = {}
        self.unload_task = None
        self._read_cranes()
        self.selected = 'STS_04' if 'STS_04' in self.cranes else self.cranes[0]
        self.window = ui.Window('STS Crane Control', width=510, height=570)
        self.fields = {}
        with self.window.frame:
            with ui.VStack(spacing=8):
                self.heading = ui.Label('STS crane control', height=24)
                with ui.HStack(height=26):
                    ui.Label('Crane', width=75)
                    self.choice = ui.ComboBox(self.cranes.index(self.selected), *self.cranes)
                    self.choice.model.add_item_changed_fn(self._select)
                    ui.Button('Focus', clicked_fn=self.focus, width=65)
                for axis, label in (('gantry', 'Gantry offset (m)'), ('trolley', 'Trolley coordinate (m)'),
                                    ('hoist', 'Hoist coordinate (m)'), ('boom', 'Boom up (deg)')):
                    with ui.HStack(height=28) as row:
                        if axis == 'boom':
                            self.boom_row = row
                        ui.Label(label, width=160)
                        field = ui.FloatField()
                        self.fields[axis] = field.model
                        field.model.set_value(INITIAL[axis])
                        ui.Button('Go', width=55, clicked_fn=lambda a=axis: self.go(a))
                with ui.HStack(height=28) as self.luffing_row:
                    ui.Button('Park for luffing', clicked_fn=self.park)
                    ui.Button('Raise 80 deg', clicked_fn=lambda: self.send(boom=80))
                    ui.Button('Lower 0 deg', clicked_fn=lambda: self.send(boom=0))
                with ui.HStack(height=28):
                    ui.Label('Spreader size', width=160)
                    ui.Button('20 ft', clicked_fn=lambda: self.set_spreader(20), width=65)
                    ui.Button('40 ft', clicked_fn=lambda: self.set_spreader(40), width=65)
                with ui.HStack(height=28):
                    ui.Button('STOP ALL', clicked_fn=self.stop_all)
                    ui.Button('Resume selected', clicked_fn=self.resume_selected)
                self.status = ui.Label('', height=64, word_wrap=True)
                self.readout = ui.Label('', height=32, word_wrap=True)
                with ui.HStack(height=28):
                    self.unload_button = ui.Button('STS_01 -> Truck -> 2C004', clicked_fn=self.start_unload)
                    self.double20_button = ui.Button('STS_03 Double20 Round Trip', clicked_fn=self.start_double20_roundtrip)
                    ui.Button('Pause / Resume task', clicked_fn=self.pause_unload)
                    ui.Button('Reset task', clicked_fn=self.reset_unload)
                self.task_status = ui.Label('Single-box task: ship box -> truck -> RTG -> 2C003+005', height=44, word_wrap=True)
                ui.Button('Focus task vehicle / crane', clicked_fn=self.focus_task, height=26)
                self.help = ui.Label('', height=65, word_wrap=True)
        self.window.set_visibility_changed_fn(self._visibility)
        self._sub = omni.kit.app.get_app().get_update_event_stream().create_subscription_to_pop(self._update)
        self._stage_sub = omni.usd.get_context().get_stage_event_stream().create_subscription_to_pop(self._stage_event)
        self._refresh()

    @property
    def controller(self):
        self._sync_stage_context()
        crane = self.selected
        controller = self.controllers.get(crane)
        cad = self._cad_prims.get(crane)
        if cad:
            self._guard_cad(cad, controller)
        if controller is None or controller.closed:
            controller = self._cad.Controller(self.stage, crane) if cad else shared_sts_controller(self.stage, crane)
            self.controllers[crane] = controller
        return controller

    def _read_cranes(self):
        self._cad_prims = {}
        if self.stage.GetPrimAtPath('/World/ImportedCranes'):
            from smartport.agent_panel import imported_sts

            self._cad = imported_sts
            self._cad_prims = {name: prim for name in imported_sts.CRANES
                               if (prim := imported_sts.cad_crane(self.stage, name))}
        legacy_root = self.stage.GetPrimAtPath(ROOT)
        legacy = [prim.GetName() for prim in (legacy_root.GetChildren() if legacy_root else ())
                  if UsdGeom.Imageable(prim).ComputeVisibility() != UsdGeom.Tokens.invisible]
        self.cranes = sorted(self._cad_prims.keys() | set(legacy))
        if not self.cranes:
            raise ValueError('The stage has no visible STS cranes.')

    def _guard_cad(self, prim, controller):
        name = prim.GetName()
        for runtime in getattr(builtins, '_smart_port_agent_scene_runtimes', ()):
            if runtime.stage == self.stage:
                runtime._guard_manual('sts', name, allow_sts_panel=True)
        motion = prim.GetAttribute('xformOp:transform:sts08Motion')
        if motion and any(controller is None or spec.layer != controller.layer
                          for spec in motion.GetPropertyStack()):
            raise ValueError(f'{name} is already controlled by another runtime.')

    def release_cad(self, crane):
        controller = self.controllers.get(crane)
        if controller and crane in self._cad_prims:
            controller.close()
            self.controllers.pop(crane)

    def _sync_stage_context(self):
        """Rebind the panel after Kit replaces the current USD stage."""
        import omni.usd

        current = omni.usd.get_context().get_stage()
        if current is None:
            raise RuntimeError('Open smart_port.usda first')
        if current is self.stage:
            return
        # A stage reload invalidates controllers and any task objects holding
        # the old UsdStage.  Drop them before creating controllers on the new
        # stage; otherwise GetPrimAtPath receives a closed/stale stage proxy.
        if self.unload_task:
            try:
                self.unload_task.close()
            except Exception:
                pass
            self.unload_task = None
        for controller in self.controllers.values():
            try:
                controller.close()
            except Exception:
                pass
        self.controllers.clear()
        self.stage = current
        self._read_cranes()
        if self.selected not in self.cranes:
            self.selected = self.cranes[0]

    def _select(self, model, item):
        for controller in self.controllers.values():
            if not self.unload_task or controller != self.unload_task.c:
                controller.hold()
        self.selected = self.cranes[model.get_item_value_model().as_int]
        self._refresh()

    def _refresh(self):
        prim = self._cad_prims.get(self.selected)
        c = self.controllers.get(self.selected) if prim else self.controller
        state = c.targets if c else self._cad.positions(prim)
        limits = c.limits if c else self._cad.limits(prim)
        self.boom_row.visible = self.luffing_row.visible = not prim
        self.unload_button.enabled = 'STS_01' in self.cranes and 'STS_01' not in self._cad_prims
        self.double20_button.enabled = 'STS_03' in self.cranes and 'STS_03' not in self._cad_prims
        self.heading.text = 'CAD STS three-axis control (metres)' if prim else 'STS four-axis control (metres / degrees)'
        self.help.text = ('Standstill is required before changing spreader size.\n'
                          'Close panel to release its crane controls.' if prim else
                          'Raise only after Park finishes.\nLower fully before moving trolley seaward.\n'
                          'Close panel to restore the home pose.')
        for axis, field in self.fields.items():
            if axis in state:
                field.set_value(state[axis])
        self.status.text = self.selected + '\n' + ' | '.join(
            f'{axis}: {lower:.2f}..{upper:.2f}' for axis, (lower, upper) in limits.items()
        )

    def send(self, **values):
        try:
            if self.unload_task and self.controller == self.unload_task.c:
                raise ValueError('Reset the unload task before manual control.')
            self.controller.command(**values)
            self._refresh()
        except (ValueError, RuntimeError) as exc:
            self.status.text = str(exc)

    def go(self, axis):
        self.send(**{axis: self.fields[axis].as_float})

    def park(self):
        if self.selected not in self._cad_prims:
            self.send(trolley=-8.0, hoist=self.controller.park_hoist)

    def set_spreader(self, size_ft):
        try:
            if self.unload_task and self.controller == self.unload_task.c:
                raise ValueError('Reset the unload task before changing spreader size.')
            c = self.controller
            if self.selected in self._cad_prims:
                if c.state != c.targets:
                    raise ValueError('Wait until the crane stops before changing spreader size.')
                c.set_spreader_size(size_ft, smooth=True)
            else:
                c.set_spreader_size(size_ft)
            self._refresh()
        except (ValueError, RuntimeError) as exc:
            self.status.text = str(exc)

    def stop_all(self):
        for c in self.controllers.values():
            c.stop()
        self.status.text = 'All panel-controlled STS axes stopped.'

    def resume_selected(self):
        try:
            c = self.controller
            if self.selected in self._cad_prims:
                c.command(**c.targets)
            else:
                c.resume()
            self._refresh()
        except (ValueError, RuntimeError) as exc:
            self.status.text = str(exc)

    def start_unload(self):
        try:
            self._sync_stage_context()
            if 'STS_01' not in self.cranes or 'STS_01' in self._cad_prims:
                raise ValueError('The legacy unload task requires the legacy STS_01 model.')
            if self.unload_task:
                raise ValueError('Reset the existing task before starting again.')
            self.task_status.text = 'Loading STS_01 unload task...'
            UnloadTask = load_unload_task_class()
            import omni.timeline
            omni.timeline.get_timeline_interface().pause()
            if 'STS_01' not in self.controllers:
                self.controllers['STS_01'] = shared_sts_controller(self.stage, 'STS_01')
            self.unload_task = UnloadTask(self.controllers['STS_01'])
            self.choice.model.get_item_value_model().set_value(self.cranes.index('STS_01'))
            self.task_status.text = self.unload_task.phase
        except Exception as exc:
            self.task_status.text = f'Start failed: {type(exc).__name__}: {exc}'
            traceback.print_exc()

    def start_double20_roundtrip(self):
        try:
            self._sync_stage_context()
            if 'STS_03' not in self.cranes or 'STS_03' in self._cad_prims:
                raise ValueError('The legacy Double20 task requires the legacy STS_03 model.')
            if self.unload_task:
                raise ValueError('请先 Reset 当前任务')
            self.task_status.text = 'Loading double20 round-trip task...'
            Double20RoundTripTask = load_double20_roundtrip_task_class()
            import omni.timeline
            omni.timeline.get_timeline_interface().pause()
            if 'STS_03' not in self.controllers:
                self.controllers['STS_03'] = shared_sts_controller(self.stage, 'STS_03')
            self.unload_task = Double20RoundTripTask(self.controllers['STS_03'])
            self.choice.model.get_item_value_model().set_value(self.cranes.index('STS_03'))
            self.task_status.text = self.unload_task.phase
        except Exception as exc:
            self.task_status.text = f'Double20 task start failed: {type(exc).__name__}: {exc}'
            traceback.print_exc()

    def pause_unload(self):
        if self.unload_task and not self.unload_task.finished:
            task = self.unload_task
            task.paused = not task.paused
            self.task_status.text = ('Paused: ' if task.paused else '') + task.phase

    def reset_unload(self):
        if self.unload_task:
            self.unload_task.close()
            self.unload_task = None
            self.task_status.text = 'Task reset; box restored to ship.'

    def focus(self):
        import omni.usd
        from omni.kit.viewport.utility import get_active_viewport, frame_viewport_selection
        prim = self._cad_prims.get(self.selected)
        path = str(prim.GetPath()) if prim else self.controller.path
        omni.usd.get_context().get_selection().set_selected_prim_paths([path], False)
        frame_viewport_selection(get_active_viewport())

    def focus_task(self):
        import omni.usd
        from omni.kit.viewport.utility import get_active_viewport, frame_viewport_selection
        task = self.unload_task
        path = '/World/STSUnloadTask/TruckInbound' if task and hasattr(task, 'inbound_truck') else '/World/STSUnloadTask/Truck'
        if not task:
            self.focus()
            return
        elif task.delivering and 'Truck 1 to' not in task.phase and 'Truck 2 approaching' not in task.phase:
            path = '/World/PortAndRTG/RTG_PRIMARY_DYNAMIC'
        omni.usd.get_context().get_selection().set_selected_prim_paths([path], False)
        frame_viewport_selection(get_active_viewport())

    def _update(self, event):
        import omni.usd
        current_stage = omni.usd.get_context().get_stage()
        if current_stage is None:
            self.close()
            return
        if current_stage is not self.stage:
            self._sync_stage_context()
            self._refresh()
        import builtins
        transfer=getattr(builtins,'_smartport_ship_transfer_task',None)
        for c in self.controllers.values():
            if transfer and not transfer.closed and transfer.stage==self.stage and transfer.c is c:continue
            if self.unload_task and c == self.unload_task.c and self.unload_task.paused:
                continue
            c.tick(event.payload.get('dt', 0.0))
        if self.unload_task:
            try:
                self.unload_task.tick(event.payload.get('dt', 0.0))
                task = self.unload_task
                self.task_status.text = ('Paused: ' if task.paused or task.c.stopped else '') + task.phase
            except Exception as exc:
                self.unload_task.paused = True
                self.task_status.text = 'Task paused: ' + str(exc)
        c = self.controllers.get(self.selected)
        prim = self._cad_prims.get(self.selected)
        s = c.state if c else self._cad.positions(prim)
        boom = f' | Boom {s["boom"]:.1f} deg' if "boom" in s else ''
        size = f' | S {c.spreader_size_ft} ft' if c else ''
        if c and getattr(c, 'spreader_moving', False):
            size += ' (moving)'
        self.readout.text = (f'Actual: G {s["gantry"]:.2f} m | T {s["trolley"]:.2f} m | '
                             f'H {s["hoist"]:.2f} m{boom}{size}')

    def _stage_event(self, event):
        import omni.usd
        if event.type in (int(omni.usd.StageEventType.CLOSING), int(omni.usd.StageEventType.CLOSED)):
            self.close()

    def _visibility(self, visible):
        if not visible:
            self.close()

    def close(self):
        self._sub = None
        self._stage_sub = None
        self.reset_unload()
        for c in self.controllers.values():
            c.close()
        self.controllers.clear()


def show_sts_controls():
    import builtins
    import omni.usd
    driver=getattr(builtins,'_smartport_sts_driver',None)
    if driver and not driver.closed:raise ValueError('STS司机正在操作岸桥，不能重置岸桥控制面板')
    old = getattr(builtins, '_smart_port_sts_panel', None)
    if old is not None:
        old.close()
        old.window.destroy()
    stage = omni.usd.get_context().get_stage()
    if stage is None:
        raise RuntimeError('Open smart_port.usda first')
    if not (stage.GetPrimAtPath(ROOT) or stage.GetPrimAtPath('/World/ImportedCranes')):
        # Allows activating in a stage that was opened before the layer was added.
        layer_path = Path(__file__).resolve().parents[1] / 'scenes/sts_controls.usda'
        if not layer_path.is_file():
            raise FileNotFoundError(layer_path)
        session = stage.GetSessionLayer()
        session.subLayerPaths.insert(0, str(layer_path))
    # An already-open scene can opt into the new dimensions without a destructive
    # root-layer reload. Existing runtime controllers were closed above.
    crane = stage.GetPrimAtPath(ROOT + '/STS_01')
    if crane and crane.GetAttribute('sts:heightFactor').Get() is None:
        dimensions = Path(__file__).resolve().parents[1] / 'scenes/sts_dimensions.usda'
        if dimensions.is_file():
            stage.GetSessionLayer().subLayerPaths.insert(0, str(dimensions))
    if crane and crane.GetAttribute('sts:upperOffset').Get() is None:
        elevation = Path(__file__).resolve().parents[1] / 'scenes/sts_elevation.usda'
        if elevation.is_file():
            stage.GetSessionLayer().subLayerPaths.insert(0, str(elevation))
    if crane and crane.GetAttribute('sts:trackGaugeFactor').Get() is None:
        gauge = Path(__file__).resolve().parents[1] / 'scenes/sts_track_gauge.usda'
        if gauge.is_file():
            stage.GetSessionLayer().subLayerPaths.insert(0, str(gauge))
    panel = STSPanel(stage)
    builtins._smart_port_sts_panel = panel
    return panel


if __name__ == '__main__':
    show_sts_controls()
