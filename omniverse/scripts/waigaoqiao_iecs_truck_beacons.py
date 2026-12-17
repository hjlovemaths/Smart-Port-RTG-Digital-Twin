"""Roof indicators for IECS tractors and recessed status lamps for AIVs."""

from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade


COLORS = {
    'Housing': ((.046, .052, .059), (0., 0., 0.)),
    'Off': ((.20, .23, .25), (0., 0., 0.)),
    'Waiting': ((1., .56, .025), (3.1, 1.66, .055)),
    'Working': ((.04, .93, .26), (.075, 2.8, .64)),
}
FACES = (0, 3, 2, 1, 4, 5, 6, 7, 0, 1, 5, 4, 1, 2, 6, 5,
         2, 3, 7, 6, 3, 0, 4, 7)


def _bar_points(mount, bottom, top, lower, upper):
    return [Gf.Vec3f(mount[0] + sign_x * width, mount[1] + sign_y * depth, mount[2] + z)
            for z, (width, depth) in ((bottom, lower), (top, upper))
            for sign_x, sign_y in ((-1., -1.), (1., -1.), (1., 1.), (-1., 1.))]


def _aiv_lamps(truck, front, rear):
    # Build a 1.00 x 0.19 m lamp in the AIV's own CAD units (6.85 mm).
    # The base overlaps the shelf by 1.4 mm so the seam stays closed.
    frame = truck.GetChild('Body').GetAttribute('xformOp:transform:aivFrame').Get()
    base = _bar_points((0., 0., 0.), -.2, 6., (73., 14.), (73., 14.))
    lens = _bar_points((0., 0., 0.), 6., 31., (70., 12.), (65., 10.))
    return [Gf.Vec3f(center + frame.TransformDir(Gf.Vec3d(-y, z, -x)))
            for center in (front, rear) for x, y, z in base + lens]


def dispatch_beacon_states(state, waiting, travel, gates):
    orders = (state.get('job_batch') or {}).get('orders', ())
    # A paused fleet keeps its assignments and signals that it is waiting.
    paused = state.get('status') == 'paused'
    devices = {row['id']: row for row in state.get('devices', ()) if row.get('online')}
    working_cranes = {row.get('orderId') for row in devices.values()
                      if row['role'] in ('STS', 'RTG') and row['status'] == 'running'
                      and row.get('phase') != 'waiting_landing'}
    motions = state.get('gate_motions') or {}
    result = {}
    for order in orders:
        key = order.get('vehicle') or order.get('external_vehicle')
        if key and order['status'] in ('queued', 'running'):
            result[key] = 'Waiting'
    if paused:
        return result
    for order in orders:
        if order['status'] != 'running':
            continue
        key = order.get('vehicle') or order.get('external_vehicle')
        order_id = order['id']
        if not key:
            continue
        row = devices.get(key, {})
        active_road = row.get('orderId') == order_id and row.get('status') == 'running'
        progress = travel.get(row.get('commandId'), row.get('progress', 1.) if 'requested_progress' not in row else 1.)
        rolling = bool(active_road and progress < 1.)
        if motion := motions.get(order_id):
            progress = gates.get((order_id, motion['leg']),
                                 motion.get('progress', 1.) if 'requested_progress' not in motion else 1.)
            rolling = not motion['done'] and progress < 1.
        if (rolling and key not in waiting) or order_id in working_cranes:
            result[key] = 'Working'
    return result


class TruckBeacons:
    def __init__(self, stage, layer, fleet_root):
        self.stage, self.layer = stage, layer
        self.material_root = Sdf.Path(fleet_root).AppendChild('TruckBeaconMaterials')
        self.materials = {}
        self.mounts = {}
        self.modes = {}

    def retarget(self, stage, layer):
        """Rebind detached beacon handles after their batch is published."""
        paths = {key: (binding.GetPath(), status.GetPath()) for key, (binding, status) in self.mounts.items()}
        self.stage, self.layer = stage, layer
        self.materials = {name: UsdShade.Material.Get(stage, self.material_root.AppendChild(name))
                          for name in self.materials}
        self.mounts = {key: (stage.GetRelationshipAtPath(binding), stage.GetAttributeAtPath(status))
                       for key, (binding, status) in paths.items()}

    def _create_materials(self):
        UsdGeom.Scope.Define(self.stage, self.material_root)
        for name, (color, emission) in COLORS.items():
            path = self.material_root.AppendChild(name)
            material = UsdShade.Material.Define(self.stage, path)
            surface = UsdShade.Shader.Define(self.stage, path.AppendChild('Surface'))
            surface.CreateIdAttr('UsdPreviewSurface')
            surface.CreateInput('diffuseColor', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*color))
            surface.CreateInput('emissiveColor', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*emission))
            surface.CreateInput('roughness', Sdf.ValueTypeNames.Float).Set(.38)
            surface.CreateOutput('surface', Sdf.ValueTypeNames.Token)
            material.CreateSurfaceOutput().ConnectToSource(surface.ConnectableAPI(), 'surface')
            self.materials[name] = material

    def mount(self, key, truck):
        with Usd.EditContext(self.stage, self.layer):
            if not self.materials:
                self._create_materials()
            mesh = UsdGeom.Mesh.Define(self.stage, truck.GetPath().AppendChild('DispatchBeacon'))
            anchor = truck.GetAttribute('vehicle:beaconMountLocal')
            rear = truck.GetAttribute('vehicle:rearBeaconMountLocal')
            if rear:
                points = _aiv_lamps(truck, anchor.Get(), rear.Get())
            else:
                # Detailed tractors have a raised rear mounting rail. Older
                # scenes mount directly on the cab behind the registry decal.
                mount = anchor.Get() if anchor else (0., -2.338, 1.060)
                depth = .055 if anchor else .099
                points = (_bar_points(mount, 0., .039, (.30, depth), (.30, depth)) +
                          _bar_points(mount, .039, .135, (.29, depth * .84), (.26, depth * .63)))
            mesh.CreatePointsAttr(points)
            mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(points))
            # Both ends share one mesh and one lens binding per vehicle.
            bars = len(points) // 16
            mesh.CreateFaceVertexCountsAttr([4] * (12 * bars))
            mesh.CreateFaceVertexIndicesAttr([offset + index for offset in range(0, len(points), 8) for index in FACES])
            mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
            binding = UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim())
            binding.Bind(self.materials['Housing'])
            lens = binding.CreateMaterialBindSubset('Lens', [12 * bar + face for bar in range(bars) for face in range(6, 12)])
            lens_binding = UsdShade.MaterialBindingAPI.Apply(lens.GetPrim())
            lens_binding.Bind(self.materials['Off'])
            status = mesh.GetPrim().CreateAttribute('smartPort:dispatchBeacon', Sdf.ValueTypeNames.Token, custom=True)
            status.Set('Off')
            self.mounts[key] = lens_binding.GetDirectBindingRel(), status
            self.modes[key] = 'Off'

    def update(self, state, waiting, travel, gates):
        modes = dispatch_beacon_states(state, waiting, travel, gates)
        changes = [(key, modes.get(key, 'Off')) for key in self.mounts
                   if self.modes[key] != modes.get(key, 'Off')]
        if not changes:
            return
        with Usd.EditContext(self.stage, self.layer), Sdf.ChangeBlock():
            for key, mode in changes:
                binding, status = self.mounts[key]
                binding.SetTargets([self.materials[mode].GetPath()])
                status.Set(mode)
                self.modes[key] = mode
