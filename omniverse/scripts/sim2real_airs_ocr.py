"""Read the fleet's printed stencils from RTX video, without access to USD.

Rectify the calibrated lane planes, find the print along the direction of
travel, then classify individual glyphs by normalized cross-correlation.
Only the optical calibration and the fleet's print format are known here.
"""

import base64
from functools import lru_cache
from io import BytesIO
import string

import numpy as np
from PIL import Image, ImageDraw

from sim2real_airs_camera import (CAMERAS, DECK, LANE, ROOF_PRINT_HEIGHT, ROOF_PRINT_SIZE, ROOF_Z,
                                ROOF_ZONE, projection)
from waigaoqiao_pavement_font import CHARACTER_ADVANCE, GLYPHS, GRID_HEIGHT, lettering


STEP = CHARACTER_ADVANCE / GRID_HEIGHT
DIGITS = string.digits
LETTERS = ''.join(c for c in GLYPHS if c.isalpha())
TYPES = {'G': '普通箱', 'R': '冷藏箱', 'T': '罐箱', 'U': '开顶箱', 'P': '框架箱'}
# 20 pixels per character pitch after rectification.
PITCH = 20
HEIGHT = 32
CODE_CENTERS = [PITCH*i + PITCH//2 for i in range(16) if i != 11]
CODE_ALPHABETS = [LETTERS]*4 + [DIGITS]*7 + ['24L', DIGITS, LETTERS, DIGITS]


def valid_number(text):
    if (len(text) != 11 or not text[:4].isalpha() or not text[4:].isdigit()
            or not text.isascii() or not text.isupper() or text[3] not in 'UJZ'):
        return False
    values = []
    for c in text[:4]:
        code = ord(c) - ord('A') + 10
        values.append(code + (code - 1) // 10)
    values.extend(map(int, text[4:10]))
    return sum(n << i for i, n in enumerate(values)) % 11 % 10 == int(text[-1])


def _normalize(rows):
    centered = rows - rows.mean(axis=1, keepdims=True)
    return centered / np.maximum(np.linalg.norm(centered, axis=1, keepdims=True), 1.e-6)


@lru_cache(maxsize=1)
def _templates():
    glyphs = []
    for char in GLYPHS:
        tile = Image.new('L', (PITCH * 4, HEIGHT * 4), 255)
        pen = ImageDraw.Draw(tile)
        for quad in lettering(char, PITCH * 4 / STEP):
            pen.polygon([(2 * PITCH + x, 2 * HEIGHT - y) for x, y in quad], fill=0)
        glyphs.append(np.asarray(tile.resize((PITCH, HEIGHT), Image.Resampling.LANCZOS)))
    return _normalize(np.array(glyphs, dtype=np.float32).reshape(len(GLYPHS), -1))


@lru_cache(maxsize=12)
def _alphabet(allowed):
    return _templates()[[list(GLYPHS).index(c) for c in allowed]]


def _classify(line, centers, alphabets):
    cells = np.array([line[:, x - PITCH // 2:x + PITCH // 2] for x in centers], dtype=np.float32)
    if cells.std(axis=(1, 2)).min() < 4:
        return '', 0.
    letters, scores = [], []
    for patch, allowed in zip(_normalize(cells.reshape(len(cells), -1)), alphabets):
        matches = _alphabet(allowed) @ patch
        index = matches.argmax()
        letters.append(allowed[index])
        scores.append(float(matches[index]))
    return ''.join(letters), min(scores)


def _rectify(image, matrix, size):
    # PIL samples input pixels at inverse-mapped output pixel centres.
    scaled = np.diag([image.width, image.height, 1.]) @ matrix
    coeffs = (scaled / scaled[2, 2]).flatten()[:8]
    return np.asarray(image.transform(size, Image.Transform.PERSPECTIVE, coeffs, Image.Resampling.BILINEAR),
                      dtype=np.float32)


def _bounds(matrix, left, top, width, height):
    corners = matrix @ [[left, left + width, left, left + width],
                        [top, top, top + height, top + height], [1, 1, 1, 1]]
    uv = corners[:2] / corners[2]
    x, y = uv.min(axis=1)
    w, h = np.ptp(uv, axis=1)
    if x < 0 or y < 0 or x + w > 1 or y + h > 1:
        return None
    return [float(v) for v in (x, y, w, h)]


def _truck(gray, camera):
    # Only the lateral lane centre is fixed. Search longitudinally for the
    # pair of separators on the cab and verify every printed letter/digit.
    ppm = PITCH / (.215 * STEP)
    w, h = 208, 640
    plane = camera @ [[1/ppm, 0, LANE - w/2/ppm], [0, -1/ppm, 4.695 + h/2/ppm],
                      [0, 0, 2.0145], [0, 0, 1]]
    strip = _rectify(gray, plane, (w, h))
    mid = w // 2
    marks = [mid + round(sign * .315 * ppm) for sign in (-1, 1)]
    levels = np.mean([strip[:, x-4:x+4].mean(axis=1) for x in marks], axis=0)
    contrast = np.minimum(np.roll(levels, 6), np.roll(levels, -6)) - levels
    center = int(np.argmax(np.convolve(contrast, [1, 1, 1], 'same')[24:-24])) + 24
    positions = [mid + round(sign * .55 * ppm) + offset for sign in (-1, 1) for offset in (-10, 10)]
    centers = positions[:2] + [mid - PITCH, mid, mid + PITCH] + positions[2:]
    best = ('', 0., None)
    for y in range(center-2, center+3):
        top = y - HEIGHT//2
        text, score = _classify(strip[top:top+HEIGHT], centers, [LETTERS]*5 + [DIGITS]*2)
        if score > best[1]:
            best = (text[:2] + '-' + text[2:5] + '-' + text[5:], score, _bounds(plane, 8, top-4, w-16, HEIGHT+8))
    return best


def _container(gray, camera, along, height):
    ppm = PITCH / (.16 * STEP)
    w, h = 880, 48
    plane = camera @ [[0, 0, LANE - 1.23], [-1/ppm, 0, along + w/2/ppm],
                      [0, -1/ppm, DECK + height + h/2/ppm], [0, 0, 1]]
    strip = _rectify(gray, plane, (w, h))
    # Detect a 16-cell text band (including a space). Remove background
    # gradients using unprinted margins, then find the best pitch alignment.
    paper = np.minimum(strip[3:7].mean(axis=0), strip[-7:-3].mean(axis=0))
    ink = np.maximum(0, paper - strip[10:-10].mean(axis=0))
    expected = np.tile(np.r_[-np.ones(3), np.ones(14), -np.ones(3)], 16)
    expected[11*PITCH:12*PITCH] = -1
    target = np.r_[-np.ones(10), expected, -np.ones(10)]
    strength = np.correlate(ink, target - target.mean())
    start = int(strength.argmax()) + 10
    best = ('', 0., None, 0.)
    for x in range(start-3, start+4):
        line = strip[8:8+HEIGHT, x:x+16*PITCH]
        text, score = _classify(line, CODE_CENTERS, CODE_ALPHABETS)
        if score > best[1]:
            box = _bounds(plane, x-8, 2, 16*PITCH+16, h-4)
            best = text, score, box, along - (x + 8*PITCH - w/2) / ppm
    return best


def _roof(gray, camera):
    # C22 is fixed. Search along travel on the horizontal plane, without
    # knowing the pass time, cargo length, sample or current truck position.
    ppm = PITCH / (ROOF_PRINT_SIZE * STEP)
    vertical = ppm * ROOF_PRINT_SIZE / ROOF_PRINT_HEIGHT
    w, h = 16 * PITCH, round(960 * vertical / ppm)
    plane = camera @ [[1/ppm, 0, LANE - w/2/ppm], [0, -1/vertical, ROOF_ZONE + h/2/vertical],
                      [0, 0, ROOF_Z], [0, 0, 1]]
    strip = _rectify(gray, plane, (w, h))
    # A character row has many more across-lane transitions than a roof rib.
    # Suppress long vertical edges by subtracting the unprinted margins.
    edges = np.abs(np.diff(strip, axis=1)).mean(axis=1)
    kernel = np.r_[-np.ones(4)*3, np.ones(24), -np.ones(4)*3]
    response = np.correlate(edges, kernel)
    top = int(response.argmax())
    best = ('', 0., None)
    for y in range(max(0, top-3), min(h-HEIGHT, top+3)+1):
        text, score = _classify(strip[y:y+HEIGHT], CODE_CENTERS, CODE_ALPHABETS)
        if score > best[1]:
            best = text, score, _bounds(plane, -8, y-3, w+16, HEIGHT+6)
    return best


def _placard(gray, camera, along):
    # Search for the light, double-edged diamond on the visible box side.
    # ISO G1 alone cannot distinguish general cargo and placarded cargo.
    plane = camera @ [[0, 0, LANE - 1.213], [-.005, 0, along - .16 + .34],
                      [0, -.005, DECK + 1.417 + .34], [0, 0, 1]]
    tile = _rectify(gray, plane, (136, 136))
    y, x = np.indices(tile.shape)
    radius = abs(x - 67.5) + abs(y - 67.5)
    ring = tile[(radius >= 53) & (radius <= 56)]
    background = tile[(radius >= 40) & (radius <= 46)]
    return float(np.median(ring) - np.median(background)) > 10


def _crop(image, box):
    x, y, w, h = box
    roi = image.crop((round(x * image.width), round(y * image.height),
                      round((x + w) * image.width), round((y + h) * image.height)))
    roi.thumbnail((800, 240))
    data = BytesIO()
    roi.save(data, format='JPEG', quality=90)
    return base64.b64encode(data.getvalue()).decode('ascii')


class Reader:
    def __init__(self, task, camera):
        self.task = task
        self.roof = task == 'number' and camera == 'C22'
        self.camera = projection(camera)
        self.along = CAMERAS[camera][0][1]

    def read(self, jpeg, frame):
        image = Image.open(BytesIO(jpeg))
        gray = image.convert('L')
        result = dict(frame=frame, value='', iso='', box=None, score=None, reason='等待完整标识进入识别区域')
        if self.task == 'truck':
            value, score, box = _truck(gray, self.camera)
            if score < .57 or not box:
                return result
            reason = '已读出车顶号'
        else:
            if self.roof:
                text, score, box = _roof(gray, self.camera)
            else:
                text, score, box, along = max(
                    (_container(gray, self.camera, self.along, z) for z in (2.22, .226)), key=lambda row: row[1])
            if score < .57 or not box:
                return result
            value, iso = text[:11], text[11:]
            if not valid_number(value):
                return dict(result, reason='箱号校验未通过，等待下一帧')
            if iso[:2] not in ('22', '42', 'L2') or iso[2] not in TYPES:
                return dict(result, reason='未读出有效的 ISO 代码')
            result['iso'] = iso
            reason = '箱顶箱号校验通过' if self.roof else '箱号校验通过'
            if self.task == 'type':
                marked = _placard(gray, self.camera, along)
                value = '危险品箱' if marked else TYPES[iso[2]]
                reason = '检测到危险品菱形标牌' if marked else '依据画面中的 ISO 代码判定'
        return dict(result, value=value, box=box, score=round(score, 3), crop=_crop(image, box), reason=reason)
