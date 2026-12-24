"""Exercise C3 and C4–C7 using separate perspective rasters encoded as JPEG."""

from io import BytesIO
from math import cos, radians, sin, tan
from pathlib import Path
import sys

import numpy as np
from PIL import Image, ImageDraw
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))

from sim2real_aiss_corners import CornerScene, optics, read


CAMERAS = ('C4', 'C5', 'C6', 'C7')


def _jpeg(image):
    data = BytesIO()
    image.save(data, 'JPEG', quality=84)
    return np.asarray(Image.open(data))


def _frame(camera, guide=None, neighbour=None, slot=None, depth=2.04):
    image = Image.new('RGB', (1600, 900), '#254570')
    draw = ImageDraw.Draw(image)
    side = 1 if camera in ('C4', 'C5') else -1
    end = 1 if camera in ('C5', 'C6') else -1

    def rect(x, y, width, length, distance):
        scale = 800 / tan(radians(36)) / distance
        u, v = 800 + end * scale * (y-.62), 450 + side * scale * (x-1.51)
        return [u-scale*length/2, v-scale*width/2, u+scale*length/2, v+scale*width/2]

    draw.rectangle(rect(1.138, -.089, .162, .178, depth), '#2FCBB8')
    if guide is not None:
        dx, dy = guide
        draw.rectangle(rect(1.138+dx, dy+.06, .38, .12, 4.89), '#40C12B')
    if neighbour is not None:
        draw.rectangle(rect(1.138, neighbour+.089, .162, .178, 5.12), '#40C12B')
    if slot:
        draw.ellipse(rect(1.1295, -.1035, .0635, .124, depth), '#060A12' if slot == 'open' else '#EF9022')
    return _jpeg(image)


@pytest.mark.parametrize('camera', CAMERAS)
@pytest.mark.parametrize('dx, dy, alarm', [(0., .11, False), (.24, .11, True), (-.23, .11, True), (0., .016, True)])
def test_guide_two_independent_dimensions(camera, dx, dy, alarm):
    result = read(_frame(camera, guide=(dx, dy)), 'clearance', camera, 20)
    assert result['alarm'] is alarm
    assert len(result['boxes']) == 2
    for (_, value), expected in zip(result['metrics'], (abs(dx), dy)):
        assert abs(float(value.split()[0])/100-expected) < .018
    for x, y, w, h in result['boxes']:
        assert 0 < x < x+w < 1 and 0 < y < y+h < 1


@pytest.mark.parametrize('camera', CAMERAS)
@pytest.mark.parametrize('gap', [.17, -.068])
def test_neighbour_geometry(camera, gap):
    result = read(_frame(camera, neighbour=gap), 'adjacent', camera, 20)
    assert result['alarm'] is (gap < 0)
    assert abs(float(result['metrics'][0][1].split()[0])/100-gap) < .026


@pytest.mark.parametrize('camera', CAMERAS)
@pytest.mark.parametrize('depth', [2.04, 2.95])
def test_lock_visibility_interpreted_by_operation_only(camera, depth):
    for slot in ('open', 'covered'):
        image = _frame(camera, slot=slot, depth=depth)
        assert read(image, 'pickup', camera, 20, 'pick')['alarm'] is (slot == 'open')
        assert read(image, 'pickup', camera, 20, 'place')['alarm'] is (slot == 'covered')
    assert read(_frame(camera), 'pickup', camera, 20, 'pick')['alarm'] is None


@pytest.mark.parametrize('angle', [0., -4.5, 5.6, -6.9])
@pytest.mark.parametrize('feet, pitch, depth', [
    (20, 2.6965, 13.1), (40, 5.7625, 13.1), (45, 6.512, 13.1),
    *((feet, pitch, depth) for feet, pitch in ((20, 2.899), (40, 5.966), (45, 6.728))
      for depth in (12.35, 12.98)),
])
def test_trolley_measures_visible_skew(angle, feet, pitch, depth):
    image = Image.new('RGB', (1600, 900), '#243539')
    theta = radians(angle)
    k = 800 / tan(radians(36)) / depth
    for sign in (-1, 1):
        ImageDraw.Draw(image).polygon([
            (800 + k * (y*cos(theta) + x*sin(theta)), 450 + k * (x*cos(theta) - y*sin(theta)))
            for a, x in [(-1, -.84), (1, -.84), (1, .84), (-1, .84)]
            for y in [sign*pitch + a*.085]], '#40C12B')
    result = read(_jpeg(image), 'pickup', 'C3', feet, 'pick')
    assert result['alarm'] is (abs(angle) > 5.)


def test_loss_of_feature_is_unknown_and_camera_follows_hoist():
    blank = np.full((540, 960, 3), 81, np.uint8)
    for task, camera in [('clearance', 'C4'), ('adjacent', 'C5'), ('pickup', 'C3'), ('pickup', 'C6')]:
        assert read(blank, task, camera, 20, 'place')['alarm'] is None
    assert read(_frame('C4'), 'clearance', 'C4', 20)['alarm'] is None
    for camera in CAMERAS:
        before, after = (optics('pickup', camera, 45, t)[0] for t in (0, 5))
        assert before[:2] == after[:2] and before[2] < after[2]
    assert optics('pickup', 'C3', 20, 0) == optics('pickup', 'C3', 20, 5)


def test_native_corner_fittings_and_lens_standoff():
    pytest.importorskip('pxr')
    from pxr import Gf, Usd, UsdGeom
    from sim2real_stage_motion import ROOT

    stage = Usd.Stage.CreateInMemory()
    truck = UsdGeom.Xform.Define(stage, ROOT + '/Truck').AddTranslateOp()
    path = ROOT + '/Exercise'
    for task, camera, feet, sample in [
        ('adjacent', 'C4', 20, 'overlap'), ('clearance', 'C7', 40, 'offset'),
        ('pickup', 'C5', 45, 'jam'), ('pickup', 'C6', 20, 'outside')
    ]:
        truck.Set(Gf.Vec3d(-8.758731, -1.535, -.067))
        UsdGeom.Xform.Define(stage, path)
        scene = CornerScene(stage, path, task, camera, feet, sample)
        rim = UsdGeom.Mesh.Get(stage, path + '/Cargo/CastingPaint')
        assert rim and len(rim.GetPointsAttr().Get()) > 0
        for seconds in (0., 2.5, 5.):
            scene.move(seconds)
            head = stage.GetPrimAtPath(path + '/Spreader')
            height = head.GetAttribute('xformOp:translate').Get()[2]
            assert optics(task, camera, feet, seconds)[0][2] - height == pytest.approx(2.04)
            assert head.GetAttribute('xformOp:rotateZ').Get() == 0
            if task == 'adjacent':
                def bottom(name):
                    return stage.GetPrimAtPath(path + '/' + name).GetAttribute('xformOp:translate').Get()[2]
                assert bottom('Cargo') > bottom('Neighbour') + 2.591
        stage.RemovePrim(path)
