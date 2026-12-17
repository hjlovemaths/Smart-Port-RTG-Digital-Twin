"""Session-only Waisi AIV actors, dispatch camera and route overlays."""
from math import degrees

from pxr import Gf, Sdf, Usd, UsdGeom

from aiv_network import NetworkOverlay
from build_waigaoqiao_parking import PARKING_PATH, mesh, quad, text_faces


ROOT = '/World/AivDispatch'
CAMERA = ROOT + '/Camera'
FLEET = ROOT + '/Fleet/'


def vehicle_key(path):
    return path[len(FLEET):].split('/')[0] if path.startswith(FLEET) else None


class AivScene:
    def __init__(self, stage, roads, homes):
        if stage.GetPrimAtPath(ROOT):
            raise ValueError('当前场景已打开 AIV 调度')
        self.stage = stage
        self.overlay = NetworkOverlay(stage, roads)
        self.layer = Sdf.Layer.CreateAnonymous('aiv_dispatch.usda')
        stage.GetSessionLayer().subLayerPaths.insert(0, self.layer.identifier)
        self.actors = {}
        self.last = {}
        self.selected = None
        self.route = None
        try:
            with Usd.EditContext(stage, self.layer):
                UsdGeom.Xform.Define(stage, ROOT)
                self._spawn(homes)
                camera = UsdGeom.Camera.Define(stage, CAMERA)
                camera.CreateFocalLengthAttr(24.)
                camera.CreateHorizontalApertureAttr(36.)
                camera.CreateVerticalApertureAttr(24.)
                camera.CreateClippingRangeAttr(Gf.Vec2f(.5, 15000.))
                self.camera = camera.AddTransformOp()
            self.overlay.show_network()
        except Exception:
            self.close()
            raise

    def _spawn(self, homes):
        stage = self.stage
        prototype = stage.GetPrimAtPath(PARKING_PATH + '/AGVFleet/AGV001/Body')
        if not prototype or not stage.GetPrimAtPath('/ParkingVehicleAssets/AGV'):
            raise ValueError('需要外四停车场 AIV 模型')
        frame = UsdGeom.Xformable(prototype).GetLocalTransformation()
        for group in ('AGVNumberPaint', 'AGVFleet'):
            prim = stage.GetPrimAtPath(PARKING_PATH + '/' + group)
            if prim:
                UsdGeom.Imageable(prim).MakeInvisible()
        for key in homes:
            path = FLEET + key
            vehicle = UsdGeom.Xform.Define(stage, path)
            vehicle.GetPrim().CreateAttribute('vehicle:number', Sdf.ValueTypeNames.String).Set(key)
            body = UsdGeom.Xform.Define(stage, path + '/Body')
            body.GetPrim().GetReferences().AddInternalReference('/ParkingVehicleAssets/AGV')
            body.MakeMatrixXform().Set(frame)
            body.GetPrim().SetInstanceable(True)
            # Deck numbers and a nose marker make opposite queue directions readable from above.
            mesh(stage, path + '/Number', text_faces(key[-2:], 1.55, lambda u, v: (u, v, 2.35)), 'F5FCFF')
            marker = mesh(stage, path + '/Selected',
                          [quad(-1.5, -6.55, 1.5, -5.5, 2.38),
                           quad(-1.5, 5.5, 1.5, 6.55, 2.38)], '30FF95')
            self.actors[key] = (vehicle.AddTranslateOp(), vehicle.AddRotateZOp(),
                                UsdGeom.Imageable(marker).CreateVisibilityAttr('invisible'))

    def view(self, poses, aspect, minimum=90.):
        """Fit a route or a group into the viewport, with enough room for the vehicles."""
        xs, ys = zip(*(pose[:2] for pose in poses))
        x, y = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        span = max(minimum, (max(xs) - min(xs) + 30.) / max(.2, aspect), max(ys) - min(ys) + 30.)
        height = span * 1.12 * max(1., aspect / 1.5)
        matrix = Gf.Matrix4d(1.).SetTranslate(Gf.Vec3d(x, y, height))
        with Usd.EditContext(self.stage, self.layer):
            self.camera.Set(matrix)

    def sync(self, vehicles, selected):
        with Usd.EditContext(self.stage, self.layer), Sdf.ChangeBlock():
            for key, car in vehicles.items():
                translate, rotate, visibility = self.actors[key]
                if self.last.get(key) != car.pose:
                    x, y, z, yaw = car.pose
                    translate.Set(Gf.Vec3d(x, y, z))
                    rotate.Set(degrees(yaw) + 90.)
                    self.last[key] = car.pose
                if selected != self.selected and key in (selected, self.selected):
                    visibility.Set('inherited' if key == selected else 'invisible')
        self.selected = selected
        route = vehicles[selected].route
        if route is not self.route:
            self.overlay.show_route(route.samples if route else ())
            self.route = route

    def close(self):
        self.overlay.close()
        paths = self.stage.GetSessionLayer().subLayerPaths
        if self.layer.identifier in paths:
            paths.remove(self.layer.identifier)
