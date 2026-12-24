"""Run via --exec in isolated headless Kit. CINEMA_CASES overrides the JSON list of [module, payload] pairs."""

import asyncio
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import time
import traceback

import omni.kit.app
import omni.usd
from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'omniverse/scripts'))
OUTPUT = ROOT / 'tmp/cinema-smoke'
TOKEN = 'cinema-smoke'
CASES = [
    ('airs', dict(task='truck', camera='C8', feet=20, sample='dry')),
    ('aiss', dict(task='pickup', camera='C4', feet=20, sample='pick')),
    ('gmss', dict(task='steer', camera='C18', sample='right', run=1)),
]
STILLS = {'wide': .12, 'medium': .84, 'handoff': .96}


def save(name, phase, jpeg, state):
    with Image.open(BytesIO(jpeg)) as picture:
        assert picture.size == (state['width'], state['height'])
        picture.draft('L', (160, 90))
        lo, hi = picture.convert('L').getextrema()
        assert hi - lo > 8, (name, phase, 'blank JPEG')
    (OUTPUT / f'{name}-{phase}.jpg').write_bytes(jpeg)


async def check(app, stream, module, payload):
    request = dict(payload, tour=1)
    session = dict(role='sim2real', expires=time.time() + 300)
    name = '-'.join((module, request.get('task', request.get('slot')), request['camera'],
                     request.get('sample', request.get('mode'))))
    original = omni.usd.get_context().get_stage()
    first = stream.command(TOKEN, session, request)
    best = {}
    recording = []
    folder = OUTPUT / name
    if os.environ.get('CINEMA_RECORD'):
        folder.mkdir(exist_ok=True)
    started = time.monotonic()
    last = 0
    print('CINEMA_START', name, flush=True)
    while time.monotonic() - started < 100:
        await app.next_update_async()
        stream.tick()
        state = stream.command(TOKEN, session, request)
        assert state['viewId'] == first['viewId'], (name, 'lease changed')
        assert original == omni.usd.get_context().get_stage() and stream._view.stage != original
        frame, jpeg = stream.frame_for(TOKEN, state['viewId'])
        tour = state.get('tour')
        if tour:
            assert state['recognition'] is None, (name, 'recognition during camera move')
        if not jpeg:
            continue
        assert frame == state['frame'] and state['streamReady']
        if os.environ.get('CINEMA_RECORD') and (not recording or frame != recording[-1]['frame']):
            (folder / f'{len(recording):04}.jpg').write_bytes(jpeg)
            recording.append(dict(frame=frame, tour=tour))
        if tour and frame != last:
            phase, progress = tour['phase'], tour['progress']
            assert 0 <= progress <= 1
            distance = abs(progress - STILLS[phase])
            if phase not in best:
                print('CINEMA_PHASE', name, phase, frame, progress, flush=True)
            if phase not in best or distance < best[phase]:
                save(name, phase, jpeg, state)
                best[phase] = distance
            last = frame
        elif not tour and state['recognition']:
            if recording:
                if frame - last < 50:
                    continue
                (folder / 'frames.json').write_text(json.dumps(recording), encoding='utf-8')
            save(name, 'sensor', jpeg, state)
            assert best.keys() == STILLS.keys(), (name, best)
            if module != 'cpgs' or request['camera'] != 'driver':
                assert last < state['recognition']['frame'] <= frame, (name, 'stale recognition')
            print('CINEMA_SENSOR', name, frame, state['recognition']['frame'], flush=True)
            return
    raise TimeoutError((name, best, last))


async def run():
    app = omni.kit.app.get_app()
    passed = False
    try:
        from sim2real_airs_stream import AirsStream
        from sim2real_aiss_stream import AissStream
        from sim2real_gmss_stream import GmssStream
        from sim2real_cpgs_stream import CpgsStream
        from sim2real_amls_stream import AmlsStream
        from sim2real_view_cleanup import cleanup_pending

        factories = {'airs': AirsStream, 'aiss': AissStream, 'gmss': GmssStream,
                     'cpgs': CpgsStream, 'amls': AmlsStream}
        context = omni.usd.get_context()
        if not context.get_stage():
            await context.new_stage_async()
        OUTPUT.mkdir(parents=True, exist_ok=True)
        cases = json.loads(os.environ.get('CINEMA_CASES', '[]')) or CASES
        for module, payload in cases:
            stream = factories[module]()
            try:
                await check(app, stream, module, payload)
            finally:
                stream.close()
                deadline = time.monotonic() + 15
                while cleanup_pending() and time.monotonic() < deadline:
                    await app.next_update_async()
                assert not cleanup_pending(), (module, 'viewport cleanup timeout')
        print('CINEMA_RTX_OK', len(cases), flush=True)
        passed = True
    except Exception:
        traceback.print_exc()
    finally:
        app.post_quit(0 if passed else 1)


asyncio.ensure_future(run())
