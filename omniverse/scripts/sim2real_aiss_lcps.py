"""Video-only lift clearance for the marked 20 ft RTG and STS exercises."""

from math import radians, tan

import numpy as np

from sim2real_airs_camera import DOOR_ENDS, DOOR_SIDES


# Downward pinholes. The STS mount is relative to the main deck, the high
# RTG pair to the lane. Corner cameras move with the head and need no datum.
SHIP_Z = 37.203016
BASELINE = 1.60
INSET = .18
BEAM_Y = 3.029 - .1025 - .23
BEAM_Z = .57
SIDE_LIMIT = .20
HEADROOM = .50


def mounting(camera):
    """Side, end and horizontal angle of view for the inspection crop."""
    if camera == 'STS-104':
        return 1, -1, 37.
    if camera in ('C1', 'C2'):
        sign = 1 if camera == 'C1' else -1
        return sign, sign, 59.
    return DOOR_SIDES[camera], -1 if DOOR_ENDS[camera] == 'left' else 1, 122.


def _pair(mask, vertical, focal):
    """Two equal squares on one beam. Measure scale independently on each roof."""
    if vertical:
        mask = mask.T
    # Project the short axis first, then split the bright regions on each
    # strip. Discard clipped, merged, dissimilar or ambiguous pairs.
    h, w = mask.shape
    lines = np.flatnonzero(mask.sum(axis=1) >= 8)
    pairs = []
    for yy in np.split(lines, np.flatnonzero(np.diff(lines) > 1) + 1):
        if len(yy) < 5 or yy[0] == 0 or yy[-1] == h - 1:
            continue
        tile = mask[yy[0]:yy[-1]+1]
        columns = np.flatnonzero(tile.sum(axis=0) >= .45 * len(yy))
        marks = []
        for xx in np.split(columns, np.flatnonzero(np.diff(columns) > 1) + 1):
            if not .55 * len(yy) <= len(xx) <= 1.6 * len(yy) or xx[0] == 0 or xx[-1] == w-1:
                continue
            y, x = np.nonzero(tile[:, xx[0]:xx[-1]+1])
            if len(x) >= .65 * len(xx) * len(yy):
                marks.append((float(x.mean()+xx[0]+.5), float(y.mean()+yy[0]+.5), len(xx)))
        for i, (u, v, a) in enumerate(marks):
            for x, y, b in marks[i+1:]:
                scale = (x-u) / BASELINE
                if (abs(v-y) > max(1.5, .1 * len(yy)) or abs(a-b) > .28 * max(a,b)
                        or not .135 < min(a,b) / scale <= max(a,b) / scale < .27):
                    continue
                px, py = (x+u)/2, (y+v)/2
                du, dv = (x-u)/2 + .15 * scale, .15 * scale
                box = [max(0., (px-du)/w), max(0., (py-dv)/h),
                       min(w, px+du)/w, min(h, py+dv)/h]
                if vertical:
                    box = [box[1], box[0], box[3], box[2]]
                box[2] -= box[0]
                box[3] -= box[1]
                coord = ((px-w/2)/scale, (h/2-py)/scale)
                if vertical:
                    coord = -coord[1], -coord[0]
                pairs.append((*coord, focal / scale, box))
    return pairs[0] if len(pairs) == 1 else None


def read(rgb, camera):
    """Recover side gap, end gap and relative heights from one completed RGB frame."""
    side, end, fov = mounting(camera)
    f = rgb.shape[1] / (2 * tan(radians(fov/2)))
    r, g, b = rgb.transpose(2, 0, 1)
    beam = _pair((r > 145) & (b > 145) & (g < 105), False, f)
    row = _pair((g > 165) & (b > 165) & (r < 65), True, f)
    bay = _pair((g > 145) & (b < 100) & (r < 125), False, f)
    marks = [m for m in (beam, row, bay) if m]
    boxes = [m[3] for m in marks]
    unknown = dict(alarm=None, value='待识别', detail='吊具或邻箱标定点不完整，仿真动作暂停。',
                   boxes=boxes, metrics=[])
    if len(marks) != 3:
        return unknown

    # The rig marker is on the end beam. Both other marks sit 18 cm
    # inside the respective roof edges, 20 mm above the upper casting.
    x, y, depth, _ = beam
    row_gap = side * (row[0]-x) - 1.219 - INSET
    bay_gap = end * (bay[1]-y) - (3.029-BEAM_Y) - INSET
    lock_depth = depth + BEAM_Z
    row_above = row[2] + .02 - lock_depth
    bay_above = bay[2] + .02 - lock_depth
    ship = camera == 'STS-104'
    # Negative separation is expected while passing *over* the forward stack.
    if (not (-2.44 if ship else -.4) < row_gap < 2.5 or not -.4 < bay_gap < 1.5
            or not all(-5 < dz < 6 for dz in (row_above, bay_above))):
        return unknown

    if ship:
        # This exercise travels seaward. Include the neighbouring bay in
        # the height envelope only when it is within the lateral margin.
        height = SHIP_Z - lock_depth
        required = height - (min(row_above, bay_above) if bay_gap < SIDE_LIMIT else row_above) + HEADROOM
        risk = height < required
        cause = '邻贝过近' if bay_gap < SIDE_LIMIT and bay_above < row_above else '前方箱高受限'
        value = '小车禁行' if risk else '允许通过'
        detail = (cause + '，仿真小车已停止。' if risk else '吊具已高于安全高度，仿真小车可向海侧运行。')
        metrics = [['吊具高度', f'{height:.2f} m'], ['安全高度', f'{required:.2f} m'],
                   ['前方箱顶', f'{height-row_above:.2f} m'], ['邻贝箱顶', f'{height-bay_above:.2f} m'],
                   ['邻贝间距', f'{bay_gap*100:.0f} cm']]
    else:
        row_risk = row_gap < SIDE_LIMIT and row_above < HEADROOM
        bay_risk = bay_gap < SIDE_LIMIT and bay_above < HEADROOM
        risk = row_risk or bay_risk
        value = '邻排过近' if row_risk else '邻贝过近' if bay_risk else '间距正常'
        detail = '仿真起升已停止，切换工况可重新演练。' if risk else '检查当前侧与端部，仿真吊具可继续升降。'
        if not risk and min(row_gap, bay_gap) < SIDE_LIMIT:
            value, detail = '接近箱顶', '水平间距偏小，吊具下降至箱顶上方 50 cm 内将停止。'
        metrics = [['邻排间距', f'{row_gap*100:.0f} cm'], ['邻贝间距', f'{bay_gap*100:.0f} cm'],
                   ['吊具相对箱顶', f'{min(row_above, bay_above):+.2f} m'], ['仿真间距阈值', f'{SIDE_LIMIT*100:.0f} cm']]
    return dict(alarm=risk, value=value, detail=detail, boxes=boxes, metrics=metrics)
