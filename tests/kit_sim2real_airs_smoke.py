"""Headless Kit integration test for all AIRS lenses, samples and the pixel-only reader."""

import asyncio
import json
from pathlib import Path
import sys
import time
import traceback

import omni.kit.app
import omni.usd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))

from sim2real_airs_scene import ASSETS
from sim2real_airs_view import AirsView
from sim2real_stage_motion import ROOT as SCENE_ROOT


ROOT = Path(__file__).resolve().parents[1]


def cases():
    names = {'dry': '普通箱', 'dangerous': '危险品箱', 'reefer': '冷藏箱',
             'open_top': '开顶箱', 'tank': '罐箱', 'flat_rack': '框架箱'}
    for camera in ('C8', 'C9', 'C22'):
        yield ('truck', camera, 20, 'dry'), 'WQ-ITT-10'
    samples = json.loads((ASSETS / 'catalog.json').read_text(encoding='utf-8'))
    samples.append({'type': 'dry', 'size': 45, 'number': 'SPTU8700450'})
    for item in samples:
        feet, sample = item['size'], item['type']
        yield ('number', 'C22', feet, sample), item['number']
        yield ('number', 'C12' if feet == 20 else 'C13', feet, sample), item['number']
        for camera in ('C11', 'C12', 'C13'):
            yield ('type', camera, feet, sample), names[sample]


def check_roof_placement(stage, feet, sample):
    # A correct OCR result alone cannot detect a plate moved onto a roof rib.
    half_length = {20: 3.029, 40: 6.096, 45: 6.858}[feet]
    cargo = stage.GetPrimAtPath(SCENE_ROOT + '/AirsCargo')
    corners = cargo.GetChild('RoofPlate').GetAttribute('points').Get()
    offsets = [point[1] + half_length for point in corners]
    assert min(offsets) >= 0
    ink = cargo.GetChild('RoofInk').GetAttribute('points').Get()
    assert all(min(offsets) < point[1] + half_length < max(offsets) for point in ink)
    if sample in ('dry', 'reefer', 'dangerous'):
        # Compare against the actual referenced door header, including
        # the stretched 45 ft asset, independently of the print dimensions.
        body = cargo.GetChild('Body')
        stretch = 45 / 40 if feet == 45 else 1.
        edges = [point[1] * stretch + half_length
                 for mesh in body.GetChild('Doors').GetChildren()
                 for point in mesh.GetAttribute('points').Get()
                 if abs(point[2] - 2.585) < .0001]
        assert abs(min(offsets) - min(edges)) < .00001
        assert abs(max(offsets) - max(edges)) < .00001
    elif sample == 'tank':
        assert .4 < min(offsets) < max(offsets) < .6
    else:
        assert max(offsets) <= .21


async def check_doors(app, view, output):
    # Single lens on the wrong end must still report the other camera's
    # alarm, without drawing that camera's evidence on the selected frame.
    for camera, feet, direction, angle, visible in (
        ('C4', 20, 'left', 24, True), ('C7', 20, 'left', 3, True),
        ('C5', 40, 'right', 4, True), ('C6', 45, 'right', 0, True),
        ('C4', 45, 'right', 60, False),
    ):
        key = f'door-{camera}-{feet}-{direction}-{angle}'
        before = view.frames
        view.select('door', camera, feet, 'dry', direction, angle)
        assert not view.jpeg_frame and view.recognition is None
        readings = set()
        before_others = [feed.frames for feed in view._others]
        deadline = time.monotonic() + 75
        while time.monotonic() < deadline:
            await app.next_update_async()
            view.tick()
            assert not view.error, view.error
            if view.jpeg_frame:
                assert view._camera == camera
            if view.recognition and view.recognition['angle'] is not None:
                readings.add(view.recognition['angle'])
                if view.recognition['angle'] == angle:
                    break
        result = view.recognition
        assert result and result['angle'] == angle and result['direction'] == direction, key
        assert before < result['frame'] <= view.frames and result['crop'], key
        assert result['alarm'] == (angle > 3) == view._halted, key
        assert result['code'] == ('E201' if angle > 3 else ''), key
        assert bool(result['box']) == bool(result['line']) == visible, key
        assert (result['source'] == camera) == visible, key
        assert len(view._others) == 3 and all(feed.frames > n + 1 for feed, n in zip(view._others, before_others))
        if angle >= 4:
            assert min(readings) == 3 and max(readings) == angle, (key, readings)
        (output / (key + '.jpg')).write_bytes(view.jpeg_frame)
        print('AIRS_CHECK', key, result['source'], result['angle'], result['code'], flush=True)


async def run():
    app = omni.kit.app.get_app()
    main = omni.usd.get_context()
    output = ROOT / 'tmp/airs-smoke'
    output.mkdir(exist_ok=True, parents=True)
    view = None
    ok = False
    try:
        if main.get_stage() is None:
            await main.new_stage_async()
        original = main.get_stage()
        view = AirsView()
        failures = []
        await check_doors(app, view, output)
        for config, expected in cases():
            view.select(*config)
            if config[:2] == ('number', 'C22'):
                check_roof_placement(view.stage, *config[2:])
            assert view.jpeg_frame is None and view.recognition is None
            before = view.frames
            key = '-'.join(map(str, config))
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                await app.next_update_async()
                view.tick()
                assert not view.error, view.error
                result = view.recognition
                if result and result['frame'] > before and view._start and time.monotonic() - view._start > 3.4:
                    break
            assert result and view.jpeg_frame, key
            (output / (key + '.jpg')).write_bytes(view.jpeg_frame)
            record = {k: v for k, v in result.items() if k != 'crop'}
            print('AIRS_CHECK', key, json.dumps(record), flush=True)
            if (result['value'] != expected or not result.get('crop') or not result['box']
                    or config[0] != 'truck' and not result['iso']):
                failures.append(key)
            assert main.get_stage() == original and original != view.stage
        assert not failures, failures
        print('AIRS_OK', view.stats(), flush=True)
        ok = True
    except Exception:
        traceback.print_exc()
    finally:
        if view:
            view.close()
        app.post_quit(0 if ok else 1)


asyncio.ensure_future(run())
