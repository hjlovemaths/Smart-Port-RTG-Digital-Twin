"""Exercise real GMSS JPEGs with Kit --exec. Only run in an isolated RTX process."""

import asyncio
import json
import os
from pathlib import Path
import sys
import time
import traceback

import omni.kit.app
import omni.usd


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'omniverse/scripts'))
TRACK = [('steer', cam, sample) for cam, sample in (
    ('C18', 'right'), ('C19', 'left'), ('C20', 'center'), ('C21', 'right'),
    ('C18', 'outside'), ('C18', 'fault'))] + [
    ('rail', cam, sample) for cam in ('front', 'rear') for sample in ('normal', 'near', 'far', 'skew', 'fault')]
OBSTACLES = [('collision', cam, sample) for cam in ('C18', 'C19', 'C20', 'C21', 'C23', 'C8', 'C9', 'C22')
             for sample in (('walk', 'clear') if cam == 'C23' else ('walk', 'strip', 'clear')
                            if cam in ('C8', 'C9', 'C22') else ('walk', 'box', 'sudden', 'clear'))]


def check(task, camera, sample, row):
    if sample == 'fault':
        return row['level'] == 'unknown' and not row['speed']
    if task == 'rail':
        return row['level'] == ('ok' if sample == 'normal' else 'danger')
    if task == 'steer':
        return (row['vision'] is not None and abs(row['vision'] - row['offset']) < 25
                and row['level'] == ('danger' if sample == 'outside' else 'ok' if sample == 'center' else 'warn'))
    if sample == 'clear':
        return row['zone'] == 0 and row['level'] == 'ok' and not row['kind']
    if camera in ('C8', 'C9', 'C22', 'C23'):
        area = 'outer' if camera == 'C23' else 'strip' if sample == 'strip' else 'lane'
        return row['area'] == area and row['zone'] in (4, 5) and row['kind'] == 'person'
    return (row['zone'] == {'box': 2, 'sudden': 3, 'walk': 1}[sample]
            and row['kind'] == ('box' if sample == 'box' else 'person') and row['points'] > 0)


async def run():
    app = omni.kit.app.get_app()
    view = None
    output = ROOT / 'tmp/gmss-smoke'
    output.mkdir(parents=True, exist_ok=True)
    try:
        from sim2real_gmss_view import GmssView
        context = omni.usd.get_context()
        if not context.get_stage():
            await context.new_stage_async()
        original = context.get_stage()
        view = GmssView()
        failed = []
        cases = json.loads(os.environ.get('GMSS_CASES', '[]')) or TRACK + OBSTACLES
        for run_id, case in enumerate(cases):
            task, camera, sample = case
            name = '-'.join(case)
            view.select(*case, run_id)
            assert view.recognition is None and view.jpeg_frame is None
            start = time.monotonic()
            previous = first = None
            follow = tuple(case) in (('steer', 'C18', 'right'), ('collision', 'C18', 'walk'))
            while time.monotonic() - start < 25:
                await app.next_update_async()
                view.tick()
                assert not view.error, view.error
                assert context.get_stage() == original and view.stage != original
                row = view.recognition
                if not row or row['frame'] == previous:
                    continue
                previous = row['frame']
                assert previous <= view.frames and view.jpeg_frame
                if not first:
                    first = row
                    ok = check(*case, row)
                    (output / (name + '.jpg')).write_bytes(view.jpeg_frame)
                    print('GMSS_CHECK', name, ok, json.dumps(row, allow_nan=False), flush=True)
                    if not ok:
                        failed.append(name)
                    if not follow or not ok:
                        break
                else:
                    print('GMSS_LOOP', name, json.dumps(row, allow_nan=False), flush=True)
                    if task == 'steer' and row['travel'] >= 14 and abs(row['offset']) <= 10:
                        break
                    if task == 'collision' and row['zone'] in (2, 3) and row['speed'] < 2:
                        break
            else:
                failed.append(name + '-timeout')
                if view.jpeg_frame:
                    (output / (name + '-timeout.jpg')).write_bytes(view.jpeg_frame)
        assert not failed, failed
        print('GMSS_RTX_OK', len(cases), flush=True)
    except Exception:
        traceback.print_exc()
    finally:
        if view:
            view.close()
        app.post_quit(0)


asyncio.ensure_future(run())
