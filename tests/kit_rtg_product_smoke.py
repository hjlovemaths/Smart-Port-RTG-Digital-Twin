"""Run with Kit --exec in a separate, windowless RTX process."""

import asyncio
from io import BytesIO
import json
from pathlib import Path
import sys
import time
import traceback
import zlib

import omni.kit.app
import omni.usd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'omniverse/scripts'))


async def measure_orbit(app, view, focus, yaw):
    """Report distinct images while moving, independent of the host's GPU speed."""
    started = time.perf_counter()
    next_command = started
    last = view.frames
    images = set()
    while True:
        await app.next_update_async()
        now = time.perf_counter()
        if now >= next_command:
            view.select({'focus': focus, 'yaw': yaw + 9 * (now - started)})
            next_command = now + .032
        view.tick()
        assert not view.error, view.error
        if now - started < 1.5:
            continue
        if view.frames != last:
            last = view.frames
            images.add(zlib.crc32(view.jpeg_frame))
        seconds = now - started - 1.5
        if seconds >= 5:
            assert len(images) > 1, focus
            print('PRODUCT_ORBIT', focus, 'distinct_fps', round(len(images) / seconds, 2), flush=True)
            return


async def run():
    app = omni.kit.app.get_app()
    main = omni.usd.get_context()
    output = ROOT / 'tmp/product-smoke'
    output.mkdir(exist_ok=True, parents=True)
    view = None
    success = False
    try:
        from PIL import Image
        from pxr import UsdRender

        from rtg_product_catalog import DEVICES, REGIONS
        from rtg_product_view import ProductView, PRESETS, DEVICE_VIEWS

        if main.get_stage() is None:
            await main.new_stage_async()
        original = main.get_stage()
        view = ProductView()
        assert view.resolution == (2560, 1440) and view.fps == 30
        assert set(view.targets) == set(DEVICE_VIEWS) == {d['id'] for d in DEVICES}
        for focus in (*PRESETS, 'C1', 'L1', 'C4', 'L6', 'RTK1', 'C26', 'IMU1', 'S1', 'L20', 'C21', 'C12'):
            view.select({'focus': focus})
            deadline = time.monotonic() + 70
            while time.monotonic() < deadline:
                await app.next_update_async()
                view.tick()
                assert not view.error, view.error
                if view.settled and view.jpeg_frame and view.frames >= view._stable_frame + 12:
                    break
            assert view.settled and view.jpeg_frame, focus
            product = UsdRender.Product.Get(view.stage, view._texture.get_render_product_path())
            assert tuple(product.GetResolutionAttr().Get()) == view.resolution
            with Image.open(BytesIO(view.jpeg_frame)) as image:
                assert image.size == view.resolution
                image.verify()
            (output / (focus + '.jpg')).write_bytes(view.jpeg_frame)
            print('PRODUCT_FRAME', focus, view.stats(), json.dumps(view.pins), flush=True)
            assert main.get_stage() == original and original != view.stage
            ids = {item['id'] for item in REGIONS} if focus == 'overview' else {
                d['id'] for d in DEVICES if d['region'] == focus
            }
            assert ids == view.pins.keys(), (focus, ids, view.pins)
            assert all(0 < x < 1 and 0 < y < 1 for x, y in view.pins.values()), focus
            if focus in ('overview', 'C21'):
                await measure_orbit(app, view, focus, view.angles['yaw'])
        from rtg_product_model import RIG
        from pxr import UsdGeom

        view.select({'focus': 'C12', 'solo': True})
        rig = UsdGeom.Imageable(view.stage.GetPrimAtPath(RIG))
        assert rig.ComputeVisibility() == 'invisible'
        for device in DEVICES:
            prim = view.stage.GetPrimAtPath('/World/Devices/' + device['id'])
            assert (UsdGeom.Imageable(prim).ComputeVisibility() == 'inherited') == (device['id'] == 'C12')
        view.select({'focus': 'overview'})
        assert rig.ComputeVisibility() == 'inherited'
        success = True
        print('PRODUCT_OK', flush=True)
    except Exception:
        traceback.print_exc()
    finally:
        if view:
            view.close()
        app.post_quit(0 if success else 1)


asyncio.ensure_future(run())
