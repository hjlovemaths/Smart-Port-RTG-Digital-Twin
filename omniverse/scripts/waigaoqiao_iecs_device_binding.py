"""Bind protocol aliases to device management records without renaming equipment."""
from pxr import Sdf, Tf, UsdGeom

from build_waigaoqiao_parking import PARKING_PATH
from port_equipment_labels import equipment
from usd_motion_properties import attribute_spec
from webrtc_device_store import SCENE_ID


class EdgeEquipmentBinding:
    def __init__(self, stage, layer, store):
        self.stage, self.layer, self.store = stage, layer, store
        self.profiles = {}
        self.executor = None

    def prepare(self, scene, aliases):
        # Freeze protocol-to-device identity for the run. Scene records for
        # the deployed cranes already carry their equipment management keys.
        cranes = {str(path): (key, 'sts') for key, path in scene.paths.items() if key.startswith('STS')}
        cranes.update({str(site.rig): (key, 'rtg') for key, site in scene.yard_sites.items()})
        identities = {str(prim.GetPath()): identity for identity, _, prim, _ in equipment(self.stage, parked=False)}
        scene_ids = {alias: (category, identities.get(path) or self.stage.GetPrimAtPath(path).GetName())
                     for path, (alias, category) in cranes.items()}
        if self.executor is None:
            cranes, vehicles = self._register(scene_ids, aliases)
        else:
            # Registry I/O can complete while the road worker builds its index.
            future = self.executor.submit(self._register, scene_ids, aliases)
            while not future.done():
                yield 'waiting'
            cranes, vehicles = future.result()
        self.profiles.update(cranes)
        self.profiles.update(vehicles)

    def _register(self, scene_ids, aliases):
        self.store.ensure_scene_devices(dict(scene_id=identity, number=identity, category=category)
                                        for category, identity in scene_ids.values())
        managed = self.store.list_devices()
        by_scene = {(row['category'], row['scene_id']): row for row in managed}
        cranes = {alias: by_scene[identity] for alias, identity in scene_ids.items() if identity in by_scene}
        from port_registered_parking import dispatch_profiles
        profiles = dispatch_profiles(self.store)
        profiles.update(self.store.bind_iecs_vehicles({k:v for k,v in aliases.items() if k not in profiles}))
        return cranes, profiles

    def bind(self, aliases):
        new = {alias: kind for alias, kind in aliases.items()
               if alias not in self.profiles and SCENE_ID.fullmatch(alias)}
        if not new:
            return
        profiles = self.store.bind_iecs_vehicles(new)
        self.profiles.update(profiles)
        self.hide_originals(profiles, self.layer)

    def hide_originals(self, profiles, layer):
        identities = {profile['scene_id'] for profile in profiles.values() if profile['category'] == 'vehicle'}
        hidden = {prim.GetPath() for identity, category, prim, _ in equipment(self.stage)
                  if category == 'vehicle' and identity in identities and prim}
        # RegisteredParking can mount a managed original on a later tick.
        hidden.update(Sdf.Path(PARKING_PATH + '/AGVFleet/' + Tf.MakeValidIdentifier(identity))
                      for identity in identities if identity.startswith('AIV-managed-'))
        for name in ('AGVNumberPaint', 'AIVNumberPaint'):
            if prim := self.stage.GetPrimAtPath(PARKING_PATH + '/' + name):
                hidden.add(prim.GetPath())
        with Sdf.ChangeBlock():
            for path in hidden:
                attr = attribute_spec(layer, path.AppendProperty('visibility'), Sdf.ValueTypeNames.Token)
                attr.default = UsdGeom.Tokens.invisible

    def state(self, paths):
        bindings = {}
        for alias, profile in self.profiles.items():
            number = profile['number']
            label = profile['name'] or number
            if path := paths.get(alias):
                prim = self.stage.GetPrimAtPath(path)
                if prim and prim.GetName() == 'Operating':
                    prim = prim.GetParent()
                if prim:
                    if registered := prim.GetAttribute('smartPort:registryNumber'):
                        if current := registered.Get():
                            number = current
                            label = prim.GetDisplayName() or label
            bindings[alias] = dict(registry_id=profile['id'], scene_id=profile['scene_id'],
                                   registry_number=number, display_name=label, vehicle_type=profile.get('vehicle_type',''))
        return bindings
