"""Metric measurements from calibrated side and roof cameras. No access to USD or motion."""

from math import radians, tan

import numpy as np

from sim2real_airs_camera import CAMERAS, CROP_TO_PRODUCT, DECK, LANE


HALF = {20: 3.029, 40: 6.096, 45: 6.858}
YARD_X = -5.026114
SIDE_RANGE = 2.50
SIDE_HEIGHT = 1.60
SIDE_FOV = 102.
INSET = .83


def end_of(camera):
    return -1 if camera in ('C14', 'C15') else 1


def optics(camera, feet):
    if camera in ('C1', 'C2'):
        side = 1 if camera == 'C1' else -1
        eye = (YARD_X + side * 1.38, side * 2.7, 19.7)
        return eye, (YARD_X, 0., 2.446), (1., 0., 0.), 50.
    if camera in ('C8', 'C9', 'C22'):
        return CAMERAS[camera][0], (LANE, 0., DECK + 2.591), (1., 0., 0.), 103. if camera == 'C22' else 56.
    y = end_of(camera) * (HALF[feet] - INSET)
    return (LANE - SIDE_RANGE, y, SIDE_HEIGHT), (LANE, y, SIDE_HEIGHT), (0., 0., 1.), SIDE_FOV


def _unknown(detail='等待相机拍到完整的测量区域'):
    return dict(value='待确认', detail=detail, alarm=None, boxes=[], metrics=[])


def _box(x1, y1, x2, y2, w, h):
    left, top = max(0, x1), max(0, y1)
    return [float(left/w), float(top/h), float((min(w, x2) - left)/w), float((min(h, y2) - top)/h)]


def _roof(rgb, camera, feet):
    # Rectify a strip across the centre of the roof. A pair of adjacent
    # end beams separated by a recessed gap distinguishes two same-colour
    # boxes from the periodic corrugation of a single long container.
    h, w = rgb.shape[:2]
    eye, aim, up, fov = optics(camera, feet)
    forward = np.subtract(aim, eye)
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, up)
    right /= np.linalg.norm(right)
    above = np.cross(right, forward)
    focal = w / (2 * tan(radians(fov / 2)))
    along = np.arange(-1.18, 1.18, .01)
    across = np.linspace(-.93, .93, 49)[:, None]
    origin = np.subtract(aim, eye)

    def project(axis):
        return origin @ axis + along * axis[1] + across * axis[0]

    scale = focal / project(forward)
    u = np.rint(w / 2 + scale * project(right)).astype(int)
    v = np.rint(h / 2 - scale * project(above)).astype(int)
    strip = rgb[v, u].astype(np.float32)
    light = strip.mean(axis=2)
    profile = np.median(light, axis=0)
    red, green, blue = strip.transpose(2, 0, 1)
    roof = (blue > red + 25) & (blue > green + 13)
    if np.std(profile) < 1. or roof.mean() < .52:
        return _unknown('箱顶纹理不足，等待清晰画面。')
    # Sweep across the parking tolerance. Both bright beams must span the
    # roof, with a darker seam and roof skin on either side.
    curve = np.convolve(profile, np.ones(7)/7, mode='same')
    candidates = np.arange(49, len(along)-49)
    rails = np.minimum(curve[candidates-16], curve[candidates+16])
    surroundings = np.maximum.reduce([curve[candidates], curve[candidates-32], curve[candidates+32]])
    contrast = rails - surroundings
    index = int(candidates[contrast.argmax()])
    twin = bool(contrast.max() > 22.)
    lo, hi = (index-26, index+27) if twin else (36, len(along)-36)
    x, y = u[:, lo:hi], v[:, lo:hi]
    box = _box(x.min(), y.min(), x.max(), y.max(), w, h)
    return dict(alarm=twin, value='双 20 尺' if twin else '单个长箱', boxes=[box],
                detail='中部两道端梁之间有接缝，长吊具误吊风险。' if twin else '箱顶连续，未检出成对端梁与中缝。',
                metrics=[['吊具尺寸', f'{feet} 尺'], ['中缝', '检出' if twin else '未检出']])


class _Side:
    """Look along +X at a known stop. Resolve depth separately for each visible surface."""

    def __init__(self, rgb, camera):
        self.h, self.w = rgb.shape[:2]
        self.end = end_of(camera)
        self.rgb = rgb[:, ::-self.end]
        self.focal = self.w / (2 * tan(radians(SIDE_FOV / 2)))

    def _rect(self, depth, left, right, bottom, top):
        k = self.focal / depth
        x, y = self.w/2 + INSET*k, self.h/2 + SIDE_HEIGHT*k
        return (max(0, round(x + left*k)), max(0, round(y - top*k)),
                min(self.w, round(x + right*k)), min(self.h, round(y - bottom*k)))

    def _overlay(self, rect):
        x, y, r, b = rect
        if self.end == 1:
            x, r = self.w-r, self.w-x
        return _box(x-6, y-6, r+6, b+6, self.w, self.h)

    def _surface(self, kind, x_offset, limits, width, height):
        depth = SIDE_RANGE - x_offset
        x, y, r, b = self._rect(depth, *limits)
        red, green, blue = self.rgb[y:b, x:r].astype(np.int16).transpose(2, 0, 1)
        if kind == 'bolster':
            mask = (blue > red*3) & (green > red*3) & (blue > 85) & (green * 4 > blue * 3)
        elif kind == 'pillar':
            mask = (red > green + 55) & (red > blue + 48) & (red > 100)
        else:
            mask = (green > blue + 50) & (red > blue + 65) & (green > 85)
        k = self.focal / depth
        ys = np.flatnonzero(mask.sum(axis=1) > .5*width*k)
        if not len(ys):
            return None
        # Disconnected paint behind the trailer must not enlarge the measured face.
        ys = max(np.split(ys, np.flatnonzero(np.diff(ys) > 2) + 1), key=len)
        xs = np.flatnonzero(mask[ys].sum(axis=0) > .5*height*k)
        if not len(xs):
            return None
        xs = max(np.split(xs, np.flatnonzero(np.diff(xs) > 2) + 1), key=len)
        x1, x2 = int(xs[0])+x, int(xs[-1])+x+1
        y1, y2 = int(ys[0])+y, int(ys[-1])+y+1
        if not (.6 < (x2-x1)/(k*width) < 1.48 and .6 < (y2-y1)/(k*height) < 1.36):
            return None
        # Use the outer edge on the calibrated plane. The side wall of a
        # reflector is also visible obliquely and would bias its centroid.
        along = (x2 - self.w/2)/k - INSET - width/2
        z = SIDE_HEIGHT - ((y1+y2-self.h)/2)/k
        return along, z, self._overlay((x1, y1, x2, y2))

    def corner(self):
        return self._surface('casting', 1.238, (-.25, .04, DECK, DECK+.73), .194, .146)

    def cab(self, corner):
        pillar = self._surface('pillar', 1.005, (.08, .98, 1.21, 1.98), .144, .70)
        if not pillar:
            return _unknown('等待车头后缘和箱角同时可见。')
        gap = pillar[0] - .072 - (corner[0] + .105)
        alarm = gap < .4
        return dict(value='车头防砸告警' if alarm else '车头间距正常', alarm=alarm, boxes=[pillar[2], corner[2]],
                    detail='按车头后缘与箱角外沿的水平距离判断。',
                    metrics=[['水平间距', f'{100*gap:.1f} cm'], ['最小间距', '40 cm']])

    def lift(self, corner):
        bed = self._surface('bolster', 1.24, (-.24, .032, .97, 1.45), .236, .18)
        if not bed:
            return _unknown('等待车板横梁和箱底同时可见。')
        dz = bed[1] + .114 - DECK
        separation = corner[1] - .091 - bed[1] - .114
        alarm = dz > .035
        waiting = not alarm and separation < .035
        return dict(value='车板随箱抬升' if alarm else '等待起升' if waiting else '箱板已分离',
                    detail='从横梁与标定空载高度的差值测量车板位移。', alarm=None if waiting else alarm,
                    boxes=[corner[2], bed[2]], metrics=[['车板上移', f'{max(0,100*dz):.1f} cm'],
                                                       ['箱板间隙', f'{max(0,100*separation):.1f} cm']])

    def locks(self, corner):
        if not corner or corner[1] - .091 < DECK + .44:
            return None
        boxes = []
        for offset in (-1.13, 1.13):
            rect = self._rect(SIDE_RANGE+offset, -.225, .02, corner[1]-.305, corner[1]-.147)
            x, y, r, b = rect
            red, green, blue = self.rgb[y:b, x:r].astype(np.int16).transpose(2, 0, 1)
            # A distant rust-red container may show through the underside.
            # Require the saturated paint of the lock across shaft and head.
            mask = (red > 3*green) & (red > 3*blue) & (red > 74)
            if mask.mean() > .15 and mask.mean(axis=1).max() > .31:
                boxes.append(self._overlay(rect))
        return boxes


def read(rgb, task, camera, feet, opposite=None):
    if task == 'twin':
        return _roof(rgb, camera, feet)
    side = _Side(rgb, camera)
    corner = side.corner()
    if not corner:
        return _unknown()
    if task == 'clearance':
        return side.cab(corner)
    if task == 'lift':
        return side.lift(corner)
    primary = side.locks(corner)
    if primary is None or opposite is None:
        return _unknown('等待箱底升至检测区及两端视频同步。')
    other = {'C14': 'C17', 'C17': 'C14', 'C15': 'C16', 'C16': 'C15'}[camera]
    peer = _Side(opposite, other)
    reverse = peer.locks(peer.corner())
    if reverse is None:
        return _unknown('等待另一端箱底完整可见。')
    total = len(primary) + len(reverse)
    return dict(value=f'底锁 {total} 个' if total else '未发现底锁', alarm=bool(total), boxes=primary,
                detail='E204 · 箱底发现残留扭锁' if total else '两端画面均未检出残留扭锁。',
                metrics=[[f'{CROP_TO_PRODUCT[camera]} 本端', f'{len(primary)} 个'],
                         [f'{CROP_TO_PRODUCT[other]} 对端', f'{len(reverse)} 个']])
