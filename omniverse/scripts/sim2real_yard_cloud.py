"""Four virtual trolley LiDARs sampling the surveyed stack envelopes in metres.

Only the supplied stacks occlude rays. Roof and empty-slot ground returns are
reported, while first hits on vertical sides are discarded from the profile.
"""

import numpy as np

from rtg_lidar_mounts import TROLLEY_HORIZONTAL_FOV_DEG, TROLLEY_VERTICAL_FOV_DEG


MAX_POINTS = 1620
# Waigaoqiao_RTG_CAD_mm.usdc, tn__aaa0ab9. The fleet mesh builder
# excludes optical hardware. Keep the camera and Livox body origins in
# CAD coordinates (travel, height, span), relative to the same moving
# trolley datum as SENSOR_MOUNT. The lens entrance pupil is not specified.
CAD_MM = {
    'C1': (11430., 17644.5, 4923.5),
    'C2': (7485., 19694.5, -1523.5),
    'L2': (7502.977, 17680., 4126.2),
    'L3': (11221.2, 17630., 4937.023),
    'L4': (7693.8, 19680., -1537.023),
    'L5': (8781.2, 19670., 732.023),
}
OFFSETS = {name: ((z - 1235) / 1000, (x - 9750) / 1000, (y - 17624) / 1000)
           for name, (x, y, z) in CAD_MM.items()}
_MOUNTS = np.array([OFFSETS[name] for name in ('L2', 'L3', 'L4', 'L5')])


def _slopes(start, end, count):
    # Sample the centre of each angular bin. Even counts avoid zero slopes.
    angles = start + (np.arange(count) + .5) * ((end - start) / count)
    return np.tan(np.radians(angles))


_WIDE = _slopes(*TROLLEY_HORIZONTAL_FOV_DEG, 96)
_NARROW = _slopes(*TROLLEY_VERTICAL_FOV_DEG, 18)


def _bounds(rows, trolley, basis):
    # Local X runs across rows, Y along the rig, Z relative to the trolley.
    top = (np.array([r['position'] for r in rows]) - trolley) @ basis.T
    low = top - (1.219, 3.029, 0.)
    low[:, 2] -= [r['height'] for r in rows]
    high = top + (1.219, 3.029, 0.)
    for i, row in enumerate(rows):
        if row['feet'] == 40 and 'center' in row:
            # A 40 ft roof spans two physical slots. Split it at the actual
            # midpoint, even when surveyed station spacing is irregular.
            x, mid, _ = (row['center'] - trolley) @ basis.T
            low[i, 0], high[i, 0] = x - 1.219, x + 1.219
            low[i, 1] = mid if top[i, 1] > mid else mid - 6.096
            high[i, 1] = low[i, 1] + 6.096
    return low, high


def _returns(origin, low, high, across, along):
    """Intersect the angular grid with all stacks, using vertical drop as depth."""
    x0 = (low[:, 0, None] - origin[0]) / across
    x1 = (high[:, 0, None] - origin[0]) / across
    y0 = (low[:, 1, None] - origin[1]) / along
    y1 = (high[:, 1, None] - origin[1]) / along
    roof = origin[2] - high[:, 2]
    entry = np.maximum(np.minimum(x0, x1)[:, None, :], np.minimum(y0, y1)[:, :, None])
    far = np.minimum(np.maximum(x0, x1)[:, None, :], np.maximum(y0, y1)[:, :, None])
    np.maximum(entry, roof[:, None, None], out=entry)
    np.minimum(far, (origin[2] - low[:, 2])[:, None, None], out=far)
    entry[(entry > far) | (entry <= 0)] = np.inf
    owner = entry.argmin(axis=0)
    # A roof entry is exactly the depth selected by maximum above. Filter
    # after the nearest hit so a side wall cannot expose a more distant roof.
    y, x = np.nonzero(entry.min(axis=0) == roof[owner])
    slots = owner[y, x]
    points = np.column_stack((origin[0] + across[x] * roof[slots],
                              origin[1] + along[y] * roof[slots], high[slots, 2]))
    return points, slots


def sample_cloud(scan):
    """Return world-space samples and retained hit counts in input bay/row order."""
    ax, ay = scan['rigAxis']
    basis = np.array(((ay, -ax, 0.), (ax, ay, 0.), (0., 0., 1.)))
    trolley = np.asarray(scan['trolley'], dtype=float)
    origins = (_MOUNTS @ basis + trolley).round(3).tolist()
    rows = [row for bay in scan['bays'] for row in bay['rows']]
    if not rows:
        return dict(origins=origins, points=[], hits=[[] for _ in scan['bays']], rays=[[] for _ in origins])

    low, high = _bounds(rows, trolley, basis)
    # The CAD housing of L2 is rotated 90 degrees relative to L3–L5.
    clouds, owners = zip(*(_returns(origin, low, high, _WIDE, _NARROW) if i == 0
                            else _returns(origin, low, high, _NARROW, _WIDE)
                            for i, origin in enumerate(_MOUNTS)))
    points, slots = np.concatenate(clouds), np.concatenate(owners)
    # Give each physical slot a share of the network budget. Decimating a
    # whole cloud uniformly could erase the only echo of a partially hidden box.
    limit = MAX_POINTS // len(rows)
    keep, hits = [], []
    for bay in scan['bays']:
        counts = []
        for _ in bay['rows']:
            indices = np.flatnonzero(slots == len(keep))
            if len(indices) > limit:
                indices = indices[np.linspace(0, len(indices) - 1, limit, dtype=int)]
            keep.append(indices)
            counts.append(len(indices))
        hits.append(counts)
    retained = np.concatenate(keep)
    world = points[retained] @ basis + trolley
    # Keep the emitting sensor for a sparse fan, indexing the existing slot-ordered points.
    rays = []
    start = 0
    for cloud in clouds:
        end = start + len(cloud)
        indices = np.flatnonzero((retained >= start) & (retained < end))
        if len(indices) > 24:
            indices = indices[np.linspace(0, len(indices) - 1, 24, dtype=int)]
        rays.append(indices.tolist())
        start = end
    return dict(origins=origins, points=world.round(3).tolist(), hits=hits, rays=rays)
