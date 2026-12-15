"""Render received TwinState bay maps over the surveyed yard stock."""

import numpy as np
from pxr import Gf, Usd, UsdGeom, Vt

from port_container_markings import (LIGHT_PAINT, artwork, demo_number, stencils,
                                     stock_path, update_stock, write_numbers)

from waigaoqiao_kit_population import HEIGHT, ROOT as STOCK, CONTAINER_LENGTH
from waigaoqiao_runtime import MAP_ROOT, surveyed_bay


ROOT = '/World/RTG220TaskVisuals/Bays'


class SurveyLiveBays:
    def __init__(self, stage, layer):
        self.stage, self.layer = stage, layer
        self.yards = {}
        self.snapshots = {}
        self.reported = {}
        self.omitted_slot = None
        self.switch_slot = None
        self.removed_slots = set()
        self.placed_slots = {}
        self.numbers = {}

    def number(self, slot):
        area, bay, row, tier = slot
        field = self.stage.GetPrimAtPath(stock_path(area))
        base = field.GetAttribute('marking:serialBase').Get() if field else 0
        return self.numbers.get(slot) or demo_number(base + bay * 100 + (7-row) * 10 + tier)

    def identify(self, slot, number):
        if not number or self.numbers.get(slot) == number:
            return
        self.numbers[slot] = number
        area = slot[0]
        if area not in self.yards:
            self.yards[area] = self._record(area)
        self._render(area)

    def _record(self, area):
        source = UsdGeom.PointInstancer.Get(self.stage, f'{STOCK}/Yards/Yard_{area}')
        if not source:
            raise ValueError(f'当前场景缺少 {area} 箱区库存模型')
        record = self.stage.GetPrimAtPath(f'{MAP_ROOT}/Yard_{area}')
        surveyed_rows = record.GetAttribute('iecs:stackRowCenters').Get()
        along = Gf.Vec3d(*record.GetAttribute('iecs:yardAxisEastNorth').Get(), 0.).GetNormalized()
        if len(surveyed_rows) != 6:
            raise ValueError(f'{area} 作业贝缺少六排实测箱位')
        # Survey rows start beside the truck lane at R6. TwinState starts at R1.
        rows = tuple(reversed(surveyed_rows))
        transform = UsdGeom.XformCache().GetLocalToWorldTransform(source.GetPrim())
        inverse = transform.GetInverse()
        types = source.GetProtoIndicesAttr().Get()
        targets = source.GetPrototypesRel().GetTargets()
        stock = [
            (identity, Gf.Dot(transform.Transform(Gf.Vec3d(point)), along),
             CONTAINER_LENGTH[40 if targets[index].name.startswith('C40_') else 20] / 2)
            for identity, point, index in zip(source.GetIdsAttr().Get(), source.GetPositionsAttr().Get(), types)
        ]
        with Usd.EditContext(self.stage, self.layer):
            dest = UsdGeom.PointInstancer.Define(self.stage, f'{ROOT}/Yard_{area}')
            op = dest.AddTransformOp()
            op.Set(transform)
            dest.SetXformOpOrder([op], resetXformStack=True)
            dest.CreatePrototypesRel().SetTargets(targets)
        return source, dest, along, rows, inverse, stock, set(source.GetInvisibleIdsAttr().Get() or ()), targets

    def update(self, area, bay, feet, heights, task_id=None):
        key = area, bay
        existing = self.snapshots.get(key)
        reported = task_id, feet, heights
        # The PLC feed repeats the task's initial map while the move is in
        # progress. Keep the local result until a new map or task arrives.
        if existing is not None and self.reported[key] == reported:
            return
        self.reported[key] = reported
        removed = {slot for slot in self.removed_slots if slot[:2] == key}
        placed = {slot for slot in self.placed_slots if slot[:2] == key}
        self.removed_slots.difference_update(removed)
        for slot in placed:
            del self.placed_slots[slot]
        if existing is not None and existing[2:] == (feet, heights) and not (removed or placed):
            return
        if area not in self.yards:
            self.yards[area] = self._record(area)
        _, _, along, _, _, _, _, _ = self.yards[area]
        if existing is None:
            center = surveyed_bay(self.stage, f'{area}/{bay}')[2]
            station = Gf.Dot(Gf.Vec3d(*center, 0.), along)
        else:
            station = existing[0]
        half = CONTAINER_LENGTH[feet] / 2
        snapshot = (station, half, feet, heights)
        self.snapshots = {other: value for other, value in self.snapshots.items()
                          if other[0] != area or abs(value[0] - station) >= value[1] + half - .05}
        self.snapshots[key] = snapshot
        self._render(area)

    def omit(self, slot):
        previous = self.omitted_slot
        if previous == slot:
            return
        self.omitted_slot = slot
        for area in {item[0] for item in (previous, slot) if item} & self.yards.keys():
            self._render(area)

    def stack_heights(self, slot):
        area, bay, row, _ = slot
        snapshot = self.snapshots.get((area, bay))
        return snapshot[3][row - 1] if snapshot else None

    def slot_position(self, slot, fallback_z):
        area, bay, row, tier = slot
        if area not in self.yards:
            self.yards[area] = self._record(area)
        _, _, along, rows, _, _, _, _ = self.yards[area]
        _, _, center, _ = surveyed_bay(self.stage, f'{area}/{bay}')
        anchor = rows[row - 1]
        floor = anchor + along * Gf.Dot(Gf.Vec3d(*center, 0.) - anchor, along)
        stack = self.stack_heights(slot)
        floor[2] = floor[2] + sum(stack[:tier - 1]) if stack is not None and len(stack) >= tier - 1 else fallback_z
        return floor

    def lift_switch(self, slot):
        previous = self.switch_slot
        if slot == previous:
            return
        self.switch_slot = slot
        for area in {item[0] for item in (previous, slot) if item} & self.yards.keys():
            self._render(area)

    def land_switch(self, source, target, feet, height, floor):
        self.numbers[target] = self.number(source)
        self.numbers.pop(source, None)
        source_stack = self.stack_heights(source)
        if source_stack and len(source_stack) == source[3]:
            self._replace_stack(source, source_stack[:-1])
        if source_stack is None:
            self.removed_slots.add(source)
        self.placed_slots.pop(source, None)

        self._place_box(target, feet, height, floor)
        self.switch_slot = None
        for area in {source[0], target[0]}:
            self._render(area)

    def land_box(self, target, feet, height, floor, number=None):
        if number:
            self.numbers[target] = number
        self._place_box(target, feet, height, floor)
        self._render(target[0])

    def _place_box(self, target, feet, height, floor):
        target_stack = self.stack_heights(target)
        if target_stack is not None and len(target_stack) >= target[3] - 1:
            tier = target[3] - 1
            self._replace_stack(target, (*target_stack[:tier], height, *target_stack[tier + 1:]))
            self.placed_slots.pop(target, None)
        else:
            # Keep the observed landing when there is no complete stack map.
            self.placed_slots[target] = feet, height, floor
        self.removed_slots.discard(target)

    def _replace_stack(self, slot, values):
        area, bay, row, _ = slot
        station, half, feet, heights = self.snapshots[area, bay]
        index = row - 1
        self.snapshots[area, bay] = station, half, feet, (*heights[:index], values, *heights[index + 1:])

    def _render(self, area):
        source, dest, along, rows, inverse, stock, original_hidden, targets = self.yards[area]
        snapshots = [(bay, entry) for (yard, bay), entry in self.snapshots.items() if yard == area]
        hidden = original_hidden | {identity for identity, station, half in stock
                                    if any(abs(station - s) < half + span - .05 for _, (s, span, _, _) in snapshots)}
        suppressed = self.removed_slots | self.placed_slots.keys()
        suppressed.update(slot for slot in (self.switch_slot, self.omitted_slot) if slot)
        # Static survey inventory counts from the lane (R6 first).
        hidden.update(bay * 100 + (7 - row) * 10 + tier for yard, bay, row, tier in suppressed if yard == area)
        positions, scales, types, ids = [], [], [], []
        for bay, (station, _, feet, heights) in sorted(snapshots):
            choices = [i for i, path in enumerate(targets) if path.name.startswith(f'C{feet}_')]
            for row_index, levels in enumerate(heights, 1):
                row = rows[row_index - 1]
                floor = row + along * (station - Gf.Dot(row, along))
                for tier, height in enumerate(levels, 1):
                    if (area, bay, row_index, tier) not in (self.omitted_slot, self.switch_slot):
                        identity = bay * 100 + row_index * 10 + tier
                        positions.append(Gf.Vec3f(inverse.Transform(floor)))
                        scales.append(Gf.Vec3f(1., 1., height / HEIGHT))
                        types.append(choices[identity % len(choices)])
                        ids.append(identity)
                    floor += Gf.Vec3d(0., 0., height)
        for slot, (feet, height, floor) in self.placed_slots.items():
            yard, bay, row, tier = slot
            if yard != area or slot in (self.switch_slot, self.omitted_slot):
                continue
            identity = bay * 100 + row * 10 + tier
            choices = [i for i, path in enumerate(targets) if path.name.startswith(f'C{feet}_')]
            positions.append(Gf.Vec3f(inverse.Transform(floor)))
            scales.append(Gf.Vec3f(1., 1., height / HEIGHT))
            types.append(choices[identity % len(choices)])
            ids.append(identity)
        with Usd.EditContext(self.stage, self.layer):
            source.CreateInvisibleIdsAttr().Set(Vt.Int64Array(sorted(hidden)))
            dest.CreatePositionsAttr().Set(Vt.Vec3fArray(positions))
            dest.CreateScalesAttr().Set(Vt.Vec3fArray(scales))
            dest.CreateProtoIndicesAttr().Set(Vt.IntArray(types))
            dest.CreateIdsAttr().Set(Vt.Int64Array(ids))
            if positions:
                extent = dest.ComputeExtentAtTime(Usd.TimeCode.Default(), Usd.TimeCode.Default())
                dest.CreateExtentAttr().Set(extent)
            else:
                dest.CreateExtentAttr().Set(Vt.Vec3fArray())
            # Clear only this session's previous mask. The original serials
            # reappear automatically when a snapshot no longer covers them.
            field = self.stage.GetPrimAtPath(stock_path(area))
            if field:
                field.GetAttribute('primvars:st:indices').Clear()
                replacements = {bay*100 + (7-row)*10 + tier: value
                                for (yard, bay, row, tier), value in self.numbers.items() if yard == area}
                replacements.update(dict.fromkeys(hidden, ''))
                update_stock(self.stage, field.GetPath(), replacements)
            points, codes = [], []
            for key, point, scale, index in zip(ids, positions, scales, types):
                model = targets[index].name
                text = self.number((area, key//100, key//10 % 10, key % 10))
                codes.append(artwork(text, model.endswith(LIGHT_PAINT), int(model[1:3]), scale[2]*HEIGHT))
                points.append(stencils(int(model[1:3]), len(text), scale[2]) * np.asarray(scale) + np.asarray(point))
            labels = write_numbers(self.stage, f'{ROOT}/Numbers_{area}',
                                   np.vstack(points) if points else [], codes)
            if not labels.GetOrderedXformOps():
                labels.AddTransformOp().Set(inverse.GetInverse())
                labels.SetResetXformStack(True)
