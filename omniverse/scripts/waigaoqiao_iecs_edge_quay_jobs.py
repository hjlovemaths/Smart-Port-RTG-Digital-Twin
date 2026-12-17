"""Calibrated 20-foot ship/truck handoffs for the local IECS workbench."""

from bisect import bisect_right
import math
import time

from pxr import Gf, Sdf, Tf, Usd, UsdGeom
from smartport.agent_panel import imported_sts
from smartport.agent_panel.imported_sts_spreader import LOCK_WIDTH
from port_container_markings import ship_path, update_stock

HEIGHT = 2.591


class EdgeQuayJobs:
    def __init__(self, scene):
        self.scene = scene
        self.plans = {}
        self.active = {}
        self.axes = {}
        self.lock_angles = {}
        self.cargo_layer = None

    def _axis_reference(self, crane):
        locks = crane.spreader.roof_points()
        current = sum(locks, Gf.Vec3d(0.)) / len(locks)
        base = imported_sts.positions(crane.spreader.root.GetParent().GetParent())
        return current, base

    def _target_axes(self, crane, point, reference=None):
        current, base = reference or self._axis_reference(crane)
        delta = point - current
        axes = (base['gantry'] + Gf.Dot(delta, crane.gantry),
                base['trolley'] + Gf.Dot(delta, crane.trolley), base['hoist'] + delta[2])
        if any(not lo <= value <= hi for value, (lo, hi) in zip(axes, crane.limits.values())):
            raise ValueError(f'{crane.path} 无法到达交接位 {tuple(round(x, 2) for x in point)}')
        return axes

    def _survey_deck(self, vessel):
        top = {}
        deadline = time.perf_counter() + .003
        for bay in vessel.GetChild('Model').GetChildren():
            if not bay.GetName().startswith('Bay'):
                continue
            contents = iter(Usd.PrimRange(bay, Usd.TraverseInstanceProxies()))
            for box in contents:
                if time.perf_counter() >= deadline:
                    yield
                    deadline = time.perf_counter() + .003
                if not box.HasAttribute('ship:location'):
                    continue
                contents.PruneChildren()
                row = box.GetAttribute('ship:row').Get()
                tier = box.GetAttribute('ship:tier').Get()
                if row is None or tier is None or tier < 82 or not UsdGeom.Imageable(box):
                    continue
                key = bay.GetName(), row
                if tier > top.get(key, (-1, None))[0]:
                    top[key] = tier, box
        bbox = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default', 'render'])
        deck = []
        for _, box in top.values():
            if time.perf_counter() >= deadline:
                yield
                deadline = time.perf_counter() + .003
            if UsdGeom.Imageable(box).ComputeVisibility() == UsdGeom.Tokens.invisible:
                continue
            bounds = bbox.ComputeWorldBound(box).ComputeAlignedRange()
            if bounds.IsEmpty():
                continue
            deck.append((box, bounds))
        return deck

    def _berth(self, crane, loading, reserved, decks, reference, deck, location=None):
        stage = self.scene.stage
        root = stage.GetPrimAtPath(crane.path)
        path = root.GetAttribute('sts:servingVessel').Get()
        vessel = stage.GetPrimAtPath(path)
        if not vessel:
            raise ValueError(f'{root.GetName()} 没有标定作业船舶')
        if path not in decks:
            decks[path] = yield from self._survey_deck(vessel)
        candidates = []
        for box, bounds in decks[path]:
            if box.GetPath() in reserved:
                continue
            stock_slot = box.GetAttribute('ship:location').Get()
            slot = stock_slot[:-2] + f'{int(stock_slot[-2:])+2:02}' if loading else stock_slot
            if location and slot != location:
                continue
            floor = bounds.GetMidpoint()
            floor[2] = bounds.GetMax()[2]
            short = box.GetAttribute('ship:sizeFt').Get() == 20
            if not short:
                continue
            shift = Gf.Dot(deck - floor, crane.gantry) if deck is not None else 0.
            # Lock onto the surveyed stock center at the truck's gantry station.
            if abs(shift) > .005 or (not loading and box.IsInstanceProxy()):
                continue
            floor += crane.gantry * shift
            if not loading:
                floor[2] = bounds.GetMin()[2]
            point = floor + Gf.Vec3d(0, 0, HEIGHT)
            try:
                axes = self._target_axes(crane, point, reference)
            except ValueError:
                continue
            candidates.append((abs(axes[0]), box.GetPath().pathString, floor))
        if not candidates:
            raise ValueError(f'{root.GetName()} 没有可达的船上联测箱位')
        _, stock, floor = min(candidates)
        reserved.add(stage.GetPrimAtPath(stock).GetPath())
        return floor, stock, [bounds for _, bounds in decks[path]]

    @staticmethod
    def _transfer_roof(crane, source, target, surfaces):
        directions = crane.gantry, crane.trolley
        corridor = []
        for axis, margin in zip(directions, (3.2, 1.4)):
            a, b = sorted((Gf.Dot(source, axis), Gf.Dot(target, axis)))
            corridor.append((axis, Gf.Vec3d(*(abs(v) for v in axis)), a-margin, b+margin))
        clear = max(24., source[2] + HEIGHT + 3.4, target[2] + HEIGHT + 3.4)
        for bounds in surfaces:
            center, half = bounds.GetMidpoint(), bounds.GetSize() * .5
            for axis, absolute, low, high in corridor:
                position, radius = Gf.Dot(center, axis), Gf.Dot(half, absolute)
                if position + radius < low or position - radius > high:
                    break
            else:
                clear = max(clear, bounds.GetMax()[2] + HEIGHT + .6)
        return clear

    def prepare(self, batch, timings):
        layers = self.scene.layer.subLayerPaths
        if self.cargo_layer:
            layers.remove(self.cargo_layer.identifier)
        self.cargo_layer = Sdf.Layer.CreateAnonymous('edge_job_ship_boxes.usda')
        layers.insert(0, self.cargo_layer.identifier)
        self.plans.clear()
        self.active.clear()
        reserved = set()
        decks = {}
        for order in batch['orders']:
            key = order.get('qc')
            if not key:
                continue
            step = next(step for step in order['steps'] if step['device'] == key)
            crane = self.scene.cranes[key][0]
            vehicle = order['vehicle']
            dock = self.scene.quay_lanes.dock(order)
            x, y, ground, yaw = dock
            seat = self.scene.trucks.short_slot_forward('front')
            deck = Gf.Vec3d(x + math.cos(yaw) * seat, y + math.sin(yaw) * seat,
                           ground + self.scene.trucks.deck_height_for(vehicle))
            loading = order['flow'] == 'load'
            reference = self._axis_reference(crane)
            berth, stock, surfaces = yield from self._berth(
                crane, loading, reserved, decks, reference, deck, order['target' if loading else 'source'])
            source, target = (deck, berth) if loading else (berth, deck)
            source_roof, target_roof = [floor + Gf.Vec3d(0., 0., HEIGHT) for floor in (source, target)]
            clear = self._transfer_roof(crane, source, target, surfaces)
            high = lambda p: Gf.Vec3d(p[0], p[1], clear)
            pick, pick_high, drop_high, drop = [self._target_axes(crane, point, reference)
                for point in (source_roof, high(source_roof), high(target_roof), target_roof)]
            if abs(pick[0] - drop[0]) > 1e-6:
                raise ValueError(f'{key} 船位与集卡停车位未对齐，禁止吊箱移动大车')
            pick_high = (pick[0], *pick_high[1:])
            drop_high = (pick[0], *drop_high[1:])
            drop = (pick[0], *drop[1:])
            start = self.axes.get(key) or tuple(crane.state.values())
            poses = [start, (*start[:2], pick_high[2]), pick_high, pick, pick, pick_high,
                     drop_high, drop_high, drop, drop, drop_high]
            weights = []
            for index, (a, b) in enumerate(zip(poses, poses[1:])):
                weights.append(.65 if index in (3, 8) else max(.01, max(
                    abs(v - u) / speed for u, v, speed in zip(a, b, imported_sts.SPEEDS_M_PER_S.values()))))
            # At .7 the loaded spreader is already above the receiving position.
            # Only the device's synchronous landing response unlocks the descent.
            before, after = sum(weights[:7]), sum(weights[7:])
            total = max(before / .7, after / .3)
            stops = [0.]
            for index, weight in enumerate(weights):
                stops.append(stops[-1] + weight * (.7 / before if index < 7 else .3 / after))
            stops[7], stops[-1] = .7, 1.
            command = step['command_id']
            self.plans[command] = dict(order=order, poses=poses, stops=stops, source=source, target=target,
                                       vehicle=vehicle, loading=loading, yaw=yaw, stock=stock, dock=dock)
            slot = self.scene.stage.GetPrimAtPath(stock).GetAttribute('ship:location').Get()
            self.plans[command]['ship_slot'] = slot[:-2] + f'{int(slot[-2:])+2:02}' if loading else slot
            if loading:
                self.plans[command]['stock'] = None
            else:
                self.scene.cargo_sources[order['container']] = stock + '/Geometry'
            self.plans[command]['cargo'] = self._cargo(self.plans[command], command)
            self.plans[command]['duration'] = total
            timings[command] = total
            yield

    def _cargo(self, plan, command):
        scene = self.scene
        path = '/World/WaigaoqiaoEdgeFleet/QuayHandoffs/' + Tf.MakeValidIdentifier(command)
        with Usd.EditContext(scene.stage, self.cargo_layer):
            if plan['stock']:
                # Create only the attribute spec. The original ship box stays
                # visible until the spreader reaches the checked pickup pose.
                stock = UsdGeom.Imageable(scene.stage.GetPrimAtPath(plan['stock']))
                plan['stock_visibility'] = stock.CreateVisibilityAttr()
                plan['stencil'] = ship_path(stock.GetPrim()), int(stock.GetPrim().GetAttribute('ship:location').Get())
                field, slot = plan['stencil']
                update_stock(scene.stage, field, {slot: plan['order']['container']})
            cargo = UsdGeom.Xform.Define(scene.stage, path)
            cargo.CreateVisibilityAttr().Set(UsdGeom.Tokens.invisible)
            scene.bind_cargo_model(cargo, plan['order']['container'])
            cargo.GetPrim().SetDisplayName(plan['order']['container'])
            op = cargo.AddTransformOp()

        return cargo, op

    @staticmethod
    def _verify_contact(crane, floor, yaw):
        from rtg_cad_telescope import LOCK_PITCH

        along = Gf.Vec3d(math.cos(yaw), math.sin(yaw), 0.)
        across = Gf.Vec3d(-along[1], along[0], 0.)
        roof = floor + Gf.Vec3d(0., 0., HEIGHT)
        corners = [roof + along * (a * LOCK_PITCH[20] / 2.) + across * (b * LOCK_WIDTH / 2.)
                   for a in (-1, 1) for b in (-1, 1)]
        if any(min((pin - corner).GetLength() for corner in corners) > .06
               for pin in crane.spreader.roof_points()):
            raise ValueError(f'{crane.path} 的吊具四角锁头未与箱孔对齐')

    def preposition(self, command, seconds):
        """Stop at the high point over the source, before lowering or locking."""
        plan = self.plans[command]
        key = plan['order']['qc']
        end = plan['stops'][2] * plan['duration']
        elapsed = min(seconds, end)
        progress = elapsed / plan['duration']
        index = 0 if progress < plan['stops'][1] else 1
        a, b = plan['stops'][index:index+2]
        u, v = plan['poses'][index:index+2]
        axes = tuple(x + (y-x)*(progress-a)/(b-a) for x, y in zip(u, v))
        if self.axes.get(key) != axes:
            crane = self.scene.cranes[key][0]
            with Sdf.ChangeBlock():
                crane.set_axes(*axes)
                if self.lock_angles.get(key) != 0.:
                    crane.spreader.apply(0., 20)
                    self.lock_angles[key] = 0.
            self.axes[key] = axes
        return elapsed, end

    def apply(self, row):
        command = row['commandId']
        key = row['id']
        plan = self.plans[command]
        progress = row['requested_progress']
        previous = self.active.get(command)
        if previous and previous[0] == progress:
            return progress, 0
        scene = self.scene
        crane = scene.cranes[key][0]
        if not previous:
            truck = scene.trucks.vehicles.get(plan['vehicle'])
            x, y, ground, yaw = plan['dock']
            dock = Gf.Vec3d(x, y, ground + scene.trucks.deck_height_for(plan['vehicle']))
            if not truck or (truck['floor'] - dock).GetLength() > .06 or abs(math.sin(truck['heading'] - yaw)) > .015:
                raise ValueError(f'{key} 等待 {plan["vehicle"]} 在岸桥作业车道停车对位')
        times, poses = plan['stops'], plan['poses']
        prior = previous[0] if previous else 0.
        for boundary, floor in ((4, plan['source']), (9, plan['target'])):
            if prior < times[boundary] <= progress:
                with Sdf.ChangeBlock():
                    crane.set_axes(*poses[boundary])
                self._verify_contact(crane, floor, plan['yaw'])
        cargo, op = previous[1:] if previous else plan['cargo']
        index = min(bisect_right(times, progress) - 1, len(times) - 2)
        fraction = (progress - times[index]) / (times[index + 1] - times[index])
        axes = tuple(a + (b-a)*fraction for a, b in zip(poses[index], poses[index+1]))
        lock = 90. * (fraction if index == 3 else 1. - fraction if index == 8 else int(4 <= index < 8))
        # The 20 ft gear inherits hoist motion. Its local transforms change
        # only while turning the locks. Publish before reading roof points.
        with Sdf.ChangeBlock():
            crane.set_axes(*axes)
            if not previous or self.lock_angles.get(key) != lock:
                crane.spreader.apply(lock, 20)
                self.lock_angles[key] = lock
        self.axes[key] = axes
        live = times[4] <= progress < times[9]
        picked = prior < times[4] <= progress
        released = prior < times[9] <= progress
        place = plan['loading'] and released
        if live:
            locks = crane.spreader.roof_points()
            floor = sum(locks, Gf.Vec3d(0.)) / len(locks) - Gf.Vec3d(0., 0., HEIGHT)
        elif place:
            floor = plan['target']
        show = live or (plan['loading'] and progress >= times[9])
        was_visible = times[4] <= prior and (plan['loading'] or prior < times[9])
        if live or picked or released or show != was_visible:
            visibility = cargo.GetVisibilityAttr()
            with Usd.EditContext(scene.stage, self.cargo_layer), Sdf.ChangeBlock():
                if plan['stock'] and picked:
                    plan['stock_visibility'].Set(UsdGeom.Tokens.invisible)
                    field, slot = plan['stencil']
                    update_stock(scene.stage, field, {slot: ''})
                if live or place:
                    op.Set(Gf.Matrix4d(1.).SetRotate(Gf.Rotation(Gf.Vec3d.ZAxis(), math.degrees(plan['yaw']) + 90.)) *
                           Gf.Matrix4d(1.).SetTranslate(floor))
                if show != was_visible:
                    visibility.Set(UsdGeom.Tokens.inherited if show else UsdGeom.Tokens.invisible)
        if plan['loading'] and picked:
            scene.show_load(plan['vehicle'], None)
        if not plan['loading'] and released:
            scene.show_load(plan['vehicle'], plan['order']['container'])
        self.active[command] = progress, cargo, op
        return progress, 1
