"""Four fixed STS sign assemblies and the cab's open side windows."""

from functools import lru_cache
import os
from pathlib import Path

import numpy as np
from PIL import ImageFont
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

from sim2real_aiss_lane import _block


# The LD243 / LD307 mounts in the STS_08 reference are centred at
# |Y|=4.85 m on each running beam. The displays face inwards and tilt down.
BOARDS = {
    'GuidanceDisplays': (1, 1),
    'GuidanceDisplays_LandsideMirror': (1, -1),
    'GuidanceDisplays_Seaside': (-1, 1),
    'GuidanceDisplays_SeasideMirror': (-1, -1),
}
INK = {'white': (1., 1., .95), 'red': (1., .012, .006),
       'orange': (1., .31, .003), 'green': (.008, 1., .15)}


def board_center(side, end=1):
    return Gf.Vec3d(side * 13.18, end * 4.85, 2.16)


def open_windows(stage, deck):
    """Open the solid exterior model in the private USD session only."""
    base = deck + '/Truck/Body/Components/'
    stage.GetPrimAtPath(base + 'Glass').SetActive(False)
    # The lower cab and roof are separate solids in the enamel mesh.
    # Cut the tall solid down to the sill. Move the two rear window
    # mullions to the back corners to expose the rear quarter windows.
    for name in ('Enamel', 'Graphite'):
        mesh = UsdGeom.Mesh.Get(stage, base + name)
        points = mesh.GetPointsAttr().Get()
        transform = mesh.ComputeLocalToWorldTransform(Usd.TimeCode.Default())
        inverse = transform.GetInverse()
        for i, vertex in enumerate(points):
            xyz = transform.Transform(Gf.Vec3d(*vertex))
            if name == 'Enamel' and abs(xyz[2] - 2.074) < .00045:
                xyz[2] = 1.20
            elif name == 'Graphite' and abs(xyz[1] - 7.091) < .05 and xyz[2] > 1.21:
                xyz[1] -= .67
            else:
                continue
            points[i] = Gf.Vec3f(inverse.Transform(xyz))
        mesh.GetPointsAttr().Set(points)
    trim = (.045, .064, .08)
    for name, x in [('Left', -.95), ('Right', .95)]:
        _block(stage, deck + '/' + name + 'Sill', (x, 7.60, 1.204), (.12, 2.35, .052), trim)
        _block(stage, deck + '/' + name + 'Liner', (x, 7.60, 1.924), (.11, 2.35, .032), trim)
    _block(stage, deck + '/Dashboard', (0., 8.77, 1.22), (1.76, .36, .14), trim)


def _led_material(stage, name):
    paint = UsdShade.Material.Define(stage, '/World/Led' + name)
    shader = UsdShade.Shader.Define(stage, str(paint.GetPath()) + '/Surface')
    shader.CreateIdAttr('UsdPreviewSurface')
    shader.CreateInput('diffuseColor', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(.002))
    shader.CreateInput('roughness', Sdf.ValueTypeNames.Float).Set(.85)
    emission = shader.CreateInput('emissiveColor', Sdf.ValueTypeNames.Color3f)
    emission.Set(Gf.Vec3f(0))
    shader.CreateOutput('surface', Sdf.ValueTypeNames.Token)
    paint.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), 'surface')
    return paint, emission


@lru_cache(maxsize=1)
def _font():
    fonts = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts'
    paths = [fonts / 'msyhbd.ttc', fonts / 'msyh.ttc', fonts / 'simhei.ttf',
             Path('/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc')]
    return ImageFont.truetype(next(p for p in paths if p.exists()), 56)


@lru_cache(maxsize=32)
def _letters(text):
    """Each horizontal run of lit pixels forms one emissive USD quad."""
    mask = _font().getmask(text, mode='L')
    width, height = mask.size
    pixels = np.asarray(mask).reshape(height, width) >= 110
    edges = np.diff(np.pad(pixels.astype('i1'), ((0, 0), (1, 1))), axis=1)
    row, left = np.nonzero(edges == 1)
    right = np.nonzero(edges == -1)[1]
    scale = min(1.51 / width, .26 / height)
    runs = np.zeros((len(row), 4, 3), dtype='f')
    runs[:, :, 0] = (np.stack([left, right, right, left], axis=1) - width / 2) * scale
    runs[:, :, 1] = -.102
    runs[:, :, 2] = (height / 2 - row[:, None] - [1, 1, 0, 0]) * scale
    return runs.reshape(-1, 3)


def _lines(result):
    text = result['text']
    word = {'standby': '请注意', 'idle': '无关人员', 'fault': '暂停',
            'guiding': result['vehicle'], 'aligned': '引导到位', 'complete': '作业完成'}[result['state']]
    split = text.index(word)
    if result['state'] in ('guiding', 'aligned', 'complete'):
        split += len(word)
    return text[:split], text[split:]


class Signs:
    """One live message drives four fixed physical panels on the gantry."""

    def __init__(self, stage):
        self._last = None
        self._lamps = {}
        # Reuse one panel under four transforms. Never mirror the lettering.
        for name, (side, end) in BOARDS.items():
            stage.GetPrimAtPath('/World/STS_08/' + name).SetActive(False)
            path = '/World/' + name
            mount = UsdGeom.Xform.Define(stage, path)
            mount.AddTranslateOp().Set(board_center(side, end))
            mount.AddRotateZOp().Set(-side * (90 + end * 26))
            mount.AddRotateXOp().Set(9.)
            _block(stage, path + 'Bracket', (side * 13.59, end * 4.85, 2.32),
                   (.84, .24, .32), (.08, .14, .20))
            if name == 'GuidanceDisplays':
                self._build(stage, path + '/Panel')
            else:
                stage.DefinePrim(path + '/Panel').GetReferences().AddInternalReference(
                    '/World/GuidanceDisplays/Panel')

    def _build(self, stage, path):
        UsdGeom.Xform.Define(stage, path)
        _block(stage, path + '/Frame', (0, 0, 0), (2.04, .18, .846), (.072, .094, .12))
        _block(stage, path + '/Matrix', (.117, -.094, 0), (1.685, .012, .75), (.003, .005, .007))
        _block(stage, path + '/Visor', (0., -.094, .415), (2.05, .24, .04), (.037, .051, .064))
        _block(stage, path + '/Traffic', (-.856, -.094, 0.), (.244, .038, .75), (.009, .014, .019))
        for color, z in [('red', .163), ('green', -.163)]:
            lamp = UsdGeom.Cylinder.Define(stage, path + '/' + color)
            lamp.CreateAxisAttr('Y')
            lamp.CreateRadiusAttr(.094)
            lamp.CreateHeightAttr(.03)
            lamp.AddTranslateOp().Set(Gf.Vec3d(-.856, -.127, z))
            paint, self._lamps[color] = _led_material(stage, color)
            UsdShade.MaterialBindingAPI.Apply(lamp.GetPrim()).Bind(paint)
        mesh = self._mesh = UsdGeom.Mesh.Define(stage, path + '/Message')
        mesh.CreateSubdivisionSchemeAttr('none')
        paint, self._ink = _led_material(stage, 'Text')
        UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(paint)
        self._label = mesh.GetPrim().CreateAttribute('smartPort:label', Sdf.ValueTypeNames.String)
        mesh.CreateVisibilityAttr().Set('invisible')

    def display(self, result):
        key = (result['text'], result['color'], result['light']) if result else None
        if self._last == key:
            return
        mesh = self._mesh
        if result and (not self._last or self._last[0] != result['text']):
            top, bottom = _lines(result)
            points = np.vstack([_letters(top) + [.117, 0., .178], _letters(bottom) + [.117, 0., -.178]])
            mesh.CreatePointsAttr().Set(Vt.Vec3fArray.FromNumpy(points.astype('f')))
            mesh.CreateFaceVertexIndicesAttr().Set(Vt.IntArray.FromNumpy(np.arange(len(points), dtype='i')))
            mesh.CreateFaceVertexCountsAttr().Set(Vt.IntArray.FromNumpy(np.full(len(points)//4, 4, dtype='i')))
            self._ink.Set(Gf.Vec3f(*INK[result['color']]) * 1.1)
        self._label.Set(result['text'] if result else '')
        mesh.GetVisibilityAttr().Set('inherited' if result else 'invisible')
        for color, lamp in self._lamps.items():
            lamp.Set(Gf.Vec3f(*INK[color]) * (1.6 if result and result['light'] == color else .018))
        self._last = key
