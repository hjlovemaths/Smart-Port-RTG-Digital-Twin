"""Pixel-only checks with different stencils than the live sample library."""

import base64
from io import BytesIO
from pathlib import Path
import sys

from PIL import Image, ImageDraw
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))
from sim2real_airs_camera import CAMERAS, DECK, LANE, projection
from sim2real_airs_ocr import Reader, valid_number
from waigaoqiao_pavement_font import lettering


def jpeg(image):
    buffer = BytesIO()
    image.save(buffer, format='JPEG', quality=86)
    return buffer.getvalue()


def project(image, camera, text, height, to_xyz):
    pen = ImageDraw.Draw(image)
    matrix = projection(camera)
    for quad in lettering(text, height):
        points = []
        for x, y in quad:
            u, v, w = matrix @ (*to_xyz(x, y), 1.)
            points.append((u / w * image.width, v / w * image.height))
        pen.polygon(points, fill=18)


def label(number, iso, offset=0.):
    image = Image.new('L', (1600, 900), 180)
    for text, shift in ((number, -2.5), (iso, 6.)):
        center = CAMERAS['C12'][0][1] + offset - shift * .16 * 5.75 / 7.76
        project(image, 'C12', text, .16, lambda x, y: (LANE - 1.23, center - x, DECK + 2.22 + y))
    return jpeg(image)


def test_checksum_and_different_pixels_change_the_reading():
    assert valid_number('CSQU3054383')
    assert not valid_number('CSQU3054389')
    assert not valid_number('CSQU305438?')
    assert not valid_number('CSQU')
    number = Reader('number', 'C12')
    shape = Reader('type', 'C12')
    first = label('CSQU3054383', '22G1', -.28)
    second = label('CSQU3054383', '22R1', .19)
    a, b = number.read(first, 78), number.read(second, 82)
    assert a['value'] == b['value'] == 'CSQU3054383'
    assert a['frame'] == 78 and b['frame'] == 82
    assert a['box'][0] > b['box'][0]
    assert Image.open(BytesIO(base64.b64decode(a['crop']))).format == 'JPEG'
    assert shape.read(first, 78)['value'] == '普通箱'
    assert shape.read(second, 82)['value'] == '冷藏箱'
    assert number.read(label('CSQU3054389', '22G1'), 84)['value'] == ''


@pytest.mark.parametrize('camera', ['C8', 'C9', 'C22'])
def test_truck_in_motion_and_empty_frame(camera):
    reader = Reader('truck', camera)
    for i, (digits, offset) in enumerate([('57', -.73), ('32', .51)]):
        image = Image.new('L', (1600, 900), 185)
        for text, shift in (('AB', -.55), ('ITK', 0.), (digits, .55)):
            project(image, camera, text, .215, lambda x, y: (LANE + x + shift, 4.695 + y + offset, 2.0145))
        for shift in (-.315, .315):
            pen = ImageDraw.Draw(image)
            positions = []
            for dx, dy in ((-.04, -.012), (.04, -.012), (.04, .012), (-.04, .012)):
                u, v, w = projection(camera) @ (LANE + dx + shift, 4.695 + dy + offset, 2.0145, 1)
                positions.append((u / w * image.width, v / w * image.height))
            pen.polygon(positions, fill=18)
        assert reader.read(jpeg(image), i)['value'] == 'AB-ITK-' + digits
    empty = reader.read(jpeg(Image.new('L', (1600, 900), 185)), 3)
    assert empty['value'] == '' and empty['box'] is None and 'crop' not in empty


def test_frames_with_no_or_partial_print_do_not_generate_a_type():
    reader = Reader('type', 'C12')
    for frame in (jpeg(Image.new('L', (1600, 900))), label('CSQU3054383', '22G1', 1.6)):
        assert not reader.read(frame, 45)['value']


def roof_label(number, iso, along):
    image = Image.new('L', (1600, 900), 205)
    for text, shift in ((number, -2.5), (iso, 6.)):
        center = LANE + shift * .125 * 5.75 / 7.76
        project(image, 'C22', text, .125, lambda x, y: (center + x, along + y * .096 / .125, DECK + 2.590))
    return jpeg(image)


def test_c22_finds_moving_roof_print_without_seeing_the_vehicle_or_sample_id():
    reader = Reader('number', 'C22')
    first = roof_label('CSQU3054383', '22R1', 2.66)
    second = roof_label('SPTU8700450', 'L2G1', 3.76)
    a, b = reader.read(first, 1), reader.read(second, 2)
    assert (a['value'], a['iso']) == ('CSQU3054383', '22R1')
    assert (b['value'], b['iso']) == ('SPTU8700450', 'L2G1')
    assert a['box'][1] > b['box'][1]
    assert a['crop'] != b['crop']
    assert not Reader('truck', 'C22').read(first, 3)['value']
    for invalid in (roof_label('CSQU3054389', '22G1', 3.15),
                    roof_label('CSQU3054383', '22G1', 10.0),
                    roof_label('CSQU3054383', '', 3.15)):
        result = reader.read(invalid, 4)
        assert not result['value'] and result['box'] is None and 'crop' not in result
