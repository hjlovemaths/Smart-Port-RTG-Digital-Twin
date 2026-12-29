"""Depth-tested lane guidance in the same temporary USD layer as the IECS fleet."""
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

from build_waigaoqiao_ground import ROAD_Z, east_north
from waisi_aiv_ribbons import BAND_COLORS, BAND_OPACITY, MATERIALS, build_layer


DEFAULT_LAYERS = ('granted',)
DEFAULT_TRANSPARENCY = round(100 * (1. - BAND_OPACITY))
BAND_STYLES = frozenset(style for name in BAND_COLORS for style in (name, name + '_edge'))


def pavement_meshes(kind, lines):
    """Keep both live and simulated route bands just above the road paint."""
    # Survey joints dip below the asphalt by up to 8 cm. The highest
    # existing markings are 37 mm above the surveyed road surface.
    pavement = [[(x, y, max(ROAD_Z, z)) for x, y, z in line] for line in lines]
    return build_layer(kind, pavement, lift=.040)


class GuidanceSurface:
    def __init__(self, stage, path, style):
        color, alpha = MATERIALS[style]
        mat = UsdShade.Material.Define(stage, path + '/Looks/' + style)
        shader = UsdShade.Shader.Define(stage, mat.GetPath().AppendChild('Surface'))
        shader.CreateIdAttr('UsdPreviewSurface')
        shader.CreateInput('diffuseColor', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*color))
        glow = {'conflict': .25, 'conflict_edge': .65}.get(style, 0.)
        shader.CreateInput('emissiveColor', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*color) * glow)
        shader.CreateInput('roughness', Sdf.ValueTypeNames.Float).Set(.88)
        if style in BAND_STYLES:
            shader.CreateInput('ior', Sdf.ValueTypeNames.Float).Set(1.)
        self.opacity = shader.CreateInput('opacity', Sdf.ValueTypeNames.Float)
        self.opacity.Set(alpha)
        shader.CreateOutput('surface', Sdf.ValueTypeNames.Token)
        mat.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), 'surface')
        mesh = UsdGeom.Mesh.Define(stage, path + '/' + style)
        UsdGeom.PrimvarsAPI(mesh).CreatePrimvar('doNotCastShadows', Sdf.ValueTypeNames.Bool).Set(True)
        mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
        mesh.CreateDoubleSidedAttr(False)
        UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(mat)
        self.visible = mesh.CreateVisibilityAttr(UsdGeom.Tokens.invisible)
        self.points = mesh.CreatePointsAttr()
        self.faces = mesh.CreateFaceVertexCountsAttr()
        self.indices = mesh.CreateFaceVertexIndicesAttr()
        self.extent = mesh.CreateExtentAttr()
        self.last_topology = None
        self.shown = False

    def write(self, geometry):
        if not geometry:
            if self.shown:
                self.visible.Set(UsdGeom.Tokens.invisible)
                self.shown = False
            return
        points, counts, indices = geometry
        vertices = Vt.Vec3fArray(points)
        if self.last_topology != (counts, indices):
            self.faces.Set(counts)
            self.indices.Set(indices)
            self.last_topology = (counts, indices)
        self.points.Set(vertices)
        self.extent.Set(UsdGeom.PointBased.ComputeExtent(vertices))
        if not self.shown:
            self.visible.Set(UsdGeom.Tokens.inherited)
            self.shown = True


class AivGuidance:
    """One selection per shared Kit viewport. Camera motion never rewrites the road."""
    def __init__(self, scene):
        self.scene = scene
        self.root = scene.trucks.root + '/Guidance'
        self.vehicle = ''
        self.layers = ()
        self.timers = True
        self.transparency = DEFAULT_TRANSPARENCY
        self.preview = None
        self._surfaces = {}
        self._inputs = {}
        self._seconds = None
        self._vicinity = None
        self._visible = set()
        self.error = ''

    def state(self):
        return dict(vehicle=self.vehicle, layers=list(self.layers), timers=self.timers, error=self.error,
                    transparency=self.transparency, preview=self.preview is not None)

    def pick(self, path, world_position):
        if self._seconds and path.startswith(self.root + '/WaitSeconds/'):
            return self._seconds.pick(world_position)
        return None

    def configure(self, vehicle, layers=DEFAULT_LAYERS, timers=True, transparency=None):
        # The live ETA overlay also uses the renderer, without the IECS simulator.
        from waisi_aiv_inspector import LAYERS
        if type(timers) is not bool or not isinstance(layers, (tuple, list)) or not all(
                isinstance(k, str) and k in LAYERS for k in layers):
            raise ValueError('请指定有效的 AIV 路径图层和计时开关')
        if transparency is not None:
            if type(transparency) is not int or not 0 <= transparency <= 100:
                raise ValueError('路径带透明度应为 0 到 100 之间的整数')
            if self.transparency != transparency:
                with Usd.EditContext(self.scene.stage, self.scene.layer), Sdf.ChangeBlock():
                    for style in BAND_STYLES:
                        if style in self._surfaces:
                            self._surfaces[style].opacity.Set(1. - transparency / 100.)
                self.transparency = transparency
        if vehicle != self.vehicle:
            self.preview = None
        self.vehicle = vehicle
        self.layers = tuple(k for k in LAYERS if k in layers) if vehicle else ()
        self.timers = timers
        self._vicinity = None

    def preview_exit(self, vehicle):
        """Opt-in parked display. Use the cached egress, never create a job or reserve a lane."""
        from waigaoqiao_iecs_batch import RouteLeg
        if self.scene.batch or not self.scene.scale_profiles:
            return
        home = self.scene.stops[vehicle]
        link = self.scene.roads._road_options(home, True)[0]
        self.configure(vehicle)
        self.preview = RouteLeg([(*east_north(point), ROAD_Z, 0.) for point in link.points])

    def apply_preview(self, paths):
        # A parked preview has only one exit. Show each requested tint on
        # a separate length of it so colours can be compared without blending.
        route = self.preview
        if route is None:
            return
        kinds = [kind for kind in ('granted', 'plan', 'pending', 'detour', 'topology')
                 if kind in paths]
        nose = min(6.2, route.length / 3.)
        start = 0.
        for i, kind in enumerate(kinds, 1):
            end = nose + (route.length - nose) * i / len(kinds)
            middle = [p[:3] for d, p in zip(route.distances, route.samples) if start < d < end]
            paths[kind] = [[route.pose(start)[:3], *middle, route.pose(end)[:3]]]
            start = end

    def _paint(self, changes, enabled):
        stage, layer = self.scene.stage, self.scene.layer
        edits = {}
        for kind in self._visible - enabled:
            edits[kind] = None
            self._inputs.pop(kind, None)
        for kind, lines in changes.items():
            if self._inputs.get(kind) == lines:
                continue
            meshes = pavement_meshes(kind, lines)
            edits[kind] = meshes.get(kind)
            if kind + '_edge' in MATERIALS:
                edits[kind + '_edge'] = meshes.get(kind + '_edge')
        for kind in self._visible - enabled:
            if kind + '_edge' in MATERIALS:
                edits[kind + '_edge'] = None
        if edits:
            with Usd.EditContext(stage, layer):
                for style, geometry in edits.items():
                    if geometry and style not in self._surfaces:
                        self._surfaces[style] = GuidanceSurface(stage, self.root, style)
                        if style in BAND_STYLES:
                            self._surfaces[style].opacity.Set(1. - self.transparency / 100.)
                with Sdf.ChangeBlock():
                    for style, geometry in edits.items():
                        if style in self._surfaces:
                            self._surfaces[style].write(geometry)
            self._inputs.update(changes)
        self._visible = enabled

    def tick(self, inspector, viewport):
        key = self.vehicle
        if self.scene.batch or inspector.run or key not in inspector.active:
            self.preview = None
        if self.timers:
            if self._seconds is None:
                from waisi_aiv_seconds import FloatingSeconds
                self._seconds = FloatingSeconds(self.scene.stage, self.scene.layer, self.root + '/WaitSeconds')
            sample = (key, 28) if self.preview is not None else None
            self._seconds.tick(inspector, viewport, preview=sample)
        elif self._seconds:
            self._seconds.hide()
        enabled = set(self.layers) if key in inspector.active else set()
        if self.transparency == 100:
            enabled.difference_update(BAND_COLORS)
        if self.scene.batch and inspector.run != self.scene.batch.get('run_id'):
            enabled.clear()
        update = enabled.copy()
        if 'topology' in enabled and self.preview is None:
            x, y = self.scene.trucks.vehicles[key]['floor'][:2]
            if self._vicinity and (x-self._vicinity[0])**2 + (y-self._vicinity[1])**2 < 16.:
                update.remove('topology')
            else:
                self._vicinity = x, y
        else:
            self._vicinity = None
        # Preview bands come from the bay exit, independent of live traffic.
        live = update.difference(BAND_COLORS) if self.preview is not None else update
        changes = inspector.layer_paths(key, live) if live else {}
        if self.preview is not None:
            changes.update((kind, []) for kind in update if kind in BAND_COLORS)
        self.apply_preview(changes)
        self._paint(changes, enabled)

    def hide(self):
        self.preview = None
        self._paint({}, set())
        if self._seconds:
            self._seconds.hide()
