"""Read-only samples of the Waisi yard, taken on the Kit thread (ENU metres)."""

import numpy as np
from pxr import Gf, UsdGeom

from port_container_markings import COLUMNS, DIGITS, FACES, GLYPHS, HEIGHT, STRIDE, stock_path
from waigaoqiao_runtime import MAP_ROOT, YARD_POPULATION, device_records


LIVE_STOCK = '/World/RTG220TaskVisuals/Bays'
JOB_BOXES = '/World/WaigaoqiaoEdgeFleet/YardJobBoxes'
# Waisi operating CAD: spreader contact line projected onto the carriage underside.
SENSOR_MOUNT = Gf.Vec3d(1.078, 0., 17.624)


def _visible(prim):
    return bool(prim and prim.IsActive() and prim.IsLoaded()
                and UsdGeom.Imageable(prim).ComputeVisibility() != UsdGeom.Tokens.invisible)


def _devices(stage, cache, selected=None):
    if not stage or not stage.GetPrimAtPath(MAP_ROOT):
        raise ValueError('请先在 Omniverse 打开外四码头堆场场景。')
    for record, rig in device_records(stage):
        if not record.GetName().startswith('RTG_'):
            continue
        identity = record.GetAttribute('smartPort:deviceId').Get() or record.GetName()
        if selected is not None and selected != identity:
            continue
        if not rig.GetAttribute('smartPort:guideFitted').Get() or not _visible(rig):
            continue
        area = rig.GetAttribute('smartPort:liveYard').Get() or rig.GetAttribute('smartPort:siteArea').Get()
        if not area:
            continue
        # The edge fleet keeps an animated anchor under the original equipment path.
        operating = rig.GetChild('Operating')
        model = operating if _visible(operating) else rig
        origin = cache.GetLocalToWorldTransform(model).ExtractTranslation()
        yield dict(id=identity, area=area, position=list(origin)), model


def catalog(stage):
    """List the guide-aligned RTGs, retaining their stable scene IDs across moves."""
    devices = [entry for entry, _ in _devices(stage, UsdGeom.XformCache())]
    if not devices:
        raise ValueError('当前场景没有已标定的可用 RTG。')
    return sorted(devices, key=lambda entry: (entry['id'] != 'RTG_220', entry['id']))


def _trolley(model, cache):
    transform = cache.GetLocalToWorldTransform(model)
    # EdgeYardInstances batches frame, trolley, spreader, then ropes and locks.
    first = model.GetAttribute('iecs:firstInstance').Get()
    if first is not None:
        targets = model.GetRelationship('iecs:renderInstances').GetTargets()
        fleet = model.GetStage().GetPrimAtPath(targets[0]) if targets else None
        positions = fleet.GetAttribute('positions').Get() if fleet else None
        if not positions or not 0 <= first < len(positions) - 1:
            raise ValueError('RTG 小车实例尚未就绪。')
        base = cache.GetLocalToWorldTransform(fleet).Transform(Gf.Vec3d(positions[first + 1]))
        return list(base + transform.TransformDir(SENSOR_MOUNT))
    trolley = model.GetChild('Trolley')
    if trolley:
        transform = cache.GetLocalToWorldTransform(trolley)
    return list(transform.Transform(SENSOR_MOUNT))


def _slots(yard, origin):
    axis = yard.GetAttribute('iecs:yardAxisEastNorth').Get()
    rows = yard.GetAttribute('iecs:stackRowCenters').Get()
    numbers = yard.GetAttribute('iecs:bayNumbers').Get()
    centers = yard.GetAttribute('iecs:bayCentersENU').Get()
    if not axis or not rows or not numbers or not centers or len(numbers) != len(centers):
        raise ValueError('当前箱区缺少堆场排位或贝位标定。')
    along = Gf.Vec3d(*axis, 0.).GetNormalized()
    # A 40 ft (even) bay spans two 20 ft (odd) footprints. Survey spacing varies.
    odd = sorted((n, Gf.Vec3d(*c, 0.)) for n, c in zip(numbers, centers) if n % 2)
    if not odd or not along.GetLength():
        raise ValueError('当前箱区没有可用的扫描贝位。')
    if Gf.Dot(odd[-1][1] - odd[0][1], along) < 0:
        along = -along
    nearest = min(range(len(odd)), key=lambda i: abs(Gf.Dot(odd[i][1] - origin, along)))
    slots = {}
    for number, center in odd[max(0, nearest - 1):nearest + 2]:
        # Survey rows start by the truck lane. TwinState numbers from the opposite side.
        for row, anchor in enumerate(reversed(rows), 1):
            floor = anchor + along * Gf.Dot(center - anchor, along)
            slots[number, row] = dict(row=row, position=list(floor), height=0., tier=0, container='', feet=0)
    return along, odd[nearest][0], slots


def _labels(stage, area, live, ids, wanted):
    """Read the painted labels, including job-number overrides of baked SPTU stock."""
    path = f'{LIVE_STOCK}/Numbers_{area}' if live else stock_path(area)
    field = stage.GetPrimAtPath(path)
    indices = field.GetAttribute('primvars:st:indices').Get() if field else None
    if not indices:
        return {}
    # Each glyph occupies four vertices. A service panel terminates each box's
    # four faces. TwinState labels can have different lengths within one mesh.
    cells = np.asarray(indices)[::4] // 4
    if live:
        ends = np.flatnonzero(cells >= 4 * COLUMNS)
        spans = zip(ids, np.r_[0, ends[:-1] + 1], ends)
    else:
        keys = field.GetAttribute('marking:slots').Get() or ()
        spans = ((key, i * STRIDE // 4, i * STRIDE // 4 + FACES * DIGITS) for i, key in enumerate(keys))
    labels = {}
    for key, start, end in spans:
        if key in wanted:
            # Both ink colours share one alphabet followed by framed check digits.
            letters = cells[start:start + (end - start) // FACES] % (2 * COLUMNS)
            alphabet = GLYPHS + '0123456789'
            labels[key] = ''.join(alphabet[c] for c in letters if c < len(alphabet)).strip()
    return labels


def _stock(stage, area, cache, slots, live):
    root = LIVE_STOCK if live else YARD_POPULATION
    prim = stage.GetPrimAtPath(f'{root}/Yard_{area}')
    if not prim and not live:
        raise ValueError(f'{area} 箱区缺少堆场库存。')
    if not _visible(prim):
        return
    inst = UsdGeom.PointInstancer(prim)
    ids = inst.GetIdsAttr().Get()
    if not ids:
        return
    points, types = inst.GetPositionsAttr().Get(), inst.GetProtoIndicesAttr().Get()
    targets = inst.GetPrototypesRel().GetTargets()
    scales = inst.GetScalesAttr().Get()
    if not points or not types or len(ids) != len(points) or len(ids) != len(types):
        raise ValueError(f'{area} 箱区库存正在更新，请稍后重试。')
    hidden = set(inst.GetInvisibleIdsAttr().Get() or ())
    transform = cache.GetLocalToWorldTransform(prim)
    row_count = max(row for _, row in slots)
    top = {}
    for i, key in enumerate(ids):
        if key in hidden:
            continue
        bay, remainder = divmod(key, 100)
        row, tier = divmod(remainder, 10)
        if not live:
            row = row_count + 1 - row
        footprints = (bay,) if bay % 2 else (bay - 1, bay + 1)
        for n in footprints:
            index = n, row
            if index in slots and (index not in top or tier > top[index][0]):
                top[index] = tier, i, key
    labels = _labels(stage, area, live, ids, {key for _, _, key in top.values()})
    for index, (tier, i, key) in top.items():
        slot = slots[index]
        if types[i] < 0 or types[i] >= len(targets) or (scales and i >= len(scales)):
            raise ValueError(f'{area} 箱区模型数据不完整。')
        feet = 40 if targets[types[i]].name.startswith('C40_') else 20
        point = transform.Transform(Gf.Vec3d(points[i]))
        point[2] += HEIGHT * (scales[i][2] if scales else 1.)
        x, y, z = slot['position']
        ground = z - slot['height']
        slot.update(height=point[2] - ground, feet=feet, tier=tier,
                    container=labels.get(key) or f'{area}/{key // 100:03d}/R{index[1]:02d}/T{tier:02d}')
        if feet == 40:
            slot.update(center=list(point), position=[x, y, point[2]])
        else:
            slot.pop('center', None)
            slot['position'] = list(point)


def _landed_jobs(stage, cache, slots):
    # The edge fleet keeps landed ISO20 boxes as separate transforms. Ignore
    # loads still raised by a spreader or seated on a vehicle in the lane.
    group = stage.GetPrimAtPath(JOB_BOXES)
    if not group:
        return
    for box in group.GetChildren():
        if not _visible(box):
            continue
        base = cache.GetLocalToWorldTransform(box).ExtractTranslation()
        for slot in slots.values():
            if not slot['tier'] and (base - Gf.Vec3d(*slot['position'])).GetLength() <= .05:
                z = base[2] + HEIGHT
                slot.update(position=[base[0], base[1], z], height=z - slot['position'][2], tier=1,
                            container=box.GetDisplayName() or box.GetName(), feet=20)
                break


def scan(stage, device_id):
    """Sample one gantry and its nearest physical bay plus its two neighbours."""
    cache = UsdGeom.XformCache()
    selected = next(_devices(stage, cache, device_id), None) if device_id else None
    if selected is None:
        raise ValueError('所选 RTG 不在当前场景中或尚未标定，请重新选择。')
    result, model = selected
    # Gantries on opposite sides of the road face opposite directions.
    travel = cache.GetLocalToWorldTransform(model).TransformDir(Gf.Vec3d.YAxis()).GetNormalized()
    result['rigAxis'] = list(travel[:2])
    area = result['area']
    if area == 'CR':
        raise ValueError('RTG 正在过街，进入箱区后可继续扫描。')
    yard = stage.GetPrimAtPath(f'{MAP_ROOT}/Yard_{area}')
    if not yard:
        raise ValueError(f'当前场景缺少 {area} 箱区标定。')
    axis, current, slots = _slots(yard, Gf.Vec3d(*result['position']))
    _stock(stage, area, cache, slots, live=False)
    _stock(stage, area, cache, slots, live=True)
    _landed_jobs(stage, cache, slots)
    bays = {}
    for (bay, _), row in slots.items():
        bays.setdefault(bay, []).append(row)
    return dict(result, axis=list(axis[:2]), trolley=_trolley(model, cache), bay=current,
                bays=[dict(bay=number, rows=rows) for number, rows in bays.items()])
