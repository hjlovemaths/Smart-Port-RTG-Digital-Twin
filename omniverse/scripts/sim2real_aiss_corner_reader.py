"""Pinhole measurements from the simulated corner cameras, without USD state."""

from math import atan2, degrees, radians, tan

import numpy as np

from sim2real_airs_camera import DOOR_ENDS, DOOR_SIDES


def _result(alarm=None, value='待识别', detail='未定位到完整特征，请检查机位和遮挡。', boxes=(), metrics=()):
    return dict(alarm=alarm, value=value, detail=detail, boxes=list(boxes), metrics=list(metrics))


def _bounds(rgb, region, green=False):
    """Locate a retroreflective surface by its colour and both projection profiles."""
    x0, y0, x1, y1 = region
    tile = rgb[y0:y1, x0:x1]
    if not tile.size:
        return None
    r, g, b = tile.astype(np.int16).transpose(2, 0, 1)
    if green:
        mask = (g > r + 38) & (g > b * 1.5 + 10)
    else:
        # Exclude diffuse blue roof highlights and the shadowed end rail.
        mask = (g > 95) & (r < .28*g) & (np.minimum(g, b) > r + 81) & (np.abs(g - b) < g * .44)
    rows = mask.sum(axis=1)
    yy = np.flatnonzero(rows >= max(4, .28 * rows.max()))
    if len(yy) < 4:
        return None
    cols = mask[yy].sum(axis=0)
    xx = np.flatnonzero(cols >= max(4, .2 * cols.max()))
    if len(xx) < 4:
        return None
    left, top, right, bottom = int(xx[0]), int(yy[0]), int(xx[-1]+1), int(yy[-1]+1)
    if mask[top:bottom, left:right].mean() < .37:
        return None
    return left+x0, top+y0, right+x0, bottom+y0


def _pose(rgb, feet, focal, overlay):
    h, w = rgb.shape[:2]
    # C3 sees the paint on the upper face of the RTG220 end carriages.
    centre = {20: 2.899, 40: 5.966, 45: 6.728}[feet] * focal / 12.67
    ends, boxes = [], []
    for sign in (-1, 1):
        u = w/2 + sign * centre
        zone = (round(u - .048*focal), round(h/2 - .156*focal),
                round(u + .048*focal), round(h/2 + .156*focal))
        stripe = _bounds(rgb, zone, green=True)
        if not stripe:
            return _result()
        x, y, right, bottom = stripe
        if not (.006*focal < right-x < .036*focal and .095*focal < bottom-y < .16*focal):
            return _result()
        ends.append(((x+right)/2, (y+bottom)/2))
        boxes.append(overlay(stripe))
    angle = degrees(atan2(ends[1][1]-ends[0][1], ends[1][0]-ends[0][0]))
    # HIT §5.20 horizontal limit, measured here from the C3 video alone.
    alarm = abs(angle) > 5.
    return _result(alarm, '吊具偏转' if alarm else '吊具平稳', 'C3 双端梁连线偏转，仅复核水平姿态。',
                   boxes, [['水平偏角', f'{angle:+.1f}°'], ['偏转阈值', '±5°']])


def _lock(rgb, casting, operation, box):
    if operation not in ('pick', 'place'):
        return _result(detail='需要抓箱或放箱作业类型。')
    # The long slot is inset 103 mm from the end, 89.5 mm from the side.
    x, y, right, bottom = casting
    width, height = right - x, bottom - y
    slot = rgb[y+round(.345*height):y+round(.565*height),
               x+round(.26*width):x+round(.58*width)]
    r, g, b = slot.astype(np.int16).transpose(2, 0, 1)
    pin = ((r > b + 22) & (r > 46) & (g > b + 7)).mean()
    cavity = (np.maximum.reduce([r, g, b]) < 72).mean()
    if pin > .27:
        visible = False
    elif cavity > .56:
        visible = True
    else:
        return _result(detail='锁头或孔内轮廓不清，等待下一帧。', boxes=[box])
    alarm = visible == (operation == 'pick')
    return _result(alarm, '锁孔露出' if visible else '锁头遮挡',
                   ('抓箱后应遮住锁孔。' if operation == 'pick' else '放箱后应露出锁孔。') + '仅检查当前箱角。',
                   [box], [['当前箱角', '露孔' if visible else '遮挡'], ['作业', '抓箱' if operation == 'pick' else '放箱']])


def read(rgb, task, camera, feet, operation=None):
    """Only camera calibration, selected work mode and current RGB pixels enter."""
    h, w = rgb.shape[:2]
    f = w / (2 * tan(radians(36)))
    # Reflect the four corner images into the same outward-facing coordinate system.
    end = -1 if DOOR_ENDS.get(camera) == 'left' else 1
    side = DOOR_SIDES.get(camera, 1)
    rgb = rgb[::side, ::end]

    def overlay(rect):
        x, y, right, bottom = rect
        if end < 0:
            x, right = w-right, w-x
        if side < 0:
            y, bottom = h-bottom, h-y
        pad = round(w * .008)
        x, y = max(0, x-pad), max(0, y-pad)
        return [x/w, y/h, (min(w, right+pad)-x)/w, (min(h, bottom+pad)-y)/h]

    def bounds(u0, v0, u1, v1, green=False):
        return _bounds(rgb, (max(0, round(w/2 + u0*f)), max(0, round(h/2 + v0*f)),
                             round(w/2 + u1*f), round(h/2 + v1*f)), green)

    if camera == 'C3':
        return _pose(rgb, feet, f, overlay)
    casting = bounds(-.429, -.245, -.17, -.04) if task == 'pickup' else bounds(-.432, -.26, -.27, -.10)
    if casting is None:
        return _result()
    x, y, right, bottom = casting
    if not (.044*f < right-x < .115*f and .04*f < bottom-y < .102*f):
        return _result()
    box = overlay(casting)
    if task == 'pickup':
        return _lock(rgb, casting, operation, box)

    # The lifted target is at the fixed optical stand-off. The second
    # feature is at a different, unknown depth. Recover its scale from
    # its painted width in this frame, never from lift time or sample ID.
    corner_y = (right-w/2) * 2.04 / f
    corner_x = ((y+bottom)/2 - h/2) * 2.04 / f
    mark = bounds(-.27, -.21, .02, .05, green=True)
    if mark is None:
        return _result(boxes=[box])
    u, v, u1, v1 = mark
    if not (.025*f < v1-v < .106*f):
        return _result(boxes=[box])
    boxes = [box, overlay(mark)]
    if task == 'clearance':
        scale = .38 / (v1-v)
        if abs((u1-u) * scale - .12) > .04:
            return _result(boxes=[box])
        longitudinal = (u - w/2) * scale - corner_y
        transverse = abs(((v1+v)/2 - h/2) * scale - corner_x)
        alarm = transverse > .15 or longitudinal < .05
        return _result(alarm, '压导板风险' if alarm else '导板对位',
                       '小车方向错位超过 15 cm 或大车方向间隙小于 5 cm 时报警。', boxes,
                       [['横向错位', f'{100*transverse:.1f} cm'], ['纵向间隙', f'{100*longitudinal:.1f} cm']])

    # The suspended end can occlude the neighbour's near rim. Infer it
    # from the opposite edge and the 178 × 162 mm casting dimensions.
    scale = .162 / (v1-v)
    if not .072 < (u1-u)*scale < .205:
        return _result(boxes=[box])
    gap = (u1-w/2) * scale - .178 - corner_y
    return _result(gap <= 0., '落箱干涉' if gap <= 0. else '邻箱留隙',
                   '按两只箱角件的端面测量落箱范围，负值表示重叠。', boxes,
                   [['端面间隙', f'{100*gap:+.1f} cm']])
