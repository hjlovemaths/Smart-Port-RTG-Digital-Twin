"""Read-only YPSS overheight checks on ordered L2–L5 returns, in metres."""

from copy import deepcopy
from math import isfinite

from sim2real_yard_cloud import OFFSETS, sample_cloud


LIMIT_M = 17.6
SEVEN_TIERS_M = 7 * 2.591  # Waisi standard-height containers


def height_report(scan, cloud):
    """Measure each footprint above its own surveyed floor.

    A missing roof echo is not evidence that a slot is clear. If the USD
    reference itself shows an overheight stack in a blind spot, request a
    simulation hold separately from the list of LiDAR detections.
    """
    slots, suspects = [], []
    points = cloud['points']
    start = 0
    for bay, counts in zip(scan['bays'], cloud['hits'], strict=True):
        for row, count in zip(bay['rows'], counts, strict=True):
            end = start + count
            if count < 0 or end > len(points):
                raise ValueError('堆场点云与排位回波数量不一致。')
            echoes = [p[2] for p in points[start:end] if isfinite(p[2])]
            start = end
            height = None
            if echoes:
                floor = row['position'][2] - row['height']
                # Match sample_cloud's millimetre resolution, including at
                # exactly 17.6 m on yards with nonzero ENU ground elevations.
                height = max(0., round(max(echoes) - floor, 3))
            slot = dict(bay=bay['bay'], row=row['row'], hits=len(echoes), height=height,
                        alarm=height is not None and height >= LIMIT_M)
            slots.append(slot)
            if height is None and row['height'] >= LIMIT_M:
                suspects.append(dict(slot, reference=round(row['height'], 3)))
    if start != len(points):
        raise ValueError('堆场点云与排位回波数量不一致。')

    seen = [slot for slot in slots if slot['hits']]
    alarms = [slot for slot in seen if slot['alarm']]
    return dict(threshold=LIMIT_M, slots=slots, measured=len(seen), blind=len(slots) - len(seen),
                peak=max(seen, key=lambda slot: slot['height'], default=None),
                alarms=alarms, suspects=suspects, stop=bool(alarms or suspects))


def height_challenge(scan):
    """Resample an isolated seven-tier example without moving the real rig."""
    demo = deepcopy(scan)
    bay = next(b for b in demo['bays'] if b['bay'] == demo['bay'])
    ax, ay = demo['rigAxis']
    dx, dy, _ = OFFSETS['L4']
    tx, ty, tz = demo['trolley']

    def distance(row):
        x, y, _ = row['position']
        return abs((x - tx) * ay - (y - ty) * ax - dx)

    # Prefer a vacant footprint close to L4. If only wide boxes are
    # available, preserve the two halves of the shared 40 ft roof.
    target = min(bay['rows'], key=lambda r: (r['feet'], distance(r)))
    shared = target.get('center')
    for group in demo['bays']:
        for row in group['rows']:
            if row is not target and not (shared and row.get('center') == shared):
                continue
            x, y, z = row['position']
            roof = z - row['height'] + SEVEN_TIERS_M
            row.update(tier=7, feet=row['feet'] or 20, container='七层演练箱',
                       height=SEVEN_TIERS_M, position=[x, y, roof])
            if shared:
                row['center'] = [*shared[:2], roof]

    # L2/L3 are below the test roof. Place the virtual L4 aperture over
    # the target for this independent cloud, leaving the live stage intact.
    x, y, _ = target['position']
    demo['trolley'] = [x - dx * ay - dy * ax, y + dx * ax - dy * ay, tz]
    cloud = sample_cloud(demo)
    return dict(scan=demo, cloud=cloud, height=height_report(demo, cloud),
                target=dict(bay=demo['bay'], row=target['row']))
