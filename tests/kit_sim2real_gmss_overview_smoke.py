"""Check on-board movement, dual RTX feeds and lens switching in isolated Kit."""

import asyncio
import json
from pathlib import Path
import sys
import time
import traceback

import omni.kit.app
import omni.usd


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'omniverse/scripts'))
OUTPUT = ROOT / 'tmp/gmss-follow'


async def check(app, view, task, camera, sample):
    from pxr import Gf, UsdGeom
    from sim2real_gmss_overview import optics
    from sim2real_stage_motion import ROOT as SITE

    case = task, camera, sample, 1
    key = '-'.join(case[:3])
    dest = OUTPUT / key
    dest.mkdir(parents=True, exist_ok=True)
    view.select(*case, 'overview')
    driver = view.sensor.exercise
    lens = view._overview._lens.GetPrim()
    root = view.stage.GetPrimAtPath(SITE)
    mount = Gf.Vec3d(*optics(camera)[0])
    assert view.stage == view._overview.stage and view.stage != omni.usd.get_context().get_stage()
    assert view.resolution == (1280, 720) and view.recognition is None and not view.jpeg_frame
    start = time.monotonic()
    times = []
    last_frame = first = None
    while time.monotonic() - start < 35:
        await app.next_update_async()
        view.tick()
        assert not view.error, view.error
        if not view.jpeg_frame or view.frames == last_frame:
            continue
        last_frame = view.frames
        # A fixed yard camera would also deliver changing JPEGs. Verify the
        # actual USD eye position, including reverse travel and corrections.
        lens_pose = UsdGeom.XformCache().ComputeRelativeTransform(lens, root)[0]
        expected = Gf.Rotation(Gf.Vec3d.ZAxis(), -driver.yaw).TransformDir(mount)
        expected += Gf.Vec3d(driver.offset, driver.direction * driver.travel, 0.)
        assert (lens_pose.ExtractTranslation() - expected).GetLength() < 1e-5
        now = time.monotonic() - start
        times.append([now, driver.travel])
        (dest / f'{len(times):04d}.jpg').write_bytes(view.jpeg_frame)
        row = view.recognition
        if not row:
            continue
        assert view.sensor.jpeg_frame and row['frame'] <= view.sensor.frames
        if not first:
            first = row
            (dest / 'sensor.jpg').write_bytes(view.sensor.jpeg_frame)
            print('PAN_START', key, round(now, 2), row, flush=True)
        if sample == 'walk' and camera in ('C8', 'C9', 'C22', 'C23'):
            done = row['kind'] == 'person' and row['zone'] in (4, 5) and not row['speed']
        elif sample == 'walk':
            assert row['kind'] == 'person'
            done = row['zone'] in (2, 3) and row['speed'] < 2
        elif sample == 'sudden':
            done = row['zone'] == 3 and row['speed'] == 0
        else:
            done = row['travel'] == 14 and row['speed'] == 0
        if not done:
            continue
        if task == 'steer':
            assert abs(row['offset']) < 10 and abs(first['offset']) > 50
        if sample != 'sudden' and row.get('zone') not in (4, 5):
            assert row['travel'] > 4 and len(times) > 15
            assert (dest / '0001.jpg').read_bytes() != view.jpeg_frame
        (dest / 'frames.json').write_text(json.dumps(times))
        print('PAN_FINISH', key, len(times), round(now, 2), row, flush=True)
        return
    raise AssertionError((key, 'timeout', len(times), view.recognition))


async def switch(app, view):
    case = ('steer', 'C21', 'left', 2)
    view.select(*case)
    driver = view.sensor.exercise
    for mode in ('sensor', 'overview', 'sensor', 'overview'):
        before = driver.travel
        view.select(*case, mode)
        assert view.sensor.exercise is driver and before == driver.travel
        assert view._overview._texture.updates_enabled == (mode == 'overview')
        start = time.monotonic()
        while time.monotonic() - start < 8:
            await app.next_update_async()
            view.tick()
            assert not view.error, view.error
            if view.recognition and view.jpeg_frame and driver.travel > before + .5:
                print('PAN_SWITCH', mode, driver.travel, flush=True)
                break
        else:
            raise AssertionError(('switch', mode, view.recognition))
    view.select(*case[:3], 3, 'overview')
    assert view.sensor.exercise.travel == 0 and not view.recognition and not view.jpeg_frame


async def run():
    app = omni.kit.app.get_app()
    view = None
    try:
        from sim2real_gmss_view import GmssView
        context = omni.usd.get_context()
        if not context.get_stage():
            await context.new_stage_async()
        view = GmssView()
        assert view._overview is None
        await check(app, view, 'steer', 'C18', 'right')
        await switch(app, view)
        await check(app, view, 'collision', 'C18', 'walk')
        await check(app, view, 'collision', 'C20', 'walk')
        await check(app, view, 'collision', 'C18', 'sudden')
        for camera in ('C8', 'C9', 'C22', 'C23'):
            await check(app, view, 'collision', camera, 'walk')
        await check(app, view, 'collision', 'C8', 'clear')
        print('GMSS_PAN_RTX_OK', flush=True)
    except Exception:
        traceback.print_exc()
    finally:
        if view:
            view.close()
        app.post_quit(0)


asyncio.ensure_future(run())
