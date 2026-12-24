"""Native Waisi ship scan replay. All edits belong to a private USD session."""

from pathlib import Path

import numpy as np
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

from port_container_markings import INK
from sim2real_ship_scene import cad_ship_scan, imported_sts


SCENE = Path(__file__).resolve().parents[1] / 'scenes' / 'waisi.usda'
ROOT = '/World/Sim2Real/ShipScan'
# Only fixed waterfront surfaces. Avoid the river-traffic and yard collections.
WATERFRONT = (
    '/World/MainlineQuay', '/World/Water', '/World/Landside',
    '/World/WaigaoqiaoProjectRails', '/World/QuaysideRoads',
    '/World/QuayWorkLanePavement', '/World/QuayLaneMarkings',
    '/World/WaisiQuayDetail/Looks/TidalConcrete',
    '/World/_materials/WGQ_Apron_Concrete_Panels', '/World/_materials/WGQ_Estuary_Water',
    '/World/_materials/WGQ_Rail_Steel', '/World/_materials/WGQ_Road_Asphalt',
    '/World/_materials/WGQ_Cast_Concrete', '/World/_materials/WGQ_Quay_Wall',
)


def _open_stage(crane):
    if crane not in ('STS_08', 'STS_09', 'STS_10', 'STS_11'):
        raise ValueError('船扫支持 STS_08～STS_11。')
    mask = Usd.StagePopulationMask()
    crane_path = f'{imported_sts.CRANE_ROOT}/{crane}'
    # Kit authors its private Hydra RenderProduct under /Render at attach time.
    # Vessel numbers bind to a shared material outside the vessel subtree.
    for path in (crane_path, '/World/KitDaylight', '/World/Sim2Real', '/Render', INK, *WATERFRONT):
        mask.Add(path)
    session = Sdf.Layer.CreateAnonymous('ship_scan_session.usda')
    stage = Usd.Stage.OpenMasked(Sdf.Layer.FindOrOpen(str(SCENE)), session, mask)
    stage.SetEditTarget(session)
    vessel = stage.GetPrimAtPath(crane_path).GetAttribute('sts:servingVessel').Get()
    mask.Add(vessel)
    stage.SetPopulationMask(mask)
    # Studio background without the HDR panorama's distant ground and horizon.
    sky = stage.GetPrimAtPath('/World/KitDaylight/DayHarborSky')
    sky.GetAttribute('inputs:texture:file').Block()
    sky.GetAttribute('inputs:color').Set(Gf.Vec3f(.65, .79, .93))
    sky.GetAttribute('inputs:intensity').Set(410.)
    stage.GetPrimAtPath('/World/KitDaylight/DaySun').GetAttribute('inputs:intensity').Set(1750.)
    return stage


class ShipStage:
    def __init__(self, crane):
        self.crane = crane
        self.stage = _open_stage(crane)
        self.scanner = cad_ship_scan.Scanner(self.stage, crane)
        self.controller = imported_sts.Controller(self.stage, crane)
        try:
            ship = self.stage.GetPrimAtPath(self.scanner.vessel)
            deck = ship.GetAttribute('ship:deckZ').Get()
            self.deck_to_world = Gf.Matrix4d(1).SetTranslate(Gf.Vec3d(0, 0, deck)) * self.scanner.ship_to_world
            root = UsdGeom.Xform.Define(self.stage, ROOT)
            root.AddTransformOp().Set(self.deck_to_world)
            self._loads = {}
            for feet in (20, 40):
                load = UsdGeom.Xform.Define(self.stage, f'{ROOT}/Load{feet}')
                prototype = ship.GetPath().AppendPath(f'YardContainerPrototypes/C{feet}_sand_yellow')
                load.GetPrim().GetReferences().AddInternalReference(prototype)
                load.GetPrim().SetInstanceable(True)
                load.CreateVisibilityAttr(UsdGeom.Tokens.invisible)
                self._loads[feet] = load, load.AddTranslateOp()
            self._ray_count = 0
            self._rays = self._points = None
            self._mode = None
        except Exception:
            self.close()
            raise

    def _setup_overlay(self):
        material = UsdShade.Material.Define(self.stage, ROOT + '/Laser')
        shader = UsdShade.Shader.Define(self.stage, ROOT + '/Laser/Surface')
        shader.CreateIdAttr('UsdPreviewSurface')
        color = Gf.Vec3f(.005, .85, 1.)
        shader.CreateInput('diffuseColor', Sdf.ValueTypeNames.Color3f).Set(color)
        shader.CreateInput('emissiveColor', Sdf.ValueTypeNames.Color3f).Set(color * 6.)
        material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), 'surface')
        self._rays = UsdGeom.BasisCurves.Define(self.stage, ROOT + '/Sweep')
        self._rays.CreateTypeAttr(UsdGeom.Tokens.linear)
        self._rays.SetWidthsInterpolation(UsdGeom.Tokens.vertex)
        self._points = UsdGeom.Points.Define(self.stage, ROOT + '/Returns')
        self._points.SetWidthsInterpolation(UsdGeom.Tokens.constant)
        self._points.CreateWidthsAttr([.15])
        for geom in (self._rays, self._points):
            geom.CreateDisplayColorAttr([color])
            UsdShade.MaterialBindingAPI.Apply(geom.GetPrim()).Bind(material)

    def _draw(self, frame):
        # The scan and ship axes differ in X. Keep right-handed transforms for CAD.
        origin = np.asarray(frame['origin'], dtype=np.float32)
        points = np.asarray(frame['points'], dtype=np.float32).reshape(-1, 3)
        axis = np.array([-1., 1., 1.], dtype=np.float32)
        if not frame['scanning'] or not len(points):
            # An empty Hydra curve buffer can retain the last drawable even
            # when changing visibility. Remove the two private render prims
            # at the scan boundary so Hydra has to drop those drawables.
            if self._rays is not None:
                self._rays = self._points = None
                self.stage.RemovePrim(ROOT + '/Sweep')
                self.stage.RemovePrim(ROOT + '/Returns')
                self._ray_count = 0
            return
        if self._rays is None:
            self._setup_overlay()
        # Show the central sweep and the two outer rows of the real 2-D fan.
        # A millimetre-rounded first return may be slightly off the ray plane.
        slopes = np.tan(np.deg2rad(cad_ship_scan.VERTICAL_FOV))
        depth = origin[2] - points[:, 2]
        lateral = points[:, 1] - origin[1]
        rows = []
        for slope, count in ((0., 13), (slopes[0], 7), (slopes[1], 7)):
            row = points[np.abs(lateral - slope * depth) < .003]
            if len(row):
                rows.append(row[np.linspace(0, len(row)-1, min(count, len(row)), dtype=int)])
        ends = np.concatenate(rows) if rows else points[:13]
        n = len(ends)
        rays = np.empty((n * 2, 3), dtype=np.float32)
        rays[::2] = origin * axis
        rays[1::2] = ends * axis
        samples = points[::max(1, (len(points) + 599) // 600)] * axis
        with Sdf.ChangeBlock():
            if n != self._ray_count:
                self._rays.GetCurveVertexCountsAttr().Set([2] * n)
                self._rays.GetWidthsAttr().Set([.001, .035] * n)
                self._ray_count = n
            self._rays.GetPointsAttr().Set(Vt.Vec3fArray.FromNumpy(rays))
            self._points.GetPointsAttr().Set(Vt.Vec3fArray.FromNumpy(samples))

    def apply(self, run, index):
        frame = run['frames'][index]
        if run['settings']['crane'] != self.crane:
            raise ValueError('船扫轨迹与当前岸桥不匹配。')
        controller = self.controller
        feet, locked = frame['feet'], run['settings']['locked']
        if self._mode != (feet, locked):
            if controller.guide_angle:
                controller.set_spreader_lock(False)
                controller.tick(imported_sts.GUIDE_TRAVEL_S)
            controller.set_spreader_size(feet)
            controller.set_spreader_lock(locked)
            for size, (load, _) in self._loads.items():
                visible = UsdGeom.Tokens.inherited if locked and size == feet else UsdGeom.Tokens.invisible
                load.GetVisibilityAttr().Set(visible)
            self._mode = feet, locked

        # Recorded positions are absolute, so jumping to any frame is independent
        # of the previous seek. Axis readbacks are rounded to millimetres.
        x, y, z = frame['spreader']
        axes = dict(trolley=frame['trolley'], gantry=frame['gantry'], hoist=z + self.scanner.deck_z)
        duration = imported_sts.GUIDE_TRAVEL_S
        for key, value in axes.items():
            low, high = controller.limits[key]
            if low - .001 <= value <= high + .001:
                axes[key] = max(low, min(value, high))
            duration = max(duration, abs(value - controller.state[key]) / imported_sts.SPEEDS_M_PER_S[key])
        controller.command(**axes)
        controller.tick(duration + .001)
        if locked:
            self._loads[feet][1].Set(Gf.Vec3d(-x, y, z - 2.591 / 2))
        self._draw(frame)

    def camera(self, run, index, name='overview'):
        """Return a USD camera's local-to-world matrix and horizontal FOV in degrees."""
        frame = run['frames'][index]
        x, y, _ = frame['spreader']
        if name == 'overview':
            eye, target, fov = (72., y + 91., 87.), (-10., y, 26.), 57.
        elif name == 'follow':
            side = 1 if self.crane == 'STS_11' else -1
            # Limit tracking across the deck to keep both ends of the 111 m boom in frame.
            center = -14. + .13 * x
            eye, target, fov = (center + 25., y + side * 94., 45.), (center, y, 26.), 76.
        elif name == 'mount':
            x, y, z = frame['origin']
            eye = (x + .89, y - .34, z - .49)
            target, fov = (x - .04, y - .045, z + .075), 46.
        else:
            raise ValueError('船扫视角无效。')

        def world(p):
            return self.deck_to_world.Transform(Gf.Vec3d(-p[0], p[1], p[2]))

        return Gf.Matrix4d().SetLookAt(world(eye), world(target), Gf.Vec3d(0, 0, 1)).GetInverse(), fov

    def close(self):
        if self.controller is not None:
            self.controller.close()
            self.controller = None
        self.scanner = self.stage = None
