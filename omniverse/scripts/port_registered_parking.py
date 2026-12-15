"""Place registered yard vehicles in the surveyed parking lot's spare stalls."""
from math import degrees

from pxr import Gf, Sdf, Tf, Usd, UsdGeom

from build_waigaoqiao_parking import PARKING_PATH, ROAD_Z, ROWS, STALL_ANGLE, STALL_COUNT, STALL_PITCH, STALL_START, extra_truck_stalls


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


def aiv_frame(stage):
    # Asset axes are Y-up, with the flat loading pads at Y=243.2.
    # Preserve the tyre contact plane and align the pads with the ITK deck.
    from waigaoqiao_iecs_vehicles import TRUCK, TRUCK_RECORD, world
    record = stage.GetPrimAtPath(TRUCK_RECORD)
    deck = world(stage.GetPrimAtPath(TRUCK)).Transform(record.GetAttribute('vehicle:deckCenterLocal').Get())
    height = deck[2] - record.GetAttribute('smartPort:siteAnchor').Get()[2]
    frame = UsdGeom.Xformable(stage.GetPrimAtPath(PARKING_PATH + '/AGVFleet/AGV001/Body')).GetLocalTransformation()
    return frame * Gf.Matrix4d().SetScale(Gf.Vec3d(1., 1., height/frame.Transform(Gf.Vec3d(0.,243.2,0.))[2]))


def dispatch_profiles(store):
    """Keep the routing slots independent of the operator's editable names."""
    ids = [f'WQ-ITT-{n:02}' if n <= 12 else f'ITK{n:03}' for n in range(1, 21)]
    store.ensure_scene_devices([dict(category='vehicle', scene_id=key, number=key,
                                     vehicle_type='internal_truck') for key in ids] +
                               [dict(category='vehicle', scene_id=f'AIV{n:03}', number=f'AIV{n:03}',
                                     vehicle_type='aiv') for n in range(1, 5)])
    by_id = {r['scene_id']: r for r in store.list_devices() if r['category']=='vehicle'}
    if any(key not in by_id or by_id[key]['vehicle_type'] != 'internal_truck' for key in ids):
        raise ValueError('请检查设备管理中的停车场内集卡编号和车型')
    aivs = store.bind_iecs_vehicles({f'AIV{n:02}': 'aiv' for n in range(1, 11)})
    roster = [by_id[key] for key in ids] + [aivs[f'AIV{n:02}'] for n in range(1, 11)]
    return {f'AIV{n:02}': profile for n, profile in enumerate(roster, 1)}


class RegisteredParking:
    def __init__(self, stage, layer, store):
        self.stage, self.layer, self.store = stage, layer, store
        self.parked = {}
        self.reserved = set()
        self.roster = set()
        if stage.GetPrimAtPath('/ParkingVehicleAssets/AGV') and stage.GetPrimAtPath('/ParkingVehicleAssets/Truck/Components'):
            self._initial_fleet(dispatch_profiles(store))

    def _initial_fleet(self, profiles):
        from waigaoqiao_iecs_routes import PARKING_DECK_OFFSET
        from math import cos, sin
        self.roster = {row['scene_id'] for row in profiles.values()}
        self.aiv_frame = aiv_frame(self.stage)
        with Usd.EditContext(self.stage, self.layer):
            for name in ('TruckNumberPaint', 'AGVNumberPaint'):
                paint = self.stage.GetPrimAtPath(PARKING_PATH + '/' + name)
                if paint:
                    UsdGeom.Imageable(paint).CreateVisibilityAttr().Set('invisible')
            color = self.stage.GetPrimAtPath('/ParkingVehicleAssets/AGV/BodyPaint/PreviewSurface')
            color.GetAttribute('inputs:diffuseColor').Set(Gf.Vec3f(.015, .19, .82))
            for n, (x, y, heading) in enumerate(extra_truck_stalls(18), 13):
                profile = profiles[f'AIV{n:02}']
                kind = profile['vehicle_type']
                group, sample, _ = PARKED_TYPES[kind]
                fleet = f'{PARKING_PATH}/{group}Fleet'
                yaw = degrees(heading) + 90.
                self.reserved.add((round(x, 4), y))
                if kind == 'aiv':
                    x -= PARKING_DECK_OFFSET * cos(heading)
                    y -= PARKING_DECK_OFFSET * sin(heading)
                name = f'T{n:03}' if n <= 20 else f'AGV{n-20:03}'
                path = fleet + '/' + name
                prim = self.stage.GetPrimAtPath(path)
                if prim:
                    prim.GetAttribute('xformOp:translate').Set(Gf.Vec3d(x, y, ROAD_Z))
                    prim.GetAttribute('xformOp:rotateZ').Set(yaw)
                    prim.GetAttribute('smartPort:deviceId').Set(profile['scene_id'])
                else:
                    template = self.stage.GetPrimAtPath(f'{fleet}/{sample}/Body')
                    self._park(path, template, profile['scene_id'], profile, (x, y, yaw))
                    prim = self.stage.GetPrimAtPath(path)
                    body = prim.GetChild('Body')
                    body.GetReferences().SetReferences([Sdf.Reference('', '/ParkingVehicleAssets/' + group)])
                    if kind == 'internal_truck':
                        UsdGeom.Xformable(body).MakeMatrixXform().Set(UsdGeom.Xformable(template).GetLocalTransformation())
                prim.CreateAttribute('parking:edgeReserve', Sdf.ValueTypeNames.Bool).Set(True)
                if kind == 'aiv':
                    body = UsdGeom.Xformable(prim.GetChild('Body'))
                    body.MakeMatrixXform().Set(self.aiv_frame)

    def sync(self, profiles):
        desired = {}
        for profile in profiles:
            vehicle_type = profile['vehicle_type']
            scene_id = profile['scene_id']
            if (profile['category'] == 'vehicle' and vehicle_type in PARKED_TYPES
                    and scene_id not in self.roster and (scene_id is None or scene_id.startswith(REGISTERED_PREFIXES))):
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
                available = iter(stall for stall in _vacant_stalls(group) if stall not in occupied and (round(stall[0], 4), stall[1]) not in self.reserved)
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
