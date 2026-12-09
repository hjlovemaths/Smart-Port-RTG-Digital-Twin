"""Place registered yard vehicles in the surveyed parking lot's spare stalls."""
from math import degrees

from pxr import Gf, Sdf, Tf, Usd, UsdGeom

from build_waigaoqiao_parking import PARKING_PATH, ROAD_Z, ROWS, STALL_ANGLE, STALL_COUNT, STALL_PITCH, STALL_START


PARKED_TYPES = {
    'aiv': ('AGV', 'AGV001', 'AIV-managed-'),
    'internal_truck': ('Truck', 'T001', 'ITT-managed-'),
}
REGISTERED_PREFIXES = tuple(prefix for _, _, prefix in PARKED_TYPES.values())


def _vacant_stalls(group):
    for row in ROWS:
        # Use the reserve row so the existing dispatch bays and manoeuvres remain clear.
        if row.group != group or (group == 'Truck' and row.faces_south):
            continue
        yaw = 90. - degrees(STALL_ANGLE) + (0. if row.faces_south else 180.)
        y = (row.bottom + row.top) / 2
        for index in range(STALL_COUNT):
            if index not in row.occupied:
                yield STALL_START + (index + .5) * STALL_PITCH, y, yaw


class RegisteredParking:
    def __init__(self, stage, layer, store):
        self.stage, self.layer, self.store = stage, layer, store
        self.parked = {}

    def sync(self, profiles):
        desired = {}
        for profile in profiles:
            vehicle_type = profile['vehicle_type']
            scene_id = profile['scene_id']
            if (profile['category'] == 'vehicle' and vehicle_type in PARKED_TYPES
                    and (scene_id is None or scene_id.startswith(REGISTERED_PREFIXES))):
                key = scene_id or PARKED_TYPES[vehicle_type][2] + profile['id']
                desired[vehicle_type, key] = profile

        changed = False
        with Usd.EditContext(self.stage, self.layer):
            for key in self.parked.keys() - desired.keys():
                path, _ = self.parked.pop(key)
                self.stage.RemovePrim(path)
                changed = True

            occupied = {stall for _, stall in self.parked.values()}
            for vehicle_type, (group, sample, _) in PARKED_TYPES.items():
                fleet = f'{PARKING_PATH}/{group}Fleet'
                template = self.stage.GetPrimAtPath(f'{fleet}/{sample}/Body')
                if not template:
                    continue
                available = iter(stall for stall in _vacant_stalls(group) if stall not in occupied)
                for identity, profile in desired.items():
                    kind, key = identity
                    if kind != vehicle_type or identity in self.parked:
                        continue
                    stall = next(available, None)
                    if stall is None:
                        break
                    if profile['scene_id'] is None and not self.store.bind_parked_vehicle(profile['id'], key, kind):
                        continue
                    path = fleet + '/' + Tf.MakeValidIdentifier(key)
                    try:
                        self._park(path, template, key, profile, stall)
                    except Exception:
                        self.stage.RemovePrim(path)
                        raise
                    self.parked[identity] = (path, stall)
                    changed = True
        return changed

    def _park(self, path, template, key, profile, stall):
        x, y, yaw = stall
        vehicle = UsdGeom.Xform.Define(self.stage, path)
        vehicle.AddTranslateOp().Set(Gf.Vec3d(x, y, ROAD_Z))
        vehicle.AddRotateZOp().Set(yaw)
        prim = vehicle.GetPrim()
        for attribute, value in (('smartPort:deviceId', key), ('vehicle:number', profile['number']),
                                 ('vehicle:type', profile['vehicle_type'])):
            prim.CreateAttribute(attribute, Sdf.ValueTypeNames.String, custom=True).Set(value)
        size = template.GetParent().GetAttribute('parking:vehicleSize').Get()
        prim.CreateAttribute('parking:vehicleSize', Sdf.ValueTypeNames.Double2, custom=True).Set(size)
        body = self.stage.DefinePrim(path + '/Body', 'Xform')
        body.GetReferences().AddInternalReference(template.GetPath())
        body.SetInstanceable(True)
