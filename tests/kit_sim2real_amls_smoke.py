"""Exercise the complete AMLS loop in a standalone headless Kit process."""

import asyncio
from io import BytesIO
from pathlib import Path
import sys
import time
import traceback

import omni.kit.app
import omni.usd
from PIL import Image
from pxr import Usd, UsdGeom


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'omniverse/scripts'))

from sim2real_amls_scene import PATH  # noqa: E402
from sim2real_amls_view import AmlsView, QUAD_FPS, SENSOR_RESOLUTION  # noqa: E402


def check_quad(jpeg):
    # Check the *published* JPEG independently of the raw pixel filter.
    # The yellow beam in each lens must point towards the centre seam.
    with Image.open(BytesIO(jpeg)) as image:
        assert image.size == (1024, 576)
        image.draft('RGB', (128, 72))
        for i, name in enumerate(('C7', 'C6', 'C4', 'C5')):
            x, y = (52 if i % 2 == 0 else 75), (10 if i < 2 else 61)
            r, g, b = image.getpixel((x, y))
            assert min(r, g) > b + 24, (name, r, g, b)


async def run():
    app = omni.kit.app.get_app()
    context = omni.usd.get_context()
    output = ROOT / 'tmp/amls-smoke'
    output.mkdir(exist_ok=True, parents=True)
    view = None
    try:
        if not context.get_stage():
            await context.new_stage_async()
        original = context.get_stage()
        view = AmlsView()
        cases = [
            ('auto', 'yard', 'pick', 40, 2, 'normal', 3, 'C3'),
            ('plan', 'yard', 'place', 20, 1, 'normal', 3, 'overview'),
            ('auto', 'yard', 'place', 40, 1, 'normal', 3, 'C3'),
            ('auto', 'internal', 'place', 20, 1, 'normal', 1, 'C3'),
            ('landing', 'external', 'pick', 40, 1, 'lock', 1, 'C4'),
            ('landing', 'yard', 'pick', 40, 2, 'normal', 3, 'quad'),
            ('landing', 'yard', 'place', 40, 4, 'skew', 2, 'quad'),
            ('landing', 'internal', 'pick', 20, 1, 'normal', 3, 'quad'),
            ('landing', 'yard', 'place', 40, 1, 'normal', 3, 'quad'),
            ('landing', 'yard', 'pick', 40, 2, 'normal', 3, 'overview'),
        ]
        failed = []
        for i, (*job, camera) in enumerate(cases):
            if job[:4] == ['landing', 'yard', 'pick', 40] and camera == 'quad':
                # Switch with live readbacks and the same exercise/calibration.
                for selected in ('overview', 'quad', 'C3', 'quad', 'C5'):
                    view.select(*job, len(cases), selected)
                    assert not view.jpeg_frame
                    for _ in range(360):
                        await app.next_update_async()
                        view.tick()
                        assert not view.error, view.error
                        if view.jpeg_frame:
                            break
                    assert view.jpeg_frame, selected
                    if selected == 'quad':
                        check_quad(view.jpeg_frame)
                    with Image.open(BytesIO(view.jpeg_frame)) as image:
                        assert image.size == view.resolution
                    print('AMLS_SWITCH', selected, view.resolution, flush=True)
            view.select(*job, i, camera)
            assert not view.jpeg_frame and view.recognition is None
            print('AMLS_JOB', i, *job, camera, view._calibration, flush=True)
            start = time.monotonic()
            old = last = None
            phases = set()
            times = []
            last_jpeg = None
            survey_saved = False
            descent = changed = 0
            previous = view.frames
            while time.monotonic() - start < 70:
                await app.next_update_async()
                view.tick()
                assert not view.error, view.error
                assert context.get_stage() == original and view.stage != original
                if view._datum is None and view._sensor.jpeg_frame:
                    if not survey_saved:
                        (output / f'{i}-survey.jpg').write_bytes(view._sensor.jpeg_frame)
                        survey_saved = True
                    if time.monotonic() - start > 20:
                        (output / f'{i}-unreadable.jpg').write_bytes(view._sensor.jpeg_frame)
                        raise AssertionError(('C3 could not locate target', i, view._calibration))
                if not view.jpeg_frame or not view.recognition:
                    continue
                data = view.recognition
                assert data['frame'] == view.frames
                if view.frames != previous:
                    times.append(time.perf_counter())
                    previous = view.frames
                    if camera == 'quad':
                        check_quad(view.jpeg_frame)
                        if last_jpeg and data['speed'] > 0:
                            descent += 1
                            changed += view.jpeg_frame != last_jpeg
                        last_jpeg = view.jpeg_frame
                now = time.monotonic()
                if old != data['phase'] or now - last > 2.:
                    print('AMLS_LIVE', i, round(now-start, 2), data['frame'], data['phase'], data['attempt'],
                          data['x'], data['y'], data['yaw'], data['gap'], data['reason'], flush=True)
                    old, last = data['phase'], now
                    if view._sensor.jpeg_frame:
                        (output / f'{i}-sensor-{data["stage"]}.jpg').write_bytes(view._sensor.jpeg_frame)
                    (output / f'{i}-{camera}-{data["stage"]}.jpg').write_bytes(view.jpeg_frame)
                phases.add(data['status'])
                if data['status'] in ('success', 'fault'):
                    expect_fault = job[5] != 'normal' and job[6] == 1
                    if (data['status'] == 'fault') != expect_fault:
                        failed.append((i, data))
                    if job[5] != 'normal' and not expect_fault:
                        assert 'retry' in phases and data['attempt'] == 2
                    if not expect_fault and job[0] != 'plan':
                        assert data['locked'] == (job[2] == 'pick')
                    if job[0:2] == ['landing', 'yard'] and job[3] == 40 and not expect_fault:
                        # Check the actual settled pose after video-guided motion.
                        bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ['default'])
                        cargo = view.stage.GetPrimAtPath(PATH + '/Cargo')
                        box = bounds.ComputeWorldBound(cargo).ComputeAlignedRange()
                        assert abs(view._scene.cy + 3.250761) < 1e-5
                        for x, y, _ in (box.GetMin(), box.GetMax()):
                            assert abs(x - view._scene.cx) < 1.2355 and abs(y - view._scene.cy) < 6.338261, (x, y)
                    # Measure complete output frames, excluding first-frame startup.
                    gaps = sorted(b-a for a, b in zip(times, times[1:]))
                    print('AMLS_VIDEO', camera, 'fps', round(len(gaps)/(times[-1]-times[0]), 1),
                          'p95_ms', round(gaps[int(.95*len(gaps))]*1000, 1), flush=True)
                    if camera == 'quad':
                        assert view.stats()['target_fps'] == QUAD_FPS >= 25
                        print('AMLS_DESCENT', changed, 'changed of', descent, flush=True)
                        assert changed > 0
                    if job[0] == 'plan':
                        # Skip the five second success hold. Only the display
                        # can retain its last JPEG while the next pass settles.
                        last_frame = view.jpeg_frame
                        view._exercise.elapsed = 5.
                        view.tick()
                        assert view.jpeg_frame is last_frame and view.recognition is None
                        assert view._measured is None and view._sensor._settling
                    break
                if now-start > 25 and phases == {'waiting'}:
                    failed.append((i, 'no detection'))
                    break
            else:
                failed.append((i, 'timeout'))
        assert not failed, failed
        view.select(*job, i, 'C3')
        assert not view.jpeg_frame
        for _ in range(300):
            await app.next_update_async()
            view.tick()
            if view.jpeg_frame:
                break
        assert view.jpeg_frame and not view.error
        assert view.resolution == SENSOR_RESOLUTION
        with Image.open(BytesIO(view.jpeg_frame)) as image:
            assert image.size == view.resolution
        assert all(not lens._texture.updates_enabled for lens in (*view._single, *view._quad))
        print('AMLS_OK', view.stats(), flush=True)
    except Exception:
        traceback.print_exc()
    finally:
        if view:
            view.close()
        app.post_quit(0)


asyncio.ensure_future(run())
